"""Independent synthetic applicability audit. Expected rejection assertions expose gaps."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from app import services
from app.db import Session,Product,Review
from app.safety import classify
from app.template_suitability import matches_review_tone
from app.learned_reply_templates import (edited_candidate,context_key,shared_review_key,
    shared_candidate,similar_candidate,same_answer)
from app.verified_reply_library import create_template,COMPLAINT_CATEGORY,remember_shared,remember
from app.equivalent_reviews import review_group
from app.complaint_templates import warranty_cases

@pytest.fixture(autouse=True)
def no_egress(monkeypatch):
    async def forbidden(*args,**kwargs):pytest.fail('synthetic matching audit must not call any provider')
    monkeypatch.setattr('app.integrations.guard.request',forbidden)

def product(id='p',**kw):
    return Product(id=id,**{'name':'Синтетический органайзер','brand':'TEST','category':'Тест','part_number':'T1','facts':[],**kw})
def review(p,text,rating=2,market='wb',id='r',**kw):
    return Review(id=id,wb_review_id=id,wb_account_id='synthetic-store',product_id=p.id,marketplace=market,text=text,rating=rating,sections={},**{**classify(text,p.category),**kw})
def actual_assess(r,p,facts=None):
    return lambda v:services.assess_reply(r,p,v,p.facts if facts is None else facts)
def candidate(db,r,p,previous=''):
    return edited_candidate(db,r,p,[],p.facts or [],actual_assess(r,p),previous=previous)

@pytest.mark.parametrize('rating',[1,2,3,4,5])
@pytest.mark.parametrize('text',['','Хороший товар.','Всё отлично, но коробка помята.'])
def test_positive_only_tone_gate(rating,text):
    p=product()
    r=review(p,text,rating)
    answer='Здравствуйте! Спасибо за высокую оценку! Пользуйтесь с удовольствием!'
    assert matches_review_tone(r,answer) is (rating>=4 and 'но' not in text)

@pytest.mark.parametrize('market',['wb','ozon','yandex'])
def test_manual_complaint_target_brand_and_duplicate_controls(market):
    with Session() as db:
        p=product();other=product('other',brand='OTHER')
        db.add_all([p,other]);db.commit()
        a='Здравствуйте! Спасибо за отзыв. Нам жаль, что крепления не оказалось в комплекте. При получении товара в ПВЗ можно отказаться от него.'
        create_template(db,a,'TEST',COMPLAINT_CATEGORY,'Не хватает крепления');db.commit()
        r=review(p,'Не хватает крепления.',2,market)
        assert candidate(db,r,p)==a
        assert candidate(db,r,p,previous=a.upper()) is None
        assert candidate(db,review(other,r.text,2,market),other) is None
        assert candidate(db,review(p,'Крепления хватает.',2,market),p) is None
        assert candidate(db,review(p,'Не хватает крепления, коробка помята.',2,market),p) is None
        assert candidate(db,review(p,'',2,market),p) is None

@pytest.mark.parametrize('rating',[4,5])
def test_negative_empty_rating_template_never_apologizes_on_positive_empty_rating(rating):
    with Session() as db:
        p=product();db.add(p);db.commit()
        a='Здравствуйте! Спасибо за отзыв. Приносим извинения, что товар не оправдал Ваших ожиданий.'
        create_template(db,a,'TEST','Оценка без текста');db.commit()
        assert candidate(db,review(p,'',1),p)==a
        assert candidate(db,review(p,'',rating),p) is None

@pytest.mark.parametrize('text',[
 'Не скажу, что не хватает крепления.',
 'Не хватает крепления, можно купить отдельно?',
 'Не хватает крепления. Потом нашёл.',
])
def test_manual_complaint_not_selected_for_denied_question_or_resolved_context(text):
    with Session() as db:
        p=product();db.add(p);db.commit()
        a='Здравствуйте! Спасибо за отзыв. Нам жаль, что крепления не оказалось в комплекте. При получении товара в ПВЗ можно отказаться от него.'
        create_template(db,a,'TEST',COMPLAINT_CATEGORY,'Не хватает крепления');db.commit()
        r=review(p,text)
        assert candidate(db,r,p) is None

def test_manual_product_material_assertion_not_transferred_to_wrong_sku():
    with Session() as db:
        source=product('source',facts=[{'text':'Корпус изготовлен из алюминия.','verification_status':'VERIFIED'}])
        target=product('other',part_number='T2',facts=[{'text':'Корпус изготовлен из пластика.','verification_status':'VERIFIED'}])
        db.add_all([source,target]);db.commit()
        a='Здравствуйте! Спасибо за отзыв. Нам жаль, что корпус оказался неудобным. Корпус изготовлен из алюминия. Если необходима помощь, напишите продавцу в чат.'
        create_template(db,a,'TEST','Негативный отзыв','Корпус неудобный');db.commit()
        assert candidate(db,review(source,'Корпус неудобный.'),source)==a
        assert candidate(db,review(target,'Корпус неудобный.'),target) is None

def test_exact_context_key_binds_all_material_inputs():
    p=product();r=review(p,'Не пахнет.',3)
    key=context_key(r,p,['Правило'],[{'text':'Факт'}])
    for change in ({'rating':2},{'marketplace':'ozon'},{'wb_account_id':'another-store'},{'text':'Не пахнет, но протекло.'},
                   {'sections':{'supplement':'Флакон протёк.'}},{'sections':{'_context_pending':True}},{'manual':True},{'risk':'HIGH'}):
        changed=SimpleNamespace(**{**{k:getattr(r,k,None) for k in ('id','wb_account_id','marketplace','rating','risk','manual','safety_critical','topics','text','sections','buyer_name','customer_name','buyer_name_hidden')},**change})
        assert context_key(changed,p,['Правило'],[{'text':'Факт'}])!=key
    for new_product in (product('other'),product(part_number='T2'),product(brand='OTHER'),product(category='OTHER'),product(facts=[{'text':'changed'}])):
        assert context_key(r,new_product,['Правило'],[{'text':'Факт'}])!=key
    assert context_key(r,p,['Другое правило'],[{'text':'Факт'}])!=key
    assert context_key(r,p,['Правило'],[{'text':'Другой факт'}])!=key

@pytest.mark.parametrize('text,expected',[('Не пахнет.','no_scent'),('Нет запаха!','no_scent'),('Запах слабый','weak_scent'),('Не помогло','no_result'),
 ('Не пахнет, но протекает',None),('Не, пахнет',None),('Нет запаха?',None),('Запах исчез за неделю',None),('Нет запаха на морозе',None)])
def test_equivalence_whole_message_only(text,expected):
    p=product();r=review(p,text,3)
    assert review_group(r)==expected
    if expected:
        r.sections={'supplement':'Позже возникла другая проблема.'}
        assert review_group(r) is None

@pytest.mark.parametrize('text,expected',[('Гарантийного талона в коробке нет.',{'missing'}),('Гарантийный талон не заполнен.',{'blank'}),
 ('Если гарантийный талон не заполнен, куда обратиться?',set()),('У аккумулятора нет мощности, а гарантийный талон заполнен.',set())])
def test_warranty_exact_scenario_and_accessory_scope(text,expected):
    p=product(name='Автомобильный аккумулятор 60 Ач',category='Аккумуляторы')
    assert warranty_cases(text,p)==expected
    assert not warranty_cases(text,product(name='Клеммы для аккумулятора',category='Аксессуары'))

def test_shared_name_only_with_conflicting_verified_material_does_not_transfer_claim():
    with Session() as db:
        a=product('source',part_number='',facts=[{'text':'Корпус изготовлен из алюминия.','verification_status':'VERIFIED'}])
        b=product('target',part_number='',facts=[{'text':'Корпус изготовлен из пластика.','verification_status':'VERIFIED'}])
        db.add_all([a,b]);db.flush()
        x=review(a,'Корпус неудобный.',2,'wb','source-review')
        y=review(b,'Корпус неудобный.',2,'ozon','target-review')
        db.add_all([x,y]);db.flush()
        answer='Здравствуйте! Спасибо за отзыв. Нам жаль, что корпус оказался неудобным. Корпус изготовлен из алюминия. Если необходима помощь, напишите продавцу в чат.'
        remember_shared(db,shared_review_key(x,a),answer,{'checked':True,'passed':True,'issues':[]},source=x.id,marketplace='wb');db.commit()
        assert shared_candidate(db,y,b,[],actual_assess(y,b)) is None

def test_shared_explicit_article_and_complete_buyer_context():
    p=product('a',part_number='A1');q=product('b',part_number='A1');bad=product('other',part_number='A2')
    x=review(p,'Приятный запах.',5,'wb','x')
    y=review(q,'Приятный запах.',5,'ozon','y')
    assert shared_review_key(x,p)==shared_review_key(y,q)
    assert shared_review_key(x,p)!=shared_review_key(y,bad)
    y.text='Приятный запах. Но флакон протёк.'
    assert shared_review_key(x,p)!=shared_review_key(y,q)

def test_similar_complaint_does_not_copy_other_duration():
    with Session() as db:
        p=product();db.add(p);db.flush()
        s=review(p,'Запах пропал через три дня.',1,'wb','source')
        t=review(p,'Запах пропал через неделю.',1,'wb','target')
        db.add_all([s,t]);db.flush()
        a='Здравствуйте! Спасибо за отзыв. Нам жаль, что запах пропал через три дня. По отзыву нельзя установить причину ослабления аромата.'
        key=context_key(s,p,[],[],candidate_group=True)
        assert key==context_key(t,p,[],[],candidate_group=True)
        remember(db,key,'candidate',a,{'checked':True,'passed':True,'issues':[]},source=s.id,marketplace='wb');db.commit()
        assert similar_candidate(db,t,p,[],[],actual_assess(t,p,[])) is None

def test_same_answer_normalization_prevents_duplicate():
    assert same_answer('Спасибо за отзыв!', '  СПАСИБО   ЗА ОТЗЫВ! ')


def test_full_generation_never_marks_wrong_tone_rating_only_ready(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from sqlalchemy import select
    from app.db import Draft,set_setting
    # Keep unrelated optional supervisor offline; no generation/model
    # responses are supplied. Real local checker and actual dispatcher run.
    monkeypatch.setattr('app.reply_supervisor.observe',AsyncMock())
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',False)
        p=product();db.add(p);db.flush()
        r=review(p,'',5,'wb','target');db.add(r);db.flush()
        answer='Здравствуйте! Спасибо за отзыв. Приносим извинения, что товар не оправдал Ваших ожиданий.'
        create_template(db,answer,'TEST','Оценка без текста');db.commit()
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft).where(Draft.review_id==r.id))
        assert not (d.text==answer and d.quality['passed'] and r.status=='draft_ready'),(d.text,d.model,d.quality['score'],d.quality['owner_rules'])


@pytest.mark.parametrize('text',['Всё отлично, но не хватает крепления.','Не хватает крепления, зато товар отличный.'])
def test_manual_complaint_only_template_does_not_ignore_explicit_praise(text):
    with Session() as db:
        p=product();db.add(p);db.commit()
        a='Здравствуйте! Спасибо за отзыв. Нам жаль, что крепления не оказалось в комплекте. При получении товара в ПВЗ можно отказаться от него.'
        create_template(db,a,'TEST',COMPLAINT_CATEGORY,'Не хватает крепления');db.commit()
        assert candidate(db,review(p,text,5),p) is None

@pytest.mark.parametrize('text',['Гарантийного талона нет. Потом нашёл.',
 'Гарантийный талон не заполнен, но позже заполнил.',
 'Гарантийный талон не заполнен, как его заполнить?'])
def test_builtin_warranty_does_not_use_stale_or_question_only_scenario(text):
    from app.verified_reply_library import install_default_complaint_templates
    with Session() as db:
        p=product(name='Автомобильный аккумулятор 60 Ач',category='Аккумуляторы')
        db.add(p);db.flush();install_default_complaint_templates(db);db.commit()
        r=review(p,text)
        facts=services.review_verified_facts(db,r,p,[])
        assert edited_candidate(db,r,p,[],facts,actual_assess(r,p,facts)) is None

def test_correct_shared_explicit_article_and_verified_full_claim_remains_available():
    with Session() as db:
        facts=[{'text':'Корпус изготовлен из алюминия.','verification_status':'VERIFIED','source':'Карточка товара'}]
        a=product('source',facts=deepcopy(facts))
        b=product('target',facts=deepcopy(facts))
        db.add_all([a,b]);db.flush()
        x=review(a,'Корпус неудобный.',2,'wb','source-review')
        y=review(b,'Корпус неудобный.',2,'ozon','target-review')
        db.add_all([x,y]);db.flush()
        answer='Здравствуйте! Спасибо за отзыв. Нам жаль, что корпус оказался неудобным. Корпус изготовлен из алюминия. Если необходима помощь, напишите продавцу в чат.'
        remember_shared(db,shared_review_key(x,a),answer,{'checked':True,'passed':True,'issues':[]},source=x.id,marketplace='wb');db.commit()
        assert shared_candidate(db,y,b,[],actual_assess(y,b))==answer

def test_correct_similar_same_buyer_duration_and_punctuation_can_reuse():
    with Session() as db:
        p=product();db.add(p);db.flush()
        s=review(p,'Запах пропал через три дня.',1,'wb','source')
        t=review(p,'Запах пропал через три дня!',1,'wb','target')
        db.add_all([s,t]);db.flush()
        a='Здравствуйте! Спасибо за отзыв. Нам жаль, что запах пропал через три дня. По отзыву нельзя установить причину ослабления аромата.'
        key=context_key(s,p,[],[],candidate_group=True)
        remember(db,key,'candidate',a,{'checked':True,'passed':True,'issues':[]},source=s.id,marketplace='wb');db.commit()
        assert similar_candidate(db,t,p,[],[],actual_assess(t,p,[]))==a
        assert similar_candidate(db,t,p,[],[],actual_assess(t,p,[]),previous=a) is None

@pytest.mark.parametrize('text',['Адаптер совместим с Toyota Camry 2012 года?',
 'Можно ли использовать этот адаптер для Toyota Camry 2012 года?'])
def test_manual_review_question_does_not_invent_fitment_without_catalog_evidence(text):
    with Session() as db:
        p=product(name='Синтетический адаптер',category='Аксессуары')
        db.add(p);db.commit()
        answer='Здравствуйте! Спасибо за вопрос. Этот адаптер совместим с Toyota Camry 2012 года.'
        # A manual draft can be stored but it cannot be selected as a factual
        # answer without a current exact matching catalog proof.
        create_template(db,answer,'TEST','Вопрос в отзыве');db.commit()
        r=review(p,text,5)
        assert candidate(db,r,p) is None


def test_exact_material_fact_not_negated_or_conflicting():
    from app.template_candidate_safety import grounded_candidate
    p=product()
    a='Корпус изготовлен из алюминия.'
    fact=lambda value:{'text':value,'verification_status':'VERIFIED','source':'Карточка товара'}
    assert grounded_candidate(a,p,[fact(a)])
    assert not grounded_candidate(a,p,[fact('Не корпус изготовлен из алюминия.')])
    assert not grounded_candidate(a,p,[fact(a),fact('Корпус изготовлен из пластика.')])
    assert grounded_candidate(a,p,[fact(a),fact('Крышка изготовлена из пластика.')])
    assert not grounded_candidate(a,product(part_number=''),[fact(a)],shared=True)


def test_full_current_article_instruction_including_warning_required():
    from app.template_candidate_safety import grounded_candidate
    p=product(part_number='T1')
    text='Совместите выступы с пазами. Затем равномерно нажмите на оба края. Не прилагайте силу.'
    fact={'text':text,'verification_status':'VERIFIED','kind':'instruction','source_type':'manufacturer','source':'https://example.invalid/instruction','manufacturer_article':'T1'}
    assert grounded_candidate(text,p,[fact])
    assert not grounded_candidate(text,p,[])
    assert not grounded_candidate(text,product(part_number='T2'),[fact])
    assert not grounded_candidate('Совместите выступы с пазами.',p,[fact])


def test_matching_source_quantity_does_not_authorize_wrong_value():
    from app.template_candidate_safety import matching_source_observation
    p=product();s=review(p,'Запах пропал через три дня.',1);t=review(p,'Запах пропал через три дня!',1)
    assert matching_source_observation(s,t,'Нам жаль, что запах пропал через три дня.')
    assert not matching_source_observation(s,t,'Нам жаль, что запах пропал через пять дней.')


def test_manual_category_only_does_not_override_resolved_or_mixed_complaint():
    from app.reply_policy import COMPLAINT_LABELS
    with Session() as db:
        p=product();db.add(p);db.commit()
        a='Здравствуйте! Спасибо за отзыв. Нам жаль, что крепления не оказалось в комплекте. При получении товара в ПВЗ можно отказаться от него.'
        create_template(db,a,'TEST',COMPLAINT_LABELS['MISSING_PARTS'].capitalize());db.commit()
        assert candidate(db,review(p,'Не хватает крепления.'),p)==a
        assert candidate(db,review(p,'Не хватает крепления. Потом нашёл.'),p) is None
        assert candidate(db,review(p,'Всё отлично, но не хватает крепления.',5),p) is None


def test_weak_name_scope_only_vetted_generic_courtesy_not_arbitrary_claim():
    from app.template_candidate_safety import same_name_generic
    assert same_name_generic('Здравствуйте! Спасибо, что поделились впечатлением об аромате.',[])
    assert same_name_generic('Здравствуйте! Спасибо за отзыв. Нам жаль, что товар не оправдал Ваших ожиданий.',[])
    assert not same_name_generic('Здравствуйте! Спасибо за отзыв. Конструкция двойного клапана защищает от протечек.',[])
    assert not same_name_generic('Здравствуйте! Спасибо за отзыв. Талон находится в коробке.',[])
