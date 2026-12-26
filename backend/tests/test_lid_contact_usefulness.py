"""Known real-model false pass: missing seller chat on exact closure complaint."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import select
from app import services
from app.db import Product,Review,Memory,Session,Draft,Action,Publication,VerifiedReplyContext,set_setting
from app.safety import classify
from app.lid_contact_guard import ISSUE,issues,required,candidate_scope
from app.owner_reply_policy import fingerprint,enforce_owner_rules,saved_rule_quality
from app.review_context import context_proof
from app.review_autonomy import record_evidence,delivery_issue,CONTENT_STALE
from app.review_action_cards import OWNER_APPROVED_CLOSURE_CHAT,OWNER_APPROVED_CLOSURE_PREFIX,OWNER_APPROVED_CLOSURE_INSTRUCTION

LID='Крышка закрывается только с третьей попытки.'
RULES=[
 'Допустимые приветствия: «Здравствуйте!» или «Добрый день!». Подпись: «С уважением, Магазин ТЕСТ.». Обращайся на Вы.',
 'На продуктовую жалобу отвечай по конкретному товару, не придумывай причину или обещание.',
 'Если подтверждённой рекомендации нет, предложи написать продавцу в чате и уточнить конкретный недостающий факт.'
]
FACT={'kind':'attribute','verification_status':'VERIFIED','source':'Карточка товара','text':'Корпус серого цвета. Внешний вид проверяется при получении.'}
INSTRUCTION={'kind':'instruction','source_type':'manufacturer','verification_status':'VERIFIED','source':'https://example.invalid/instruction','manufacturer_article':'T-1','text':'Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края. Не применяйте силу.'}
PRODUCT=SimpleNamespace(name='Синтетический органайзер',category='Тест',brand='TEST',part_number='T-1',facts=[])
ACTUAL_BAD='Здравствуйте! Благодарим за отзыв. Крышка закрывается только с третьей попытки — нам жаль, что это происходит. Пожалуйста, уточните, остаётся ли крышка закрытой после удачной попытки или снова открывается.\nС уважением, Магазин ТЕСТ.'
PREFIX='Здравствуйте! Спасибо за отзыв. Нам жаль, что закрывание крышки вызывает затруднения. '
SIGNED='\nС уважением, Магазин ТЕСТ.'
B_GOOD='Здравствуйте! '+OWNER_APPROVED_CLOSURE_PREFIX+OWNER_APPROVED_CLOSURE_CHAT+SIGNED
A_GOOD='Здравствуйте! Спасибо, что сообщили. Приносим извинения за неудобство при закрывании крышки. '+OWNER_APPROVED_CLOSURE_CHAT+SIGNED

def review(text=LID,rating=1,market='wb',**values):
    return SimpleNamespace(text=text,rating=rating,marketplace=market,sections={},**{**classify(text,'Тест'),**values})

@pytest.mark.parametrize('market',['wb','ozon'])
@pytest.mark.parametrize('answer',[
    ACTUAL_BAD,
    PREFIX+'Напишите нам в чат продавца.'+SIGNED,
    PREFIX+'Напишите нам в чат продавца и уточните, сколько попыток пришлось сделать.'+SIGNED,
    PREFIX+'Напишите нам в чат продавца и уточните, открывается ли крышка свободно.'+SIGNED,
    PREFIX+'Если останется вопрос, напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки.'+SIGNED,
    PREFIX+'Не пишите продавцу в чат. Уточните, остаётся ли крышка закрытой после удачной попытки.'+SIGNED,
    PREFIX+'Напишите в чат продавца, не уточняйте, остаётся ли крышка закрытой после удачной попытки.'+SIGNED,
    PREFIX+'Пример: «Напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки.»'+SIGNED,
    PREFIX+'Напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. Обратитесь в официальную поддержку маркетплейса.'+SIGNED,
    PREFIX+'Напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. Сообщите, сколько попыток пришлось сделать.'+SIGNED,
    PREFIX+'Напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. Не пишите в чат продавца.'+SIGNED,
    PREFIX+'Напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. Мы исправим проблему.'+SIGNED,
])
def test_bad_exact_lid_answer_never_approved(market,answer):
    r=review(market=market)
    assert required(r,PRODUCT,[FACT])
    assert issues(r,PRODUCT,[FACT],answer)==[ISSUE]
    assert ISSUE in services.assess_reply(r,PRODUCT,answer,[FACT])['issues']

@pytest.mark.parametrize('answer',[
    A_GOOD,B_GOOD,
    PREFIX+'Напишите продавцу в чат, пожалуйста: после удачной попытки крышка остаётся закрытой или снова открывается?'+SIGNED,
    PREFIX+'Пожалуйста, напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после того, как удалось её защёлкнуть.'+SIGNED,
    PREFIX+'Напишите продавцу в чат. Уточните, держится ли крышка в закрытом положении после успешной попытки.'+SIGNED,
])
def test_exact_approved_and_natural_paraphrases_still_valid(answer):
    r=review()
    assert required(r,PRODUCT,[FACT]) and issues(r,PRODUCT,[FACT],answer)==[]
    assert services.assess_reply(r,PRODUCT,answer,[FACT])['passed']

@pytest.mark.parametrize('buyer,rating,market',[
    ('Крышка открывается с трудом.',1,'wb'),
    ('Крышка заедает.',1,'wb'),
    ('Ручка у органайзера шатается.',1,'wb'),
    ('Крышка закрывается туго и открывается с трудом.',1,'wb'),
    ('Крышка закрывалась туго, но теперь работает нормально.',1,'wb'),
    ('Крышка закрывается туго, но это не про мой товар.',1,'wb'),
    ('Если крышка закрывается туго, что делать?',1,'wb'),
    ('Крышка закрывается с трудом и остается закрытой.',1,'wb'),
    (LID,1,'yandex'),
    (LID,5,'wb'),
])
def test_other_unknown_or_already_known_context_unchanged(buyer,rating,market):
    r=review(buyer,rating,market)
    assert not candidate_scope(r)
    assert not issues(r,PRODUCT,[FACT],ACTUAL_BAD)

@pytest.mark.parametrize('facts',[
    None,[INSTRUCTION],[{**INSTRUCTION,'manufacturer_article':'OTHER'}],
    [{**FACT,'text':'Инструкция по применению: нажмите на оба края.'}],
])
def test_current_verified_or_unknown_remedy_never_forces_chat(facts):
    r=review()
    assert not required(r,PRODUCT,facts)
    assert not issues(r,PRODUCT,facts,ACTUAL_BAD)

def test_confirmed_exact_instruction_direct_reply_not_forced_to_chat():
    r=review()
    answer=PREFIX+OWNER_APPROVED_CLOSURE_INSTRUCTION+SIGNED
    assert not issues(r,PRODUCT,[INSTRUCTION],answer)

def prior(r,answer):
    return {'checked':True,'passed':True,'issues':[],'violations':[],'fingerprint':fingerprint(RULES),
            'review_context_proof':context_proof(r,answer),'verification_method':'model'}

def test_old_proof_and_actual_check_only_veto_before_model(monkeypatch):
    judge=AsyncMock(side_effect=AssertionError('No model verification on a known defect'))
    monkeypatch.setattr(services.ollama,'structured',judge)
    r=review();p=PRODUCT;f=[FACT]
    out,verdict=asyncio.run(enforce_owner_rules(ACTUAL_BAD,r,p,RULES,f,lambda t:services.assess_reply(r,p,t,f),
        check_only=True,force_full_rule_model=True,require_review_context=True))
    assert out==ACTUAL_BAD and not verdict['passed'] and ISSUE in verdict['violations']
    assert not judge.called and not verdict.get('review_context_proof')
    q={'passed':True,'owner_rules':prior(r,ACTUAL_BAD),'delivery_evidence_key':'old'}
    assert not record_evidence(q,r,p,RULES,f,ACTUAL_BAD)['passed'] and 'delivery_evidence_key' not in q
    assert ISSUE in q['text_issues']
    d=SimpleNamespace(text=ACTUAL_BAD,quality=q,model='model')
    assert delivery_issue(r,p,d,RULES,f,{})==CONTENT_STALE

def setup(db,answer=ACTUAL_BAD,facts=None):
    f=[FACT] if facts is None else facts
    p=Product(id='p',name='Синтетический органайзер',category='Тест',brand='TEST',part_number='T-1',facts=f)
    db.add(p);db.flush()
    r=Review(id='r',wb_review_id='r',product_id='p',text=LID,rating=1,marketplace='wb',sections={},status='draft_ready',**classify(LID,'Тест'))
    db.add(r);db.flush()
    d=Draft(id='d',review_id='r',text=answer,original=answer,model='model',revision=1,quality={'passed':True,'owner_rules':prior(r,answer),'delivery_evidence_key':'old'})
    db.add(d)
    for i,rule in enumerate(RULES):db.add(Memory(id=f'm{i}',scope='global',kind='REVIEW_RULE',text=rule))
    set_setting(db,'official_domain:p','example.invalid');set_setting(db,'test_mode',True);db.commit()
    assert services.review_verified_facts(db,r,p,RULES)==f
    return r,p,d,f

def test_manual_propose_bulk_override_egress_and_learning_blocked(monkeypatch):
    from app.bulk_publication import owner_review_reason
    from app.learned_reply_templates import remember_template,load_template,context_key
    from app.verified_reply_library import remember
    async def forbidden(*args,**kwargs):raise AssertionError('no external egress')
    monkeypatch.setattr('app.integrations.guard.request',forbidden)
    with Session() as db:
        r,p,d,f=setup(db)
        assert owner_review_reason(db,r,d,RULES)=='content_check'
        with pytest.raises(ValueError,match='Ответ не соответствует отзыву'):
            services.propose_publish(db,[r.id])
        db.rollback()
        assert not remember_template(db,r,p,RULES,f,d)
        assert not db.scalar(select(VerifiedReplyContext))
        # Historical unsafe exact library entry cannot load even if a caller
        # erroneously reports pass rather than performing real assessment.
        key=context_key(r,p,RULES,f)
        assert key
        remember(db,key,'exact',ACTUAL_BAD,prior(r,ACTUAL_BAD),source=r.id,marketplace='wb')
        assert db.scalar(select(VerifiedReplyContext))
        assert load_template(db,r,p,RULES,f,lambda _: {'passed':True},exact_answer=ACTUAL_BAD) is None
        # Previously proposed action and a forged/overridden owner approval
        # cannot bypass the current final fact-aware check.
        db.add(Action(id='old',kind='publish',payload={'test_mode':True,'bulk_parent':'synthetic',
            'items':[{'review_id':r.id,'draft_id':d.id,'revision':d.revision,'text':d.text,'kind':'review','manual':False,'rating':1}]}))
        db.commit()
        monkeypatch.setattr('app.bulk_publication.owner_approved_item',lambda *a,**kw:True)
        with pytest.raises(ValueError,match='Ответ не соответствует отзыву'):
            asyncio.run(services.confirm_action(db,'old',bulk_approval='synthetic'))
        db.rollback()
        assert db.get(Action,'old').status=='pending' and not db.scalar(select(Publication))
        assert not db.get(Review,r.id).is_answered

def test_approved_B_keeps_current_checks_not_automatic_approval(monkeypatch):
    from app.bulk_publication import owner_review_reason
    with Session() as db:
        r,p,d,f=setup(db,B_GOOD)
        # New guard itself does not grant a verdict or proof. Existing prior
        # synthetic proof remains subject to ordinary owner checks.
        assert not issues(r,p,f,B_GOOD)
        assert owner_review_reason(db,r,d,RULES)==''
        assert services.assess_reply(r,p,B_GOOD,f)['passed']
        assert not db.scalar(select(Publication))

def test_approved_B_still_requires_exact_current_model_proof(monkeypatch):
    from app.editorial_trial import full_card_proof
    judge=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(services.ollama,'structured',judge)
    r=review();p=PRODUCT;f=[FACT]
    out,verdict=asyncio.run(enforce_owner_rules(B_GOOD,r,p,RULES,f,lambda t:services.assess_reply(r,p,t,f),
        check_only=True,force_full_rule_model=True,require_review_context=True))
    assert out==B_GOOD and judge.await_count>=1
    assert full_card_proof({'owner_rules':verdict},r,p,RULES,f,B_GOOD)
    q={'passed':True,'owner_rules':verdict}
    assert record_evidence(q,r,p,RULES,f,B_GOOD).get('delivery_evidence_key')

def test_actual_dispatcher_rejects_lid_false_pass_then_verifies_corrected_answer(monkeypatch):
    writer=AsyncMock(return_value=[ACTUAL_BAD])
    repair=AsyncMock(return_value=B_GOOD)
    judge=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(services.ollama,'reply_variants',writer)
    monkeypatch.setattr(services.ollama,'chat',repair)
    monkeypatch.setattr(services.ollama,'structured',judge)
    async def forbidden(*args,**kwargs):raise AssertionError('no external egress')
    monkeypatch.setattr('app.integrations.guard.request',forbidden)
    with Session() as db:
        r,p,d,f=setup(db)
        db.delete(d);r.status='unanswered';db.commit()
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        assert writer.await_count==1 and repair.await_count==1
        assert d.text==B_GOOD and services.assess_reply(r,p,B_GOOD,f)['passed']
        assert ISSUE in repair.call_args.args[0][-1]['content']
        assert not db.scalar(select(Publication)) and not r.is_answered
        if d.quality.get('passed'):assert judge.await_count>=1 and d.quality.get('delivery_evidence_key')
        else:assert not d.quality.get('delivery_evidence_key')

@pytest.mark.parametrize('wrapped',[
    "Пример: 'Проверка. "+OWNER_APPROVED_CLOSURE_CHAT+" Это цитата'.",
    'Пример: „Проверка. '+OWNER_APPROVED_CLOSURE_CHAT+' Это цитата“.',
    'Пример: «Проверка. '+OWNER_APPROVED_CLOSURE_CHAT,
    'Пример: "Проверка. '+OWNER_APPROVED_CLOSURE_CHAT,
    'Пример: ‘Проверка. '+OWNER_APPROVED_CLOSURE_CHAT+' Это цитата’.',
    'При необходимости. '+OWNER_APPROVED_CLOSURE_CHAT,
    'Покупатель написал. '+OWNER_APPROVED_CLOSURE_CHAT,
    'Пример ответа. '+OWNER_APPROVED_CLOSURE_CHAT,
])
def test_quoted_example_and_hypothetical_request_is_not_actual_contact(wrapped):
    r=review()
    answer=PREFIX+wrapped+SIGNED
    assert issues(r,PRODUCT,[FACT],answer)==[ISSUE]
    assert not services.assess_reply(r,PRODUCT,answer,[FACT])['passed']

@pytest.mark.parametrize('cancellation',[
    'Не надо писать в чат продавца.',
    'Не стоит писать в чат продавца.',
    'Не следует писать продавцу в чат.',
    'Писать продавцу в чат не нужно.',
    'Но писать в чат продавца не нужно.',
    'В чат продавца обращаться не надо.',
    'Не нужно обращаться в чат продавца.',
])
def test_later_explicit_cancellation_invalidates_linked_actual_request(cancellation):
    r=review()
    answer=PREFIX+OWNER_APPROVED_CLOSURE_CHAT+' '+cancellation+SIGNED
    assert issues(r,PRODUCT,[FACT],answer)==[ISSUE]
    assert not services.assess_reply(r,PRODUCT,answer,[FACT])['passed']

@pytest.mark.parametrize('addition',[
    'Не надо разбирать механизм.',
    'Не стоит прилагать усилие.',
    'Не нужно повторно описывать уже указанное неудобство.',
    'Не нужно писать в чат продавца номер заказа.',
    'Слова «Не стоит писать в чат продавца» не являются нашей рекомендацией.',
])
def test_unrelated_or_quoted_negation_not_actual_cancellation(addition):
    r=review()
    answer=PREFIX+OWNER_APPROVED_CLOSURE_CHAT+' '+addition+SIGNED
    assert not issues(r,PRODUCT,[FACT],answer)

@pytest.mark.parametrize('phrasing',[
    'Напишите нам в чате продавца и уточните, остаётся ли крышка закрытой после удачной попытки.',
    'Напишите нам в чат продавца, пожалуйста, и уточните, остаётся ли крышка закрытой после удачной попытки.',
    'Напишите продавцу в чат, чтобы уточнить, остаётся ли крышка закрытой после удачной попытки.',
    'Напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после успешного закрытия.',
])
def test_reviewed_finite_natural_linked_variants(phrasing):
    r=review()
    answer=PREFIX+phrasing+SIGNED
    assert not issues(r,PRODUCT,[FACT],answer)
    assert services.assess_reply(r,PRODUCT,answer,[FACT])['passed']
    assert issues(r,PRODUCT,[FACT],PREFIX+'Пример: «Проверка. '+phrasing+'»'+SIGNED)
    assert issues(r,PRODUCT,[FACT],answer+' Не стоит писать в чат продавца.')

def test_pending_review_context_does_not_infer_missing_fact():
    from app.review_context import context_current
    r=review()
    old=prior(r,B_GOOD)
    r.sections={'_context_pending':True}
    assert not context_current(r,B_GOOD,old)
    assert not candidate_scope(r)
    assert not required(r,PRODUCT,[FACT])
    assert not issues(r,PRODUCT,[FACT],ACTUAL_BAD)
