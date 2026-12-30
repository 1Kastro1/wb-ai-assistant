from datetime import datetime, timedelta, timezone

import pytest

from app.db import Job, Session
from app.queue_policy import next_job


def at(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


@pytest.mark.parametrize('handoff', [False, True])
def test_unserved_complaint_scan_gets_turn_ahead_of_archive_backlog(client, handoff):
    with Session() as db:
        # Reproduce the incident: older policy scans and a never-started
        # complaint job remain queued. Continuous handoff must not bury it.
        db.add_all(Job(id=f'old-check-{i}', kind='draft_recheck', created_at=at(1440),
                       result={'target_revision': 1}) for i in range(120))
        db.add(Job(id='complaints', kind='review_complaint_scan',
                   created_at=at(6), priority=600, result={'account_id': 'owner'}))
        if handoff:
            db.add(Job(id='minion', kind='review_minion', created_at=at(10),
                       result={'handoff_at': at(1)}))
            db.add(Job(id='fresh', kind='drafts', created_at=at(8),
                       result={'fresh_reviews': True}))
        db.commit()
        job = next_job(db)
        assert job.id == 'complaints' and job.attempts == 0
        # A committed slice releases the reserved turn, even though the
        # complaint job remains queued for the next page.
        job.result = {**job.result, 'last_served_at': at(0)}
        db.commit()
        assert next_job(db).id != 'complaints'
        # The next overdue slice can use the same bounded reserve.
        job.result = {**job.result, 'last_served_at': at(6)}
        db.commit()
        assert next_job(db).id == 'complaints'


def test_complaint_reserve_respects_manual_approved_send_and_backoff(client):
    with Session() as db:
        db.add_all([
            Job(id='complaints', kind='review_complaint_scan', created_at=at(60)),
            Job(id='manual', kind='single_draft', created_at=at(2)),
            Job(id='minion', kind='review_minion', created_at=at(1), result={'handoff_at': at(1)}),
            Job(id='send', kind='publication_reconcile', created_at=at(3)),
        ])
        db.commit()
        for _ in range(2):
            job = next_job(db)
            assert job.id in ('manual', 'send')
            job.status = 'completed'
            db.commit()
        assert next_job(db).id == 'complaints'
        complaint = db.get(Job, 'complaints')
        complaint.result = {'retry_at': 4102444800}
        db.commit()
        assert next_job(db).id == 'minion'
        complaint.result = {}
        complaint.cancel_requested = True
        db.commit()
        assert next_job(db).id == 'minion'


@pytest.mark.parametrize('state', ['absent', 'recent', 'delayed', 'cancelled', 'running'])
def test_non_due_complaint_does_not_change_oldest_served_order(client, state):
    with Session() as db:
        db.add_all([
            Job(id='old-import', kind='reviews', created_at=at(1440),
                result={'checkpoint': {'processed': 51100}}),
            Job(id='reconcile', kind='publication_reconcile', created_at=at(6)),
            Job(id='old-check', kind='draft_recheck', created_at=at(7),
                result={'policy_scan': True}),
        ])
        if state != 'absent':
            db.add(Job(id='complaints', kind='review_complaint_scan',
                       created_at=at(60),
                       status='running' if state == 'running' else 'queued',
                       cancel_requested=state == 'cancelled',
                       result=({'retry_at': 4102444800} if state == 'delayed'
                               else {'last_served_at': at(1)} if state == 'recent' else {})))
        db.commit()
        job = next_job(db)
        assert job.id == 'old-import'
        assert job.result['checkpoint'] == {'processed': 51100}


def manual_result(*, requested, served=None):
    result = {'manual_check':True, 'check_only':True, 'retry_draft_id':'d', 'target_revision':1}
    if requested is not None:
        result['requested_check_at'] = requested
    if served is not None:
        result['last_served_at'] = served
    return result


@pytest.mark.parametrize('legacy', [False, True])
def test_manual_continuations_cannot_permanently_veto_complaint_slice(client, legacy):
    with Session() as db:
        db.add(Job(id='complaints', kind='review_complaint_scan', created_at=at(120),
                   result={'last_served_at':at(90), 'cursor':7300}))
        for i in range(25):
            db.add(Job(id=f'manual-{i}', kind='draft_recheck', created_at=at(200),
                result=manual_result(requested=None if legacy else at(180), served=at(1))))
        db.commit()
        for _ in range(3):
            job = next_job(db)
            assert job.id == 'complaints' and job.result['cursor'] == 7300
            # A scanner page completes, so manual checks regain their normal
            # lane. Simulate progress on another manual continuation.
            job.result = {**job.result, 'last_served_at':at(0)}
            db.commit()
            manual = next_job(db)
            assert manual.id.startswith('manual-') and manual.result['manual_check']
            manual.result = {**manual.result, 'last_served_at':at(0)}
            job.result = {**job.result, 'last_served_at':at(6)}
            db.commit()


@pytest.mark.parametrize('mode', ['first', 'repeat', 'legacy', 'direct'])
def test_unserved_click_stays_ahead_then_releases_reserve(client, mode):
    with Session() as db:
        db.add(Job(id='complaints',kind='review_complaint_scan',created_at=at(60)))
        result = manual_result(requested=at(1), served=at(10) if mode=='repeat' else None)
        if mode=='legacy': result.pop('requested_check_at')
        db.add(Job(id='direct',kind='single_draft' if mode=='direct' else 'draft_recheck',
                   created_at=at(20),result=result))
        db.commit()
        assert next_job(db).id == 'direct'
        direct=db.get(Job,'direct')
        if mode == 'direct': direct.status='completed'
        else: direct.result={**direct.result,'last_served_at':at(0)}
        db.commit()
        assert next_job(db).id == 'complaints'


def test_aged_confirmed_send_precedes_complaint_despite_manual_continuation(client):
    with Session() as db:
        db.add_all([Job(id='complaints',kind='review_complaint_scan',created_at=at(120)),
                    Job(id='manual',kind='draft_recheck',created_at=at(180),
                        result=manual_result(requested=at(180),served=at(1))),
                    Job(id='send',kind='publication_reconcile',created_at=at(3))])
        db.commit()
        assert next_job(db).id=='send'
        db.get(Job,'send').status='completed'
        db.commit()
        assert next_job(db).id=='complaints'
