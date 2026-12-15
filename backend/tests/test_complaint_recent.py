import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app import complaint_agent as agent, complaint_automation as auto
from app.complaint_recent import recent_query, utc_timestamp, RECENT_WINDOW_SECONDS
from app.db import Job, Review, Session, setting, set_setting
from test_complaint_automation import configure

CURRENT = 1_800_000_000
JOB = 'recent-complaint-test'


def add_review(db, review_id, received_at, text='Заказ не доставили', **overrides):
    data = {'id': review_id, 'wb_review_id': review_id, 'wb_account_id': 'owner',
            'product_id': 'p1', 'rating': 1, 'text': text, 'received_at': received_at}
    data.update(overrides)
    db.add(Review(**data))


def seed_recent(db):
    configure(db)
    old = utc_timestamp(CURRENT - RECENT_WINDOW_SECONDS - 60)
    # The existing four fixture reviews form a small archive.
    for review_id in ('r1', 'r2', 'r3', 'r4'):
        row = db.get(Review, review_id)
        row.received_at = old
    row = db.get(Review, 'r2')
    row.text, row.sections, row.safety_critical, row.rating = 'Заказ не доставили', {}, False, 1
    receipt = utc_timestamp(CURRENT - 60)
    add_review(db, 'z-fresh-a', receipt, 'Доставку перенесли')
    add_review(db, 'z-fresh-b', receipt)
    add_review(db, 'z-foreign', receipt, wb_account_id='another')
    add_review(db, 'z-ozon', receipt, marketplace='ozon')
    add_review(db, 'z-future', utc_timestamp(CURRENT + 3600))
    add_review(db, 'z-old', old)
    add_review(db, 'z-legacy', '')
    db.add(Job(id=JOB, kind=auto.KIND, status='running', result={'account_id': 'owner'}))
    db.commit()


def restart(db):
    job = db.get(Job, JOB)
    assert job.status == 'queued'
    job.status = 'running'
    db.commit()


def test_recent_query_is_bounded_and_resumes_equal_timestamps(client, seeded):
    with Session() as db:
        seed_recent(db)
        rows = list(db.scalars(recent_query('owner', {}, CURRENT, 1)))
        assert [row.id for row in rows] == ['z-fresh-a']
        state = {'recent_cursor_at': rows[0].received_at, 'recent_cursor_id': rows[0].id}
        assert [row.id for row in db.scalars(recent_query('owner', state, CURRENT, 100))] == ['z-fresh-b']
        state['recent_cursor_id'] = 'z-fresh-b'
        assert list(db.scalars(recent_query('owner', state, CURRENT, 100))) == []


def test_fresh_reviews_alternate_with_archive_without_inflating_counts(client, seeded, monkeypatch):
    monkeypatch.setattr(agent, 'MODEL', 'qwen3:4b')
    verifier = AsyncMock(return_value={'state': 'accepted', 'models': auto.model_signature()})
    monkeypatch.setattr(agent, 'verify', verifier)
    external = AsyncMock(side_effect=AssertionError('No remote marketplace request'))
    monkeypatch.setattr('app.security.guard.request', external)
    with Session() as db:
        seed_recent(db)

    asyncio.run(auto.run_step_with_models(JOB, current=CURRENT, batch_size=1))
    with Session() as db:
        state = setting(db, auto.state_key('owner'))
        assert state['cursor'] == 'r1' and state['checked'] == 1
        assert state['last_lane'] == 'archive'
        restart(db)

    asyncio.run(auto.run_step_with_models(JOB, current=CURRENT + 60, batch_size=1))
    with Session() as db:
        state = setting(db, auto.state_key('owner'))
        assert state['cursor'] == 'r1' and state['checked'] == 1 and state['prepared'] == 0
        assert state['recent_cursor_id'] == 'z-fresh-a'
        assert state['recent_scan']['prepared'] == 1
        assert state['recent_scan']['reviewed_ai'] == 1
        assert setting(db, 'review-complaint:z-fresh-a')['verification'] == 'two_models'
        assert setting(db, 'review-complaint:r2') is None
        assert setting(db, 'review-complaint:z-fresh-b') is None
        assert db.get(Job, JOB).result['checked'] == 1
        restart(db)

    asyncio.run(auto.run_step_with_models(JOB, current=CURRENT + 120, batch_size=1))
    with Session() as db:
        state = setting(db, auto.state_key('owner'))
        assert state['cursor'] == 'r2' and state['checked'] == 2 and state['prepared'] == 1
        assert state['last_lane'] == 'archive'
        assert setting(db, 'review-complaint:r2')['verification'] == 'exact_rule'
        restart(db)

    asyncio.run(auto.run_step_with_models(JOB, current=CURRENT + 180, batch_size=1))
    with Session() as db:
        state = setting(db, auto.state_key('owner'))
        assert state['cursor'] == 'r2' and state['checked'] == 2 and state['prepared'] == 1
        assert state['recent_cursor_id'] == 'z-fresh-b'
        assert state['recent_scan']['prepared'] == 1 and state['recent_scan']['reviewed_ai'] == 0
        for review_id in ('z-foreign', 'z-ozon', 'z-future', 'z-old', 'z-legacy'):
            assert setting(db, 'review-complaint:' + review_id) is None
        assert setting(db, 'review-complaint:z-fresh-b')['submitted'] is False
    assert verifier.await_count == 1
    external.assert_not_awaited()
    status = client.get('/review-complaints/automation').json()
    assert status['recent_scan']['checked'] == 1 and status['checked'] == 2


@pytest.mark.parametrize('change', ['pause', 'text', 'manual'])
def test_fresh_candidate_rechecks_pause_and_evidence_and_preserves_manual_edits(client, seeded, monkeypatch, change):
    monkeypatch.setattr(agent, 'MODEL', 'qwen3:4b')
    with Session() as db:
        seed_recent(db)
        set_setting(db, auto.state_key('owner'), {'cursor': 'r1', 'checked': 1, 'last_lane': 'archive'})
        db.commit()

    manual = {'reason': 'other', 'status': 'draft', 'revision': 7, 'text': 'Ручной черновик'}
    async def verify(work):
        assert work['id'] == 'z-fresh-a'
        with Session() as db:
            if change == 'pause':
                set_setting(db, auto.config_key('owner'), {'enabled': False})
            elif change == 'text':
                db.get(Review, 'z-fresh-a').text = 'Товар сломан'
            else:
                set_setting(db, 'review-complaint:z-fresh-a', manual)
            db.commit()
        return {'state': 'accepted', 'models': auto.model_signature()}

    monkeypatch.setattr(agent, 'verify', verify)
    asyncio.run(auto.run_step_with_models(JOB, current=CURRENT, batch_size=1))
    with Session() as db:
        draft = setting(db, 'review-complaint:z-fresh-a')
        assert draft == manual if change == 'manual' else draft is None
        state = setting(db, auto.state_key('owner'))
        assert state['cursor'] == 'r1' and state['checked'] == 1
        assert db.get(Job, JOB).status == ('cancelled' if change == 'pause' else 'queued')


def test_empty_recent_lane_continues_archive_on_same_turn(client, seeded, monkeypatch):
    verify = AsyncMock(side_effect=AssertionError('Archive exact rule needs no AI'))
    monkeypatch.setattr(agent, 'verify', verify)
    with Session() as db:
        seed_recent(db)
        set_setting(db, auto.state_key('owner'), {
            'cursor': 'r1', 'checked': 1, 'last_lane': 'archive',
            'recent_cursor_at': utc_timestamp(CURRENT - 60),
            'recent_cursor_id': 'z-fresh-b',
        })
        db.commit()
    asyncio.run(auto.run_step_with_models(JOB, current=CURRENT, batch_size=1))
    with Session() as db:
        state = setting(db, auto.state_key('owner'))
        assert state['cursor'] == 'r2' and state['checked'] == 2
        assert state['last_lane'] == 'archive'
        assert setting(db, 'review-complaint:r2')['verification'] == 'exact_rule'
    verify.assert_not_awaited()
