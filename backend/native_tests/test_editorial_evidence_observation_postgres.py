"""Native proof that committed row versions detect a same-value replacement.
Only disposable CI database and isolated temporary schema. No model/provider.
"""
import os
from uuid import uuid4
from types import SimpleNamespace
import pytest
from sqlalchemy import create_engine,text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

pytestmark=pytest.mark.skipif(os.environ.get('WB_POSTGRES_TEST')!='1',reason='disposable PostgreSQL only')


def test_native_committed_same_value_product_and_setting_write_changes_staged_revision():
    url=make_url(os.environ['DATABASE_URL'])
    assert (url.drivername,url.host,url.port,url.database,url.username)==('postgresql+psycopg','127.0.0.1',5432,'wb_workbench_tests','test_runner')
    assert not url.query
    schema='editorial_observation_'+uuid4().hex;admin=create_engine(url)
    with admin.begin() as conn:conn.exec_driver_sql('CREATE SCHEMA '+schema)
    engine=create_engine(url.set(query={'options':'-csearch_path='+schema}))
    try:
        from app.db import Product,Setting,Memory,StoreListing
        from app.editorial_evidence_observation import revision
        with engine.begin() as conn:
            assert conn.scalar(text('SELECT current_schema()'))==schema
            for model in (Product,Setting,Memory,StoreListing):model.__table__.create(conn)
        review=SimpleNamespace(marketplace='wb',wb_account_id='synthetic-wb',text='Качество не устроило')
        def observe():
            with Session(engine) as db:return revision(db,review,db.get(Product,'synthetic-p'),[],[])
        with Session(engine) as db:
            db.add(Product(id='synthetic-p',name='Синтетический товар',brand='TEST',part_number='T1',marketplace='wb'))
            db.add(Setting(key='official_domain:synthetic-p',value='example.invalid'));db.commit()
        first=observe()
        with engine.begin() as conn:conn.execute(text("UPDATE products SET name=name WHERE id='synthetic-p'"))
        second=observe();assert second!=first
        with engine.begin() as conn:conn.execute(text("UPDATE app_settings SET value=value WHERE key='official_domain:synthetic-p'"))
        third=observe();assert third!=second
    finally:
        engine.dispose()
        with admin.begin() as conn:conn.exec_driver_sql('DROP SCHEMA '+schema+' CASCADE')
        admin.dispose()
