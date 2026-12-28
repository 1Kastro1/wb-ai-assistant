"""Synthetic source-only successor lifecycle; no real manifest, network or egress."""
import hashlib
import json
from datetime import datetime,timezone,timedelta
from pathlib import Path
import pytest
from app import db,config,services,live_canary as gate,pending_canary as pending,canary_successor as successor
from test_pending_canary import scenario,OWNER,STORE,RID,MODEL,ANSWER


def now():return datetime.now(timezone.utc).isoformat()


def synthetic_manifest(monkeypatch,tmp_path,old_cfg,snapshot):
    monkeypatch.setenv('WB_ENABLE_REAL_PUBLISH','0')
    monkeypatch.setenv('WB_RELEASE_SHA','c'*40)
    monkeypatch.setenv('WB_LIVE_CANARY_RELEASE_SINCE',now())
    cfg=gate.config()
    manifest={'version':1,'old_config':old_cfg,'old_snapshot_sha256':gate.fingerprint(snapshot),
        'new_release':cfg['release'],'new_tree':'d'*40,'new_config_sha256':gate.fingerprint(cfg),
        'coverage_from':old_cfg['cutoff'],'coverage_until':now(),'verified_at':now(),
        'coverage':{k:True for k in successor.COVERAGE}}
    monkeypatch.setattr(successor,'FENCE_ROOT',tmp_path/'fence')
    path=tmp_path/'synthetic-attestation'
    raw=json.dumps(manifest).encode();path.write_bytes(raw);path.chmod(0o444)
    monkeypatch.setattr(successor,'PATH',path)
    monkeypatch.setenv('WB_CANARY_SUCCESSOR_ATTESTATION_SHA256',hashlib.sha256(raw).hexdigest())
    monkeypatch.setenv('WB_CANARY_SUCCESSOR_TREE',manifest['new_tree'])
    return cfg,manifest


@pytest.fixture
def failed(scenario,monkeypatch,tmp_path):
    old,calls=scenario
    with db.Session() as s:
        pin=pending.preview(s,OWNER,STORE,old)['prepare']['review_pin'];pending.create_job(s,OWNER,RID,old,pin)
        selection=pending.state(s);claim=selection['claim'];j=s.get(db.Job,claim['job_id'])
        j.status='completed';j.attempts=1;j.result={**j.result,'finished_at':now()}
        s.add(db.Draft(id='synthetic-old',review_id=RID,text=ANSWER,original=ANSWER,model=MODEL,quality={}))
        s.commit()
        snapshot=successor.old_snapshot(s,selection,old)
    cfg,manifest=synthetic_manifest(monkeypatch,tmp_path,old,snapshot)
    return cfg,manifest,selection,calls


def auth(s,cfg):
    p=pending.preview(s,OWNER,STORE,cfg)
    assert p['state']=='authorize_successor',p
    return successor.authorize(s,OWNER,STORE,cfg,p['successor']['release'],p['successor']['tree'],p['successor']['attestation_sha256'],True)


def add_review(s,name,*,at=None,external=None):
    old=s.get(db.Review,RID);instant=at or now()
    s.add(db.Review(id=name,wb_account_id=STORE,wb_review_id=external or name,product_id=old.product_id,
        rating=2,text=old.text,sections=old.sections,marketplace='wb',status='unanswered',
        risk='NORMAL',manual=False,safety_critical=False,created_at=instant,received_at=instant))
    s.commit()


def test_explicit_successor_retains_old_evidence_and_selects_only_new(failed):
    cfg,m,old,calls=failed
    with db.Session() as s:
        assert pending.selected(s,cfg)=={}
        add_review(s,'before-authorization')
        assert auth(s,cfg)=={'state':'successor_waiting','test_only':True,'publication_allowed':False}
        assert pending.state(s)==old and successor.row(s,successor.CLAIM) is None
        a=successor.row(s,successor.AUTH).value
        assert a['old_snapshot']['selection']==old
        assert gate.utc(a['activated_at'])>gate.utc(cfg['cutoff'])
        assert pending.preview(s,OWNER,STORE,cfg)=={'state':'no_candidate'}
        add_review(s,'fresh')
        v=pending.preview(s,OWNER,STORE,cfg);assert v['prepare']['review_id']=='fresh'
        assert pending.create_job(s,OWNER,'fresh',cfg,v['prepare']['review_pin'])=={'state':'preparing'}
        assert successor.row(s,successor.AUTH).value==a
        assert s.get(db.Draft,'synthetic-old').text==ANSWER
        assert s.get(db.Job,old['claim']['job_id']).status=='completed'
        assert successor.row(s,successor.CLAIM).value['claim']==pending.state(s)['claim']
        assert pending.state(s)['claim']['review_id']=='fresh'
        with pytest.raises(ValueError):pending.create_job(s,OWNER,'fresh',cfg,v['prepare']['review_pin'])
        s.rollback()
        assert s.query(db.Action).count()==0 and s.query(db.Publication).count()==0
        assert config.REAL_PUBLISH is False
        assert db.setting(s,'test_mode') is True
        assert db.setting(s,'automation_schedule')['publication_markets']==pending.OFF_MARKETS
        assert not calls


@pytest.mark.parametrize('bad',['missing_real0','missing_test_mode','missing_editorial_mode','missing_pin','bad_hash','wrong_tree','writable','missing_gap','wrong_release',
    'wrong_owner','wrong_ack','armed','consumed','unknown','strict_action','receipt','pending_groups','full_proof',
    'job_running','old_marker','old_changed','old_scope','wrong_cfg','old_cutoff'])
def test_untrusted_or_nonterminal_successor_never_activates(failed,monkeypatch,bad):
    cfg,m,old,calls=failed
    pin=__import__('os').environ['WB_CANARY_SUCCESSOR_ATTESTATION_SHA256']
    with db.Session() as s:
        if bad=='missing_real0':monkeypatch.delenv('WB_ENABLE_REAL_PUBLISH')
        elif bad=='missing_test_mode':s.delete(s.get(db.Setting,'test_mode'));s.commit()
        elif bad=='missing_editorial_mode':s.delete(s.get(db.Setting,'editorial_action_cards_enabled'));s.commit()
        elif bad=='missing_pin':monkeypatch.delenv('WB_CANARY_SUCCESSOR_ATTESTATION_SHA256')
        elif bad=='bad_hash':monkeypatch.setenv('WB_CANARY_SUCCESSOR_ATTESTATION_SHA256','0'*64)
        elif bad=='wrong_tree':monkeypatch.setenv('WB_CANARY_SUCCESSOR_TREE','0'*40)
        elif bad=='writable':successor.PATH.chmod(0o644)
        elif bad in ('missing_gap','old_cutoff'):
            m={**m,'coverage':{**m['coverage'],'old_cutoff_gap_covered':False}} if bad=='missing_gap' else {**m,'coverage_from':cfg['cutoff']}
            raw=json.dumps(m).encode();successor.PATH.chmod(0o644);successor.PATH.write_bytes(raw);successor.PATH.chmod(0o444)
            pin=hashlib.sha256(raw).hexdigest();monkeypatch.setenv('WB_CANARY_SUCCESSOR_ATTESTATION_SHA256',pin)
        elif bad in ('armed','consumed','unknown'):
            db.set_setting(s,gate.STATE_SETTING_NAME,{'status':bad});s.commit()
        elif bad=='strict_action':
            s.add(db.Action(id='strict',kind='publish',payload={'live_canary':True},status='completed'));s.commit()
        elif bad in ('receipt','pending_groups','full_proof'):
            db.set_setting(s,pending.KEY,{**old,**({'receipt':'x'} if bad=='receipt' else {'completed':[0]} if bad=='pending_groups' else {'full_proof':'x'})});s.commit()
        elif bad=='job_running':s.get(db.Job,old['claim']['job_id']).status='running';s.commit()
        elif bad=='old_marker':s.get(db.Draft,'synthetic-old').quality={pending.MARKER:{}};s.commit()
        elif bad=='old_changed':s.get(db.Draft,'synthetic-old').text+=' altered';s.commit()
        elif bad=='old_scope':db.set_setting(s,'active_store:'+OWNER,'different');s.commit()
        elif bad=='wrong_cfg':monkeypatch.setenv('WB_RELEASE_SHA','e'*40);cfg=gate.config()
        actor='wrong-owner' if bad=='wrong_owner' else OWNER
        release='e'*40 if bad=='wrong_release' else cfg['release']
        with pytest.raises(ValueError):
            successor.authorize(s,actor,STORE,cfg,release,m['new_tree'],pin,bad!='wrong_ack')
        s.rollback()
        assert successor.row(s,successor.AUTH) is None and successor.row(s,successor.CLAIM) is None
        assert s.query(db.Job).count()==1 and s.query(db.Publication).count()==0
        assert not calls


def test_reimport_of_old_provider_identity_remains_ineligible(failed):
    cfg,m,old,calls=failed
    with db.Session() as s:
        auth(s,cfg)
        # Reimport with a different internal ID cannot acquire authority even
        # if the source's timestamp appears fresh.
        review=s.get(db.Review,RID)
        identity=review.wb_review_id
        a=successor.row(s,successor.AUTH).value
        from types import SimpleNamespace
        assert not successor.candidate(a,SimpleNamespace(id='reimported',marketplace='wb',wb_account_id=STORE,wb_review_id=identity,created_at=now(),received_at=now()))
        assert not successor.candidate(a,SimpleNamespace(id='another',marketplace='wb',wb_account_id=STORE,wb_review_id='new',created_at=cfg['cutoff'],received_at=now()))
        assert pending.preview(s,OWNER,STORE,cfg)=={'state':'no_candidate'}
        with pytest.raises(ValueError):successor.authorize(s,OWNER,STORE,cfg,m['new_release'],m['new_tree'],a['attestation_sha256'],True)
        s.rollback()
        assert successor.row(s,successor.AUTH).value==a


def test_historical_ordinary_publication_before_cutoff_allowed(failed):
    cfg,m,old,calls=failed
    past=(gate.utc(m['old_config']['cutoff'])-timedelta(days=1)).isoformat()
    with db.Session() as s:
        add_review(s,'historical-ordinary',at=past)
        s.add(db.Action(id='historic-action',kind='publish',payload={'test_mode':False},created_at=past,status='completed'))
        s.add(db.Publication(id='historic-pub',review_id='historical-ordinary',action_id='historic-action',status='published',confirmed_at=past))
        db.set_setting(s,'publication-attempt:historic-pub',{'attempted_at':past,'outcome':'published'})
        s.add(db.Audit(timestamp=past,provider='wb',host='synthetic',operation='publish',status='200'))
        s.commit()
        assert auth(s,cfg)['state']=='successor_waiting'
        assert s.get(db.Action,'historic-action').status=='completed'
        assert s.get(db.Publication,'historic-pub').status=='published'


def test_api_owner_only_and_strict_body(failed):
    from app.main import app
    from fastapi.testclient import TestClient
    from argon2 import PasswordHasher
    cfg,m,old,calls=failed
    path='/settings/live-canary/successor/authorize'
    pin=__import__('os').environ['WB_CANARY_SUCCESSOR_ATTESTATION_SHA256']
    body={'release':cfg['release'],'tree':m['new_tree'],'attestation_sha256':pin,'authorize_new_preparation':True}
    with db.Session() as s:
        s.get(db.User,OWNER).password_hash=PasswordHasher().hash('synthetic-password-for-test');s.commit()
    with TestClient(app,headers={'Origin':'http://127.0.0.1:3000'}) as client:
        assert client.post(path,json=body).status_code in (401,403)
        response=client.post('/auth/login',json={'username':OWNER,'password':'synthetic-password-for-test'})
        assert response.status_code==200,response.text
        client.headers['X-CSRF-Token']=response.json()['csrf']
        assert client.post(path,json={**body,'authorize_new_preparation':1}).status_code==422
        assert client.post(path,json={**body,'manifest':m}).status_code==422
        with db.Session() as s:s.get(db.User,OWNER).role='member';s.commit()
        assert client.post(path,json=body).status_code==403
        with db.Session() as s:s.get(db.User,OWNER).role='owner';s.commit()
        assert client.post(path,json=body).status_code==200
        assert client.post(path,json=body).status_code==400


def test_missing_successor_ledger_prevents_claim_origin(failed):
    cfg,m,old,calls=failed
    with db.Session() as s:
        auth(s,cfg);add_review(s,'new')
        pin=pending.preview(s,OWNER,STORE,cfg)['prepare']['review_pin'];pending.create_job(s,OWNER,'new',cfg,pin)
        selection=pending.state(s);assert selection['claim']['successor_authorization']
        for k in (successor.AUTH,successor.CLAIM):
            s.delete(s.get(db.Setting,k))
        s.commit()
        assert not successor.scope_current(s,s.get(db.Review,'new'),cfg,OWNER,selection)
        assert not pending.scope(s,s.get(db.Review,'new'),OWNER,cfg,new=True)
        assert s.query(db.Action).count()==0


def test_db_only_restore_does_not_reopen_authorization(failed):
    cfg,m,old,calls=failed
    with db.Session() as s:
        auth(s,cfg)
        a=successor.row(s,successor.AUTH).value
        assert successor.marker_value('authorized')==gate.fingerprint(a)
        # Simulate rollback of DB history, not deletion of durable file.
        s.delete(s.get(db.Setting,successor.AUTH));s.commit()
        assert successor.exists(s)
        assert pending.preview(s,OWNER,STORE,cfg)=={'state':'unavailable'}
        with pytest.raises(ValueError):successor.authorize(s,OWNER,STORE,cfg,m['new_release'],m['new_tree'],a['attestation_sha256'],True)
        s.rollback();assert pending.state(s)==old


def test_successor_arm_and_egress_markers_are_irreversible_even_without_db_row(failed):
    cfg,m,old,calls=failed
    with db.Session() as s:
        auth(s,cfg)
        b={'synthetic':'binding'};state={'action_id':'a','actor_id':OWNER,'binding':b}
        # Synthetic local marker tests only; no Action/Publication or send.
        successor.burn_arm(s,'a',OWNER,b)
        assert successor.arm_current(s,state)
        with pytest.raises(ValueError):successor.burn_arm(s,'b',OWNER,b)
        successor.burn_egress(s,state)
        with pytest.raises(ValueError):successor.burn_egress(s,state)
        assert s.query(db.Action).count()==0 and s.query(db.Publication).count()==0
