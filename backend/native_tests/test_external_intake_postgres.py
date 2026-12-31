"""Concurrency tests for isolated, disposable PostgreSQL only. No live DSN."""
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

pytestmark=pytest.mark.skipif(os.environ.get('WB_POSTGRES_TEST')!='1',
                              reason='disposable native PostgreSQL only')


@pytest.fixture(scope='module')
def native():
    url=make_url(os.environ['DATABASE_URL'])
    assert (url.drivername,url.host,url.port,url.database,url.username)==(
        'postgresql+psycopg','127.0.0.1',5432,'wb_workbench_tests','test_runner')
    assert not url.query
    schema='external_intake_native_'+uuid4().hex
    admin=create_engine(url)
    with admin.begin() as conn:conn.exec_driver_sql('CREATE SCHEMA '+schema)
    try:
        with tempfile.TemporaryDirectory(prefix='synthetic-intake-') as directory,pytest.MonkeyPatch.context() as mp:
            from pathlib import Path
            from cryptography.fernet import Fernet
            key=Path(directory)/'key';key.write_bytes(Fernet.generate_key())
            mp.setenv('DATABASE_URL',url.set(query={'options':'-csearch_path='+schema}).render_as_string(hide_password=False))
            mp.setenv('WB_DATA_DIR',directory)
            mp.setenv('WB_SECRET_KEY_FILE',str(key))
            mp.delenv('WB_ENABLE_REAL_PUBLISH',raising=False)
            from app import db, external_answer_intake as intake
            with db.engine.begin() as conn:
                assert db.engine.url.database=='wb_workbench_tests'
                assert conn.scalar(text('SELECT current_schema()'))==schema
                db.Base.metadata.create_all(conn)
            yield db,intake,schema
            db.engine.dispose()
    finally:
        with admin.begin() as conn:conn.exec_driver_sql('DROP SCHEMA '+schema+' CASCADE')
        admin.dispose()


@pytest.fixture
def env(native,monkeypatch):
    db,module,schema=native
    monkeypatch.setenv('WB_EXTERNAL_REPLY_INTAKE','1')
    with db.engine.begin() as conn:
        assert conn.scalar(text('SELECT current_schema()'))==schema
        db.Base.metadata.drop_all(conn);db.Base.metadata.create_all(conn)
    with db.Session() as s:
        s.add_all([db.User(id='owner',username='owner',display_name='Synthetic owner',password_hash=uuid4().hex,role='owner',enabled=True),
                   db.StoreProfile(id='shop',provider='wb',name='Synthetic WB'),db.Account(id='shop',encrypted_token=uuid4().hex),
                   db.Product(id='p',name='Контейнер',marketplace='wb',facts=[
                       {'text':'Материал корпуса: полипропилен','source':'Карточка товара','verification_status':'VERIFIED'}])])
        s.flush()
        s.add(db.Review(id='q',wb_review_id='synthetic',wb_account_id='shop',product_id='p',
                        marketplace='wb_question',text='Из какого материала корпус?',rating=0))
        s.commit()
    with db.Session() as s:
        module.activate(s,'owner',module.ActivationInput(confirm=True))
    return db,module


def payload(env):
    db,module=env
    args={'item_id':'q','store_id':'shop','audience':'questions','draft_id':None,'revision':None}
    with db.Session() as s:
        inspected=module.preview(s,'shop',module.Selection(**args))
    return module.Selected(**args,public_safe=True,approved_input_key=inspected['input_key'],
                           author_principal='author-A',reviewer_principal='reviewer-B')


def create(env,body=None):
    db,module=env
    body=body or payload(env)
    with db.Session() as s:return module.create(s,'owner','shop',body)


def author(env,lease):
    db,module=env
    body=module.AuthorResult(input_key=lease['input_key'],text='Здравствуйте. Корпус изготовлен из полипропилена.')
    with db.Session() as s:return module.submit(s,lease['lease_id'],lease['author_capability'],body)


def reviewer(env,lease,key):
    db,module=env
    body=module.ReviewResult(input_key=lease['input_key'],candidate_key=key,
                           context=True,rules=True,facts=True,tone=True)
    with db.Session() as s:return module.check(s,lease['lease_id'],lease['reviewer_capability'],body)


def revoke(env,lease):
    db,module=env
    with db.Session() as s:return module.revoke(s,'owner',lease['lease_id'])


def status(fn):
    from fastapi import HTTPException
    try: result=fn()
    except HTTPException as error:return error.status_code,None
    return 200,result


def race(*functions):
    barrier=Barrier(len(functions),timeout=10)
    def run(fn):
        barrier.wait()
        return status(fn)
    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        futures=[pool.submit(run,fn) for fn in functions]
        return [f.result(timeout=15) for f in futures]


def assert_quarantined(env):
    db,_=env
    with db.Session() as s:
        assert not s.scalar(select(db.Draft.id))
        assert not s.scalar(select(db.Action.id))
        assert not s.scalar(select(db.Job.id))
        assert not s.scalar(select(db.Publication.id))
        assert not s.get(db.Review,'q').is_answered


def test_concurrent_claim_and_each_role_commits_at_most_once(env):
    db,module=env;body=payload(env)
    claims=race(lambda:create(env,body),lambda:create(env,body))
    assert sorted(x[0] for x in claims)==[200,409]
    lease=next(x[1] for x in claims if x[0]==200)
    drafts=race(lambda:author(env,lease),lambda:author(env,lease))
    assert sorted(x[0] for x in drafts)==[200,409]
    key=next(x[1]['candidate_key'] for x in drafts if x[0]==200)
    verdicts=race(lambda:reviewer(env,lease,key),lambda:reviewer(env,lease,key))
    assert sorted(x[0] for x in verdicts)==[200,409]
    with db.Session() as s:
        assert [x.details['event'] for x in s.scalars(select(db.Activity).order_by(db.Activity.id))]==[
            'selected','candidate','external_verdict']
        assert s.get(db.Setting,module.PREFIX+'lease:'+lease['lease_id']).value['status']=='checked_quarantine'
    assert_quarantined(env)


def test_verdict_waits_for_review_lock_then_denies_stale_input(env,monkeypatch):
    db,module=env;lease=create(env);key=author(env,lease)['candidate_key']
    attempted=Event();original=module._lock_review
    def lock(*args,**kwargs):
        attempted.set();return original(*args,**kwargs)
    monkeypatch.setattr(module,'_lock_review',lock)
    with db.Session() as transaction,ThreadPoolExecutor(max_workers=1) as pool:
        q=transaction.scalar(select(db.Review).where(db.Review.id=='q').with_for_update())
        future=pool.submit(lambda:status(lambda:reviewer(env,lease,key)))
        assert attempted.wait(5)
        q.text='Изменённый вопрос';transaction.commit()
        assert future.result(timeout=10)[0]==409
    assert_quarantined(env)


def test_racing_revoke_never_creates_any_sendable_draft(env):
    db,module=env;lease=create(env);key=author(env,lease)['candidate_key']
    outcomes=race(lambda:revoke(env,lease),lambda:reviewer(env,lease,key))
    assert outcomes[0][0]==200 and outcomes[1][0] in (200,409)
    with db.Session() as s:
        assert s.get(db.Setting,module.PREFIX+'lease:'+lease['lease_id']).value['status']=='revoked'
    assert status(lambda:reviewer(env,lease,key))[0]==409
    assert_quarantined(env)
