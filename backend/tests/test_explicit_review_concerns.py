"""Reproduce the exact synthetic full-app QA false passes, never send replies."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import select
from app import config, services
from app.db import Account, Action, Draft, Job, Memory, Product, Publication, Review, ReviewLibraryAuditRow, Session, StoreProfile, User, set_setting
from app.explicit_review_concerns import extract, fallback, issues
from app.model_router import ModelRouter
from app.reply_policy import analyze_customer_message
from app.review_context import buyer_message, context_current
from app.review_minions import handoff_context, run_step
from app.safety import safe_fallback_reply
from app.scheduled_publication import eligibility_reason

LOW = 'Товар не подошёл по размеру, сломалась ручка и появился неприятный запах.'
HIGH = 'В целом удобный товар, но не хватает деталей, крышка сломана и упаковка порвана.'
OLD_LOW_3B = 'уважаемый клиент, извиняюсь за неприятные новости о поврежденном товаре. Если Вы столкнулись с проблемой со сломанной ручкой или неожиданным запахом, пожалуйста, предоставьте фото для анализа. Также рекомендую проверить совместимость детали по каталогу, если она используется в устройстве. Спасибо за понимание.'
OLD_HIGH_3B = 'Спасибо за обратную связь. Возможно, стоит предложить заменить поврежденный элемент в ближайшем ремонте? Также рекомендую внимательно следовать инструкциям по применению, указанной на упаковке, для получения максимального результата.'
OLD_LOW_17 = 'Здравствуйте! Спасибо, что рассказали об этом. Очень жаль, что товар оказался повреждённым; товар не подошёл; запах оказался неприятным. Если при получении в ПВЗ пришёл не тот товар или он повреждён, Вы можете отказаться от его получения. Если заказ уже получен, можно обратиться в официальную поддержку маркетплейса для проверки ситуации.'
OLD_HIGH_17 = 'Здравствуйте! Спасибо, что рассказали об этом. Очень жаль, что в комплекте не хватает элементов; товар оказался повреждённым. Если при получении в ПВЗ пришёл не тот товар или он повреждён, Вы можете отказаться от его получения. Если заказ уже получен, можно обратиться в официальную поддержку маркетплейса для проверки ситуации.'
RULE = 'Пиши по-русски, обращайся на Вы. Отвечай на все существенные замечания покупателя, не подменяй их общей благодарностью. Не выдумывай причину недостатка, характеристики, гарантию, совместимость и компенсацию; если сведений недостаточно, честно это скажи.'
SCHEDULE = {'enabled':True,'drafts_enabled':True,'autonomous_reviews':True,'publication_reviews':True,
    'publication_enabled':True,'publication_low_ratings':True,'publication_all_low_ratings':True,
    'publication_authorized_by':'qa-owner','publication_authorization':'synthetic-only',
    'publication_markets':{'wb':True,'ozon':True,'yandex':True}}
PRODUCT = SimpleNamespace(id='p', name='Органайзер для мелочей', brand='TEST', category='Дом и быт', facts=[])
def example(rating,text,**kw):
    return SimpleNamespace(**{'id':'r','wb_review_id':'r','wb_account_id':'qa-store','product_id':'p',
        'rating':rating,'text':text,'marketplace':'wb','sections':{},'risk':'NORMAL',
        'manual':False,'safety_critical':False,**kw})

@pytest.mark.parametrize('rating,text,bad,expected',[
    (2,LOW,OLD_LOW_3B,('размеру','ручка','запах')),
    (5,HIGH,OLD_HIGH_3B,('детали','крышка','упаковка','удобство')),
    (2,LOW,OLD_LOW_17,('размеру','ручка')),
    (5,HIGH,OLD_HIGH_17,('крышка','упаковка','удобство')),
])
def test_exact_old_false_passes_now_require_specific_acknowledgment(rating,text,bad,expected):
    review=example(rating,text)
    quality=services.assess_reply(review,PRODUCT,bad,[])
    assert not quality['passed']
    for label in expected:
        assert any('конкретное замечание' in i and label in i for i in quality['issues']), quality['issues']
    good=safe_fallback_reply(review,PRODUCT)
    assert services.assess_reply(review,PRODUCT,good,[])['passed'], services.assess_reply(review,PRODUCT,good,[])['issues']
    assert not issues(review,analyze_customer_message(text,rating),good)

@pytest.mark.parametrize('provider',['wb','ozon','yandex'])
def test_split_sections_and_provider_specific_no_new_claims(provider):
    review=example(5,'крышка сломана',marketplace=provider,sections={
        'advantages':'В целом удобный товар','disadvantages':'не хватает деталей, упаковка порвана'})
    good=safe_fallback_reply(review,PRODUCT)
    assert all(v in good for v in ('удобство','крышка','не хватает деталей','упаковка порвана','поддержку'))
    assert ('ПВЗ' in good)==(provider=='wb')
    assert services.assess_reply(review,PRODUCT,good,[])['passed']
    assert review.text=='крышка сломана'
    assert not any(v in good for v in ('заменим','компенсируем','вернём','каталогу','инструкции'))

@pytest.mark.parametrize('text',[
    'Если упаковка порвана, что делать?',
    'Боюсь что упаковка будет порвана',
    'Упаковка порвана. Получил замену, новая упаковка целая.',
    'Упаковка не порвана, но не хватает деталей.',
    'Неудобный товар, но крышка сломана.',
    'Не удобный товар, крышка сломана.',
    'Крышка не сломана, упаковка порвана.',
    'Размер не подошёл бы, если упаковка порвана.',
    'Крышка сломана и упаковка порвана, цвет совершенно не понравился.',
])
def test_no_new_fallback_for_ambiguous_denied_resolved_or_other_details(text):
    review=example(5,text)
    assert fallback(review,analyze_customer_message(text,5)) is None

@pytest.mark.parametrize('fields',[{'manual':True},{'risk':'HIGH'},{'safety_critical':True},{'marketplace':'wb_question'}])
def test_protected_and_question_paths_do_not_trigger_new_fallback_or_gate(fields):
    review=example(2,LOW,**fields)
    analysis=analyze_customer_message(LOW,2)
    assert fallback(review,analysis) is None
    assert not issues(review,analysis,OLD_LOW_3B)

def test_reverse_package_and_missing_are_distinct_and_specific_case_retained():
    review=example(2,'Порванная упаковка, недостаёт деталей')
    assert extract(review.text)=={'package','missing'}
    assert 'PACKAGING_ISSUE' in analyze_customer_message(review.text,2)['complaints']
    from app.review_cases import specific_review_case
    special=specific_review_case(review,PRODUCT)
    assert special and special['key']=='quantity_and_packaging'
    assert safe_fallback_reply(review,PRODUCT)==special['answer']
    assert services.assess_reply(review,PRODUCT,special['answer'],[])['passed']

def seed(monkeypatch,db,rating,text,model_answer):
    db.add_all([User(id='qa-owner',username='qa-owner',display_name='Synthetic owner',role='owner',password_hash='unused'),
        Account(id='qa-store',encrypted_token='unused-synthetic'),StoreProfile(id='qa-store',name='Synthetic',provider='wb'),
        Product(id='p',name=PRODUCT.name,brand=PRODUCT.brand,category=PRODUCT.category),
        Memory(id='qa-rule',text=RULE,kind='REVIEW_RULE',scope='global',enabled=True)])
    db.flush()
    db.add(Review(id='r',wb_review_id='r',wb_account_id='qa-store',product_id='p',marketplace='wb',
                  rating=rating,text=text,risk='NORMAL',manual=False,safety_critical=False))
    set_setting(db,'automation_schedule',SCHEDULE);set_setting(db,'test_mode',False)
    db.commit()
    monkeypatch.setattr(config,'REAL_PUBLISH',True)  # eligibility only, never actual send
    monkeypatch.setattr(ModelRouter,'supervisor_available',staticmethod(lambda:False))
    monkeypatch.setattr('app.reply_supervisor.observe',AsyncMock())
    check=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(services.ollama,'structured',check)
    monkeypatch.setattr(services.ollama,'reply_variants',AsyncMock(return_value=[model_answer]))
    monkeypatch.setattr(services.ollama,'chat',AsyncMock(side_effect=AssertionError('unexpected model chat')))
    monkeypatch.setattr(services.web_research,'search_instructions',AsyncMock(side_effect=AssertionError('unexpected web request')))
    send=AsyncMock(side_effect=AssertionError('synthetic test cannot send'))
    monkeypatch.setattr(services,'confirm_action',send)
    return check,send

def assert_verified(db,draft,check,send):
    review=db.get(Review,'r')
    assert draft.quality['passed'],draft.quality['issues']
    assert context_current(review,draft.text,draft.quality['owner_rules'])
    assert draft.quality['owner_rules']['checked'] and draft.quality['delivery_evidence_key']
    assert eligibility_reason(db,review,draft,SCHEDULE)==''
    assert check.await_count>=1
    assert not list(db.scalars(select(Action))) and not list(db.scalars(select(Publication)))
    send.assert_not_awaited()

@pytest.mark.parametrize('rating,text,bad',[(2,LOW,OLD_LOW_3B),(5,HIGH,OLD_HIGH_3B)])
def test_actual_generate_draft_uses_correct_fallback_and_existing_minion_verifies(monkeypatch,rating,text,bad):
    with Session() as db:
        check,send=seed(monkeypatch,db,rating,text,bad)
        asyncio.run(services.generate_draft(db,'r',skip_existing=True))
        draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        assert draft.text!=bad and services.assess_reply(db.get(Review,'r'),db.get(Product,'p'),draft.text,[])['passed']
        if not draft.quality['passed']:
            assert not context_current(db.get(Review,'r'),draft.text,draft.quality['owner_rules'])
            handoff_context(db,draft,db.get(Review,'r'));db.commit()
    with Session() as db:
        draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        pending=not draft.quality['passed']
    if pending:asyncio.run(run_step('review_minion:qa-store'))
    with Session() as db:
        assert_verified(db,db.scalar(select(Draft).where(Draft.review_id=='r')),check,send)

@pytest.mark.parametrize('rating,text,bad',[(2,LOW,OLD_LOW_3B),(5,HIGH,OLD_HIGH_3B)])
def test_stale_saved_false_pass_is_repaired_by_existing_minion(monkeypatch,rating,text,bad):
    with Session() as db:
        check,send=seed(monkeypatch,db,rating,text,bad)
        review=db.get(Review,'r');review.status='draft_ready'
        from app.review_context import context_proof
        from app.review_autonomy import record_evidence
        quality=record_evidence({'passed':True,'owner_rules':{'checked':True,'passed':True,'issues':[],
            'review_context_proof':context_proof(review,bad)}},review,db.get(Product,'p'),[RULE],[],bad)
        draft=Draft(id='d',review_id='r',text=bad,original=bad,quality=quality,revision=1)
        db.add(draft);db.flush()
        assert eligibility_reason(db,review,draft,SCHEDULE) != ''
        handoff_context(db,draft,review);db.commit()
    asyncio.run(run_step('review_minion:qa-store'))
    with Session() as db:
        repaired=db.get(Draft,'d')
        assert repaired.text!=bad and repaired.revision==2
        assert_verified(db,repaired,check,send)


def test_close_natural_paraphrases_acknowledge_without_keyword_only():
    low=example(2,LOW)
    reply='Здравствуйте! Спасибо за отзыв. Нам жаль, что размер Вам не подошёл, ручка сломана, а запах оказался неприятным. Обратитесь в официальную поддержку маркетплейса.'
    assert not issues(low,analyze_customer_message(LOW,2),reply)
    high=example(5,HIGH)
    reply='Спасибо, что отметили удобство товара. Жаль, что в комплекте не хватает элементов, сломанная крышка и упаковка была порвана.'
    assert not issues(high,analyze_customer_message(HIGH,5),reply)


def test_existing_employee_edit_is_not_rewritten_by_minion(monkeypatch):
    with Session() as db:
        check,send=seed(monkeypatch,db,5,HIGH,OLD_HIGH_3B)
        review=db.get(Review,'r');review.status='draft_ready'
        draft=Draft(id='d',review_id='r',text=OLD_HIGH_3B,original='Ранее подготовленный текст',
                    updated_by='staff',edits=[{'by':'staff','old':'Ранее подготовленный текст','new':OLD_HIGH_3B}],
                    quality={'passed':True,'owner_rules':{'checked':True,'passed':True}},revision=3)
        db.add(draft);db.flush()
        handoff_context(db,draft,review);db.commit()
    asyncio.run(run_step('review_minion:qa-store'))
    with Session() as db:
        row=db.get(Draft,'d')
        assert row.text==OLD_HIGH_3B and row.revision==3 and row.updated_by=='staff'
        assert not list(db.scalars(select(Action))) and not list(db.scalars(select(Publication)))
        send.assert_not_awaited()


@pytest.mark.parametrize('bad', [
    'Здравствуйте! Спасибо за обратную связь. Нам жаль. Удобный товар? Крышка сломана? Упаковка порвана? Не хватает деталей? Если обнаружите повреждение в ПВЗ, Вы можете отказаться от товара.',
    'Здравствуйте! Спасибо, что отметили удобство товара. Нам жаль, что не было сломанной крышки, не было повреждённой упаковки и в комплекте не хватает деталей. Если при получении в ПВЗ обнаружите недостатки, Вы можете отказаться от товара.',
    'Здравствуйте! Спасибо, что отметили удобство товара. Нам жаль. Если крышка сломана, упаковка порвана и не хватает деталей, Вы можете отказаться от товара в ПВЗ.',
])
def test_questions_denials_and_conditional_scope_cannot_fake_acknowledgment(bad):
    review=example(5,HIGH)
    result=services.assess_reply(review,PRODUCT,bad,[])
    assert not result['passed']
    assert any('конкретное замечание' in i for i in result['issues'])


@pytest.mark.parametrize('text', [
    'Упаковка порвана.',
    'Если упаковка порвана, что делать?',
    'Упаковка порвана и крышка сломана, цвет не понравился.',
    'Упаковка не порвана, но не хватает деталей.',
])
def test_new_torn_packaging_classification_does_not_extend_beyond_complete_multi_concern(text):
    assert 'PACKAGING_ISSUE' not in analyze_customer_message(text,5)['complaints']


def test_static_smell_or_broken_condition_does_not_invent_onset():
    review=example(2,'Крышка сломана, неприятный запах.')
    result=fallback(review,analyze_customer_message(review.text,2))
    assert result and 'запах оказался неприятным' in result and 'появил' not in result
