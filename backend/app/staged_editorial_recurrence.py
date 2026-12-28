"""Explicit staged-only recurring audit driver; NOT a registered worker.

One bounded page and one existing staged-model slice per invocation. All child
jobs are deliberately non-queueable by the normal worker. No publication,
normal draft edits, learning, settings or activation. A separate complete native
writer fence is required before any operational rollout.
"""
import time
from sqlalchemy import select,text
from . import unpublished_draft_triage as triage
from .db import Draft,Job,Review,ReviewLibraryAuditRow,StoreProfile,User

VERSION='staged-editorial-recurrence-v1'
KIND='offline_staged_editorial_recurrence_v1'
PAGE_SIZE=12


def _begin(db):
    if db.bind.dialect.name=='sqlite':
        if db.in_transaction():raise ValueError('fresh isolated transaction required')
        db.execute(text('BEGIN IMMEDIATE'))


def _select_store(db,actor,account):
    store=db.scalar(select(StoreProfile).where(StoreProfile.id==account).with_for_update().execution_options(populate_existing=True))
    owner=db.get(User,actor)
    if not store or store.provider not in triage.MARKETS or not owner or not owner.enabled or owner.role!='owner':return None
    return store


def parent_id(account_id,release_sha=None):
    data=[VERSION,account_id] if release_sha is None else [VERSION,account_id,release_sha]
    return 'editorial-recurrence-'+triage.digest(data)[:28]


def _enroll_page(db,actor_id,account_id,*,skip_current=False,release_sha=None):
    _begin(db)
    store=_select_store(db,actor_id,account_id)
    if not store:return None
    identifier=parent_id(store.id,release_sha)
    parent=db.get(Job,identifier)
    if not parent:
        parent=Job(id=identifier,kind=KIND,status='staged',max_attempts=1,
            result={'account_id':store.id,'marketplace':store.provider,'requested_by':actor_id,'cursor':'','sweeps':0,'release_sha':release_sha})
        db.add(parent);db.flush()
    state=parent.result or {}
    if (parent.kind!=KIND or parent.status!='staged' or parent.cancel_requested or state.get('requested_by')!=actor_id
            or state.get('account_id')!=store.id or state.get('marketplace')!=store.provider or state.get('release_sha')!=release_sha):return None
    cursor=state.get('cursor','')
    if not isinstance(cursor,str):return None
    ids=list(db.scalars(select(Review.id).join(Draft,Draft.review_id==Review.id).where(
        Review.wb_account_id==store.id,Review.marketplace==store.provider,Review.is_answered==False,Review.id>cursor)
        .order_by(Review.id).limit(PAGE_SIZE)))
    created=0
    for rid in ids:
        r,d=triage._get_pair(db,rid)
        reason,ctx=triage._guarded_context(db,r,d,store.id)
        if reason or not ctx:continue
        if skip_current:
            from .editorial_audit_gate import scope,issue
            active,auth=scope(db,r)
            if active!='on' or auth.get('release_sha')!=release_sha or not issue(db,r,d):continue
        snapshot=ctx[3]
        # Same exact input has one durable child and terminal result even across
        # crashes, retries or subsequent sweeps. Never overwrite old diagnostics.
        jid='editorial-staged-'+triage.digest([VERSION,identifier,store.id,rid,snapshot])[:48]
        if db.get(Job,jid):continue
        db.add(Job(id=jid,kind=triage.KIND,status='staged',max_attempts=1,
            result={'account_id':store.id,'marketplace':store.provider,'requested_by':actor_id,'recurrence_id':identifier,'release_sha':release_sha,'total':1}))
        db.add(ReviewLibraryAuditRow(job_id=jid,review_id=rid,status='queued',input_key=snapshot,
            verification_progress={'snapshot':snapshot}))
        created+=1
    parent.result={**state,'cursor':ids[-1] if ids else '',
        'sweeps':int(state.get('sweeps',0))+int(not ids)}
    db.flush()
    # Oldest-served ready row first, with deterministic tie-breaker. Pending
    # delayed groups never hide a later ready review; frozen terminal rows
    # never enter this query. The existing per-review generation lease applies.
    work=db.scalar(select(Job.id).join(ReviewLibraryAuditRow,ReviewLibraryAuditRow.job_id==Job.id).where(
        Job.kind==triage.KIND,Job.status=='staged',Job.cancel_requested==False,
        Job.result['recurrence_id'].as_string()==identifier,ReviewLibraryAuditRow.status.in_(triage.WORK),
        ReviewLibraryAuditRow.retry_at<=time.time()).order_by(ReviewLibraryAuditRow.updated_at,ReviewLibraryAuditRow.review_id,Job.id).limit(1))
    db.commit()
    return {'parent':identifier,'scanned':len(ids),'enrolled':created,'work':work,'sweep_complete':not ids}


async def tick(actor_id,account_id,session_factory,ports,*,skip_current=False,release_sha=None):
    if not isinstance(ports,triage.ModelPorts):raise ValueError('Explicit local/offline model ports required')
    with session_factory() as db:result=_enroll_page(db,actor_id,account_id,skip_current=skip_current,release_sha=release_sha)
    if not result:return {'state':'inactive'}
    if not result['work']:return {**result,'state':'waiting'}
    state=await triage.step(result['work'],session_factory,ports)
    return {**result,'state':state}
