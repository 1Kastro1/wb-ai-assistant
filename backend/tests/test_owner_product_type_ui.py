"""Synthetic UI request contract; no real supplier or marketplace calls."""
from app.db import Product, Session, Setting
from app.fitment_review_template import identity, receipt_key, SOURCE, _current_receipt_fact, _ledger_key



def view_product(client,pid):
    return next(p for p in client.get('/products/page').json()['items'] if p['id']==pid)


def owner_cas(client,pid):
    state=view_product(client,pid)['owner_type_state']
    return {'expected_previous_receipt':state.get('receipt'),'expected_owner_type_revision':state['revision']}


def test_exact_owner_type_request_and_stale_identity(client):
    owner_store=client.get('/stores').json()['items'][0]['id']
    store=client.post('/stores',json={'name':'Synthetic Ozon','provider':'ozon'}).json()['id']
    assert client.post('/stores/'+store+'/activate').status_code==200
    pid='ozon:'+store+':123'
    with Session() as db:
        p=Product(id=pid,name='Ремень ГРМ тест',brand='SUN',part_number='SYNTH-001',marketplace='ozon',facts=[])
        db.add(p);db.commit(); expected=identity(p)
    payload={'text':'Ремень ГРМ','source':SOURCE,'kind':'product_type','expected_identity':expected,'expected_store_id':store,**owner_cas(client,pid)}
    path='/products/'+pid+'/facts'
    assert client.post(path,json={**payload,'expected_store_id':owner_store}).status_code==409
    assert client.post(path,json={**payload,'expected_identity':{**expected,'part_number':'different'}}).status_code==409
    assert client.post(path,json={**payload,'source':'Карточка товара'}).status_code==400
    assert client.post(path,json={**payload,'text':'Unknown'}).status_code==400
    with Session() as db:
        assert db.get(Product,pid).facts==[]
    response=client.post(path,json=payload)
    assert response.status_code==200,response.text
    with Session() as db:
        fact=_current_receipt_fact(db,db.get(Product,pid),store)
        assert fact['type_identity']==expected and fact['store_id']==store
        assert fact['source']==SOURCE and fact['receipt'] and fact['kind']=='product_type'
        assert db.get(Setting,receipt_key(fact)).value==fact
        assert db.get(Product,pid).category=='' or db.get(Product,pid).category is None
    # Generic confirmed facts continue to use their existing payload and source.
    legacy=client.post(path,json={'text':'Тестовая инструкция','source':'Карточка товара'})
    assert legacy.status_code==200,legacy.text
    with Session() as db:
        assert db.get(Product,pid).facts[-1]['kind']=='instruction'
        assert 'expected_identity' not in db.get(Product,pid).facts[-1]
        assert 'expected_store_id' not in db.get(Product,pid).facts[-1]
        p=db.get(Product,pid);p.part_number='SYNTH-002';db.commit()
    stale=client.post(path,json=payload)
    assert stale.status_code==409
    with Session() as db:
        assert _current_receipt_fact(db,db.get(Product,pid),store) is None


def test_owner_receipt_cas_and_no_cross_store_generic_delete(client):
    from app.db import StoreProfile, StoreListing, User, public
    from app.main import app
    from fastapi.testclient import TestClient
    from argon2 import PasswordHasher
    pid='900000001'
    with Session() as db:
        db.add_all([StoreProfile(id='synthetic-a',name='Synthetic A',provider='wb'),
                    StoreProfile(id='synthetic-b',name='Synthetic B',provider='wb'),
                    Product(id=pid,name='Synthetic timing belt',brand='SYNTH',part_number='SYNTH-01',marketplace='wb',
                            facts=[{'kind':'feature','text':'Synthetic fact','source':'Карточка товара'},
                                   {'kind':'product_type','source':SOURCE,'store_id':'synthetic-a','receipt':'legacy-a'},
                                   {'kind':'product_type','source':SOURCE,'store_id':'synthetic-b','receipt':'legacy-b'}]),
                    StoreListing(store_id='synthetic-a',product_id=pid),
                    StoreListing(store_id='synthetic-b',product_id=pid),
                    User(id='synthetic-user',username='synthetic-user',display_name='Synthetic user',
                         password_hash=PasswordHasher().hash('synthetic-password-only-123'),
                         role='member',permissions=['data:read','wb:operate'],store_ids=['synthetic-a'])])
        db.commit()
        expected=identity(db.get(Product,pid))
    path='/products/'+pid+'/facts'
    payload={'text':'Ремень ГРМ','source':SOURCE,'kind':'product_type','expected_identity':expected}
    receipts={}
    for store in ('synthetic-a','synthetic-b'):
        assert client.post('/stores/'+store+'/activate').status_code==200
        result=client.post(path,json={**payload,'expected_store_id':store,**owner_cas(client,pid)})
        assert result.status_code==200,result.text
        status=result.json()['owner_type_state']
        assert status['state']=='confirmed' and status['store_id']==store
        receipts[store]=status['receipt']
        assert result.json()['facts'][-1]=={'kind':'owner_type_private'}
    assert client.post('/stores/synthetic-a/activate').status_code==200
    view=next(p for p in client.get('/products/page').json()['items'] if p['id']==pid)
    assert view['owner_type_state']['receipt']==receipts['synthetic-a']
    assert receipts['synthetic-b'] not in str(view)
    assert view['facts'][1:]==[{'kind':'owner_type_private'}]*2
    with TestClient(app,headers={'Origin':'http://127.0.0.1:3000'}) as member:
        logged=member.post('/auth/login',json={'username':'synthetic-user','password':'synthetic-password-only-123'})
        assert logged.status_code==200,logged.text
        member.headers['X-CSRF-Token']=logged.json()['csrf']
        assert member.post('/stores/synthetic-a/activate').status_code==200
        assert member.post(path,json={**payload,'expected_store_id':'synthetic-a'}).status_code==403
        assert member.delete(path+'/2').status_code==403
        assert member.delete('/products/'+pid+'/owner-type/'+receipts['synthetic-a']).status_code==403
        m=next(p for p in member.get('/products/page').json()['items'] if p['id']==pid)
        assert 'owner_type_state' not in m
        assert all(r not in str(m) for r in receipts.values())
        # Ordinary authorized generic deletion still uses exact original index.
        assert member.delete(path+'/0?expected_revision='+m['facts_revision']).status_code==200
    # Owner must use receipt endpoint, and cannot delete another store receipt.
    assert client.delete(path+'/1').status_code==403
    assert client.delete('/products/'+pid+'/owner-type/'+receipts['synthetic-b']).status_code==409
    updated=client.post(path,json={**payload,'text':'Ремень приводной','expected_store_id':'synthetic-a',**owner_cas(client,pid)}).json()
    new_receipt=updated['owner_type_state']['receipt']
    assert new_receipt!=receipts['synthetic-a']
    assert client.delete('/products/'+pid+'/owner-type/'+receipts['synthetic-a']).status_code==409
    assert client.delete('/products/'+pid+'/owner-type/'+new_receipt).status_code==200
    with Session() as db:
        p=db.get(Product,pid)
        assert len(p.facts)==2 and p.facts[1]['store_id']=='synthetic-b'
        assert db.get(Setting,_ledger_key(pid,'synthetic-a')) is None
        assert _current_receipt_fact(db,p,'synthetic-b')['receipt']==receipts['synthetic-b']
        assert public(p)['facts']==[{'kind':'owner_type_private'}]*2
    assert client.post('/stores/synthetic-b/activate').status_code==200
    assert client.delete('/products/'+pid+'/owner-type/'+receipts['synthetic-b']).status_code==200
    with Session() as db:
        assert db.get(Setting,_ledger_key(pid,'synthetic-b')) is None
        assert len(db.get(Product,pid).facts)==2


def test_new_catalog_conflict_invalidates_existing_receipt_and_blocks_mint(client):
    from app.db import StoreProfile, StoreListing, Review
    from app.fitment_review_template import current_owner_types
    from app.verified_reply_library import install_default_complaint_templates
    pid='900000002';store='synthetic-a'
    with Session() as db:
        db.add_all([StoreProfile(id=store,name='Synthetic A',provider='wb'),
                    Product(id=pid,name='Synthetic timing belt',brand='SYNTH',part_number='SYNTH-01',marketplace='wb',facts=[]),
                    StoreListing(store_id=store,product_id=pid)])
        install_default_complaint_templates(db);db.commit()
        expected=identity(db.get(Product,pid))
    assert client.post('/stores/'+store+'/activate').status_code==200
    path='/products/'+pid+'/facts'
    payload={'text':'Ремень ГРМ','source':SOURCE,'kind':'product_type','expected_identity':expected,'expected_store_id':store,**owner_cas(client,pid)}
    assert client.post(path,json=payload).status_code==200
    review=Review(product_id=pid,marketplace='wb',wb_account_id=store)
    with Session() as db:
        p=db.get(Product,pid)
        assert current_owner_types(db,review,p)
        receipt=_current_receipt_fact(db,p,store)
        p.facts=[{'kind':'feature','source':'Карточка WB: synthetic','verification_status':'VERIFIED',
                          'text':'Артикул производителя: SYNTH-02'}]
        db.commit()
        assert identity(p) is None
        assert not current_owner_types(db,review,p)
        assert _current_receipt_fact(db,p,store) is None
    assert client.post(path,json=payload).status_code==409
    # Legacy owner API without expected identity also fails closed.
    assert client.post(path,json={'text':'Ремень ГРМ','source':SOURCE,'kind':'product_type'}).status_code==409
    view=next(p for p in client.get('/products/page').json()['items'] if p['id']==pid)
    assert view['owner_type_state']['state']=='identity_conflict'
    assert 'receipt' not in view['owner_type_state']
    with Session() as db:
        p=db.get(Product,pid);p.facts=[];p.name='Synthetic NGK timing belt';db.commit()
        assert identity(p) is None
        assert not current_owner_types(db,review,p)
    assert client.post(path,json=payload).status_code==409
    # Conflict disappears in a later authoritative card write: old receipt
    # must not silently reactivate.
    with Session() as db:
        p=db.get(Product,pid);p.name=expected['name'];db.commit()
        assert identity(p)==expected
        assert not current_owner_types(db,review,p)
        assert _current_receipt_fact(db,p,store) is None
    assert view_product(client,pid)['owner_type_state']['state']=='needs_reconfirmation'
    assert client.post(path,json=payload).status_code==409
    assert client.post(path,json={**payload,**owner_cas(client,pid)}).status_code==200


def test_restored_or_tampered_receipt_never_displayed_as_confirmed(client):
    from app.db import StoreProfile,StoreListing
    from app.fitment_review_template import owner_type_fact
    pid='900000003';store='synthetic-a'
    with Session() as db:
        profile=StoreProfile(id=store,name='Synthetic A',provider='wb')
        p=Product(id=pid,name='Synthetic timing belt',brand='SYNTH',part_number='SYNTH-01',marketplace='wb',facts=[])
        db.add_all([profile,p,StoreListing(store_id=store,product_id=pid)])
        db.flush()
        fact={**owner_type_fact(p,profile,'Ремень ГРМ','synthetic-owner'),
              'receipt':'a'*32,'verified_at':'synthetic'}
        p.facts=[fact];db.commit()
    assert client.post('/stores/'+store+'/activate').status_code==200
    view=next(p for p in client.get('/products/page').json()['items'] if p['id']==pid)
    assert view['owner_type_state']['state']=='needs_reconfirmation'
    assert 'receipt' not in view['owner_type_state']
    assert view['facts']==[{'kind':'owner_type_private'}]
    assert client.delete('/products/'+pid+'/owner-type/'+'a'*32).status_code==409

def test_two_tabs_owner_and_generic_cas_with_stable_private_position(client):
    from app.db import StoreProfile,StoreListing
    pid='900000004';store='synthetic-a'
    generic=lambda text:{'kind':'feature','text':text,'source':'Карточка товара'}
    with Session() as db:
        db.add_all([StoreProfile(id=store,name='Synthetic A',provider='wb'),
                    Product(id=pid,name='Synthetic timing belt',brand='SYNTH',part_number='SYNTH-01',marketplace='wb',facts=[generic('A')]),
                    StoreListing(store_id=store,product_id=pid)])
        db.commit()
        expected=identity(db.get(Product,pid))
    assert client.post('/stores/'+store+'/activate').status_code==200
    path='/products/'+pid+'/facts'
    payload={'text':'Ремень ГРМ','source':SOURCE,'kind':'product_type','expected_identity':expected,'expected_store_id':store}
    initial={**payload,**owner_cas(client,pid)}
    assert client.post(path,json=payload).status_code==409
    assert client.post(path,json=initial).status_code==200
    with Session() as db:
        p=db.get(Product,pid);p.facts=p.facts+[generic('B'),generic('C')];db.commit()
    tab=view_product(client,pid)
    stale={**payload,'expected_previous_receipt':tab['owner_type_state']['receipt'],
           'expected_owner_type_revision':tab['owner_type_state']['revision']}
    newer=client.post(path,json={**stale,'text':'Ремень приводной'})
    assert newer.status_code==200,newer.text
    assert newer.json()['facts']==tab['facts']  # confirmed label is never a raw catalog fact
    assert newer.json()['facts_revision']==tab['facts_revision']
    assert client.post(path,json=stale).status_code==409
    assert view_product(client,pid)['owner_type_state']['label']=='ремень приводной'
    assert client.delete(path+'/1').status_code==409  # old unsafe index-only client
    assert client.delete(path+'/1?expected_revision='+tab['facts_revision']).json()['removed']['text']=='B'
    after=view_product(client,pid)
    assert client.delete('/products/'+pid+'/owner-type/'+after['owner_type_state']['receipt']).status_code==200
    # Separate receipt deletion never shifts generic facts. An older snapshot
    # BEFORE generic B deletion cannot now delete C at index1.
    assert client.delete(path+'/1?expected_revision='+tab['facts_revision']).status_code==409
    assert view_product(client,pid)['facts_revision']==after['facts_revision']
    assert client.post(path,json=initial).status_code==409  # null ABA after add/remove
    assert view_product(client,pid)['facts']==[generic('A'),generic('C')]
    assert client.post(path,json={**payload,**owner_cas(client,pid)}).status_code==200


def test_generic_verify_snapshot_rejects_stale_index(client):
    from app.db import StoreProfile,StoreListing
    pid='900000005';store='synthetic-a'
    f=lambda text:{'kind':'feature','text':text,'source':'https://example.com/guide','verification_status':'WEB_UNVERIFIED'}
    with Session() as db:
        db.add_all([StoreProfile(id=store,name='Synthetic A',provider='wb'),
                    Product(id=pid,name='Synthetic timing belt',brand='SYNTH',part_number='SYNTH-01',marketplace='wb',facts=[f('A'),f('B')]),
                    StoreListing(store_id=store,product_id=pid)])
        db.commit()
    assert client.post('/stores/'+store+'/activate').status_code==200
    assert client.post('/products/'+pid+'/official-domain',json={'domain':'example.com'}).status_code==200
    path='/products/'+pid+'/facts'
    stale=view_product(client,pid)['facts_revision']
    assert client.delete(path+'/0?expected_revision='+stale).status_code==200
    assert client.post(path+'/0/verify?expected_revision='+stale).status_code==409
    assert client.post(path+'/0/verify').status_code==409
    fresh=view_product(client,pid)['facts_revision']
    result=client.post(path+'/0/verify?expected_revision='+fresh)
    assert result.status_code==200,result.text
    assert result.json()['facts'][0]['text']=='B'
    assert result.json()['facts'][0]['verification_status']=='VERIFIED'
