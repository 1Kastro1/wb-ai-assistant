import asyncio
import time

import pytest
from sqlalchemy import select

from app import scheduled_publication
from app.db import Draft, Job, Review, ReviewLibraryAuditRow, Session, StoreProfile, set_setting
from app.review_context import STALE_CONTEXT, context_proof
from app.review_minions import enqueue
from test_scheduled_publication import enable, ready


@pytest.mark.parametrize('store', ['owner', 'oz'])
def test_stale_verified_review_wakes_existing_repair_worker(client, ready, store):
    enable(client, enabled=True, drafts_enabled=True, publication_questions=False)
    review_id = store + 'review'
    worker_id = 'review_minion:' + store
    with Session() as db:
        set_setting(db, 'review_minions_enabled', True)
        enqueue(db, db.get(StoreProfile, store))
        worker = db.get(Job, worker_id)
        worker.result = {**worker.result, 'retry_at': time.time() + 3600}
        review, draft = db.get(Review, review_id), db.get(Draft, review_id)
        draft.quality = {'passed': True, 'owner_rules': {
            'checked': True, 'passed': True, 'review_context_proof': context_proof(review, draft.text)}}
        db.add(ReviewLibraryAuditRow(job_id=worker_id, review_id=review_id, status='verified',
            verification_progress={'_minion_revision': draft.revision}))
        review.sections = {'supplement': 'После установки появился шум.'}
        expected_key = context_proof(review, draft.text)
        job_id = db.scalar(select(Job.id).where(Job.kind == scheduled_publication.KIND,
            Job.result['account_id'].as_string() == store))
        db.commit()

    asyncio.run(scheduled_publication.run_step(job_id))

    assert ready == []
    with Session() as db:
        assert db.get(Job, job_id).result['last_reason'] == STALE_CONTEXT
        audit = db.get(ReviewLibraryAuditRow, (worker_id, review_id))
        assert audit.status == 'handoff'
        assert audit.verification_progress['_context_handoff'] == expected_key
        state = db.get(Job, worker_id).result
        assert state['retry_at'] == 0
        assert state['handoff_at']


@pytest.mark.parametrize('stamp,expected', [
    ('2026-12-25T21:06:45.565Z', False),
    ('2026-12-26T00:06:45.566116+03:00', True),
    ('2026-12-26T00:06:45+03:00', False),
    ('2026-12-27T01:00:00Z', True),
    ('bad', False), ('2026-12-28T01:00:00', False)])
def test_resume_cutoff_uses_marketplace_time(stamp, expected):
    review = Review(marketplace='wb', created_at=stamp, received_at='2026-12-28T12:00:00Z')
    assert scheduled_publication._restore_window(review, {
        'publication_review_since': '2026-12-25T21:06:45.566116+00:00'}) is expected


def test_resume_does_not_promote_old_priority_or_test(client,ready):
    from app.db import setting
    from app.pending_canary import MARKER
    from app.editorial_trial import BLOCKED
    enable(client,enabled=True,publication_questions=False)
    with Session() as db:
        state = dict(setting(db,'automation_schedule'), publication_review_since='2026-12-26T00:00:00Z')
        review, draft = db.get(Review,'ownerreview'), db.get(Draft,'ownerreview')
        review.created_at = '2026-12-25T23:59:59Z'
        assert scheduled_publication.eligibility_reason(db,review,draft,state)==scheduled_publication.RESTORE_WINDOW
        review.created_at = '2026-12-27T00:00:00Z'
        draft.quality = {'passed':True, MARKER:{}}
        assert scheduled_publication.eligibility_reason(db,review,draft,state)==BLOCKED
        draft.quality = {'passed':True,'score':95}
        assert scheduled_publication.eligibility_reason(db,review,draft,state)==scheduled_publication.RESTORE_QUALITY
        assert ready==[]


def test_resume_pauses_after_verified_backlog_item(client,ready,monkeypatch):
    from app.db import setting
    enable(client,enabled=True,publication_questions=False)
    with Session() as db:
        state = dict(setting(db,'automation_schedule'), publication_review_since='2026-12-26T00:00:00Z',
                     publication_resume_at='2026-12-28T00:00:00Z')
        set_setting(db,'automation_schedule',state)
        db.get(Review,'ownerreview').created_at='2026-12-27T00:00:00Z'
        job_id=db.scalar(select(Job.id).where(Job.kind==scheduled_publication.KIND,
                          Job.result['account_id'].as_string()=='owner'))
        db.commit()
    monkeypatch.setattr(scheduled_publication,'eligibility_reason',lambda *_:'')
    start=time.time()
    asyncio.run(scheduled_publication.run_step(job_id))
    with Session() as db:
        job=db.get(Job,job_id)
        assert len(ready)==1
        assert job.status=='queued' and job.result['retry_at']>=start+scheduled_publication.RESTORE_PAUSE
