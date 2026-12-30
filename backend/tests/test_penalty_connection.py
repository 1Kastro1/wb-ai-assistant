import base64,json,time,uuid,asyncio
import pytest
from app import penalty_connection as c, dimension_monitor as m
from app.db import Account,Session,setting,StoreProfile
from app.security import encrypt_secret,decrypt_secret
from app.integrations import wb_token

PATH='/analytics/dimensions/connection?store_id=owner'
SID=str(uuid.uuid4())
def jwt(sid=SID,**kw):
    p={'sid':sid,'s':c.SCOPES,'acc':3,'t':False,'for':'self','exp':int(time.time())+3600}|kw
    return 'synthetic.'+base64.urlsafe_b64encode(json.dumps(p).encode()).decode().rstrip('=')+'.fake'

def seed_tokens(db,store):
    db.merge(Account(id=store,encrypted_token=encrypt_secret(jwt(s=4))))
    db.merge(Account(id=c.PREFIX+store,encrypted_token=encrypt_secret(jwt())))

def primary():
    old=jwt(s=4)
    with Session() as db:
        db.merge(Account(id='owner',encrypted_token=encrypt_secret(old)));db.commit()
    return old

def test_scope_and_strict_sid():
    c.validate(jwt(),jwt(s=2))
    for value in (jwt(sid=str(uuid.uuid4())),jwt(acc=1),jwt(s=c.SCOPES|1),jwt(s=1<<2),jwt(t=True),jwt(**{'for':'service'}),jwt(exp=0),jwt(s=True),'not-a-token'):
        with pytest.raises(ValueError):c.validate(value,jwt())

def test_connection_owner_store_csrf_and_primary_unchanged(client):
    old=primary(); token=jwt();
    assert client.get(PATH).json()['source']=='none'
    with Session() as db:
        m.configure(db,'owner','owner',True)
        db.add(StoreProfile(id='other',name='other',provider='wb'));db.commit()
    assert client.patch(PATH.replace('owner','other'),json={'token':token}).status_code==409
    csrf=client.headers.pop('X-CSRF-Token')
    assert client.patch(PATH,json={'token':token}).status_code==403
    client.headers['X-CSRF-Token']=csrf
    response=client.patch(PATH,json={'token':token});assert response.status_code==200,response.text
    assert token not in response.text and response.json()=={'store_id':'owner','source':'dedicated','configured':True,'dedicated':True,'verification':'unverified','checks':{'fbs':{'status':'disabled','checked_at':None},'dimensions':{'status':'disabled','checked_at':None}}}
    with Session() as db:
        assert wb_token(db,'owner')==old
        assert decrypt_secret(c.effective_account(db,'owner').encrypted_token)==token
        assert db.get(Account,c.PREFIX+'owner').encrypted_token!=token
        assert not m.state(db,'owner')['enabled']
        with pytest.raises(ValueError):wb_token(db,c.PREFIX+'owner')
    assert client.patch(PATH,json={'token':jwt(s=0)}).status_code==400
    assert client.patch(PATH,json={'disconnect':True,'token':token}).status_code==400
    assert client.patch(PATH,json={'disconnect':True}).json()['source']=='none'
    with Session() as db:assert wb_token(db,'owner')==old and not db.get(Account,c.PREFIX+'owner')

def test_no_fallback_even_if_missing_or_expired(client):
    primary();assert client.patch(PATH,json={'token':jwt()}).status_code==200
    with Session() as db:
        db.delete(db.get(Account,c.PREFIX+'owner'));db.commit()
        assert c.effective_account(db,'owner') is None
    assert client.get(PATH).json()['source']=='dedicated'
    assert not client.get(PATH).json()['configured']
    assert client.patch('/dimension-monitor/owner',json={'enabled':True}).status_code==400
    assert not client.patch(PATH,json={'disconnect':True}).json()['configured']

def test_primary_same_seller_rotation_preserves_dedicated(client):
    primary();assert client.patch(PATH,json={'token':jwt()}).status_code==200
    assert client.patch('/dimension-monitor/owner',json={'enabled':True}).status_code==200
    with Session() as db:old=m.state(db,'owner')['generation']
    assert client.post('/settings/wb-token',json={'token':jwt(s=2)}).status_code==200
    with Session() as db:assert m.state(db,'owner')['generation']==old and m.state(db,'owner')['enabled']
    assert client.post('/settings/wb-token',json={'token':jwt(sid=str(uuid.uuid4()),s=2)}).status_code==200
    with Session() as db:assert c.effective_account(db,'owner') is None and not m.state(db,'owner')['enabled']

def test_portable_strips_credentials_fail_closed(client,tmp_path):
    import sqlite3
    from app.maintenance import backup,DATA
    primary();assert client.patch(PATH,json={'token':jwt()}).status_code==200
    path=DATA/'backups'/backup()
    with sqlite3.connect(path) as db:
        assert db.execute('select count(*) from wb_accounts').fetchone()==(0,)
        assert db.execute('select value from app_settings where key=?',(c.MODE+'owner',)).fetchone() is not None

def test_monitor_uses_only_dedicated_even_on_rejection(client,monkeypatch):
    old=primary(); token=jwt();
    assert client.patch(PATH,json={'token':token}).status_code==200
    assert client.patch('/dimension-monitor/owner',json={'enabled':True}).status_code==200
    calls=[]
    async def reject(t,operation,params,expected=None):
        calls.append((t,operation));raise ValueError('wb: HTTP 403.')
    monkeypatch.setattr(m,'fetch_page',reject)
    asyncio.run(m.tick())
    assert calls==[(token,m.OPS[0])]
    with Session() as db:
        assert m.public_state(db,'owner')['status']=='token_or_scope'
        cfg=m.state(db,'owner');cfg['last_attempt']=0;cfg['next_allowed']=0;m.set_setting(db,m.key('owner'),cfg)
        m.set_setting(db,m.seller_key(token),{'last':0,'next_allowed':0});m.set_setting(db,m.quota_key(token),{'last':0});db.commit()
    asyncio.run(m.tick());assert calls==[(token,m.OPS[0]),(token,m.OPS[0])]
    assert all(t!=old for t,_ in calls)

def test_legacy_enabled_no_primary_poll_and_disconnect_fences_both(client,monkeypatch):
    from app import fbs_monitor as f
    old=primary(); calls=[]
    async def dim(*args,**kwargs):
        calls.append(('dim',args[0]));raise ValueError('wb: HTTP 403.')
    async def fbs(token,**kwargs):
        calls.append(('fbs',token));raise ValueError('wb: HTTP 403.')
    monkeypatch.setattr(m,'fetch_page',dim);monkeypatch.setattr(f,'collect',fbs)
    with Session() as db:
        m.configure(db,'owner','owner',True);f.set_enabled(db,'owner','owner',True);db.commit()
    asyncio.run(m.tick());asyncio.run(f.tick());assert calls==[]
    assert client.get('/fbs-monitor/owner').json()=={'enabled':False}
    assert client.get('/dimension-monitor/owner').json()=={'enabled':False}
    assert client.patch('/fbs-monitor/owner',json={'enabled':True}).status_code==400
    token=jwt();assert client.patch(PATH,json={'token':token}).status_code==200
    assert client.patch('/dimension-monitor/owner',json={'enabled':True}).status_code==200
    assert client.patch('/fbs-monitor/owner',json={'enabled':True}).status_code==200
    asyncio.run(m.tick());asyncio.run(f.tick());assert calls==[('dim',token),('fbs',token)]
    assert client.post('/settings/wb-token',json={'token':jwt(s=1)}).status_code==200
    with Session() as db:assert m.state(db,'owner')['enabled'] and f.state(db,'owner')['enabled']
    assert client.patch(PATH,json={'token':jwt()}).status_code==200
    assert client.get('/fbs-monitor/owner').json()=={'enabled':False}
    assert client.get('/dimension-monitor/owner').json()=={'enabled':False}
    assert client.patch(PATH,json={'disconnect':True}).status_code==200
    asyncio.run(m.tick());asyncio.run(f.tick());assert len(calls)==2
    with Session() as db:assert wb_token(db,'owner')!=token and c.effective_account(db,'owner') is None

def test_enable_locks_store_before_credential_check(client,monkeypatch):
    primary();assert client.patch(PATH,json={'token':jwt()}).status_code==200
    lock=c.lock_store
    effective=c.effective_account
    events=[]
    def recorded_lock(db,store):
        events.append(('lock',store));return lock(db,store)
    def recorded_check(db,store):
        events.append(('check',store));return effective(db,store)
    monkeypatch.setattr(c,'lock_store',recorded_lock)
    monkeypatch.setattr(c,'effective_account',recorded_check)
    for route in ('/dimension-monitor/owner','/fbs-monitor/owner'):
        events.clear();assert client.patch(route,json={'enabled':True}).status_code==200
        assert events[:2]==[('lock','owner'),('check','owner')]

def test_connection_readback_current_binding_complete_disabled_stale_and_rotation(client):
    from app import fbs_monitor as f
    from datetime import datetime,timezone,timedelta
    primary();assert client.patch(PATH,json={'token':jwt()}).status_code==200
    now=datetime.now(timezone.utc);fresh=now.isoformat()
    with Session() as db:
        encrypted=c.effective_account(db,'owner').encrypted_token
        binding=m.account_fingerprint(encrypted)
        f.set_setting(db,f.key('owner'),{'enabled':True,'status':'ok','snapshot_binding':binding,'snapshot':{'checked_at':fresh,'coverage_partial':False}})
        m.set_setting(db,m.key('owner'),{'enabled':True,'status':'ok','credential_fingerprint':binding,'snapshot':{'checked_at':fresh,'window':{'dateTo':fresh}}})
        db.commit()
    data=client.get(PATH).json();assert all(v['status']=='confirmed' for v in data['checks'].values());assert binding not in str(data)
    with Session() as db:
        fc=f.state(db,'owner');fc['snapshot']['coverage_partial']=True;f.set_setting(db,f.key('owner'),fc)
        mc=m.state(db,'owner');mc.update(status='pending_pages',last_check=fresh);m.set_setting(db,m.key('owner'),mc);db.commit()
    checks=client.get(PATH).json()['checks'];assert checks['fbs']['status']=='partial' and checks['dimensions']['status']=='pending_pages'
    with Session() as db:
        fc=f.state(db,'owner');fc.update(status='rate_limit',check_binding=binding,last_check=fresh);f.set_setting(db,f.key('owner'),fc)
        mc=m.state(db,'owner');mc.update(status='token_or_scope',last_check=fresh);m.set_setting(db,m.key('owner'),mc);db.commit()
    checks=client.get(PATH).json()['checks'];assert checks['fbs']=={'status':'rate_limit','checked_at':fresh} and checks['dimensions']['status']=='token_or_scope'
    with Session() as db:
        old=(now-timedelta(hours=13)).isoformat()
        fc=f.state(db,'owner');fc.update(status='ok',snapshot={'checked_at':old,'coverage_partial':False});f.set_setting(db,f.key('owner'),fc)
        mc=m.state(db,'owner');mc.update(status='ok',snapshot={'checked_at':old,'window':{'dateTo':old}});m.set_setting(db,m.key('owner'),mc);db.commit()
    assert all(v['status']=='stale' for v in client.get(PATH).json()['checks'].values())
    assert client.patch(PATH,json={'token':jwt()}).status_code==200
    assert all(v=={'status':'disabled','checked_at':None} for v in client.get(PATH).json()['checks'].values())
    assert client.patch(PATH,json={'disconnect':True}).status_code==200
    assert not client.get(PATH).json()['configured']

def test_readback_pending_check_is_bounded_and_reason_sanitized():
    from datetime import datetime,timezone,timedelta
    now=datetime.now(timezone.utc)
    cfg={'enabled':True,'status':'checking','check_binding':'bound','last_attempt':now.timestamp()}
    r=c.monitor_readback(cfg,'bound','fbs',now)
    assert r['status']=='checking'
    assert datetime.fromisoformat(r['next_retry_at'])==now+timedelta(seconds=300)
    assert c.monitor_readback(cfg,'bound','fbs',now+timedelta(seconds=46))['status']=='pending_retry'
    cfg.update(status='unavailable',failure_reason='timeout',failure_stage='fbs_status')
    r=c.monitor_readback(cfg,'bound','fbs',now)
    assert r['reason']=='timeout' and r['stage']=='fbs_status'
    cfg.update(failure_reason='private raw data',failure_stage='private raw data')
    r=c.monitor_readback(cfg,'bound','fbs',now)
    assert 'reason' not in r and 'stage' not in r
    assert c.monitor_readback(cfg,'new-binding','fbs',now)=={'status':'pending','checked_at':None}

def test_partial_fbs_connection_shows_only_current_safe_aggregates(client):
    from app import fbs_monitor as f
    from datetime import datetime,timezone,timedelta
    primary();assert client.patch(PATH,json={'token':jwt()}).status_code==200
    now=datetime.now(timezone.utc)
    with Session() as db:
        binding=m.account_fingerprint(c.effective_account(db,'owner').encrypted_token)
    snap={'checked_at':now.isoformat(),'coverage_partial':True,'orders':12,'status_unknown':3,
          'issue_ids':{'status_unknown':['PRIVATE']}}
    cfg={'enabled':True,'status':'ok','last_check':now.isoformat(),'snapshot_binding':binding,'check_binding':binding,'snapshot':snap}
    def read():
        with Session() as db:
            f.set_setting(db,f.key('owner'),cfg);db.commit()
        response=client.get(PATH);assert response.status_code==200 and 'PRIVATE' not in response.text
        return response.json()['checks']['fbs']
    assert read()=={'status':'partial','checked_at':now.isoformat(),'orders_read':12,'unclear_orders':3}
    snap['status_causes']={'missing':2,'unrecognized':1,'conflict':0,'extra':'PRIVATE'}
    assert read()['status_causes']=={'missing':2,'unrecognized':1}
    snap['status_causes']['missing']=3;assert 'status_causes' not in read()
    cfg.update(status='partial',failure_stage='fbs_reshipment',failure_reason='order_id_type')
    snap['redispatch_error']={'stage':'fbs_reshipment','reason':'PRIVATE'}
    r=read();assert r['reshipment_unchecked'] and r['stage']=='fbs_reshipment' and r['unclear_orders']==3
    for invalid in [True,-1,'PRIVATE',13,0]:
        snap['status_unknown']=invalid;r=read();assert 'unclear_orders' not in r and 'orders_read' not in r
    snap['status_unknown']=3;snap['checked_at']=(now-timedelta(minutes=11)).isoformat()
    r=read();assert r['status']=='stale' and 'unclear_orders' not in r and 'reshipment_unchecked' not in r
    cfg['snapshot_binding']='different';assert read()=={'status':'pending','checked_at':None}
