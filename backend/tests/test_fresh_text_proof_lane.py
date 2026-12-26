"""A continuously expedited generation/handoff lane must not strand new proofs."""
from datetime import timedelta
import time
from app.db import Draft, Job, Publication, GenerationClaim, Session
from app import queue_policy
from test_recent_targeted_queue import populate


def pending(draft, groups=0):
    draft.quality={'passed':False,'owner_rules':{'checked':False,'passed':False,
        'technical_error':False,'continuation':True,'retryable':True,
        'verified_groups':groups,'semantic_groups':5}}


def saturated(db, current, store):
    # Fresh generation waits while repeated minion/handoff slices make
    # background_recent true (the existing archive turn is used by a minion).
    gen=Job(id=store+'fresh',kind='drafts',created_at=(current-timedelta(minutes=20)).isoformat(),
        priority=250,result={'account_id':store,'fresh_reviews':True,'scheduled':True,'archive':False})
    minion=Job(id=store+'handoff',kind='review_minion',created_at=(current-timedelta(days=1)).isoformat(),
        result={'account_id':store,'handoff_at':current.isoformat(),'last_served_at':current.isoformat()})
    db.add_all([gen,minion]);db.flush()
    return gen,minion


def assert_saturated_fresh_proof(db, count=7006):
    current,store,old,(job,review,draft),target=populate(db,prefix='fresh-proof-',count=count)
    # Match the observed queue age distribution: about 572 current-week
    # target jobs (including this exact one), the rest remain older. The
    # current-week old-review jobs must not satisfy the recent receipt guard.
    for i, stale in enumerate(old):
        stale.created_at=(current-timedelta(minutes=(20+i) if i<571 else (8*24*60+i))).isoformat()
    pending(draft); gen,minion=saturated(db,current,store)
    sync=Job(id=store+'sync',kind='reviews',created_at=(current-timedelta(days=2)).isoformat(),
        result={'account_id':store,'checkpoint':{'done':3}})
    db.add(sync);db.flush()
    # Source-level reproduction: the original comparison never chooses the
    # targeted lane while the fresh/handoff expedited bands remain active.
    reserve=queue_policy.reserve_fresh_text_check
    try:
        queue_policy.reserve_fresh_text_check=lambda *args:None
        for _ in range(3):
            baseline=queue_policy.next_job(db,account_ids=[store]);assert baseline.id in (gen.id,minion.id)
            baseline.result={**baseline.result,'last_served_at':current.isoformat()};db.flush()
    finally:
        queue_policy.reserve_fresh_text_check=reserve
    # A five-group current proof gets a bounded turn. Simulate exactly what
    # the verifier/dispatcher persists, not an actual model or publication.
    for i in range(5):
        assert queue_policy.next_job(db,account_ids=[store]).id==job.id
        job.result={**job.result,'last_served_at':current.isoformat(),'check_retries':0}
        if i==4:
            job.status='completed'; draft.quality={'passed':True,'owner_rules':{
                'checked':True,'passed':True,'verified_groups':5,'semantic_groups':5}}
        else:
            pending(draft,i+1)
        db.flush()
        selected=queue_policy.next_job(db,account_ids=[store]);assert selected.id in (gen.id,minion.id,sync.id)
        # The independent I/O lane remains selectable, even if a model slice
        # lasts several minutes. Its original cursor survives the test.
        io=queue_policy.next_job(db,('reviews','products','questions'),account_ids=[store])
        assert io.id==sync.id and io.result['checkpoint']=={'done':3}
        selected.result={**selected.result,'last_served_at':current.isoformat()}
        job.result={**job.result,'last_served_at':(current-timedelta(seconds=61)).isoformat()}
        db.flush()
    assert all(j.status=='queued' for j in old)
    assert all('last_served_at' not in j.result for j in old)
    assert queue_policy.next_job(db,account_ids=[store]).id in (gen.id,minion.id,sync.id,*[j.id for j in old])


def test_fresh_proof_reserved_under_saturated_model_queue():
    with Session() as db:
        assert_saturated_fresh_proof(db)


def test_reserved_lane_rejects_noncurrent_unready_and_protected_drafts():
    with Session() as db:
        current,store,old,(job,review,draft),target=populate(db,prefix='proof-guards-',count=12)
        pending(draft); job.status='completed'
        gen,minion=saturated(db,current,store)
        cases=[
            ('blank',{'text':' \r\n\t','rating':1}),
            ('stale',{'state':{'target_revision':4}}),
            ('wrong-cursor',{'state':{'cursor':1}}),
            ('delay',{'state':{'retry_at':time.time()+500}}),
            ('cancel',{'job_fields':{'cancel_requested':True}}),
            ('not-aged',{'job_minutes':1}),
            ('old-job-fresh-receipt',{'job_minutes':8*24*60}),
            ('manual-review',{'review_fields':{'manual':True}}),
            ('safety',{'review_fields':{'safety_critical':True}}),
            ('pending-context',{'sections':{'_context_pending':'unknown'}}),
            ('edited',{'draft_fields':{'updated_by':'synthetic-owner'}}),
            ('repair',{'state':{'repair_revision':5}}),
            ('protected',{'review_fields':{'risk':'UNSAFE'}}),
            ('answered',{'review_fields':{'is_answered':True}}),
            ('reserv',{}),('claim',{}),('nontechnical',{}),('nonretry',{}),
            ('trial',{}),('trial-model',{'draft_fields':{'model':'editorial-test-preview · qwen3:1.7b'}}),
            ('trial-route',{}),('confirmed-repair',{}),('noncont',{}),
        ]
        for name,options in cases:
            options={'receipt_days':0, 'job_minutes':20, **options}
            j,r,d=target(name,**options);pending(d)
            if name=='reserv':
                db.flush();db.add(Publication(id='proof-reserved',review_id=r.id,action_id='proof-action',status='reserved'))
            elif name=='claim':
                db.flush();db.add(GenerationClaim(review_id=r.id,token='synthetic',expires_at=time.time()+1800))
            elif name in ('nontechnical','nonretry','noncont'):
                value=dict(d.quality['owner_rules'])
                value[{'nontechnical':'technical_error','nonretry':'retryable','noncont':'continuation'}[name]]=name=='nontechnical'
                d.quality={**d.quality,'owner_rules':value}
            elif name=='trial':d.quality={**d.quality,'editorial_test_only':{'test_only':True}}
            elif name=='trial-route':d.quality={**d.quality,'timing':{'route_detail':'owner_reviewed_card_preview_v1'}}
            elif name=='confirmed-repair':d.quality={**d.quality,'confirmed_repair':{'status':'pending'}}
        db.flush()
        assert queue_policy.next_job(db,account_ids=[store]).id in (gen.id,minion.id)
        j,r,d=target('valid-positive-section',rating=5,text='',sections={'comment':'Обычный учебный отзыв'},receipt_days=0,job_minutes=8)
        pending(d);db.flush()
        assert queue_policy.next_job(db,account_ids=[store]).id==j.id
        assert queue_policy.next_job(db,('review_minion','drafts'),account_ids=[store]).id in (gen.id,minion.id)
        assert queue_policy.next_job(db,account_ids=['absent']) is None


def test_reserved_lane_keeps_manual_and_sync_priority():
    with Session() as db:
        current,store,old,(job,review,draft),target=populate(db,prefix='proof-direct-',count=4)
        pending(draft);gen,minion=saturated(db,current,store)
        direct=Job(id=store+'manual',kind='single_draft',created_at=(current-timedelta(minutes=1)).isoformat(),result={'account_id':store})
        db.add(direct);db.flush()
        # Existing baseline may legitimately favor an old handoff over a direct
        # click; the new reserve must not introduce anything ahead of the click.
        assert queue_policy.next_job(db,account_ids=[store]).id!=job.id
        direct.status='completed'
        sync=Job(id=store+'sync',kind='products',created_at=(current-timedelta(days=5)).isoformat(),result={'account_id':store})
        db.add(sync);db.flush()
        gen.status=minion.status='completed'
        # Explicit I/O and publication scopes are untouched.
        assert queue_policy.next_job(db,('products',),account_ids=[store]).id==sync.id
        assert queue_policy.next_job(db,('scheduled_publication',),account_ids=[store]) is None
        # These job types never lend a turn, even when the proof is due.
        from sqlalchemy import select
        for k in ('knowledge_research','question_drafts','fitment_minion','review_library_audit',
                  'publication_reconcile','review_complaint_scan','products','reviews','questions'):
            baseline=Job(kind=k,result={'account_id':store,'scheduled':True,'fresh_reviews':True})
            assert queue_policy.reserve_fresh_text_check(db,select(Job),baseline,current,time.time(),[store]) is None
        for state in ({'scheduled':False,'fresh_reviews':True},
                      {'scheduled':True,'fresh_reviews':True,'archive':True},
                      {'scheduled':True,'fresh_reviews':True,'manual_requested':True}):
            baseline=Job(kind='drafts',result=state)
            assert queue_policy.reserve_fresh_text_check(db,select(Job),baseline,current,time.time(),[store]) is None
