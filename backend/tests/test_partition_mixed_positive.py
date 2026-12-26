"""Synthetic actual dispatcher regression for hidden complaint inside 5-star praise."""
import asyncio
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import select
from app import services
from app.db import Session,Draft,set_setting
from app.partition_review_concern import extract,issues,ISSUE,PRAISE_ISSUE,fallback
from app.reply_policy import analyze_customer_message,semantic_reply_issues
from app.product_guidance import positive_review_reply,product_usage_reply
from app.safety import rule_reply,safe_fallback_reply
from app.owner_reply_policy import fingerprint,saved_rule_quality
from app.review_context import context_current,context_proof
from app.learned_reply_templates import load_template,context_key
from app.verified_reply_library import remember
from test_template_matching_independent import product,review,no_egress

MIXED='Мелочи теперь легко найти, однако при перестановке перегородки заедают.'
GENERIC='Здравствуйте! Спасибо за Ваш отзыв! Пользуйтесь с удовольствием!'
GOOD='Здравствуйте! Спасибо за отзыв. Рады, что мелочи теперь легче находить. Нам жаль, что при перестановке перегородки заедают. Пожалуйста, напишите нам в чат продавца и уточните, заедают ли все перегородки или только одна.'

@pytest.mark.parametrize('market',['wb','ozon'])
@pytest.mark.parametrize('rating',[1,2,3,4,5])
def test_active_mixed_complaint_is_not_positive_route(market,rating):
    p=product();r=review(p,MIXED,rating,market)
    a=analyze_customer_message(MIXED,rating)
    assert extract(MIXED)==(True,True) and a['sentiment']=='mixed' and 'QUALITY_ISSUE' in a['complaints']
    assert positive_review_reply(r,p) is None and product_usage_reply(r,p,[]) is None and rule_reply(r,p,facts=[]) is None
    assert ISSUE in semantic_reply_issues(r,p,GENERIC) and PRAISE_ISSUE in semantic_reply_issues(r,p,GENERIC)
    assert not services.assess_reply(r,p,GENERIC,[])['passed']
    assert not issues(r,GOOD) and services.assess_reply(r,p,GOOD,[])['passed']
    f=safe_fallback_reply(r,p,facts=[])
    assert f==fallback(r) and not issues(r,f) and 'чат продавца' in f

@pytest.mark.parametrize('text',[ 'Мелочи теперь легко найти, однако при перестановке перегородки не заедают.',
 'Мелочи теперь легко найти, при перестановке перегородки заедали, но теперь работают свободно.',
 'Мелочи теперь легко найти. Перегородки заедают?','Мелочи теперь легко найти. «Перегородки заедают» — не мой случай.',
 'Мелочи теперь легко найти. Если перегородки заедают, что делать?','Мелочи теперь легко найти. Перегородки заедают. Потом исправил.',
 'Мелочи теперь легко найти. Перегородки заедают у другого товара.','Мелочи теперь легко найти.'])
def test_no_new_false_complaint_for_negation_resolved_question_quote_other_context(text):
    p=product();r=review(p,text,5)
    assert not extract(text)[0] and not issues(r,GENERIC)
    # Genuine negated/resolved/positive descriptions retain the existing
    # ordinary positive path (questions continue existing question checks).
    if '?' not in text and '«' not in text and 'Потом исправил' not in text and 'у другого' not in text:
        assert positive_review_reply(r,p)


def test_supplement_active_divider_jam_blocks_positive_original():
    p=product();r=review(p,'Мелочи теперь легко найти.',5,'ozon');r.sections={'supplement':'При перестановке перегородки заедают.'}
    assert positive_review_reply(r,p) is None and rule_reply(r,p,facts=[]) is None
    assert ISSUE in semantic_reply_issues(r,p,GENERIC) and not services.assess_reply(r,p,GENERIC,[])['passed']

@pytest.mark.parametrize('reply',['Здравствуйте! Спасибо за отзыв. Рады, что мелочи легче находить.',
 'Здравствуйте! Спасибо за отзыв. Если перегородки заедают, обратитесь в чат продавца.',
 'Здравствуйте! Спасибо за отзыв. Нам жаль, что перегородки не заедают.',
 'Здравствуйте! Спасибо за отзыв. Нам жаль, что крышка заедает, мелочи теперь легче находить.'])
def test_missing_or_denied_specific_ack_stays_blocked(reply):
    p=product();r=review(p,MIXED,5)
    assert ISSUE in issues(r,reply)


def test_saved_generic_proof_stale_but_exact_grounded_current_match_reusable():
    with Session() as db:
        p=product();db.add(p);db.flush();r=review(p,MIXED,5,'wb','r');db.add(r);db.flush()
        for text in (GENERIC,GOOD):
            v={'checked':True,'passed':True,'issues':[],'violations':[],'fingerprint':fingerprint([]),'review_context_proof':context_proof(r,text)}
            remember(db,context_key(r,p,[],[]),'exact',text,v,source=r.id,marketplace='wb')
            assert context_current(r,text,v) is (text==GOOD)
            assert saved_rule_quality(text,[],v,review=r)['passed'] is (text==GOOD)
        db.commit();assess=lambda v:services.assess_reply(r,p,v,[])
        assert load_template(db,r,p,[],[],assess,exact_answer=GENERIC) is None
        assert load_template(db,r,p,[],[],assess,exact_answer=GOOD)[0]==GOOD

@pytest.mark.parametrize('market',['wb','ozon'])
@pytest.mark.parametrize('model_answer',[GOOD,GENERIC])
def test_actual_dispatcher_uses_complaint_not_generic_positive(monkeypatch,market,model_answer):
    candidates=AsyncMock(return_value=[model_answer]);monkeypatch.setattr(services.ollama,'reply_variants',candidates)
    monkeypatch.setattr(services.ollama,'structured',AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''}))
    monkeypatch.setattr(services.ollama,'chat',AsyncMock(return_value=model_answer))
    monkeypatch.setattr('app.reply_supervisor.observe',AsyncMock())
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',False)
        p=product();db.add(p);db.flush();r=review(p,MIXED,5,market,'r');db.add(r);db.commit()
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft).where(Draft.review_id==r.id));db.refresh(r)
        candidates.assert_awaited()
        assert d and d.text!=GENERIC and not (issues(r,d.text) and d.quality['passed'])
        if model_answer==GOOD:assert d.text==GOOD and d.quality['passed']
        else:assert r.status!='draft_ready' or not issues(r,d.text)


def test_correct_non_echoing_paraphrase_remains_eligible():
    p=product();r=review(p,MIXED,5)
    a='Здравствуйте! Благодарим за отзыв. Рады, что поиск мелочей стал удобнее. Сожалеем о затруднениях с перестановкой перегородок. Напишите нам в чат продавца, пожалуйста, уточните, заедают ли все перегородки или только одна.'
    assert not issues(r,a)
    assert services.assess_reply(r,p,a,[])['passed']

# Independent adversarial audit: the first patch accepted these four because
# a correct-looking substring was hidden inside denial, imperative, or another
# product. These exact forms must fail all current approval routes.
FALSE_ACKS=[
 ('Рады, что мелочи не удобно находить. Нам жаль, что перегородки заедают.',PRAISE_ISSUE),
 ('Рады, что мелочи легче находить. Нам жаль, что Вы не сказали, что перегородки заедают.',ISSUE),
 ('Рады, что мелочи легче находить. Проверьте, перегородки заедают при перестановке.',ISSUE),
 ('Рады, что мелочи легче находить. Нам жаль, что перегородки заедают у другого товара.',ISSUE),
 ('Рады, что мелочи легче находить. Возможно, перегородки заедают.',ISSUE),
 ('Рады, что мелочи легче находить. Нам жаль, что «перегородки заедают».',ISSUE),
 ('Рады, что мелочи легче находить. Сожалеем, что перегородки не заедают.',ISSUE),
 ('Рады, что мелочи легче находить. Нам жаль, что если перегородки заедают, это неудобно.',ISSUE),
 ('Нам приятно, что Вы не сказали, что мелочи легче находить. Нам жаль, что перегородки заедают.',PRAISE_ISSUE),
 ('Проверьте, мелочи теперь легче находить. Нам жаль, что перегородки заедают.',PRAISE_ISSUE),
 ('Рады, что мелочи легче находить в другом товаре. Нам жаль, что перегородки заедают.',PRAISE_ISSUE),
 ('Рады, что мелочи легче находить? Нам жаль, что перегородки заедают.',PRAISE_ISSUE),
]

def _false_text(body):
    return 'Здравствуйте! Спасибо за отзыв. '+body+' Пожалуйста, напишите нам в чат продавца и уточните, заедают ли все перегородки или только одна.'

@pytest.mark.parametrize('body,required',FALSE_ACKS)
@pytest.mark.parametrize('market',['wb','ozon'])
def test_whole_affirmative_acknowledgment_rejects_denied_imperative_other_product_and_quotes(body,required,market):
    from app.owner_reply_policy import local_issues,enforce_owner_rules
    p=product();r=review(p,MIXED,5,market);a=_false_text(body)
    assert required in issues(r,a)
    assert required in semantic_reply_issues(r,p,a)
    assert required in local_issues(a,[],r)
    assert not services.assess_reply(r,p,a,[])['passed']
    old={'checked':True,'passed':True,'issues':[],'violations':[],'fingerprint':fingerprint([]),'review_context_proof':context_proof(r,a)}
    assert not context_current(r,a,old) and not saved_rule_quality(a,[],old,review=r)['passed']

@pytest.mark.parametrize('body,required',FALSE_ACKS[:4])
@pytest.mark.parametrize('market',['wb','ozon'])
def test_actual_dispatcher_cannot_approve_independent_false_positive(monkeypatch,body,required,market):
    a=_false_text(body)
    generated=AsyncMock(return_value=[a]);monkeypatch.setattr(services.ollama,'reply_variants',generated)
    monkeypatch.setattr(services.ollama,'structured',AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''}))
    monkeypatch.setattr(services.ollama,'chat',AsyncMock(return_value=a))
    monkeypatch.setattr('app.reply_supervisor.observe',AsyncMock())
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',False)
        p=product();db.add(p);db.flush();r=review(p,MIXED,5,market,'r');db.add(r);db.commit()
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft).where(Draft.review_id==r.id));db.refresh(r)
        generated.assert_awaited()
        assert d and not (d.text==a and d.quality['passed'])
        assert not (issues(r,d.text) and d.quality['passed'])

@pytest.mark.parametrize('body',[
 'Рады, что поиск мелочей стал удобнее. Сожалеем о затруднениях с перестановкой перегородок.',
 'Нам приятно, что стало проще находить нужные мелочи. Нам жаль, что перегородки перемещаются с трудом.',
 'Рады, что мелочи теперь легче находить. Приносим извинения за трудности при перестановке перегородок.',
 'Здорово, что теперь удобно находить мелочи. Нам жаль, что возникли трудности с перестановкой перегородок.',
])
def test_whole_natural_affirmative_paraphrases_still_pass(body):
    p=product();r=review(p,MIXED,5);a=_false_text(body)
    assert not issues(r,a)
    assert services.assess_reply(r,p,a,[])['passed']

R3_NATURAL=[
 'Рады, что теперь мелочи легко найти. Нам жаль, что перегородки заедают при перестановке.',
 'Рады, что мелочи теперь легко найти, но сожалеем, что при перестановке перегородки заедают.',
 'Рады, что мелочи теперь легче находить. Жаль, что перегородки заедают при перестановке.',
]

@pytest.mark.parametrize('body',R3_NATURAL)
@pytest.mark.parametrize('market',['wb','ozon'])
def test_exact_natural_variants_preserve_current_proof_and_dispatcher(monkeypatch,body,market):
    a=_false_text(body)
    p=product();r=review(p,MIXED,5,market)
    assert not issues(r,a) and services.assess_reply(r,p,a,[])['passed']
    old={'checked':True,'passed':True,'issues':[],'violations':[],'fingerprint':fingerprint([]),'review_context_proof':context_proof(r,a)}
    assert context_current(r,a,old) and saved_rule_quality(a,[],old,review=r)['passed']
    return_value=AsyncMock(return_value=[a])
    monkeypatch.setattr(services.ollama,'reply_variants',return_value)
    monkeypatch.setattr(services.ollama,'structured',AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''}))
    monkeypatch.setattr(services.ollama,'chat',AsyncMock(return_value=a))
    monkeypatch.setattr('app.reply_supervisor.observe',AsyncMock())
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',False)
        db.add(p);db.flush();r=review(p,MIXED,5,market,'r');db.add(r);db.commit()
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft).where(Draft.review_id==r.id));db.refresh(r)
        return_value.assert_awaited()
        assert d and d.text==a and d.quality['passed']

@pytest.mark.parametrize('body',[
 'Рады, что теперь мелочи не удобно находить, но сожалеем, что при перестановке перегородки заедают.',
 'Рады, что мелочи теперь легко найти, но сожалеем, что при перестановке перегородки заедают у другого товара.',
 'Рады, что мелочи теперь легко найти, но проверьте, перегородки заедают.',
 'Рады, что мелочи теперь легко найти, но сожалеем, что перегородки заедают?',
])
def test_compound_does_not_reopen_substring_approval(body):
    p=product();r=review(p,MIXED,5);a=_false_text(body)
    assert issues(r,a) and not services.assess_reply(r,p,a,[])['passed']
