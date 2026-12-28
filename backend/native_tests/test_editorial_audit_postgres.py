"""Disposable PostgreSQL source integration tests. Never use a production DSN."""
import asyncio
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import create_engine,select,text
from sqlalchemy.engine import make_url

pytestmark=pytest.mark.skipif(os.environ.get('WB_POSTGRES_TEST')!='1',reason='disposable native PostgreSQL only')

@pytest.fixture(scope='module')
def native():
    url=make_url(os.environ['DATABASE_URL'])
    assert (url.drivername,url.host,url.port,url.database,url.username)==('postgresql+psycopg','127.0.0.1',5432,'wb_workbench_tests','test_runner')
    assert not url.query
    schema='editorial_native_'+uuid4().hex;admin=create_engine(url)
    with admin.begin() as conn:conn.exec_driver_sql('CREATE SCHEMA '+schema)
    try:
        with tempfile.TemporaryDirectory(prefix='synthetic-editorial-') as directory,pytest.MonkeyPatch.context() as mp:
            from pathlib import Path
            from cryptography.fernet import Fernet
            key=Path(directory)/'key';key.write_bytes(Fernet.generate_key())
            mp.setenv('DATABASE_URL',url.set(query={'options':'-csearch_path='+schema}).render_as_string(hide_password=False))
            mp.setenv('WB_RELEASE_SHA','a'*40);mp.setenv('WB_DATA_DIR',directory);mp.setenv('WB_SECRET_KEY_FILE',str(key));mp.delenv('WB_ENABLE_REAL_PUBLISH',raising=False)
            from app import db
            from app.editorial_action_index import install_indexes,install_immutability
            from app.editorial_evidence_fence import install as install_fence
            assert db.engine.url.database=='wb_workbench_tests'
            with db.engine.begin() as conn:
                assert conn.scalar(text('SELECT current_schema()'))==schema
                db.Base.metadata.create_all(conn);install_indexes(conn);install_immutability(conn);install_fence(conn)
            yield db
            db.engine.dispose()
    finally:
        with admin.begin() as conn:conn.exec_driver_sql('DROP SCHEMA '+schema+' CASCADE')
        admin.dispose()

@pytest.fixture
def setup(native,monkeypatch,request):
    db=native
    with db.engine.begin() as conn:
        assert conn.scalar(text('SELECT current_schema()')).startswith('editorial_native_')
        db.Base.metadata.drop_all(conn);db.Base.metadata.create_all(conn)
        from app.editorial_action_index import install_indexes,install_immutability
        from app.editorial_evidence_fence import install as install_fence
        install_indexes(conn);install_immutability(conn);install_fence(conn)
    from app import unpublished_draft_triage as triage,editorial_audit_gate as gate,services
    from app.integrations import ollama
    from app.model_router import ModelRouter
    from app.security import guard
    blocked=AsyncMock(side_effect=AssertionError('real transport forbidden'))
    monkeypatch.setattr(guard,'request',blocked)
    monkeypatch.setattr(services,'provider_for',lambda *_:pytest.fail('provider forbidden'))
    original=ModelRouter.choose
    monkeypatch.setattr(ModelRouter,'supervisor_available',staticmethod(lambda:True))
    monkeypatch.setattr(ModelRouter,'choose',lambda self,task='STANDARD': {'model':'independent:mock','options':{'num_ctx':4096,'num_predict':256,'temperature':0}} if task=='REPLY_SUPERVISOR' else original(self,task))
    async def modeled(messages,schema,task=None,**kwargs):
        return {'issues':[]} if task=='REPLY_SUPERVISOR' else {'compliant':True,'violations':[],'revised_answer':''}
    monkeypatch.setattr(ollama,'structured',modeled)
    with db.Session() as session:
        session.add_all([db.User(id='owner',username='owner',display_name='Synthetic owner',password_hash='unused',role='owner',enabled=True),
            db.StoreProfile(id='wb',provider='wb',name='Synthetic WB'),db.StoreProfile(id='oz',provider='ozon',name='Synthetic Ozon'),
            db.Account(id='wb',encrypted_token='NOT-A-REAL-KEY'),db.Product(id='p',name='Салфетка',marketplace='wb')]);session.flush()
        session.add(db.Review(id='r',wb_review_id='synthetic',wb_account_id='wb',product_id='p',marketplace='wb',rating=3,text='Качество не устроило',status='manual_review'));session.flush()
        bad='Здравствуйте! Благодарим за оценку. Проверьте комплектность набора.'
        session.add(db.Draft(id='d',review_id='r',text=bad,original=bad,revision=1,quality={'passed':True,'score':99}))
        if getattr(request,'param',None)!='off':
            session.add(db.EditorialGateActivation(id='wb-synthetic-release',store_id='wb',marketplace='wb',owner_id='owner',version=gate.VERSION,release_sha='a'*40,authorized_at=db.now()))
            db.set_setting(session,gate.KEY,{'version':gate.VERSION,'state':'enforce','owner_id':'owner','store_ids':['wb'],'release_sha':'a'*40})
        session.commit()
    yield db,triage,gate
    blocked.assert_not_awaited()


def start(db,triage):
    with db.Session() as session:return triage.create_batch(session,'owner','wb')

def stage(db,triage):
    jid=start(db,triage);ports=triage.ModelPorts(triage.primary,triage.local_writer,triage.independent)
    assert asyncio.run(triage.step(jid,db.Session,ports))=='pending'
    assert asyncio.run(triage.step(jid,db.Session,ports))=='verified_proposal'
    return jid


def test_pg_exact_membership_index_and_scoped_malformed_history(setup):
    db,triage,gate=setup
    from app.editorial_action_index import protection
    with db.Session() as session:
        session.add_all([db.Action(id='other-parent',kind='wb_publish_all',payload={'account_id':'oz','provider':'ozon'}),
            db.Action(id='bad-linked',kind='wb_publish_manifest',payload={'parent_id':'other-parent','items':[{}]}),
            db.Action(id='exact-other',kind='publish',payload={'items':[{'review_id':'not-r'}]})]);session.commit()
        assert protection(session,'r','wb')==''
        assert protection(session,'else','oz')=='ambiguous_action'
        assert protection(session,'not-r','wb')=='publication_protected'
        session.execute(text('SET LOCAL enable_seqscan = off'))
        plan=' '.join(session.scalars(text("EXPLAIN SELECT id FROM actions WHERE kind IN ('publish','wb_publish_manifest') AND payload::jsonb @> '{\"items\":[{\"review_id\":\"not-r\"}]}'::jsonb")))
        assert 'ix_actions_editorial_items' in plan
        malformed_plan=' '.join(session.scalars(text("EXPLAIN SELECT id FROM actions WHERE kind IN ('publish','wb_publish_manifest') AND editorial_action_malformed_v1(payload::jsonb)")))
        assert 'ix_actions_editorial_malformed' in malformed_plan
        session.add(db.Action(id='global-missing',kind='publish',payload={'items':None}));session.commit()
        assert protection(session,'r','wb')=='ambiguous_action'


def test_pg_concurrent_batch_and_cas_single_revision(setup):
    db,triage,gate=setup
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(start,db,triage) for _ in range(2)]
        ids=[f.result(timeout=30) for f in futures]
    assert ids[0]==ids[1]
    jid=stage(db,triage)
    def promote():return asyncio.run(gate.promote_verified(jid,'r',db.Session))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(promote) for _ in range(2)];results=[f.result(timeout=30) for f in futures]
    assert results.count('applied')==1
    assert set(results)<= {'applied','already_applied','busy'}
    with db.Session() as session:
        assert session.get(db.Draft,'d').revision==2
        assert len(list(session.scalars(select(db.EditorialAuditReceipt))))==1
        assert session.scalar(select(db.Publication.id)) is None


def test_pg_action_reservation_wins_before_staged_cas(setup):
    db,triage,gate=setup;jid=stage(db,triage);locked=Event();release=Event()
    def action_writer():
        with db.Session() as session:
            session.scalar(select(db.Review).where(db.Review.id=='r').with_for_update());locked.set();assert release.wait(10)
            session.add(db.Action(id='reserved',kind='publish',payload={'items':[{'review_id':'r','draft_id':'d','revision':1}]}));session.commit()
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(action_writer);assert locked.wait(10)
        p=pool.submit(lambda:asyncio.run(gate.promote_verified(jid,'r',db.Session)))
        release.set();a.result(timeout=30);assert p.result(timeout=30)=='held'
    with db.Session() as session:
        assert session.get(db.Draft,'d').revision==1
        assert session.scalar(select(db.EditorialAuditReceipt.id)) is None
        assert session.get(db.Action,'reserved') is not None


def test_pg_transition_lock_serializes_store_but_not_unrelated_store(setup):
    db,triage,gate=setup;locked=Event();release=Event();waiting=Event();same_done=Event();other_done=Event()
    def owner():
        with db.Session() as s:
            gate.lock_transition(s,'wb');locked.set();assert release.wait(10);s.rollback()
    def contender(store,event):
        with db.Session() as s:
            if store=='wb':waiting.set()
            gate.lock_transition(s,store);event.set();s.rollback()
    with ThreadPoolExecutor(max_workers=3) as pool:
        a=pool.submit(owner);assert locked.wait(10)
        b=pool.submit(contender,'wb',same_done);assert waiting.wait(10)
        c=pool.submit(contender,'oz',other_done);assert other_done.wait(10)
        assert not same_done.wait(.2)
        release.set();a.result(timeout=30);b.result(timeout=30);c.result(timeout=30)
    assert same_done.is_set()


def test_pg_actual_provider_await_fences_counterpart_phantom_domain_rule_and_assortment(setup,monkeypatch):
    db,triage,gate=setup
    from app import services,config
    from sqlalchemy.exc import DBAPIError
    with db.Session() as session:
        p=session.get(db.Product,'p');p.brand='EIKOSHA';p.part_number='SYNTHETIC-1'
        session.add(db.Product(id='counterpart',name='Синтетический товар',brand='EIKOSHA',part_number='SYNTHETIC-1',marketplace='ozon'))
        session.add(db.Memory(id='synthetic-rule',text='Сохраняйте спокойный тон.',scope='global',kind='REVIEW_RULE',enabled=True))
        db.set_setting(session,'official_domain:counterpart','example.invalid');session.commit()
    jid=stage(db,triage);assert asyncio.run(gate.promote_verified(jid,'r',db.Session))=='applied'
    monkeypatch.setattr(services,'REAL_PUBLISH',True);monkeypatch.setattr(config,'REAL_PUBLISH',True)
    results=[]
    def attempted(sql,params=None):
        with db.Session() as session:
            try:session.execute(text(sql),params or {});session.commit();return 'committed'
            except DBAPIError as e:
                code=e.orig.sqlstate;session.rollback();return code
    class FakeProvider:
        async def publish(self,session,review,answer):
            commands=[("UPDATE products SET name='Изменено' WHERE id='counterpart'",'40001'),
                ("INSERT INTO products(id,name,brand,category,image_url,part_number,facts,marketplace) VALUES('phantom','New','EIKOSHA','','','SYNTHETIC-1','[]','ozon')",'40001'),
                ("UPDATE app_settings SET value='\"changed.invalid\"' WHERE key='official_domain:counterpart'",'40001'),
                ("UPDATE memories SET enabled=false WHERE id='synthetic-rule'",'40001'),
                ("INSERT INTO app_settings(key,value) VALUES('review-template-edits','{}')",'40001'),
                ("INSERT INTO store_listings(store_id,product_id,seen_at) VALUES('wb','counterpart','synthetic')",'40001'),
                ("INSERT INTO products(id,name,brand,category,image_url,part_number,facts,marketplace) VALUES('unrelated','Other','OTHER','','','OTHER','[]','ozon')",'committed')]
            for sql,expected in commands:
                outcome=await asyncio.to_thread(attempted,sql);results.append((outcome,expected));assert outcome==expected
            return {'state':'published','text':answer}
    monkeypatch.setattr(services,'provider_for',lambda *_:FakeProvider())
    with db.Session() as session:
        db.set_setting(session,'test_mode',False);session.commit()
        aid=services.propose_publish(session,['r'])['id']
        result=asyncio.run(services.confirm_action(session,aid,manual_ack=True,actor_id='owner'))
        assert result['status']=='completed',result
    assert len(results)==7
    with db.Session() as session:
        assert session.get(db.Product,'counterpart').name=='Синтетический товар'
        assert session.get(db.Product,'phantom') is None and session.get(db.Product,'unrelated') is not None
        assert session.get(db.Memory,'synthetic-rule').enabled
        assert session.get(db.StoreListing,('wb','counterpart')) is None


def test_pg_native_fence_missing_trigger_holds_active_scope(setup):
    db,triage,gate=setup
    with db.Session() as session:
        session.execute(text('ALTER TABLE products DISABLE TRIGGER editorial_evidence_write_products'));session.commit()
        review,draft=triage._get_pair(session,'r');assert gate.scope(session,review)[0]=='invalid' and gate.issue(session,review,draft)==gate.CONFIG


def test_pg_new_counterpart_committed_before_final_check_invalidates_receipt(setup,monkeypatch):
    db,triage,gate=setup
    from app import services
    with db.Session() as session:
        session.get(db.Product,'p').brand='TEST';session.get(db.Product,'p').part_number='SYNTHETIC-1';session.commit()
    jid=stage(db,triage);assert asyncio.run(gate.promote_verified(jid,'r',db.Session))=='applied'
    with db.Session() as session:
        r,d=triage._get_pair(session,'r');assert gate.issue(session,r,d)==''
        session.add(db.Product(id='phantom',name='New',brand='TEST',part_number='SYNTHETIC-1',marketplace='ozon'));session.commit()
        r,d=triage._get_pair(session,'r');assert gate.issue(session,r,d)==gate.WAIT


@pytest.mark.parametrize('setup',['off'],indirect=True)
def test_pg_actual_off_provider_serializes_first_activation(setup,monkeypatch):
    db,triage,gate=setup
    from app import services,config
    monkeypatch.setattr(services,'REAL_PUBLISH',True);monkeypatch.setattr(config,'REAL_PUBLISH',True)
    started=Event();done=Event();pool=ThreadPoolExecutor(max_workers=1);future=None;calls=[]
    with db.Session() as session:
        session.add(db.StoreProfile(id='wb2',provider='wb',name='Synthetic WB2'));session.add(db.Account(id='wb2',encrypted_token='ONLY-SYNTHETIC'))
        session.add(db.Product(id='oz-p',name='Синтетический товар',brand='OTHER',marketplace='wb'))
        session.add(db.Review(id='oz-r',wb_review_id='synthetic-oz',wb_account_id='wb2',product_id='oz-p',marketplace='wb',rating=5,text='',status='draft_ready'));session.flush()
        answer='Добрый день! Спасибо за высокую оценку!'
        session.add(db.Draft(id='oz-d',review_id='oz-r',text=answer,original=answer,quality={'passed':True,'score':99}));db.set_setting(session,'test_mode',False);session.commit()
    def activate():
        with db.Session() as session:
            started.set();session.add(db.EditorialGateActivation(id='oz-first',store_id='wb2',marketplace='wb',owner_id='owner',version=gate.VERSION,release_sha='a'*40,authorized_at=db.now()))
            session.flush() # native activation trigger must wait on current send
            db.set_setting(session,gate.KEY,{'version':gate.VERSION,'state':'enforce','owner_id':'owner','store_ids':['wb2'],'release_sha':'a'*40});session.commit();done.set()
    class FakeProvider:
        async def publish(self,session,review,answer):
            nonlocal future
            calls.append(review.id);future=pool.submit(activate);assert started.wait(10);assert not done.wait(.2)
            return {'state':'published','text':answer}
    monkeypatch.setattr(services,'provider_for',lambda *_:FakeProvider())
    try:
        with db.Session() as session:
            review,draft=triage._get_pair(session,'oz-r');assert gate.scope(session,review)[0]=='off'
            aid=services.propose_publish(session,['oz-r'])['id'];result=asyncio.run(services.confirm_action(session,aid,manual_ack=True,actor_id='owner'))
            assert result['status']=='completed',result
        assert future is not None;future.result(timeout=15);assert done.is_set() and calls==['oz-r']
        with db.Session() as session:
            review,draft=triage._get_pair(session,'oz-r');assert gate.scope(session,review)[0]=='on'
            assert session.scalar(select(db.EditorialAuditReceipt.id).where(db.EditorialAuditReceipt.review_id=='oz-r')) is None
    finally:pool.shutdown(wait=True)


def test_pg_actual_bulk_prepare_and_cas_never_manifest_old_revision(setup):
    db,triage,gate=setup
    from app import bulk_publication as bulk
    jid=stage(db,triage)
    with db.Session() as session:
        parent=bulk.start(session,'wb','owner');aid=parent.id;prepare=parent.payload['prepare_job_id']
    start=Event()
    def promote():start.wait(10);return asyncio.run(gate.promote_verified(jid,'r',db.Session))
    def prepare_actual():start.wait(10);bulk.prepare_step(prepare)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(promote);b=pool.submit(prepare_actual);start.set()
        assert a.result(timeout=30)=='applied';b.result(timeout=30)
    with db.Session() as session:
        draft=session.get(db.Draft,'d');assert draft.revision==2
        for manifest in session.scalars(select(db.Action).where(db.Action.kind==bulk.MANIFEST_KIND)):
            for item in manifest.payload['items']:
                assert item['review_id']=='r' and item['revision']==2 and item['text']==draft.text
        assert session.get(db.Action,aid).payload['total'] in (0,1)


def test_pg_actual_worker_registration_recurrence_and_receipt_without_publication(setup):
    db,triage,gate=setup
    from app import editorial_runtime as runtime
    from app.automation_schedule import normalize_schedule,enqueue_due_jobs
    ports=triage.ModelPorts(triage.primary,triage.local_writer,triage.independent)
    with db.Session() as session:
        schedule=normalize_schedule({'enabled':True,'drafts_enabled':True,'publication_enabled':False})
        db.set_setting(session,'automation_schedule',schedule);session.flush()
        enqueue_due_jobs(session,schedule,0);session.commit()
        identifier=session.scalar(select(db.Job.id).where(db.Job.kind==runtime.KIND));assert identifier
    for expected in ('pending','verified_proposal','applied','waiting','waiting'):
        asyncio.run(runtime.run_step(identifier,db.Session,ports))
        with db.Session() as session:assert session.get(db.Job,identifier).result['last_editorial_state']==expected
    with db.Session() as session:
        assert session.get(db.Draft,'d').revision==2
        assert len(list(session.scalars(select(db.EditorialAuditReceipt))))==1
        assert session.scalar(select(db.Publication.id)) is None
        assert session.scalar(select(db.Action.id).where(db.Action.kind=='publish')) is None
        assert session.get(db.Setting,'automation_schedule').value['publication_enabled'] is False


def test_pg_actual_scheduled_reservation_and_cas_only_exact_revision(setup,monkeypatch):
    db,triage,gate=setup
    from app import services,config,scheduled_publication as automatic
    from app.automation_schedule import normalize_schedule
    monkeypatch.setattr(services,'REAL_PUBLISH',True);monkeypatch.setattr(config,'REAL_PUBLISH',True)
    calls=[]
    class FakeProvider:
        async def publish(self,session,review,answer):calls.append((review.id,answer));return {'state':'published','text':answer}
    monkeypatch.setattr(services,'provider_for',lambda *_:FakeProvider())
    jid=stage(db,triage)
    with db.Session() as session:
        schedule=normalize_schedule({'enabled':True,'drafts_enabled':True,'publication_enabled':True,'publication_reviews':True,
            'publication_questions':False,'publication_low_ratings':True,'publication_all_low_ratings':True,
            'publication_authorized_by':'owner','publication_authorization':'synthetic-approved','publication_authorized_at':db.now()})
        db.set_setting(session,'test_mode',False);db.set_setting(session,'safe_mode',False);db.set_setting(session,'automation_schedule',schedule);session.flush()
        assert automatic.enqueue(session,schedule,session.get(db.StoreProfile,'wb'),__import__('time').time(),target={'r':1})
        db.set_setting(session,'automation_schedule',schedule);session.commit()
        sid=session.scalar(select(db.Job.id).where(db.Job.kind==automatic.KIND))
    start=Event()
    def promote():start.wait(10);return asyncio.run(gate.promote_verified(jid,'r',db.Session))
    def send_actual():start.wait(10);return asyncio.run(automatic.run_step(sid))
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(promote);b=pool.submit(send_actual);start.set()
        assert a.result(timeout=30)=='applied';b.result(timeout=30)
    with db.Session() as session:
        d=session.get(db.Draft,'d');assert d.revision==2 and not calls
        assert session.scalar(select(db.Action.id).where(db.Action.kind=='publish')) is None
        automatic.queue_verified_reply(session,'r',2);session.commit()
        sid=session.scalar(select(db.Job.id).where(db.Job.kind==automatic.KIND,db.Job.status.in_(('queued','running'))).order_by(db.Job.created_at.desc()))
    assert sid
    asyncio.run(automatic.run_step(sid))
    with db.Session() as session:
        d=session.get(db.Draft,'d');assert calls==[('r',d.text)]
        actions=list(session.scalars(select(db.Action).where(db.Action.kind=='publish')));assert len(actions)==1
        assert actions[0].payload['items'][0]['revision']==2


@pytest.mark.parametrize('setup',['off'],indirect=True)
def test_pg_first_global_activation_writer_waiter_must_observe_new_history(setup):
    db,triage,gate=setup
    from sqlalchemy.exc import DBAPIError
    from app.editorial_evidence_fence import PREFIX
    started=Event();done=Event()
    def conflicting_writer():
        with db.Session() as session:
            started.set()
            try:
                session.execute(text("UPDATE products SET brand='TEST',name='Changed' WHERE id='p'"));session.commit();return 'committed'
            except DBAPIError as e:
                code=e.orig.sqlstate;session.rollback();return code
            finally:done.set()
    # Synthetic predicate-reader lock used only to establish race order. The
    # actual production reader acquires it via lock_current under the barrier.
    with db.Session() as read_session,db.Session() as activation,ThreadPoolExecutor(max_workers=1) as pool:
        read_session.execute(text('SELECT pg_advisory_xact_lock_shared(hashtextextended(:key,0))'),{'key':PREFIX+'brand:test'})
        activation.add(db.EditorialGateActivation(id='first',store_id='wb',marketplace='wb',owner_id='owner',version=gate.VERSION,release_sha='a'*40,authorized_at=db.now()));activation.flush()
        future=pool.submit(conflicting_writer);assert started.wait(10);assert not done.wait(.2)
        db.set_setting(activation,gate.KEY,{'version':gate.VERSION,'state':'enforce','owner_id':'owner','store_ids':['wb'],'release_sha':'a'*40});activation.commit()
        # The writer statement started pre-activation and resumed afterwards.
        # It must see the newly committed activation rather than stale snapshot.
        assert future.result(timeout=10)=='40001'
        read_session.rollback()
    with db.Session() as session:assert session.get(db.Product,'p').name=='Салфетка'
