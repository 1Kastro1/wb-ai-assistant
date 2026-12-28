"""Existing schedule and worker entrypoints; tests use synthetic local mocks."""
import asyncio,time
import pytest
from unittest.mock import AsyncMock
from sqlalchemy import select
from app import main,editorial_runtime as runtime,editorial_audit_gate as gate,unpublished_draft_triage as triage
from app.db import Session,Job,Draft,ReviewLibraryAuditRow,EditorialAuditReceipt,Publication,Action,Setting,StoreProfile,set_setting
from test_unpublished_draft_triage import seed,draft_state
from test_editorial_audit_gate import fake_model_and_provider,pinned_synthetic_release,activate_synthetic


@pytest.fixture(autouse=True)
def explicit_worker(monkeypatch):
    # Exercise actual schedule enqueue and actual execute_job, but prevent the
    # HTTP response's background task from consuming unrelated synthetic jobs.
    monkeypatch.setattr(main,'run_job_queue',AsyncMock())


def schedule(client):
    result=client.patch('/settings/schedule',json={'enabled':True,'drafts_enabled':True,'publication_enabled':False})
    assert result.status_code==200,result.text


def worker_id():
    with Session() as db:return db.scalar(select(Job.id).where(Job.kind==runtime.KIND))


def run(jid):
    asyncio.run(main.execute_job(jid))
    with Session() as db:return db.get(Job,jid).result.get('last_editorial_state')


def test_actual_schedule_default_off_no_editorial_worker_or_draft_change(client,fake_model_and_provider):
    actor,account=seed(client);before=draft_state();schedule(client)
    assert worker_id() is None and draft_state()==before
    assert fake_model_and_provider==[]


def test_actual_schedule_and_dispatcher_recurrence_promotes_once_without_enabling_publication(client,fake_model_and_provider):
    actor,account=seed(client);activate_synthetic(actor,account);before=draft_state();schedule(client);jid=worker_id();assert jid
    assert run(jid)=='pending'
    assert run(jid)=='verified_proposal'
    assert draft_state()==before
    assert run(jid)=='applied'
    after=draft_state();assert after[4]==before[4]+1 and 'что именно' in after[1]
    for _ in range(5):assert run(jid)=='waiting'
    assert after==draft_state()
    with Session() as db:
        assert len(list(db.scalars(select(EditorialAuditReceipt))))==1
        assert len(list(db.scalars(select(ReviewLibraryAuditRow).where(ReviewLibraryAuditRow.review_id=='r'))))==1
        assert db.scalar(select(Publication.id)) is None and db.scalar(select(Action.id).where(Action.kind=='publish')) is None
        assert db.get(Setting,'automation_schedule').value['publication_enabled'] is False
    assert fake_model_and_provider==[]


def test_removed_optin_stops_routine_even_after_verified_stage(client,fake_model_and_provider):
    actor,account=seed(client);activate_synthetic(actor,account);before=draft_state();schedule(client);jid=worker_id();assert jid
    assert run(jid)=='pending' and run(jid)=='verified_proposal'
    with Session() as db:db.delete(db.get(Setting,gate.KEY));db.commit()
    run(jid)
    with Session() as db:
        assert db.scalar(select(EditorialAuditReceipt.id)) is None
        assert 'приостановлена' in db.get(Job,jid).result['message']
    assert before==draft_state() and fake_model_and_provider==[]
