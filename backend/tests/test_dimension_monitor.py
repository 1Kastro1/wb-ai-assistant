from datetime import datetime, timezone
from unittest.mock import AsyncMock
import pytest
import asyncio
from app import dimension_monitor as m
from test_penalty_connection import seed_tokens,jwt
from app.penalty_connection import PREFIX

MEASURE={'nmId':123,'dimId':45,'width':2,'length':3,'height':4,'volume':0.024,'dt':'2026-12-20T01:00:00Z','photoUrls':['https://evil.invalid/private']}
PENALTY={**MEASURE,'widthSup':1,'lengthSup':3,'heightSup':4,'volumeSup':0.012,'dtBonus':'2026-12-21T00:00:00Z','isValid':False,'penaltyAmount':200,'reversalAmount':0}
def payload(*rows,total=None):return {'data':{'reports':list(rows),'total':len(rows) if total is None else total}}
def pen(**kw):return m.decode(payload({**PENALTY,**kw}),m.OPS[1])[0]

def test_reversal_independent_from_canceled_and_no_urls():
    x=pen();assert x['measurement_status']=='canceled';assert x['financial_status']=='none'
    assert x['photo_count']==1;assert 'evil.invalid' not in str(x)
    assert pen(reversalAmount=100)['financial_status']=='partial'
    assert pen(reversalAmount=200,isValid=True)['financial_status']=='full'
    for value in (None,201,-1,'nan','inf',0.001,True):
        assert pen(reversalAmount=value)['financial_status']=='unknown'

def test_duplicate_held_without_aggregation():
    rows=m.decode(payload(PENALTY,{**PENALTY,'penaltyAmount':300}),m.OPS[1])
    assert rows==[{'nm_id':'123','measurement_id':'45','conflict':True}]
    assert m.decode(payload(PENALTY,PENALTY),m.OPS[1])==rows

def test_exact_keys_and_conflicts():
    measured=m.decode(payload(MEASURE),m.OPS[0])
    assert m.reconcile(measured,[pen()])[0]['warehouse_match']=='exact'
    assert m.reconcile(measured,[pen(dimId=46)])[0]['warehouse_match']=='missing'
    assert m.reconcile(measured,[pen(width=9)])[0]['warehouse_match']=='different_snapshot'
    assert m.reconcile(m.decode(payload(MEASURE,MEASURE),m.OPS[0]),[pen()])[0]['warehouse_match']=='ambiguous'

def test_partial_or_malformed_no_snapshot():
    for obj in [payload(PENALTY,total=2),payload({**PENALTY,'dimId':45.0}),payload({**PENALTY,'nmId':True}),{},payload(total=5001)]:
        with pytest.raises(ValueError):m.decode(obj,m.OPS[1])

def test_fixed_scope_fetch():
    params=m.window(datetime(2026,12,29,tzinfo=timezone.utc));mock=AsyncMock(return_value=payload(MEASURE))
    assert m.INTERVAL==21600
    assert params=={'dateFrom':'2026-11-29T00:00:00Z','dateTo':'2026-12-29T00:00:00Z','limit':1000,'offset':0}
    asyncio.run(m.fetch('synthetic',m.OPS[0],params,request=mock))
    mock.assert_awaited_once_with('wb',m.OPS[0],token='synthetic',params=params)
    with pytest.raises(ValueError):asyncio.run(m.fetch('synthetic','publish',params,request=mock))

def test_pages_complete_only_stable_contiguous():
    first=[{**MEASURE,'dimId':i+1} for i in range(1000)]
    total,rows=m.decode_page(payload(*first,total=1001),m.OPS[0])
    progress=m.append_page({},0,total,rows)
    assert len(progress['rows'])==1000
    total,rows=m.decode_page(payload({**MEASURE,'dimId':1001},total=1001),m.OPS[0],1000,1001)
    complete=m.append_page(progress,1000,total,rows)
    assert len(m.merge_rows(complete['rows']))==1001
    with pytest.raises(ValueError):m.decode_page(payload(total=1000),m.OPS[0],1000,1001)
    with pytest.raises(ValueError):m.append_page(progress,999,1001,rows)
    with pytest.raises(ValueError):m.append_page(progress,1000,1001,progress['rows'][:1])

def seed():
    from app.db import Session,Account,StoreProfile,User
    from app.security import encrypt_secret
    with Session() as db:
        db.add(User(id='user',username='user',display_name='test',password_hash='unused',role='owner',enabled=True))
        db.add(StoreProfile(id='store',name='synthetic',provider='wb'))
        seed_tokens(db,'store')
        db.commit()

def enable(on=True):
    with m.Session() as db:m.configure(db,'store','user',on);db.commit()

def ready():
    # Simulate the passing of six hours, without bypassing cooldown in code.
    with m.Session() as db:
        cfg=m.state(db,'store');cfg['last_attempt']=0;cfg['next_allowed']=0;m.set_setting(db,m.key('store'),cfg)
        token=m.decrypt_secret(db.get(m.Account,PREFIX+'store').encrypted_token)
        m.set_setting(db,m.seller_key(token),{'last':0,'next_allowed':0});m.set_setting(db,m.quota_key(token),{'last':0});db.commit()

def local():
    with m.Session() as db:return m.public_state(db,'store')

def test_tick_default_off_cooldown_complete_and_429(monkeypatch):
    seed()
    calls=[]
    async def fetch(token,operation,params,expected=None):
        calls.append((operation,params))
        obj=MEASURE if operation==m.OPS[0] else PENALTY
        return m.decode_page(payload(obj),operation)
    monkeypatch.setattr(m,'fetch_page',fetch)
    asyncio.run(m.tick());assert calls==[]
    enable();asyncio.run(m.tick());assert local()['status']=='pending_penalties';assert 'snapshot' not in local()
    asyncio.run(m.tick());assert len(calls)==1
    ready();asyncio.run(m.tick());assert len(calls)==2 and calls[0][1]==calls[1][1]
    snap=local()['snapshot'];assert snap['penalties'][0]['financial_status']=='none'
    async def rate_limit(*args):raise ValueError('wb: HTTP 429. test')
    monkeypatch.setattr(m,'fetch_page',rate_limit)
    ready();asyncio.run(m.tick());assert local()['status']=='rate_limit';assert local()['snapshot']==snap

def test_tick_cancellation_and_credential_rotation(monkeypatch):
    from app.db import Account
    from app.security import encrypt_secret
    seed();enable()
    async def fetch_cancel(*args):
        enable(False);enable(True)
        return m.decode_page(payload(MEASURE),m.OPS[0])
    monkeypatch.setattr(m,'fetch_page',fetch_cancel)
    asyncio.run(m.tick());assert 'snapshot' not in local()
    with m.Session() as db:assert 'pending_measures' not in m.state(db,'store')
    ready()
    async def rotated(*args):
        with m.Session() as db:db.get(Account,PREFIX+'store').encrypted_token=encrypt_secret('another-test-only');db.commit()
        return m.decode_page(payload(MEASURE),m.OPS[0])
    monkeypatch.setattr(m,'fetch_page',rotated)
    asyncio.run(m.tick());assert 'snapshot' not in local()
    with m.Session() as db:assert 'pending_measures' not in m.state(db,'store')

def test_dimensions_dates_and_optional_fields():
    x=pen(width=0,prcOver=130.71,dtBonus='bad',dateStart='2026-12-01T00:00:00Z')
    assert x['warehouse']['width'] is None and x['card']['width']=='1'
    assert x['excess_pct']=='130.71' and x['charged_at'] is None
    assert x['multiplier_from'].startswith('2026-12-01') and x['multiplier_to'] is None
    matching=m.decode(payload({**MEASURE,'width':0}),m.OPS[0])
    assert m.reconcile(matching,[x])[0]['warehouse_match']=='unknown_dimensions'
    assert m.reconcile(m.decode(payload(MEASURE),m.OPS[0]),[pen(width='2.0')])[0]['warehouse_match']=='exact'

def test_same_token_second_store_still_waits(monkeypatch):
    from app.db import Account,StoreProfile
    seed();enable()
    with m.Session() as db:
        db.add(StoreProfile(id='other',name='other synthetic',provider='wb'))
        db.add(Account(id='other',encrypted_token=db.get(Account,'store').encrypted_token))
        db.add(Account(id=PREFIX+'other',encrypted_token=db.get(Account,PREFIX+'store').encrypted_token))
        m.configure(db,'other','user',True);db.commit()
    calls=[]
    async def fetch(token,operation,params,expected=None):
        calls.append(operation);return m.decode_page(payload(MEASURE),operation)
    monkeypatch.setattr(m,'fetch_page',fetch)
    asyncio.run(m.tick());asyncio.run(m.tick());assert len(calls)==1
    assert 'credential_fingerprint' not in local() and 'owner_id' not in local()

def test_integrated_owner_routes_and_connection_reset(client):
    from app.db import Session, StoreProfile, Account
    from app.security import encrypt_secret,guard
    import pytest
    with Session() as db:
        db.add(StoreProfile(id='d-wb',name='WB',provider='wb'))
        db.add(StoreProfile(id='d-ozon',name='Ozon',provider='ozon'))
        seed_tokens(db,'d-wb')
        db.commit()
    assert client.get('/dimension-monitor/d-wb').status_code==409
    assert client.get('/dimension-monitor/d-ozon').status_code==404
    assert client.post('/stores/d-wb/activate').status_code==200
    assert client.get('/dimension-monitor/d-wb').json()=={'enabled':False}
    assert client.patch('/dimension-monitor/d-wb',json={'enabled':True}).json()=={'enabled':True}
    with Session() as db:
        cfg=m.state(db,'d-wb')
        cfg.update(snapshot={'test':1},pending_measures=[{'test':1}],last_attempt=123,credential_fingerprint=m.account_fingerprint(db.get(Account,PREFIX+'d-wb').encrypted_token))
        m.set_setting(db,m.key('d-wb'),cfg);db.commit()
    assert client.get('/dimension-monitor/d-wb').json()['snapshot']=={'test':1}
    assert client.post('/stores/d-wb/connection',json={'token':'replacement-token','client_id':'','business_id':''}).status_code==200
    with Session() as db:
        cfg=m.state(db,'d-wb')
        assert not cfg['enabled'] and cfg['last_attempt']==123 and 'snapshot' not in cfg and 'pending_measures' not in cfg
    for op in m.OPS:
        method,url=guard.validate('wb',op)
        assert method=='GET' and url.startswith('https://seller-analytics-api.wildberries.ru/api/analytics/v1/')
        with pytest.raises(ValueError):guard.validate('wb',op,url='https://invalid.example')

def test_due_windows_and_cross_token_rotation(monkeypatch):
    from app.security import DimensionRateLimit
    from app.penalty_connection import change
    from datetime import timedelta
    import httpx
    seed();enable()
    now=datetime.now(timezone.utc)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return now
    monkeypatch.setattr(m,'datetime',Clock)
    calls=[]
    async def fetch(token,operation,params,expected=None):
        calls.append(operation)
        if len(calls)==2:raise DimensionRateLimit(httpx.Headers({'X-Ratelimit-Retry':'36000','Retry-After':'23000'}))
        return 0,[]
    monkeypatch.setattr(m,'fetch_page',fetch)
    with m.Session() as db:
        m.set_setting(db,m.quota_key('retired-secret'),{'last':now.timestamp()-10});db.commit()
    asyncio.run(m.tick());assert calls==[]
    now+=timedelta(seconds=21600)
    asyncio.run(m.tick());assert calls==[m.OPS[0]]
    now+=timedelta(seconds=899);asyncio.run(m.tick());assert len(calls)==1
    now+=timedelta(seconds=1);asyncio.run(m.tick());assert calls==list(m.OPS)
    assert local()['status']=='rate_limit' and 'snapshot' not in local()
    with m.Session() as db:
        change(db,'store','user',token=jwt(jti='replacement'));db.commit()
    enable();now+=timedelta(seconds=35999);asyncio.run(m.tick());assert len(calls)==2
    now+=timedelta(seconds=1);asyncio.run(m.tick());assert len(calls)==3

def test_concurrent_first_reservation_different_credentials(monkeypatch):
    from app.security import encrypt_secret
    from app.db import StoreProfile,Account
    seed();enable()
    with m.Session() as db:
        db.add(StoreProfile(id='another',name='another',provider='wb'))
        db.add(Account(id='another',encrypted_token=encrypt_secret(jwt(s=4))))
        db.add(Account(id=PREFIX+'another',encrypted_token=encrypt_secret(jwt(jti='alternate'))))
        m.configure(db,'another','user',True);db.commit()
    calls=[]
    async def fetch(*args):
        calls.append(args[1])
        await asyncio.sleep(.05)
        return 0,[]
    monkeypatch.setattr(m,'fetch_page',fetch)
    async def execute():await asyncio.gather(m.tick(),m.tick(),m.tick())
    asyncio.run(execute());assert calls==[m.OPS[0]]

def test_dimension_rate_http_transport(monkeypatch):
    import httpx
    from app.security import guard,DimensionRateLimit
    calls=[]
    def handler(req):
        calls.append(req.method)
        return httpx.Response(429,headers={'Retry-After':'40000','X-Ratelimit-Retry':'32000'})
    monkeypatch.setattr(guard,'transport',httpx.MockTransport(handler))
    with pytest.raises(DimensionRateLimit) as error:
        asyncio.run(guard.request('wb',m.OPS[0],token='test-token',params=m.window(datetime.now(timezone.utc))))
    assert error.value.retry_seconds==40000 and calls==['GET']
    assert DimensionRateLimit({'Retry-After':'garbage'}).retry_seconds==21600

def test_snapshot_window_not_last_check_controls_age():
    from app.penalty_connection import monitor_readback
    from datetime import timedelta
    now=datetime.now(timezone.utc)
    cfg={'enabled':True,'status':'ok','credential_fingerprint':'b','snapshot':{
        'checked_at':now.isoformat(),'window':{'dateTo':(now-timedelta(hours=13)).isoformat()}}}
    assert monitor_readback(cfg,'b','dimensions',now)['status']=='stale'
