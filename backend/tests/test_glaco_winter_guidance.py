"""Reviewed Glaco answer through the question draft API; no web/model calls."""
import time
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app import question_research as official, services
from app.db import Draft, Memory, Product, Publication, Review, Session, set_setting
from app.glaco_winter_guidance import METHOD, reviewed_winter_answer


TITLE = 'Антидождь для стекла SOFT99 Glaco Roll On Large, 120 мл'
QUESTION = 'Как работает в зимнее время?'


def inputs(**overrides):
    values = dict(id='106109826', marketplace='wb', brand='SOFT99',
                  name=TITLE, part_number='', facts=[], category='Автохимия')
    values.update(overrides)
    product = Product(**values)
    question = Review(id='glaco-q', wb_review_id='glaco-q', product_id=product.id,
                      marketplace='wb_question', text=QUESTION, rating=0, wb_account_id='owner')
    return product, question


@pytest.mark.parametrize('override', [
    {'id':'106109827'}, {'marketplace':'ozon'}, {'brand':'Другая марка'},
    {'name':TITLE.replace('120 мл', '75 мл')},
    {'name':TITLE.replace('120 мл', '')},
    {'name':TITLE.replace('Roll On Large', 'DX')},
    {'name':TITLE + ' ×2'}, {'name':TITLE + ' 2 шт'},
    {'category':'Наборы автохимии'}, {'name':'Набор ' + TITLE}, {'name':TITLE + ' / Glaco Deicer'},
    {'part_number':'04176'}, {'name':TITLE + ' 04176'},
    {'part_number':'04107', 'facts':[{'text':'Артикул производителя: 04176',
      'source':'Карточка WB: характеристики','verification_status':'VERIFIED'}]},
])
def test_reviewed_case_does_not_match_nearby_or_ambiguous_products(override):
    product, question=inputs(**override)
    assert reviewed_winter_answer(question,product) is None


@pytest.mark.parametrize('text', [
    'При какой температуре можно наносить зимой?', 'До какого минуса работает?',
    'Как работает зимой и когда доставите?', 'Как работает зимой на пластиковых фарах?',
    'Можно ли использовать зимой при −25?', 'Убирает ли лёд и сколько ждать?',
])
def test_reviewed_case_does_not_answer_extended_questions(text):
    product, question=inputs(part_number='04107')
    question.text=text
    assert reviewed_winter_answer(question,product) is None


def seed():
    with Session() as db:
        product, question=inputs()
        db.add(product); db.flush()
        db.add(question); db.flush()
        db.add(Draft(id='old-glaco-draft',review_id=question.id,
                     text='По официальным данным пока не удалось подтвердить применимость.',
                     original='По официальным данным пока не удалось подтвердить применимость.',
                     model=official.MODEL,quality={'passed':False,'question_research':{'status':'pending'}}))
        set_setting(db,official.cache_key(question,product),{'at':time.time(),'facts':[]})
        db.commit()


def no_calls(monkeypatch):
    fetch=AsyncMock(side_effect=AssertionError('Official search must not run'))
    model=AsyncMock(side_effect=AssertionError('Draft model must not run'))
    monkeypatch.setattr(official,'collect',fetch)
    monkeypatch.setattr(official.ollama,'structured',model)
    monkeypatch.setattr(official.ollama,'reply_variants',model)
    return fetch,model


def regenerate(client):
    response=client.post('/jobs/single-draft',json={'review_id':'glaco-q','instruction':''})
    assert response.status_code==200,response.text
    job=client.get('/jobs/'+response.json()['id']).json()
    assert job['kind']=='single_question_draft' and job['status']=='completed',job
    return job['id'],job['result']['draft']


def test_glaco_draft_regenerates_with_reviewed_sources_even_after_negative_cache(client, monkeypatch):
    seed()
    fetch, model=no_calls(monkeypatch)
    jobs=set()
    for _ in range(2):
        job_id,draft=regenerate(client)
        jobs.add(job_id)
        assert 'обзор в снег' in draft['text'] and 'не растапливает' in draft['text']
        assert '°' not in draft['text']
        research=draft['quality']['question_research']
        assert research['method']==METHOD and research['status']=='verified'
        assert {source['source'] for source in research['sources']}=={
            'https://www.soft99.co.jp/globalinfo/04107/ru',
            'https://www.soft99.co.jp/en/support/faq/case/detail/12352/',
        }
        assert draft['quality']['passed'],draft['quality']
    assert len(jobs)==2
    fetch.assert_not_awaited(); model.assert_not_awaited()
    with Session() as db:
        question=db.get(Review,'glaco-q'); product=db.get(Product,'106109826')
        saved=db.scalar(select(Draft).where(Draft.review_id==question.id))
        assert not question.is_answered and db.scalar(select(Publication)) is None
        assert official.publication_issue(question,product,saved)==''
        text=saved.text
        saved.text+=' Работает до −50 °C.'
        assert official.publication_issue(question,product,saved)==official.STALE
        saved.text=text
        product.part_number='04176'
        assert official.publication_issue(question,product,saved)==official.STALE


def test_exact_grounding_does_not_approve_pending_owner_rules(client, monkeypatch):
    seed()
    no_calls(monkeypatch)
    async def pending(reply, *_args, **_kwargs):
        return reply, {'matched':20,'checked':False,'passed':False,'status':'pending','issues':[]}
    monkeypatch.setattr(services,'enforce_owner_rules',pending)
    _,draft=regenerate(client)
    assert 'не растапливает' in draft['text']
    assert draft['quality']['question_research']['status']=='verified'
    assert not draft['quality']['passed']
    assert not draft['quality']['owner_rules']['checked']
    with Session() as db:
        assert not db.get(Review,'glaco-q').is_answered
        assert db.scalar(select(Publication)) is None


def test_real_store_rule_blocks_publication_of_locally_grounded_text(client, monkeypatch):
    seed()
    no_calls(monkeypatch)
    with Session() as db:
        db.add(Memory(id='winter-store-rule',kind='GLOBAL_RULE',scope='product:106109826',
                      text='Не использовать слово «наледь».',enabled=True))
        db.commit()
    _,draft=regenerate(client)
    assert 'не растапливает' in draft['text']
    assert draft['quality']['question_research']['status']=='verified'
    assert not draft['quality']['passed']
    assert any('запрещённая фраза' in issue for issue in draft['quality']['owner_rules']['issues'])
    blocked=client.post('/questions/glaco-q/publish')
    assert blocked.status_code==400,blocked.text
    with Session() as db:
        assert not db.get(Review,'glaco-q').is_answered
        assert db.scalar(select(Publication)) is None
