"""Actual dispatcher with synthetic model stubs; no network or publication."""
import asyncio,json,re
from unittest.mock import AsyncMock
from types import SimpleNamespace
import pytest
from sqlalchemy import select
from app import services
from app.db import Product,Review,Memory,Session,Draft,Publication,set_setting
from app.safety import classify
from app.review_freeform import writing_system,writing_facets,repair_messages,invalid_fingerprint
from app.review_prompt_facets import response_facets,complete_review_messages,complete_text_review
from app.review_context import buyer_message
from app.reply_policy import analyze_customer_message,generation_policy
from app.reply_text_integrity import text_issues
from app.owner_reply_rules import matching_owner_rules
from app.owner_reply_policy import local_issues

LID='Крышка закрывается только с третьей попытки.'
PRAISE='Вещи в ящике теперь лежат отдельно, удобно находить мелочи.'
RULES=[
 'Допустимые приветствия: «Здравствуйте!» или «Добрый день!». Подпись: «С уважением, Магазин ТЕСТ.». Обращайся на Вы.',
 'На продуктовую жалобу отвечай по конкретному товару, не придумывай причину или обещание.',
 'Если подтверждённой рекомендации нет, предложи написать продавцу в чате и уточнить конкретный недостающий факт. Не отправляй в поддержку площадки без случая доставки или получения.',
 'Поблагодари один раз, не переписывай весь отзыв. Учитывай все названные замечания и достоинства. Не обещай замену, возврат или компенсацию.',
]
FACT={'kind':'attribute','verification_status':'VERIFIED','source':'Карточка товара','text':'Корпус серого цвета. Внешний вид проверяется при получении.'}
INSTRUCTION={'kind':'instruction','source_type':'manufacturer','verification_status':'VERIFIED','source':'https://example.invalid/instruction','manufacturer_article':'T-1','text':'Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края. Не применяйте силу.'}
BAD='Здравствуйте! Крышка закрывается только с третьей попытки. Внешний вид товара проверен при получении. Подготовьте самостоятельный ответ по актуальным правилам магазина.'
REPEAT='Здравствуйте! Спасибо за обратную связь. Крышка закрывается только с третьей попытки — это немного неудобно, но мы понимаем, что это может быть связано с особенностями модели. Внешний вид товара проверен при получении, как указано в карточке товара. Если у вас есть дополнительные замечания или вопросы, пожалуйста, дайте знать. Спасибо, что обращаетесь к нам.'
GOOD='Здравствуйте! Спасибо за отзыв. Нам жаль, что закрывание крышки вызывает затруднения. Пожалуйста, напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. Так мы сможем разобраться в ситуации.\nС уважением, Магазин ТЕСТ.'
GOOD_PRAISE='Здравствуйте! Благодарим за отзыв! Здорово, когда нужные вещи легко находить. Рады, что органайзер пригодился!\nС уважением, Магазин ТЕСТ.'

def setup(db,text=LID,rating=1,market='wb',facts=None):
    f=[FACT] if facts is None else facts
    p=Product(id='p',name='Синтетический органайзер',category='Тест',brand='TEST',part_number='T-1',facts=f,marketplace=market)
    db.add(p);db.flush()
    r=Review(id='r',wb_review_id='r',product_id='p',marketplace=market,rating=rating,text=text,sections={},**classify(text,'Тест'))
    db.add(r)
    for i,rule in enumerate(RULES):
        db.add(Memory(id=f'm{i}',scope='global',kind='REVIEW_RULE',text=rule))
    set_setting(db,'official_domain:p','example.invalid')
    set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',False)
    set_setting(db,'automation_schedule',{'autonomous_reviews':True,'enabled':True,'drafts_enabled':True,'publication_markets':{'wb':True,'ozon':True,'yandex':False}})
    db.commit()
    assert matching_owner_rules(db,p)==RULES and services.review_verified_facts(db,r,p,RULES)==f
    return p,r,f

def mock_model(monkeypatch,initial,repairs):
    writer=AsyncMock(return_value=[initial]);repair=AsyncMock(side_effect=repairs)
    owner=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(services.ollama,'reply_variants',writer)
    monkeypatch.setattr(services.ollama,'chat',repair)
    monkeypatch.setattr(services.ollama,'structured',owner)
    async def forbidden(*args,**kwargs):raise AssertionError('No external network in synthetic test')
    monkeypatch.setattr('app.security.guard.request',forbidden)
    return writer,repair,owner

def assert_complete_prompt(messages,r,f):
    body=json.loads(messages[1]['content'])
    assert body['buyer_message']==buyer_message(r)
    assert body['owner_rules']==RULES and body['verified_facts']==f
    assert 'не доказывают' in messages[0]['content']
    assert 'не произноси owner_edit_instruction' in messages[0]['content']
    return body

def test_actual_natural_negative_repeated_invalid_stops_before_wasted_repairs(monkeypatch):
    writer,repair,owner=mock_model(monkeypatch,BAD,[REPEAT,REPEAT])
    with Session() as db:
        p,r,f=setup(db)
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        assert writer.await_count==1 and repair.await_count==2
        body=assert_complete_prompt(writer.call_args.args[0],r,f)
        assert not body['owner_edit_instruction'] and 'чат продавца' in body['owner_supported_seller_contact']
        for call in repair.call_args_list:
            messages=call.args[0];assert_complete_prompt(messages,r,f)
            assert all(m['role']!='assistant' for m in messages)
            assert REPEAT not in messages[-1]['content'] and BAD not in messages[-1]['content']
            assert 'Предыдущая заготовка отклонена' in messages[-1]['content']
        assert d.quality['timing']['repeated_invalid_stop']
        assert not d.quality['passed'] and not d.quality.get('delivery_evidence_key')
        assert r.status=='manual_review' and not r.is_answered and not db.scalar(select(Publication))

def test_distinct_invalid_repairs_retain_attempts_and_good_final_proof(monkeypatch):
    writer,repair,owner=mock_model(monkeypatch,BAD,[REPEAT,REPEAT.replace('немного неудобно','неудобство'),GOOD])
    with Session() as db:
        p,r,f=setup(db)
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        assert writer.await_count==1 and repair.await_count==3
        assert d.text==GOOD and not d.quality['timing'].get('repeated_invalid_stop')
        # Ordinary autonomous complete context may be deferred, never proof
        # from a stub or a different text.
        if d.quality.get('passed'):assert d.quality.get('delivery_evidence_key')
        assert local_issues(d.text,RULES,r)==[] and services.assess_reply(r,p,d.text,f)['passed']
        assert not r.is_answered and not db.scalar(select(Publication))

def test_known_exact_bad_language_does_not_pass_narrow_text_guard():
    assert any('служебную инструкцию' in v for v in text_issues(BAD))
    assert any('английские обращения' in v for v in text_issues('Здравствуйте! Напишите, please.'))
    assert not text_issues('Здравствуйте! Спасибо за отзыв о бренде SONAX и детали T-1.')

def test_fingerprint_equal_only_same_normalized_text_and_defect_set():
    assert invalid_fingerprint('Ответ  с\nошибкой',['b','a'])==invalid_fingerprint('Ответ с ошибкой',['a','b','a'])
    assert invalid_fingerprint('Ответ с ошибкой',['a'])!=invalid_fingerprint('Ответ с ошибкой',['b'])
    assert invalid_fingerprint('Ответ с новой ошибкой',['a'])!=invalid_fingerprint('Ответ с ошибкой',['a'])
    assert invalid_fingerprint('', ['a']) is None and invalid_fingerprint('Ответ',[]) is None

def test_positive_focus_all_facts_and_rules_no_unrelated_contact():
    with Session() as db:
        p,r,f=setup(db,PRAISE,5,'ozon')
        a=analyze_customer_message(r.text,r.rating)
        facets=writing_facets(r,p,f,response_facets(r,a))
        msg=complete_review_messages(writing_system(generation_policy(),a),{'buyer_message':r.text},RULES,f,facets,require_complete=True)
        body=json.loads(msg[1]['content'])
        assert body['owner_rules']==RULES and body['verified_facts']==f
        assert 'На похвалу откликнись своими словами' in msg[0]['content']
        assert 'owner_supported_seller_contact' not in body and 'direct_instruction_records' not in body
        assert not text_issues(GOOD_PRAISE)

def test_fact_direction_and_dedup_hint_is_exact_and_unknown_instruction_no_generic_chat():
    with Session() as db:
        p,r,_=setup(db)
        f=[FACT,FACT,INSTRUCTION]
        facets=writing_facets(r,p,f,{})
        msg=complete_review_messages(writing_system(generation_policy(),analyze_customer_message(r.text,r.rating)),{'buyer_message':r.text},RULES,f,facets,require_complete=True)
        body=json.loads(msg[1]['content'])
        assert body['direct_instruction_records']==[2] and body['verified_facts']==[FACT,INSTRUCTION]
        assert 'owner_supported_seller_contact' not in body
        unknown={**INSTRUCTION,'text':'Для открытия крышки нажмите на выступ.'}
        assert writing_facets(r,p,[unknown],{})=={}

@pytest.mark.parametrize('bad_text,guess',[('Крышка заедает.','Крышка заедает.'),('Если крышка закрывается туго, что делать?','Крышка закрывается туго')])
def test_unmatched_cannot_invent_specific_contact(bad_text,guess):
    with Session() as db:
        p,r,f=setup(db,bad_text)
        assert 'owner_supported_seller_contact' not in writing_facets(r,p,f,{})

@pytest.mark.parametrize('text',[
    'Ручка не шатается.',
    'Ручка у другого товара шатается.',
    'Раньше ручка шаталась, теперь всё нормально.',
    'Ручка шатается.',
    'По словам продавца ручка шатается.',
    'Ручка шаталась, но сейчас исправили.',
    'Крепление не люфтит.',
    'Друг сказал, что ручка шатается.',
    'Ручка не шатается, но товар плохой.',
    'Ручка шатается?',
])
def test_unreviewed_handle_regular_writer_no_unproven_clarification_or_fact_hint(text):
    with Session() as db:
        p,r,f=setup(db,text)
        handle_fact={**INSTRUCTION,'text':'Для крепления ручки проверьте винт.'}
        assert 'owner_supported_seller_contact' not in writing_facets(r,p,[],{})
        assert 'direct_instruction_records' not in writing_facets(r,p,[handle_fact],{})
