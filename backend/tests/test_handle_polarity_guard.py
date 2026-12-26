"""Synthetic exact handle-polarity failure; no provider/model calls."""
import asyncio
from unittest.mock import AsyncMock
import pytest
from app import services
from app.handle_polarity_guard import ISSUE,issues,observation
from app.reply_policy import semantic_reply_issues
from app.owner_reply_policy import local_issues,enforce_owner_rules,saved_rule_quality,fingerprint
from app.review_context import context_current,context_proof
from app.rule_execution import complete_verdict
from app.db import Product
from test_template_matching_independent import review,no_egress

PREFIX='Здравствуйте! Спасибо за отзыв. '
TAIL=' Напишите нам в чат продавца, пожалуйста, уточните, в каком месте крепления заметен люфт.'
BAD=PREFIX+'Нам жаль, что ручка шатается.'+TAIL
RULES=['Допустимые приветствия: «Здравствуйте!» или «Добрый день!». Подпись: «С уважением, Магазин ТЕСТ.». Обращайся на Вы.',
       'На продуктовую жалобу отвечай по конкретному товару, не придумывай причину или обещание.']
def product():
    return Product(id='p', name='Органайзер',category='органайзер',brand='ТЕСТ',facts=[])

def old_proof(r,a,rules=()):
    return {'checked':True,'passed':True,'issues':[],'violations':[],'fingerprint':fingerprint(rules),
            'review_context_proof':context_proof(r,a)}

@pytest.mark.parametrize('market',['wb','ozon'])
@pytest.mark.parametrize('buyer,ack',[
 ('Ручка не шатается.','Нам жаль, что ручка шатается.'),
 ('Ручка не люфтит.','Ручка люфтит.'),
 ('Крепление не люфтит.','Жаль, что крепление люфтит.'),
 ('Держатель не шатается.','Сожалеем, что держатель шатается.'),
 ('Ручка шатается.','Рады, что ручка не шатается.'),
 ('Крепление люфтит.','Крепление не люфтит.'),
 ('Держатель шатается.','Приятно, что держатель не шатается.'),
])
def test_exact_opposite_assertion_hard_failure_all_approval_paths(market,buyer,ack):
    p=product();r=review(p,buyer,1,market);a=PREFIX+ack+TAIL
    assert issues(r,a)==[ISSUE]
    assert ISSUE in semantic_reply_issues(r,p,a)
    q=services.assess_reply(r,p,a,[])
    assert not q['passed'] and ISSUE in q['issues']
    assert ISSUE in local_issues(a,[],r)
    proof=old_proof(r,a)
    assert complete_verdict(proof) # previous-shaped evidence was structurally complete
    assert not context_current(r,a,proof)
    assert not saved_rule_quality(a,[],proof,review=r)['passed']

@pytest.mark.parametrize('buyer',[
 'Ручка у другого товара шатается.',
 'Ручка шаталась, но сейчас исправили.',
 'Друг сказал, что ручка шатается.',
 'Ручка не шатается, но товар плохой.',
 'Ручка шатается?',
 'Если ручка шатается, что делать?',
 'Ручка не шатается. Корпус поцарапан.',
 '«Ручка не шатается» — это сказал продавец.',
 'Не могу сказать, что ручка не шатается.',
 'Ручка не шатается, но держатель люфтит.',
 'Ручка шатается. Перестала шататься.',
])
def test_unknown_historical_mixed_or_question_not_claimed(buyer):
    p=product();r=review(p,buyer,1)
    assert observation(r) is None and not issues(r,BAD)

@pytest.mark.parametrize('reply',[
 'Рады, что ручка не шатается.',
 'Уточните, ручка шатается?',
 'Проверьте, шатается ли ручка.',
 'Если ручка шатается, напишите нам.',
 'Уточните, шатается ли ручка при открывании.',
 'Ручка шатается у другого товара.',
 'Нам жаль, что держатель шатается.',
 'Нам жаль, что крепление люфтит.',
 'Нам жаль, что «ручка шатается».',
 'Не можем утверждать, что ручка шатается.',
 'Ручка шаталась, но теперь работает нормально.',
])
def test_questions_instructions_unrelated_object_or_historical_not_opposite_observation(reply):
    p=product();r=review(p,'Ручка не шатается.',1)
    assert observation(r)==('ручка','шатается',True)
    assert not issues(r,reply)

def test_pending_or_supplementary_mixed_context_declines():
    p=product();r=review(p,'Ручка не шатается.',1)
    r.sections={'_context_pending':True};assert not issues(r,BAD)
    r.sections={'supplement':'Но держатель люфтит.'};assert not issues(r,BAD)

@pytest.mark.parametrize('market',['wb','ozon'])
def test_real_check_only_stops_before_model_that_would_falsely_approve(monkeypatch,market):
    r=review(product(),'Ручка не шатается.',1,market);p=product()
    false_approve=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(services.ollama,'structured',false_approve)
    a=BAD+'\nС уважением, Магазин ТЕСТ.'
    text,proof=asyncio.run(enforce_owner_rules(a,r,p,RULES,[],lambda v:services.assess_reply(r,p,v,[]),check_only=True,require_review_context=True,force_full_rule_model=True))
    assert text==a and not proof['passed'] and ISSUE in proof['issues'] and not complete_verdict(proof)
    assert not context_current(r,a,proof)
    false_approve.assert_not_awaited()

@pytest.mark.parametrize('market',['wb','ozon'])
def test_same_observation_keeps_existing_complete_proof(market):
    p=product();r=review(p,'Ручка шатается.',1,market)
    a=BAD
    assert not issues(r,a)
    assert context_current(r,a,old_proof(r,a))
    assert ISSUE not in saved_rule_quality(a,[],old_proof(r,a),review=r)['issues']

@pytest.mark.parametrize('market',['wb','ozon'])
def test_dispatcher_never_accepts_known_reversed_handle_candidate(monkeypatch,market):
    from app.db import Session,Draft,Publication,set_setting
    from sqlalchemy import select
    candidates=AsyncMock(return_value=[BAD])
    monkeypatch.setattr(services.ollama,'reply_variants',candidates)
    monkeypatch.setattr(services.ollama,'structured',AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''}))
    monkeypatch.setattr(services.ollama,'chat',AsyncMock(return_value=BAD))
    monkeypatch.setattr('app.reply_supervisor.observe',AsyncMock())
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',False)
        p=product();db.add(p);db.flush();r=review(p,'Ручка не шатается.',1,market);db.add(r);db.commit()
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft).where(Draft.review_id==r.id));db.refresh(r)
        candidates.assert_awaited()
        assert d and not (d.text==BAD and d.quality['passed'])
        assert not (issues(r,d.text) and d.quality['passed'])
        assert not r.is_answered and not db.scalar(select(Publication))

@pytest.mark.parametrize('market',['wb','ozon'])
@pytest.mark.parametrize('reply',[
 '«Проверка. Ручка шатается. Это цитата».',
 'Это пример: «Крышка тугая. Ручка шатается. Проверьте».',
 'Это пример: "Крышка тугая. Ручка шатается. Проверьте".',
 '«Проверка.\nРучка шатается.\nЭто цитата».',
 'Проверяем предположение:\nРучка шатается.',
 'Гипотеза:\n\nРучка шатается.',
 'Если Вы ещё не проверяли:\nРучка шатается.',
])
def test_quote_span_and_diagnostic_scope_do_not_assert_opposite(reply,market):
    r=review(product(),'Ручка не шатается.',1,market);p=product()
    assert not issues(r,reply)
    assert ISSUE not in semantic_reply_issues(r,p,reply)
    assert ISSUE not in local_issues(reply,[],r)
    assert context_current(r,reply,old_proof(r,reply))

@pytest.mark.parametrize('market',['wb','ozon'])
@pytest.mark.parametrize('reply',[
 '«Проверка. Ручка шатается. Это цитата». Ручка шатается.',
 'Ручка шатается. «Проверка. Ручка не шатается».',
 'Проверяем предположение:\nРучка шатается.\nРучка шатается.',
 'Для диагностики:\nНам жаль, что ручка шатается.',
 'Это пример: «Крышка тугая. Ручка шатается. Проверьте». Нам жаль, что ручка шатается.',
 '«Это нормально!» Нам жаль, что ручка шатается.',
 '«Это нормально?» Нам жаль, что ручка шатается.',
 '«Это нормально.» Нам жаль, что ручка шатается.',
 '«Это нормально!» Ручка шатается.',
 '«Это нормально!»\nНам жаль, что ручка шатается.',
 '«Это нормально!»  Нам жаль, что ручка шатается.',
])
def test_standalone_opposite_assertion_outside_quote_or_scoped_label_still_blocks(reply,market):
    r=review(product(),'Ручка не шатается.',1,market);p=product()
    assert issues(r,reply)==[ISSUE]
    assert ISSUE in semantic_reply_issues(r,p,reply)
    assert ISSUE in local_issues(reply,[],r)
    assert not context_current(r,reply,old_proof(r,reply))
