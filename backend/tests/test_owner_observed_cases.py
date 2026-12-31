from types import SimpleNamespace as NS
import pytest
from app import services
from app.bulk_publication import owner_content_issues
from app.safety import rule_reply, safe_fallback_reply
from app.owner_observed_cases import classify, issues

CASES=[
('odor','synthetic-product-0','Очиститель Profoam 2000','Химия жуткая, пахнет кислотой','Проверьте комплектность и упаковку.'),
('clean','synthetic-product-1','Очиститель универсальный Eco Home 500 мл','Средмтво мне не понравилось, плохо чистит','Сверяйтесь с инструкцией на упаковке.'),
('grease','synthetic-product-2','Антижир 500 мл','хорошо отмывает только свежий жир','Рады, что результат очистки Вам понравился. Проверьте комплектность.'),
('courier_shortage','synthetic-product-3','Ароматизатор GUCINI 2 шт','Пришла одна вместо двух, принес курьер открыл пакет и ушел','Обратитесь в поддержку маркетплейса.'),
('faded','synthetic-product-4','Ароматизатор EIKOSHA GIGA CLIP GREEN BREEZE','аромат держится около недели. Не оправданная цена','Вы правы, цена завышена. Но это не наша ошибка.')]
def setup(row):
    case,id,title,msg,_=row
    p=NS(id=id,marketplace='wb',name=title,category='',brand='EIKOSHA' if case=='faded' else 'KANGAROO',part_number='',facts=[])
    r=NS(id='synthetic-r',text=msg,rating=2,marketplace='wb',product_id=id,sections={},wb_account_id='synthetic',risk='NORMAL',safety_critical=False,manual=False)
    return r,p

@pytest.mark.parametrize('row',CASES)
def test_generation_and_marketplace_content_gate(row):
    r,p=setup(row)
    assert classify(r,p)==row[0]
    assert owner_content_issues(r,p,row[-1],verified_facts=[])
    assert not services.assess_reply(r,p,row[-1],verified_facts=[])['passed']
    for gen in (rule_reply,safe_fallback_reply):
        a=gen(r,p,facts=[])
        if row[0] in ('clean','grease'):
            assert 'нужна конкретная' in ';'.join(owner_content_issues(r,p,a,verified_facts=[]))
        else:
            assert not issues(r,p,[],a)
            assert not owner_content_issues(r,p,a,verified_facts=[])

@pytest.mark.parametrize('row',[CASES[1],CASES[2]])
def test_current_exact_card_steps_only(row):
    r,p=setup(row)
    f=dict(product_id=p.id,marketplace='wb',store_id='synthetic',kind='instruction',verification_status='VERIFIED',source='Карточка товара',text='Способ применения: Протрите поверхность влажной тканью.')
    for bad in (dict(f,product_id='other'),dict(f,store_id='other'),dict(f,verification_status='PENDING'),dict(f,applicability_scope='brand_category')):
        assert issues(r,p,[bad],rule_reply(r,p,facts=[bad]))
    a=rule_reply(r,p,facts=[f]);assert 'Протрите поверхность влажной тканью.' in a
    assert not owner_content_issues(r,p,a,verified_facts=[f])

@pytest.mark.parametrize('msg',['Хорошо отмывает жир','Думал, что плохо чистит, но всё отмылось','Плохо чистит и пришёл не тот товар','Пахнет кислотой, стало плохо'])
def test_unrelated_or_compound_remains_on_existing_route(msg):
    r,p=setup(CASES[1]);r.text=msg
    assert classify(r,p) is None

@pytest.mark.parametrize('row',CASES)
def test_generate_draft_does_not_publish_or_release_bad_answers(client,monkeypatch,row):
    import asyncio
    from unittest.mock import AsyncMock
    from sqlalchemy import select
    from app import db
    from app.integrations import ollama
    monkeypatch.setattr(ollama,'structured',AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''}))
    monkeypatch.setattr(ollama,'reply_variants',AsyncMock(return_value=[row[-1]]))
    monkeypatch.setattr(services.web_research,'search_instructions',AsyncMock(return_value=[]))
    r,p=setup(row)
    with db.Session() as s:
        item=db.Product(**vars(p));s.add(item);s.flush()
        review=db.Review(id='synthetic-r',wb_review_id='synthetic-remote',product_id=p.id,rating=r.rating,text=r.text,marketplace='wb')
        s.add(review);s.commit()
        draft=asyncio.run(services.generate_draft(s,review.id))
        assert not s.scalars(select(db.Publication)).all()
        if row[0] in ('clean','grease'):
            assert not draft['quality']['passed']
        else:
            assert draft['quality']['passed'],(draft['quality']['issues'],draft['text'])
            assert not owner_content_issues(review,item,draft['text'],verified_facts=[])

def test_do_not_append_an_unverified_recipe_to_verified_instructions():
    r,p=setup(CASES[1])
    f=dict(product_id=p.id,kind='instruction',verification_status='VERIFIED',source='Карточка товара',text='Способ применения: Протрите поверхность влажной тканью.')
    approved=rule_reply(r,p,facts=[f])
    assert owner_content_issues(r,p,approved+' Оставьте на 25 минут.',verified_facts=[f])
    assert owner_content_issues(r,p,approved.replace('Протрите','Не протрите'),verified_facts=[f])

def test_giga_caps_require_exact_fresh_manufacturer_fact():
    from datetime import datetime,timezone,timedelta
    from app.owner_observed_cases import verified_giga_caps
    r,p=setup(CASES[4]);p.part_number='G50'
    f=dict(product_id=p.id,marketplace='wb',kind='feature',verification_status='VERIFIED',
        source='https://www.airspencer.com/products/other/?id=1470',
        verified_at=datetime.now(timezone.utc).isoformat(),
        text='Боковые колпачки позволяют включать и выключать аромат (ON/OFF).')
    assert verified_giga_caps(r,p,[f])
    answer=rule_reply(r,p,facts=[f]);assert 'колпачки' in answer
    assert not owner_content_issues(r,p,answer,verified_facts=[f])
    for facts in ([],[dict(f,verified_at=(datetime.now(timezone.utc)-timedelta(days=31)).isoformat())],
        [dict(f,source='https://wrong.test/')],[dict(f,verified_at='')],[dict(f,verification_status='WEB_UNVERIFIED')],
        [dict(f,manufacturer_article='A50')],[dict(f,product_id='other')],
        [dict(f,text='Боковые колпачки не позволяют закрывать аромат.')]):
        assert 'колпачки' not in rule_reply(r,p,facts=facts)
        assert owner_content_issues(r,p,answer,verified_facts=facts)
    for article in ('','OTHER'):
        p.part_number=article;assert not verified_giga_caps(r,p,[f])
    p.part_number='G50'
    p.facts=[dict(text='Артикул производителя: OTHER',source='Карточка WB: характеристики',verification_status='VERIFIED')]
    assert not verified_giga_caps(r,p,[f])
    p.facts=[];p.name='Ароматизатор EIKOSHA GIGA CLIP GREEN BREEZE сменный блок';assert not verified_giga_caps(r,p,[f])
