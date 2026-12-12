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
