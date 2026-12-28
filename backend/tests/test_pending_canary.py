"""Synthetic only: actual generation and durable checker with local mocks."""
import asyncio,json
from datetime import datetime,timezone
import httpx,pytest
from sqlalchemy import select
from app import db,config,services,live_canary as gate,model_router,pending_canary as pending
from app.integrations import guard
from app.generation_control import batch_context
from app.draft_audit import recheck_step
from app.review_sections import review_sections
from app.security import encrypt_secret
from test_live_canary import configuration

MODEL='synthetic-instruct:4b';OWNER='synthetic-owner';STORE='synthetic-store';RID='synthetic-review'
ANSWER='Здравствуйте! Сожалеем, что при использовании органайзера внутренний край цепляется за пальцы, а переставлять перегородки неудобно. Спасибо, что сообщили об этих замечаниях.'
BUYER='После раскрытия внутренний край цепляется за пальцы. Перегородки переставлять неудобно.'

@pytest.fixture
def scenario(monkeypatch):
    cfg=configuration(monkeypatch,MODEL)
    monkeypatch.setattr(services,'MODEL',MODEL);monkeypatch.setattr(model_router,'MODEL',MODEL)
    monkeypatch.setattr(model_router,'SUPERVISOR_MODEL','');monkeypatch.setattr(config,'REAL_PUBLISH',False)
    monkeypatch.setattr(services,'REAL_PUBLISH',False)
    calls=[]
    async def transport(req):
        if str(req.url).endswith('/api/tags'):
            calls.append('attest');return httpx.Response(200,json={'models':[{'name':MODEL,'digest':'b'*64}]})
        assert str(req.url).endswith('/api/chat'),'unexpected external request'
        body=json.loads(req.content);assert body['model']==MODEL
        props=set((body.get('format') or {}).get('properties') or {})
        if props=={'variants'}:out=json.dumps({'variants':[ANSWER]},ensure_ascii=False);calls.append('candidate')
        elif props=={'compliant','violations','revised_answer'}:out=json.dumps({'compliant':True,'violations':[],'revised_answer':''});calls.append('group')
        elif not props:out=ANSWER;calls.append('candidate')
        else:pytest.fail('unexpected model schema')
        return httpx.Response(200,json={'done':True,'done_reason':'stop','prompt_eval_count':100,'message':{'content':out}})
    monkeypatch.setattr(guard,'transport',httpx.MockTransport(transport))
    with db.Session() as s:
        s.add(db.User(id=OWNER,username=OWNER,display_name='Synthetic owner',password_hash='unused',role='owner',enabled=True))
        s.add(db.StoreProfile(id=STORE,name='Synthetic',provider='wb'));s.add(db.Account(id=STORE,encrypted_token=encrypt_secret('synthetic-unused')))
        s.add(db.Product(id='synthetic-product',name='Синтетический органайзер',category='Органайзер',brand='SYNTHETIC',part_number='T-1'))
        s.flush();now=datetime.now(timezone.utc).isoformat();r=db.Review(id=RID,wb_account_id=STORE,wb_review_id='synthetic-remote',product_id='synthetic-product',rating=2,text=BUYER,
            sections=review_sections({'text':BUYER,'pros':'','cons':''},'wb'),marketplace='wb',status='unanswered',risk='NORMAL',manual=False,safety_critical=False,created_at=now,received_at=now)
        s.add(r)
        # Distinct whole synthetic semantic clauses deliberately exceed one
        # verification group. No actual buyer or production policy is used.
        for i in range(10):s.add(db.Memory(id='synthetic-rule-'+str(i),kind='REVIEW_RULE',scope='global',enabled=True,text=f'Условие {i}. '+('Ответьте на все существенные замечания покупателя по существу, не придумывая причины. '*7)))
        db.set_setting(s,'test_mode',True);db.set_setting(s,'safe_mode',True);db.set_setting(s,'assistant_enabled',True);db.set_setting(s,'editorial_action_cards_enabled',False)
        db.set_setting(s,'active_store:'+OWNER,STORE)
        db.set_setting(s,'automation_schedule',{'enabled':True,'autonomous_reviews':True,'drafts_enabled':False,'publication_enabled':False,'publication_markets':dict(pending.OFF_MARKETS),'publication_reviews':True,'publication_questions':False,'publication_low_ratings':True,'publication_all_low_ratings':True})
        s.commit()
    return cfg,calls


def start(scenario):
    cfg,calls=scenario
    with db.Session() as s:
        preview=pending.preview(s,OWNER,STORE,cfg);assert preview['state']=='prepare_candidate'
        pin=preview['prepare']['review_pin']
        with pytest.raises(ValueError):pending.create_job(s,OWNER,RID,cfg,'0'*64)
        s.rollback()
        assert pending.create_job(s,OWNER,RID,cfg,pin)=={'state':'preparing'}
        with pytest.raises(ValueError):pending.create_job(s,OWNER,RID,cfg,pin)
        s.rollback();claim=pending.state(s)['claim'];job=s.get(db.Job,claim['job_id']);job.status='running';s.commit()
        token=batch_context.set({'job_id':job.id,'requested_by':OWNER,'interactive':True})
        try:asyncio.run(services.generate_draft(s,RID))
        finally:batch_context.reset(token)
        r=s.get(db.Review,RID);d=s.scalar(select(db.Draft).where(db.Draft.review_id==RID))
        assert d and d.text==ANSWER and d.model==MODEL
        assert pending.origin(s,d,r,cfg),d.quality
        assert gate.SOURCE not in d.quality and not gate.source_current(d,r,cfg)
        assert not pending.final_origin(s,d,r,cfg)
        assert d.quality['owner_rules']['continuation'] is True
        job=s.scalar(select(db.Job).where(db.Job.kind=='draft_recheck'));assert job
        return d.id,job.id,pending.state(s)['claim']


def test_first_pending_groups_complete_exactly_once(scenario,monkeypatch):
    cfg,calls=scenario;did,jid,claim=start(scenario)
    with db.Session() as s:
        d=s.get(db.Draft,did);total=d.quality[pending.MARKER]['groups'];assert total>1
    for i in range(total):
        asyncio.run(recheck_step(jid))
        with db.Session() as s:
            d=s.get(db.Draft,did);r=s.get(db.Review,RID)
            assert d.revision==1 and d.text==ANSWER and d.original==ANSWER and not d.edits
            assert pending.state(s)['completed']==list(range(i+1)),d.quality
            assert bool(pending.final_origin(s,d,r,cfg))==(i+1==total)
            assert s.query(db.Publication).count()==0 and s.query(db.VerifiedReplyContext).count()==0
    assert calls.count('group')==total
    with db.Session() as s:
        assert pending.preview(s,OWNER,STORE,cfg)['state']=='prepared_review'
        # Only simulate later eligibility settings, never invoke provider or
        # perform any real publication; existing exact proof remains mandatory.
        monkeypatch.setattr(config,'REAL_PUBLISH',True);monkeypatch.setattr(services,'REAL_PUBLISH',True)
        schedule=db.setting(s,'automation_schedule');db.set_setting(s,'automation_schedule',{**schedule,'publication_markets':dict(gate.MARKETS)});db.set_setting(s,'safe_mode',False);s.commit()
        r=s.get(db.Review,RID);d=s.get(db.Draft,did)
        assert gate.exact_proof(s,r,d,cfg)['pending_origin']
        s.add(db.User(id='synthetic-other-owner',username='synthetic-other-owner',display_name='Synthetic other',password_hash='unused',role='owner',enabled=True));db.set_setting(s,'active_store:synthetic-other-owner',STORE);s.commit()
        with pytest.raises(ValueError):gate.arm(s,'synthetic-other-owner',RID,did,1,gate.digest(ANSWER),cfg,ui_scope=gate.UI_SCOPE,ui_store=STORE)
        s.rollback();d=s.get(db.Draft,did)
        d.revision=2;s.flush();assert not pending.origin(s,d,r,cfg);s.rollback()
        d=s.get(db.Draft,did);q=dict(d.quality);q['owner_rules']={**q['owner_rules'],'verified_groups':0};d.quality=q;s.flush()
        with pytest.raises(ValueError):gate.exact_proof(s,r,d,cfg)
        s.rollback()


def test_old_or_unattested_group_never_promoted(scenario,monkeypatch):
    cfg,calls=scenario;did,jid,claim=start(scenario)
    original=gate.attest;count=0
    async def mismatch():
        nonlocal count
        count+=1
        return cfg if count==1 else None
    monkeypatch.setattr(gate,'attest',mismatch)
    asyncio.run(recheck_step(jid))
    with db.Session() as s:
        d=s.get(db.Draft,did);r=s.get(db.Review,RID);assert pending.state(s)['completed']==[]
        assert d.quality['owner_rules'].get('group_progress',{}).get('completed')==[0]
        assert not pending.final_origin(s,d,r,cfg)
    monkeypatch.setattr(gate,'attest',original)
    asyncio.run(recheck_step(jid))
    with db.Session() as s:
        d=s.get(db.Draft,did);r=s.get(db.Review,RID);assert pending.state(s)['completed']==[]
        assert not pending.final_origin(s,d,r,cfg)


@pytest.mark.parametrize('change',['rule','product','rating','received','revision','recreate','wire','owner_store'])
def test_exact_receipt_rejects_changed_inputs(scenario,monkeypatch,change):
    cfg,calls=scenario;did,jid,claim=start(scenario)
    with db.Session() as s:
        d=s.get(db.Draft,did);r=s.get(db.Review,RID);p=s.get(db.Product,r.product_id)
        if change=='rule':s.get(db.Memory,'synthetic-rule-0').text+=' Другое обязательное условие.'
        elif change=='product':p.name+=' дополнено'
        elif change=='rating':r.rating=3
        elif change=='received':r.received_at=datetime.now(timezone.utc).isoformat()
        elif change=='revision':d.revision=2
        elif change=='recreate':
            copied=dict(d.quality);s.delete(d);s.flush();d=db.Draft(id='synthetic-recreated-draft',review_id=r.id,text=ANSWER,original=ANSWER,revision=1,edits=[],model=MODEL,quality=copied);s.add(d)
        elif change=='owner_store':
            s.add(db.StoreProfile(id='synthetic-other',name='Synthetic other',provider='wb'));db.set_setting(s,'active_store:'+OWNER,'synthetic-other')
        elif change=='wire':
            from app import rule_check_plan
            monkeypatch.setattr(rule_check_plan,'request_json',lambda payload,group:json.dumps({**payload,'owner_rules':group},ensure_ascii=False,sort_keys=True,separators=(',',':')))
        s.commit()
        rules=services.matching_owner_rules(s,p);facts=services.review_verified_facts(s,r,p,rules)
        assert pending.check_claim(s,d,r,p,rules,facts,cfg) is None
        assert not pending.final_origin(s,d,r,cfg)
        assert s.query(db.Publication).count()==0


def test_group_commit_crash_rolls_back_both_checkpoint_and_authority(scenario,monkeypatch):
    cfg,calls=scenario;did,jid,claim=start(scenario)
    real=pending.finish_check
    def crash(*args,**kwargs):
        assert real(*args,**kwargs)
        raise RuntimeError('synthetic crash before checkpoint commit')
    monkeypatch.setattr(pending,'finish_check',crash)
    with pytest.raises(RuntimeError):asyncio.run(recheck_step(jid))
    with db.Session() as s:
        d=s.get(db.Draft,did);assert pending.state(s)['completed']==[]
        assert not d.quality['owner_rules'].get('group_progress',{}).get('completed')
        assert s.query(db.Publication).count()==0
    monkeypatch.setattr(pending,'finish_check',real)
    asyncio.run(recheck_step(jid))
    with db.Session() as s:
        assert pending.state(s)['completed']==[0]


def test_store_rotation_during_group_cannot_certify(scenario,monkeypatch):
    cfg,calls=scenario;did,jid,claim=start(scenario)
    actual=gate.attest;count=0
    async def rotate():
        nonlocal count
        count+=1
        if count==2:
            with db.Session() as s:
                s.add(db.StoreProfile(id='synthetic-other',name='Synthetic other',provider='wb'));db.set_setting(s,'active_store:'+OWNER,'synthetic-other');s.commit()
        return await actual()
    monkeypatch.setattr(gate,'attest',rotate)
    asyncio.run(recheck_step(jid))
    with db.Session() as s:
        d=s.get(db.Draft,did);assert pending.state(s)['completed']==[]
        assert not pending.final_origin(s,d,s.get(db.Review,RID),cfg)
        assert s.query(db.Publication).count()==0


def test_timeout_retries_same_attested_group_without_skip(scenario,monkeypatch):
    cfg,calls=scenario;did,jid,claim=start(scenario)
    from app.integrations import ollama
    actual=ollama.structured
    async def timeout(*args,**kwargs):raise TimeoutError('synthetic timeout')
    monkeypatch.setattr(ollama,'structured',timeout)
    asyncio.run(recheck_step(jid))
    with db.Session() as s:
        d=s.get(db.Draft,did);r=s.get(db.Review,RID);j=s.get(db.Job,jid)
        assert pending.state(s)['completed']==[] and not pending.final_origin(s,d,r,cfg)
        assert d.quality['owner_rules']['technical_error'] is True and j.status=='queued'
        d.quality={**d.quality,'owner_rules':{**d.quality['owner_rules'],'retry_at':0}}
        j.result={**j.result,'retry_at':0};s.commit()
    monkeypatch.setattr(ollama,'structured',actual)
    asyncio.run(recheck_step(jid))
    with db.Session() as s:
        assert pending.state(s)['completed']==[0] and s.query(db.Publication).count()==0


def test_pending_proof_never_authorizes_before_completion(scenario,monkeypatch):
    cfg,calls=scenario;did,jid,claim=start(scenario)
    monkeypatch.setattr(config,'REAL_PUBLISH',True)
    with db.Session() as s:
        db.set_setting(s,'safe_mode',False);schedule=db.setting(s,'automation_schedule');db.set_setting(s,'automation_schedule',{**schedule,'publication_markets':dict(gate.MARKETS)});s.commit()
        d=s.get(db.Draft,did);r=s.get(db.Review,RID)
        with pytest.raises(ValueError):gate.exact_proof(s,r,d,cfg)
        with pytest.raises(ValueError):gate.arm(s,OWNER,RID,did,1,gate.digest(ANSWER),cfg,ui_scope=gate.UI_SCOPE,ui_store=STORE)
        s.rollback();assert s.query(db.Action).count()==0 and s.query(db.Publication).count()==0


def test_one_group_selection_fences_every_ordinary_source(scenario,monkeypatch):
    from app.live_canary_view import preview
    cfg,calls=scenario
    with db.Session() as s:
        for x in s.scalars(select(db.Memory)):s.delete(x)
        s.add(db.Memory(id='synthetic-single-rule',kind='REVIEW_RULE',scope='global',enabled=True,
            text='Ответьте на все существенные замечания покупателя по существу, не придумывая причины.'))
        s.commit()
    did,jid,claim=start(scenario)
    assert calls.count('group')==0
    with db.Session() as s:
        d=s.get(db.Draft,did);assert d.quality[pending.MARKER]['groups']==1
        assert pending.preview(s,OWNER,STORE,cfg)['state']=='pending_review'
        # An unrelated newer ordinary source is generated by the unchanged path.
        now=datetime.now(timezone.utc).isoformat();r=s.get(db.Review,RID)
        s.add(db.Review(id='synthetic-unrelated',wb_account_id=STORE,wb_review_id='synthetic-unrelated-remote',
            product_id=r.product_id,rating=r.rating,text=r.text,sections=r.sections,marketplace='wb',
            status='unanswered',risk='NORMAL',manual=False,safety_critical=False,created_at=now,received_at=now))
        s.commit()
        asyncio.run(services.generate_draft(s,'synthetic-unrelated'))
        u=s.get(db.Review,'synthetic-unrelated');other=s.scalar(select(db.Draft).where(db.Draft.review_id==u.id))
        assert gate.source_current(other,u,cfg),other.quality
        unrelated=other.id
    asyncio.run(recheck_step(jid))
    with db.Session() as s:
        d=s.get(db.Draft,did);r=s.get(db.Review,RID)
        assert pending.final_origin(s,d,r,cfg)
        assert pending.preview(s,OWNER,STORE,cfg)['state']=='prepared_review'
        monkeypatch.setattr(config,'REAL_PUBLISH',True);monkeypatch.setattr(services,'REAL_PUBLISH',True)
        db.set_setting(s,'safe_mode',False);schedule=db.setting(s,'automation_schedule')
        db.set_setting(s,'automation_schedule',{**schedule,'publication_markets':dict(gate.MARKETS)})
        s.add(db.User(id='synthetic-other-owner',username='synthetic-other-owner',display_name='Synthetic other',password_hash='unused',role='owner',enabled=True))
        db.set_setting(s,'active_store:synthetic-other-owner',STORE);s.commit()
        u=s.get(db.Review,'synthetic-unrelated');other=s.get(db.Draft,unrelated)
        assert gate.exact_proof(s,r,d,cfg)['pending_origin']
        with pytest.raises(ValueError):gate.exact_proof(s,u,other,cfg)
        assert preview(s,OWNER,STORE,cfg)['arm']['draft_id']==did
        assert preview(s,'synthetic-other-owner',STORE,cfg)=={'state':'unavailable'}
        for actor,review,draft in [('synthetic-other-owner',r,d),(OWNER,u,other)]:
            with pytest.raises(ValueError):
                gate.arm(s,actor,review.id,draft.id,1,gate.digest(draft.text),cfg,ui_scope=gate.UI_SCOPE,ui_store=STORE)
            s.rollback()
        # Even a failed/recreated selection cannot fall through to a newer draft.
        db.set_setting(s,pending.KEY,{**pending.state(s),'draft_id':'synthetic-missing'});s.commit()
        assert preview(s,OWNER,STORE,cfg)=={'state':'no_candidate'}
        assert s.query(db.Action).count()==0 and s.query(db.Publication).count()==0


@pytest.mark.parametrize('rotation',['same','release','cutoff','model','disabled','malformed','empty'])
def test_fenced_failed_selection_cannot_be_replaced(scenario,monkeypatch,rotation):
    from app.live_canary_view import preview
    from app.ozon_candidate_provenance import disarmed
    cfg,calls=scenario
    with db.Session() as s:
        pin=pending.preview(s,OWNER,STORE,cfg)['prepare']['review_pin']
        pending.create_job(s,OWNER,RID,cfg,pin)
        current=pending.state(s);claim=current['claim'];j=s.get(db.Job,claim['job_id']);j.status='failed'
        db.set_setting(s,pending.KEY, {} if rotation=='empty' else 'malformed' if rotation=='malformed' else current)
        s.commit()
        prior=s.get(db.Setting,pending.KEY).value
        if rotation=='release':monkeypatch.setenv('WB_RELEASE_SHA','c'*40)
        elif rotation=='cutoff':
            from datetime import timedelta
            monkeypatch.setenv('WB_LIVE_CANARY_RELEASE_SINCE',(datetime.now(timezone.utc)-timedelta(seconds=30)).isoformat())
        elif rotation=='model':
            monkeypatch.setenv('WB_LIVE_CANARY_MODEL_ATTESTATION',json.dumps({MODEL:{'digest':'c'*64,'license':'MIT'}}))
        elif rotation=='disabled':monkeypatch.delenv('WB_LIVE_CANARY_ONLY')
        fresh=gate.config()
        assert pending.selected(s,fresh) is not None
        new_pending=pending.preview(s,OWNER,STORE,fresh)
        if rotation=='same':assert new_pending['failure_code']=='legacy_unknown'
        else:assert new_pending=={'state':'unavailable'}
        with pytest.raises(ValueError):pending.create_job(s,OWNER,RID,fresh,pin)
        s.rollback()
        assert s.get(db.Setting,pending.KEY).value==prior
        assert s.query(db.Job).count()==1
        assert not disarmed(s)
        monkeypatch.setattr(config,'REAL_PUBLISH',True)
        db.set_setting(s,'test_mode',False);db.set_setting(s,'safe_mode',False);s.commit()
        if rotation=='disabled':
            with pytest.raises(ValueError):guard.validate('wb','publish',body={'id':'synthetic','text':ANSWER})
        assert s.query(db.Action).count()==0 and s.query(db.Publication).count()==0


def test_seal_failure_diagnostic_is_first_allowlisted_and_never_receipt(scenario):
    cfg,calls=scenario
    with db.Session() as s:
        pin=pending.preview(s,OWNER,STORE,cfg)['prepare']['review_pin']
        pending.create_job(s,OWNER,RID,cfg,pin)
        claim=pending.state(s)['claim']
        pending.record_failure(s,claim,'private secret string')
        assert 'seal_failure' not in pending.state(s)
        pending.record_failure(s,claim,'candidate_text_changed');s.commit()
        pending.record_failure(s,claim,'mode_or_attestation_changed');s.commit()
        current=pending.state(s)
        assert current['seal_failure']=='candidate_text_changed'
        assert current['claim']==claim and current['completed']==[] and not current.get('receipt')
        r=s.get(db.Review,RID)
        s.add(db.Draft(id='synthetic-failed',review_id=RID,text=ANSWER,original=ANSWER,model=MODEL,quality={}))
        s.commit()
        assert pending.preview(s,OWNER,STORE,cfg)['failure_code']=='candidate_text_changed'
        assert not pending.origin(s,s.get(db.Draft,'synthetic-failed'),r,cfg)
        assert s.query(db.Action).count()==0 and s.query(db.Publication).count()==0


def test_real_generation_records_changed_candidate_without_receipt(scenario,monkeypatch):
    cfg,calls=scenario
    actual=services.enforce_owner_rules
    async def style_change(*args,**kwargs):
        reply,proof=await actual(*args,**kwargs)
        return reply+' Благодарим за обратную связь.',proof
    monkeypatch.setattr(services,'enforce_owner_rules',style_change)
    with db.Session() as s:
        pin=pending.preview(s,OWNER,STORE,cfg)['prepare']['review_pin']
        pending.create_job(s,OWNER,RID,cfg,pin)
        claim=pending.state(s)['claim'];job=s.get(db.Job,claim['job_id']);job.status='running';s.commit()
        token=batch_context.set({'job_id':job.id,'requested_by':OWNER,'interactive':True})
        try:asyncio.run(services.generate_draft(s,RID))
        finally:batch_context.reset(token)
        d=s.scalar(select(db.Draft).where(db.Draft.review_id==RID))
        assert d and d.text!=ANSWER
        current=pending.state(s)
        assert current['seal_failure']=='candidate_text_changed' and not current.get('receipt') and current['completed']==[]
        assert pending.MARKER not in d.quality and gate.SOURCE not in d.quality
        assert pending.preview(s,OWNER,STORE,cfg)['failure_code']=='candidate_text_changed'
        assert s.query(db.Action).count()==0 and s.query(db.Publication).count()==0
