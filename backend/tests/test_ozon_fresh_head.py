"""Fresh receipts advance without replacing the old full-import cursor."""
import asyncio
import copy
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from app import integrations, ozon_reviews
from app.db import Account, Draft, Job, Review, Session, StoreProfile, set_setting
from app.queue_policy import QueueYield


def item(rid, comments=0, rating=2, text='synthetic complaint'):
    return {'id':rid, 'sku':123, 'rating':rating, 'text':text,
            'created_at':'2026-12-25T12:00:00+00:00', 'comments_amount':comments}


def fixture(monkeypatch, enabled=True, connected=True):
    with Session() as db:
        db.add(StoreProfile(id='ozon-test',provider='ozon',name='Ozon',config={'client_id':'fake'}))
        if connected:
            db.add(Account(id='ozon-test',encrypted_token='not-a-token'))
        set_setting(db, 'automation_schedule', {'enabled':enabled,'reviews_sync_enabled':enabled,'reviews_hours':1})
        db.commit()
    monkeypatch.setattr(integrations,'store_credentials',lambda db,store:(db.get(StoreProfile,store),'fake'))
    monkeypatch.setattr(ozon_reviews.time,'time',lambda:100000.)
    calls=[]
    return calls


def scan(db, checkpoints, *, resume=None, allow=True, callback=None):
    def save(state):
        checkpoints.append(copy.deepcopy(state))
        if callback: callback(state)
    return asyncio.run(ozon_reviews.sync_reviews(integrations.OzonProvider(),db,'ozon-test',
        resume=resume, checkpoint=save, allow_fresh_head=allow))


def test_head_before_archive_preserves_history_and_never_rechecks_known_comments(monkeypatch):
    calls=fixture(monkeypatch)
    with Session() as db:
        store=db.get(StoreProfile,'ozon-test')
        integrations.upsert_market_review(db,store,'known',123,'','','5','old','2026-12-12',True,'old answer')
        db.commit()
    imported=[]
    upsert=integrations.upsert_market_review
    def track_upsert(db,store,rid,*args,**kwargs):
        imported.append(rid)
        return upsert(db,store,rid,*args,**kwargs)
    monkeypatch.setattr(integrations,'upsert_market_review',track_upsert)
    async def request(provider,operation,**kwargs):
        assert (provider,operation)==('ozon','reviews')
        cursor=kwargs['body'].get('last_id',''); calls.append(cursor)
        pages={
            '':([item('known',100),item('new',1),item('new',1)],True,'head2'),
            'head2':([item('known',100),item('new2')],True,'head3'),
            'head3':([item('known',100)],True,'head4'),
            'old':([item('done'),item('archive1')],True,'old2'),
            'old2':([item('archive2')],True,'old3'),
            'old3':([item('archive3')],False,'end')}
        rows,more,cursor2=pages[cursor]
        return {'reviews':rows,'has_next':more,'last_id':cursor2}
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    reply=AsyncMock(return_value={'state':'answer_pending','text':'existing seller reply'})
    monkeypatch.setattr(ozon_reviews,'seller_reply',reply)
    checkpoints=[]
    with Session() as db:
        total=scan(db,checkpoints,resume={'last_id':'old','processed':576946,'page_done_ids':['done']})
        assert total==576949
        first=checkpoints[0]
        assert (first['last_id'],first['processed'],first['page_done_ids'])==('old',576946,['done'])
        assert first['fresh_head']['active']
        rows={r.wb_review_id:r for r in db.scalars(select(Review))}
        assert rows['new'].is_answered and rows['new'].status=='answer_pending'
        assert rows['new2'].received_at and not rows['new2'].is_answered
        assert rows['known'].existing_answer=='old answer'
        assert not db.scalars(select(Draft)).all()
        assert not db.scalars(select(Job)).all()
    assert calls==['','old','head2','old2','head3','old3']
    assert imported==['new','archive1','new2','archive2','archive3']
    assert [a.args[1] for a in reply.await_args_list]==['new']
    assert checkpoints[-1]['fresh_head']['active'] is False
    assert checkpoints[-1]['fresh_head']['inserted']==2


def test_yield_mid_head_and_after_page_keeps_old_cursor_and_one_comment(monkeypatch):
    calls=fixture(monkeypatch)
    async def request(provider,operation,**kwargs):
        cursor=kwargs['body'].get('last_id',''); calls.append(cursor)
        if cursor=='': return {'reviews':[item('one',1),item('two')],'has_next':True,'last_id':'new-head'}
        if cursor=='old': return {'reviews':[item('old1')],'has_next':True,'last_id':'old2'}
        return {'reviews':[],'has_next':False}
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    replies=AsyncMock(return_value={'state':'published','text':'confirmed seller'})
    monkeypatch.setattr(ozon_reviews,'seller_reply',replies)
    checkpoints=[]
    resume={'last_id':'old','processed':20,'page_done_ids':['already']}
    def yield_after_first(state):
        if state['fresh_head'].get('page_done_ids')==['one']: raise QueueYield()
    with Session() as db, pytest.raises(QueueYield):
        scan(db,checkpoints,resume=resume,callback=yield_after_first)
    saved=checkpoints[-1]
    assert saved['last_id']=='old' and saved['processed']==20 and saved['page_done_ids']==['already']
    assert saved['fresh_head']['last_id']=='' and saved['fresh_head']['page_done_ids']==['one']
    def yield_after_head(state):
        if state['fresh_head'].get('archive_turn'): raise QueueYield()
    with Session() as db, pytest.raises(QueueYield):
        scan(db,checkpoints,resume=saved,callback=yield_after_head)
    saved=checkpoints[-1]
    assert saved['fresh_head']['last_id']=='new-head' and saved['fresh_head']['archive_turn']
    with Session() as db:
        assert scan(db,checkpoints,resume=saved)==21
    assert calls==['','','old','new-head','old2']
    assert replies.await_count==1


def test_comment_read_failure_does_not_expose_unchecked_receipt(monkeypatch):
    calls=fixture(monkeypatch)
    clock=[100000.]
    monkeypatch.setattr(ozon_reviews.time,'time',lambda:clock[0])
    async def request(provider,operation,**kwargs):
        cursor=kwargs['body'].get('last_id',''); calls.append(cursor)
        if cursor=='old': return {'reviews':[item('archive')], 'has_next':True,'last_id':'old2'}
        return {'reviews':[item('fresh',1)] if cursor=='' else [],'has_next':False}
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    replies=AsyncMock(side_effect=[ValueError('ozon: HTTP 429'),{'state':'published','text':'already replied'}])
    monkeypatch.setattr(ozon_reviews,'seller_reply',replies)
    checkpoints=[]
    with Session() as db, pytest.raises(ozon_reviews.FreshHeadDeferred) as exc:
        scan(db,checkpoints,resume={'last_id':'old','processed':75})
    saved=checkpoints[-1]
    assert saved['fresh_head']['archive_turn'] and saved['fresh_head']['retry_at']==exc.value.retry_at
    clock[0]=exc.value.retry_at+1
    with Session() as db:
        assert not db.scalar(select(Review.id))
        assert scan(db,checkpoints,resume=saved)==76
        row=db.scalar(select(Review).where(Review.wb_review_id=='fresh'))
        assert row.is_answered and row.status=='published'
    assert calls==['','old','','old2']
    assert replies.await_count==2


@pytest.mark.parametrize('enabled,connected,allow',[(False,True,True),(True,False,True),(True,True,False)])
def test_no_head_if_schedule_off_or_disconnected_or_manual(monkeypatch,enabled,connected,allow):
    calls=fixture(monkeypatch,enabled,connected)
    async def request(provider,operation,**kwargs):
        calls.append(kwargs['body'].get('last_id',''));return {'reviews':[], 'has_next':False}
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    checkpoints=[]
    with Session() as db:
        assert scan(db,checkpoints,resume={'last_id':'old','processed':10},allow=allow)==10
    assert calls==['old']


def test_initial_history_from_head_does_not_duplicate_first_page(monkeypatch):
    calls=fixture(monkeypatch)
    async def request(provider,operation,**kwargs):
        cursor=kwargs['body'].get('last_id',''); calls.append(cursor)
        return {'reviews':[item('new')], 'has_next':True,'last_id':'old'} if not cursor else {'reviews':[],'has_next':False}
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    checkpoints=[]
    with Session() as db:
        assert scan(db,checkpoints)==1
    assert calls==['','old']
    assert checkpoints[0]['fresh_head']['active'] is False


def test_schedule_disabled_between_receipt_intent_and_comment_no_head_call(monkeypatch):
    calls=fixture(monkeypatch)
    async def request(provider,operation,**kwargs):
        cursor=kwargs['body'].get('last_id',''); calls.append(cursor)
        return {'reviews':[item('fresh',1)] if not cursor else [],'has_next':False}
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    reply=AsyncMock(return_value={'state':'absent','text':''})
    monkeypatch.setattr(ozon_reviews,'seller_reply',reply)
    checkpoints=[]
    with Session() as db:
        def disable(state):
            if state['fresh_head'].get('page_new'):
                set_setting(db,'automation_schedule',{'enabled':False})
                db.commit()
        assert scan(db,checkpoints,resume={'last_id':'old','processed':10},callback=disable)==10
        assert not db.scalar(select(Review.id))
    assert calls==['','old'] and reply.await_count==0


def test_head_cap_returns_history_and_does_not_overrun_page_limit(monkeypatch):
    calls=fixture(monkeypatch)
    monkeypatch.setattr(ozon_reviews,'HEAD_MAX_PAGES',2)
    async def request(provider,operation,**kwargs):
        cursor=kwargs['body'].get('last_id',''); calls.append(cursor)
        pages={'':([item('n1')],True,'h2'),'h2':([item('n2')],True,'h3'),
            'old':([item('a1')],True,'old2'),'old2':([item('a2')],True,'old3'),
            'old3':([],False,'end')}
        rows,more,next_cursor=pages[cursor]
        return {'reviews':rows,'has_next':more,'last_id':next_cursor}
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    checkpoints=[]
    with Session() as db:
        assert scan(db,checkpoints,resume={'last_id':'old','processed':4})==6
    assert calls==['','old','h2','old2','old3']
    assert checkpoints[-1]['fresh_head']['capped'] and not checkpoints[-1]['fresh_head']['active']


def test_capped_head_continues_saved_cursor_after_interval(monkeypatch):
    calls=fixture(monkeypatch)
    clock=[100000.]
    monkeypatch.setattr(ozon_reviews.time,'time',lambda:clock[0])
    monkeypatch.setattr(ozon_reviews,'HEAD_MAX_PAGES',1)
    async def request(provider,operation,**kwargs):
        cursor=kwargs['body'].get('last_id',''); calls.append(cursor)
        pages={'':([item('n1')],True,'h2'),'h2':([item('n2')],False,'end'),
            'old':([item('a1')],True,'old2'),'old2':([item('a2')],False,'end')}
        rows,more,next_cursor=pages[cursor]
        return {'reviews':rows,'has_next':more,'last_id':next_cursor}
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    checkpoints=[]
    def pause_after_archive(state):
        if state['last_id']=='old2': raise QueueYield()
    with Session() as db, pytest.raises(QueueYield):
        scan(db,checkpoints,resume={'last_id':'old','processed':4},callback=pause_after_archive)
    saved=checkpoints[-1]
    assert saved['fresh_head']['capped'] and saved['fresh_head']['last_id']=='h2'
    clock[0]+=3601
    with Session() as db:
        assert scan(db,checkpoints,resume=saved)==6
    assert calls==['','old','h2','old2']
    assert not checkpoints[-1]['fresh_head']['capped']


def test_worker_uses_scheduled_head_and_retains_backoff_and_history(monkeypatch):
    from app import main
    from app.queue_policy import next_job
    calls=fixture(monkeypatch)
    clock=[100000.]
    monkeypatch.setattr(ozon_reviews.time,'time',lambda:clock[0])
    request=AsyncMock(side_effect=[ValueError('ozon: HTTP 429'),
        {'reviews':[item('a1')],'has_next':True,'last_id':'old2'},
        ValueError('ozon: HTTP 429'),
        {'reviews':[item('a2')],'has_next':True,'last_id':'old3'},
        {'reviews':[item('fresh')],'has_next':False},
        {'reviews':[],'has_next':False}])
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    with Session() as db:
        db.add(Job(id='historic',kind='reviews',result={'account_id':'ozon-test','scheduled':True,
            'checkpoint':{'last_id':'old','processed':576946,'page_done_ids':['prior']}}));db.commit()
    asyncio.run(main.execute_job('historic'))
    with Session() as db:
        j=db.get(Job,'historic')
        assert j.status=='queued' and j.result['wait_reason']=='retry' and j.result['retry_at']>clock[0]
        assert j.result['checkpoint']['last_id']=='old' and j.result['checkpoint']['processed']==576946
        assert j.result['checkpoint']['page_done_ids']==['prior']
        assert j.result['checkpoint']['fresh_head']['active']
        assert j.result['failure_attempts']==0
        assert next_job(db,('reviews',)) is None
        assert not db.scalar(select(Review.id))
        due=j.result['retry_at']
    clock[0]=due+1
    asyncio.run(main.execute_job('historic'))
    with Session() as db:
        j=db.get(Job,'historic')
        assert j.status=='queued' and j.result['failure_attempts']==0
        assert j.result['checkpoint']['last_id']=='old2' and j.result['checkpoint']['processed']==576947
        assert j.result['checkpoint']['fresh_head']['failure_attempts']==2
        assert next_job(db,('reviews',)) is None
        due=j.result['retry_at']
    clock[0]=due+1
    asyncio.run(main.execute_job('historic'))
    with Session() as db:
        assert db.get(Job,'historic').status=='completed'
        assert db.get(Job,'historic').result['processed']==576948
        assert len(db.scalars(select(Review)).all())==3
        assert len(db.scalars(select(Job)).all())==1
    assert [a.kwargs['body'].get('last_id','') for a in request.await_args_list]==['','old','','old2','','old3']


def test_worker_manual_review_import_does_not_add_head(monkeypatch):
    from app import main
    calls=fixture(monkeypatch)
    request=AsyncMock(return_value={'reviews':[],'has_next':False})
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    with Session() as db:
        db.add(Job(id='manual',kind='reviews',result={'account_id':'ozon-test',
            'checkpoint':{'last_id':'old','processed':13}}));db.commit()
    asyncio.run(main.execute_job('manual'))
    with Session() as db:
        assert db.get(Job,'manual').status=='completed'
    assert [a.kwargs['body'].get('last_id','') for a in request.await_args_list]==['old']


def test_head_error_during_checkpoint_yield_still_preserves_provider_cooldown(monkeypatch):
    fixture(monkeypatch)
    monkeypatch.setattr(ozon_reviews.guard,'request',AsyncMock(side_effect=ValueError('ozon: HTTP 429')))
    saved=[]
    def yield_when_deferred(state):
        if state['fresh_head'].get('retry_at'):
            raise QueueYield()
    with Session() as db, pytest.raises(ozon_reviews.FreshHeadDeferred) as exc:
        scan(db,saved,resume={'last_id':'opaque-history','processed':23},callback=yield_when_deferred)
    assert saved[-1]['last_id']=='opaque-history'
    assert saved[-1]['fresh_head']['retry_at']==exc.value.retry_at
    assert saved[-1]['fresh_head']['archive_turn']


def test_head_defer_neither_increments_nor_resets_existing_history_failures(monkeypatch):
    from app import main
    fixture(monkeypatch)
    clock=[100000.]
    monkeypatch.setattr(ozon_reviews.time,'time',lambda:clock[0])
    request=AsyncMock(side_effect=[ValueError('head read unavailable'),ValueError('history read unavailable')])
    monkeypatch.setattr(ozon_reviews.guard,'request',request)
    with Session() as db:
        db.add(Job(id='historic',kind='reviews',max_attempts=3,result={'account_id':'ozon-test',
            'scheduled':True,'failure_attempts':2,'checkpoint':{'last_id':'old','processed':15}}))
        db.commit()
    asyncio.run(main.execute_job('historic'))
    with Session() as db:
        j=db.get(Job,'historic')
        assert j.status=='queued' and j.result['failure_attempts']==2
        assert j.result['checkpoint']['fresh_head']['last_error_type']=='ValueError'
        assert 'head read unavailable' not in str(j.result['checkpoint'])
        clock[0]=j.result['retry_at']+1
    asyncio.run(main.execute_job('historic'))
    with Session() as db:
        j=db.get(Job,'historic')
        assert j.status=='failed' and j.result['failure_attempts']==3
        assert (j.result['checkpoint']['last_id'],j.result['checkpoint']['processed'])==('old',15)
        assert len(db.scalars(select(Job)).all())==1
    assert [a.kwargs['body'].get('last_id','') for a in request.await_args_list]==['','old']
