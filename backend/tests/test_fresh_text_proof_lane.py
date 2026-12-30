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


def progress(draft, groups, expires):
    pending(draft,groups)
    proof=draft.quality['owner_rules']
    draft.quality={**draft.quality,'owner_rules':{**proof,'group_progress':{
        'version':1,'input':'synthetic-current','partition':'synthetic-partition',
        'expires_at':expires,'completed':list(range(groups))}}}


def assert_dense_fresh_completion(db, *, unrelated=0):
    """The actual 574 recent target distribution, all valid text and due."""
    from datetime import datetime
    from unittest.mock import patch
    from types import SimpleNamespace
    from sqlalchemy import select
    current,store,history,(unused,review,draft),target=populate(db,prefix='dense-proof-',count=6432)
    for i,old in enumerate(history):old.created_at=(current-timedelta(days=8,minutes=i)).isoformat()
    unused.status='completed'
    gen,minion=saturated(db,current,store)
    sync=Job(id=store+'sync',kind='reviews',created_at=(current-timedelta(days=2)).isoformat(),
        result={'account_id':store,'checkpoint':{'done':3}})
    db.add(sync)
    cohort=[]
    for i, count in enumerate([71,73,76,62,71,112,107,2]):
        for k in range(count):
            # In live monitoring all eight initial slices went to the oldest
            # day. Make these synthetic dates all valid for V3 this time.
            minutes=([6*1440+700,5*1440+700,4*1440+700,3*1440+700,2*1440+700,1440+700,700,10][i]+k)
            item=target(f'day{i}-{k:03}',rating=2 if k%4==0 else 5,job_minutes=minutes,
                receipt_days=minutes/1440,created_days=minutes/1440,
                job_fields={'priority':60,'max_attempts':10})
            pending(item[2]);cohort.append(item)
    db.flush()
    if unrelated:
        from sqlalchemy import text
        assert db.get_bind().dialect.name=='postgresql'
        # Unrelated synthetic saved drafts mimic the live archive scale;
        # despite their number no exact target jobs reference these IDs.
        params={'count':unrelated,'store':store,'product':store.removesuffix('store')+'product',
            'date':(current-timedelta(days=30)).isoformat()}
        db.execute(text("""INSERT INTO reviews(id,wb_account_id,wb_review_id,product_id,rating,text,sections,
            created_at,is_answered,received_at,existing_answer,status,risk,manual,safety_critical,topics,marketplace)
            SELECT id,:store,id,:product,5,'Synthetic detached review',CAST('{}' AS json),:date,false,:date,'',
                'draft_ready','NORMAL',false,false,CAST('[]' AS json),'wb'
            FROM (SELECT 'completion-unrelated-'||CAST(i AS text) id FROM generate_series(1,:count) i) AS s"""),params)
        db.execute(text("""INSERT INTO generated_answers(id,review_id,text,original,edits,revision,model,prompt_version,
            quality,created_by,updated_by) SELECT id,id,'Synthetic detached reply','Synthetic detached reply',
            CAST('[]' AS json),1,'rules-v1','1',CAST(:quality AS jsonb),'','' FROM reviews
            WHERE id LIKE 'completion-unrelated-%'"""),{'quality':'{"passed":false}'})
        for table in ('reviews','generated_answers','jobs','generation_claims','publication_jobs'):
            db.execute(text('ANALYZE '+table))
        assert db.scalar(text("SELECT count(*) FROM generated_answers WHERE id LIKE 'completion-unrelated-%'"))==unrelated
    assert len(cohort)==574
    youngest=cohort[-2]; oldest=cohort[70]
    # Explicitly reproduce original V3 reserve ordering with truly eligible
    # rows, instead of the earlier fixture's mostly ineligible receipts.
    candidates=select(Job).where(Job.status=='queued',queue_policy.targeted_background(Job),
        queue_policy.recent_review_target(Job,current,time.time(),fresh_text_proof=True))
    from sqlalchemy import func
    assert db.scalar(candidates.order_by(func.coalesce(Job.result['last_served_at'].as_string(),Job.created_at),
        Job.priority,Job.created_at,Job.id).limit(1)).id==oldest[0].id
    now=[current]
    clock=SimpleNamespace(time=lambda:now[0].timestamp())
    class Frozen(datetime):
        @classmethod
        def now(cls,tz=None):return now[0]
    chosen=[]; cost=[]
    with patch.object(queue_policy,'datetime',Frozen),patch.object(queue_policy,'time',clock):
        for i in range(10):
            expected=youngest if i%2==0 else oldest
            captured=[]
            if unrelated and i==0:
                from sqlalchemy import event
                connection=db.connection()
                def capture(conn,cursor,statement,parameters,context,executemany):
                    if 'jsonb_typeof' in statement and 'quality_pending' in statement:
                        captured.append((statement,parameters))
                event.listen(connection,'after_cursor_execute',capture)
            try:
                start=time.monotonic()
                selected=queue_policy.next_job(db,account_ids=[store]); cost.append((time.monotonic()-start)*1000)
            finally:
                if unrelated and i==0:event.remove(connection,'after_cursor_execute',capture)
            # A fresh batch which has not received a turn since the last
            # targeted slice now consumes its own turn first. Do not model
            # this as a completed proof or change cohort alternation.
            if selected.id == gen.id:
                gen.result={**gen.result,'last_served_at':now[0].isoformat()}
                db.flush()
                selected=queue_policy.next_job(db,account_ids=[store])
            assert selected.id==expected[0].id, i
            if unrelated and i==0:
                # Record only aggregate plan metrics, not query payloads or
                # row data. Native planner choice may differ on the VPS.
                import json
                assert len(captured)==1
                sql,params=captured[0]
                document=connection.exec_driver_sql('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+sql,params).scalar_one()
                if isinstance(document,str):document=json.loads(document)
                scans=[]
                def walk(node):
                    if node.get('Relation Name') in ('generated_answers','reviews'):
                        scans.append((node['Relation Name'],node['Node Type'],node.get('Actual Loops',0),
                            node.get('Actual Rows',0),node.get('Rows Removed by Filter',0)))
                    for child in node.get('Plans',[]):walk(child)
                walk(document[0]['Plan'])
                print(f'completion reserve SQL execution_ms={document[0]["Execution Time"]:.2f} scans={scans}')
            chosen.append(selected.id)
            selected.attempts+=1
            selected.result={**selected.result,'last_served_at':now[0].isoformat(),'retry_at':0,'check_retries':0}
            if selected.attempts==5:
                selected.status='completed';expected[2].quality={'passed':True,'owner_rules':{
                    'checked':True,'passed':True,'verified_groups':5,'semantic_groups':5}}
            else:progress(expected[2],selected.attempts,current.timestamp()+86400)
            db.flush()
            peer=queue_policy.next_job(db,account_ids=[store]);assert peer.id in (gen.id,minion.id,sync.id)
            assert queue_policy.next_job(db,('reviews','products','questions'),account_ids=[store]).id==sync.id
            assert sync.result['checkpoint']=={'done':3}
            peer.result={**peer.result,'last_served_at':now[0].isoformat()};db.flush()
            now[0]+=timedelta(seconds=61)
        assert youngest[0].status==oldest[0].status=='completed'
        # Completed service history still alternates; the next fresh review
        # does not have to wait behind those 572 other first-pass jobs.
        selected=queue_policy.next_job(db,account_ids=[store])
        if selected.id==gen.id:
            gen.result={**gen.result,'last_served_at':now[0].isoformat()}
            db.flush()
            selected=queue_policy.next_job(db,account_ids=[store])
        assert selected.id==cohort[-1][0].id
    assert all(j.attempts==0 and j.status=='queued' for j,_,_ in cohort if j.id not in chosen)
    if unrelated:
        from statistics import median
        print(f'synthetic targets=7006 unrelated_drafts={unrelated} next_job_ms_median={median(cost):.2f} max={max(cost):.2f}')
    assert all(j.attempts==0 and j.status=='queued' for j in history)
    assert not db.scalar(select(Publication.id).limit(1))


def test_dense_fresh_completion():
    with Session() as db:assert_dense_fresh_completion(db)


def assert_progress_preference_guards(db):
    """A stalled, expired or malformed proof cannot capture the fresh turn."""
    current,store,_,(unused,review,draft),target=populate(db,prefix='progress-proof-',count=0)
    unused.status='completed';gen,minion=saturated(db,current,store)
    stalled=target('stalled',receipt_days=0.01,job_minutes=20,job_fields={'attempts':2})
    expired=target('expired',receipt_days=0.01,job_minutes=20,job_fields={'attempts':1})
    capped=target('capped',receipt_days=0.01,job_minutes=20,job_fields={'attempts':10})
    malformed=target('malformed',receipt_days=0.01,job_minutes=20,job_fields={'attempts':1})
    ongoing=target('progressing',receipt_days=0.01,job_minutes=50,job_fields={'attempts':1})
    # A newly queued job for a six-day receipt must rank as older, unlike a
    # recently received (late delivery), older-created text review.
    older=target('old-receipt',receipt_days=6,created_days=6,job_minutes=6)
    newest=target('late-received',receipt_days=0,created_days=20,job_minutes=9)
    for item in (stalled,expired,capped,malformed,ongoing):
        j,r,d=item;j.result={**j.result,'last_served_at':(current-timedelta(minutes=2)).isoformat()}
    progress(stalled[2],1,current.timestamp()+86400)
    progress(expired[2],1,current.timestamp()-1)
    progress(capped[2],10,current.timestamp()+86400)
    progress(malformed[2],1,'not-a-number')
    progress(ongoing[2],1,current.timestamp()+86400)
    pending(older[2]);pending(newest[2]);db.flush()
    # Give the fresh job its own intervening slice after the prior proof
    # receipts; this test isolates proof ranking, not generation fairness.
    gen.result={**gen.result,'last_served_at':(current-timedelta(seconds=90)).isoformat()}
    db.flush()
    # All historical scopes aside, a progressing valid proof wins against
    # unstarted freshest when the older cohort has no due candidate.
    older[0].result={**older[0].result,'retry_at':current.timestamp()+3600}
    db.flush()
    assert queue_policy.next_job(db,account_ids=[store]).id==ongoing[0].id
    # Claim and stale revision immediately remove preference; not merely
    # because the proof was already served. Other safeguards remain V3.
    claim=GenerationClaim(review_id=ongoing[1].id,token='synthetic',expires_at=current.timestamp()+1800)
    db.add(claim);db.flush()
    assert queue_policy.next_job(db,account_ids=[store]).id==newest[0].id
    db.delete(claim);ongoing[2].revision=6;db.flush()
    assert queue_policy.next_job(db,account_ids=[store]).id==newest[0].id
    ongoing[2].revision=5;ongoing[0].result={**ongoing[0].result,'retry_at':current.timestamp()+1800};db.flush()
    assert queue_policy.next_job(db,account_ids=[store]).id==newest[0].id
    # Directly check malformed completed array and numeric/objects on backend.
    proof=malformed[2].quality['owner_rules'];partial=proof['group_progress']
    malformed[2].quality={**malformed[2].quality,'owner_rules':{**proof,'group_progress':{
        **partial,'expires_at':current.timestamp()+86400,'completed':{'invalid':1}}}}
    db.flush();assert queue_policy.next_job(db,account_ids=[store]).id==newest[0].id
    # A PostgreSQL JSONB number can exceed FLOAT's representable magnitude.
    # The scheduler must not choke on that bad legacy checkpoint or prioritize
    # it for the next 1000 years. Use an actual database JSON numeric value.
    from sqlalchemy import text
    progress(malformed[2],1,current.timestamp()+86400);db.flush()
    if db.get_bind().dialect.name=='postgresql':
        db.execute(text("UPDATE generated_answers SET quality=jsonb_set(quality,'{owner_rules,group_progress,expires_at}',CAST('1e500' AS jsonb)) WHERE id=:id"),{'id':malformed[2].id})
    else:
        db.execute(text("UPDATE generated_answers SET quality=json_set(quality,'$.owner_rules.group_progress.expires_at',json('1e500')) WHERE id=:id"),{'id':malformed[2].id})
    assert queue_policy.next_job(db,account_ids=[store]).id==newest[0].id
    # The old-receipt job is due and must receive the opposite cohort slot
    # based on last service, rather than its deceptively fresh job timestamp.
    older[0].result={**older[0].result,'retry_at':0}
    gen.result={**gen.result,'last_served_at':(current-timedelta(seconds=90)).isoformat()}
    db.flush();assert queue_policy.next_job(db,account_ids=[store]).id==older[0].id
    assert queue_policy.newest_at_service(((current-timedelta(hours=23,minutes=59)).isoformat(),
        current.isoformat(),(current-timedelta(hours=23,minutes=59)).isoformat(),''))
    assert queue_policy.newest_at_service(((current-timedelta(hours=1)).isoformat(),current.isoformat(),
        'bad-timestamp',(current-timedelta(minutes=5)).isoformat()))
    assert not queue_policy.newest_at_service(((current-timedelta(minutes=5)).isoformat(),current.isoformat(),
        (current-timedelta(days=2)).isoformat(),(current-timedelta(days=2)).isoformat()))


def test_progress_preference_guards():
    with Session() as db:assert_progress_preference_guards(db)


def assert_service_time_rollover(db):
    current,store,_,(unused,review,draft),target=populate(db,prefix='rollover-',count=0)
    unused.status='completed';gen,_=saturated(db,current,store)
    previous=target('previous-completed',receipt_days=1.0007,created_days=1.0007,
        job_minutes=1441,job_fields={'status':'completed','attempts':5})
    previous[0].result={**previous[0].result,'last_served_at':(current-timedelta(minutes=2)).isoformat()}
    # Previous job had been fresh at its actual service time and has aged
    # out of that cohort NOW. A new clock boundary cannot give two fresh turns.
    older=target('older-day',receipt_days=5,created_days=5,job_minutes=7200)
    newest=target('real-newest',receipt_days=0.01,created_days=0.01,job_minutes=8)
    future=target('future-buyer-date',receipt_days=-1,created_days=-1,job_minutes=6)
    for item in (older,newest,future):pending(item[2])
    gen.result={**gen.result,'last_served_at':(current-timedelta(seconds=90)).isoformat()}
    db.flush();assert queue_policy.next_job(db,account_ids=[store]).id==older[0].id
    older[0].status='completed';older[0].result={**older[0].result,
        'last_served_at':(current-timedelta(seconds=61)).isoformat()}
    gen.result={**gen.result,'last_served_at':(current-timedelta(seconds=60)).isoformat()}
    db.flush();assert queue_policy.next_job(db,account_ids=[store]).id==newest[0].id
    # A missing receipt is not a reason to ignore a valid immutable creation
    # date, and conversely an invalid creation date leaves a valid receipt.
    assert queue_policy.newest_at_service(((current-timedelta(hours=2)).isoformat(),current.isoformat(),
        '',(current-timedelta(hours=3)).isoformat()))
    assert queue_policy.newest_at_service(((current-timedelta(hours=2)).isoformat(),current.isoformat(),
        (current-timedelta(hours=3)).replace(tzinfo=None).isoformat(),'not-a-date'))
    assert not queue_policy.newest_at_service(((current-timedelta(hours=2)).isoformat(),current.isoformat(),
        (current+timedelta(days=1)).isoformat(),(current+timedelta(days=1)).isoformat()))
    from datetime import timezone
    raw_offset=(current-timedelta(hours=1)).astimezone(timezone(timedelta(hours=5))).isoformat()
    assert not queue_policy.newest_at_service(((current-timedelta(hours=2)).isoformat(),current.isoformat(),raw_offset,''))
    assert queue_policy.newest_at_service(((current-timedelta(hours=2)).isoformat(),current.isoformat(),raw_offset,
        (current-timedelta(hours=1)).isoformat()))


def test_service_time_rollover():
    with Session() as db:assert_service_time_rollover(db)


def test_slow_intervening_io_cannot_borrow_every_fresh_generation_turn():
    from sqlalchemy import select
    with Session() as db:
        current,store,_,(proof,review,draft),target=populate(db,prefix='slow-io-loan-',count=0)
        pending(draft)
        fresh,_=saturated(db,current,store)
        statement=select(Job).where(Job.status=='queued')
        assert queue_policy.reserve_fresh_text_check(db,statement,fresh,current,current.timestamp(),[store]).id==proof.id
        # One proof has completed a slice; the next scheduling decision is
        # delayed by ongoing marketplace I/O beyond the wall-clock cooldown.
        proof.result={**proof.result,'last_served_at':current.isoformat()}
        db.flush()
        later=current+timedelta(seconds=90)
        assert queue_policy.reserve_fresh_text_check(db,statement,fresh,later,later.timestamp(),[store]) is None
        # Fresh batch is actually served; prove the lending lane resumes.
        fresh.result={**fresh.result,'last_served_at':later.isoformat()}
        db.flush()
        assert queue_policy.reserve_fresh_text_check(db,statement,fresh,later,later.timestamp(),[store]).id==proof.id


def test_dispatch_runs_waiting_fresh_batch_despite_slow_nonmodel_interval():
    from datetime import datetime
    from unittest.mock import patch
    from types import SimpleNamespace
    with Session() as db:
        current,store,_,(proof,review,draft),target=populate(db,prefix='slow-io-dispatch-',count=0)
        pending(draft)
        fresh,minion=saturated(db,current,store)
        minion.status='completed'
        now=[current]
        class Frozen(datetime):
            @classmethod
            def now(cls,tz=None):return now[0]
        with patch.object(queue_policy,'datetime',Frozen),patch.object(queue_policy,'time',SimpleNamespace(time=lambda:now[0].timestamp())):
            assert queue_policy.next_job(db,account_ids=[store]).id==proof.id
            proof.result={**proof.result,'last_served_at':now[0].isoformat()}
            db.flush()
            now[0]+=timedelta(seconds=90)
            assert queue_policy.next_job(db,account_ids=[store]).id==fresh.id
            fresh.result={**fresh.result,'last_served_at':now[0].isoformat()}
            db.flush()
            now[0]+=timedelta(seconds=90)
            assert queue_policy.next_job(db,account_ids=[store]).id==proof.id
