from types import SimpleNamespace as NS
import pytest
from app.reply_policy import analyze_customer_message, semantic_reply_issues
from app.safety import review_intent, rule_reply, safe_fallback_reply
from app.services import assess_reply
from app.owner_reply_policy import apply_signature
from app.wrong_delivery_observation import observation

BUYER='Заместо 2000 который указан комплекте пришёл 1000.'
BAD='Здравствуйте! Извините, что пришёл не тот товар. Просто из-за ошибки в комплектации. Всё остальное в порядке. С уважением ГК Юником. С уважением ГК Юником.'
RULES=['Подпись: «С уважением ГК Юником.»']

def review(text=BUYER, **kw):
    return NS(**dict(dict(text=text,rating=3,risk='NORMAL',manual=False,safety_critical=False,sections={},marketplace='wb'),**kw))

def product():
    return NS(id='246632732',name='Набор очистителей 2000 600мл + 4000 пенный, 780мл',brand='KANGAROO',category='Очистители',facts=[])

@pytest.mark.parametrize('wording',[BUYER,'Вместо 2000 пришёл 1000','Пришёл 1000 вместо 2000','Вместо Profoam 2000 прислали Profoam 1000'])
def test_exact_substitution(wording):
    assert observation(wording)==('2000','1000')
    assert review_intent(wording)=='WRONG_ITEM'
    assert analyze_customer_message(wording,3)['complaints']==['WRONG_ITEM']

@pytest.mark.parametrize('wording',['Вместо 2000 пришёл 2000','Если вместо 2000 пришёл 1000?','Вместо 2000 пришёл 1000?','Заместо 2000 использовал 1000','Другому человеку вместо 2000 пришёл 1000','Вместо 2000 пришёл 1000, но проблему решили','Вместо 2000 пришёл 1000, уже забрал','Не вместо 2000 пришёл 1000','Вместо 2000 руб. пришёл 1000 руб.'])
def test_non_actual_or_ambiguous(wording):
    assert observation(wording) is None

@pytest.mark.parametrize('builder',[rule_reply,safe_fallback_reply])
def test_rule_route_and_gate(builder):
    r,p=review(),product()
    reply=apply_signature(builder(r,p,facts=[]),RULES)
    assert 'извинения' in reply and '2000' in reply and '1000' in reply and 'ПВЗ' in reply
    assert reply.count('С уважением ГК Юником.')==1
    assert not semantic_reply_issues(r,p,reply,verified_facts=[])
    assert assess_reply(r,p,reply,verified_facts=[])['passed']
    assert not assess_reply(r,p,BAD,verified_facts=[])['passed']
    assert semantic_reply_issues(r,p,BAD,verified_facts=[])
    assert semantic_reply_issues(r,p,'Здравствуйте! Приносим извинения за то, что вместо 2000 пришёл другой товар (1000). Спасибо за отзыв.',verified_facts=[])

def test_generic_wrong_item_and_other_platform():
    r,p=review('Пришёл не тот товар'),product()
    reply=rule_reply(r,p)
    assert 'отказаться' in reply and 'ПВЗ' in reply
    assert not semantic_reply_issues(r,p,reply,verified_facts=[])
    r=review('Пришёл не тот товар',marketplace='ozon')
    from app.wrong_delivery_observation import reply as scoped_reply, issues as scoped_issues
    analysis=analyze_customer_message(r.text,r.rating)
    assert scoped_reply(r,analysis) is None
    assert scoped_issues(r,analysis,BAD)==[]

@pytest.mark.parametrize('adjust',[lambda v:v.replace('2000','TEMP').replace('1000','2000').replace('TEMP','1000'),
                                   lambda v:v.replace('Вы можете отказаться','Вы не можете отказаться')])
def test_wrong_direction_and_denial(adjust):
    r,p=review(),product()
    assert semantic_reply_issues(r,p,adjust(rule_reply(r,p)),verified_facts=[])


def test_generate_draft_real_entrypoint(client, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from app import services
    from app.db import Product, Review, Session, Memory, set_setting
    monkeypatch.setattr(services.ollama,'structured',AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''}))
    monkeypatch.setattr(services.ollama,'reply_variants',AsyncMock(return_value=[BAD]))
    monkeypatch.setattr(services.ollama,'chat',AsyncMock(return_value=BAD))
    monkeypatch.setattr('app.reply_supervisor.observe',AsyncMock())
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',False)
        p=Product(**vars(product()))
        r=Review(id='synthetic-wrong-delivery',wb_review_id='synthetic-wrong-delivery',product_id=p.id,text=BUYER,rating=3,marketplace='wb',risk='NORMAL',sections={})
        db.add_all([p,r,Memory(id='wrong-delivery-signature',kind='REVIEW_RULE',scope='global',enabled=True,text=RULES[0])]);db.commit()
        result=asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        assert result['quality']['passed'],result['quality']
        assert result['text'].count('С уважением ГК Юником.')==1
        assert 'ПВЗ' in result['text'] and '2000' in result['text'] and '1000' in result['text']
        assert not semantic_reply_issues(r,p,result['text'],verified_facts=[])
