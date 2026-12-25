"""Bounded fairness among existing ordinary, exact-revision handoffs only."""
import asyncio
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.db import Action, Draft, GenerationClaim, Job, Publication, Review, ReviewLibraryAuditRow, Session
from app.generation_control import GenerationBusy
from app.review_minions import candidate, run_step
from test_recent_missing_proof_minion import JOB, SCHEDULE, add, seed


def handoff(db, rid, provider='wb', *, created_days=20, rating=5, text='', audit_days=20,
            audit_fields=None, **fields):
    add(db, rid, provider, created_days=created_days, received_days=created_days,
        rating=rating, text=text, **fields)
    row = ReviewLibraryAuditRow(job_id=JOB,review_id=rid,status='handoff',verification_progress={'_minion_revision':1},
        updated_at=(datetime.now(timezone.utc)-timedelta(days=audit_days)).isoformat())
    for key,value in (audit_fields or {}).items(): setattr(row,key,value)
    db.add(row)
    db.flush()
    return row


@pytest.mark.parametrize('provider',['wb','ozon'])
def test_old_low_and_high_text_reach_existing_handoff_turn(provider):
    with Session() as db:
        job=seed(db,provider)
        for i in range(24):
            handoff(db,f'newer-{i:02d}',provider,created_days=8,rating=5,
                    text='Synthetic praise' if provider=='ozon' else '',audit_days=1)
        handoff(db,'older-low',provider,created_days=30,rating=2,text='Synthetic complaint',audit_days=30)
        handoff(db,'older-text',provider,created_days=31,rating=5,text='Synthetic detailed praise',audit_days=31)
        db.commit()
        assert candidate(db,job,time.time())=='older-low'
        job.result={**job.result,'handoff_fair_turn':3};db.flush()
        assert candidate(db,job,time.time())=='older-text'


def test_persistent_cycle_prefers_three_low_three_text_then_oldest(monkeypatch):
    with Session() as db:
        seed(db)
        for i in range(6):
            handoff(db,f'low-{i}',rating=(i%3)+1,text='Synthetic complaint',audit_days=60-i)
            handoff(db,f'text-{i}',rating=5,text='',sections={'supplement':'Synthetic detail'},audit_days=50-i)
        for i in range(2):
            handoff(db,f'old-{i}',rating=5,created_days=100-i,audit_days=100-i)
        handoff(db,'newer',created_days=8,audit_days=1)
        db.commit()
    inspect=AsyncMock(return_value={'status':'attention','issues':['Synthetic result']})
    monkeypatch.setattr('app.review_library_audit.inspect_review',inspect)
    expected=['low-0','low-1','low-2','text-0','text-1','text-2','old-0',
              'low-3','low-4','low-5','text-3','text-4','text-5','old-1']
    for i,rid in enumerate(expected):
        asyncio.run(run_step(JOB))
        assert inspect.await_args.args[1]==rid
        with Session() as db:
            job=db.get(Job,JOB)
            assert job.result['handoff_fair_turn']==(i+1)%7
            assert db.get(ReviewLibraryAuditRow,(JOB,rid)).status=='attention'
            assert db.get(Draft,rid).revision==1
            assert not list(db.scalars(select(Action))) and not list(db.scalars(select(Publication)))
    with Session() as db:
        assert candidate(db,db.get(Job,JOB),time.time())=='newer'


def test_fallback_is_original_order_and_cycle_advances_without_idling(monkeypatch):
    with Session() as db:
        job=seed(db)
        handoff(db,'old-star',created_days=40,audit_days=40)
        handoff(db,'new-star',created_days=10,audit_days=10)
        job.result={**job.result,'handoff_fair_turn':'malformed'}
        db.commit()
        assert candidate(db,job,time.time())=='new-star'
    inspect=AsyncMock(return_value={'status':'attention','issues':[]})
    monkeypatch.setattr('app.review_library_audit.inspect_review',inspect)
    asyncio.run(run_step(JOB))
    assert inspect.await_args.args[1]=='new-star'
    with Session() as db:
        job=db.get(Job,JOB)
        assert job.result['handoff_fair_turn']==1
        job.result={**job.result,'handoff_fair_turn':3};db.commit()
        assert candidate(db,job,time.time())=='old-star'


def test_preserve_recent_negative_and_continuation_bands():
    with Session() as db:
        job=seed(db)
        handoff(db,'recent-low',created_days=1,rating=1,text='Synthetic complaint')
        handoff(db,'old-low',created_days=30,rating=2,text='Synthetic complaint')
        handoff(db,'old-text',created_days=30,rating=5,text='Synthetic detail')
        handoff(db,'cont',rating=5,text='Synthetic detail',audit_fields={'status':'retry','retry_at':0,
            'verification_progress':{'_minion_revision':1,'continuation':True,'semantic_groups':4,'verified_groups':3}})
        job.result={**job.result,'handoff_fair_turn':3};db.commit()
        assert candidate(db,job,time.time())=='cont'
        db.get(ReviewLibraryAuditRow,(JOB,'cont')).status='verified';db.flush()
        assert candidate(db,job,time.time())=='recent-low'
        job.result={**job.result,'recent_negative_streak':3};db.flush()
        assert candidate(db,job,time.time())=='old-text'


def test_only_ordinary_unreserved_due_exact_handoff_is_promoted():
    with Session() as db:
        job=seed(db)
        handoff(db,'new-baseline',created_days=8,audit_days=1)
        handoff(db,'ordinary-low',rating=2,text='Synthetic complaint',audit_days=10)
        for rid,fields in [
            ('manual',{'manual':True}),('protected',{'safety_critical':True}),('risk',{'risk':'UNSAFE'}),
            ('edited',{'draft_fields':{'updated_by':'operator'}}),
            ('changed',{'draft_fields':{'text':'Changed'}}),('edits',{'draft_fields':{'edits':[{'text':'edit'}]}}),
            ('unknown',{'audit_fields':{'verification_progress':{}}}),
            ('wrong-revision',{'audit_fields':{'verification_progress':{'_minion_revision':0}}}),
            ('string-revision',{'audit_fields':{'verification_progress':{'_minion_revision':'1'}}}),
            ('delayed',{'audit_fields':{'retry_at':time.time()+300}}),
            ('proof-delayed',{'draft_fields':{'quality':{'passed':False,'owner_rules':{'retry_at':time.time()+300}}}}),
            ('repair',{'draft_fields':{'quality':{'passed':False,'confirmed_repair':{'status':'pending'}}}}),
            ('other-store',{'wb_account_id':'other'}),('answered',{'is_answered':True}),
            ('retryable-reservation',{}),('claim',{}),('dedicated',{}),
        ]:
            handoff(db,rid,rating=2,text='Synthetic complaint',audit_days=100,**fields)
        db.add_all([Publication(id='synthetic-reservation',review_id='retryable-reservation',action_id='synthetic-action',status='retryable'),
            GenerationClaim(review_id='claim',token='synthetic-token',expires_at=time.time()+1800),
            Job(id='existing-check',kind='draft_recheck',status='queued',result={'account_id':'sample','check_only':True,
                'retry_draft_id':'dedicated','draft_ids':['dedicated'],'target_revision':1})])
        db.commit()
        assert candidate(db,job,time.time())=='ordinary-low'


def test_protected_baseline_keeps_existing_selection_and_does_not_consume_cycle(monkeypatch):
    with Session() as db:
        job=seed(db)
        handoff(db,'protected-new',created_days=8,manual=True)
        handoff(db,'ordinary-low',created_days=30,rating=2,text='Synthetic complaint')
        db.commit()
        assert candidate(db,job,time.time())=='protected-new'
    inspect=AsyncMock(return_value={'status':'attention','issues':[]})
    monkeypatch.setattr('app.review_library_audit.inspect_review',inspect)
    asyncio.run(run_step(JOB))
    assert inspect.await_args.args[1]=='protected-new'
    with Session() as db:
        assert 'handoff_fair_turn' not in db.get(Job,JOB).result


def test_busy_handoff_does_not_advance_rotation_or_consume_attempt(monkeypatch):
    with Session() as db:
        job=seed(db)
        handoff(db,'low',rating=2,text='Synthetic complaint')
        job.result={**job.result,'handoff_fair_turn':2}; db.commit()
    inspect=AsyncMock(side_effect=GenerationBusy('Synthetic busy'))
    monkeypatch.setattr('app.review_library_audit.inspect_review',inspect)
    asyncio.run(run_step(JOB))
    with Session() as db:
        assert db.get(Job,JOB).result['handoff_fair_turn']==2
        row=db.get(ReviewLibraryAuditRow,(JOB,'low'))
        assert row.status=='retry' and row.attempts==0 and row.retry_at>time.time()


@pytest.mark.parametrize('connected,schedule',[(False,SCHEDULE),(True,{**SCHEDULE,'autonomous_reviews':False})])
def test_disconnected_or_non_autonomous_does_not_promote(connected,schedule):
    with Session() as db:
        job=seed(db,schedule=schedule,connected=connected)
        handoff(db,'newer',created_days=8)
        handoff(db,'old-low',rating=2,text='Synthetic complaint')
        db.commit()
        assert candidate(db,job,time.time())=='newer'


def bulk_handoffs(db, count=10000, *, targeted=6805):
    """Large synthetic store; no external model or provider calls."""
    from sqlalchemy import insert
    current=datetime.now(timezone.utc)
    created=(current-timedelta(days=8)).isoformat()
    waited=(current-timedelta(days=1)).isoformat()
    ids=[f'bulk-{i:06d}' for i in range(count)]
    db.execute(insert(Review),[{'id':rid,'wb_review_id':rid,'product_id':'p','wb_account_id':'sample',
        'marketplace':'wb','rating':5,'text':'','status':'draft_ready','created_at':created,'received_at':created} for rid in ids])
    db.execute(insert(Draft),[{'id':rid,'review_id':rid,'revision':1,'text':'Synthetic saved reply','original':'Synthetic saved reply',
        'quality':{'passed':True,'owner_rules':{'checked':True,'passed':True}}} for rid in ids])
    db.execute(insert(ReviewLibraryAuditRow),[{'job_id':JOB,'review_id':rid,'status':'handoff',
        'verification_progress':{'_minion_revision':1},'updated_at':waited} for rid in ids])
    db.execute(insert(Job),[{'id':'synthetic-check-'+rid,'kind':'draft_recheck','status':'queued',
        'result':{'account_id':'sample','check_only':True,'retry_draft_id':rid,'draft_ids':[rid],'target_revision':1}}
        for rid in ids[-targeted:] if targeted])
    db.flush()


def test_large_handoff_and_targeted_backlog_still_selects_oldest_cohorts():
    from sqlalchemy import event
    from sqlalchemy.dialects import postgresql
    from app.review_minions import ordinary_handoffs
    from app.db import StoreProfile
    with Session() as db:
        job=seed(db)
        bulk_handoffs(db)
        # Unique newest baseline is ordinary, not reserved by a targeted job.
        handoff(db,'baseline',created_days=7,audit_days=1)
        handoff(db,'low',rating=2,text='Synthetic complaint',audit_days=30)
        handoff(db,'high',rating=5,text='',sections={'comment':'Synthetic detail'},audit_days=31)
        db.commit()
        connection=db.connection()
        statements=[]
        def record(conn,cursor,statement,parameters,context,executemany):
            statements.append((statement,parameters))
        event.listen(connection,'before_cursor_execute',record)
        try:
            started=time.monotonic()
            assert candidate(db,job,time.time())=='low'
            elapsed=time.monotonic()-started
        finally:
            event.remove(connection,'before_cursor_execute',record)
        assert len(statements)<=7, 'Avoid per-review queries'
        # The exact store-scoped dedicated job membership must remain a list
        # subquery, not a nested scan correlated to every handoff row.
        preferred=[(sql,args) for sql,args in statements if 'ORDER BY review_library_audit_rows.updated_at' in sql][-1]
        plan=connection.exec_driver_sql('EXPLAIN QUERY PLAN '+preferred[0],preferred[1]).all()
        assert any('LIST SUBQUERY' in str(row) for row in plan)
        assert not any('CORRELATED' in str(row) and 'jobs' in str(row) for row in plan)
        query=ordinary_handoffs(job,db.get(StoreProfile,'sample'),time.time())
        pg=str(query.compile(dialect=postgresql.dialect(),compile_kwargs={'literal_binds':True}))
        assert 'NOT IN (SELECT' in pg and "CAST((review_library_audit_rows.verification_progress -> '_minion_revision') AS VARCHAR)" in pg
        job.result={**job.result,'handoff_fair_turn':3};db.flush()
        assert candidate(db,job,time.time())=='high'
        assert db.get(Job,'synthetic-check-bulk-009999').status=='queued'
        print(f'Synthetic SQLite selection: {elapsed:.3f}s for 10,003 handoffs and 6,805 targeted jobs')
