from types import SimpleNamespace
from app.db import Product,Review,Session,Setting,setting
from app.verified_reply_library import COMPLAINT_CATEGORY
from app.learned_reply_templates import edited_candidate
from app.services import review_verified_facts,local_product_facts,trusted_product_facts
from app.verified_instructions import matching_instructions,attach_verified_instructions,exact_catalog_fact_current

URL='/review-library/templates'
FACT='Нанесите средство на поверхность. Выдержите 30 секунд. Протрите салфеткой и смойте водой.'
ANSWER='Здравствуйте! Спасибо за отзыв. '+FACT

def product(id,article='PREC-500',market='wb',brand='POLLY ROLLY'):
    return Product(id=id,name='Очиститель '+article,brand=brand,category='Очистители универсальные',part_number=article,marketplace=market,facts=[{'kind':'instruction','text':FACT,'source':'https://example.test/prec','verification_status':'VERIFIED','source_type':'manufacturer','manufacturer_article':article}])

def add(db,p):
    db.add(p);db.add(Setting(key='official_domain:'+p.id,value='example.test'))

def review(p,msg='Не очень чистит',rating=1):
    return Review(id='synthetic',wb_review_id='synthetic',product_id=p.id,text=msg,rating=rating,marketplace=p.marketplace,risk='NORMAL',manual=False,safety_critical=False,sections={})


def test_exact_product_template_scope(client):
    with Session() as db:
        for p in (product('172177650'),product('other','PREC-600'),product('ozon:1:prec',market='ozon')):add(db,p)
        db.commit()
    selected=client.get('/review-library/template-product',params={'product_id':'172177650','marketplace':'wb'});assert selected.status_code==200
    assert selected.json()['article']=='PREC-500'
    payload={'text':ANSWER,'brand':'POLLY ROLLY','category':COMPLAINT_CATEGORY,'complaint':'Не очень чистит','product_id':'172177650','product_marketplace':'wb'}
    created=client.post(URL,json=payload);assert created.status_code==201,created.text
    tid=created.json()['id'];assert client.post(URL,json=payload).status_code==409
    for query in ('PREC-500','172177650'):
        rows=client.get(URL,params={'marketplace':'wb','q':query}).json()['items'];item=next(v for v in rows if v['id']==tid)
        assert item['product_scope']==selected.json() and item['marketplaces']==['wb']
        assert client.get(URL,params={'marketplace':'ozon','q':query}).json()['total']==0
    assert client.patch(URL+'/'+tid,json={'text':ANSWER.replace('30 секунд','60 секунд'),'revision':0}).status_code==422
    with Session() as db:
        for pid,msg,rating,expected in [('172177650','Не очень чистит',1,ANSWER),('other','Не очень чистит',1,None),('ozon:1:prec','Не очень чистит',1,None),('172177650','Не очень чистит',5,None),('172177650','Не очень чистит, но упаковка порвана',1,None)]:
            p=db.get(Product,pid);r=review(p,msg,rating);facts=review_verified_facts(db,r,p,[])
            assert edited_candidate(db,r,p,[],facts,lambda text:{'passed':True})==expected,(pid,msg,rating)
        p=db.get(Product,'172177650');p.facts=[]
        assert edited_candidate(db,review(p),p,[],[],lambda text:{'passed':True}) is None


def test_general_optional_scope_and_ambiguous_identity(client):
    with Session() as db:
        for p in (product('a'),product('b','OTHER'),product('ozon:1:123',market='ozon'),product('ozon:2:123',market='ozon')):add(db,p)
        db.commit()
    payload={'text':ANSWER,'brand':'POLLY ROLLY','category':COMPLAINT_CATEGORY,'complaint':'Не очень чистит'}
    assert client.post(URL,json=payload).status_code==422
    assert client.get('/review-library/template-product',params={'product_id':'123','marketplace':'ozon'}).status_code==422
    general='Здравствуйте! Спасибо за обратную связь.'
    response=client.post(URL,json={'text':general,'brand':'','category':COMPLAINT_CATEGORY,'complaint':'Не очень чистит'});assert response.status_code==201,response.text
    item=next(v for v in client.get(URL,params={'q':'Спасибо за обратную связь'}).json()['items'] if v['id']==response.json()['id'])
    assert item['product_scope'] is None and item['marketplaces']==['wb','ozon','yandex']
    with Session() as db:
        for pid in ('a','b','ozon:1:123'):
            p=db.get(Product,pid);assert edited_candidate(db,review(p),p,[],[],lambda text:{'passed':True})==general


def test_scoped_history_not_reused_after_revision(client):
    from app.learned_reply_templates import context_key,load_template,similar_candidate,shared_candidate,remember_template,shared_review_key
    from app.verified_reply_library import remember,variants,SHARED_ALIASES_KEY,text_id
    from app.review_context import context_proof
    with Session() as db:add(db,product('172177650'));db.commit()
    created=client.post(URL,json={'text':ANSWER,'brand':'POLLY ROLLY','category':COMPLAINT_CATEGORY,'complaint':'Не очень чистит','product_id':'172177650','product_marketplace':'wb'});assert created.status_code==201
    tid=created.json()['id']
    with Session() as db:
        p=db.get(Product,'172177650');r=review(p);db.add(r);db.flush();facts=review_verified_facts(db,r,p,[]);exact=context_key(r,p,[],facts);candidate=context_key(r,p,[],facts,candidate_group=True);proof={'checked':True,'passed':True,'issues':[],'review_context_proof':context_proof(r,ANSWER)}
        remember(db,exact,'exact',ANSWER,proof,source=r.id,marketplace='wb')
        if candidate:remember(db,candidate,'candidate',ANSWER,proof,source=r.id,marketplace='wb')
        db.add(Setting(key='verified-replies:'+exact[0],value={exact:{'answer':ANSWER,'verdict':proof,'at':9999999999}}))
        alternate=ANSWER.replace('Здравствуйте!','Добрый день!');remember(db,exact,'exact',alternate,proof,source=r.id,marketplace='wb')
        shared=shared_review_key(r,p);remember(db,shared,'shared_candidate',alternate,proof,source=r.id,marketplace='ozon')
        db.add(Setting(key=SHARED_ALIASES_KEY,value={text_id(alternate):tid}))
        db.commit()
        assert not load_template(db,r,p,[],facts,lambda text:{'passed':True})
        assert not similar_candidate(db,r,p,[],facts,lambda text:{'passed':True})
        assert not shared_candidate(db,r,p,[],lambda text:{'passed':True})
        assert not remember_template(db,r,p,[],facts,SimpleNamespace(text='Новый текст',quality={'scoped_owner_template':True}))
    changed=client.patch(URL+'/'+tid,json={'text':ANSWER,'revision':0,'complaint':'Упаковка порвана'});assert changed.status_code==200,changed.text
    with Session() as db:
        p=db.get(Product,'172177650');r=review(p);facts=review_verified_facts(db,r,p,[])
        assert not edited_candidate(db,r,p,[],facts,lambda text:{'passed':True})
        assert not load_template(db,r,p,[],facts,lambda text:{'passed':True})


def test_exact_manufacturer_and_supplier_records(client):
    expected=[('POLLY ROLLY','PREC-500','30 секунд','PREC-600'),('SOFT99','04107','5–10 минут','4107'),('EIKOSHA','A69','3–4 недели','I69'),('EIKOSHA','A24','3–4 недели','A24SET3'),('EIKOSHA','A211','нижнюю сторону не открывать','A211-X')]
    for brand,article,phrase,variant in expected:
        p=SimpleNamespace(brand=brand,part_number=article,name='Одиночный товар',facts=[],id='172177650',marketplace='wb')
        records=matching_instructions(p);assert len(records)==1 and phrase in records[0]['text'] and records[0]['identity_source']
        assert records[0]['source_type']==('supplier' if brand=='POLLY ROLLY' else 'manufacturer')
        p.name='Комплект';assert not matching_instructions(p);p.name='Товар';p.part_number=variant;assert not matching_instructions(p)
        p.part_number=article;p.facts=[{'text':'Артикул производителя: '+variant,'source':'Карточка WB: характеристики','verification_status':'VERIFIED'}];assert not matching_instructions(p)
    assert not matching_instructions(SimpleNamespace(brand='KANGAROO',part_number='320454-X',name='Refill',facts=[]))
    with Session() as db:
        p=product('172177650');p.facts=[];db.add(p);db.flush();assert attach_verified_instructions(db,p)==1
        exact=p.facts[0];assert exact['source_type']=='supplier' and not setting(db,'official_domain:'+p.id,'')
        assert attach_verified_instructions(db,p)==0
        assert local_product_facts(db,p)[0]['text']==exact['text']
        db.add(Setting(key='official_domain:'+p.id,value='pollyrolly.ru'));db.flush()
        p.facts=[{**exact,'source_type':'manufacturer'},{**exact,'source':'https://pollyrolly.ru/another-product'},{**exact,'text':'Нанесите 999 секунд.'}];assert not local_product_facts(db,p)
        assert attach_verified_instructions(db,p)==1
        for pid,market,article in [('other','wb','PREC-500'),('ozon:1:prec','ozon','PREC-500'),('wrong','wb','PREC-600')]:
            other=product(pid,article,market);other.facts=[exact];db.add(other);db.flush();assert not local_product_facts(db,other);assert exact['text'] not in [f['text'] for f in trusted_product_facts(db,other)]


def test_r90_stale_catalog_and_non_catalog(client):
    from app.verified_instructions import instruction_catalog
    from app.question_research import reviewed,official_domains
    p=SimpleNamespace(brand='POLLY ROLLY',part_number='PREC-500',name='PREC-500',facts=[],id='172177650',marketplace='wb');assert reviewed(p)[0]['source_type']=='supplier' and 'pollyrolly.ru' not in official_domains(p)
    with Session() as db:
        p=Product(id='192755696',name='A111',brand='EIKOSHA',part_number='A111',category='Ароматизаторы',marketplace='wb',facts=[]);db.add(p);db.flush();assert attach_verified_instructions(db,p)==1;old=p.facts[0]
        p.part_number='A211';p.name='R90';assert attach_verified_instructions(db,p)==1;current=p.facts[-1]
        assert old in p.facts and old['text'] not in [f['text'] for f in local_product_facts(db,p)]
        source=next(i for i in instruction_catalog() if i['brand']=='EIKOSHA' and i['part_number']=='A69')
        stale={'kind':'instruction','verification_status':'VERIFIED','source_type':'manufacturer','manufacturer_article':'A69','source':source['url'],'text':source['text'],'source_checked_at':source['checked_at']}
        missing={k:v for k,v in stale.items() if k!='manufacturer_article'}
        same={k:v for k,v in current.items() if k!='catalog_instruction'}
        generic={'kind':'instruction','source':'https://www.airspencer.com/faq/faq-297/','source_type':'manufacturer','text':'Разместите устойчиво.','verification_status':'VERIFIED'}
        assert not exact_catalog_fact_current(p,stale) and not exact_catalog_fact_current(p,missing)
        assert exact_catalog_fact_current(p,same) and exact_catalog_fact_current(p,generic)
        p.facts=[old,current,stale,missing,generic];assert stale['text'] not in [f['text'] for f in local_product_facts(db,p)]
        assert generic['text'] in [f['text'] for f in local_product_facts(db,p)]
        p.facts=[*p.facts,{'text':'Артикул производителя: A69','source':'Карточка WB: характеристики','verification_status':'VERIFIED'}];assert not exact_catalog_fact_current(p,same)


def test_scoped_exact_completed_model_proof_only(client, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from app.integrations import ollama
    from app.owner_reply_policy import enforce_owner_rules
    from app.learned_reply_templates import load_template, remember_template
    from app.rule_execution import clear_verdicts
    from app.db import VerifiedReplyContext, Account, StoreProfile, Memory, Draft
    from app.scoped_template_proof import KIND
    from sqlalchemy import select
    with Session() as db:
        add(db,product('172177650'))
        db.add(StoreProfile(id='synthetic-store',provider='wb',name='Synthetic'))
        db.add(Account(id='synthetic-store',encrypted_token='never-used-fake-token'))
        db.commit()
    created=client.post(URL,json={'text':ANSWER,'brand':'POLLY ROLLY','category':COMPLAINT_CATEGORY,
        'complaint':'Не очень чистит','product_id':'172177650','product_marketplace':'wb'})
    assert created.status_code==201
    checker=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(ollama,'structured',checker)
    clear_verdicts()
    # Synthetic rule requires a real completed (mock provider) model group.
    rules=['Пиши по существу жалобы и не выдумывай причину.']
    assess=lambda _: {'passed':True}
    with Session() as db:
        db.add(Memory(id='synthetic-rule',kind='REVIEW_RULE',text=rules[0]));db.flush()
        p=db.get(Product,'172177650');source=review(p)
        source.wb_account_id='synthetic-store'
        db.add(source);db.flush()
        facts=review_verified_facts(db,source,p,rules)
        assert not load_template(db,source,p,rules,facts,assess,exact_answer=ANSWER)
        answer, proof=asyncio.run(enforce_owner_rules(ANSWER,source,p,rules,facts,assess,
            check_only=True,force_full_rule_model=True,group_limit=1))
        assert answer==ANSWER and proof['passed'] and proof['verification_method']=='model',proof
        # Independently test exact proof boundaries, not sentiment-model quality.
        from app import services
        actual_assess=services.assess_reply
        monkeypatch.setattr(services,'assess_reply',lambda *args:{**actual_assess(*args),'passed':True,'issues':[],'text_issues':[]})
        draft=SimpleNamespace(text=answer,quality={'passed':True,'owner_rules':proof,'scoped_owner_template':True})
        assert remember_template(db,source,p,rules,facts,draft)
        db.flush()
        target=review(p);target.id='synthetic-2';target.wb_review_id='synthetic2';target.wb_account_id=source.wb_account_id
        db.add(target);db.flush()
        for changes in ({'text':'Не очень чистит, упаковка порвана'},{'rating':5},{'wb_account_id':'different-store'},{'sections':{'supplement':'Уже всё исправилось'}}):
            altered=review(p);altered.wb_account_id=source.wb_account_id
            for key,value in changes.items():setattr(altered,key,value)
            assert not load_template(db,altered,p,rules,facts,assess,exact_answer=ANSWER)
        assert not load_template(db,target,p,rules+['Новое правило'],facts,assess,exact_answer=ANSWER)
        assert not load_template(db,target,p,rules,[],assess,exact_answer=ANSWER)
        assert not load_template(db,target,p,rules,facts,assess,exact_answer=ANSWER+' Изменение.')
        learned=load_template(db,target,p,rules,facts,assess,exact_answer=ANSWER)
        assert learned and learned[0]==ANSWER and learned[1]['verification_method']=='learned_scoped_exact_context'
        assert 'group_progress' not in learned[1] and learned[1]['verified_groups']==0
        assert learned[1]['scoped_source_group_count']==proof['semantic_groups']
        assert not remember_template(db,target,p,rules,facts,SimpleNamespace(text=answer,
            quality={'passed':True,'owner_rules':learned[1],'scoped_owner_template':True}))
        rows=list(db.scalars(select(VerifiedReplyContext).where(VerifiedReplyContext.kind==KIND)))
        assert len(rows)==1 and rows[0].source_review_id==source.id
        # Actual ordinary draft entrypoint, no model call for the exact certified
        # context. Use the existing fast lane to make unexpected calls fail.
        db.commit()
        generated=asyncio.run(services.generate_draft(db,target.id,fast_only=True))
        assert generated['text']==ANSWER
        saved=db.get(Draft,generated['id'])
        assert saved.quality['owner_rules']['verification_method']=='learned_scoped_exact_context'
        from app.editorial_audit_gate import issue
        from app.scheduled_publication import eligibility_reason
        assert not issue(db,target,saved,lock=True)
        schedule={'publication_low_ratings':True,'publication_all_low_ratings':True}
        assert not eligibility_reason(db,target,saved,schedule)
        did=saved.id
        # SQLite TEST may simulate but never send a reused proof live.
        from app.db import set_setting
        set_setting(db,'test_mode',False);db.flush()
        assert issue(db,target,saved,lock=True)
        set_setting(db,'test_mode',True);set_setting(db,'safe_mode',False)
        monkeypatch.setattr(services,'REAL_PUBLISH',True)
        calls=[]
        class FakeProvider:
            def __init__(self,store):self.store=store
            async def publish(self, db, review, text):
                calls.append((review.id,text))
        monkeypatch.setattr(services,'provider_for',FakeProvider)
        db.commit()
        pending=services.propose_publish(db,[target.id])
        third=review(p);third.id='synthetic-3';third.wb_review_id='synthetic3';third.wb_account_id=source.wb_account_id
        db.add(third);db.commit()
        third_result=asyncio.run(services.generate_draft(db,third.id,fast_only=True))
        good=services.propose_publish(db,[third.id])
        outcome=asyncio.run(services.confirm_action(db,good['id']))
        assert outcome['status']=='completed'
        assert not calls
        import pytest
        with pytest.raises(ValueError):
            asyncio.run(services.confirm_action(db,good['id']))
        db.rollback()
        db.commit()
    assert checker.await_count==1
    assert client.patch(URL+'/'+created.json()['id'],json={'text':ANSWER,'revision':0,'complaint':'Упаковка порвана'}).status_code==200
    with Session() as db:
        p=db.get(Product,'172177650');target=db.get(Review,'synthetic-2')
        assert not load_template(db,target,p,rules,facts,assess,exact_answer=ANSWER)
        from app.review_autonomy import EVIDENCE_STALE
        from app.editorial_audit_gate import issue
        from app.scheduled_publication import eligibility_reason
        saved=db.get(Draft,did)
        assert issue(db,target,saved,lock=True)==EVIDENCE_STALE
        assert eligibility_reason(db,target,saved,schedule)==EVIDENCE_STALE
        from app.rule_change_recheck import needs_verification
        assert needs_verification(db,saved,target,p,rules)
        with pytest.raises(ValueError):
            asyncio.run(services.confirm_action(db,pending['id']))
        db.rollback()
        assert not calls
