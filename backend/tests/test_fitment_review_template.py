import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.fitment_review_template import owner_type_fact, persist_owner_type, current_owner_types, part_type, candidate, GENERIC, BELT, SOURCE, issues, revoke_owner_type
from app.db import Product, Review, Draft, Memory, Job, Session
from app.services import assess_reply, review_verified_facts
from app.owner_reply_rules import matching_owner_rules
from app.verified_reply_library import install_default_complaint_templates
from app.learned_reply_templates import fitment_owner_candidate
from app.draft_audit import recheck_step
from app.rule_retry import enqueue
from app.rule_execution import verification_key


def fixtures():
    p=Product(id='ozon:store:synthetic', name='Ремень ГРМ SUN SYNTH-001', brand='SUN', part_number='SYNTH-001',
              marketplace='ozon', category='', facts=[])
    r=Review(id='synthetic', wb_account_id='store', wb_review_id='synthetic', product_id=p.id,
             marketplace='ozon', rating=1, text='не подошёл', risk='NORMAL',manual=False,safety_critical=False,sections={})
    f=owner_type_fact(p, SimpleNamespace(id='store',provider='ozon'),'Ремень ГРМ','owner')
    f={**f,"receipt":"synthetic-only", "verified_at":"synthetic-only"}
    p.facts=[f]
    return p,r,{**f,"_current_type_receipt":f["receipt"],"_owner_template_revision":"synthetic-only"}



@pytest.fixture
def verified():
    p,r,_=fixtures()
    p.facts=[]
    with Session() as db:
        install_default_complaint_templates(db)
        db.add(p);db.flush()
        persist_owner_type(db,p,SimpleNamespace(id='store',provider='ozon'),'Ремень ГРМ','owner')
        db.flush()
        f=current_owner_types(db,r,p)[0]
        yield p,r,f


@pytest.mark.parametrize('message,eligible', [('не подошёл',True),('Не подошел.',True),('не подошло',True),
    ('Ремень ГРМ не подошёл',True),('не подошёл, но потом установил',False),('не подошёл VIN ABC123',False),
    ('не подошёл по длине',False),('хороший ремень, не подошёл',False),('не подходит?',False)])
def test_whole_message(message,eligible,verified):
    p,r,f=verified;r.text=message
    assert bool(part_type(r,p,[f])) is eligible


def test_only_bound_type(verified):
    p,r,f=verified
    assert not part_type(r,p,[])
    assert not part_type(r,p,[{**f,'store_id':'other'}])
    # Unpersisted conflicting input cannot create a receipt.
    assert part_type(r,p,[f,{**f,'text':'фильтр воздушный'}])=='ремень грм'
    r.sections={'supplement':'потом подошёл'}
    assert not part_type(r,p,[f])
    for field in ('advantages','disadvantages','comment','supplement'):
        r.sections={field:'подошёл'}
        assert not part_type(r,p,[f])
    r.sections={};p.part_number='other'
    assert not part_type(r,p,[f])


def test_candidate_score(verified):
    p,r,f=verified
    answer=candidate(r,p,[f],[])
    q=assess_reply(r,p,answer,[f])
    assert q['passed'],q
    assert answer==BELT


def test_blocked_exact_new_fact_repair(client,monkeypatch):
    from app.integrations import ollama
    checker=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(ollama,'structured',checker)
    monkeypatch.setattr(ollama,'reply_variants',AsyncMock(side_effect=AssertionError('no model rewrite')))
    p,r,f=fixtures()
    original='Здравствуйте! Спасибо за отзыв. Нам жаль, что товар не подошёл. Обратитесь за уточнением.'
    with Session() as db:
        install_default_complaint_templates(db)
        db.add(p);db.flush();db.add(r)
        persist_owner_type(db,p,SimpleNamespace(id='store',provider='ozon'),'Ремень ГРМ','owner')
        db.add(Memory(id='rule',kind='REVIEW_RULE',text='Отвечай по существу.',enabled=True))
        db.flush()
        rules=matching_owner_rules(db,p);facts=review_verified_facts(db,r,p,rules)
        key=verification_key(original,r,p,rules,[])
        draft=Draft(id='d',review_id=r.id,text=original,original=original,quality={
            'passed':False,'confirmed_repair':{'status':'blocked','input_key':key},
            'owner_rules':{'checked':True,'passed':True,'input_key':key}})
        db.add(draft);db.flush()
        assert fitment_owner_candidate(db,r,p,rules,facts,lambda a:assess_reply(r,p,a,facts))
        job_id=enqueue(db,draft,r,confirmed_repair=True).id;db.commit()
    asyncio.run(recheck_step(job_id))
    with Session() as db:
        draft=db.get(Draft,'d')
        assert draft.revision==2 and draft.quality['confirmed_repair']['status']=='pending'
        assert not draft.quality_passed
    checker.assert_not_awaited()
    for _ in range(8):
        asyncio.run(recheck_step(job_id))
        with Session() as db:
            if db.get(Job,job_id).status=='completed':break
    with Session() as db:
        draft=db.get(Draft,'d')
        assert draft.quality['confirmed_repair']['status']=='rechecked',draft.quality
        assert draft.quality_passed
        from app.services import propose_publish, confirm_action
        from app.db import set_setting
        set_setting(db,'test_mode',True);set_setting(db,'safe_mode',False);db.commit()
        proposal=propose_publish(db,[r.id])
        from app.verified_reply_library import EDITS_KEY
        from app.db import setting
        from app.fitment_review_template import SCENARIO
        edits=setting(db,EDITS_KEY,{})
        original_edits={k:dict(v) for k,v in edits.items()}
        changed={k:{**v,'revision':v.get('revision',0)+1} if v.get('scenario')==SCENARIO else v for k,v in edits.items()}
        set_setting(db,EDITS_KEY,changed);db.commit()
        with pytest.raises(ValueError,match='актуальным сведениям'):
            asyncio.run(confirm_action(db,proposal['id']))
        db.rollback()
        set_setting(db,EDITS_KEY,original_edits);db.commit()
        # Revoke after preparation; confirmation must not trust the saved proof.
        product=db.get(Product,p.id)
        from app.fitment_review_template import _current_receipt_fact
        fact=_current_receipt_fact(db,product,r.wb_account_id)
        revoke_owner_type(db,fact);product.facts=[];db.commit()
        with pytest.raises(ValueError,match='Шаблон VIN'):
            asyncio.run(confirm_action(db,proposal['id']))
        db.rollback()
        with pytest.raises(ValueError,match='Шаблон VIN'):
            propose_publish(db,[r.id])
        db.rollback()
        assert not db.get(Review,r.id).is_answered


def test_saved_return_rule_preserved(verified):
    import json
    from pathlib import Path
    p,r,f=verified
    rules=[item['text'] for item in json.loads((Path(__file__).resolve().parents[1] / 'app/review_rule_pack143.json').read_text())['rules']]
    answer=candidate(r,p,[f],rules)
    assert 'Неиспользованный товар' in answer
    assert assess_reply(r,p,answer,[f])['passed']


def test_new_review_uses_owner_template_not_model_generation(client,monkeypatch):
    from app.integrations import ollama
    from app.services import generate_draft
    from app.db import set_setting
    checker=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(ollama,'structured',checker)
    monkeypatch.setattr(ollama,'reply_variants',AsyncMock(side_effect=AssertionError('no model generation')))
    p,r,f=fixtures()
    with Session() as db:
        install_default_complaint_templates(db)
        set_setting(db,'test_mode',True)
        db.add(p);db.flush();db.add(r)
        persist_owner_type(db,p,SimpleNamespace(id='store',provider='ozon'),'Ремень ГРМ','owner')
        db.add(Memory(id='rule',kind='REVIEW_RULE',text='Отвечай по существу.',enabled=True))
        db.commit()
        result=asyncio.run(generate_draft(db,r.id))
        assert result['text']==BELT
        assert result['model']=='owner-template-1.0'
        assert result['quality'].get('owner_rules')
        assert result['quality']['owner_rules'].get('checked') is False or result['quality']['owner_rules'].get('passed') is True
        assert not db.get(Review,r.id).is_answered
        assert checker.await_count>0


def test_stale_template_rejected_without_current_exact_product_fact(verified):
    p,r,f=verified
    assert assess_reply(r,p,BELT,[f])['passed']
    q=assess_reply(r,p,BELT,[])
    assert not q['passed']
    assert any('Шаблон VIN' in issue for issue in q['issues'])


def test_unstructured_catalog_type_never_authority():
    p,r,_=fixtures()
    f={'kind':'feature','source':'Карточка товара','source_type':'marketplace','imported_from':'ozon-catalog',
       'verification_status':'VERIFIED','text':'Описание: Универсальный аксессуар\nТип товара: Ремень ГРМ'}
    p.facts=[f]
    assert not candidate(r,p,[f],[])
    f['text']='Тип товара: Ремень ГРМ'
    assert not candidate(r,p,[f],[])


def test_receipt_required_and_revocable(client):
    p,r,marked=fixtures()
    with Session() as db:
        install_default_complaint_templates(db)
        db.add(p);db.flush()
        assert not current_owner_types(db,r,p) # forged or restored fact alone
        f=persist_owner_type(db,p,SimpleNamespace(id='store',provider='ozon'),'Ремень ГРМ','owner')
        facts=current_owner_types(db,r,p)
        assert candidate(r,p,facts,[])==BELT
        revoke_owner_type(db,f)
        p.facts=[]
        assert not candidate(r,p,facts,[])
        assert issues(r,p,facts,BELT.replace('Спасибо за отзыв. ','Благодарим за отзыв. '))
        db.flush()
        p.facts=[f]
        assert not current_owner_types(db,r,p)


@pytest.mark.parametrize('message', ['думал не подойдёт, но подошло','не подошел размер упаковки','не подойдет?','не подошёл, но качественный'])
def test_unrelated_or_resolved(message):
    p,r,f=fixtures();r.text=message
    assert not candidate(r,p,[f],[])


def test_other_part_type_uses_generic():
    p,r,_=fixtures()
    p.facts=[]
    with Session() as db:
        install_default_complaint_templates(db)
        db.add(p);db.flush()
        persist_owner_type(db,p,SimpleNamespace(id='store',provider='ozon'),'Фильтр масляный','owner')
        db.flush()
        assert candidate(r,p,current_owner_types(db,r,p),[])==GENERIC
