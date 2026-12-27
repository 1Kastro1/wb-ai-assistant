"""Synthetic local proof + owner intent. No provider calls, no real data."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select
from app import config, services, model_router, reply_supervisor, ozon_candidate_provenance as origin
from app import ozon_one_shot_proof as gate
from app.db import (Session,Account,Action,Draft,Memory,Product,Publication,Review,Setting,StoreProfile,User,
                    VerifiedReplyContext,VerifiedReplyText,set_setting)
from app.integrations import guard
from app.security import encrypt_secret
from test_ozon_candidate_provenance import cfg,receipt,MODEL,D,ANSWER

SUP='synthetic-reviewer:4b'
SD='d'*64
ROUTE='/review-library/ozon-one-shot'


@pytest.fixture
def prepared(cfg,monkeypatch,request,client):
    # Each synthetic test has a newly created DATA volume and normal boot.
    monkeypatch.setattr(gate,'_uncertain_disable_in_process',False)
    kind=getattr(request,'param','distinct')
    supervisor=SUP if kind in ('distinct','multi','alias') else MODEL if kind=='same' else ''
    for module in (config,model_router,reply_supervisor):
        monkeypatch.setattr(module,'SUPERVISOR_MODEL',supervisor)
    models={MODEL:{'digest':D,'license':'Apache-2.0'}}
    if kind in ('distinct','multi','alias'):models[SUP]={'digest':D if kind=='alias' else SD,'license':'Apache-2.0'}
    monkeypatch.setenv('WB_OZON_TEST_CANDIDATE_MODELS',json.dumps(models))
    monkeypatch.setenv('WB_OZON_TEST_APPROVAL_ONLY',gate.MODE)
    control={'fault':None,'calls':[],'kind':kind}
    async def transport(req):
        op=next(k for k,v in guard.ENDPOINTS.items() if v==(req.method,str(req.url.copy_with(query=None))))
        assert op in (('ollama','health'),('ollama','chat')), 'Unexpected provider egress'
        if op==('ollama','health'):
            control['calls'].append(('health',''))
            return httpx.Response(200,json={'models':[{'name':name,'digest':v['digest'] if control['fault']!='digest' else 'f'*64} for name,v in models.items()]})
        body=json.loads(req.content)
        props=set((body.get('format') or {}).get('properties') or {})
        assert props in ({'variants'},{'compliant','violations','revised_answer'},{'issues'})
        phase='variant' if props=={'variants'} else 'rules' if 'compliant' in props else 'supervisor'
        control['calls'].append((phase,body['model']))
        assert body['model'] in models
        if gate._trace.get() is not None:
            assert phase!='variant', 'No generation in proof-only scope'
            if phase=='rules':
                assert body['format']['properties']['revised_answer']['enum']==['']
                if control['fault']=='timeout':
                    raise httpx.ReadTimeout('synthetic timeout',request=req)
                if control['fault']=='mutate':
                    with Session() as db:
                        p=db.scalar(select(Product))
                        p.name+=' изменён'
                        db.commit()
            if phase=='supervisor':
                assert body['model']==SUP
        out={'variants':[ANSWER]} if phase=='variant' else {'compliant':True,'violations':[],'revised_answer':''} if phase=='rules' else {'issues':[]}
        if gate._trace.get() is not None and phase=='rules':
            if control['fault']=='rewrite':out['revised_answer']='Другой ответ'
            if control['fault']=='reject':out={'compliant':False,'violations':['synthetic'], 'revised_answer':''}
            if control['fault']=='second_group_reject' and gate._trace.get()['responses']:
                out={'compliant':False,'violations':['synthetic later group'], 'revised_answer':''}
        if gate._trace.get() is not None and phase=='supervisor' and control['fault']=='supervisor_reject':
            out={'issues':['unsupported_claim']}
        result={'model':body['model'],'done':True,'done_reason':'stop','prompt_eval_count':100,'message':{'content':json.dumps(out,ensure_ascii=False)}}
        if gate._trace.get() is not None and phase=='rules' and control['fault']=='wrong_model':result['model']='wrong:7b'
        if gate._trace.get() is not None and phase=='supervisor' and control['fault']=='wrong_supervisor':result['model']=MODEL
        return httpx.Response(200,json=result)
    monkeypatch.setattr(guard,'transport',httpx.MockTransport(transport))
    with Session() as db:
        db.add(Memory(id='rule',text='Ответьте на все существенные замечания покупателя по существу, не придумывая причины.',kind='REVIEW_RULE',scope='global',enabled=True))
        if kind=='multi':
            from app import owner_reply_policy
            monkeypatch.setattr(owner_reply_policy,'rule_groups',lambda rules:[[rule] for rule in rules])
            db.add(Memory(id='rule2',text='Не обещайте покупателю проверку результата использования, если проверенных сведений нет.',kind='REVIEW_RULE',scope='global',enabled=True))
            db.add(Memory(id='rule3',text='Не придумывайте способ исправления неисправности товара.',kind='REVIEW_RULE',scope='global',enabled=True))
        db.commit()
        r=receipt(db)
        asyncio.run(services.generate_draft(db,r.id))
        d=db.scalar(select(Draft).where(Draft.review_id==r.id))
        db.refresh(r)
        assert db.get(Setting,origin.KEY).value['state']=='sealed'
        if kind=='multi' and not d.quality_passed:
            # Ordinary application's targeted recheck completes the existing
            # first candidate, not an injected synthetic owner verdict.
            from app.rule_retry import enqueue
            from app.draft_audit import recheck_step
            job=enqueue(db,d,r,manual=True)
            db.commit()
            for _ in range(6):
                asyncio.run(recheck_step(job.id))
                db.refresh(d);db.refresh(r)
                if d.quality_passed:break
        assert d.quality_passed and d.quality.get('delivery_evidence_key') and r.status=='draft_ready',d.quality.get('owner_rules')
        control['draft']=(d.id,d.text,d.original,d.revision,deepcopy(d.quality),deepcopy(d.edits))
        control['review']=r.id
        control['library']=(set(db.scalars(select(VerifiedReplyText.id))),set(db.scalars(select(VerifiedReplyContext.id))))
    control['calls'].clear()
    return control


def no_side_effects(prepared):
    with Session() as db:
        d=db.get(Draft,prepared['draft'][0])
        assert (d.id,d.text,d.original,d.revision,d.quality,d.edits)==prepared['draft']
        assert not db.scalar(select(Action.id)) and not db.scalar(select(Publication.id))
        assert (set(db.scalars(select(VerifiedReplyText.id))),set(db.scalars(select(VerifiedReplyContext.id))))==prepared['library']


def approve_payload(client):
    response=client.get(ROUTE)
    assert response.status_code==200
    data=response.json()
    assert data['state']=='awaiting_owner',data
    item=data['candidate']
    assert item['answer']==ANSWER and item['review_text'] and item['groups']>=1
    assert item['store']=={'name':'Synthetic','client_id_masked':'••••23','store_suffix':gate.digest('s')[-8:]}
    assert item['store_display_sha256']==gate.fingerprint(item['store']) and item['expires_at']
    return {k:item[k] for k in ('review_id','draft_id','revision','text_sha256','proof_sha256','store_display_sha256')}|{'acknowledge':True}


@pytest.mark.parametrize('prepared',['distinct','same','none','multi'],indirect=True)
def test_complete_actual_check_only_then_local_owner_intent(prepared,client):
    result=asyncio.run(gate.verify())
    assert result['state']=='ready',result
    assert prepared['calls'].count(('health',''))==2
    assert sum(k=='rules' for k,m in prepared['calls'])==result['groups']
    if prepared['kind']=='multi':assert result['groups']>=2
    if result['independent']=='required':
        assert ('supervisor',SUP) in prepared['calls']
    else:
        assert result['independent']=='not_configured_or_not_distinct'
        assert not any(k=='supervisor' for k,m in prepared['calls'])
    before=list(prepared['calls'])
    payload=approve_payload(client)
    assert client.post(ROUTE+'/approve',json={**payload,'acknowledge':False}).status_code>=400
    assert client.post(ROUTE+'/approve',json={**payload,'text_sha256':'f'*64}).status_code>=400
    assert client.post(ROUTE+'/approve',json={**payload,'proof_sha256':'f'*64}).status_code>=400
    assert client.post(ROUTE+'/approve',json={**payload,'store_display_sha256':'f'*64}).status_code>=400
    assert client.post(ROUTE+'/approve',json={**payload,'acknowledge':'true'}).status_code==422
    csrf=client.headers.pop('X-CSRF-Token')
    assert client.post(ROUTE+'/approve',json=payload).status_code==403
    client.headers['X-CSRF-Token']=csrf
    assert client.post(ROUTE+'/approve',json=payload).json()=={'state':'approved_local','publication_allowed':False}
    assert client.post(ROUTE+'/approve',json=payload).status_code>=400
    approved=client.get(ROUTE).json()
    assert approved['state']=='approved_local'
    assert approved['intent_store']['name']=='Synthetic' and approved['expires_at']
    assert prepared['calls']==before   # GET/POST local DB only
    no_side_effects(prepared)
    with Session() as db:
        intent=db.get(Setting,gate.INTENT_KEY).value
        assert origin._read_marker('owner_intent')==gate.fingerprint(intent)
        assert 'text' not in intent and 'answer' not in intent
        assert db.get(Setting,gate.PROOF_KEY).value['binding']==intent['binding']
        record=db.get(Setting,gate.PROOF_KEY).value
        assert origin._read_marker(gate.proof_marker(record))==gate.fingerprint(record)


@pytest.mark.parametrize('fault',['wrong_model','wrong_supervisor','supervisor_reject','timeout','rewrite','reject','digest'])
def test_bad_checker_or_model_identity_holds(prepared,client,fault):
    prepared['fault']=fault
    assert asyncio.run(gate.verify())['state']=='hold'
    state=client.get(ROUTE).json()
    assert state['state']=='hold' and 'candidate' not in state
    with Session() as db:
        assert db.get(Setting,gate.PROOF_KEY).value['state']=='hold'
        assert not db.get(Setting,gate.INTENT_KEY)
    before=list(prepared['calls'])
    assert asyncio.run(gate.verify())['state']=='hold'
    assert prepared['calls']==before # no auto retry after a failed attempt
    no_side_effects(prepared)


def test_mid_check_current_input_change_never_saves_proof(prepared,client):
    prepared['fault']='mutate'
    assert asyncio.run(gate.verify())['state']=='hold'
    assert client.get(ROUTE).json()['state']=='hold'
    with Session() as db:assert db.get(Setting,gate.PROOF_KEY).value['state']=='hold'
    no_side_effects(prepared)


@pytest.mark.parametrize('change',['mode','safe','epoch','edit','fact','rule','credential','store_name','v1','expired','owner','proof','tampered_hash'])
def test_approval_rechecks_current_binding(prepared,client,change):
    assert asyncio.run(gate.verify())['state']=='ready'
    data=approve_payload(client)
    with Session() as db:
        if change=='mode':
            set_setting(db,'automation_schedule',{'publication_enabled':False,'publication_markets':{'wb':False,'ozon':True,'yandex':False}})
        elif change=='safe':set_setting(db,'safe_mode',True)
        elif change=='epoch':
            set_setting(db,'safe_mode',True);db.flush();set_setting(db,'safe_mode',False)
        elif change=='edit':db.get(Draft,data['draft_id']).revision+=1
        elif change=='fact':db.scalar(select(Product)).facts=[{'text':'synthetic new fact','verification_status':'VERIFIED'}]
        elif change=='rule':db.get(Memory,'rule').text+=' Новый смысл.'
        elif change=='credential':db.get(Account,'s').encrypted_token=encrypt_secret('CHANGED-SYNTHETIC')
        elif change=='store_name':db.get(StoreProfile,'s').name='Renamed synthetic store'
        elif change=='v1':set_setting(db,gate.V1_STATE,{'status':'consumed'})
        elif change=='expired':
            p=db.get(Setting,gate.PROOF_KEY);p.value={**p.value,'expires_at':(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()}
        elif change=='owner':
            db.scalar(select(User).where(User.role=='owner')).enabled=False
        elif change=='proof':
            p=db.get(Setting,gate.PROOF_KEY);p.value={**p.value,'trace':[]}
        elif change=='tampered_hash':
            p=db.get(Setting,gate.PROOF_KEY);record=deepcopy(p.value)
            record['trace'][0]['response']='f'*64
            p.value=record
        db.commit()
    assert client.post(ROUTE+'/approve',json=data).status_code>=400
    assert origin._read_marker('owner_intent') is None
    with Session() as db:
        assert not db.get(Setting,gate.INTENT_KEY)
        assert not db.scalar(select(Action.id)) and not db.scalar(select(Publication.id))


def test_restore_or_concurrent_approval_never_reopens_slot(prepared,client):
    assert asyncio.run(gate.verify())['state']=='ready'
    data=approve_payload(client)
    with Session() as db:owner=db.scalar(select(User).where(User.role=='owner')).id
    def approve():
        try:return gate.approve(owner,**data)['state']
        except ValueError:return 'denied'
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:approve(),range(2)))
    assert results.count('approved_local')==1 and results.count('denied')==1
    with Session() as db:
        intent=deepcopy(db.get(Setting,gate.INTENT_KEY).value)
        db.delete(db.get(Setting,gate.INTENT_KEY));db.commit() # DB-only rewind
    assert client.get(ROUTE).json()['state']=='hold'
    assert approve()=='denied'
    with Session() as db:
        set_setting(db,gate.INTENT_KEY,intent);set_setting(db,'safe_mode',True);db.commit()
    status=client.get(ROUTE).json()
    assert status['state']=='hold' and status['intent_sha256']==gate.fingerprint(intent)
    assert client.post(ROUTE+'/revoke',json={'intent_sha256':status['intent_sha256']}).json()['state']=='revoked'
    assert origin._read_marker('owner_intent_revoked')==gate.fingerprint(intent)
    with Session() as db:
        set_setting(db,gate.INTENT_KEY,intent);db.commit() # restore older approved consent
    assert client.get(ROUTE).json()['state']=='hold'
    no_side_effects(prepared)


def test_proof_scope_blocks_nonlocal_and_unplanned_calls(prepared):
    with gate.tx() as db:s=gate.snapshot(db)
    expected,_,_=gate.checker_plan(s)
    with gate.local_check_scope(expected):
        with pytest.raises(ValueError):
            asyncio.run(guard.request('ozon','review',body={'review_id':'synthetic'}))
        with pytest.raises(ValueError):
            asyncio.run(guard.request('ollama','chat',body={'model':MODEL,'messages':[]}))
        with pytest.raises(ValueError):
            asyncio.run(guard.request('ollama','health',url='https://invalid.example'))
    assert not prepared['calls']


def test_default_off_and_nonowner_access(prepared,client,monkeypatch):
    from argon2 import PasswordHasher
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.delenv('WB_OZON_TEST_APPROVAL_ONLY')
    assert client.get(ROUTE).json()['state']=='off'
    assert asyncio.run(gate.verify())['state']=='hold'
    assert not prepared['calls']
    with Session() as db:
        db.add(User(id='member',username='member',display_name='Synthetic Member',
                    password_hash=PasswordHasher().hash('member-test-only-123'),role='member',enabled=True))
        db.commit()
    with TestClient(app,headers={'Origin':'http://127.0.0.1:3000'}) as member:
        login=member.post('/auth/login',json={'username':'member','password':'member-test-only-123'})
        assert login.status_code==200
        member.headers['X-CSRF-Token']=login.json()['csrf']
        assert member.get(ROUTE).status_code==403
        assert member.post(ROUTE+'/approve',json={}).status_code==403
    with Session() as db:assert not db.get(Setting,gate.PROOF_KEY)

@pytest.mark.parametrize('prepared',['multi'],indirect=True)
def test_incomplete_later_group_never_becomes_owner_proof(prepared,client):
    prepared['fault']='second_group_reject'
    assert asyncio.run(gate.verify())['state']=='hold'
    assert sum(k=='rules' for k,m in prepared['calls'])==2
    assert client.get(ROUTE).json()['state']=='hold'
    with Session() as db:
        assert db.get(Setting,gate.PROOF_KEY).value['state']=='hold'
        assert not db.get(Setting,gate.INTENT_KEY)
    no_side_effects(prepared)


@pytest.mark.parametrize('defect',['no_source','revision','protected','trial','fallback','old_proof','repair'])
def test_nonsealed_or_ineligible_source_never_requests_model(prepared,client,defect):
    with Session() as db:
        d=db.get(Draft,prepared['draft'][0]);r=db.get(Review,prepared['review'])
        if defect=='no_source':db.delete(db.get(Setting,origin.KEY))
        elif defect=='revision':d.revision+=1
        elif defect=='protected':r.safety_critical=True
        elif defect=='trial':d.quality={**d.quality,'editorial_test_only':{'test_only':True}}
        elif defect=='fallback':d.model='safe-fallback-v1'
        elif defect=='old_proof':d.quality={**d.quality,'delivery_evidence_key':'wrong'}
        elif defect=='repair':d.quality={**d.quality,'confirmed_repair':{'status':'rechecked'}}
        db.commit()
    assert asyncio.run(gate.verify())['state']=='hold'
    assert client.get(ROUTE).json()['state']=='hold'
    assert not prepared['calls']
    with Session() as db:
        assert not db.get(Setting,gate.PROOF_KEY) and not db.get(Setting,gate.INTENT_KEY)

@pytest.mark.parametrize('prepared',['alias'],indirect=True)
def test_distinct_names_with_identical_attested_manifest_are_hold(prepared,client):
    assert config.MODEL!=config.SUPERVISOR_MODEL
    manifest=origin.config()['models']
    assert manifest[MODEL]['digest']==manifest[SUP]['digest']
    assert model_router.ModelRouter.supervisor_available()
    assert asyncio.run(gate.verify())['state']=='hold'
    assert client.get(ROUTE).json()['state']=='hold'
    assert not prepared['calls']
    with Session() as db:
        assert not db.get(Setting,gate.PROOF_KEY) and not db.get(Setting,gate.INTENT_KEY)
    no_side_effects(prepared)

def test_off_status_exposes_only_prior_withdrawal_and_never_revives(prepared,client,monkeypatch):
    assert asyncio.run(gate.verify())['state']=='ready'
    data=approve_payload(client)
    assert client.post(ROUTE+'/approve',json=data).status_code==200
    approved=client.get(ROUTE).json()
    prior=approved['intent_sha256']
    monkeypatch.delenv('WB_OZON_TEST_APPROVAL_ONLY')
    off=client.get(ROUTE).json()
    assert off['enabled'] is False and off['state']=='off_hold'
    assert off['intent_sha256']==prior and 'candidate' not in off and 'answer' not in off and 'review_text' not in off
    assert origin._read_marker('owner_intent_disabled')==prior
    assert client.post(ROUTE+'/approve',json=data).status_code>=400
    monkeypatch.setenv('WB_OZON_TEST_APPROVAL_ONLY',gate.MODE)
    assert client.get(ROUTE).json()['state']=='hold'
    assert client.get(ROUTE).json()['intent_sha256']==prior
    monkeypatch.delenv('WB_OZON_TEST_APPROVAL_ONLY')
    assert client.post(ROUTE+'/revoke',json={'intent_sha256':prior}).json()['state']=='revoked'
    monkeypatch.setenv('WB_OZON_TEST_APPROVAL_ONLY',gate.MODE)
    assert client.get(ROUTE).json()['state']=='hold'
    no_side_effects(prepared)


def test_normal_restart_invalidates_prior_intent_even_with_same_flag(prepared,client,monkeypatch):
    from app.main import app,lifespan
    assert asyncio.run(gate.verify())['state']=='ready'
    assert client.post(ROUTE+'/approve',json=approve_payload(client)).status_code==200
    prior=client.get(ROUTE).json()['intent_sha256']
    monkeypatch.setenv('WB_BACKGROUND_ROLE','api')
    async def restart():
        async with lifespan(app):
            pass
    asyncio.run(restart())
    assert origin._read_marker('owner_intent_disabled')==prior
    assert client.get(ROUTE).json()['state']=='hold'
    no_side_effects(prepared)


def test_failed_durable_disable_latches_only_phase2(prepared,client,monkeypatch):
    assert asyncio.run(gate.verify())['state']=='ready'
    assert client.post(ROUTE+'/approve',json=approve_payload(client)).status_code==200
    prior=client.get(ROUTE).json()['intent_sha256']
    real=origin._marker
    monkeypatch.setattr(origin,'_marker',lambda name,value:False if name=='owner_intent_disabled' else real(name,value))
    assert gate.invalidate_existing_intent() is False
    with Session() as db:
        assert db.get(Setting,gate.DISABLED_KEY).value['intent']==prior
    assert client.get(ROUTE).json()['state']=='hold'
    monkeypatch.delenv('WB_OZON_TEST_APPROVAL_ONLY')
    assert client.get(ROUTE).json()['state']=='off_hold'
    assert client.get(ROUTE).json()['intent_sha256']==prior
    # Ordinary application still serves existing authenticated requests; no
    # publication/learning/normal draft mutation took place.
    assert client.get('/auth/session').status_code==200
    no_side_effects(prepared)


def test_unused_installation_startup_no_local_denial_write(prepared):
    assert not origin._read_marker('owner_intent')
    assert gate.invalidate_existing_intent() is True
    assert not gate.marker_present('owner_intent_disabled')
    with Session() as db:assert not db.get(Setting,gate.DISABLED_KEY)

def test_startup_transient_marker_read_failure_remains_hold_after_recovery(prepared,client,monkeypatch):
    from app.main import app,lifespan
    assert asyncio.run(gate.verify())['state']=='ready'
    assert client.post(ROUTE+'/approve',json=approve_payload(client)).status_code==200
    prior=client.get(ROUTE).json()['intent_sha256']
    real=origin._read_marker
    attempts=[]
    def transient(name):
        if name=='owner_intent' and not attempts:
            attempts.append(name)
            return None
        return real(name)
    monkeypatch.setattr(origin,'_read_marker',transient)
    monkeypatch.setenv('WB_BACKGROUND_ROLE','api')
    async def restart():
        async with lifespan(app):
            pass
    asyncio.run(restart())
    assert attempts==['owner_intent'] and real('owner_intent')==prior
    assert gate._uncertain_disable_in_process
    assert real('owner_intent_disabled')==gate.UNCERTAIN_DENY
    with Session() as db:assert db.get(Setting,gate.DISABLED_KEY).value['state']=='uncertain_prior_intent'
    result=client.get(ROUTE).json()
    assert result['state']=='hold' and result['intent_sha256']==prior
    assert 'candidate' not in result and client.get('/auth/session').status_code==200
    no_side_effects(prepared)


def test_off_transient_marker_read_failure_not_off_or_ready(prepared,client,monkeypatch):
    assert asyncio.run(gate.verify())['state']=='ready'
    assert client.post(ROUTE+'/approve',json=approve_payload(client)).status_code==200
    prior=client.get(ROUTE).json()['intent_sha256']
    real=origin._read_marker
    attempts=[]
    def transient(name):
        if name=='owner_intent' and not attempts:
            attempts.append(name)
            return None
        return real(name)
    monkeypatch.setattr(origin,'_read_marker',transient)
    monkeypatch.delenv('WB_OZON_TEST_APPROVAL_ONLY')
    result=client.get(ROUTE).json()
    assert result['state']=='off_hold' and result['enabled'] is False
    assert result['intent_sha256']==prior and 'candidate' not in result
    assert real('owner_intent_disabled')==gate.UNCERTAIN_DENY
    monkeypatch.setenv('WB_OZON_TEST_APPROVAL_ONLY',gate.MODE)
    assert client.get(ROUTE).json()['state']=='hold'
    assert client.post(ROUTE+'/revoke',json={'intent_sha256':prior}).status_code==200
    no_side_effects(prepared)


@pytest.mark.parametrize('bad_marker',['malformed','missing'])
def test_malformed_marker_or_prior_db_intent_never_interpreted_as_unused(prepared,client,monkeypatch,bad_marker):
    assert asyncio.run(gate.verify())['state']=='ready'
    assert client.post(ROUTE+'/approve',json=approve_payload(client)).status_code==200
    path=origin.FENCE_ROOT/'owner_intent'
    if bad_marker=='malformed':path.write_text('invalid hash',encoding='utf-8')
    else:path.unlink()
    assert origin._read_marker('owner_intent') is None
    assert gate.invalidate_existing_intent() is False
    assert gate._uncertain_disable_in_process
    assert origin._read_marker('owner_intent_disabled')==gate.UNCERTAIN_DENY
    with Session() as db:assert db.get(Setting,gate.DISABLED_KEY).value['state']=='uncertain_prior_intent'
    monkeypatch.delenv('WB_OZON_TEST_APPROVAL_ONLY')
    off=client.get(ROUTE).json()
    assert off['state']=='off_hold' and 'candidate' not in off and 'intent_sha256' not in off
    monkeypatch.setenv('WB_OZON_TEST_APPROVAL_ONLY',gate.MODE)
    assert client.get(ROUTE).json()['state']=='hold'
    no_side_effects(prepared)


def test_uncertain_read_double_persistence_failure_still_holds_current_boot(prepared,client,monkeypatch):
    assert asyncio.run(gate.verify())['state']=='ready'
    assert client.post(ROUTE+'/approve',json=approve_payload(client)).status_code==200
    prior=client.get(ROUTE).json()['intent_sha256']
    from sqlalchemy.exc import SQLAlchemyError
    with monkeypatch.context() as m:
        real=origin._read_marker
        m.setattr(origin,'_read_marker',lambda name:None if name=='owner_intent' else real(name))
        m.setattr(origin,'_marker',lambda *a,**kw:False)
        def fail(*a,**kw):raise SQLAlchemyError('synthetic fault')
        m.setattr(gate,'set_setting',fail)
        assert gate.invalidate_existing_intent() is False
    assert gate._uncertain_disable_in_process
    assert origin._read_marker('owner_intent')==prior and not gate.marker_present('owner_intent_disabled')
    with Session() as db:assert not db.get(Setting,gate.DISABLED_KEY)
    result=client.get(ROUTE).json()
    assert result['state']=='hold' and result['intent_sha256']==prior
    assert client.get('/auth/session').status_code==200
    no_side_effects(prepared)
