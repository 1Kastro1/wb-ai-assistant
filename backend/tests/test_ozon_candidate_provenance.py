"""Synthetic source-only tests; no marketplace writes or model weights."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select
from app import config, services, model_router, ozon_candidate_provenance as g
from app.db import Session, Account, StoreProfile, Product, Review, Draft, Setting, set_setting
from app.integrations import guard, upsert_market_review
from app.security import encrypt_secret

MODEL = 'synthetic-instruct:4b'
D = 'b' * 64
TEXT = 'После раскрытия внутренний край цепляется за пальцы. Перегородки переставлять неудобно.'
ANSWER = 'Здравствуйте! Сожалеем, что при использовании органайзера внутренний край цепляется за пальцы, а переставлять перегородки неудобно. Спасибо, что сообщили об этих замечаниях.'


@pytest.fixture
def cfg(monkeypatch,tmp_path):
    monkeypatch.setattr(g,'FENCE_ROOT',tmp_path/'phase1-fence')
    for m in (config, services, model_router):
        monkeypatch.setattr(m, 'MODEL', MODEL)
    monkeypatch.setattr(config, 'SUPERVISOR_MODEL', '')
    monkeypatch.setattr(config, 'REAL_PUBLISH', False)
    monkeypatch.delenv('WB_LIVE_CANARY_ONLY', raising=False)
    monkeypatch.setenv('WB_OZON_TEST_CANDIDATE_ONLY', g.MODE)
    monkeypatch.setenv('WB_RELEASE_SHA', 'a' * 40)
    monkeypatch.setenv('WB_OZON_TEST_CANDIDATE_SINCE', (datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat())
    monkeypatch.setenv('WB_OZON_TEST_CANDIDATE_MODELS', json.dumps({MODEL:{'digest':D,'license':'Apache-2.0'}}))
    with Session() as db:
        db.add(StoreProfile(id='s', provider='ozon', name='Synthetic', config={'client_id':'123'}))
        db.add(Account(id='s', encrypted_token=encrypt_secret('SYNTHETIC-NOT-A-REAL-KEY')))
        db.add(Product(id='ozon:s:123', name='Синтетический органайзер', brand='SYNTHETIC', category='Органайзер', part_number='T1', marketplace='ozon'))
        set_setting(db, 'test_mode', True)
        set_setting(db, 'editorial_action_cards_enabled', False)
        set_setting(db, 'automation_schedule', {'publication_enabled':False,'publication_markets':{'wb':False,'ozon':False,'yandex':False}})
        db.commit()
    assert g.config()


def receipt(db, ext='r', *, absent=True, old=False):
    at = (datetime.now(timezone.utc)-timedelta(days=1) if old else datetime.now(timezone.utc)).isoformat()
    row = upsert_market_review(db, db.get(StoreProfile,'s'), ext, 123, 'Синтетический органайзер', 'SYNTHETIC',
                               2,TEXT,at,sections={'advantages':'','disadvantages':'','comment':TEXT},
                               provenance_absent=absent)
    db.commit()
    return row


def test_pending_seal_no_approval_and_never_reseal(cfg):
    with Session() as db:
        r = receipt(db)
        claim = g.claim(db,r.id)
        assert claim['state']=='claimed' and g.claim(db,r.id) is None
        assert db.get(Setting,g.KEY,populate_existing=True).value==claim
        p = db.get(Product,r.product_id)
        rules = services.matching_owner_rules(db,p)
        facts = services.review_verified_facts(db,r,p,rules)
        c = g.context_key(r,p,rules,facts)
        q = {'passed':False,'owner_rules':{'continuation':True,'checked':False},'timing':{
             'route':'model','initial_text_accepted':False,'model_requests':{'responses':1,'by_phase':{'reply_candidate':1}}}}
        d = Draft(id='d',review_id=r.id,text=ANSWER,original=ANSWER,model=MODEL,quality=q)
        assert g.seal(db,d,r,q,claim,g.config(),g.config(),g.digest(ANSWER),c,('a'*64,'c'*64))
        db.add(d)
        db.commit()
        assert g.source_matches_snapshot(db,d,r,p,rules,facts)
        assert d.quality==q and not d.quality_passed
        assert g.learning_blocked(db,r)
        unrelated=receipt(db,'different-receipt')
        assert not g.learning_blocked(db,unrelated)
        from app.learned_reply_templates import remember_template
        assert not remember_template(db,r,p,rules,facts,d)
        assert g.claim(db,r.id) is None
        d.text += '!';d.revision=2
        assert not g.source_matches_snapshot(db,d,r,p,rules,facts)
        db.delete(d);db.delete(r);db.commit()
        r2=receipt(db)
        assert g.claim(db,r2.id) is None
        assert db.get(Setting,g.KEY).value['state']=='sealed'


@pytest.mark.parametrize('bad',['old','no_absent','not_test','publication','editorial','default','v1'])
def test_fails_closed(cfg,monkeypatch,bad):
    with Session() as db:
        if bad=='not_test':set_setting(db,'test_mode',False)
        if bad=='publication':set_setting(db,'automation_schedule',{'publication_enabled':False,'publication_markets':{'wb':False,'ozon':True,'yandex':False}})
        if bad=='editorial':set_setting(db,'editorial_action_cards_enabled',True)
        if bad=='default':monkeypatch.delenv('WB_OZON_TEST_CANDIDATE_ONLY')
        if bad=='v1':monkeypatch.setenv('WB_LIVE_CANARY_ONLY','test')
        db.commit()
        r=receipt(db,absent=bad!='no_absent',old=bad=='old')
        assert g.claim(db,r.id) is None
        row=db.get(Setting,g.KEY,populate_existing=True)
        assert row is None if bad in ('old','default') else row.value['state']=='withheld'


@pytest.mark.parametrize("mode",["complete","pending","repair","wrong_model","missing_model","ordinary_timestamp"])
def test_real_generation_entry_mock_local_transport_only(cfg,monkeypatch,mode):
    pending=mode=="pending"
    calls=[]
    async def transport(req):
        op=next(k for k,v in guard.ENDPOINTS.items() if v==(req.method,str(req.url.copy_with(query=None))))
        calls.append(op)
        if op==('ollama','health'):
            with Session() as audit:
                assert audit.get(Setting,g.KEY).value['state']=='claimed'
            return httpx.Response(200,json={'models':[{'name':MODEL,'digest':D}]})
        assert op==('ollama','chat'), 'Unexpected provider egress'
        body=json.loads(req.content)
        assert body['model']==MODEL
        properties=set((body.get('format') or {}).get('properties') or {})
        assert properties in ({'variants'}, {'compliant','violations','revised_answer'}, set())
        if properties=={'variants'} and mode=='ordinary_timestamp':
            with Session() as other:
                value=dict(other.get(Setting,'automation_schedule').value)
                before=g.mode_epoch(other)
                set_setting(other,'automation_schedule',{**value,'last_reviews:s':12345})
                other.commit()
                assert g.mode_epoch(other)==before
        if properties=={'variants'}:out=json.dumps({'variants':[('Здравствуйте! Мы гарантируем возврат денег и замену товара.' if mode=='repair' else ANSWER)]},ensure_ascii=False)
        elif properties:
            if pending:
                raise httpx.ReadTimeout('synthetic checker timeout',request=req)
            out=json.dumps({'compliant':True,'violations':[],'revised_answer':''})
        else:out=ANSWER
        result={'model':MODEL,'done':True,'done_reason':'stop','prompt_eval_count':100,'message':{'content':out}}
        if properties=={'variants'} and mode=='wrong_model':result['model']='unrelated:4b'
        if properties=={'variants'} and mode=='missing_model':result.pop('model')
        return httpx.Response(200,json=result)
    monkeypatch.setattr(guard,'transport',httpx.MockTransport(transport))
    from app.db import Memory
    with Session() as db:
        db.add(Memory(id='rule',text='Ответьте на все существенные замечания покупателя по существу, не придумывая причины.',kind='REVIEW_RULE',scope='global',enabled=True))
        db.commit()
        r=receipt(db)
        result=asyncio.run(services.generate_draft(db,r.id))
        d=db.scalar(select(Draft).where(Draft.review_id==r.id))
        row=db.get(Setting,g.KEY,populate_existing=True)
        if mode in ('repair','wrong_model','missing_model'):
            assert d and d.text==ANSWER and d.model==MODEL
            assert row.value['state']=='claimed' and 'body' not in row.value
            assert calls.count(('ollama','health'))==1
            return
        assert d and row.value['state']=='sealed', (result['model'],result['quality']['timing'], row.value['state'])
        assert calls.count(('ollama','health'))==2
        assert row.value['request_sha256'] and row.value['response_sha256']
        assert g.learning_blocked(db,r)
        if pending:
            assert d.quality['timing']['initial_text_accepted'] is False
            assert not d.quality_passed and d.quality['owner_rules']['checked'] is False
        else:
            assert d.quality_passed
        from app.db import VerifiedReplyText, VerifiedReplyContext
        assert not db.scalar(select(VerifiedReplyText)) and not db.scalar(select(VerifiedReplyContext))
        assert not d.quality.get('live_canary_source_v1')
        p=db.get(Product,r.product_id)
        rules=services.matching_owner_rules(db,p)
        facts=services.review_verified_facts(db,r,p,rules)
        assert g.source_matches_snapshot(db,d,r,p,rules,facts)
        assert g.claim(db,r.id) is None
        if mode=='complete':
            from app.review_library_audit import inspect_review
            from app.db import Job
            db.add(Job(id='phase1-audit',kind='review_library_audit',status='running',result={}));db.commit()
            out=asyncio.run(inspect_review('phase1-audit',r.id,Session))
            assert not out.get('template_id')
            assert not db.scalar(select(VerifiedReplyText)) and not db.scalar(select(VerifiedReplyContext))
            # Historical proof can exist from a restored/modifed DB. It may
            # remain as-is, but must not be indexed to any new shared context.
            from app.learned_reply_templates import context_key,backfill_shared_replies
            from app.verified_reply_library import text_id
            db.expire_all()
            d=db.get(Draft,d.id)
            tid=text_id(d.text)
            db.add(VerifiedReplyText(id=tid,text=d.text));db.flush()
            db.add(VerifiedReplyContext(id='historical-exact',template_id=tid,context_key=context_key(r,p,rules,facts),
                        kind='exact',verdict=d.quality['owner_rules'],source_review_id=r.id,source_marketplace='ozon',verified_at=1))
            db.commit()
            assert backfill_shared_replies(db)['indexed']==0
            assert not db.scalar(select(VerifiedReplyContext).where(VerifiedReplyContext.kind=='shared_candidate'))

def test_concurrent_first_claim_single_winner(cfg):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    with Session() as db:
        rid=receipt(db).id
    barrier=Barrier(2)
    def contender():
        with Session() as db:
            barrier.wait(timeout=5)
            return g.claim(db,rid)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(contender);b=pool.submit(contender)
        claims=[a.result(timeout=15),b.result(timeout=15)]
    assert sum(c is not None for c in claims)==1
    with Session() as db:
        assert g.claim(db,rid) is None
        assert db.get(Setting,g.KEY).value['state']=='claimed'


@pytest.mark.parametrize('change',['review','model','schedule','digest','candidate','context','body','trial','repair'])
def test_seal_not_retrofit_on_changed_proof(cfg,monkeypatch,change):
    with Session() as db:
        r=receipt(db);claim=g.claim(db,r.id)
        p=db.get(Product,r.product_id);rules=services.matching_owner_rules(db,p);facts=services.review_verified_facts(db,r,p,rules)
        c=g.context_key(r,p,rules,facts)
        q={'passed':False,'timing':{'route':'model','initial_text_accepted':False,
                                   'model_requests':{'responses':1,'by_phase':{'reply_candidate':1}}}}
        d=Draft(id='d',review_id=r.id,text=ANSWER,original=ANSWER,model=MODEL,quality=q)
        before=after=g.config();sha=g.digest(ANSWER)
        if change=='review':r.text+=' Другое замечание';db.flush()
        if change=='model':d.model='other'
        if change=='schedule':set_setting(db,'test_mode',False);db.flush()
        if change=='digest':after={**after,'primary':'other'}
        if change=='candidate':sha='f'*64
        if change=='context':c='f'*64
        if change=='body':d.text+='!'
        if change=='trial':q['editorial_test_only']={'test_only':True}
        if change=='repair':q['confirmed_repair']={'status':'pending'}
        assert not g.seal(db,d,r,q,claim,before,after,sha,c,('a'*64,'c'*64))
        db.rollback()
        assert g.claim(db,r.id) is None
        assert db.get(Setting,g.KEY,populate_existing=True).value['state']=='claimed'


def test_capture_exact_transport_candidate_and_no_cross_route(cfg):
    raw={'model':MODEL,'messages':[{'role':'user','content':'synthetic'}]}
    with Session() as db:
        r=receipt(db);claim=g.claim(db,r.id);bind=db.get_bind()
    with g.capture(claim,bind):
        g.note_model_request('OWNER_RULES',raw)
        g.note_model_response('OWNER_RULES',raw,ANSWER,MODEL)
        assert not g.candidate_origin(ANSWER)
        g.note_model_request('REPLY_CANDIDATE',raw)
        g.note_model_response('REPLY_CANDIDATE',raw,json.dumps({'variants':[ANSWER]},ensure_ascii=False),None)
        assert not g.candidate_origin(ANSWER)
        g.note_model_response('REPLY_CANDIDATE',raw,json.dumps({'variants':[ANSWER]},ensure_ascii=False),'wrong-model')
        assert not g.candidate_origin(ANSWER)
        g.note_model_response('REPLY_CANDIDATE',raw,json.dumps({'variants':[ANSWER]},ensure_ascii=False),MODEL)
        assert g.candidate_origin(ANSWER)[0]==g.fingerprint(raw)
        g.note_model_request('STANDARD',{**raw,'stream':False})
        g.note_model_response('STANDARD',{**raw,'stream':False},ANSWER,MODEL)
        assert not g.candidate_origin(ANSWER) # ambiguous provenance
    assert not g.candidate_origin(ANSWER)


def test_concurrent_first_receipt_single_enrollment(cfg):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    barrier=Barrier(2)
    def contender(ext):
        with Session() as db:
            barrier.wait(timeout=5)
            return receipt(db,ext).id
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(contender,'first-a');b=pool.submit(contender,'first-b')
        ids=[a.result(timeout=15),b.result(timeout=15)]
    with Session() as db:
        assert sum(g.learning_blocked(db,db.get(Review,rid)) for rid in ids)==1
        assert sum(g.claim(db,rid) is not None for rid in ids)==1


def test_cloud_model_never_attested(cfg,monkeypatch):
    name='synthetic:cloud'
    monkeypatch.setattr(config,'MODEL',name)
    monkeypatch.setenv('WB_OZON_TEST_CANDIDATE_MODELS',json.dumps({name:{'digest':D,'license':'Apache-2.0'}}))
    assert g.config() is None


@pytest.mark.parametrize('route',['head','archive'])
@pytest.mark.parametrize('case',['zero','malformed','pending','published','older','missing_date'])
def test_actual_ozon_ingress_only_read_transport(cfg,monkeypatch,route,case):
    from app import ozon_reviews
    from app.integrations import OzonProvider
    at=datetime.now(timezone.utc).isoformat()
    raw={'id':'wire-r','sku':123,'rating':2,'text':TEXT,'comments_amount':0,'created_at':at}
    if case=='malformed':raw['comments_amount']=False
    if case in ('pending','published'):raw['comments_amount']=1
    if case=='older':raw['created_at']=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
    if case=='missing_date':raw.pop('created_at')
    calls=[]
    async def transport(req):
        op=next(k for k,v in guard.ENDPOINTS.items() if v==(req.method,str(req.url.copy_with(query=None))))
        calls.append(op)
        assert req.headers.get('client-id')=='123' and req.headers.get('api-key')=='SYNTHETIC-NOT-A-REAL-KEY'
        if op==('ozon','reviews'):
            return httpx.Response(200,json={'reviews':[raw],'has_next':False})
        assert op==('ozon','review_comments'), 'no write operations permitted'
        comments=[]
        if case in ('pending','published'):
            comments=[{'id':'synthetic-comment','review_id':'wire-r','is_owner':True,'text':'Synthetic previous reply',
                       'status':'ON_MODERATION' if case=='pending' else 'PUBLISHED'}]
        return httpx.Response(200,json={'comments':comments,'has_next':False})
    monkeypatch.setattr(guard,'transport',httpx.MockTransport(transport))
    with Session() as db:
        schedule=db.get(Setting,'automation_schedule').value
        set_setting(db,'automation_schedule',{**schedule,'enabled':True,'reviews_sync_enabled':True,'reviews_hours':1})
        db.commit()
        store=db.get(StoreProfile,'s')
        if route=='head':
            asyncio.run(ozon_reviews.fresh_head_page(db,store,OzonProvider().headers(store,'SYNTHETIC-NOT-A-REAL-KEY'),{},lambda:None,None))
        else:
            asyncio.run(ozon_reviews.sync_reviews(OzonProvider(),db,'s'))
        r=db.scalar(select(Review).where(Review.wb_review_id=='wire-r'))
        row=db.get(Setting,g.KEY,populate_existing=True)
        assert r
        if case=='zero':
            assert row.value['state']=='enrolled'
            assert g.claim(db,r.id)
        elif case in ('older','missing_date'):
            assert row is None
            assert g.claim(db,r.id) is None
        else:
            assert row.value['state']=='withheld'
            assert g.claim(db,r.id) is None
            assert g.learning_blocked(db,r)
        assert ('ozon','reviews') in calls
        assert (('ozon','review_comments') in calls)==(case in ('malformed','pending','published'))


def test_withheld_never_learns_and_other_store_is_unrelated(cfg):
    from app.db import User, VerifiedReplyText, VerifiedReplyContext
    from app.verified_reply_library import remember, remember_shared
    with Session() as db:
        r=receipt(db)
        set_setting(db,'test_mode',False);db.commit()
        assert g.claim(db,r.id) is None
        assert db.get(Setting,g.KEY,populate_existing=True).value['state']=='withheld'
        set_setting(db,'test_mode',True)
        db.add(User(id='owner-x',username='owner-x',display_name='Synthetic owner',password_hash='unused',role='owner',enabled=True))
        db.add(StoreProfile(id='other',name='Other synthetic',provider='ozon',config={'client_id':'1234'}))
        db.flush()
        r2=Review(id='other:r',wb_account_id='other',wb_review_id=r.wb_review_id,marketplace='ozon',product_id=r.product_id,rating=2,text=TEXT)
        db.add(r2);db.flush()
        db.add(Draft(id='d',review_id=r.id,text=ANSWER,original=ANSWER,model=MODEL,quality={}))
        db.add(Draft(id='d2',review_id=r2.id,text=ANSWER,original=ANSWER,model=MODEL,quality={}))
        db.commit()
        assert g.learning_blocked(db,r) and not g.learning_blocked(db,r2)
        revised=ANSWER.replace('Спасибо, что сообщили','Благодарим, что сообщили')
        services.edit_draft(db,'d',revised,1,'owner-x')
        assert not db.get(Setting,'learned_owner_edit_preferences_v2:s')
        assert not db.get(Draft,'d').quality.get('owner_edit_candidate')
        assert not remember(db,'candidate','reference',ANSWER,{},source=r.id,marketplace='ozon')
        assert not remember_shared(db,'candidate',ANSWER,{},source=r.id,marketplace='ozon')
        assert not db.scalar(select(VerifiedReplyText)) and not db.scalar(select(VerifiedReplyContext))
        services.edit_draft(db,'d2',revised,1,'owner-x')
        assert db.get(Setting,'learned_owner_edit_preferences_v2:other').value['edit_count']==1
        assert remember(db,'different','reference',ANSWER,{},source=r2.id,marketplace='ozon')


def test_database_rollback_cannot_reenroll_even_if_missing_setting(cfg):
    with Session() as db:
        row=upsert_market_review(db,db.get(StoreProfile,'s'),'rollback-r',123,'Синтетический органайзер','SYNTHETIC',
                                 2,TEXT,datetime.now(timezone.utc).isoformat(),
                                 sections={'advantages':'','disadvantages':'','comment':TEXT},provenance_absent=True)
        original=g.receipt_key(row)
        assert g._read_marker('enrolled')==original
        db.rollback()
        assert not db.get(Setting,g.KEY)
        r=receipt(db,'rollback-r')
        assert not db.get(Setting,g.KEY) and g.claim(db,r.id) is None
        assert g.learning_blocked(db,r)


@pytest.mark.parametrize('old',['enrolled','claimed','sealed',None])
@pytest.mark.parametrize('prior',['different','missing'])
def test_restore_slot_tombstones_both_receipts(cfg,old,prior):
    import sqlite3
    with sqlite3.connect(':memory:') as db:
        db.execute('create table app_settings(key text primary key,value text)')
        if old:
            db.execute('insert into app_settings values(?,?)',(g.KEY,json.dumps({'state':old,'receipt':'a'*64})))
        previous={'b'*64} if prior=='different' else set()
        g.block_restore(db,(previous,set()))
        s=json.loads(db.execute('select value from app_settings where key=?',(g.KEY,)).fetchone()[0])
        assert s=={'state':'restore_blocked','receipts':sorted(({'a'*64} if old else set())|previous)}


def test_db_only_restore_missing_or_reverted_claim_stays_blocked(cfg):
    with Session() as db:
        r=receipt(db)
        enrolled=dict(db.get(Setting,g.KEY,populate_existing=True).value)
        assert g.claim(db,r.id)
        set_setting(db,g.KEY,enrolled);db.commit()
        assert not g.claim(db,r.id)
        assert db.get(Setting,g.KEY,populate_existing=True).value['state']=='withheld'
        db.delete(db.get(Setting,g.KEY));db.commit()
        assert g.learning_blocked(db,r)
        assert not g.claim(db,r.id)


def test_deleted_receipt_legacy_reference_still_cannot_learn(cfg):
    from app.verified_reply_library import remember
    from app.db import VerifiedReplyText,VerifiedReplyContext
    with Session() as db:
        r=receipt(db);rid=r.id
        db.delete(r);db.commit()
        assert g.source_learning_blocked(db,rid)
        assert not remember(db,'legacy-source','legacy',ANSWER,{},source=rid,marketplace='')
        assert not db.scalar(select(VerifiedReplyText)) and not db.scalar(select(VerifiedReplyContext))
        assert not g.source_learning_blocked(db,'other:r')


@pytest.mark.parametrize('change',['rule','domain','counterpart','mode_health_aba','mode_candidate_aba','mode_final_aba','market_aba','extra_market_aba','editorial_aba','safe_mode_aba','assistant_aba'])
def test_fresh_context_and_transient_mode_never_seal(cfg,monkeypatch,change):
    from app.db import Memory
    with Session() as db:
        db.add(Memory(id='strong-rule',text='Ответьте на все существенные замечания покупателя по существу, не придумывая причины.',
                      scope='global',kind='REVIEW_RULE',enabled=True))
        if change=='domain':
            p=db.get(Product,'ozon:s:123')
            p.facts=[{'text':'Синтетическое руководство: хранение в сухом месте.', 'source':'https://example.test/a',
                      'kind':'instruction','verification_status':'VERIFIED','source_type':'manufacturer'}]
            set_setting(db,'official_domain:'+p.id,'example.test')
        if change=='counterpart':
            db.add(Product(id='counterpart',name='Синтетический органайзер',brand='SYNTHETIC',category='Органайзер',
                part_number='T1',marketplace='wb',facts=[{'text':'Синтетическое руководство: хранение в сухом месте.',
                'source':'https://example.test/a','kind':'instruction','verification_status':'VERIFIED','source_type':'manufacturer'}]))
            set_setting(db,'official_domain:counterpart','example.test')
        db.commit()
        r=receipt(db)
        # Keep strong ORM references alive across asynchronous requests.
        strong_rule=db.get(Memory,'strong-rule')
        strong_domain=db.get(Setting,'official_domain:ozon:s:123') if change=='domain' else None
        strong_product=db.get(Product,'counterpart') if change=='counterpart' else None
        calls=[]
        changes=[]
        def set_mode(key,value):
            with Session() as other:
                set_setting(other,key,value);other.commit()
        async def transport(req):
            op=next(k for k,v in guard.ENDPOINTS.items() if v==(req.method,str(req.url.copy_with(query=None))))
            calls.append(op)
            if op==('ollama','health'):
                if change=='mode_final_aba' and calls.count(('ollama','health'))==2:
                    set_mode('test_mode',False);set_mode('test_mode',True)
                    changes.append('final')
                if change=='mode_health_aba' and not changes:
                    set_mode('test_mode',False)
                    changes.append('health')
                return httpx.Response(200,json={'models':[{'name':MODEL,'digest':D}]})
            assert op==('ollama','chat')
            body=json.loads(req.content)
            properties=set((body.get('format') or {}).get('properties') or {})
            if properties=={'variants'}:
                if change=='rule':
                    with Session() as other:
                        changed=other.get(Memory,'strong-rule')
                        changed.text+=' Дополнительно обязательна отдельная фраза о продавце.'
                        other.commit()
                    assert 'Дополнительно' not in strong_rule.text
                elif change=='domain':
                    set_mode('official_domain:ozon:s:123','changed.test')
                    assert strong_domain.value=='example.test'
                elif change=='counterpart':
                    with Session() as other:
                        changed=other.get(Product,'counterpart')
                        changed.facts=[]
                        other.commit()
                    assert strong_product.facts
                elif change=='mode_health_aba':
                    with Session() as other:
                        assert other.get(Setting,'test_mode').value is False
                    set_mode('test_mode',True)
                elif change=='mode_candidate_aba':
                    set_mode('test_mode',False);set_mode('test_mode',True)
                elif change=='market_aba':
                    with Session() as other:
                        original=dict(other.get(Setting,'automation_schedule').value)
                    set_mode('automation_schedule',{**original,'publication_markets':{'wb':False,'ozon':True,'yandex':False}})
                    set_mode('automation_schedule',original)
                elif change=='extra_market_aba':
                    with Session() as other:
                        original=dict(other.get(Setting,'automation_schedule').value)
                    set_mode('automation_schedule',{**original,'publication_markets':{**original['publication_markets'],'unexpected':False}})
                    set_mode('automation_schedule',original)
                elif change=='editorial_aba':
                    set_mode('editorial_action_cards_enabled',True);set_mode('editorial_action_cards_enabled',False)
                elif change=='safe_mode_aba':
                    set_mode('safe_mode',True);set_mode('safe_mode',False)
                elif change=='assistant_aba':
                    set_mode('assistant_enabled',False);set_mode('assistant_enabled',True)
                changes.append('candidate')
                out=json.dumps({'variants':[ANSWER]},ensure_ascii=False)
            elif properties=={'compliant','violations','revised_answer'}:
                out=json.dumps({'compliant':True,'violations':[],'revised_answer':''})
            else:
                assert not properties
                out=ANSWER
            return httpx.Response(200,json={'model':MODEL,'done':True,'done_reason':'stop','prompt_eval_count':100,'message':{'content':out}})
        monkeypatch.setattr(guard,'transport',httpx.MockTransport(transport))
        result=asyncio.run(services.generate_draft(db,r.id))
        d=db.scalar(select(Draft).where(Draft.review_id==r.id))
        row=db.get(Setting,g.KEY,populate_existing=True)
        assert changes and d and d.text==ANSWER and d.model==MODEL
        assert row.value['state'] in ('claimed','withheld') and 'body' not in row.value
        assert g._read_marker('sealed') is None
        assert g.learning_blocked(db,r)
        assert g.claim(db,r.id) is None
        assert g.disarmed(db)


def test_default_mode_writers_no_new_epoch(monkeypatch,tmp_path):
    monkeypatch.delenv('WB_OZON_TEST_CANDIDATE_ONLY',raising=False)
    monkeypatch.setattr(g,'FENCE_ROOT',tmp_path/'unused-phase1')
    with Session() as db:
        set_setting(db,'test_mode',False)
        set_setting(db,'editorial_action_cards_enabled',True)
        set_setting(db,'automation_schedule',{'publication_enabled':True,'publication_markets':{'wb':True}})
        set_setting(db,'safe_mode',True)
        set_setting(db,'assistant_enabled',False)
        db.commit()
        assert not db.get(Setting,g.MODE_EPOCH)
        assert not db.get(Setting,g.KEY)
        assert not g.FENCE_ROOT.exists()
        assert db.get(Setting,'test_mode').value is False
