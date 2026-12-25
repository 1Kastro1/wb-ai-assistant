"""Skip-only publication slices must yield without holding a SQL session."""
import asyncio
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app import config, scheduled_publication as automatic, services
from app.db import Account, Action, Draft, Job, Product, Publication, Review, Session, StoreProfile, User, set_setting
from app.pipeline_dispatch import run_publication_group


PROVIDERS=('wb','ozon')
SLICE=12
TOTAL=14


def seed(monkeypatch, *, priority=False):
    # Permit the real owner/authorization checks in the isolated fixture, but
    # fail closed before *any* publish call. No credentials or provider IO.
    monkeypatch.setattr(config,'REAL_PUBLISH',True)
    send=AsyncMock(side_effect=AssertionError('Synthetic skip-only workload cannot publish'))
    monkeypatch.setattr(services,'confirm_action',send)
    monkeypatch.setattr(automatic,'BATCH_SIZE',SLICE)
    current=datetime.now(timezone.utc)
    with Session() as db:
        db.add(User(id='synthetic-owner',username='synthetic-owner',display_name='Synthetic owner',
                    password_hash='unused',role='owner'))
        set_setting(db,'test_mode',False)
        set_setting(db,'safe_mode',False)
        set_setting(db,'automation_schedule',{'enabled':True,'publication_enabled':True,
            'publication_authorization':'synthetic-authorization','publication_authorized_by':'synthetic-owner',
            'publication_reviews':False,'publication_questions':False,'publication_low_ratings':True,
            'publication_all_low_ratings':False,'publication_markets':{'wb':True,'ozon':True,'yandex':False}})
        for provider in PROVIDERS:
            db.add_all([StoreProfile(id=provider,provider=provider,name='Synthetic store'),
                        Account(id=provider,encrypted_token='unused-synthetic'),Product(id=provider,name='Synthetic item')])
            db.flush()
            result={'account_id':provider,'authorization':'synthetic-authorization',
                'cursor':None,'ready_since':'2099-01-01T00:00:00+00:00',
                'scanned':0,'skipped':0,'published':0,'uncertain':0}
            if priority:
                result.update(priority_only=True,priority_reviews={f'{provider}-missing-{i}':1 for i in range(5)},
                              has_priority_reviews=True)
            db.add(Job(id=f'job-{provider}',kind=automatic.KIND,status='queued',result=result))
            if not priority:
                for i in range(TOTAL):
                    rid=f'{provider}-{i:02d}'
                    stamp=(current-timedelta(days=30,seconds=TOTAL-i)).isoformat()
                    db.add(Review(id=rid,wb_review_id=rid,wb_account_id=provider,product_id=provider,
                        marketplace=provider,rating=2,text='Synthetic complaint',status='draft_ready',
                        created_at=stamp,received_at=stamp))
                    db.flush()
                    db.add(Draft(id=rid,review_id=rid,revision=1,text='Synthetic saved reply',
                        original='Synthetic saved reply',quality={'passed':True,'owner_rules':{'checked':True,'passed':True}}))
        db.commit()
    return send


def tracking_factory(active):
    @contextmanager
    def factory():
        active.append(True)
        try:
            with Session() as db:
                yield db
        finally:
            active.pop()
    return factory


def no_publication(send):
    send.assert_not_awaited()
    with Session() as db:
        assert not list(db.scalars(select(Action)))
        assert not list(db.scalars(select(Publication)))


def test_real_publication_group_interleaves_skip_only_markets_and_timer(monkeypatch):
    send=seed(monkeypatch)
    original=automatic.eligibility_reason
    seen=[]
    ticks=[]
    active=[]
    factory=tracking_factory(active)
    async def scenario():
        loop=asyncio.get_running_loop()
        ticked=asyncio.Event()
        delay=.005
        def tick(due):
            ticks.append((len(seen),time.monotonic()-due,len(active)))
            ticked.set()
        def slow(db,review,draft,schedule):
            seen.append((review.wb_account_id,review.id))
            if len(seen)==1:
                loop.call_later(delay,tick,time.monotonic()+delay)
            # Simulate costly synchronous DB/rule work; never a model/API call.
            time.sleep(.03)
            reason=original(db,review,draft,schedule)
            assert reason and 'шаблона' in reason
            return reason
        monkeypatch.setattr(automatic,'eligibility_reason',slow)
        async def execute(job_id):
            await automatic.run_step(job_id,factory)
        await run_publication_group('job-wb',execute,factory)
        await asyncio.wait_for(ticked.wait(),2)
    asyncio.run(scenario())
    assert len(seen)==2*SLICE
    # The unmodified skip-only path drains WB's entire slice before Ozon can
    # start or a timer can run. This assertion is deterministic, not timing-only.
    assert len(ticks)==1 and 0<ticks[0][0]<len(seen), f'Timer progress: {ticks}'
    assert [market for market,_ in seen[:4]]==['wb','ozon','wb','ozon']
    assert ticks[0][2]==0, 'No Session remains held at the yield boundary'
    # Generous relative bound: original simulated work is at least 0.72s;
    # one cooperative turn needs only a handful of 30ms synchronous items.
    assert ticks[0][1]<.5, f'Timer lag: {ticks[0][1]:.3f}s'
    print(f'Synthetic timer: lag={ticks[0][1]:.3f}s after {ticks[0][0]}/{len(seen)} items')
    assert not active
    with Session() as db:
        for provider in PROVIDERS:
            ids=[rid for market,rid in seen if market==provider]
            assert ids==[f'{provider}-{i:02d}' for i in reversed(range(TOTAL-SLICE,TOTAL))]
            job=db.get(Job,f'job-{provider}')
            assert job.result['scanned']==SLICE and job.result['skipped']==SLICE
            assert job.result['published']==0 and job.result['uncertain']==0
            assert job.result['cursor'][1]==ids[-1]
            assert job.status=='queued'
            assert job.result['archive_retry_at']==job.result['retry_at']>time.time()
    no_publication(send)


def test_group_cancellation_after_committed_checkpoint_does_not_repeat_or_hold_session(monkeypatch):
    send=seed(monkeypatch)
    original=automatic.eligibility_reason
    seen=[]
    active=[]
    cancelled=[]
    cleaned=[]
    factory=tracking_factory(active)
    async def scenario():
        loop=asyncio.get_running_loop()
        def cancel_after_checkpoint():
            assert not active
            with Session() as db:
                job=db.get(Job,'job-wb')
                assert job.result['scanned']>0
                cancelled.append(job.result['cursor'][1])
            group.cancel()
        def skip(db,review,draft,schedule):
            seen.append(review.id)
            if len(seen)==1:
                loop.call_soon(cancel_after_checkpoint)
            reason=original(db,review,draft,schedule)
            assert reason
            return reason
        monkeypatch.setattr(automatic,'eligibility_reason',skip)
        async def execute(job_id):
            try:
                await automatic.run_step(job_id,factory)
            finally:
                cleaned.append(job_id)
        group=asyncio.create_task(run_publication_group('job-wb',execute,factory))
        with pytest.raises(asyncio.CancelledError):
            await group
        assert not active and set(cleaned)=={'job-wb','job-ozon'}
        assert cancelled and len(seen)<2*SLICE
        # All cursors persisted before cancellation. Resume the actual worker;
        # because no full slice finished, no archive backoff was introduced.
        with Session() as db:
            for provider in PROVIDERS:
                state=db.get(Job,f'job-{provider}').result
                assert state['scanned']<SLICE and not state.get('archive_retry_at')
        for provider in PROVIDERS:
            for _ in range(2):
                await automatic.run_step(f'job-{provider}',factory)
                with Session() as db:
                    if db.get(Job,f'job-{provider}').status=='completed':
                        break
    asyncio.run(scenario())
    assert len(seen)==2*TOTAL and len(set(seen))==len(seen)
    with Session() as db:
        for provider in PROVIDERS:
            job=db.get(Job,f'job-{provider}')
            assert job.result['scanned']==TOTAL and job.result['skipped']==TOTAL
            assert job.status=='completed'
    no_publication(send)


def test_stale_priority_continue_branch_is_cooperative_without_consuming_other_job(monkeypatch):
    send=seed(monkeypatch,priority=True)
    original=automatic.consume_priority
    consumed=[]
    active=[]
    factory=tracking_factory(active)
    def consume(job,rid,revision):
        consumed.append((job.result['account_id'],rid,revision))
        return original(job,rid,revision)
    monkeypatch.setattr(automatic,'consume_priority',consume)
    async def scenario():
        async def execute(job_id):
            await automatic.run_step(job_id,factory)
        await run_publication_group('job-wb',execute,factory)
    asyncio.run(scenario())
    assert [market for market,_,_ in consumed[:4]]==['wb','ozon','wb','ozon']
    assert len(consumed)==10 and len(set(consumed))==10
    assert not active
    with Session() as db:
        for provider in PROVIDERS:
            job=db.get(Job,f'job-{provider}')
            assert job.status=='completed' and job.result['priority_reviews']=={}
            assert job.result['scanned']==0
    no_publication(send)
