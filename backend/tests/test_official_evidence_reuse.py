"""Real draft jobs on synthetic catalog data; search and models are isolated."""
import json
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app import question_research as official
from app.db import Draft, Memory, Product, Publication, Review, Session, StoreProfile

CLEAN = 'Добрый день! Profoam 2000 предназначен для очистки пластиковых поверхностей.'


def seed(article='320409', name='Очиститель Profoam 2000, 600 мл',
         text='Можно ли очистить пластиковые поверхности?', brand='KANGAROO',
         provider='wb', facts=(), client=None):
    store = 'owner' if provider == 'wb' else 'fixture-store'
    with Session() as db:
        if provider != 'wb':
            db.add(StoreProfile(id=store, name='Synthetic', provider=provider))
        db.add(Product(id='fixture-product', name=name, marketplace=provider,
                       brand=brand, part_number=article, category='Автохимия', facts=list(facts)))
        db.flush()
        db.add(Review(id='evidence-question', product_id='fixture-product', text=text, rating=0,
                      marketplace=provider+'_question', wb_review_id='evidence-question', wb_account_id=store))
        db.commit()
    if provider != 'wb':
        activated=client.post('/stores/'+store+'/activate')
        assert activated.status_code==200,activated.text


def job(client):
    response=client.post('/jobs/single-draft',json={'review_id':'evidence-question','instruction':''})
    assert response.status_code==200,response.text
    result=client.get('/jobs/'+response.json()['id']).json()
    assert result['kind']=='single_question_draft' and result['status']=='completed',result
    return result['result']['draft']


def candidate(answer=CLEAN, evidence=None):
    return {'answer':answer,'verdict':'answer','evidence':[0] if evidence is None else evidence,
            'product_quote':'','vehicle_quote':''}


def mock_chain(monkeypatch, responses, remote=()):
    collect=AsyncMock(return_value=list(remote))
    model=AsyncMock(side_effect=responses)
    monkeypatch.setattr(official,'collect',collect)
    monkeypatch.setattr(official.ollama,'structured',model)
    monkeypatch.setattr(official.ollama,'reply_variants',AsyncMock(side_effect=AssertionError('unscoped author')))
    return collect,model


@pytest.mark.parametrize('provider',['wb','ozon','yandex'])
def test_exact_reviewed_facts_run_before_official_search(client,monkeypatch,provider):
    seed(provider=provider,client=client)
    collect,model=mock_chain(monkeypatch,[candidate(),{'supported':True}])
    result=job(client)
    collect.assert_not_awaited()
    assert model.await_count==2
    assert result['quality']['question_research']['method']=='reviewed_exact_evidence'
    assert result['quality']['passed'],result['quality']
    assert 'пластиковых' in result['text']
    with Session() as db:
        assert not db.get(Review,'evidence-question').is_answered
        assert db.scalar(select(Publication)) is None


def manual(**overrides):
    row={'text':'Артикул X123. Наносить на чистое стекло.',
         'source':'https://www.soft99.co.jp/products/X123','kind':'instruction',
         'verified_at':'2026-12-20','verification_status':'VERIFIED'}
    row.update(overrides)
    return row


def test_reuses_owner_verified_official_fact_for_exact_identity(client,monkeypatch):
    seed(brand='SOFT99',article='X123',name='Средство для стекла X123',facts=(manual(),),
         text='На какую поверхность наносить средство?')
    chosen='Добрый день! Наносите средство на чистое стекло.'
    fetch,_=mock_chain(monkeypatch,[candidate(chosen),{'supported':True}])
    result=job(client)
    fetch.assert_not_awaited()
    assert result['quality']['question_research']['status']=='verified'
    assert result['text']==chosen
    with Session() as db:
        q,p=db.get(Review,'evidence-question'),db.get(Product,'fixture-product')
        saved=db.scalar(select(Draft))
        assert not official.publication_issue(q,p,saved)
        saved.text+=' Подходит при −20 °C.'
        assert official.publication_issue(q,p,saved)==official.STALE


@pytest.mark.parametrize('row',[
 manual(verification_status='WEB_UNVERIFIED'),
 manual(researched_at='2026-12-19',verified_by='owner'),
 manual(source='Карточка товара'),
 manual(source='https://unrelated.example/products/X123'),
 manual(source='https://www.soft99.co.jp/products/X124',text='Другой артикул X124.'),
 manual(applicability_scope='brand_category'),
 manual(manufacturer_article='X124'),
])
def test_unconfirmed_snippets_and_unbound_facts_are_not_evidence(row):
    product=Product(id='p',name='Стекло X123',brand='SOFT99',category='',part_number='X123',facts=[row])
    assert official.reviewed(product)==[]


@pytest.mark.parametrize(('article','name','extra','reason'),[
 ('','Очиститель Profoam 2000, 600 мл',[], 'missing_manufacturer_article'),
 ('320409','Очиститель Profoam 2000, 600 мл',[{'text':'Артикул производителя: 320454','source':'Карточка WB: характеристики','verification_status':'VERIFIED'}], 'ambiguous_manufacturer_article'),
 ('320409','Комплект очистителей Profoam 2000, 600 мл',[], 'mixed_product_scope'),
])
def test_missing_or_ambiguous_identity_does_not_lookup(client,monkeypatch,article,name,extra,reason):
    seed(article=article,name=name,facts=extra)
    collect,model=mock_chain(monkeypatch,[])
    result=job(client)
    collect.assert_not_awaited();model.assert_not_awaited()
    assert result['quality']['question_research']['reason']==reason
    assert result['quality']['question_research']['status']=='pending'
    assert not result['quality']['passed']


def page(volume='600 мл', title='Profoam 2000'):
    return {'source':'https://kangaru.ru/product/profoam_2000','title':title,'headings':[title],
            'text':'Артикул: 320409\nОбъём: '+volume+'\nНазначение: очистка пластиковых поверхностей.'}


@pytest.mark.parametrize('volume,title',[('780 мл','Profoam 2000'),('600 мл','Набор Profoam 2000'),('600 мл и 750 мл','Profoam 2000'),('600 мл','Profoam 3000'),('600 мл','Profoam 2000 / Profoam 3000')])
def test_official_page_does_not_accept_other_volume_or_kit(volume,title):
    p=Product(id='p',name='Очиститель Profoam 2000, 600 мл',brand='KANGAROO',category='',part_number='320409',facts=[])
    assert official.product_page(page(),p,'320409')
    assert not official.product_page(page(volume,title),p,'320409')


def test_official_page_rejects_conflicting_article_with_or_without_colon():
    p=Product(id='p',name='Очиститель Profoam 2000, 600 мл',brand='KANGAROO',category='',part_number='320409',facts=[])
    valid=page()
    assert official.product_page(valid,p,'320409')
    for conflict in ('Артикул производителя: 320454','article number 320454'):
        assert not official.product_page({**valid,'text':valid['text']+'\n'+conflict},p,'320409')


def test_incomplete_reviewed_answer_falls_back_to_exact_official_page(client,monkeypatch):
    seed(text='Можно ли очистить пластик и сколько минут выдерживать?')
    def insufficient():
        return {**candidate(),'verdict':'insufficient','evidence':[]}
    remote={'source':'https://kangaru.ru/product/fixture','scope':'product',
            'text':'На пластике: выдержать 3 минуты.', 'verification_status':'VERIFIED','source_type':'manufacturer'}
    answer='Добрый день! Можно использовать на пластике. Выдержите 3 минуты.'
    collect,model=mock_chain(monkeypatch,[insufficient(),candidate(answer),{'supported':True}],[remote])
    result=job(client)
    collect.assert_awaited_once()
    assert result['quality']['question_research']['method']=='official_evidence'
    assert result['quality']['question_research']['status']=='verified'
    assert '3 минуты' in result['text']
    second=json.loads(model.await_args_list[1].args[0][1]['content'])
    assert second['evidence'][0]['text']==remote['text']


def test_unsupported_temperature_fails_even_if_generation_claims_evidence(client,monkeypatch):
    seed(text='Можно ли очистить пластик при −25 °C?')
    collect,model=mock_chain(monkeypatch,[candidate('Добрый день! Подходит для пластика при −25 °C.')])
    result=job(client)
    collect.assert_awaited_once();model.assert_awaited_once()
    assert result['quality']['question_research']['reason']=='incomplete_official_evidence'
    assert result['quality']['question_research']['status']=='pending'
    assert '−25' not in result['text']


def test_independent_verification_blocks_partial_answer(client,monkeypatch):
    seed(text='Можно ли очистить пластик и сколько минут выдерживать?')
    collect,model=mock_chain(monkeypatch,[candidate(),{'supported':False}])
    result=job(client)
    collect.assert_not_awaited();assert model.await_count==2
    assert result['quality']['question_research']['status']=='pending'
    assert not result['quality']['passed']
    assert 'предназначен для очистки' not in result['text']


def test_official_source_does_not_override_store_rule(client,monkeypatch):
    seed()
    with Session() as db:
        db.add(Memory(id='no-phrase',kind='GLOBAL_RULE',scope='product:fixture-product',
                      text='Не использовать фразу «очистки пластиковых поверхностей».',enabled=True))
        db.commit()
    mock_chain(monkeypatch,[candidate(),{'supported':True}])
    result=job(client)
    assert result['quality']['question_research']['status']=='verified'
    assert not result['quality']['passed']
    assert client.post('/questions/evidence-question/publish').status_code==400
    with Session() as db:
        assert db.scalar(select(Publication)) is None



def test_temperature_range_needs_support_for_both_bounds():
    assert official.supported_measurements('Допускается от −5 до +20 °C.',
                                           [{'text':'Рабочий диапазон от -5 до +20 °С.'}])
    assert not official.supported_measurements('Допускается от −25 до +20 °C.',
                                               [{'text':'Рабочий диапазон от -5 до +20 °С.'}])


def test_legacy_official_proof_keeps_original_context_and_reviewed_binds_new_sources(monkeypatch):
    import hashlib
    import time
    p=Product(id='p', name='Очиститель Profoam 2000, 600 мл', brand='KANGAROO',
              category='Автохимия', part_number='320409', facts=[])
    q=Review(id='q',wb_account_id='owner',text='Можно ли очистить пластик?',marketplace='wb_question')
    original=[official.VERSION,q.id,q.wb_account_id,q.text,p.id,p.brand,p.name,p.category,['320409'],[]]
    key=hashlib.sha256(json.dumps(original,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
    value={'version':official.VERSION,'status':'verified','method':'official_evidence','context':key,
           'expires_at':time.time()+900,'answer_hash':hashlib.sha256(CLEAN.encode()).hexdigest()}
    legacy=Draft(model=official.MODEL,text=CLEAN,quality={'question_research':value})
    assert official.reviewed(p)
    assert official.publication_issue(q,p,legacy)==''
    local_value={**value,'method':official.REVIEWED_EXACT,
                 'context':official.proof_key(q,p,official.REVIEWED_EXACT)}
    local=Draft(model=official.MODEL,text=CLEAN,quality={'question_research':local_value})
    assert official.publication_issue(q,p,local)==''
    monkeypatch.setattr(official,'reviewed',lambda _:[])
    assert official.publication_issue(q,p,legacy)==''
    assert official.publication_issue(q,p,local)==official.STALE


def test_draft_job_does_not_read_question_from_another_active_store(client,monkeypatch):
    seed(provider='ozon',client=client)
    collect,model=mock_chain(monkeypatch,[])
    assert client.post('/stores/owner/activate').status_code==200
    response=client.post('/jobs/single-draft',json={'review_id':'evidence-question','instruction':''})
    assert response.status_code==404,response.text
    collect.assert_not_awaited();model.assert_not_awaited()
    with Session() as db:
        assert db.scalar(select(Draft)) is None
