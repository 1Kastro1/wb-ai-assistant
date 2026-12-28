"""Isolated test DB and unique schema only. No provider, network model or user data."""
import os
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

pytestmark = pytest.mark.skipif(os.environ.get('WB_POSTGRES_TEST') != '1', reason='synthetic PostgreSQL only')

@pytest.fixture
def native():
    url = make_url(os.environ['DATABASE_URL'])
    assert (url.drivername,url.host,url.database,url.username) == ('postgresql+psycopg','127.0.0.1','wb_workbench_tests','test_runner')
    assert not url.query and url.port in (5432,55626)
    schema = 'scoped_fence_'+uuid4().hex
    admin = create_engine(url)
    with admin.begin() as conn: conn.exec_driver_sql('CREATE SCHEMA '+schema)
    engine = create_engine(url.set(query={'options':'-csearch_path='+schema}))
    try:
        from app import db, scoped_proof_fence as fence, editorial_evidence_fence as e3
        from app.editorial_action_index import install_immutability
        with engine.begin() as conn:
            assert conn.scalar(text('SELECT current_schema()')) == schema
            db.Base.metadata.create_all(conn); install_immutability(conn); e3.install(conn); fence.install(conn)
        with Session(engine) as session:
            session.add(db.Product(id='synthetic-p',name='Test',brand='Exact',part_number='T1',marketplace='wb'))
            session.add(db.Product(id='unrelated',name='Other',brand='Other',part_number='U1',marketplace='ozon'))
            session.commit()
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn: conn.exec_driver_sql('DROP SCHEMA '+schema+' CASCADE')
        admin.dispose()

def test_enable_requires_quiescent_writer_but_never_waits(native):
    from app import scoped_proof_fence as f, editorial_evidence_fence as e3
    with Session(native) as writer, Session(native) as publisher:
        writer.execute(text("UPDATE products SET name=name WHERE id='synthetic-p'"))
        assert e3.ready(publisher) and not f.ready(publisher)
        assert not f.activate(publisher)
        writer.rollback()
        assert f.activate(publisher) and f.ready(publisher)
        publisher.commit()
        for statement in ('DELETE FROM '+f.MARKER, 'TRUNCATE '+f.MARKER):
            with pytest.raises(DBAPIError): writer.execute(text(statement))
            writer.rollback()
        assert f.ready(publisher)
        assert not publisher.scalar(text('SELECT EXISTS(SELECT 1 FROM editorial_gate_activations)'))

@pytest.mark.parametrize('old_snapshot',[False,True])
def test_final_provider_call_fences_relevant_not_unrelated_writes(native,old_snapshot):
    from app import db, scoped_proof_fence as f
    review=SimpleNamespace(wb_account_id='synthetic-store',text='Жалоба',marketplace='wb')
    provider = Mock()
    with Session(native) as writer, Session(native) as publisher:
        if old_snapshot:
            writer.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'))
            assert writer.scalar(text('SELECT count(*) FROM '+f.MARKER)) == 0
        assert f.activate(publisher); publisher.commit()
        assert f.lock_current(publisher,review,publisher.get(db.Product,'synthetic-p'))
        with pytest.raises(DBAPIError) as err:
            writer.execute(text("UPDATE products SET name=name WHERE id='synthetic-p'"))
        assert err.value.orig.sqlstate == '40001'; writer.rollback()
        writer.execute(text("UPDATE products SET name=name WHERE id='unrelated'")); writer.commit()
        for stmt in ("INSERT INTO app_settings(key,value) VALUES ('review-template-edits','{}')",
                     "INSERT INTO products(id,name,brand) VALUES ('new-same-brand','test','exact')"):
            with pytest.raises(DBAPIError) as err: writer.execute(text(stmt))
            assert err.value.orig.sqlstate in ('40001','55000'); writer.rollback()
        provider('synthetic-only'); publisher.commit()
        writer.execute(text("UPDATE products SET name=name WHERE id='synthetic-p'")); writer.commit()
        provider.assert_called_once_with('synthetic-only')

def test_preexisting_active_writer_fails_closed(native):
    from app import scoped_proof_fence as f,db
    review=SimpleNamespace(wb_account_id='synthetic-store',text='Жалоба',marketplace='wb')
    with Session(native) as writer,Session(native) as publisher:
        assert f.activate(publisher); publisher.commit()
        writer.execute(text("UPDATE products SET name=name WHERE id='synthetic-p'"))
        assert not f.lock_current(publisher,review,publisher.get(db.Product,'synthetic-p'))
        writer.rollback();publisher.rollback()
        writer.execute(text('ALTER TABLE products DISABLE TRIGGER scoped_cert_write_products'));writer.commit()
        assert not f.ready(publisher)
