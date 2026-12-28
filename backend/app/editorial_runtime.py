"""Default-off ordinary worker registration for the additional editorial gate.

No new publication endpoint, settings mutation, activation or model egress.
A current opt-in record only enrolls one bounded review work lane. Promotion
uses the same exact receipt gate and existing normal delivery handoff.
"""
import time
from types import SimpleNamespace
from sqlalchemy import select
from . import editorial_audit_gate as gate,unpublished_draft_triage as triage,staged_editorial_recurrence as cycle
from .db import Job,Review,ReviewLibraryAuditRow,StoreProfile,Setting,setting,now

KIND='editorial_checked_drafts'
POLL_SECONDS=30
IDLE_SECONDS=120


def _authorization(db,store,schedule):
    from .automation_schedule import review_preparation_enabled
    if not store or store.provider not in triage.MARKETS or not review_preparation_enabled(db,schedule) or setting(db,'safe_mode',False):return None
    state,value=gate.scope(db,SimpleNamespace(marketplace=store.provider,wb_account_id=store.id))
    return value if state=='on' else None


def enqueue(db,store,schedule,current):
    auth=_authorization(db,store,schedule)
    if not auth:return False
    jid='editorial-runtime-'+triage.digest([gate.VERSION,store.id,auth['release_sha']])[:32]
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    insert=sqlite_insert if db.bind.dialect.name=='sqlite' else pg_insert
    result=db.execute(insert(Job).values(id=jid,kind=KIND,status='queued',max_attempts=3,priority=150,
        result={'account_id':store.id,'marketplace':store.provider,'requested_by':auth['owner_id'],
                'release_sha':auth['release_sha'],'retry_at':current}).on_conflict_do_nothing(index_elements=['id']).returning(Job.id))
    return result.scalar_one_or_none() is not None


def _next_proposal(db,actor,store,release):
    parent=cycle.parent_id(store.id,release)
    rows=db.execute(select(Job.id,ReviewLibraryAuditRow.review_id).join(ReviewLibraryAuditRow,ReviewLibraryAuditRow.job_id==Job.id)
        .where(Job.kind==triage.KIND,Job.result['recurrence_id'].as_string()==parent,
            Job.result['requested_by'].as_string()==actor,Job.cancel_requested==False,
            ReviewLibraryAuditRow.status.in_(('verified_original','verified_proposal')),ReviewLibraryAuditRow.retry_at<=time.time())
        .order_by(ReviewLibraryAuditRow.updated_at,ReviewLibraryAuditRow.review_id,Job.id).limit(1)).first()
    return tuple(rows) if rows else None


async def run_step(job_id,session_factory,ports=None):
    with session_factory() as db:
        job=db.get(Job,job_id)
        if not job or job.kind!=KIND or job.cancel_requested:return
        store=db.get(StoreProfile,job.result.get('account_id'))
        auth=_authorization(db,store,setting(db,'automation_schedule',{}))
        actor=job.result.get('requested_by')
        if not auth or auth['owner_id']!=actor or auth['release_sha']!=job.result.get('release_sha'):
            job.status='queued';job.result={**job.result,'retry_at':time.time()+IDLE_SECONDS,'message':'Автоматическая проверка ответов приостановлена'};db.commit();return
        release=auth['release_sha'];proposal=_next_proposal(db,actor,store,release);account=store.id
    if proposal:
        jid,rid=proposal
        state=await gate.promote_verified(jid,rid,session_factory,handoff=True,routine=True)
        # Never rewrite a staged terminal proof. Retire only the selection
        # state, keep its original candidate, proof and exact input forever.
        if state not in ('applied','already_applied'):
            with session_factory() as db:
                row=db.scalar(select(ReviewLibraryAuditRow).where(ReviewLibraryAuditRow.job_id==jid,
                    ReviewLibraryAuditRow.review_id==rid).with_for_update().execution_options(populate_existing=True))
                if row and row.status in ('verified_original','verified_proposal'):
                    if state in ('busy','disabled'):row.retry_at=time.time()+POLL_SECONDS
                    else:
                        row.status='held';row.verification_progress={**(row.verification_progress or {}),'promotion_result':state}
                    row.updated_at=now();db.commit()
    else:
        ports=ports or triage.ModelPorts(triage.primary,triage.local_writer,triage.independent)
        outcome=await cycle.tick(actor,account,session_factory,ports,skip_current=True,release_sha=release)
        state=outcome['state']
    with session_factory() as db:
        job=db.scalar(select(Job).where(Job.id==job_id).with_for_update().execution_options(populate_existing=True))
        if not job:return
        if job.cancel_requested:job.status='cancelled'
        else:
            job.status='queued';job.result={**job.result,'retry_at':time.time()+(IDLE_SECONDS if state in ('waiting','inactive') else POLL_SECONDS),
              'last_editorial_state':state,'message':'Автоматическая проверка черновиков продолжается'}
        db.commit()
