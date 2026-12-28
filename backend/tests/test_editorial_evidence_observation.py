"""Actual local API mutation entrypoints invalidate a staged audit proposal."""
from sqlalchemy import select
from app import unpublished_draft_triage as triage
from app.db import Product,Session,Publication,Action,StoreListing
from test_unpublished_draft_triage import seed,batch,tick,draft_state,mock_models


def current(jid):
    with Session() as db:return triage.current_proposal(db,jid,'r')


def stage(client):
    actor,account=seed(client);jid=batch(actor,account)
    assert tick(jid)=='pending' and tick(jid)=='verified_proposal' and current(jid)
    return jid


def test_actual_owner_official_domain_edit_invalidates_even_without_fact_change(client,mock_models):
    jid=stage(client);before=draft_state()
    r=client.post('/products/pr/official-domain',json={'domain':'test-example.org'})
    assert r.status_code==200,r.text
    assert current(jid) is None and draft_state()==before


def test_actual_owner_fact_add_then_delete_invalidates_current_staged_proof(client,mock_models):
    actor,account=seed(client)
    fact=client.post('/products/pr/facts',json={'text':'Синтетическое применение допускается','source':'Карточка товара','kind':'feature'})
    assert fact.status_code==200,fact.text
    jid=batch(actor,account);assert tick(jid)=='pending' and tick(jid)=='verified_proposal' and current(jid)
    before=draft_state()
    r=client.delete('/products/pr/facts/0');assert r.status_code==200,r.text
    assert current(jid) is None and draft_state()==before
    with Session() as db:assert db.scalar(select(Publication.id)) is None and db.scalar(select(Action.id)) is None


def test_new_exact_counterpart_is_observed_even_when_no_new_instruction(client,mock_models):
    actor,account=seed(client)
    with Session() as db:
        db.get(Product,'pr').part_number='T1';db.commit()
    jid=batch(actor,account);assert tick(jid)=='pending' and tick(jid)=='verified_proposal' and current(jid)
    before=draft_state()
    with Session() as db:
        db.add(Product(id='ozon:store:777',name='Тот же товар',brand='TEST',part_number='T1',marketplace='ozon'));db.commit()
    assert current(jid) is None and draft_state()==before


def test_actual_owner_rule_disable_invalidates_staged_proof(client,mock_models):
    from app.db import Memory
    actor,account=seed(client)
    with Session() as db:
        db.add(Memory(id='synthetic-rule',text='Сохраняйте спокойный тон при ответе.',scope='global',kind='REVIEW_RULE',enabled=True));db.commit()
    jid=batch(actor,account);assert tick(jid)=='pending' and tick(jid)=='verified_proposal' and current(jid)
    before=draft_state()
    result=client.patch('/memory/synthetic-rule/enabled',json={'enabled':False});assert result.status_code==200,result.text
    assert current(jid) is None and draft_state()==before


def test_actual_owner_domain_mutation_during_model_cannot_seal_current_proof(client,mock_models,monkeypatch):
    actor,account=seed(client);jid=batch(actor,account);assert tick(jid)=='pending'
    original=mock_models[0].side_effect;before=draft_state()
    async def overlapping(*args):
        output=await original(*args)
        result=client.post('/products/pr/official-domain',json={'domain':'test-example.org'})
        assert result.status_code==200,result.text
        return output
    monkeypatch.setattr(triage,'primary',overlapping)
    assert tick(jid)=='held' and current(jid) is None and draft_state()==before
