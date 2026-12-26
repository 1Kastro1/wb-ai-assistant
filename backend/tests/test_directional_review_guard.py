"""Synthetic exact reversal from actual failed model checker; no external calls."""
import asyncio
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import select
from app import services
from app.directional_review_guard import ISSUE,issues,buyer_directions
from app.reply_policy import semantic_reply_issues
from app.owner_reply_policy import local_issues,enforce_owner_rules,saved_rule_quality,fingerprint
from app.review_context import context_current,context_proof
from app.rule_execution import complete_verdict
from app.db import Session,Draft,set_setting
from test_template_matching_independent import product,review,no_egress

CLOSE='Крышка закрывается только с третьей попытки.'
OPEN='Крышка открывается с трудом.'
PREFIX='Здравствуйте! Спасибо за отзыв. '
TAIL=' Пожалуйста, напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. Так мы сможем разобраться в ситуации.\nС уважением, Магазин ТЕСТ.'
GOOD=PREFIX+'Нам жаль, что закрывание крышки вызывает затруднения.'+TAIL
BAD=PREFIX+'Нам жаль, что открывание крышки вызывает затруднения.'+TAIL
RULES=['Допустимые приветствия: «Здравствуйте!» или «Добрый день!». Подпись: «С уважением, Магазин ТЕСТ.». Обращайся на Вы.',
       'На продуктовую жалобу отвечай по конкретному товару, не придумывай причину или обещание.']

@pytest.mark.parametrize('market',['wb','ozon','yandex'])
@pytest.mark.parametrize('buyer,ack',[(CLOSE,'Нам жаль, что открывание крышки вызывает затруднения.'),
 (CLOSE,'Приносим извинения за трудности при открывании крышки.'),
 (CLOSE,'Сожалеем, что крышка не открывается.'),
 (CLOSE,'Нам жаль, что открытие крышки вызывает затруднения.'),
 (CLOSE,'Сожалеем о трудностях при открытии крышки.'),
 ('Крышку приходится закрывать несколько раз.','Сожалеем, что у Вас возникли трудности при открытии крышки.'),
 (CLOSE,'Сожалеем, что крышка не открывается\n'),
 ('Крышку трудно закрыть.','Сожалеем, что крышка туго открывается.'),
 (OPEN,'Нам жаль, что закрывание крышки вызывает затруднения.'),
 ('Не получается открыть крышку.','Извините за неудобство при закрывании крышки.'),
 ('Крышка не закрывается. Коробка помята.','Нам жаль, что открывание крышки вызывает затруднения.'),
 ('Товар хороший. Крышка туго закрывается.','Сожалеем, что возникли трудности с открыванием крышки.')])
def test_exact_opposite_affirmative_acknowledgment_is_hard_failure(market,buyer,ack):
    p=product();r=review(p,buyer,2,market);answer=PREFIX+ack+TAIL
    assert issues(r,answer)==[ISSUE]
    assert ISSUE in semantic_reply_issues(r,p,answer)
    q=services.assess_reply(r,p,answer,[])
    assert not q['passed'] and ISSUE in q['issues']
    assert ISSUE in local_issues(answer,RULES,r)

@pytest.mark.parametrize('buyer,answer',[(CLOSE,GOOD),(OPEN,PREFIX+'Нам жаль, что открывание крышки вызывает затруднения.'+TAIL),
 (CLOSE,GOOD+' При открывании крышки следуйте подтверждённой инструкции.'),
 (CLOSE,GOOD+' Для проверки: крышка открывается свободно или тоже туго?'),
 (CLOSE,GOOD+' Возможно, нужно проверить механизм открывания крышки.'),
 (CLOSE,GOOD+' Нам жаль, что трудно открыть упаковку.'),
 (CLOSE,GOOD+' Нам жаль, что возникла путаница между словами «открывание крышки» и «закрывание крышки».'),
 (CLOSE,'Нам жаль, что «открывание крышки вызывает затруднения».'),
 (CLOSE,'Нам жаль, что открывание крышки не вызывает затруднений.'),
 (CLOSE+' Крышка открывается с трудом.',BAD),
 ('Не могу сказать, что крышка закрывается с трудом.',BAD),
 (CLOSE+' Потом исправил, всё закрывается.',BAD),
 ('Крышка закрывается с трудом?',BAD),
 ('Если крышка закрывается с трудом, что делать?',BAD),
 ('На другом товаре крышка закрывается с трудом.',BAD),
 ('«Крышка закрывается с трудом» — не мой случай.',BAD),
 ('Ручка закрывается с трудом.',BAD),
 (CLOSE+' Кнопка открытия сломалась.',BAD)])
def test_no_keyword_only_block_for_unknown_context_or_legitimate_instruction(buyer,answer):
    p=product();r=review(p,buyer,2)
    assert not issues(r,answer)


def test_known_explicit_supplement_both_directions_and_pending_context_decline():
    p=product();r=review(p,CLOSE,2);r.sections={'supplement':OPEN}
    assert buyer_directions(r)=={'закры','откры'} and not issues(r,BAD)
    r.sections={'_context_pending':True};assert not issues(r,BAD)


def test_known_bad_prior_proof_invalidated_without_global_proof_reset():
    p=product();r=review(p,CLOSE,2)
    proof=lambda text:{'checked':True,'passed':True,'issues':[],'violations':[],'fingerprint':fingerprint(RULES),'review_context_proof':context_proof(r,text)}
    assert complete_verdict(proof(BAD)) # old machine proof would be structurally complete
    assert not context_current(r,BAD,proof(BAD))
    assert not saved_rule_quality(BAD,RULES,proof(BAD),review=r)['passed']
    assert context_current(r,GOOD,proof(GOOD))
    assert saved_rule_quality(GOOD,RULES,proof(GOOD),review=r)['passed']


def test_real_owner_checker_rejects_reversal_without_model_even_when_model_would_approve(monkeypatch):
    p=product();r=review(p,CLOSE,2)
    false_approve=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(services.ollama,'structured',false_approve)
    answer,proof=asyncio.run(enforce_owner_rules(BAD,r,p,RULES,[],lambda v:services.assess_reply(r,p,v,[]),check_only=True,require_review_context=True,force_full_rule_model=True))
    assert answer==BAD and not proof['passed'] and ISSUE in proof['issues'] and not complete_verdict(proof)
    assert not context_current(r,answer,proof)
    false_approve.assert_not_awaited()


@pytest.mark.parametrize('bad_candidate',[BAD,GOOD+' Жаль, что открывание крышки вызывает затруднения.',GOOD+' При открывании крышки Вы столкнулись с трудностями.',GOOD+' Открывание крышки вызывает затруднения.',PREFIX+'Нам жаль, что открывание крышки вызывает затруднения, попробуйте открыть её снова.'+TAIL])
def test_real_dispatcher_never_accepts_reversed_ordinary_model_candidate(monkeypatch,bad_candidate):
    # No model process or marketplace call. Stub explicitly returns the known
    # corrupt synthetic answer; actual dispatcher/local checking stays intact.
    candidates=AsyncMock(return_value=[bad_candidate]);false_approve=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(services.ollama,'reply_variants',candidates)
    monkeypatch.setattr(services.ollama,'structured',false_approve)
    monkeypatch.setattr(services.ollama,'chat',AsyncMock(return_value=bad_candidate))
    monkeypatch.setattr('app.reply_supervisor.observe',AsyncMock())
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',False)
        p=product();db.add(p);db.flush();r=review(p,CLOSE,2);db.add(r);db.commit()
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft).where(Draft.review_id==r.id));db.refresh(r)
        candidates.assert_awaited()
        assert d and not (d.text==bad_candidate and d.quality['passed'] and r.status=='draft_ready')
        assert not (issues(r,d.text) and d.quality['passed'])


def test_approved_correct_answer_still_uses_entire_model_verification(monkeypatch):
    p=product();r=review(p,CLOSE,1)
    verified=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(services.ollama,'structured',verified)
    assert services.assess_reply(r,p,GOOD,[])['passed']
    answer,proof=asyncio.run(enforce_owner_rules(GOOD,r,p,RULES,[],lambda v:services.assess_reply(r,p,v,[]),check_only=True,require_review_context=True,force_full_rule_model=True))
    assert answer==GOOD and complete_verdict(proof) and context_current(r,answer,proof)
    assert proof['verification_method']=='model' and proof['semantic_groups']==proof['verified_groups']>0
    verified.assert_awaited()

@pytest.mark.parametrize('bad_suffix',[
 'Жаль, что открывание крышки вызывает затруднения.',
 'При открывании крышки Вы столкнулись с трудностями.',
 'Открывание крышки вызывает затруднения.',
 'Открытие крышки вызывает трудности.',
 'Крышка туго открывается.',
 'Нам жаль, что открывание крышки вызывает затруднения, попробуйте открыть её снова.',
 'Сожалеем, что крышка открывается с трудом, проверьте механизм.',
 'Нам жаль, что открытие крышки вызывает затруднения, напишите нам в чат продавца.',
])
def test_extra_bare_opposite_assertion_or_compound_ack_invalidates_old_proof(bad_suffix):
    p=product();r=review(p,CLOSE,2);a=GOOD+' '+bad_suffix
    assert issues(r,a)==[ISSUE]
    assert ISSUE in semantic_reply_issues(r,p,a) and ISSUE in local_issues(a,RULES,r)
    assert not services.assess_reply(r,p,a,[])['passed']
    old={'checked':True,'passed':True,'issues':[],'violations':[],'fingerprint':fingerprint(RULES),'review_context_proof':context_proof(r,a)}
    assert not context_current(r,a,old) and not saved_rule_quality(a,RULES,old,review=r)['passed']

@pytest.mark.parametrize('suffix',[
 'Открывание крышки вызывает затруднения?',
 'Проверьте, вызывает ли открывание крышки затруднения.',
 'Для диагностики уточните, открывается ли крышка с трудом.',
 'При открывании крышки следуйте подтверждённой инструкции.',
 'Нам жаль, что открывание крышки не вызывает затруднений.',
])
def test_separate_question_instructions_or_negative_assertion_not_opposite_observation(suffix):
    p=product();r=review(p,CLOSE,2);assert not issues(r,GOOD+' '+suffix)

@pytest.mark.parametrize('bad_suffix',[
 'Жаль, что закрывание крышки вызывает затруднения.',
 'При закрывании крышки Вы столкнулись с трудностями.',
])
def test_new_closed_ack_variants_are_symmetric(bad_suffix):
    p=product();r=review(p,OPEN,2)
    assert issues(r,bad_suffix)==[ISSUE]
