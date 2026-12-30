from types import SimpleNamespace as NS
import pytest
from app import db, services
from app.product_guidance import positive_detail
from app.rule_execution import positive_body
from app.safety import rule_reply
from app.reply_policy import analyze_customer_message, semantic_reply_issues
from app.verified_instructions import attach_verified_instructions, matching_instructions
from app.quality_review_concern import trusted_guidance_context

TITLE='Очиститель универсальный Profoam 2000, сменный блок'
BAD='Здравствуйте! Спасибо за отзыв. Нам жаль, что не все чистит. Повреждение не протекло, комплектность подтверждена. Уточните, если нужно сверить заказ.'
def product(**kw):
    return db.Product(**dict(dict(id='195989315',marketplace='wb',name=TITLE,category='Очистители',brand='KANGAROO',part_number='',facts=[]),**kw))
def rev(text='Не все чистит',rating=2):
    return NS(id='synthetic-r',text=text,rating=rating,risk='NORMAL',manual=False,safety_critical=False,sections={},product_id='195989315',marketplace='wb',wb_account_id='synthetic-store')

@pytest.mark.parametrize('wording',['Не все чистит','Не всё чистит.','Чистит не всё!','Не всё отмыл','Не все пятна отмывает','Убирает не все загрязнения','Очищает не до конца'])
def test_observation(wording):
    assert 'NO_RESULT' in analyze_customer_message(wording,2)['complaints']
    assert 'результат очистки Вам понравился' not in positive_detail(wording)

@pytest.mark.parametrize('kw',[dict(id='other'),dict(marketplace='ozon'),dict(brand='OTHER'),dict(name='Очиститель Profoam 3000'),dict(part_number='unknown'),dict(name='Набор Profoam 2000 и Profoam 3000',part_number='320409-X')])
def test_no_refill_cross_link(kw):
    assert '320409-X' not in [r['part_number'] for r in matching_instructions(product(**kw))]

@pytest.mark.parametrize('article',['','320409-X'])
def test_catalog_to_generation_and_gate(client,article):
    with db.Session() as session:
        p=product(part_number=article); r=rev();session.add(p)
        attach_verified_instructions(session,p); session.flush()
        facts=trusted_guidance_context(session,r,p,[])
        answer=rule_reply(r,p,facts=facts)
        assert all(w in answer.lower() for w in ('распылите','30 секунд','протрите','промойте водой','поверхность','загрязнение'))
        assert not semantic_reply_issues(r,p,answer,verified_facts=facts)
        verdict=services.assess_reply(r,p,answer,verified_facts=facts); assert verdict['passed'],verdict
        assert semantic_reply_issues(r,p,BAD,verified_facts=facts)
        assert not services.assess_reply(r,p,BAD,verified_facts=facts)['passed']

def test_no_unverified_use_or_praise():
    p=product(id='other'); r=rev()
    answer=rule_reply(r,p,facts=[])
    assert 'Подскажите' in answer and '30 секунд' not in answer
    assert semantic_reply_issues(r,p,answer+' Нанесите на 30 секунд.',verified_facts=[])
    r=rev('Отличный товар',5)
    for i in range(6):
        assert 'добрые слова' not in positive_body(r,i).lower()
        assert 'добрые слова' not in rule_reply(r,p,i,facts=[]).lower()
    assert semantic_reply_issues(r,p,'Добрый день! Спасибо за добрые слова!')

def test_conflicting_known_public_identity_and_other_item_recipe(client):
    with db.Session() as session:
        p=product(part_number='320409-X');session.add(p)
        attach_verified_instructions(session,p); session.flush()
        facts=trusted_guidance_context(session,rev(),p,[])
        good=rule_reply(rev(),p,facts=facts)
        assert semantic_reply_issues(rev(),p,good+' Оставьте на 25 минут.',verified_facts=facts)
        p.part_number='320454'
        assert matching_instructions(p)==[]
        assert '30 секунд' not in rule_reply(rev(),p,facts=facts)
        assert semantic_reply_issues(rev(),p,good,verified_facts=facts)

@pytest.mark.parametrize('text,rating',[('Отличный товар',5),('Не все чистит',2)])
def test_application_creates_new_draft_but_never_publishes(client, monkeypatch,text,rating):
    import asyncio
    from unittest.mock import AsyncMock
    from app.integrations import ollama
    from app.bulk_publication import owner_content_issues
    from sqlalchemy import select
    # Stub only external services, not classification, instruction loading or editorial assessment.
    monkeypatch.setattr(ollama,'structured',AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''}))
    no_external=AsyncMock(side_effect=AssertionError('unexpected egress for reviewed scenario'))
    monkeypatch.setattr(ollama,'reply_variants',no_external)
    monkeypatch.setattr(services.web_research,'search_instructions',no_external)
    with db.Session() as session:
        p=(product() if rating==2 else product(id='58434119',brand='EIKOSHA',name='Ароматизатор GUCINI A-69',category='Ароматизаторы',part_number='A-69'))
        session.add(p);session.flush()
        attach_verified_instructions(session,p)
        r=db.Review(id='synthetic-r',wb_review_id='synthetic-remote',product_id=p.id,rating=rating,text=text,marketplace='wb')
        session.add(r);session.commit()
        draft=asyncio.run(services.generate_draft(session,r.id))
        assert not session.scalars(select(db.Publication)).all()
        assert draft['quality']['passed'],draft['quality']['issues']
        facts=services.review_verified_facts(session,r,p,[])
        assert not owner_content_issues(r,p,draft['text'],verified_facts=facts)
        assert owner_content_issues(r,p,BAD if rating==2 else 'Добрый день! Спасибо за добрые слова!',verified_facts=facts)
        if rating==2:assert '30 секунд' in draft['text']
        else:assert 'добрые слова' not in draft['text'].lower()

def test_synonymous_verified_recipe_is_not_blocked(client):
    with db.Session() as session:
        p=product();session.add(p);attach_verified_instructions(session,p);session.flush()
        facts=trusted_guidance_context(session,rev(),p,[])
        good='Здравствуйте! Нам жаль, что средство не полностью справилось с загрязнением. Рекомендуем распылить его на подходящую поверхность, оставить на 30 секунд, затем протереть салфеткой и промыть водой. Подскажите, какое загрязнение не удалось удалить?'
        assert not semantic_reply_issues(rev(),p,good,verified_facts=facts)
        for bad in (good.replace('30 секунд','30 минут'),good.replace('распылить','не распылить')):
            assert semantic_reply_issues(rev(),p,bad,verified_facts=facts)
