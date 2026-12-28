"""Synthetic regression for the observed terse quality complaint. No real egress."""
import asyncio
from types import SimpleNamespace
import pytest
from sqlalchemy import select
from app import db,services,safety,review_freeform,live_canary as gate,pending_canary as pending
from app.reply_policy import analyze_customer_message,semantic_reply_issues,has_redundant_clarification
from app.quality_review_concern import generic_quality_observation, scoped_review
from app.owner_reply_policy import apply_local_preferences,local_issues
from app.generation_control import batch_context
from app.review_sections import review_sections
from app.draft_audit import recheck_step
from test_pending_canary import scenario,OWNER,STORE,RID,MODEL
import test_pending_canary as synthetic

BUYER='Качество минус'
BAD='Здравствуйте! Спасибо за отзыв. Нам жаль, что качество не устраивает. Пожалуйста, сверьте заказ и убедитесь в комплектности. С уважением ГК Юником.'
GOOD='Здравствуйте! Спасибо за отзыв. Нам жаль, что качество салфетки Вас не устроило. Уточните, пожалуйста, что именно Вам не понравилось?\n\nС уважением ГК Юником.'
PRODUCT=SimpleNamespace(id='synthetic-quality-product',name='Автомобильная салфетка из микрофибры для полировки',category='Салфетки',brand='KANGAROO',facts=[],part_number='synthetic')
SIGNATURE_RULE='Подпись: «С уважением ГК Юником.»'
RULES=['Не переспрашивать уже описанную проблему.', SIGNATURE_RULE]

def review(text=BUYER,rating=3,**fields):
    return SimpleNamespace(**{'text':text,'rating':rating,'marketplace':'wb','sections':{},'risk':'NORMAL','manual':False,'safety_critical':False,'product_id':PRODUCT.id,**fields})

@pytest.mark.parametrize('text',['Качество минус','Качество — минус.','качество: минус!','Качество плохое','Качеством недовольна','Качество не устраивает','Качество так себе'])
def test_exact_quality_shorthand_recognized(text):
    assert generic_quality_observation(text)
    assert analyze_customer_message(text,3)['complaints']==['QUALITY_ISSUE']
    assert safety.review_intent(text)=='QUALITY_ISSUE'
    assert safety.rule_reply(review(text),PRODUCT)==None

@pytest.mark.parametrize('text',['Качество хорошее','Минусов нет','Качество не минус','Качество — плюс','Качество минус?','Раньше качество минус, теперь отлично','Думал, качество минус, но понравилось','Пишут: «Качество минус»','Качество минус, проблему решили','Если качество минус, верну товар'])
def test_no_vague_route_for_praise_negation_history_resolved_or_question(text):
    assert not generic_quality_observation(text)
    assert not scoped_review(review(text,5))
    assert 'QUALITY_ISSUE' not in analyze_customer_message(text,5)['complaints']
    assert 'vague_quality_clarification' not in review_freeform.writing_facets(review(text,5),PRODUCT,[],{})

@pytest.mark.parametrize('text',['Достоинства: удобно, качество минус','Качество минус, не хватает одной детали','Качество минус. Упаковка помята.'])
def test_mixed_and_receipt_complaints_keep_all_reported_topics(text):
    r=review(text,4)
    assert not scoped_review(r)
    topics=set(analyze_customer_message(text,4)['complaints'])
    assert 'QUALITY_ISSUE' in topics
    if 'детали' in text: assert 'MISSING_PARTS' in topics
    if 'Упаковка' in text: assert 'PACKAGING_ISSUE' in topics
    assert 'vague_quality_clarification' not in review_freeform.writing_facets(r,PRODUCT,[],{})

def test_bad_exact_reply_rejected_good_direct_clarification_passes_current_quality():
    r=review()
    bad=services.assess_reply(r,PRODUCT,BAD,[])
    assert bad['intent']=='QUALITY_ISSUE' and not bad['passed'] and bad['score']<=70
    assert any('комплектности' in x for x in semantic_reply_issues(r,PRODUCT,BAD))
    assert services.assess_reply(r,PRODUCT,GOOD,[])['passed']
    assert services.assess_reply(r,PRODUCT,GOOD.replace('Уточните, пожалуйста, что','Что'),[])['passed']
    assert not has_redundant_clarification(GOOD,BUYER)
    assert not local_issues(GOOD,RULES,r)
    assert local_issues(GOOD,[],r)
    assert local_issues(GOOD.replace('ГК Юником','Позвоните Нам'),RULES,r)
    assert 'что именно Вам не понравилось' in apply_local_preferences(GOOD,r,RULES)[0]
    assert safety.rule_reply(r,PRODUCT) is None
    assert services.assess_reply(r,PRODUCT,safety.safe_fallback_reply(r,PRODUCT),[])['passed']
    assert review_freeform.writing_facets(r,PRODUCT,[],{'existing':1})['existing']==1
    assert 'без' in review_freeform.writing_facets(r,PRODUCT,[],{})['vague_quality_clarification']

@pytest.mark.parametrize('bad',[GOOD.replace('Уточните, пожалуйста,','Напишите нам в чат продавца и уточните,'),GOOD.replace('Уточните, пожалуйста,','Сообщите продавцу,'),GOOD.replace('Уточните, пожалуйста,','Обратитесь в поддержку и уточните,'),GOOD.replace('Уточните, пожалуйста,','Не уточняйте,'),GOOD.replace('Уточните, пожалуйста, что именно Вам не понравилось?','Желаем приятных покупок!'),GOOD.replace('качество салфетки Вас не устроило','салфетка оставляет царапины и разводы'),GOOD.replace('Уточните, пожалуйста,','У Вас дефект. Уточните, пожалуйста,')])
def test_contact_redirection_fabrication_or_no_question_fail(bad):
    assert not services.assess_reply(review(),PRODUCT,bad,[])['passed']


@pytest.mark.parametrize('extra',['Пишите нам.','Купите другую салфетку.','Салфетка действительно плохо впитывает.','Товар высокого качества.','Это нормально.','Вы сами виноваты.','Мы обязательно разберемся.','Простирайте салфетку перед использованием.','Позвоните нам.','Отправьте нам сообщение.','Ждём вашего письма.','Можете задать вопрос нам.','Возможно, причиной стала недостаточная прочность материала.','Мы знаем, что причина в сырье.','Не нужно уточнять детали.'])
def test_extra_unsupported_clause_cannot_hide_behind_good_direct_question(extra):
    bad=GOOD.replace('\n\nС уважением', ' '+extra+'\n\nС уважением')
    assert not services.assess_reply(review(),PRODUCT,bad,[])['passed']

@pytest.mark.parametrize('values',[{'risk':'HIGH'},{'manual':True},{'safety_critical':True},{'marketplace':'wb_question'},{'sections':{'supplement':'Салфетка оставляет царапины'}},{'sections':{'_context_pending':True}}])
def test_no_generic_scope_for_protected_or_extra_context(values):
    assert not scoped_review(review(**values))


def test_quality_ack_does_not_invent_manufacture_or_wrong_product():
    r=review();other=SimpleNamespace(id=PRODUCT.id,name='Масляный фильтр',category='Фильтры',brand='SYNTHETIC',facts=[])
    assert not services.assess_reply(r,PRODUCT,GOOD.replace('качество салфетки','качество салфетки из Китая'),[])['passed']
    assert not services.assess_reply(r,other,GOOD,[])['passed']
    assert services.assess_reply(r,other,GOOD.replace('качество салфетки','качество товара'),[])['passed']


def test_no_reask_exception_does_not_remove_existing_rule_for_specific_complaint():
    specific=review('Товар поврежден, в комплекте не хватает детали.')
    assert has_redundant_clarification(GOOD,specific.text)
    assert 'что именно Вам не понравилось' not in apply_local_preferences(GOOD,specific,RULES)[0]

@pytest.mark.parametrize('candidate,title,expected_marker',[(BAD,PRODUCT.name,False),(GOOD.replace('\n\n','\n'),PRODUCT.name,True),
    (' '.join(GOOD.replace('\n\nС уважением',' Пишите нам.\n\nС уважением').split()),PRODUCT.name,False),
    (' '.join(GOOD.replace('\n\nС уважением',' Возможно, причиной стала недостаточная прочность материала.\n\nС уважением').split()),PRODUCT.name,False),
    (' '.join(GOOD.replace('\n\nС уважением',' Позвоните нам.\n\nС уважением').split()),PRODUCT.name,False),
    (' '.join(GOOD.replace('\n\nС уважением',' Ждём вашего письма.\n\nС уважением').split()),PRODUCT.name,False),
    (' '.join(GOOD.replace('\n\nС уважением',' Можете задать вопрос нам.\n\nС уважением').split()),PRODUCT.name,False),
    (' '.join(GOOD.replace('\n\nС уважением',' Мы знаем, что причина в сырье.\n\nС уважением').split()),PRODUCT.name,False),
    (' '.join(GOOD.replace('\n\nС уважением',' Не нужно уточнять детали.\n\nС уважением').split()),PRODUCT.name,False),
    (GOOD.replace('\n\n','\n'),'Держатель для салфетки',False),
    (GOOD.replace('\n\n','\n'),'Пропитка для салфетки',False),
    (GOOD.replace('качество салфетки','качество товара').replace('\n\n','\n'),'Держатель для салфетки',True)])
def test_owner_prepare_api_and_worker_reject_bad_model_but_keep_good_exact_first_candidate(client,scenario,monkeypatch,candidate,title,expected_marker):
    from app import main
    cfg,calls=scenario
    monkeypatch.setattr(synthetic,'ANSWER',candidate)
    async def no_background():return None
    monkeypatch.setattr(main,'run_job_queue',no_background)
    with db.Session() as s:
        owner=s.scalar(select(db.User).where(db.User.role=='owner',db.User.id!=OWNER));assert owner
        actor=owner.id;db.set_setting(s,'active_store:'+actor,STORE)
        r=s.get(db.Review,RID);r.rating=3;r.text=BUYER;r.sections=review_sections({'text':BUYER,'pros':'','cons':''},'wb')
        p=s.get(db.Product,r.product_id);p.name=title;p.category=PRODUCT.category;p.brand=PRODUCT.brand
        s.add(db.Memory(id='synthetic-quality-signature',kind='REVIEW_RULE',scope='global',enabled=True,text=SIGNATURE_RULE))
        s.commit()
    preview=client.get('/settings/live-canary/preview');assert preview.status_code==200,preview.text
    assert preview.json()['state']=='prepare_candidate'
    prepared=client.post('/settings/live-canary/prepare',json=preview.json()['prepare'])
    assert prepared.status_code==200,prepared.text
    with db.Session() as s:
        claim=pending.state(s)['claim'];job=s.get(db.Job,claim['job_id']);job.status='running';s.commit()
        token=batch_context.set({'job_id':job.id,'requested_by':actor,'interactive':True})
        try:asyncio.run(services.generate_draft(s,RID))
        finally:batch_context.reset(token)
        r=s.get(db.Review,RID);d=s.scalar(select(db.Draft).where(db.Draft.review_id==RID))
        assert d and bool(pending.origin(s,d,r,cfg))==expected_marker,(d.text,d.model,d.quality.get('timing'),d.quality.get('owner_rules'))
        assert bool(d.quality.get(pending.MARKER))==expected_marker
        assert bool(pending.state(s).get('receipt'))==expected_marker
        assert gate.SOURCE not in d.quality and s.query(db.Action).count()==0 and s.query(db.Publication).count()==0
        assert d.text!=BAD
        if not expected_marker:assert d.text!=candidate
        if expected_marker:
            assert d.model==MODEL and d.text==candidate and d.original==candidate and d.revision==1
            total=d.quality[pending.MARKER]['groups'];jid=s.scalar(select(db.Job.id).where(db.Job.kind=='draft_recheck'));assert jid
        else:
            assert not pending.final_origin(s,d,r,cfg)
    assert calls.count('candidate')>0
    status=client.get('/settings/live-canary/preview').json()['state']
    if expected_marker:
        assert status=='pending_review'
        for i in range(total):asyncio.run(recheck_step(jid))
        assert client.get('/settings/live-canary/preview').json()['state']=='prepared_review'
    else:
        assert status=='preparation_failed'
    # Stay entirely in TEST/REAL0. No arm/confirm or external provider calls.
    with db.Session() as s:
        assert s.query(db.Publication).count()==0 and s.query(db.Action).count()==0


def test_stale_exact_library_and_manual_publish_revalidate_under_current_guard():
    from app.learned_reply_templates import context_key,load_template,remember_template
    from app.verified_reply_library import remember
    from app.review_context import context_proof
    from app.owner_reply_policy import fingerprint
    from app.reply_text_integrity import reusable_context_issues
    bad=' '.join(GOOD.replace('\n\nС уважением',' Пишите нам.\n\nС уважением').split())
    good=' '.join(GOOD.split()).removesuffix(' С уважением ГК Юником.')
    with db.Session() as s:
        p=db.Product(id='quality-product',name=PRODUCT.name,brand=PRODUCT.brand,category=PRODUCT.category)
        s.add(p);s.flush();r=db.Review(id='quality-review',wb_review_id='synthetic-quality-review',product_id=p.id,
            marketplace='wb',text=BUYER,rating=3,status='draft_ready',risk='NORMAL',manual=False,safety_critical=False)
        s.add(r);s.flush();db.set_setting(s,'test_mode',True);db.set_setting(s,'safe_mode',False)
        def old_verdict(answer):return {'checked':True,'passed':True,'issues':[],'violations':[],
                'fingerprint':fingerprint([]),'review_context_proof':context_proof(r,answer)}
        def old_quality(answer):return {'passed':True,'owner_rules':old_verdict(answer),'text_issues':[]}
        verdict=old_verdict(bad)
        remember(s,context_key(r,p,[],[]),'exact',bad,verdict,source=r.id,marketplace='wb')
        d=db.Draft(id='quality-draft',review_id=r.id,text=bad,original=bad,quality=old_quality(bad));s.add(d);s.commit()
        assert reusable_context_issues(r,bad) and local_issues(bad,[],r)
        assert not remember_template(s,r,p,[],[],d)
        assert load_template(s,r,p,[],[],lambda _: {'passed':True}) is None
        with pytest.raises(ValueError):services.propose_publish(s,[r.id])
        s.rollback()
        # An action prepared under a historical positive verdict still fails
        # at the actual confirmation route even if that verdict claimed pass.
        action=db.Action(id='stale-quality-action',kind='publish',payload={'items':[{'review_id':r.id,'draft_id':d.id,
            'revision':1,'text':bad,'rating':3,'manual':False,'kind':'review'}],'excluded':[],'test_mode':True})
        s.add(action);s.commit()
        with pytest.raises(ValueError):asyncio.run(services.confirm_action(s,action.id))
        s.rollback();assert s.query(db.Publication).count()==0
        # Correct direct clarification can be reused only in the same context
        # with current rules. A new signature rule cannot inherit old proof.
        d.text=d.original=good;d.quality=old_quality(good);r.status='draft_ready';s.commit()
        assert remember_template(s,r,p,[],[],d)
        assert load_template(s,r,p,[],[],lambda value: services.assess_reply(r,p,value,[]))[0]==good
        prepared=services.propose_publish(s,[r.id]);aid=prepared['id']
        s.add(db.Memory(id='synthetic-new-rule',kind='REVIEW_RULE',scope='global',enabled=True,text='Подпись: «С уважением, Магазин НОВЫЙ.»'))
        s.commit()
        rules=services.matching_owner_rules(s,p);assert rules
        assert load_template(s,r,p,rules,[],lambda _: {'passed':True}) is None
        with pytest.raises(ValueError):asyncio.run(services.confirm_action(s,aid))
        s.rollback();assert s.query(db.Publication).count()==0


@pytest.mark.parametrize('title',['Держатель для салфетки','Пропитка для салфетки','Набор: автомобильная салфетка из микрофибры для полировки и держатель','Средство для автомобильной салфетки из микрофибры для полировки','Салфетка для полировки'])
def test_exact_observed_product_title_not_token_or_related_product(title):
    p=SimpleNamespace(**{**vars(PRODUCT),'name':title})
    assert not services.assess_reply(review(),p,GOOD,[])['passed']
    assert services.assess_reply(review(),p,GOOD.replace('качество салфетки','качество товара'),[])['passed']
    assert not services.assess_reply(review(product_id='other-id'),PRODUCT,GOOD,[])['passed']
    assert not services.assess_reply(review(marketplace='ozon'),PRODUCT,GOOD,[])['passed']


def test_legacy_context_proof_invalidated_only_for_vague_quality_and_current_shape():
    import hashlib,json
    from app.review_context import CONTEXT_RULE,buyer_message,context_proof,context_current
    def legacy(r,a):
        value=[CONTEXT_RULE,r.marketplace,r.rating,buyer_message(r),r.sections,a]
        return {'checked':True,'passed':True,'review_context_proof':hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()}
    r=review();good=GOOD;bad=GOOD.replace('\n\nС уважением',' Пишите нам.\n\nС уважением')
    assert not context_current(r,bad,legacy(r,bad))
    assert not context_current(r,good,legacy(r,good))
    assert not context_current(r,bad,{'checked':True,'passed':True,'review_context_proof':context_proof(r,bad)})
    proof={'checked':True,'passed':True,'review_context_proof':context_proof(r,good)}
    assert context_current(r,good,proof,product=PRODUCT)
    accessory=SimpleNamespace(**{**vars(PRODUCT),'name':'Держатель для салфетки'})
    assert not context_current(r,good,proof,product=accessory)
    generic=good.replace('качество салфетки','качество товара')
    assert context_current(r,generic,{'checked':True,'passed':True,'review_context_proof':context_proof(r,generic)},product=accessory)
    other=review('Всё отлично',5);a='Здравствуйте! Спасибо за отзыв!'
    assert context_proof(other,a)==legacy(other,a)['review_context_proof']
    assert context_current(other,a,legacy(other,a))

# Exact pre-existing owner-reviewed cleaner example: preserve its verified
# application guidance, but never borrow instructions for another item/store.
CLEANER_FACT={'text':'Способ применения: Нанесите средство на загрязнение. Через 30 секунд протрите влажной тканью.','source':'Карточка товара','verification_status':'VERIFIED'}
CLEANER=SimpleNamespace(id='synthetic-cleaner',name='Очиститель универсальный Profoam 2000, сменный блок',category='Бытовая химия',brand='KANGAROO',facts=[CLEANER_FACT],part_number='synthetic-2000',marketplace='wb')

def cleaner_review(text='Плохое качество',**values):
    return review(text,1,product_id=CLEANER.id,wb_account_id='synthetic-store',**values)


def test_legacy_owner_cleaner_guidance_precedes_direct_question_with_current_evidence():
    from app.quality_review_concern import current_guidance
    from app.review_context import context_current,context_proof
    r=cleaner_review();facts=[CLEANER_FACT]
    candidates=current_guidance(r,CLEANER,facts)
    assert candidates and '30 секунд' in candidates[0] and 'тканью' in candidates[0]
    assert safety.rule_reply(r,CLEANER,facts=facts)==candidates[0]
    assert safety.safe_fallback_reply(r,CLEANER,facts=facts)==candidates[0]
    assert services.assess_reply(r,CLEANER,candidates[0],facts)['passed']
    generic=GOOD.replace('качество салфетки','качество товара')
    assert not services.assess_reply(r,CLEANER,generic,facts)['passed']
    proof={'checked':True,'passed':True,'review_context_proof':context_proof(r,candidates[0])}
    assert context_current(r,candidates[0],proof,product=CLEANER,facts=facts)
    changed=[{**CLEANER_FACT,'text':CLEANER_FACT['text'].replace('30 секунд','45 секунд')}]
    assert not context_current(r,candidates[0],proof,product=CLEANER,facts=changed)
    assert not services.assess_reply(r,CLEANER,candidates[0],changed)['passed']
    new=current_guidance(r,CLEANER,changed)[0]
    assert '45 секунд' in new and '30 секунд' not in new and services.assess_reply(r,CLEANER,new,changed)['passed']
    assert not services.assess_reply(r,CLEANER,candidates[0]+' Позвоните нам.',facts)['passed']
    assert not services.assess_reply(r,CLEANER,candidates[0].replace('30 секунд','90 секунд'),facts)['passed']

@pytest.mark.parametrize('bad_facts',[[],[{**CLEANER_FACT,'verification_status':'WEB_UNVERIFIED'}],
    [{**CLEANER_FACT,'product_id':'different-item'}],[{**CLEANER_FACT,'shared_from_product':'different-item'}],
    [{**CLEANER_FACT,'store_id':'different-store'}],[{**CLEANER_FACT,'wb_account_id':'different-store'}],
    [{**CLEANER_FACT,'marketplace':'ozon'}],[{**CLEANER_FACT,'manufacturer_article':'OTHER'}],
    [{**CLEANER_FACT,'applicability_scope':'brand_category'}],[{**CLEANER_FACT,'source':'https://unverified.invalid/page'}]])
def test_absent_stale_wrong_item_or_wrong_store_instruction_does_not_authorize_legacy_remedy(bad_facts):
    from app.quality_review_concern import current_guidance
    r=cleaner_review();old=current_guidance(r,CLEANER,[CLEANER_FACT])[0]
    assert current_guidance(r,CLEANER,bad_facts)==[]
    assert safety.rule_reply(r,CLEANER,facts=bad_facts) is None
    direct=safety.safe_fallback_reply(r,CLEANER,facts=bad_facts)
    assert 'что именно' in direct and '30 секунд' not in direct
    assert not services.assess_reply(r,CLEANER,old,bad_facts)['passed']
    assert services.assess_reply(r,CLEANER,direct,bad_facts)['passed']

@pytest.mark.parametrize('name',['Держатель для очистителя','Салфетка для очистителя','Набор: очиститель Profoam 2000 и салфетка','Очиститель Profoam 2000, комплект держатель'])
def test_verified_instruction_for_accessory_or_set_does_not_select_cleaner_recipe(name):
    from app.quality_review_concern import current_guidance
    r=cleaner_review();p=SimpleNamespace(**{**vars(CLEANER),'name':name})
    assert current_guidance(r,p,[CLEANER_FACT])==[]
    assert safety.rule_reply(r,p,facts=[CLEANER_FACT]) is None


def test_manufacturer_fact_requires_existing_trusted_domain_and_exact_product():
    from app.quality_review_concern import current_guidance
    f={**CLEANER_FACT,'kind':'instruction','source_type':'manufacturer','source':'https://manufacturer.invalid/recipe','manufacturer_article':'synthetic-2000'}
    with db.Session() as s:
        p=db.Product(id=CLEANER.id,name=CLEANER.name,brand=CLEANER.brand,category=CLEANER.category,part_number=CLEANER.part_number,facts=[f]);s.add(p);s.flush()
        r=db.Review(id='synthetic-cleaner-review',wb_review_id='synthetic-remote',product_id=p.id,text='Плохое качество',rating=1,marketplace='wb',risk='NORMAL');s.add(r);s.commit()
        assert services.review_verified_facts(s,r,p)==[]
        assert current_guidance(r,p,services.review_verified_facts(s,r,p))==[]
        db.set_setting(s,'official_domain:'+p.id,'manufacturer.invalid');s.commit()
        trusted=services.review_verified_facts(s,r,p)
        candidates=current_guidance(r,p,trusted);assert candidates and '30 секунд' in candidates[0]
        # Pure product-only guard cannot infer authorization of an arbitrary URL.
        assert current_guidance(r,p)==[]
        assert services.assess_reply(r,p,candidates[0],trusted)['passed']
        db.set_setting(s,'official_domain:'+p.id,'other.invalid');s.commit()
        assert not services.assess_reply(r,p,candidates[0],services.review_verified_facts(s,r,p))['passed']


def test_owner_prepare_existing_cleaner_rule_never_promoted_to_raw_model_origin(client,scenario,monkeypatch):
    from app import main
    cfg,calls=scenario
    async def no_background():return None
    monkeypatch.setattr(main,'run_job_queue',no_background)
    with db.Session() as s:
        owner=s.scalar(select(db.User).where(db.User.role=='owner',db.User.id!=OWNER));actor=owner.id
        db.set_setting(s,'active_store:'+actor,STORE)
        r=s.get(db.Review,RID);r.rating=1;r.text='Плохое качество';r.sections=review_sections({'text':r.text,'pros':'','cons':''},'wb')
        p=s.get(db.Product,r.product_id);p.name=CLEANER.name;p.category=CLEANER.category;p.brand=CLEANER.brand;p.facts=[CLEANER_FACT]
        s.commit()
    preview=client.get('/settings/live-canary/preview');assert preview.status_code==200 and preview.json()['state']=='prepare_candidate'
    assert client.post('/settings/live-canary/prepare',json=preview.json()['prepare']).status_code==200
    with db.Session() as s:
        claim=pending.state(s)['claim'];job=s.get(db.Job,claim['job_id']);job.status='running';s.commit()
        token=batch_context.set({'job_id':job.id,'requested_by':actor,'interactive':True})
        try:asyncio.run(services.generate_draft(s,RID))
        finally:batch_context.reset(token)
        r=s.get(db.Review,RID);d=s.scalar(select(db.Draft).where(db.Draft.review_id==RID))
        assert '30 секунд' in d.text and 'тканью' in d.text and d.quality['timing']['route']=='rules'
        assert not pending.origin(s,d,r,cfg) and pending.MARKER not in d.quality and gate.SOURCE not in d.quality
        assert s.query(db.Action).count()==0 and s.query(db.Publication).count()==0
    assert calls.count('candidate')==0
    assert client.get('/settings/live-canary/preview').json()['state']=='preparation_failed'
