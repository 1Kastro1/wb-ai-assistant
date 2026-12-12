import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from app import main, complaint_automation as auto
from app.db import Account, Job, Review, Session, Setting, StoreProfile, set_setting, setting


def review_text(text, **overrides):
    return SimpleNamespace(**{'text': text, 'sections': {}, 'marketplace': 'wb',
        'rating': 1, 'wb_account_id': 'owner', 'product_id': 'p1', **overrides})


@pytest.mark.parametrize('message,reason', [
    ('Их так и не доставили.', 'unrelated'),
    ('Не доставили заказ', 'unrelated'),
    ('Посылка так и не пришла!', 'unrelated'),
    ('Пункт выдачи закрыт.', 'unrelated'),
    ('Реклама: https://example.com/promo', 'spam'),
    ('Подписывайтесь на наш канал: https://example.com/', 'spam'),
])
def test_whole_message_evidence_prepares_only_local_draft(message, reason):
    draft = auto.candidate(review_text(message))
    assert draft['reason'] == reason and draft['source'] == 'automatic'
    assert draft['status'] == 'draft' and draft['submitted'] is False
    assert 50 <= len(draft['text']) <= 1000
    assert 'example.com' not in draft['text'] and 'example.com' not in draft['evidence']


@pytest.mark.parametrize('message,overrides', [
    ('Колодки скрипят', {}),
    ('Товар не подошёл, верните деньги', {}),
    ('Заказ не доставили. Качество товара ужасное', {}),
    ('Плохая упаковка', {}),
    ('Ссылка на каталог: https://example.com/', {}),
    ('Переходите по ссылке https://example.com/', {}),
    ('Реклама: https://example.com/ — именно там я купил оригинал', {}),
    ('Не доставили заказ', {'sections': {'supplement': 'Получил позже, товар сломан'}}),
    ('Не доставили заказ', {'marketplace': 'ozon'}),
    ('Не доставили заказ', {'marketplace': 'wb_question'}),
    ('Не доставили заказ', {'rating': 5}),
    ('Не доставили заказ', {'safety_critical': True}),
    ('', {}),
    ('Не доставили заказ', {'sections': {'advantages': 'Хорошие колодки'}}),
])
def test_never_turn_honest_product_feedback_or_other_market_into_complaint(message, overrides):
    assert auto.candidate(review_text(message, **overrides)) is None


def configure(db):
    if not db.get(StoreProfile, 'owner'):
        db.add(StoreProfile(id='owner', name='WB', provider='wb'))
    if not db.get(Account, 'owner'):
        db.add(Account(id='owner', encrypted_token='not-used-by-local-scanner'))
    set_setting(db, 'automation_schedule', {'enabled': True, 'autonomous_reviews': True,
                                            'drafts_enabled': True, 'min_quality': 96})
    db.flush()


def test_scheduler_creates_local_drafts_for_answered_and_unanswered_reviews(client, seeded, monkeypatch):
    external = AsyncMock(side_effect=AssertionError('No marketplace request allowed'))
    model = AsyncMock(side_effect=AssertionError('Conservative exact rule needs no model'))
    monkeypatch.setattr('app.security.guard.request', external)
    monkeypatch.setattr('app.integrations.ollama.complaint_choice', model)
    with Session() as db:
        configure(db)
        db.get(Review, 'r1').text = 'Их так и не доставили.'
        db.get(Review, 'r1').safety_critical = False
        db.add(Review(id='auto-spam', wb_review_id='auto-spam', product_id='p1', rating=2,
                      text='Реклама: https://example.com/promo', is_answered=True))
        db.add(Review(id='other-store', wb_review_id='other-store', wb_account_id='another',
                      product_id='p1', rating=1, text='Заказ не доставили'))
        db.add(Review(id='ozon-review', wb_review_id='ozon-review', product_id='p1',
                      marketplace='ozon', rating=1, text='Заказ не доставили'))
        db.commit()
    main.queue_scheduled_jobs(10000000)
    main.queue_scheduled_jobs(10000001)
    with Session() as db:
        jobs = list(db.scalars(select(Job).where(Job.kind == auto.KIND)))
        assert len(jobs) == 1
        jid = jobs[0].id
    asyncio.run(main.execute_job(jid))
    with Session() as db:
        assert db.get(Job, jid).status == 'completed'
        assert db.get(Job, jid).result['prepared'] == 2
        assert setting(db, 'review-complaint:r2') is None
        assert setting(db, 'review-complaint:other-store') is None
        assert setting(db, 'review-complaint:ozon-review') is None
        assert db.get(Review, 'r1').is_answered is False
        assert db.get(Review, 'auto-spam').is_answered is True
        assert setting(db, 'automation_schedule')['min_quality'] == 96
    listing = client.get('/review-complaints?status=draft').json()
    assert {row['id'] for row in listing['items']} == {'r1', 'auto-spam'}
    assert all(row['status'] == 'draft' and row['source'] == 'automatic' for row in listing['items'])
    assert client.get('/review-complaints?status=pending').json()['items'] == []
    status = listing['automation']
    assert status['active'] and status['pass_complete'] and status['prepared'] == 2
    assert status['submission_supported'] is False
    external.assert_not_awaited()
    model.assert_not_awaited()


def test_cursor_resumes_without_overwriting_manual_or_automated_records(client, seeded):
    with Session() as db:
        configure(db)
        for rid in ('r1', 'r2'):
            db.get(Review, rid).text = 'Заказ не доставили'
            db.get(Review, rid).safety_critical = False
        manual = {'reason': 'other', 'text': 'Уже сохранённая жалоба продавца', 'revision': 8,
                  'status': 'pending', 'submitted': True}
        set_setting(db, 'review-complaint:r1', manual)
        job = Job(id='scan', kind=auto.KIND, status='running', result={'account_id': 'owner'})
        db.add(job)
        db.commit()
    auto.run_step('scan', current=100, batch_size=1)
    with Session() as db:
        job = db.get(Job, 'scan')
        assert job.status == 'queued' and job.result['processed'] == 1
        assert setting(db, auto.state_key('owner'))['cursor'] == 'r1'
        assert setting(db, 'review-complaint:r1') == manual
        job.status = 'running'
        db.commit()
    auto.run_step('scan', current=160, batch_size=1)
    with Session() as db:
        assert db.get(Job, 'scan').status == 'completed'
        initial = setting(db, 'review-complaint:r2')
        assert initial['revision'] == 1 and initial['status'] == 'draft'
        db.add(Job(id='repeat', kind=auto.KIND, status='running', result={'account_id': 'owner'}))
        db.commit()
    auto.run_step('repeat', current=4000)
    with Session() as db:
        assert setting(db, 'review-complaint:r2') == initial
        assert setting(db, 'review-complaint:r1') == manual
        assert db.get(Job, 'repeat').result['prepared'] == 0
        db.get(Review, 'r2').text = 'После доставки колодки скрипят'
        db.commit()
    detail = client.get('/reviews/r2/complaint').json()['draft']
    assert detail['auto_stale'] is True and detail['status'] == 'draft'
    assert client.put('/reviews/r2/complaint', json={'reason': 'unrelated',
        'evidence': '', 'text': initial['text'], 'revision': 0}).status_code == 409


def test_owner_pause_survives_restart_and_queued_job_rechecks_setting(client, seeded):
    with Session() as db:
        configure(db)
        db.get(Review, 'r1').text = 'Не доставили заказ'
        db.add(Job(id='queued-before-pause', kind=auto.KIND, status='queued',
                   result={'account_id': 'owner'}))
        db.commit()
    paused = client.patch('/review-complaints/automation', json={'enabled': False})
    assert paused.status_code == 200 and not paused.json()['active']
    asyncio.run(main.execute_job('queued-before-pause'))
    with Session() as db:
        assert db.get(Job, 'queued-before-pause').status == 'cancelled'
        assert setting(db, 'review-complaint:r1') is None
        assert not auto.enqueue(db, db.get(StoreProfile, 'owner'), setting(db, 'automation_schedule'), 10000000)
    resumed = client.patch('/review-complaints/automation', json={'enabled': True})
    assert resumed.status_code == 200 and resumed.json()['active']
    with Session() as db:
        set_setting(db, 'assistant_enabled', False)
        db.commit()
    status = client.get('/review-complaints/automation').json()
    assert status['enabled'] and not status['active']
    assert status['pause_reason'] == 'Ассистент выключен'


def test_automation_settings_control_explicit_wb_store_without_changing_schedule(client, seeded, monkeypatch):
    external = AsyncMock(side_effect=AssertionError('The complaint switch must not contact a marketplace'))
    monkeypatch.setattr('app.security.guard.request', external)
    with Session() as db:
        configure(db)
        db.add_all([StoreProfile(id='second-wb', name='Другой WB', provider='wb'),
                    StoreProfile(id='other-ozon', name='Ozon', provider='ozon')])
        db.add(Account(id='second-wb', encrypted_token='not-used-by-local-scanner'))
        set_setting(db, auto.config_key('second-wb'), {'enabled': False})
        set_setting(db, 'review-complaint:r1', {'status': 'draft', 'revision': 1, 'text': 'Existing draft'})
        db.commit()
        original = dict(setting(db, 'automation_schedule'))
    response = client.get('/settings/schedule')
    assert response.status_code == 200
    rows = {item['store_id']: item for item in response.json()['complaint_automation']}
    assert set(rows) == {'owner', 'second-wb'}
    assert rows['owner']['enabled'] and not rows['second-wb']['enabled']
    assert all(item['can_configure'] and not item['submission_supported'] for item in rows.values())
    selected = client.get('/stores').json()['active']
    assert selected == 'owner'
    response = client.patch('/review-complaints/automation', json={'store_id': 'second-wb', 'enabled': True})
    assert response.status_code == 200
    assert response.json()['store_id'] == 'second-wb'
    assert response.json()['active'] and response.json()['running']
    with Session() as db:
        job = db.scalar(select(Job).where(Job.kind == auto.KIND))
        assert job.result['account_id'] == 'second-wb' and job.status == 'queued'
        jid = job.id
        assert setting(db, 'automation_schedule') == original
        assert auto.desired(db, 'owner', original)
    response = client.patch('/review-complaints/automation', json={'store_id': 'second-wb', 'enabled': False})
    assert response.status_code == 200 and not response.json()['enabled']
    with Session() as db:
        assert db.get(Job, jid).status == 'cancelled'
        assert db.get(Job, jid).cancel_requested
        assert setting(db, 'automation_schedule') == original
        assert setting(db, 'review-complaint:r1')['text'] == 'Existing draft'
        assert auto.desired(db, 'owner', original)
    assert client.get('/stores').json()['active'] == selected
    assert client.get('/review-complaints/automation').json()['store_id'] == 'owner'
    assert client.get('/review-complaints/automation').json()['enabled']
    rows = {item['store_id']: item for item in client.get('/settings/schedule').json()['complaint_automation']}
    assert rows['owner']['enabled'] and not rows['second-wb']['enabled']
    assert client.patch('/review-complaints/automation', json={'store_id': 'other-ozon', 'enabled': True}).status_code == 400
    assert client.patch('/review-complaints/automation', json={'store_id': 'absent', 'enabled': True}).status_code == 404
    external.assert_not_awaited()


def test_enabling_complaints_during_global_pause_does_not_resume_other_tasks(client):
    with Session() as db:
        configure(db)
        schedule = {**setting(db, 'automation_schedule'), 'enabled': False}
        set_setting(db, 'automation_schedule', schedule)
        db.commit()
    assert client.patch('/review-complaints/automation', json={'enabled': False}).status_code == 200
    response = client.patch('/review-complaints/automation', json={'store_id': 'owner', 'enabled': True})
    assert response.status_code == 200
    assert response.json()['enabled'] and not response.json()['active']
    assert response.json()['pause_reason'] == 'Расписание автоматизации на паузе'
    with Session() as db:
        assert setting(db, 'automation_schedule') == schedule
        assert not db.scalar(select(Job).where(Job.kind == auto.KIND))


def test_automation_status_distinguishes_queued_first_scan_from_running(client, seeded):
    with Session() as db:
        configure(db)
        job = Job(id='first-scan-status', kind=auto.KIND, status='queued',
                  result={'account_id': 'owner'})
        db.add(job)
        db.commit()
    data = client.get('/review-complaints/automation').json()
    assert data['active'] and data['running']
    assert data['scan_status'] == 'queued' and data['scan_attempts'] == 0
    assert data['checked'] == 0 and not data['last_checked_at']
    with Session() as db:
        job = db.get(Job, 'first-scan-status')
        job.status, job.attempts = 'running', 1
        db.commit()
    data = client.get('/review-complaints/automation').json()
    assert data['scan_status'] == 'running' and data['scan_attempts'] == 1
    assert client.patch('/review-complaints/automation', json={'enabled': False}).json()['scan_status'] == 'paused'
