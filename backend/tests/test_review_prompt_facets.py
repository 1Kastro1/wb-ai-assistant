"""Candidate hints preserve all buyer facets without replacing the proof gate."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app import feedback_repair, services
from app.db import Product, Review, Session, Draft, set_setting
from app.model_context import draft_messages, compact_review_candidate
from app.reply_policy import analyze_customer_message, generation_policy
from app.review_context import buyer_message
from app.review_prompt_facets import response_facets, attach_response_facets, complete_review_messages, complete_text_review, ReviewContextTooLarge
from app.safety import classify

LOW = 'Коробка помята, не хватает одной детали, товар не подходит по размеру.'
HIGH = 'Понравился удобный корпус. Коробка помята, не хватает одной детали.'
RULES = [
    'Допустимые приветствия: «Здравствуйте!» или «Добрый день!»',
    'Подпись: «С уважением, Магазин ТЕСТ.»',
    'Не используй эмодзи.',
    'Не проси заново описывать уже указанную проблему.',
    'При некомплекте и повреждении упаковки обязательно учитывай обе претензии; не утверждай число единиц без подтверждённых сведений о комплектации.',
    'Не обещай возврат денежных средств или замену. При получении товара в пункте выдачи советуй проверку комплектации и упаковки. После получения не утверждай, что покупатель ещё находится в пункте выдачи.',
]
FACTS = [{'text': 'Цвет серый.', 'source': 'Карточка товара', 'verification_status': 'VERIFIED'}]


def review(text, rating=2, marketplace='wb', **kwargs):
    flags = classify(text, 'Синтетический товар')
    return SimpleNamespace(text=text, rating=rating, marketplace=marketplace, sections={}, **{**flags, **kwargs})


def test_negative_review_keeps_each_topic_in_russian_and_conditional_wb_route():
    r = review(LOW)
    hints = response_facets(r)['required_response_facets']
    assert hints['acknowledge_each_reported_issue'] == ['недостача или комплектация', 'состояние упаковки', 'деталь не подошла']
    assert 'Если заказ ещё не получен' in hints['conditional_procedure']
    assert 'Если уже получен' in hints['conditional_procedure']
    assert 'mixed_praise' not in hints
    assert 'не выдумывай' in hints['limits'].lower()


def test_mixed_review_preserves_reported_positive_feature_and_never_uses_wb_procedure_for_ozon():
    r = review(HIGH, 4, 'ozon')
    hints = response_facets(r)['required_response_facets']
    assert hints['acknowledge_each_reported_issue'] == ['недостача или комплектация', 'состояние упаковки']
    assert 'явно назвал достоинство' in hints['mixed_praise']
    assert 'официальную поддержку' in hints['conditional_procedure']
    assert 'ПВЗ' not in hints['conditional_procedure']
    assert 'удобный корпус' not in str(hints)  # No inferred fact beyond buyer text.


@pytest.mark.parametrize('text', ['Отличный товар!', 'Упаковка целая, деталей хватает, отличный товар.',
                                  'Не понравилось, но проблема решена.', 'Не хватает деталей, как вернуть деньги?',
                                  'Не положили картридж в корпус, он лежал отдельно, всё отлично.'])
def test_not_ordinary_unresolved_complaint_does_not_add_hints(text):
    assert response_facets(review(text, 5)) == {}


def test_existing_classifier_not_inferred_new_missing_or_scent_facet():
    for text in ('Получил только корпус без картриджа, как и заказал. Но упаковка повреждена.',
                 'Запах слабый, но мне нравится. Упаковка мятая.'):
        hints = response_facets(review(text, 5))['required_response_facets']
        assert hints['acknowledge_each_reported_issue'] == ['состояние упаковки']
    r = review('Уже получил заказ. Коробка помята, не хватает деталей.')
    assert 'ПВЗ' not in response_facets(r)['required_response_facets']['conditional_procedure']


def test_protected_and_question_routes_unchanged():
    assert response_facets(review(LOW, risk='HIGH')) == {}
    assert response_facets(review(LOW, manual=True)) == {}
    assert response_facets(review(LOW, safety_critical=True)) == {}
    assert response_facets(review(LOW, marketplace='wb_question')) == {}


def test_strict_supported_details_not_collapsed_to_one_generic_damage_topic():
    r = review('Сломана крышка. Сломана ручка. Порвана упаковка. Не хватает деталей.')
    hints = response_facets(r)['required_response_facets']
    assert set(hints['acknowledge_each_reported_issue']) == {'сломана крышка', 'сломана ручка', 'порвана упаковка', 'недостающие детали'}


def test_prompt_keeps_exact_synthetic_text_facts_and_complete_six_rules():
    for r in (review(LOW), review(HIGH, 4, 'ozon')):
        analysis = analyze_customer_message(buyer_message(r), r.rating)
        hints = response_facets(r, analysis)
        analysis.pop('buyer_text')
        base = draft_messages(generation_policy(), {'buyer_message': r.text, 'internal_analysis': analysis,
                              'rating': r.rating, 'product': 'Синтетический товар', 'required_style': {'signature': 'С уважением, Магазин ТЕСТ.'}}, RULES, FACTS)
        messages = attach_response_facets(base,hints)
        payload = json.loads(messages[-1]['content'])
        assert payload['buyer_message'] == r.text and payload['verified_facts'] == FACTS
        assert payload['owner_rules'] == RULES and payload['required_response_facets'] == hints['required_response_facets']
        baseline_compact = compact_review_candidate(base)
        original = json.loads(baseline_compact[-1]['content'])
        compact = json.loads(attach_response_facets(baseline_compact, hints)[-1]['content'])
        assert original['owner_rules'] and compact['owner_rules'] == original['owner_rules']
        assert all(compact[k] == value for k,value in original.items())
        assert compact['buyer_message'] == r.text and compact['verified_facts'] == FACTS
        assert compact['required_response_facets'] == hints['required_response_facets']


def test_oversized_hints_omit_only_hints_preserving_original_message():
    base = [{'role':'system','content':'test'}, {'role':'user','content':json.dumps({'buyer_message':'Тест','owner_rules':RULES,'verified_facts':FACTS},ensure_ascii=False,separators=(',',':'))}]
    assert attach_response_facets(base, {'required_response_facets': 'я'*20000}) is base
    assert attach_response_facets(base, {}) is base


@pytest.mark.parametrize("autonomous", [False, True])
def test_generation_and_durable_repair_use_same_hint_payload(monkeypatch, autonomous):
    # Exercise the unchanged full-policy path independently of optional test-only hybrid.
    monkeypatch.setattr('app.review_hybrid.prepare', lambda *args: None)
    seen = []
    control = ('Здравствуйте! Спасибо за отзыв. Нам жаль, что товар не подошёл по размеру, коробка помята и одной '
               'детали не хватает. Если заказ ещё не получен, можно оформить отказ в ПВЗ до получения. '
               'Если Вы его уже получили, обратитесь в официальную поддержку маркетплейса.')
    async def variants(messages, *args, **kwargs):
        seen.append(json.loads(messages[-1]['content']))
        return [control]
    monkeypatch.setattr(services.ollama, 'reply_variants', variants)
    monkeypatch.setattr(services.ollama, 'chat', AsyncMock(return_value=control))
    monkeypatch.setattr(services, 'rule_reply', lambda *args: None)
    monkeypatch.setattr(services, 'matching_owner_rules', lambda *args: RULES)
    monkeypatch.setattr(services, 'review_verified_facts', lambda *args: FACTS)
    async def owner_check(reply, *args, **kwargs):
        return reply, {'checked': False, 'passed': False, 'continuation': True, 'retryable': True, 'issues': ['Синтетическое ожидание проверки']}
    monkeypatch.setattr(services, 'enforce_owner_rules', owner_check)
    with Session() as db:
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True, 'autonomous_reviews': True})
        set_setting(db, 'test_mode', True)
        db.add(Product(id='test-facets', name='Синтетический товар', brand='TEST', category='Товар'))
        db.flush()
        db.add(Review(id='test-facets-review', wb_review_id='test-facets-review', product_id='test-facets', text=LOW, rating=2, marketplace='wb', **classify(LOW)))
        db.commit()
        asyncio.run(services.generate_draft(db,'test-facets-review', skip_existing=autonomous))
    assert seen and seen[0]['buyer_message'] == LOW
    assert seen[0]['required_response_facets'] == response_facets(review(LOW))['required_response_facets']
    assert seen[0]['owner_rules'] == RULES and seen[0]['verified_facts'] == FACTS
    r = review(LOW)
    p = SimpleNamespace(name='Синтетический товар', id='test-facets', category='Товар')
    asyncio.run(feedback_repair.stage(r,p,'Здравствуйте! Спасибо.', {'passed':False}, RULES, FACTS,
                                      lambda _: {'passed':False}, ['не учтена жалоба'], 'synthetic'))
    assert len(seen) == 2 and seen[1]['buyer_message'] == LOW
    assert seen[1]['required_response_facets'] == seen[0]['required_response_facets']
    assert seen[1]['owner_rules'] == RULES and seen[1]['verified_facts'] == FACTS


@pytest.mark.parametrize('oversize', ['rule','fact'])
def test_complete_policy_refuses_oversized_indivisible_records_and_never_calls_model(monkeypatch, oversize):
    from sqlalchemy import select
    rules = [*RULES, 'Сохраняй все условия. ' * 2000] if oversize == 'rule' else RULES
    facts = [*FACTS, {'text': 'Подтверждённое свойство. ' * 2000}] if oversize == 'fact' else FACTS
    r = review(LOW)
    with pytest.raises(ValueError, match='Полный контекст правил магазина и фактов'):
        complete_review_messages(generation_policy(), {'buyer_message': LOW}, rules, facts, response_facets(r))
    variants = AsyncMock()
    check = AsyncMock()
    monkeypatch.setattr(services.ollama, 'reply_variants', variants)
    monkeypatch.setattr(services.ollama, 'chat', variants)
    monkeypatch.setattr(services, 'rule_reply', lambda *args: None)
    monkeypatch.setattr(services, 'matching_owner_rules', lambda *args: rules)
    monkeypatch.setattr(services, 'review_verified_facts', lambda *args: facts)
    monkeypatch.setattr(services, 'enforce_owner_rules', check)
    with Session() as db:
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True, 'autonomous_reviews': True})
        set_setting(db, 'test_mode', True)
        db.add(Product(id='oversize', name='Синтетический товар', brand='TEST', category='Товар'))
        db.flush()
        db.add(Review(id='oversize-review', wb_review_id='oversize-review', product_id='oversize', text=LOW, rating=2, marketplace='wb', **classify(LOW)))
        db.commit()
        with pytest.raises(ValueError, match='Полный контекст правил магазина и фактов'):
            asyncio.run(services.generate_draft(db,'oversize-review', skip_existing=True))
        assert db.scalar(select(Draft)) is None
        assert not db.get(Review, 'oversize-review').is_answered
    p = SimpleNamespace(name='Синтетический товар', id='oversize', category='Товар')
    value, evidence = asyncio.run(feedback_repair.stage(r,p,'Здравствуйте! Спасибо.', {'passed':False}, rules, facts,
        lambda _: {'passed':True}, ['не учтена жалоба'], 'synthetic'))
    assert value == 'Здравствуйте! Спасибо.' and evidence['passed'] is False
    assert evidence['confirmed_repair']['status'] == 'blocked'
    assert 'Полный контекст правил магазина и фактов' in evidence['confirmed_repair']['context_error']
    variants.assert_not_awaited()
    check.assert_not_awaited()

def test_complete_context_deduplicates_whole_records_and_keeps_v11_facet_limits():
    from app.model_context import request_tokens, context_window
    from app.generation_budget import cpu_request_seconds
    for r in (review(LOW), review(HIGH,4,'ozon')):
        analysis = analyze_customer_message(buyer_message(r), r.rating)
        analysis.pop('buyer_text')
        payload={'buyer_message':r.text,'internal_analysis':analysis,'rating':r.rating,'product':'Синтетический товар'}
        messages=complete_review_messages(generation_policy(),payload,RULES+[RULES[-1]],FACTS+FACTS,response_facets(r))
        body=json.loads(messages[-1]['content'])
        assert body['owner_rules']==RULES and body['verified_facts']==FACTS
        assert body['required_response_facets']==response_facets(r)['required_response_facets']
        assert context_window(request_tokens(messages,predict=768))==8192
        assert cpu_request_seconds(messages)<=600
    legacy=draft_messages(generation_policy(), {'buyer_message':'Спасибо'}, RULES, FACTS)
    assert complete_review_messages(generation_policy(), {'buyer_message':'Спасибо'}, RULES, FACTS,{})==legacy


def test_oversized_context_leaves_durable_attention_and_retry_eligibility(monkeypatch):
    import time
    from datetime import datetime, timezone, timedelta
    from sqlalchemy import select
    from app import main
    from app.db import StoreProfile, Job, Account, GenerationOutcome
    from app.automation_schedule import REVIEW_RETRY_OWNER, auto_review_eligible
    rules=[*RULES,'Сохраняй все условия. ' * 2000]
    variants=AsyncMock()
    monkeypatch.setattr(services.ollama,'reply_variants',variants)
    monkeypatch.setattr(services.ollama,'chat',variants)
    monkeypatch.setattr(services,'rule_reply',lambda *args:None)
    monkeypatch.setattr(services,'matching_owner_rules',lambda *args:rules)
    monkeypatch.setattr(services,'review_verified_facts',lambda *args:FACTS)
    recent=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
    with Session() as db:
        set_setting(db,'automation_schedule',{'enabled':True,'drafts_enabled':True,'autonomous_reviews':True})
        set_setting(db,'test_mode',True)
        db.add(StoreProfile(id='owner',name='Synthetic',provider='wb'))
        db.add(Account(id='owner',encrypted_token='synthetic-not-a-token'))
        db.add(Product(id='attention',name='Синтетический товар',brand='TEST'))
        db.flush()
        db.add(Review(id='attention-review',wb_review_id='attention-review',product_id='attention',text=LOW,rating=2,marketplace='wb',**classify(LOW)))
        db.add(Job(id='attention-job',kind='drafts',result={'account_id':'owner','scheduled':True,'review_auto_event':True,'fresh_reviews':True,'since':recent,'received_since':recent}))
        db.commit()
    asyncio.run(main.run_sync_job('attention-job'))
    with Session() as db:
        job=db.get(Job,'attention-job')
        assert job.result['processed']==0 and job.result['attention']==1
        assert 'Полный контекст правил магазина и фактов' in job.result['failures'][0]['reason']
        marker=db.get(GenerationOutcome,(REVIEW_RETRY_OWNER,'attention-review'))
        assert marker.category=='review_attention'
        assert db.scalar(select(Draft)) is None
        assert not db.get(Review,'attention-review').is_answered
        assert not db.scalar(select(Review.id).where(Review.id=='attention-review',auto_review_eligible(time.time())))
        marker.created_at=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat()
        db.commit()
        assert db.scalar(select(Review.id).where(Review.id=='attention-review',auto_review_eligible(time.time())))=='attention-review'
    variants.assert_not_awaited()


@pytest.mark.parametrize('text,rating',[('Сначала сомневался, но пользоваться корпусом оказалось удобно.',5), ('Разочарован покупкой.',1), ('Ожидал большего.',3), ('Нормально, но ожидал другого.',4)])
def test_no_facet_normal_text_retains_full_policy(text,rating):
    r=review(text,rating)
    assert response_facets(r)=={} and complete_text_review(r)
    payload={'buyer_message':text,'rating':rating,'product':'Синтетический товар','required_style':{}}
    m=complete_review_messages(generation_policy(),payload,RULES,FACTS,{}, require_complete=complete_text_review(r))
    body=json.loads(m[-1]['content'])
    assert body['owner_rules']==RULES and body['verified_facts']==FACTS
    assert 'required_response_facets' not in body

@pytest.mark.parametrize('r',[review('',5),review('Как пользоваться?',2),review(LOW,risk='HIGH'),review(LOW,manual=True),review(LOW,safety_critical=True),review(LOW,marketplace='wb_question'),review('Не понравилось, но проблема решена.',5),review('Не хватает деталей, как вернуть деньги?',2)])
def test_protected_question_resolved_empty_routes_keep_legacy_policy(r):
    assert not complete_text_review(r) and response_facets(r)=={}
    payload={'buyer_message':r.text,'rating':r.rating,'product':'Синтетический товар'}
    assert complete_review_messages(generation_policy(),payload,RULES,FACTS,{},require_complete=complete_text_review(r))==draft_messages(generation_policy(),payload,RULES,FACTS)

@pytest.mark.parametrize('text,rating',[('Сначала сомневался, но пользоваться корпусом оказалось удобно.',5), ('Разочарован покупкой.',1), (LOW,2),(HIGH,4)])
def test_live_auto_repair_keeps_full_applicable_policy_before_any_proof(monkeypatch,text,rating):
    from app.auto_review_repair import repair
    from app import owner_reply_policy
    r=review(text,rating,'ozon' if rating==4 else 'wb')
    p=SimpleNamespace(name='Синтетический товар',id='synthetic',category='Товар',brand='TEST')
    seen=[]
    candidate='Здравствуйте! Спасибо за Ваш отзыв. Нам жаль, что покупка не оправдала ожиданий. С уважением, Магазин ТЕСТ.'
    async def variants(messages,**options):
        seen.append((json.loads(messages[-1]['content']),options))
        return [candidate]
    async def checker(value,review,product,rules,facts,*a,**kw):
        assert rules==RULES and facts==FACTS and kw['require_review_context'] is True
        return value,{'checked':False,'passed':False,'issues':['Синтетическое ожидание проверки']}
    monkeypatch.setattr(services.ollama,'reply_variants',variants)
    monkeypatch.setattr(owner_reply_policy,'enforce_owner_rules',checker)
    result=asyncio.run(repair(r,p,RULES,FACTS,lambda value:{'passed':True,'issues':[]},generation_seconds=150,rejected={'text':'Старый ответ','issues':['Не отражено содержание']}))
    assert len(seen)==1
    body,opts=seen[0]
    assert body['buyer_message']==text and body['owner_rules']==RULES and body['verified_facts']==FACTS
    assert 240<=opts['timeout_seconds']<=480
    assert result[1]['passed'] is False

@pytest.mark.parametrize('oversize',['rule','fact'])
def test_live_auto_repair_oversize_is_context_limit_not_dropped(monkeypatch,oversize):
    from app.auto_review_repair import repair
    from app.rule_retry import verification_failure
    rules=[*RULES,'Сохраняй все условия. ' * 2000] if oversize=='rule' else RULES
    facts=[*FACTS,{'text':'Подтверждённое свойство. ' * 2000}] if oversize=='fact' else FACTS
    mock=AsyncMock();monkeypatch.setattr(services.ollama,'reply_variants',mock)
    p=SimpleNamespace(name='Синтетический товар',id='synthetic',category='Товар',brand='TEST')
    with pytest.raises(ReviewContextTooLarge) as err:
        asyncio.run(repair(review(LOW),p,rules,facts,lambda _: {'passed':False},generation_seconds=150,rejected={'text':'Старый ответ','issues':['Не отражено содержание']}))
    failure=verification_failure(err.value)
    assert not failure['retryable'] and failure['failure_code']=='context_limit'
    assert 'Полный контекст правил магазина и фактов' in failure['reason']
    mock.assert_not_awaited()


@pytest.mark.parametrize('text,rating,control',[
 ('Сначала сомневался, но пользоваться корпусом оказалось удобно.',5,'Здравствуйте! Спасибо за отзыв. Рады, что Вам удобно пользоваться корпусом. С уважением, Магазин ТЕСТ.'),
 ('Разочарован покупкой.',1,'Здравствуйте! Спасибо за отзыв. Нам жаль, что покупка Вас разочаровала. Если сможете, расскажите, что именно не оправдало ожиданий. С уважением, Магазин ТЕСТ.'),
])
def test_no_facet_textual_autonomous_generation_and_durable_stage_full_rules(monkeypatch,text,rating,control):
    seen=[]
    async def variants(messages, *args, **kwargs):
        seen.append(json.loads(messages[-1]['content']))
        return [control]
    monkeypatch.setattr(services.ollama,'reply_variants',variants)
    monkeypatch.setattr(services.ollama,'chat',AsyncMock(return_value=control))
    monkeypatch.setattr(services,'rule_reply',lambda *args:None)
    monkeypatch.setattr(services,'matching_owner_rules',lambda *args:RULES)
    monkeypatch.setattr(services,'review_verified_facts',lambda *args:FACTS)
    async def owner_check(reply,review,product,rules,facts,*a,**kw):
        assert rules==RULES and facts==FACTS
        assert kw['require_review_context'] is True
        return reply,{'checked':False,'passed':False,'continuation':True,'retryable':True,'issues':['Синтетическое ожидание проверки']}
    monkeypatch.setattr(services,'enforce_owner_rules',owner_check)
    with Session() as db:
        set_setting(db,'automation_schedule',{'enabled':True,'drafts_enabled':True,'autonomous_reviews':True})
        set_setting(db,'test_mode',True)
        db.add(Product(id='ordinary',name='Синтетический товар',brand='TEST'))
        db.flush()
        db.add(Review(id='ordinary-review',wb_review_id='ordinary-review',product_id='ordinary',text=text,rating=rating,marketplace='wb',**classify(text)))
        db.commit()
        asyncio.run(services.generate_draft(db,'ordinary-review',skip_existing=True))
    assert seen and seen[0]['buyer_message']==text and 'required_response_facets' not in seen[0]
    assert seen[0]['owner_rules']==RULES and seen[0]['verified_facts']==FACTS
    p=SimpleNamespace(name='Синтетический товар',id='ordinary',category='Товар')
    asyncio.run(feedback_repair.stage(review(text,rating),p,'Здравствуйте! Спасибо.',{'passed':False},RULES,FACTS,lambda _: {'passed':False},['Не учтено содержание'],'synthetic'))
    assert len(seen)==2 and seen[1]['buyer_message']==text
    assert seen[1]['owner_rules']==RULES and seen[1]['verified_facts']==FACTS
