import asyncio
import time
from unittest.mock import AsyncMock,Mock
import pytest
from sqlalchemy import select
from app import unpublished_draft_triage as triage
from app.db import Session, StoreProfile, Product, Review, Draft, User, Job, ReviewLibraryAuditRow, Publication, Action, GenerationClaim, VerifiedReplyText, Setting

OLD='Здравствуйте! Благодарим за оценку. Проверьте комплектность набора.'


def seed(client, *, rid='r', message='Качество не устроило', answer=OLD, rating=3, status='manual_review', market='wb',
         sections=None, quality=None, edits=None, existing='', product_market=None, manual=False, critical=False):
    with Session() as db:
        owner=db.scalar(select(User).where(User.role=='owner'))
        account='owner' if market=='wb' else 'oz'
        if account!='owner' and not db.get(StoreProfile,account):db.add(StoreProfile(id=account,provider=market,name=market))
        db.add(Product(id='p'+rid,name='Автомобильная салфетка',marketplace=product_market or market,brand='TEST'))
        db.flush()
        review=Review(id=rid,wb_review_id=rid,product_id='p'+rid,rating=rating,text=message,sections=sections or {},
            marketplace=market,wb_account_id=account,status=status,existing_answer=existing,manual=manual,safety_critical=critical,risk='NORMAL')
        db.add(review);db.flush()
        db.add(Draft(id='d'+rid,review_id=rid,text=answer,original=answer,revision=1,edits=edits or [],quality=quality or {'passed':True,'score':99}))
        db.commit()
        return owner.id,account


def batch(actor,account):
    with Session() as db:return triage.create_batch(db,actor,account)


def tick(jid):return asyncio.run(triage.step(jid,Session,triage.ModelPorts(triage.primary,triage.local_writer,triage.independent)))


def row(jid,rid='r'):
    with Session() as db:
        r=db.get(ReviewLibraryAuditRow,(jid,rid));return r.status,dict(r.verification_progress or {})


def draft_state(rid='r'):
    with Session() as db:
        d=db.scalar(select(Draft).where(Draft.review_id==rid));r=db.get(Review,rid)
        return d.id,d.text,d.original,d.model,d.revision,d.quality,d.edits,r.status,r.is_answered,r.existing_answer


@pytest.fixture
def mock_models(monkeypatch):
    from app.model_router import ModelRouter
    from app.review_context import context_proof
    from app.owner_reply_policy import fingerprint
    from app.rule_execution import verification_key
    from app.review_autonomy import evidence_key
    from app import config,services,scheduled_publication,learned_reply_templates,library_workspace
    monkeypatch.setattr(ModelRouter,'supervisor_available',staticmethod(lambda:True))
    original_choose=ModelRouter.choose
    monkeypatch.setattr(ModelRouter,'choose',lambda self,task='STANDARD': {'model':'independent:mock','options':{}} if task=='REPLY_SUPERVISOR' else original_choose(self,task))
    async def verify(review,product,rules,facts,answer,previous):
        from app.db import now
        count,partition=triage._group_plan(review,product,rules,facts,answer)
        verdict={'checked':True,'passed':True,'fingerprint':fingerprint(rules),'input_key':verification_key(answer,review,product,rules,facts),
            'checked_at':now(),'review_context_proof':context_proof(review,answer),'semantic_groups':count,'verified_groups':count,
            'verification_method':'model' if count else 'local_constraints','issues':[],'violations':[]}
        if count:
            verdict['group_progress']={'version':1,'input':verification_key(answer,review,product,rules,facts,model_profile=ModelRouter().choose('OWNER_RULES')),
                'partition':partition,'completed':list(range(count)),'expires_at':time.time()+86400}
        return verdict
    async def supervisor(review,product,rules,facts,answer,previous):
        return 'clear',{'status':'clear','input_key':evidence_key(review,product,rules,facts,answer),'model':'independent:mock','mode':'enforce','issues':[]}
    p,s=AsyncMock(side_effect=verify),AsyncMock(side_effect=supervisor)
    monkeypatch.setattr(triage,'primary',p);monkeypatch.setattr(triage,'independent',s)
    forbidden=Mock(side_effect=AssertionError('forbidden external or mutation boundary'))
    for mod,name in [(services,'provider_for'),(services,'confirm_action'),(scheduled_publication,'handoff_verified_draft'),
                     (scheduled_publication,'queue_verified_reply'),(learned_reply_templates,'remember_template'),(library_workspace,'suggest_case_rule')]:
        monkeypatch.setattr(mod,name,forbidden)
    yield p,s,forbidden
    forbidden.assert_not_called()


def test_known_bad_high_score_original_then_candidate_then_full_proof_and_ordinary_eligibility(client,mock_models):
    actor,account=seed(client,sections={'comment':'Качество не устроило'},message='')
    before=draft_state(); jid=batch(actor,account)
    with Session() as db:library=set(db.scalars(select(VerifiedReplyText.id)))
    assert batch(actor,account)==jid
    assert tick(jid)=='pending'
    _,stage=row(jid);assert stage['phase']=='replacement' and 'что именно' in stage['proposal'] and 'комплект' not in stage['proposal']
    assert mock_models[0].await_count==0
    assert draft_state()==before
    assert tick(jid)=='verified_proposal'
    assert mock_models[0].await_count==mock_models[1].await_count==1
    with Session() as db:
        result=triage.current_proposal(db,jid,'r');assert result and result['proposed_revision']==2
        assert db.scalar(select(Publication.id)) is None and db.scalar(select(Action.id)) is None and set(db.scalars(select(VerifiedReplyText.id)))==library
        # Actual unchanged eligibility code on a transient proposed draft; never queue or confirm.
        from app.scheduled_publication import eligibility_reason
        review=db.get(Review,'r'); trans=Draft(id='dr',review_id='r',revision=2,text=result['text'],original=OLD,quality=result['quality'])
        schedule={'publication_low_ratings':True,'publication_all_low_ratings':True,'publication_reviews':True,'autonomous_reviews':True,'enabled':True}
        assert eligibility_reason(db,review,trans,schedule)==''
        # Alter one statement; same proof and proposed revision no longer sufficient.
        trans.text=OLD
        assert eligibility_reason(db,review,trans,schedule)!=''
    assert draft_state()==before
    assert tick(jid)=='completed'; assert tick(jid)=='completed'


def test_current_good_text_preserved_after_exact_check(client,mock_models):
    actor,account=seed(client,message='Качество не устроило',answer='Здравствуйте! Спасибо за отзыв. Нам жаль, что качество товара Вас не устроило. Уточните, пожалуйста, что именно Вам не понравилось?')
    # Use exact existing presentation policy for this synthetic context.
    with Session() as db:
        review,draft=triage._get_pair(db,'r'); product,rules,facts,_=triage.context(db,review,draft)
        draft.text,draft.original=triage._special(review,product,rules,facts)[1],triage._special(review,product,rules,facts)[1]
        db.commit()
    before=draft_state();jid=batch(actor,account)
    assert tick(jid)=='verified_original'
    with Session() as db:assert triage.current_proposal(db,jid,'r')['proposed_revision']==1
    assert draft_state()==before


def test_pending_groups_and_technical_failures_do_not_rewrite(client,mock_models,monkeypatch):
    actor,account=seed(client,message='Качество не устроило')
    with Session() as db:
        r,d=triage._get_pair(db,'r');p,rules,facts,_=triage.context(db,r,d);d.text=triage._special(r,p,rules,facts)[1];d.original=d.text;db.commit()
    before=draft_state();jid=batch(actor,account)
    monkeypatch.setattr(triage,'primary',AsyncMock(return_value={'checked':False,'passed':False,'continuation':True,'verified_groups':1,'semantic_groups':5}))
    assert tick(jid)=='pending';assert row(jid)[1]['phase']=='original';assert draft_state()==before
    monkeypatch.setattr(triage,'primary',AsyncMock(return_value={'checked':False,'passed':False,'technical_error':True}))
    for i in range(triage.MAX_TECHNICAL):
        assert tick(jid)==('held' if i==triage.MAX_TECHNICAL-1 else 'pending')
        with Session() as db:
            audit=db.get(ReviewLibraryAuditRow,(jid,'r'));audit.retry_at=0;db.commit()
    assert row(jid)[1]['reason']=='primary_unavailable'
    assert draft_state()==before


def test_stale_sections_after_model_cannot_seal_proposal(client,mock_models,monkeypatch):
    actor,account=seed(client);jid=batch(actor,account);assert tick(jid)=='pending'
    original=mock_models[0].side_effect
    async def mutate(*args):
        result=await original(*args)
        with Session() as db:
            r=db.get(Review,'r');r.sections={'supplement':'Новый комментарий после проверки'};db.commit()
        return result
    monkeypatch.setattr(triage,'primary',mutate)
    assert tick(jid)=='held';assert row(jid)[1]['reason']=='stale_context'
    with Session() as db:assert triage.current_proposal(db,jid,'r') is None


@pytest.mark.parametrize('case',['manual','human_edit','critical','publication','action','manifest','provider_answer','pending_status','trial','wrong_product_market'])
def test_protected_draft_not_rewritten_or_verified(client,mock_models,case):
    kw={'manual':{'manual':True},'human_edit':{'edits':[{'by':'owner'}]},'critical':{'critical':True},
        'provider_answer':{'existing':'Already answered'},'pending_status':{'status':'answer_pending'},'wrong_product_market':{'product_market':'ozon'}}.get(case,{})
    actor,account=seed(client,**kw)
    with Session() as db:
        if case=='publication':db.add(Publication(id='pub',review_id='r',action_id='old',status='retryable'))
        if case in ('action','manifest'):db.add(Action(id='act',kind='publish' if case=='action' else 'wb_publish_manifest',payload={'items':[{'review_id':'r','draft_id':'dr'}]},status='cancelled'))
        if case=='trial':
            from app.pending_canary import MARKER
            d=db.get(Draft,'dr');d.quality={**d.quality,MARKER:{}}
        db.commit()
    before=draft_state();jid=batch(actor,account)
    assert tick(jid)=='held';assert mock_models[0].await_count==mock_models[1].await_count==0
    assert draft_state()==before
    with Session() as db:assert triage.current_proposal(db,jid,'r') is None


def test_lease_contention_does_not_count_or_duplicate(client,mock_models):
    actor,account=seed(client);jid=batch(actor,account)
    with Session() as db:db.add(GenerationClaim(review_id='r',token='other',expires_at=time.time()+60));db.commit()
    assert tick(jid)=='busy';assert row(jid)==('queued',{})
    with Session() as db:db.delete(db.get(GenerationClaim,'r'));db.commit()
    assert tick(jid)=='pending';assert tick(jid)=='verified_proposal'
    assert mock_models[0].await_count==1


def test_missing_exact_instruction_and_rejected_proposal_hold(client,mock_models,monkeypatch):
    actor,account=seed(client,message='Результат очистки слабый');jid=batch(actor,account)
    assert tick(jid)=='held';assert row(jid)[1]['reason']=='no_verified_replacement'
    assert mock_models[0].await_count==0


def test_generic_writer_and_full_primary_supervisor_use_only_mocked_local_ollama_transport(client,monkeypatch):
    import json
    from app.model_router import ModelRouter
    from app import model_router,security,services,scheduled_publication,learned_reply_templates,library_workspace
    from app.integrations import ollama
    bad='Здравствуйте! Благодарим за высокую оценку. Рады, что товар Вам понравился!'
    answer='Здравствуйте! Спасибо за отзыв. Приносим извинения за протечку средства. Если повреждение обнаружено до получения заказа в ПВЗ, Вы можете отказаться от его получения.'
    actor,account=seed(client,message='Товар протёк',answer=bad)
    with Session() as db:
        db.get(Product,'pr').name='Очиститель';db.commit()
    before=draft_state(); jid=batch(actor,account)
    original_choose=ModelRouter.choose
    monkeypatch.setattr(ModelRouter,'supervisor_available',staticmethod(lambda:True))
    monkeypatch.setattr(ModelRouter,'choose',lambda self,task='STANDARD': {'model':'independent:mock','options':{'num_ctx':4096,'num_predict':256,'temperature':0}} if task=='REPLY_SUPERVISOR' else original_choose(self,task))
    forbidden=Mock(side_effect=AssertionError('global DB or non-local boundary used'))
    monkeypatch.setattr(model_router,'Session',forbidden);monkeypatch.setattr(security,'Session',forbidden)
    for mod,name in [(services,'provider_for'),(services,'confirm_action'),(scheduled_publication,'handoff_verified_draft'),
                     (learned_reply_templates,'remember_template'),(library_workspace,'suggest_case_rule')]:monkeypatch.setattr(mod,name,forbidden)
    calls=[]
    async def transport(provider,operation,*,body,**opts):
        assert (provider,operation)==('ollama','chat')
        fields=set(body['format']['properties'])
        calls.append(fields)
        content={'variants':[answer]} if fields=={'variants'} else {'issues':[]} if fields=={'issues'} else {'compliant':True,'violations':[],'revised_answer':''}
        return {'model':body['model'],'done':True,'done_reason':'stop','message':{'content':json.dumps(content)}}
    monkeypatch.setattr(security.guard,'request',transport)
    assert tick(jid)=='pending'
    assert row(jid)[1]['proposal_source']=='local_model_candidate'
    assert calls==[{'variants'}]
    result=tick(jid)
    assert result=='verified_proposal',(row(jid)[1].get('reason'),calls,row(jid)[1].get('primary_proof'))
    assert calls==[{'variants'},{'compliant','violations','revised_answer'},{'issues'}]
    with Session() as db:assert triage.current_proposal(db,jid,'r')['proposed_revision']==2
    forbidden.assert_not_called(); assert draft_state()==before


def test_legacy_proof_without_groups_not_reused_and_timestamp_not_restamped(client,mock_models):
    from app.owner_reply_policy import fingerprint
    from app.rule_execution import verification_key
    from app.review_context import context_proof
    from app.db import now
    actor,account=seed(client,message='Качество не устроило')
    with Session() as db:
        r,d=triage._get_pair(db,'r');p,rules,facts,_=triage.context(db,r,d);d.text=triage._special(r,p,rules,facts)[1];d.original=d.text
        old={'checked':True,'passed':True,'fingerprint':fingerprint(rules),'input_key':verification_key(d.text,r,p,rules,facts),
            'checked_at':now(),'review_context_proof':context_proof(r,d.text),'issues':[],'violations':[]}
        assert not triage.proof_current(r,p,rules,facts,d.text,old)
        d.quality={'passed':True,'owner_rules':old};db.commit()
    jid=batch(actor,account);assert tick(jid)=='verified_original';assert mock_models[0].await_count==1
    _,state=row(jid);assert state['primary_proof']['checked_at']==state['proposal_quality']['owner_rules']['checked_at']


def test_revoked_owner_or_deleted_audit_during_model_never_seals(client,mock_models,monkeypatch):
    actor,account=seed(client);jid=batch(actor,account);assert tick(jid)=='pending'
    original=mock_models[0].side_effect
    async def revoke(*args):
        proof=await original(*args)
        with Session() as db:
            db.get(User,actor).enabled=False;db.commit()
        return proof
    monkeypatch.setattr(triage,'primary',revoke)
    assert tick(jid)=='stale'
    with Session() as db:assert triage.current_proposal(db,jid,'r') is None
    assert tick(jid)=='inactive'


def test_concurrent_sqlite_batch_creation_is_singleton(client):
    from concurrent.futures import ThreadPoolExecutor
    actor,account=seed(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=[f.result() for f in [pool.submit(batch,actor,account),pool.submit(batch,actor,account)]]
    assert a==b
    with Session() as db:
        assert len(list(db.scalars(select(Job).where(Job.kind==triage.KIND))))==1
        assert len(list(db.scalars(select(ReviewLibraryAuditRow).where(ReviewLibraryAuditRow.job_id==a))))==1


@pytest.mark.parametrize('message,scenario',[
    ('Качество не устроило.','quality'),('Качества не устроило','quality'),
    ('Результат очистки слабый','cleaning'),('Не очищает поверхность','cleaning'),
    ('Не чистит загрязнения','cleaning'),('Не очищает поверхность, но упаковка хорошая',''),
    ('Думал, что не очищает, но оказалось иначе',''),('Проблему решили, теперь качество устраивает',''),
    ('Плохое качество, товар сломан',''),('Низкое качество упаковки',''),
])
def test_standalone_intent_patterns_are_conservative_synthetic_examples(client,message,scenario):
    actor,account=seed(client,message=message)
    with Session() as db:
        r,d=triage._get_pair(db,'r');p,rules,facts,_=triage.context(db,r,d)
        assert triage._special(r,p,rules,facts)[0]==scenario
