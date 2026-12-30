from datetime import datetime,timezone,timedelta
from unittest.mock import AsyncMock
import pytest
import asyncio
from app import fbs_monitor as m
from test_penalty_connection import seed_tokens,jwt
from app.penalty_connection import PREFIX

def test_read_only_fbs_coverage():
    now=datetime(2026,12,29,tzinfo=timezone.utc)
    def row(id, allowed=True,cargo=1):
        return dict(id=id,deliveryType='fbs',isPickupPointShipmentAllowed=allowed,
                    cargoType=cargo,createdAt=(now-timedelta(hours=21)).isoformat(),
                    address={'fullAddress':'private'},comment='private')
    orders=[row(1,False),row(2,None),row(3),row(4),row(5,cargo=2),row(6),row(7,cargo=3)]
    statuses=[dict(id=i,supplierStatus='complete' if i==3 else 'new',
                   wbStatus='sold' if i==4 else 'waiting') for i in [1,2,3,4,5,7]]
    request=AsyncMock(side_effect=[{'orders':orders,'next':0},{'orders':[]},
                                   {'orders':statuses},{'orders':[{'orderID':3,'supplyID':'WB-test'}]}, {'id':'WB-test','done':False}])
    r=asyncio.run(m.collect('test',current=now,request=request))
    assert r['pvz_denied']==1 and r['pvz_unknown']==1 and r['redispatch']==1
    assert r['awaiting_acceptance']==1 and r['age_warning']==4
    assert r['status_unknown']==1 and r['time_unknown']==1
    assert 5 in r['order_ids']['time_unknown'] and 7 in r['order_ids']['age_warning']
    assert 'private' not in str(r)
    assert [c.args for c in request.await_args_list]==[('wb','fbs_orders'),('wb','fbs_new'),('wb','fbs_status'),('wb','fbs_reshipment'),('wb','fbs_supply')]

def test_bad_cursor_and_api_failure_not_empty_success():
    row={'id':1,'deliveryType':'fbs'}
    with pytest.raises(ValueError):
        asyncio.run(m.collect('test',current=datetime.now(timezone.utc),request=AsyncMock(side_effect=[{'orders':[row],'next':7},{'orders':[row],'next':7}])))
    with pytest.raises(RuntimeError):
        asyncio.run(m.collect('test',current=datetime.now(timezone.utc),request=AsyncMock(side_effect=RuntimeError('test'))))

def test_allowlisted_operations():
    from app.security import guard
    for name in ('fbs_orders','fbs_new','fbs_reshipment','fbs_status'):
        method,url=guard.validate('wb',name)
        assert method=='GET' or name=='fbs_status' and method=='POST'
        assert url.startswith('https://marketplace-api.wildberries.ru/api/v3/')
        with pytest.raises(ValueError):guard.validate('wb',name,url='https://invalid.example')

def test_per_store_opt_in_and_owner_only_notification(client):
    from app.db import Session, StoreProfile,Account,User
    from app.security import encrypt_secret
    from app import notification_center as center
    with Session() as db:
        db.add(StoreProfile(id='fbs1',name='WB1',provider='wb'))
        db.add(StoreProfile(id='fbs2',name='WB2',provider='wb'))
        db.add(StoreProfile(id='fbs3',name='Ozon',provider='ozon'))
        for sid in ('fbs1','fbs2','fbs3'):
            seed_tokens(db,sid)
        db.add(User(id='fbs-member',username='fbs-member',display_name='Member',password_hash='unused',role='member',enabled=True))
        db.commit()
        assert m.plan(db,10000)==[]
        m.set_enabled(db,'fbs1','owner',True)
        m.set_enabled(db,'fbs3','owner',True)
        db.commit()
        assert [x[1] for x in m.plan(db,10000)]==['fbs1']
        center.report_incident(db,m.NOTICE,'Контроль FBS','Test','warning','fbs1','owner')
        # Even accidental severity escalation cannot dispatch a Telegram.
        center.report_incident(db,m.NOTICE,'Контроль FBS','Test','error','fbs1','owner')
        db.commit()
        assert center.pending_telegram(db)==[]
        assert not any(n['kind'].endswith(m.NOTICE) for n in center.snapshot(db,'fbs-member')['items'])
        assert any(n['kind'].endswith(m.NOTICE) for n in center.snapshot(db,'owner')['items'])
        m.set_enabled(db,'fbs1','owner',False)
        db.commit()
        assert m.plan(db,10000)==[]
        assert not any(n['kind'].endswith(m.NOTICE) for n in center.snapshot(db,'owner')['items'])

def test_tick_failure_and_token_change_are_not_success(client, monkeypatch):
    from app.db import Session, StoreProfile,Account
    from app.security import encrypt_secret
    with Session() as db:
        db.add(StoreProfile(id='fbs1',name='WB1',provider='wb'))
        seed_tokens(db,'fbs1')
        db.commit()
        m.set_enabled(db,'fbs1','owner',True);db.commit()
    async def unavailable(*a,**kw):raise ValueError('wb: HTTP 403. test')
    monkeypatch.setattr(m,'collect',unavailable)
    asyncio.run(m.tick())
    with Session() as db:
        cfg=m.state(db,'fbs1');assert cfg['status']=='token_or_scope'
        assert 'snapshot' not in cfg
        assert m.plan(db,cfg['last_attempt']+1)==[]
        m.set_enabled(db,'fbs1','owner',True);db.commit()
    async def changed(*a,**kw):
        with Session() as db:
            db.get(Account,PREFIX+'fbs1').encrypted_token=encrypt_secret('replacement')
            db.commit()
        return {'orders':0,'checked_at':'2026-12-29'}
    monkeypatch.setattr(m,'collect',changed);asyncio.run(m.tick())
    with Session() as db:
        cfg=m.state(db,'fbs1');assert 'snapshot' not in cfg


def test_status_missing_and_pagination_unknown():
    now=datetime(2026,12,29,tzinfo=timezone.utc)
    r=asyncio.run(m.collect('test',current=now,request=AsyncMock(side_effect=[
        {'orders':[{'id':1,'deliveryType':'fbs'}],'next':99},
        {'orders':[{'id':2,'deliveryType':'fbs'}],'next':0},{'orders':[]},
        {'orders':[{'id':1,'supplierStatus':'new','wbStatus':'waiting'}]},
        {'orders':[]}])) )
    assert r['orders']==2 and r['status_unknown']==1 and r['time_unknown']==1
    assert r['pvz_unknown']==1 and r['order_ids']['status_unknown']==[2]

def test_success_public_state_binding_and_rate_limited_snapshot(client,monkeypatch):
    from app.db import Session,StoreProfile,Account
    from app.security import encrypt_secret
    with Session() as db:
        db.add(StoreProfile(id='fbs1',name='WB1',provider='wb'))
        seed_tokens(db,'fbs1')
        db.commit()
        m.set_enabled(db,'fbs1','owner',True);db.commit()
    async def collected(*a,**kw):
        return {'orders':0,'checked_at':'2026-12-29','redispatch':0,'pvz_denied':0,'awaiting_acceptance':0,'age_warning':0,'status_unknown':0,'pvz_unknown':0,'time_unknown':0}
    monkeypatch.setattr(m,'collect',collected);asyncio.run(m.tick())
    with Session() as db:
        assert m.public_state(db,'fbs1')['snapshot']['orders']==0
        cfg=m.state(db,'fbs1');cfg['last_attempt']=0
        m.set_setting(db,m.key('fbs1'),cfg);db.commit()
    async def limited(*a,**kw):raise ValueError('wb: HTTP 429. test')
    monkeypatch.setattr(m,'collect',limited);asyncio.run(m.tick())
    with Session() as db:
        visible=m.public_state(db,'fbs1')
        assert set(visible)=={'enabled','status','snapshot'} and visible['status']=='rate_limit'
        db.get(Account,PREFIX+'fbs1').encrypted_token=encrypt_secret('replacement')
        db.commit()
        assert 'snapshot' not in m.public_state(db,'fbs1')

def test_no_overlapping_poll_and_pause_during_inflight(client,monkeypatch):
    from app.db import Session,StoreProfile,Account
    from app.security import encrypt_secret
    with Session() as db:
        db.add(StoreProfile(id='fbs1',name='WB1',provider='wb'))
        seed_tokens(db,'fbs1')
        db.commit()
        m.set_enabled(db,'fbs1','owner',True);db.commit()
    async def simulate():
        entered=asyncio.Event();released=asyncio.Event();calls=[]
        async def collect(token,**kw):
            calls.append(token);entered.set();await released.wait()
            return {'orders':0}
        monkeypatch.setattr(m,'collect',collect)
        task=asyncio.create_task(m.tick());await entered.wait()
        await m.tick()
        assert len(calls)==1 and calls[0].startswith('synthetic.')
        with Session() as db:
            m.set_enabled(db,'fbs1','owner',False);db.commit()
        released.set();await task
        with Session() as db:
            assert m.public_state(db,'fbs1')=={'enabled':False}
    asyncio.run(simulate())

def test_owner_route_authorization_and_store(client,monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import Session,StoreProfile,Account,User
    from app.security import encrypt_secret
    from argon2 import PasswordHasher
    with Session() as db:
        db.add(StoreProfile(id='fbs1',name='WB1',provider='wb'))
        db.add(StoreProfile(id='fbs2',name='Ozon',provider='ozon'))
        seed_tokens(db,'fbs1')
        db.add(User(id='fbs-member',username='fbs-member',display_name='Member',password_hash=PasswordHasher().hash('member-pass-12345'),role='member',enabled=True,must_change_password=False,store_ids=['fbs1']))
        db.commit()
    assert client.get('/fbs-monitor/fbs1').status_code==409
    assert client.post('/stores/fbs1/activate').status_code==200
    assert client.get('/fbs-monitor/fbs1').json()=={}
    assert client.patch('/fbs-monitor/fbs1',json={'enabled':True}).json()=={'enabled':True}
    assert client.get('/fbs-monitor/fbs2').status_code==404
    assert client.get('/fbs-monitor/missing').status_code==404
    with TestClient(app,headers={'Origin':'http://127.0.0.1:3000'}) as member:
        login=member.post('/auth/login',json={'username':'fbs-member','password':'member-pass-12345'})
        assert login.status_code==200
        member.headers['X-CSRF-Token']=login.json()['csrf']
        assert member.get('/fbs-monitor/fbs1').status_code==403
        assert member.patch('/fbs-monitor/fbs1',json={'enabled':False}).status_code==403
    assert client.get('/fbs-monitor/fbs1').json()=={'enabled':True}

def test_pacing_conflicts_and_exact_redacted_repeats():
    now=datetime(2026,12,29,tzinfo=timezone.utc)
    age=(now-timedelta(hours=21)).isoformat()
    def row(id, allowed=True, **extra):return dict(id=id,cargoType=1,createdAt=age,isPickupPointShipmentAllowed=allowed,**extra)
    a=row(1,False);b=row(2,False);c=row(3,False);d=row(4,False)
    status=lambda id,s='new':dict(id=id,supplierStatus=s,wbStatus='waiting')
    replies=[{'orders':[a,b,c,d],'next':7},
             {'orders':[row(1,True),row(2,False,comment='private')],'next':0},
             {'orders':[row(4,True)]},
             {'orders':[status(1),status(2),status(2),status(3),status(3,'complete'),status(4)]},
             {'orders':[]}]
    t=[0.0];starts=[]
    async def req(*a,**kw):
        starts.append(t[0]);return replies.pop(0)
    async def sleep(n):t[0]+=n
    result=asyncio.run(m.collect('test',current=now,request=req,monotonic=lambda:t[0],sleep=sleep))
    assert min(y-x for x,y in zip(starts,starts[1:]))>=.19999
    assert result['coverage_partial'] and result['order_ids']['status_unknown']==[1,3,4]
    assert result['status_causes']=={'missing':0,'unrecognized':0,'conflict':3}
    assert result['order_ids']['pvz_denied']==[2] and result['order_ids']['age_warning']==[2]

def test_reconnect_resolves_old_warning(client):
    from app.db import Session,StoreProfile,Account
    from app.security import encrypt_secret
    from app import notification_center as center
    with Session() as db:
        db.add(StoreProfile(id='fbs1',name='WB1',provider='wb'))
        seed_tokens(db,'fbs1')
        db.commit()
        m.set_enabled(db,'fbs1','owner',True)
        cfg=m.state(db,'fbs1');cfg.update(snapshot={'orders':2},snapshot_binding=m.fingerprint(db.get(Account,PREFIX+'fbs1').encrypted_token))
        m.set_setting(db,m.key('fbs1'),cfg)
        center.report_incident(db,m.NOTICE,'Контроль FBS','Old data','warning','fbs1','owner')
        db.commit()
    assert client.post('/stores/fbs1/connection',json={'token':'replacement-token','client_id':'','business_id':''}).status_code==200
    with Session() as db:
        assert m.public_state(db,'fbs1')=={'enabled':False}
        assert not any(n['kind'].endswith(m.NOTICE) for n in center.snapshot(db,'owner')['items'])

def test_no_guard_retry_burst_for_fbs_429(client,monkeypatch):
    import httpx
    from app.security import guard
    hits=[]
    async def respond(request):
        hits.append((request.method,request.url.path))
        return httpx.Response(429,headers={'Retry-After':'60'})
    monkeypatch.setattr(guard,'transport',httpx.MockTransport(respond))
    with pytest.raises(ValueError,match=r'HTTP 429'):
        asyncio.run(guard.request('wb','fbs_new',token='test-only'))
    assert hits==[('GET','/api/v3/orders/new')]

@pytest.mark.parametrize('upstream,classification,expected',[
    ('wb: HTTP 401. private-detail','token_or_scope','Маркетплейс'),
    ('wb: HTTP 403. private-detail','token_or_scope','Маркетплейс'),
    ('wb: HTTP 429. private-detail','rate_limit','не раньше чем через 5 мин'),
    ('private-detail','unavailable','WB API недоступен'),
])
def test_failure_notification_matches_classification_only(client,monkeypatch,upstream,classification,expected):
    from app.db import Session,StoreProfile,Account
    from app.security import encrypt_secret
    with Session() as db:
        db.add(StoreProfile(id='fbs1',name='WB1',provider='wb'))
        seed_tokens(db,'fbs1')
        db.commit()
        m.set_enabled(db,'fbs1','owner',True);db.commit()
    async def fail(*args,**kwargs):raise ValueError(upstream)
    messages=[]
    monkeypatch.setattr(m,'collect',fail)
    monkeypatch.setattr(m,'report_incident',lambda db,key,title,message,*args:messages.append(message))
    asyncio.run(m.tick())
    with Session() as db:assert m.public_state(db,'fbs1')['status']==classification
    assert len(messages)==1 and expected in messages[0] and 'private-detail' not in messages[0] and 'test-only' not in messages[0]
    if classification=='rate_limit':assert 'менять ключ не требуется' in messages[0] and 'Маркетплейс' not in messages[0]

@pytest.mark.parametrize('pages,cursors',[
    ([{'orders':[],'next':None}],[0]),
    ([{'orders':[],'next':0}],[0]),
    ([{'orders':[],'next':7},{'orders':[],'next':7}],[0,7]),
    ([{'orders':[],'next':7},{'orders':[],'next':8},{'orders':[],'next':None}],[0,7,8]),
])
def test_documented_empty_pages_complete(pages,cursors):
    request=AsyncMock(side_effect=[*pages,{'orders':[]},{'orders':[]}])
    result=asyncio.run(m.collect('synthetic',current=datetime.now(timezone.utc),request=request))
    assert result['orders']==0
    assert [call.kwargs['params']['next'] for call in request.await_args_list if call.args==('wb','fbs_orders')]==cursors
    assert [call.args for call in request.await_args_list[-2:]]==[('wb','fbs_new'),('wb','fbs_reshipment')]


@pytest.mark.parametrize('pages',[
    [{'orders':[]}],
    [{'orders':[],'next':False}],
    [{'orders':[],'next':True}],
    [{'orders':[],'next':-1}],
    [{'orders':[],'next':'0'}],
    [{'orders':[{'id':1}],'next':None}],
    [{'orders':[],'next':7},{'orders':[],'next':8},{'orders':[],'next':7}],
    [{'orders':[],'next':7},{'orders':[{'id':1}],'next':7}],
])
def test_invalid_or_cyclic_cursor_never_confirms(pages):
    with pytest.raises(ValueError):
        asyncio.run(m.collect('synthetic',current=datetime.now(timezone.utc),request=AsyncMock(side_effect=pages)))


def test_empty_advances_preserve_page_limit(monkeypatch):
    monkeypatch.setattr(m,'MAX_PAGES',3)
    request=AsyncMock(side_effect=[{'orders':[],'next':x} for x in (1,2,3)])
    with pytest.raises(ValueError,match='page_limit'):
        asyncio.run(m.collect('synthetic',current=datetime.now(timezone.utc),request=request))
    assert request.await_count==3

@pytest.mark.parametrize('value,expected',[(1,1),('1',1),(2**63-1,2**63-1),(str(2**63-1),2**63-1)])
def test_exact_order_id_transport(value,expected):
    assert m.order_id({'id':value},stage='fbs_orders')==expected


@pytest.mark.parametrize('row,reason',[
    ({},'order_id_missing'),({'orderID':1},'order_id_missing'),({'id':None},'order_id_null'),
    ({'id':False},'order_id_type'),({'id':True},'order_id_type'),({'id':1.0},'order_id_type'),
    ({'id':-1},'order_id_range'),({'id':0},'order_id_range'),({'id':2**63},'order_id_range'),
    ({'id':str(2**63)},'order_id_range'),({'id':'01'},'order_id_format'),
    ({'id':' 1'},'order_id_format'),({'id':'1 '},'order_id_format'),({'id':'1e3'},'order_id_format'),
    ({'id':'١'},'order_id_format'),({'id':'1.0'},'order_id_format'),
    ({'id':1,'orderID':2},'order_id_conflict'),({'id':1,'orderID':True},'order_id_type'),
])
def test_bad_order_id_not_coerced_or_inferred(row,reason):
    with pytest.raises(ValueError,match='^'+reason+'$') as err:
        m.order_id(row,stage='fbs_orders')
    assert err.value.fbs_stage=='fbs_orders'


def test_documented_id_fields_normalize_exactly_across_all_endpoints():
    now=datetime(2026,12,29,tzinfo=timezone.utc)
    row={'id':'123','cargoType':1,'createdAt':(now-timedelta(hours=21)).isoformat(),'isPickupPointShipmentAllowed':True}
    request=AsyncMock(side_effect=[
        {'orders':[row],'next':0},{'orders':[{**row,'id':123,'orderID':'123'}]},
        {'orders':[{'id':'123','supplierStatus':'new','wbStatus':'waiting'}]},
        {'orders':[{'orderID':'123','id':123}]}])
    result=asyncio.run(m.collect('synthetic',current=now,request=request))
    assert result['orders']==1 and result['redispatch']==1 and result['age_warning']==1
    assert request.await_args_list[2].kwargs['body']['orders']==[123]


@pytest.mark.parametrize('stage,responses',[
    ('fbs_orders',[{'orders':[{'id':None}],'next':0}]),
    ('fbs_new',[{'orders':[],'next':0},{'orders':[{'id':None}]}]),
    ('fbs_status',[{'orders':[{'id':123}],'next':0},{'orders':[]},{'orders':[{'id':None}]}]),
])
def test_order_id_rejection_has_safe_stage_on_each_endpoint(stage,responses):
    with pytest.raises(ValueError,match='^order_id_null$') as err:
        asyncio.run(m.collect('synthetic',current=datetime.now(timezone.utc),request=AsyncMock(side_effect=responses)))
    assert err.value.fbs_stage==stage


def test_reshipment_does_not_fallback_to_id():
    with pytest.raises(ValueError,match='^order_id_missing$'):
        m.order_id({'id':123},'orderID','fbs_reshipment')


@pytest.mark.parametrize('stage,expected',[('fbs_orders','id'),('fbs_new','id'),('fbs_status','id'),('fbs_reshipment','orderID/orderId')])
def test_diagnostics_publish_only_fixed_expected_field(stage,expected):
    from app.penalty_connection import monitor_readback
    cfg={'enabled':True,'status':'unavailable','check_binding':'bound','failure_reason':'order_id_missing','failure_stage':stage}
    result=monitor_readback(cfg,'bound','fbs')
    assert result['expected_field']==expected
    assert result['reason']=='order_id_missing' and result['stage']==stage
    assert 'bound' not in str(result)

@pytest.mark.parametrize('bad,reason',[
    ({'orders':[{'id':987654321}]},'order_id_missing'),
    ({'orders':[{'orderID':1},{'orderID':None}]},'order_id_null'),
    ({'orders':[{'orderID':1},{'orderID':1,'id':2}]},'order_id_conflict'),
    ({'orders':[{'orderID':1.0}]},'order_id_type'),
    ({'orders':{}},'invalid_response'),
])
def test_malformed_reshipment_preserves_independent_metrics_unknown_not_zero(bad,reason):
    now=datetime(2026,12,29,tzinfo=timezone.utc)
    row={'id':123,'cargoType':1,'createdAt':(now-timedelta(hours=21)).isoformat(),'isPickupPointShipmentAllowed':False}
    request=AsyncMock(side_effect=[
        {'orders':[row],'next':0},{'orders':[]},
        {'orders':[{'id':123,'supplierStatus':'new','wbStatus':'waiting'}]},
        bad])
    r=asyncio.run(m.collect('synthetic',current=now,request=request))
    assert r['orders']==1 and r['pvz_denied']==1 and r['age_warning']==1
    assert r['redispatch'] is None and r['coverage_partial']
    assert 'redispatch' not in r['order_ids']
    assert r['redispatch_error']=={'reason':reason,'stage':'fbs_reshipment'}
    assert '987654321' not in str(r)


@pytest.mark.parametrize('upstream',['wb: HTTP 429. test','wb: HTTP 401. test','wb: HTTP 503. test'])
def test_reshipment_transport_error_is_not_treated_as_parse_only_partial(upstream):
    request=AsyncMock(side_effect=[{'orders':[],'next':0},{'orders':[]},ValueError(upstream)])
    with pytest.raises(ValueError,match=upstream):
        asyncio.run(m.collect('synthetic',current=datetime.now(timezone.utc),request=request))


def test_partial_redispatch_persisted_with_warning_and_not_confirmed(client,monkeypatch):
    from app.db import Session,StoreProfile
    from app.penalty_connection import monitor_readback
    with Session() as db:
        db.add(StoreProfile(id='fbs1',name='WB1',provider='wb'))
        seed_tokens(db,'fbs1');db.commit()
        m.set_enabled(db,'fbs1','owner',True);db.commit()
    async def collect(token,*,current):
        request=AsyncMock(side_effect=[{'orders':[],'next':0},{'orders':[]},{'orders':[{'id':999}]}])
        return await original(token,current=current,request=request)
    original=m.collect
    messages=[]
    monkeypatch.setattr(m,'collect',collect)
    monkeypatch.setattr(m,'report_incident',lambda db,key,title,message,*args:messages.append(message))
    asyncio.run(m.tick())
    with Session() as db:
        cfg=m.state(db,'fbs1');visible=m.public_state(db,'fbs1')
        assert cfg['status']=='partial' and visible['snapshot']['redispatch'] is None
        check=monitor_readback(cfg,cfg['check_binding'],'fbs')
        assert check['status']=='partial' and check['reason']=='order_id_missing' and check['expected_field']=='orderID/orderId'
    assert messages and 'Не удалось проверить повторные отгрузки' in messages[0] and '999' not in messages[0]

def test_live_reshipment_casing_fourteen_unique_int_rows_and_legacy_casing():
    # Synthetic reproduction of metadata-only observation: 14 integer orderId
    # values; no orderID, id or order_id fields. No actual seller IDs used.
    request=AsyncMock(side_effect=[{'orders':[],'next':0},{'orders':[]},
                                   {'orders':[{'orderId':i} for i in range(1,15)]}])
    r=asyncio.run(m.collect('synthetic',current=datetime.now(timezone.utc),request=request))
    assert r['redispatch']==14 and not r['coverage_partial']
    assert r['order_ids']['redispatch']==list(range(1,15))
    request=AsyncMock(side_effect=[{'orders':[],'next':0},{'orders':[]},
                                   {'orders':[{'orderID':1},{'orderId':'1'},{'orderId':2,'orderID':'2'}]}])
    r=asyncio.run(m.collect('synthetic',current=datetime.now(timezone.utc),request=request))
    assert r['redispatch']==2 and not r['coverage_partial']


@pytest.mark.parametrize('row,reason',[
    ({'orderId':True},'order_id_type'),({'orderId':None},'order_id_null'),
    ({'orderID':None,'orderId':1},'order_id_null'),
    ({'orderID':1,'orderId':True},'order_id_type'),
    ({'orderID':1,'orderId':2},'order_id_conflict'),
    ({'order_id':1},'order_id_missing'),({'id':1},'order_id_missing'),
])
def test_reshipment_exact_alias_only_no_fallback(row,reason):
    with pytest.raises(ValueError,match='^'+reason+'$'):
        m.order_id(row,'orderID','fbs_reshipment')


def test_lowercase_alias_not_accepted_outside_reshipment():
    with pytest.raises(ValueError,match='^order_id_missing$'):
        m.order_id({'orderId':1},'id','fbs_orders')


def test_assessment_text_labels_unknown_and_overlapping_groups():
    result=dict(status_unknown=2,orders=9,redispatch=3,pvz_denied=1,awaiting_acceptance=4,age_warning=5,
                pvz_unknown=0,time_unknown=0,order_ids={'status_unknown':['PRIVATE']})
    message=m.assessment_message(result)
    assert 'статус заданий: 2 из 9' in message and 'повторных отгрузок WB требует сверки' in message
    assert 'нельзя сдать в ПВЗ: 1' in message and 'не подтвердил приёмку: 4' not in message
    assert '20 ч назад или раньше: 5' in message and 'несколько строк' in message and 'не подтверждают штраф' in message
    assert 'PRIVATE' not in message and ': 0' not in message and len(message.splitlines())==5


def test_missing_and_unrecognized_status_causes_are_disjoint():
    packets=[{'orders':[{'id':i} for i in (1,2,3)],'next':0},{'orders':[]},
             {'orders':[{'id':2,'supplierStatus':'private-status','wbStatus':'waiting'},
                        {'id':3,'supplierStatus':'new','wbStatus':'waiting'}]}, {'orders':[]}]
    result=asyncio.run(m.collect('synthetic',current=datetime.now(timezone.utc),request=AsyncMock(side_effect=packets)))
    assert result['status_causes']=={'missing':1,'unrecognized':1,'conflict':0}
    assert result['status_unknown']==2 and result['coverage_partial']
