from app import live_canary as gate, config as appconfig, scheduled_publication
from app.db import Session, StoreProfile, Account, Review, Draft, User, set_setting
from test_live_canary import configuration, quality
from datetime import datetime, timezone


def test_preview_exact_source_and_active_store(client, seeded, monkeypatch):
    cfg=configuration(monkeypatch);monkeypatch.setattr(appconfig,'REAL_PUBLISH',True)
    async def attest():return cfg
    monkeypatch.setattr(gate,'attest',attest)
    calls=[]
    def proof(db,r,d,c):calls.append(r.id);return {}
    monkeypatch.setattr(gate,'exact_proof',proof)
    monkeypatch.setattr(scheduled_publication,'eligibility_reason',lambda *args:'')
    with Session() as db:
        owner=db.query(User).filter_by(role='owner').one()
        for name in ('synthetic-a','synthetic-b'):
            db.add_all([StoreProfile(id=name,name=name,provider='wb'),Account(id=name,encrypted_token='unused')])
        set_setting(db,'active_store:'+owner.id,'synthetic-a')
        set_setting(db,'test_mode',True);set_setting(db,'automation_schedule',{'publication_enabled':False})
        now=datetime.now(timezone.utc).isoformat()
        for rid,store,stamped in [('r1','synthetic-a',False),('r3','synthetic-b',True),('r4','synthetic-a',True)]:
            r=db.get(Review,rid);r.wb_account_id=store;r.rating=2;r.status='draft_ready';r.manual=False;r.safety_critical=False;r.risk='NORMAL';r.created_at=r.received_at=now
            d=Draft(id='synthetic-'+rid,review_id=rid,text='Синтетический ответ',original='Синтетический ответ',revision=1,edits=[],model=cfg['primary'])
            q={**quality(),'passed':True,'owner_rules':{'passed':True,'checked':True,'status':'verified'}}
            d.quality=gate.stamp(q,d,r,d.model,cfg,cfg,gate.digest(d.text)) if stamped else q
            db.add(d)
        db.commit()
    response=client.get('/settings/live-canary/preview'); assert response.status_code==200,response.text
    assert response.headers['cache-control']=='no-store'
    data=response.json();assert data['state']=='candidate' and data['arm']['review_id']=='r4';assert calls==['r4'];assert data['answer']=='Синтетический ответ'
    assert 'raw' not in data and 'quality' not in data and 'binding' not in data
    with Session() as db:
        db.get(Review,'r4').rating=5;db.commit()
    assert client.get('/settings/live-canary/preview').json()=={'state':'no_candidate'}
    with Session() as db:
        db.get(Review,'r4').rating=2;db.commit()
    with Session() as db:
        d=db.get(Draft,'synthetic-r4');d.quality={k:v for k,v in d.quality.items() if k!=gate.SOURCE};db.commit()
    assert client.get('/settings/live-canary/preview').json()=={'state':'no_candidate'}
    with Session() as db:
        set_setting(db,'automation_schedule',{'publication_enabled':True});db.commit()
    assert client.get('/settings/live-canary/preview').json()=={'state':'unavailable'}


def test_preview_member_denied(client):
    with Session() as db:
        owner=db.query(User).filter_by(role='owner').one();owner.role='member';db.commit()
    assert client.get('/settings/live-canary/preview').status_code==403


def test_preview_no_cross_owner_or_store_action_context(client, seeded, monkeypatch):
    cfg=configuration(monkeypatch);monkeypatch.setattr(appconfig,'REAL_PUBLISH',True)
    async def attest():return cfg
    monkeypatch.setattr(gate,'attest',attest)
    with Session() as db:
        owner=db.query(User).filter_by(role='owner').one()
        db.add(StoreProfile(id='synthetic-a',name='Synthetic',provider='wb'))
        set_setting(db,'active_store:'+owner.id,'synthetic-a')
        set_setting(db,'test_mode',True);set_setting(db,'automation_schedule',{'publication_enabled':False})
        set_setting(db,gate.STATE_SETTING_NAME,{'status':'consumed','actor_id':'another-owner','binding':{'store_id':'synthetic-a','provider':'wb','config':gate.fingerprint(cfg)},'action_id':'foreign-action'})
        db.commit()
    assert client.get('/settings/live-canary/preview').json()=={'state':'unavailable'}
    with Session() as db:
        owner=db.query(User).filter_by(role='owner').one()
        set_setting(db,gate.STATE_SETTING_NAME,{'status':'consumed','actor_id':owner.id,'binding':{'store_id':'synthetic-b','provider':'wb','config':gate.fingerprint(cfg)},'action_id':'foreign-action'});db.commit()
    assert client.get('/settings/live-canary/preview').json()=={'state':'unavailable'}


def test_scoped_ui_arm_and_current_store_gate(client, seeded, monkeypatch):
    from app.db import Action, Publication
    cfg=configuration(monkeypatch);monkeypatch.setattr(appconfig,'REAL_PUBLISH',True)
    async def attest():return cfg
    monkeypatch.setattr(gate,'attest',attest)
    monkeypatch.setattr(gate,'exact_proof',lambda db,r,d,c,**kwargs:{'review_id':r.id,'store_id':r.wb_account_id})
    monkeypatch.setattr(scheduled_publication,'eligibility_reason',lambda *args:'')
    with Session() as db:
        owner=db.query(User).filter_by(role='owner').one()
        for name,provider in [('synthetic-a','wb'),('synthetic-b','ozon')]:db.add(StoreProfile(id=name,name=name,provider=provider))
        set_setting(db,'active_store:'+owner.id,'synthetic-a');set_setting(db,'automation_schedule',{'publication_enabled':False});set_setting(db,'test_mode',True)
        r=db.get(Review,'r1');r.wb_account_id='synthetic-a';r.status='draft_ready';r.rating=5
        d=Draft(id='synthetic-d',review_id=r.id,text='Синтетический ответ',original='Синтетический ответ',revision=1,edits=[],model=cfg['primary']);db.add(d);db.commit()
    body={'review_id':'r1','draft_id':'synthetic-d','revision':1,'text_sha256':gate.digest('Синтетический ответ'),'ui_scope':'wb_negative'}
    assert client.post('/settings/live-canary/arm',json=body).status_code==400
    with Session() as db:
        r=db.get(Review,'r1');r.rating=2;r.marketplace='ozon';db.commit()
    assert client.post('/settings/live-canary/arm',json=body).status_code==400
    with Session() as db:
        r=db.get(Review,'r1');r.marketplace='wb';db.commit()
    response=client.post('/settings/live-canary/arm',json=body);assert response.status_code==200,response.text
    with Session() as db:
        from app.db import setting
        state=setting(db,gate.STATE_SETTING_NAME,{})
        owner=db.query(User).filter_by(role='owner').one();r=db.get(Review,'r1')
        assert state['ui_scope']==gate.UI_SCOPE and state['ui_store']=='synthetic-a'
        assert gate.ui_scope_current(db,state,r)
        action=db.get(Action,response.json()['action_id']);assert gate.begin_confirm(db,owner.id,action,cfg,None,None)==state
        assert db.query(Publication).count()==0
        set_setting(db,'active_store:'+owner.id,'synthetic-b');db.commit()
        assert not gate.ui_scope_current(db,state,r)
        from app.db import Setting
        db.delete(db.get(Setting,'active_store:'+owner.id));set_setting(db,'active_store','synthetic-a');db.commit()
        assert not gate.ui_scope_current(db,state,r) # no fallback
        assert gate.ui_scope_current(db,{},r) # existing general caller remains unchanged
        action=db.get(Action,response.json()['action_id'])
        import pytest
        with pytest.raises(ValueError):gate.begin_confirm(db,owner.id,action,cfg,None,None)
        db.rollback()
    assert client.get('/settings/live-canary/preview').json()=={'state':'unavailable'}
