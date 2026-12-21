import asyncio
import time
from unittest.mock import AsyncMock

import pytest

from app import import_recovery, main, notification_center
from app.db import Account, Job, Session, setting, set_setting
from app.queue_policy import next_job


def setup_job(kind='reviews', *, scheduled=True):
    with Session() as db:
        db.merge(Account(id='owner', encrypted_token='synthetic-account'))
        set_setting(db, 'automation_schedule', {'enabled': True})
        db.add(Job(id='import-under-test', kind=kind, max_attempts=1,
                   result={'account_id': 'owner', 'scheduled': scheduled, 'checkpoint': {'processed': 25}}))
        db.commit()


def make_due():
    with Session() as db:
        job = db.get(Job, 'import-under-test')
        job.result = {**job.result, 'retry_at': 0}
        db.commit()


@pytest.mark.parametrize('kind', import_recovery.IMPORT_KINDS)
def test_scheduled_import_recovers_quietly_without_blocking_another_store(client, monkeypatch, kind):
    setup_job(kind)
    sync = AsyncMock(side_effect=[ValueError('wb: HTTP 503. Временно недоступен.'), 2])
    monkeypatch.setattr(main, 'provider_for', lambda _: type('Provider', (), {'sync_' + kind: sync})())
    before = time.time()
    asyncio.run(main.execute_job('import-under-test'))
    with Session() as db:
        job = db.get(Job, 'import-under-test')
        assert job.status == 'queued'
        assert job.result['retry_at'] >= before + 15 * 60
        assert 'checkpoint' not in job.result
        assert notification_center.pending_telegram(db) == []
        db.add(Job(id='other-store', kind=kind, result={'account_id': 'different'}))
        db.commit()
        assert next_job(db, (kind,)).id == 'other-store'
    asyncio.run(main.execute_job('import-under-test'))
    assert sync.await_count == 1
    make_due()
    asyncio.run(main.execute_job('import-under-test'))
    with Session() as db:
        job = db.get(Job, 'import-under-test')
        assert job.status == 'completed' and job.result['processed'] == 2
        assert notification_center.snapshot(db, 'owner')['items'] == []
    assert sync.await_count == 2
    assert sync.await_args_list[0].kwargs['resume'] == {'processed': 25}
    assert sync.await_args_list[1].kwargs['resume'] == {}


def test_exhausted_recovery_notifies_once_after_all_three_delays(client, monkeypatch):
    setup_job()
    sync = AsyncMock(side_effect=ValueError('wb: HTTP 429. Превышен лимит запросов.'))
    monkeypatch.setattr(main, 'provider_for', lambda _: type('Provider', (), {'sync_reviews': sync})())
    for attempt, delay in enumerate(import_recovery.BACKOFF_SECONDS, start=1):
        before = time.time()
        asyncio.run(main.execute_job('import-under-test'))
        with Session() as db:
            job = db.get(Job, 'import-under-test')
            assert job.result['retry_at'] >= before + delay
            assert job.result['import_recovery_attempts'] == attempt
            assert notification_center.pending_telegram(db) == []
        make_due()
    asyncio.run(main.execute_job('import-under-test'))
    asyncio.run(main.execute_job('import-under-test'))
    with Session() as db:
        job = db.get(Job, 'import-under-test')
        assert job.status == 'failed' and sync.await_count == 4
        alerts = notification_center.pending_telegram(db)
        assert [row['kind'] for row in alerts] == ['incident:job:reviews']
        assert alerts[0]['store_id'] == 'owner'


@pytest.mark.parametrize('status', (401, 403))
def test_scheduled_access_denial_does_not_spend_retry_budget(client, monkeypatch, status):
    setup_job()
    with Session() as db:
        db.get(Job, 'import-under-test').max_attempts = 5
        db.commit()
    sync = AsyncMock(side_effect=ValueError(f'wb: HTTP {status}. Проверьте ключ и права доступа.'))
    monkeypatch.setattr(main, 'provider_for', lambda _: type('Provider', (), {'sync_reviews': sync})())
    asyncio.run(main.execute_job('import-under-test'))
    with Session() as db:
        assert db.get(Job, 'import-under-test').status == 'failed'
        alerts = notification_center.pending_telegram(db)
        assert len(alerts) == 1 and 'отклонил доступ' in alerts[0]['title']
    assert sync.await_count == 1


@pytest.mark.parametrize('stop', ('schedule', 'reviews', 'disconnect', 'cancel'))
def test_deferred_import_respects_user_changes(client, monkeypatch, stop):
    setup_job()
    sync = AsyncMock(side_effect=ValueError('wb: HTTP 502. Временно недоступен.'))
    monkeypatch.setattr(main, 'provider_for', lambda _: type('Provider', (), {'sync_reviews': sync})())
    asyncio.run(main.execute_job('import-under-test'))
    make_due()
    with Session() as db:
        schedule = setting(db, 'automation_schedule')
        if stop == 'disconnect':
            db.delete(db.get(Account, 'owner'))
        elif stop == 'cancel':
            db.get(Job, 'import-under-test').cancel_requested = True
        else:
            set_setting(db, 'automation_schedule', {**schedule, 'enabled': stop != 'schedule',
                                                    'reviews_sync_enabled': False})
        db.commit()
    asyncio.run(main.execute_job('import-under-test'))
    with Session() as db:
        assert db.get(Job, 'import-under-test').status == 'cancelled'
        assert not notification_center.pending_telegram(db)
    assert sync.await_count == 1


def test_manual_import_does_not_create_long_automatic_recovery(client, monkeypatch):
    setup_job(scheduled=False)
    sync = AsyncMock(side_effect=ValueError('wb: HTTP 503. Временно недоступен.'))
    monkeypatch.setattr(main, 'provider_for', lambda _: type('Provider', (), {'sync_reviews': sync})())
    asyncio.run(main.execute_job('import-under-test'))
    with Session() as db:
        assert db.get(Job, 'import-under-test').status == 'failed'
        assert 'import_recovery_attempts' not in db.get(Job, 'import-under-test').result
