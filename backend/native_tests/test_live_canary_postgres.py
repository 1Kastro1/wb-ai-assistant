"""Native PostgreSQL + MockTransport canary integration. Run only separately on disposable CI."""
import asyncio
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

pytestmark=pytest.mark.skipif(os.environ.get('WB_POSTGRES_TEST')!='1',reason='disposable native PostgreSQL only')
MODEL='synthetic-instruct:4b'
TOKEN='SYNTHETIC-NOT-A-REAL-KEY'
DIGEST='b'*64
OWNER='synthetic-owner'
RULE='Ответьте на все существенные замечания покупателя по существу, не придумывая причины.'
CASES={
    2: ('После раскрытия внутренний край цепляется за пальцы. Перегородки переставлять неудобно.',
        'Здравствуйте! Сожалеем, что при использовании органайзера внутренний край цепляется за пальцы, а переставлять перегородки неудобно. Спасибо, что сообщили об этих замечаниях.'),
    5: ('Удобный товар. Коробка помята. При перестановке перегородки скрипят.',
        'Здравствуйте! Спасибо за отзыв. Рады, что органайзер оказался удобным. Сожалеем, что коробка пришла помятой, а перегородки скрипят при перестановке.')}
def now():
    return datetime.now(timezone.utc).isoformat()

@pytest.fixture(scope='module')
def native():
    """Never use backend/tests conftest, which drops all app tables."""
    u=make_url(os.environ['DATABASE_URL'])
    assert u.drivername=='postgresql+psycopg' and u.host=='127.0.0.1' and u.port==5432
    assert u.database=='wb_workbench_tests' and u.username=='test_runner' and not u.query
    schema='canary_native_'+uuid4().hex
    admin=create_engine(u)
    with admin.begin() as conn:
        conn.exec_driver_sql('CREATE SCHEMA '+schema)
    try:
        with tempfile.TemporaryDirectory(prefix='synthetic-canary-') as directory, pytest.MonkeyPatch.context() as mp:
            from cryptography.fernet import Fernet
            from pathlib import Path
            key=Path(directory)/'key';key.write_bytes(Fernet.generate_key())
            mp.setenv('DATABASE_URL',u.set(query={'options':'-csearch_path='+schema}).render_as_string(hide_password=False))
            mp.setenv('WB_DATA_DIR',directory);mp.setenv('WB_SECRET_KEY_FILE',str(key))
            mp.setenv('OLLAMA_MODEL',MODEL);mp.setenv('OLLAMA_SUPERVISOR_MODEL','')
            mp.delenv('WB_ENABLE_REAL_PUBLISH',raising=False)
            from app import db,config,services,live_canary,model_router
            from app.integrations import guard
            assert db.engine.url.database=='wb_workbench_tests'
            with db.engine.connect() as conn:
                assert conn.scalar(text('SELECT current_schema()'))==schema
            assert config.MODEL==services.MODEL==model_router.MODEL==MODEL
            yield db,config,services,live_canary,guard
            db.engine.dispose()
    finally:
        with admin.begin() as conn:
            conn.exec_driver_sql('DROP SCHEMA '+schema+' CASCADE')
        admin.dispose()

@pytest.fixture
def env(native,monkeypatch):
    db,config,services,g,guard=native
    # Fresh state in only this test's verified isolated schema.
    with db.engine.begin() as conn:
        assert conn.scalar(text('SELECT current_schema()')).startswith('canary_native_')
        db.Base.metadata.drop_all(conn);db.Base.metadata.create_all(conn)
    from app.rule_execution import clear_verdicts
    clear_verdicts()
    monkeypatch.setattr(config,'REAL_PUBLISH',True)
    monkeypatch.setattr(services,'REAL_PUBLISH',True)
    monkeypatch.setenv('WB_LIVE_CANARY_ONLY',g.MODE)
    monkeypatch.setenv('WB_RELEASE_SHA','a'*40)
    monkeypatch.setenv('WB_LIVE_CANARY_RELEASE_SINCE',(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat())
    monkeypatch.setenv('WB_LIVE_CANARY_MODEL_ATTESTATION',json.dumps({MODEL:{'digest':DIGEST,'license':'Apache-2.0'}}))
    with db.Session() as session:
        session.add(db.User(id=OWNER,username=OWNER,display_name='Synthetic owner',password_hash='unused',role='owner',enabled=True))
        session.add(db.Memory(id='synthetic-rule',text=RULE,kind='REVIEW_RULE',scope='global',enabled=True))
        db.set_setting(session,'test_mode',True);db.set_setting(session,'safe_mode',False)
        db.set_setting(session,'editorial_action_cards_enabled',False);db.set_setting(session,'assistant_enabled',True)
        db.set_setting(session,'automation_schedule',{'enabled':True,'autonomous_reviews':True,'drafts_enabled':True,
             'publication_enabled':True,'publication_markets':dict(g.MARKETS),'publication_reviews':True,
             'publication_questions':False,'publication_low_ratings':True,'publication_all_low_ratings':True,
             'publication_authorization':'synthetic-only','publication_authorized_by':OWNER})
        session.commit()
    # Reject all non-MockTransport HTTP paths and all unexpected sockets.
    # psycopg uses libpq; DSN is separately pinned to loopback above.
    def no_http(*a,**kw):pytest.fail('real HTTP transport forbidden')
    async def no_async_http(*a,**kw):pytest.fail('real async HTTP transport forbidden')
    monkeypatch.setattr(httpx.HTTPTransport,'handle_request',no_http)
    monkeypatch.setattr(httpx.AsyncHTTPTransport,'handle_async_request',no_async_http)
    import socket
    original_connect=socket.socket.connect
    def loopback_only(sock,address):
        if sock.family==socket.AF_UNIX or address==('127.0.0.1',5432):
            return original_connect(sock,address)
        pytest.fail('unexpected socket')
    monkeypatch.setattr(socket.socket,'connect',loopback_only)
    # Any app guard request must use the explicitly installed transport.
    async def forbidden(request):
        pytest.fail('unexpected network request (synthetic transport)')
    monkeypatch.setattr(guard,'transport',httpx.MockTransport(forbidden))
    return native

class Scenario:
    def __init__(self,env,monkeypatch,market,rating):
        self.db,self.config,self.services,self.g,self.guard=env
        self.market,self.rating=market,rating
        self.text,self.answer=CASES[rating]
        self.rid='synthetic-review';self.ext='synthetic-remote';self.store='synthetic-store'
        self.pid='123456789' if market=='wb' else 'ozon:'+self.store+':123456789'
        self.at=now();self.writes=[];self.reads=0;self.ollama=[];self.result='ok'
        self.already_second=False;self.unknown_readback=False;self.before_write=None
        self.rotated_read_token=None;self.wrong_readback_id=False;self.second_tamper=None
        from app.security import encrypt_secret
        from app.review_sections import review_sections
        self.remote={'id':self.ext,'text':self.text}
        if market=='wb':
            self.remote.update(productValuation=rating,createdDate=self.at,productDetails={'nmId':int(self.pid)},answer=None,pros='',cons='')
        else:
            self.remote.update(rating=rating,published_at=self.at,sku=123456789)
        with self.db.Session() as s:
            s.add(self.db.StoreProfile(id=self.store,name='Synthetic store',provider=market,config={'client_id':'123'} if market=='ozon' else {}))
            s.add(self.db.Account(id=self.store,encrypted_token=encrypt_secret(TOKEN)))
            s.add(self.db.Product(id=self.pid,name='Синтетический органайзер',category='Органайзер',brand='SYNTHETIC',part_number='T-1'))
            s.flush()
            s.add(self.db.Review(id=self.rid,wb_account_id=self.store,wb_review_id=self.ext,product_id=self.pid,
                rating=rating,text=self.text,sections=review_sections(self.remote,market),marketplace=market,
                status='unanswered',risk='NORMAL',manual=False,safety_critical=False,created_at=self.at,received_at=self.at))
            s.commit()
        monkeypatch.setattr(self.guard,'transport',httpx.MockTransport(self.transport))
    async def transport(self,request):
        endpoint=str(request.url.copy_with(query=None))
        op=next((k for k,v in self.guard.ENDPOINTS.items() if v==(request.method,endpoint)),None)
        assert op is not None, 'unexpected endpoint'
        body=json.loads(request.content) if request.content else None
        if op==('ollama','health'):
            return httpx.Response(200,json={'models':[{'name':MODEL,'digest':DIGEST}]})
        if op==('ollama','chat'):
            assert body['model']==MODEL
            properties=set((body.get('format') or {}).get('properties') or {})
            self.ollama.append(properties)
            if properties=={'variants'}: out=json.dumps({'variants':[self.answer]},ensure_ascii=False)
            elif properties=={'compliant','violations','revised_answer'}:
                out=json.dumps({'compliant':True,'violations':[],'revised_answer':''})
            elif not properties:out=self.answer
            else:pytest.fail('unexpected model schema; no broad fake verdict')
            return httpx.Response(200,json={'done':True,'done_reason':'stop','prompt_eval_count':100,'message':{'content':out}})
        assert op[0]==self.market
        if op[1]=='review':
            self.reads+=1
            if self.before_write and self.reads==1:self.before_write()
            if self.market=='wb':
                assert request.url.params.get('id')==self.ext and request.headers['Authorization'] in ({TOKEN,self.rotated_read_token} if self.rotated_read_token else {TOKEN})
                data=dict(self.remote)
                if self.reads==2 and self.second_tamper:
                    change=self.second_tamper
                    if change.startswith('missing_'):
                        data.pop(change[len('missing_'):])
                    elif change=='rating':data['productValuation']=3
                    elif change=='product':data['productDetails']={'nmId':999999}
                    elif change=='time':data['createdDate']=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
                    elif change=='sections':data['pros']='Изменённая часть отзыва'
                    elif change=='text':data['text']='Другой текст'
                if self.writes or (self.already_second and self.reads>=2):
                    data['answer']={'text':self.answer,'state':'UNKNOWN' if self.unknown_readback else 'wbRu'}
                return httpx.Response(200,json={'data':data})
            assert body=={'review_id':self.ext}
            return httpx.Response(200,json={'result':self.remote})
        if op[1]=='review_comments' and self.market=='ozon':
            assert body['review_id']==self.ext
            comments=[{'id':'different-comment' if self.wrong_readback_id else 'synthetic-comment','review_id':self.ext,'is_owner':True,'text':self.answer,
                       'status':'UNKNOWN' if self.unknown_readback else 'PUBLISHED'}] if self.writes else []
            return httpx.Response(200,json={'result':{'comments':comments,'has_next':False}})
        assert op==(self.market,'publish')
        key='id' if self.market=='wb' else 'review_id'
        assert body=={key:self.ext,'text':self.answer}
        if self.market=='wb':assert request.headers['Authorization']==TOKEN
        else:assert request.headers['Api-Key']==TOKEN and request.headers['Client-Id']=='123'
        # This fresh independent connection must observe durable one-use state
        # and permanent attempt marker before the first mock HTTP write.
        from app.publication_reconciliation import key as publication_key
        with self.db.Session() as s:
            state=self.db.setting(s,self.g.STATE_SETTING_NAME,{})
            pub=s.get(self.db.Publication,state['publication_id'])
            assert self.db.setting(s,'test_mode') is True
            assert state['status']=='consumed' and state['egress_used'] is True
            assert self.db.setting(s,publication_key(pub),{})['live_canary'] is True
        assert not self.writes
        self.writes.append(body)
        if self.result=='timeout':raise httpx.ReadTimeout('synthetic ambiguous failure',request=request)
        if self.result=='429':return httpx.Response(429)
        if self.result=='connect':raise httpx.ConnectError('synthetic connector failure',request=request)
        if self.result=='missing_id':
            assert self.market=='ozon'
            return httpx.Response(200,json={})
        return httpx.Response(204) if self.market=='wb' else httpx.Response(200,json={'comment_id':'synthetic-comment'})
    def generate(self):
        with self.db.Session() as s:
            # Actual production generation, actual owner checker, actual
            # model metrics from synthetic MockTransport responses.
            asyncio.run(self.services.generate_draft(s,self.rid))
            r=s.get(self.db.Review,self.rid)
            d=s.scalar(select(self.db.Draft).where(self.db.Draft.review_id==self.rid))
            assert d is not None and d.text==self.answer and d.model==MODEL
            assert self.g.source_current(d,r,self.g.config()), 'ordinary unchanged provenance missing'
            self.g.exact_proof(s,r,d,self.g.config())
            assert {'variants'} in self.ollama and {'compliant','violations','revised_answer'} in self.ollama
            return d.id,d.revision
    def arm(self):
        did,rev=self.generate()
        with self.db.Session() as s:
            cfg=asyncio.run(self.g.attest())
            result=self.g.arm(s,OWNER,self.rid,did,rev,self.g.digest(self.answer),cfg)
            return result['action_id']
    def confirm(self,aid,**kwargs):
        with self.db.Session() as s:
            return asyncio.run(self.services.confirm_action(s,aid,actor_id=OWNER,live_canary=True,**kwargs))
    def state(self):
        with self.db.Session() as s:return self.db.setting(s,self.g.STATE_SETTING_NAME,{})

@pytest.mark.parametrize('market',['wb','ozon'])
@pytest.mark.parametrize('rating',[2,5])
def test_full_dispatcher_single_exact_mock_write_and_separate_readback(env,monkeypatch,market,rating):
    c=Scenario(env,monkeypatch,market,rating);aid=c.arm()
    c.confirm(aid)
    assert len(c.writes)==1 and c.state()['egress_used'] is True
    with pytest.raises(ValueError):c.confirm(aid)
    from app.publication_reconciliation import key,remote_evidence,record_outcome
    # Same read-only reconciliation logic, no manually forged status.
    with c.db.Session() as s:
        pub=s.get(c.db.Publication,c.state()['publication_id'])
        r=s.get(c.db.Review,c.rid)
        state=c.db.setting(s,key(pub),{})
        evidence=asyncio.run(remote_evidence(s,r,state))
        assert evidence['state']=='published'
        record_outcome(s,pub,r,evidence);s.commit()
        with pytest.raises(ValueError):asyncio.run(c.g.close_after_readback(s,OWNER,aid,False))
        s.rollback()
        c.unknown_readback=True
        with pytest.raises(ValueError):asyncio.run(c.g.close_after_readback(s,OWNER,aid,True))
        s.rollback();c.unknown_readback=False
        if market=='ozon':
            assert c.db.setting(s,key(pub),{})['comment_id']=='synthetic-comment'
            c.wrong_readback_id=True
            with pytest.raises(ValueError):asyncio.run(c.g.close_after_readback(s,OWNER,aid,True))
            s.rollback();c.wrong_readback_id=False
        result=asyncio.run(c.g.close_after_readback(s,OWNER,aid,True))
        assert result['status']=='closed' and result['test_mode'] is True
    assert len(c.writes)==1

@pytest.mark.parametrize('failure',['timeout','429','connect'])
def test_permanent_no_retry_after_mock_ambiguous_or_rejected_write(env,monkeypatch,failure):
    c=Scenario(env,monkeypatch,'wb',2);aid=c.arm();c.result=failure
    c.confirm(aid)
    assert len(c.writes)==1
    from app.publication_reconciliation import key,can_retry
    monkeypatch.delenv('WB_LIVE_CANARY_ONLY')
    with c.db.Session() as s:
        c.db.set_setting(s,'test_mode',False);s.commit()
        pub=s.get(c.db.Publication,c.state()['publication_id'])
        assert c.db.setting(s,key(pub),{})['live_canary'] is True
        assert not can_retry(s,pub,s.get(c.db.Review,c.rid))
    with pytest.raises(ValueError):c.confirm(aid)
    assert len(c.writes)==1

def test_second_wb_read_already_answered_is_not_a_write(env,monkeypatch):
    c=Scenario(env,monkeypatch,'wb',2);aid=c.arm();c.already_second=True
    c.confirm(aid)
    assert c.writes==[] and c.state()['egress_used'] is False
    with c.db.Session() as s:
        with pytest.raises(ValueError):asyncio.run(c.g.close_after_readback(s,OWNER,aid,True))

@pytest.mark.parametrize('change',['owner','safe_mode','assistant','schedule','publication_flag','rule','credential','draft','product','expiry'])
def test_committed_revocation_before_actual_egress_denies_mock_write(env,monkeypatch,change):
    c=Scenario(env,monkeypatch,'wb',2);aid=c.arm()
    def revoke():
        from app.security import encrypt_secret
        with c.db.Session() as s:
            if change=='owner':s.get(c.db.User,OWNER).enabled=False
            elif change=='safe_mode':c.db.set_setting(s,'safe_mode',True)
            elif change=='assistant':c.db.set_setting(s,'assistant_enabled',False)
            elif change=='schedule':
                schedule=dict(c.db.setting(s,'automation_schedule'));schedule['publication_markets']={'wb':False,'ozon':True,'yandex':False}
                c.db.set_setting(s,'automation_schedule',schedule)
            elif change=='publication_flag':
                schedule=dict(c.db.setting(s,'automation_schedule'));schedule['publication_enabled']=False
                c.db.set_setting(s,'automation_schedule',schedule)
            elif change=='rule':s.get(c.db.Memory,'synthetic-rule').text=RULE+' Не используйте подпись.'
            elif change=='credential':
                c.rotated_read_token=TOKEN+'-rotated'
                s.get(c.db.Account,c.store).encrypted_token=encrypt_secret(c.rotated_read_token)
            elif change=='draft':
                d=s.scalar(select(c.db.Draft));d.text+=' Изменение.';d.revision+=1
            elif change=='product':s.get(c.db.Product,c.pid).name='Изменённый товар'
            elif change=='expiry':
                state=dict(c.db.setting(s,c.g.STATE_SETTING_NAME));state['expires_at']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
                c.db.set_setting(s,c.g.STATE_SETTING_NAME,state)
            s.commit()
    c.before_write=revoke
    c.confirm(aid)
    assert c.writes==[] and c.state()['egress_used'] is False

def test_concurrent_native_dispatcher_confirms_at_most_one_http(env,monkeypatch):
    c=Scenario(env,monkeypatch,'wb',2);aid=c.arm()
    start=Barrier(2)
    def run():
        start.wait(timeout=5)
        try:return c.confirm(aid)
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(run) for _ in range(2)]
        results=[f.result(timeout=30) for f in futures]
    assert sum(r is not None for r in results)==1
    assert len(c.writes)==1 and c.state()['egress_used'] is True

@pytest.mark.parametrize('route',['scheduled','bulk','legacy','unrelated','question'])
def test_non_canary_routes_denied(env,monkeypatch,route):
    c=Scenario(env,monkeypatch,'wb',2);aid=c.arm()
    if route=='scheduled':
        with pytest.raises(ValueError):c.confirm(aid,scheduled_job_id='synthetic-job')
    elif route=='bulk':
        with pytest.raises(ValueError):c.confirm(aid,bulk_approval='synthetic-bulk')
    elif route=='legacy':
        with c.db.Session() as s:
            with pytest.raises(ValueError):asyncio.run(c.services.confirm_action(s,aid,actor_id=OWNER))
    else:
        with pytest.raises(ValueError):
            asyncio.run(c.guard.request('wb','question_publish' if route=='question' else 'publish',token=TOKEN,
                       body={'id':c.ext,'text':c.answer}))
    assert not c.writes

def test_native_postgres_nowait_no_egress_on_competing_setting_lock(env,monkeypatch):
    c=Scenario(env,monkeypatch,'wb',2);aid=c.arm()
    locked,released=Event(),Event()
    def holder():
        with c.db.Session() as s:
            s.scalar(select(c.db.Setting).where(c.db.Setting.key=='automation_schedule').with_for_update())
            locked.set()
            assert released.wait(20)
            s.rollback()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(holder)
        assert locked.wait(5)
        try:
            c.confirm(aid)
        finally:
            released.set()
            future.result(timeout=5)
    assert c.writes==[] and c.state()['egress_used'] is False

def test_ozon_missing_acceptance_id_never_inferred_from_matching_readback(env,monkeypatch):
    c=Scenario(env,monkeypatch,'ozon',2);aid=c.arm();c.result='missing_id'
    c.confirm(aid)
    assert len(c.writes)==1 and c.state()['egress_used'] is True
    from app.publication_reconciliation import key,remote_evidence,can_retry
    with c.db.Session() as s:
        pub=s.get(c.db.Publication,c.state()['publication_id'])
        r=s.get(c.db.Review,c.rid)
        state=c.db.setting(s,key(pub),{})
        assert not state.get('comment_id') and state['live_canary'] is True
        assert asyncio.run(remote_evidence(s,r,state))=={'state':'unknown'}
        assert not can_retry(s,pub,r)
        with pytest.raises(ValueError):asyncio.run(c.g.close_after_readback(s,OWNER,aid,True))
    assert len(c.writes)==1

@pytest.mark.parametrize('tamper',['missing_text','missing_pros','missing_cons','missing_productValuation',
                                  'missing_createdDate','missing_productDetails','missing_answer',
                                  'rating','product','time','sections','text'])
def test_wb_second_read_changed_or_incomplete_blocks_before_mock_write(env,monkeypatch,tamper):
    c=Scenario(env,monkeypatch,'wb',2);aid=c.arm();c.second_tamper=tamper
    c.confirm(aid)
    assert c.reads==2 and not c.writes and c.state()['egress_used'] is False

@pytest.mark.parametrize('attack',['text','id','provider','token','headers','params','question','extra_body'])
def test_consumed_permit_cannot_authorize_other_outbound_payload(env,monkeypatch,attack):
    c=Scenario(env,monkeypatch,'wb',2);aid=c.arm()
    from app.integrations import wb
    async def malicious_provider(db,review,reply):
        # Actual confirm() has durably consumed approval and opened the
        # exact lexical scope. Attack must still be denied before transport.
        assert c.g.permit.get() and c.state()['status']=='consumed'
        provider,operation='wb','publish'
        args={'token':TOKEN,'body':{'id':c.ext,'text':c.answer}}
        if attack=='text':args['body']['text']+=' Изменение.'
        elif attack=='id':args['body']['id']='different-review'
        elif attack=='provider':
            provider='ozon';args={'headers':{'Client-Id':'123','Api-Key':TOKEN},'body':{'review_id':c.ext,'text':c.answer}}
        elif attack=='token':args['token']=TOKEN+'-different'
        elif attack=='headers':args['headers']={'X-Synthetic':'wrong'}
        elif attack=='params':args['params']={'synthetic':'unexpected'}
        elif attack=='question':operation='question_publish'
        elif attack=='extra_body':args['body']['extra']='unexpected'
        return await c.guard.request(provider,operation,**args)
    monkeypatch.setattr(wb,'publish',malicious_provider)
    c.confirm(aid)
    assert c.writes==[] and c.state()['egress_used'] is False

@pytest.mark.parametrize("kind",["seller_chat","organizer","instruction"])
def test_owner_reviewed_b_preview_real_checker_mock_never_canary_eligible(env,monkeypatch,kind):
    """Actual deterministic B, actual complete checker, no model choice/write."""
    from app import editorial_trial as trial
    from app.review_sections import review_sections
    c=Scenario(env,monkeypatch,'wb',2)
    raw='Вещи в ящике теперь лежат отдельно, удобно находить мелочи.' if kind=='organizer' else 'Крышка закрывается только с третьей попытки.'
    exact={'seller_chat':'Здравствуйте! Спасибо за отзыв. Нам жаль, что закрывание крышки вызывает затруднения. Пожалуйста, напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. Так мы сможем разобраться в ситуации.\nС уважением, Магазин ТЕСТ.',
        'organizer':'Здравствуйте! Благодарим за отзыв! Здорово, когда нужные вещи легко находить. Рады, что органайзер пригодился!\nС уважением, Магазин ТЕСТ.',
        'instruction':'Здравствуйте! Спасибо за отзыв. Нам жаль, что закрывание крышки вызывает затруднения. При закрывании совместите выступы с пазами, затем равномерно нажмите на оба края. Не прилагайте силу.\nС уважением, Магазин ТЕСТ.'}
    c.answer=exact[kind]
    facts={'kind':'instruction','source_type':'manufacturer','verification_status':'VERIFIED',
        'source':'https://example.invalid/instruction','manufacturer_article':'T-1',
        'text':'Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края. Не применяйте силу.'}
    rules=['Допустимые приветствия: «Здравствуйте!» или «Добрый день!». Подпись: «С уважением, Магазин ТЕСТ.». Обращайся на Вы.',
        'На продуктовую жалобу отвечай по конкретному товару, не придумывай причину или обещание.',
        'Если подтверждённой рекомендации нет, предложи написать продавцу в чате и уточнить конкретный недостающий факт.']
    with c.db.Session() as s:
        r=s.get(c.db.Review,c.rid);p=s.get(c.db.Product,c.pid)
        r.text=raw;r.sections=review_sections({'text':raw,'pros':'','cons':''},'wb')
        p.name='Синтетический органайзер';p.category='Тест';p.part_number='T-1';p.facts=[facts] if kind=='instruction' else []
        if kind=='organizer':r.rating=5
        c.db.set_setting(s,'official_domain:'+p.id,'example.invalid')
        s.delete(s.get(c.db.Memory,'synthetic-rule'))
        for i,rule in enumerate(rules):
            s.add(c.db.Memory(id='synthetic-rule-'+str(i),text=rule,kind='REVIEW_RULE',scope='global',enabled=True))
        c.db.set_setting(s,'editorial_action_cards_enabled',True);s.commit()
        asyncio.run(c.services.generate_draft(s,c.rid,skip_existing=True))
        s.refresh(r)
        d=s.scalar(select(c.db.Draft).where(c.db.Draft.review_id==r.id))
        assert trial.draft_trial(d)
        if kind=='instruction':
            assert d.model!='editorial-test-owner-reviewed-card-v1'
            assert 'owner_reviewed_preview' not in d.quality[trial.MARKER]
            assert d.quality[trial.MARKER]['kind']=='preview'
            assert not d.quality['passed']
        else:
            assert d.text==exact[kind] and d.model=='editorial-test-owner-reviewed-card-v1'
            catalog={'seller_chat':'closure-difficult-seller-chat-b','organizer':'organizer-storage-praise-b'}
            assert d.quality[trial.MARKER]['owner_reviewed_preview']['catalog_id']==catalog[kind]
            assert d.quality[trial.MARKER]['owner_reviewed_preview']['approval_schema']==2
            assert d.quality[trial.MARKER]['owner_reviewed_preview']['approval_kind']=='exact_body'
            assert d.quality[trial.MARKER]['choice']=='B'
        # If verifier needs more groups, only the existing exact trial
        # recheck is allowed; it can never turn the preview into live source.
        if kind!='instruction':
            for _ in range(10):
                if d.quality[trial.MARKER]['status']=='machine_checked':break
                asyncio.run(trial.recheck(s,r,d));s.refresh(d)
            assert d.quality[trial.MARKER]['status']=='machine_checked'
            assert {'compliant','violations','revised_answer'} in c.ollama
            assert {'variants'} not in c.ollama and {'choice'} not in c.ollama
        assert not s.scalar(select(c.db.VerifiedReplyContext))
        assert not s.scalar(select(c.db.Publication))
        assert not c.g.source_current(d,r,c.g.config()) and c.g.SOURCE not in d.quality
        assert not d.quality.get('delivery_evidence_key')
        assert r.status=='manual_review' and not r.is_answered
        with pytest.raises(ValueError):c.services.propose_publish(s,[r.id])
        s.rollback()
        with pytest.raises(ValueError):
            c.g.arm(s,OWNER,r.id,d.id,d.revision,c.g.digest(d.text),c.g.config())
    assert c.writes==[]


def _scoped_setup(env,monkeypatch):
    c=Scenario(env,monkeypatch,'wb',2)
    with c.db.Session() as s:
        schedule=dict(c.db.setting(s,'automation_schedule'));schedule['publication_enabled']=False
        c.db.set_setting(s,'automation_schedule',schedule)
        c.db.set_setting(s,'active_store:'+OWNER,c.store)
        s.add(c.db.StoreProfile(id='synthetic-other',name='Synthetic other',provider='wb'))
        s.commit()
    did,rev=c.generate()
    from app.live_canary_view import preview
    with c.db.Session() as s:
        before=[s.query(t).count() for t in (c.db.Action,c.db.Publication,c.db.Setting)]
        nreads=len(c.writes),c.reads,len(c.ollama)
        view=preview(s,OWNER,c.store,c.g.config())
        assert view['state']=='candidate' and view['answer']==c.answer
        assert [s.query(t).count() for t in (c.db.Action,c.db.Publication,c.db.Setting)]==before
        assert (len(c.writes),c.reads,len(c.ollama))==nreads
        assert not s.new and not s.dirty and not s.deleted
        result=c.g.arm(s,OWNER,c.rid,did,rev,c.g.digest(c.answer),c.g.config(),ui_scope=c.g.UI_SCOPE,ui_store=c.store)
    return c,result['action_id']

def test_scoped_preview_readonly_and_committed_rotation_denies(env,monkeypatch):
    c,aid=_scoped_setup(env,monkeypatch)
    def rotate():
        with c.db.Session() as s:
            c.db.set_setting(s,'active_store:'+OWNER,'synthetic-other');s.commit()
    c.before_write=rotate
    c.confirm(aid)
    print('COMMITTED_ACTIVE_STORE_ROTATION',len(c.writes),c.state().get('egress_used'))
    assert c.writes==[] and c.state()['egress_used'] is False

def test_scoped_active_store_locked_at_final_egress(env,monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.exc import OperationalError
    c,aid=_scoped_setup(env,monkeypatch)
    source=c.g.ui_scope_current;checked=[]
    def concurrent_rotation(session,state,review,*,lock=False):
        valid=source(session,state,review,lock=lock)
        if valid and state.get('status')=='consumed' and c.g.permit.get() is not None:
            assert lock
            # A separate transaction cannot acquire the exact owner row before
            # our durable egress authorization commit. No timing assumption.
            with c.db.Session() as s:
                with pytest.raises(OperationalError):
                    s.scalar(select(c.db.Setting).where(c.db.Setting.key=='active_store:'+OWNER).with_for_update(nowait=True))
                s.rollback()
            checked.append(True)
        return valid
    monkeypatch.setattr(c.g,'ui_scope_current',concurrent_rotation)
    c.confirm(aid)
    assert checked and len(c.writes)==1 and c.state()['egress_used'] is True
    with c.db.Session() as s:
        c.db.set_setting(s,'active_store:'+OWNER,'synthetic-other');s.commit()
        assert c.db.setting(s,'active_store:'+OWNER)=='synthetic-other'


def test_native_preparation_race_and_failed_rotation_never_replace(env,monkeypatch):
    from app import pending_canary as pending
    c=Scenario(env,monkeypatch,'wb',2)
    monkeypatch.setattr(c.config,'REAL_PUBLISH',False)
    monkeypatch.setattr(c.services,'REAL_PUBLISH',False)
    with c.db.Session() as s:
        schedule=c.db.setting(s,'automation_schedule')
        c.db.set_setting(s,'automation_schedule',{**schedule,'publication_enabled':False,'publication_markets':dict(pending.OFF_MARKETS)})
        c.db.set_setting(s,'active_store:'+OWNER,c.store);s.commit()
        cfg=c.g.config()
        pin=pending.preview(s,OWNER,c.store,cfg)['prepare']['review_pin']
    barrier=Barrier(2)
    def prepare():
        with c.db.Session() as s:
            barrier.wait(timeout=10)
            try:return pending.create_job(s,OWNER,c.rid,cfg,pin)
            except ValueError:s.rollback();return 'denied'
    with ThreadPoolExecutor(max_workers=2) as pool:
        out=[f.result(timeout=20) for f in [pool.submit(prepare),pool.submit(prepare)]]
    assert out.count({'state':'preparing'})==1 and out.count('denied')==1
    with c.db.Session() as s:
        prior=pending.state(s);s.get(c.db.Job,prior['claim']['job_id']).status='failed';s.commit()
        assert pending.preview(s,OWNER,c.store,cfg)['failure_code']=='legacy_unknown'
    monkeypatch.setenv('WB_RELEASE_SHA','c'*40)
    rotated=c.g.config()
    with c.db.Session() as s:
        assert pending.preview(s,OWNER,c.store,rotated)=={'state':'unavailable'}
        with pytest.raises(ValueError):pending.create_job(s,OWNER,c.rid,rotated,pin)
        s.rollback();assert pending.state(s)==prior
        assert s.query(c.db.Job).count()==1
        assert s.query(c.db.Action).count()==0 and s.query(c.db.Publication).count()==0
    assert not c.writes and not c.ollama and not c.reads


@pytest.mark.parametrize('market',['wb','ozon'])
def test_native_failed_selection_blocks_refreshed_generic_source(env,monkeypatch,market):
    from app import pending_canary as pending
    c=Scenario(env,monkeypatch,market,2)
    did,rev=c.generate()
    with c.db.Session() as s:
        prior={'claim':{'review_id':'different-failed-review'},'config':'a'*64,'completed':[]}
        c.db.set_setting(s,pending.KEY,prior);s.commit()
        r=s.get(c.db.Review,c.rid);d=s.get(c.db.Draft,did)
        assert c.g.source_current(d,r,c.g.config())
        with pytest.raises(ValueError):c.g.exact_proof(s,r,d,c.g.config())
        with pytest.raises(ValueError):c.g.arm(s,OWNER,c.rid,did,rev,c.g.digest(c.answer),c.g.config())
        s.rollback()
        assert pending.state(s)==prior and s.query(c.db.Action).count()==0 and s.query(c.db.Publication).count()==0
    assert not c.writes


def test_native_successor_authorization_and_claim_races_preserve_old_attempt(env,monkeypatch,tmp_path):
    import hashlib
    from app import pending_canary as pending,canary_successor as successor
    from app.generation_control import batch_context
    c=Scenario(env,monkeypatch,'wb',2)
    monkeypatch.setattr(c.config,'REAL_PUBLISH',False)
    monkeypatch.setattr(c.services,'REAL_PUBLISH',False)
    old=c.g.config()
    with c.db.Session() as s:
        schedule=c.db.setting(s,'automation_schedule')
        c.db.set_setting(s,'automation_schedule',{**schedule,'publication_enabled':False,'publication_markets':dict(pending.OFF_MARKETS)})
        c.db.set_setting(s,'active_store:'+OWNER,c.store);s.commit()
        pin=pending.preview(s,OWNER,c.store,old)['prepare']['review_pin'];pending.create_job(s,OWNER,c.rid,old,pin)
        prior=pending.state(s);j=s.get(c.db.Job,prior['claim']['job_id']);j.status='completed';j.attempts=1
        j.result={**j.result,'finished_at':now()}
        s.add(c.db.Draft(id='old-first',review_id=c.rid,text=c.answer,original=c.answer,model=MODEL,quality={}))
        s.commit();snapshot=successor.old_snapshot(s,prior,old)
    monkeypatch.setenv('WB_ENABLE_REAL_PUBLISH','0')
    monkeypatch.setenv('WB_RELEASE_SHA','c'*40)
    monkeypatch.setenv('WB_LIVE_CANARY_RELEASE_SINCE',now())
    cfg=c.g.config()
    m={'version':1,'old_config':old,'old_snapshot_sha256':c.g.fingerprint(snapshot),'new_release':cfg['release'],
       'new_tree':'d'*40,'new_config_sha256':c.g.fingerprint(cfg),'coverage_from':old['cutoff'],
       'coverage_until':now(),'verified_at':now(),'coverage':{k:True for k in successor.COVERAGE}}
    monkeypatch.setattr(successor,'FENCE_ROOT',tmp_path/'fence')
    path=tmp_path/'synthetic-manifest';raw=json.dumps(m).encode();path.write_bytes(raw);path.chmod(0o444)
    pin=hashlib.sha256(raw).hexdigest();monkeypatch.setattr(successor,'PATH',path)
    monkeypatch.setenv('WB_CANARY_SUCCESSOR_ATTESTATION_SHA256',pin);monkeypatch.setenv('WB_CANARY_SUCCESSOR_TREE',m['new_tree'])
    barrier=Barrier(3)
    def authorize():
        with c.db.Session() as s:
            barrier.wait(timeout=10)
            try:return successor.authorize(s,OWNER,c.store,cfg,cfg['release'],m['new_tree'],pin,True)['state']
            except ValueError:s.rollback();return 'denied'
    def arm_old():
        with c.db.Session() as s:
            barrier.wait(timeout=10)
            try:return c.g.arm(s,OWNER,c.rid,'old-first',1,c.g.digest(c.answer),cfg)
            except ValueError:s.rollback();return 'denied'
    with ThreadPoolExecutor(max_workers=3) as pool:
        out=[f.result(timeout=30) for f in [pool.submit(authorize),pool.submit(authorize),pool.submit(arm_old)]]
    assert out.count('successor_waiting')==1 and out.count('denied')==2
    with c.db.Session() as s:
        auth=successor.row(s,successor.AUTH).value
        assert auth['old_snapshot']['selection']==prior and pending.state(s)==prior
        old_r=s.get(c.db.Review,c.rid);t=now()
        s.add(c.db.Review(id='fresh-successor',wb_account_id=c.store,wb_review_id='fresh-ext',product_id=c.pid,
            rating=2,text=c.text,sections=old_r.sections,marketplace='wb',status='unanswered',
            risk='NORMAL',manual=False,safety_critical=False,created_at=t,received_at=t));s.commit()
        p=pending.preview(s,OWNER,c.store,cfg);assert p['state']=='prepare_candidate'
    barrier=Barrier(2)
    def select_new():
        with c.db.Session() as s:
            barrier.wait(timeout=10)
            try:return pending.create_job(s,OWNER,'fresh-successor',cfg,p['prepare']['review_pin'])['state']
            except ValueError:s.rollback();return 'denied'
    with ThreadPoolExecutor(max_workers=2) as pool:
        out=[f.result(timeout=30) for f in [pool.submit(select_new),pool.submit(select_new)]]
    assert out.count('preparing')==1 and out.count('denied')==1
    with c.db.Session() as s:
        selected=pending.state(s);claim=selected['claim'];job=s.get(c.db.Job,claim['job_id']);job.status='running';s.commit()
        token=batch_context.set({'job_id':job.id,'requested_by':OWNER,'interactive':True})
        try:asyncio.run(c.services.generate_draft(s,'fresh-successor'))
        finally:batch_context.reset(token)
        draft=s.scalar(select(c.db.Draft).where(c.db.Draft.review_id=='fresh-successor'))
        review=s.get(c.db.Review,'fresh-successor')
        assert pending.origin(s,draft,review,cfg),draft.quality
        assert not pending.final_origin(s,draft,review,cfg)
        assert successor.row(s,successor.AUTH).value==auth
        assert successor.row(s,successor.CLAIM).value['claim']==claim
        assert s.get(c.db.Draft,'old-first').text==c.answer
        assert s.get(c.db.Job,prior['claim']['job_id']).status=='completed'
        assert s.query(c.db.Action).count()==0 and s.query(c.db.Publication).count()==0
        assert c.db.setting(s,'test_mode') is True
        assert c.db.setting(s,'automation_schedule')['publication_markets']==pending.OFF_MARKETS
    assert not c.writes and not c.reads
