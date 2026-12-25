"""Actual PostgreSQL JSON queries; only the disposable CI database is allowed."""
import os
import unittest
from uuid import uuid4
from sqlalchemy import create_engine, select, delete
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from app.db import Base, Product, Setting, Job, StoreProfile, Review, Draft, Action, set_setting
from app.product_search import knowledge_condition
from app.queue_policy import next_job


@unittest.skipUnless(os.environ.get('WB_POSTGRES_TEST') == '1', 'Disposable PostgreSQL required')
class PostgresOperations(unittest.TestCase):
    def test_notification_incidents_deduplicate_across_postgres_connections(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.db import Notification
        from app import notification_center as center
        url = make_url(os.environ['DATABASE_URL']); self.assertEqual(url.database, 'wb_workbench_tests')
        engine = create_engine(url); Base.metadata.create_all(engine); factory = sessionmaker(engine)
        prefix = 'notification-test-' + uuid4().hex
        def report(index):
            with factory() as db:
                center.report_incident(db, 'job:reviews', 'API', 'Ошибка '+str(index), 'error', prefix, prefix)
                db.commit()
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                for future in [pool.submit(report, index) for index in range(2)]:
                    future.result(timeout=10)
            with factory() as db:
                rows = list(db.scalars(select(Notification).where(Notification.store_id == prefix)))
                self.assertEqual(len(rows), 1)
                center.resolve_incident(db, 'job:reviews', prefix, prefix)
                db.commit()
            with factory() as db:
                rows = list(db.scalars(select(Notification).where(Notification.store_id == prefix)))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0].kind, 'resolved:job:reviews')
                self.assertTrue(rows[0].telegram_sent)
        finally:
            with engine.begin() as connection:
                connection.execute(delete(Notification).where(Notification.store_id == prefix))
            engine.dispose()

    def test_memory_listing_reads_exact_metadata_without_n_plus_one(self):
        from app.db import Memory
        from app.memory_listing import list_rules
        from sqlalchemy import event
        url=make_url(os.environ['DATABASE_URL']);self.assertEqual(url.database,'wb_workbench_tests')
        engine=create_engine(url);Base.metadata.create_all(engine);factory=sessionmaker(engine)
        prefix='memory-list-'+uuid4().hex
        try:
            with factory() as db:
                db.add_all([Memory(id=prefix+str(i),text='Synthetic rule '+str(i),
                    enabled=i!=1,scope='global') for i in range(12)])
                set_setting(db,'memory-meta:'+prefix+'1',{'duplicate_of':prefix+'0'})
                db.flush()
                statements=[]
                connection=db.connection()
                def count(conn,cursor,statement,parameters,context,executemany):
                    statements.append(statement)
                event.listen(connection,'before_cursor_execute',count)
                try:
                    rows=[row for row in list_rules(db) if row['id'].startswith(prefix)]
                finally:
                    event.remove(connection,'before_cursor_execute',count)
                self.assertEqual(len(statements),1)
                self.assertEqual(len(rows),12)
                archived=next(row for row in rows if row['id']==prefix+'1')
                self.assertFalse(archived['enabled'])
                self.assertEqual(archived['duplicate_of'],prefix+'0')
                db.rollback()
        finally:
            engine.dispose()

    def test_rule_saves_serialize_across_postgres_connections(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from fastapi import HTTPException
        from app.db import Memory
        from app.rule_duplicates import rule_write, require_unique
        url = make_url(os.environ['DATABASE_URL']); self.assertEqual(url.database, 'wb_workbench_tests')
        engine = create_engine(url); Base.metadata.create_all(engine); factory = sessionmaker(engine)
        prefix = 'rule-race-' + uuid4().hex
        started, finished = Event(), Event()
        def second_save():
            started.set()
            try:
                with factory() as db, rule_write(db):
                    row = Memory(id=prefix+'b', text=prefix+'  НЕ обещай результат.', kind='REVIEW_RULE', scope='global')
                    require_unique(db,row); db.add(row); db.commit()
                    return 'created'
            except HTTPException as error:
                return error.status_code
            finally:
                finished.set()
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                with factory() as db, rule_write(db):
                    row = Memory(id=prefix+'a',text=prefix+' Не обещай результат.',kind='REVIEW_RULE',scope='global')
                    require_unique(db,row)
                    future = pool.submit(second_save)
                    self.assertTrue(started.wait(5))
                    self.assertFalse(finished.wait(.15))
                    db.add(row);db.commit()
                self.assertEqual(future.result(timeout=10),409)
            with factory() as db:
                self.assertEqual(list(db.scalars(select(Memory.id).where(Memory.id.like(prefix+'%')))),[prefix+'a'])
        finally:
            with engine.begin() as connection:
                connection.execute(delete(Memory).where(Memory.id.like(prefix+'%')))
            engine.dispose()

    def test_page_equivalence_keeps_source_spellings_on_postgres(self):
        from app.shared_marketplaces import equivalent_products, equivalent_product_groups
        url=make_url(os.environ['DATABASE_URL']);self.assertEqual(url.database,'wb_workbench_tests')
        engine=create_engine(url);Base.metadata.create_all(engine);factory=sessionmaker(engine)
        prefix='catalog-page-'+uuid4().hex
        try:
            with factory() as db:
                products=[Product(id=prefix+suffix,name='Filter',brand=prefix,part_number=article)
                    for suffix,article in [('compact','A17'),('dash','A-17')]]
                products.append(Product(id=prefix+'legacy',name='Filter',brand=prefix,part_number='',facts=[
                    {'text':'Артикул производителя: A-17','source':'Карточка товара','source_type':'marketplace','verification_status':'VERIFIED'}]))
                db.add_all(products);db.flush()
                expected={p.id:{c.id for c in equivalent_products(db,p)} for p in products}
                groups=equivalent_product_groups(db,products)
                self.assertEqual({key:{p.id for p in value} for key,value in groups.items()},expected)
                self.assertNotIn(prefix+'legacy',expected[prefix+'compact'])
                self.assertIn(prefix+'legacy',expected[prefix+'dash'])
                db.rollback()
        finally:engine.dispose()

    def test_catalog_lookup_indexes_migrate_concurrently_and_support_both_paths(self):
        import importlib.util
        from pathlib import Path
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from sqlalchemy import text
        from app.catalog_lookup_sql import brand_lookup_key, article_lookup_key
        url = make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database, 'wb_workbench_tests')
        engine = create_engine(url)
        schema = 'catalog_migration_' + uuid4().hex
        spec = importlib.util.spec_from_file_location('catalog_migration', Path(__file__).parents[1] / 'migrations/versions/0020_catalog_lookup_indexes.py')
        migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
        try:
            with engine.connect() as connection:
                connection.exec_driver_sql('CREATE SCHEMA ' + schema)
                connection.exec_driver_sql('SET search_path TO ' + schema)
                connection.exec_driver_sql("CREATE TABLE products(id text PRIMARY KEY, brand text, part_number text, facts json)")
                connection.exec_driver_sql("INSERT INTO products VALUES ('direct','NITTO','A-17','[]'),('legacy','NITTO','','[]')")
                connection.commit()
                context = MigrationContext.configure(connection)
                with context.begin_transaction():
                    with Operations.context(context):
                        migration.upgrade(); migration.upgrade()
                connection.commit()
                self.assertEqual(connection.exec_driver_sql('SELECT count(*) FROM products').scalar(), 2)
                valid = connection.execute(text("SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid WHERE c.relnamespace=current_schema()::regnamespace AND c.relname LIKE 'ix_products_%'")).scalars().all()
                self.assertEqual(valid, [True, True])
                connection.exec_driver_sql('SET enable_seqscan = off')
                for predicate, name in [
                    ("lower(trim(brand))='nitto' AND upper(replace(replace(replace(replace(replace(part_number,'-',''),' ',''),'.',''),'/',''),'_',''))='A17'", 'ix_products_brand_article_lookup'),
                    ("lower(trim(brand))='nitto' AND part_number='' AND cast(facts AS VARCHAR) LIKE '%A-17%'", 'ix_products_legacy_brand_lookup')]:
                    plan = str(connection.execute(text('EXPLAIN SELECT id FROM products WHERE ' + predicate)).all())
                    self.assertIn(name, plan)
                connection.commit()
                with Operations.context(MigrationContext.configure(connection)):
                    migration.downgrade()
                self.assertEqual(connection.exec_driver_sql('SELECT count(*) FROM products').scalar(), 2)
                connection.commit()
        finally:
            with engine.begin() as connection:
                connection.exec_driver_sql('DROP SCHEMA IF EXISTS ' + schema + ' CASCADE')
            engine.dispose()

    def test_pipeline_counts_use_real_postgres_flags_and_scoped_jobs(self):
        from app.pipeline_overview import _overview
        url=make_url(os.environ['DATABASE_URL']);self.assertEqual(url.database,'wb_workbench_tests')
        engine=create_engine(url);Base.metadata.create_all(engine);factory=sessionmaker(engine)
        prefix='pipeline-'+uuid4().hex
        try:
            with factory() as db:
                store=StoreProfile(id=prefix,provider='wb',name='Test store')
                db.add_all([store,Product(id=prefix,name='Test product')]);db.flush()
                for suffix,quality in [('ready',{'passed':True,'owner_rules':{'checked':True,'passed':True}}),
                        ('retry',{'passed':False,'owner_rules':{'technical_error':True,'passed':False,'checked':False}})]:
                    rid=prefix+suffix
                    db.add(Review(id=rid,wb_review_id=rid,wb_account_id=prefix,product_id=prefix,text='Test',rating=5));db.flush()
                    db.add(Draft(id=rid,review_id=rid,text='Reply',original='Reply',quality=quality))
                db.add(Job(id=prefix,kind='draft_recheck',result={'account_id':prefix,'policy_regeneration':True,'total':10,'processed':2}))
                db.flush()
                result=_overview(db,{prefix:store})[0]
                self.assertEqual(result['counts']['ready'],1)
                self.assertEqual(result['counts']['technical'],1)
                self.assertEqual(result['counts']['personal'],0)
                self.assertEqual(result['refresh']['remaining'],8)
                db.rollback()
        finally:engine.dispose()

    def test_streaming_checker_is_single_under_concurrent_enqueue(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.rule_retry import automatic_queue
        url=make_url(os.environ['DATABASE_URL']);self.assertEqual(url.database,'wb_workbench_tests')
        engine=create_engine(url);Base.metadata.create_all(engine);factory=sessionmaker(engine)
        account='verify-race-'+uuid4().hex
        def enqueue_one(_):
            with factory() as db:
                job=automatic_queue(db,account);jid=job.id;db.commit();return jid
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:ids=list(pool.map(enqueue_one,range(8)))
            self.assertEqual(len(set(ids)),1)
            with factory() as db:
                self.assertTrue(db.get(Job,ids[0]).result['technical_scan'])
                db.execute(delete(Job).where(Job.id==ids[0]));db.commit()
        finally:engine.dispose()

    def test_generation_checkpoint_migration_is_idempotent_and_preserves_outcomes(self):
        import importlib.util
        from pathlib import Path
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        url=make_url(os.environ['DATABASE_URL']);self.assertEqual(url.database,'wb_workbench_tests')
        engine=create_engine(url);schema='outcome_migration_'+uuid4().hex
        spec=importlib.util.spec_from_file_location('outcome_migration',Path(__file__).parents[1]/'migrations/versions/0017_generation_outcome_category.py')
        migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql('CREATE SCHEMA '+schema)
                connection.exec_driver_sql('SET LOCAL search_path TO '+schema)
                connection.exec_driver_sql('CREATE TABLE generation_outcomes(job_id text,review_id text,attention boolean)')
                connection.exec_driver_sql("INSERT INTO generation_outcomes VALUES ('job','review',true)")
                with Operations.context(MigrationContext.configure(connection)):
                    migration.upgrade();migration.upgrade()
                    self.assertEqual(connection.exec_driver_sql('SELECT category FROM generation_outcomes').scalar(),'generated')
                    migration.downgrade()
                    self.assertTrue(connection.exec_driver_sql('SELECT attention FROM generation_outcomes').scalar())
                connection.exec_driver_sql('SET LOCAL search_path TO public')
                connection.exec_driver_sql('DROP SCHEMA '+schema+' CASCADE')
        finally:engine.dispose()

    def test_publication_schedule_migration_preserves_existing_slots(self):
        import importlib.util
        from pathlib import Path
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        url=make_url(os.environ['DATABASE_URL']);self.assertEqual(url.database,'wb_workbench_tests')
        engine=create_engine(url);schema='publication_migration_'+uuid4().hex
        spec=importlib.util.spec_from_file_location('publication_migration',Path(__file__).parents[1]/'migrations/versions/0016_publication_schedule.py')
        migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql('CREATE SCHEMA '+schema)
                connection.exec_driver_sql('SET LOCAL search_path TO '+schema)
                connection.exec_driver_sql('CREATE TABLE publication_jobs(id text PRIMARY KEY,review_id text UNIQUE,action_id text,status text)')
                connection.exec_driver_sql("INSERT INTO publication_jobs VALUES ('one','review','approved','published'),('two','other','interrupted','uncertain')")
                with Operations.context(MigrationContext.configure(connection)):
                    migration.upgrade();migration.upgrade()
                    self.assertEqual(connection.exec_driver_sql('SELECT scheduled_job_id FROM publication_jobs ORDER BY id').scalars().all(),['',''])
                    self.assertEqual(connection.exec_driver_sql('SELECT status FROM publication_jobs ORDER BY id').scalars().all(),['published','uncertain'])
                    migration.downgrade()
                    self.assertEqual(connection.exec_driver_sql('SELECT count(*) FROM publication_jobs').scalar(),2)
                connection.exec_driver_sql('SET LOCAL search_path TO public')
                connection.exec_driver_sql('DROP SCHEMA '+schema+' CASCADE')
        finally:engine.dispose()

    def test_scheduled_publication_reserves_one_slot_under_concurrent_confirmation(self):
        import asyncio
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        from app import services, config
        from app.db import User, Account, Publication, setting
        url = make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database, 'wb_workbench_tests')
        engine = create_engine(url); Base.metadata.create_all(engine); factory = sessionmaker(engine)
        prefix = 'scheduled-race-' + uuid4().hex
        keys = ('automation_schedule','test_mode','safe_mode','assistant_enabled')
        calls = []
        class Provider:
            async def publish(self, db, review, reply):
                calls.append(review.id); await asyncio.sleep(.05)
        try:
            with factory() as db:
                previous = {key: db.get(Setting,key).value if db.get(Setting,key) else None for key in keys}
                db.add(User(id=prefix,username=prefix,display_name='Test owner',password_hash='unused',role='owner',enabled=True))
                db.add(StoreProfile(id=prefix,name='Test',provider='wb'))
                db.add(Account(id=prefix,encrypted_token='unused'))
                db.add(Product(id=prefix,name='Автотовар',brand='TEST')); db.flush()
                db.add(Review(id=prefix,wb_review_id=prefix,wb_account_id=prefix,product_id=prefix,
                    marketplace='wb',rating=5,text='',status='draft_ready',manual=False,risk='NORMAL')); db.flush()
                reply = 'Добрый день! Спасибо за высокую оценку!'
                db.add(Draft(id=prefix,review_id=prefix,text=reply,original=reply,revision=1,quality={'passed':True}))
                db.add(Job(id=prefix,kind='scheduled_publication',status='queued',result={'account_id':prefix,'authorization':prefix}))
                set_setting(db,'automation_schedule',{'enabled':True,'publication_enabled':True,'publication_authorization':prefix,'publication_authorized_by':prefix,'publication_reviews':True})
                for key,value in [('test_mode',False),('safe_mode',False),('assistant_enabled',True)]:set_setting(db,key,value)
                for index in range(2):
                    db.add(Action(id=prefix+str(index),kind='publish',payload={'scheduled_job_id':prefix,'test_mode':False,'items':[{'review_id':prefix,'draft_id':prefix,'revision':1,'text':reply,'rating':5,'manual':False}]}))
                db.commit()
            def confirm(index):
                with factory() as db:
                    try:
                        asyncio.run(services.confirm_action(db,prefix+str(index),actor_id=prefix,scheduled_job_id=prefix));return True
                    except ValueError:return False
            with patch.object(config,'REAL_PUBLISH',True), patch.object(services,'REAL_PUBLISH',True), patch.object(services,'provider_for',lambda store:Provider()):
                with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(confirm,range(2)))
            self.assertEqual(sum(results),1);self.assertEqual(calls,[prefix])
        finally:
            with factory() as db:
                db.execute(delete(Publication).where(Publication.review_id==prefix))
                db.execute(delete(Action).where(Action.id.startswith(prefix)))
                db.execute(delete(Job).where(Job.id==prefix));db.execute(delete(Draft).where(Draft.id==prefix))
                db.execute(delete(Review).where(Review.id==prefix));db.execute(delete(Product).where(Product.id==prefix))
                db.execute(delete(Account).where(Account.id==prefix));db.execute(delete(StoreProfile).where(StoreProfile.id==prefix))
                db.execute(delete(User).where(User.id==prefix))
                for key,value in previous.items():
                    if value is None:db.execute(delete(Setting).where(Setting.key==key))
                    else:set_setting(db,key,value)
                db.commit()
            engine.dispose()

    def test_projected_flags_migrate_existing_rows_and_update_on_writes(self):
        import importlib.util
        import json
        from sqlalchemy import text
        from pathlib import Path
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        url = make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database, 'wb_workbench_tests')
        engine = create_engine(url)
        schema = 'flags_migration_' + uuid4().hex
        spec = importlib.util.spec_from_file_location('flags_migration', Path(__file__).parents[1] / 'migrations/versions/0015_draft_flags.py')
        migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql('CREATE SCHEMA ' + schema)
                connection.exec_driver_sql('SET LOCAL search_path TO ' + schema)
                connection.exec_driver_sql("CREATE TABLE generated_answers (id text PRIMARY KEY, quality jsonb NOT NULL, model text, text text, revision integer)")
                connection.exec_driver_sql("CREATE TABLE generation_outcomes (job_id text, review_id text, attention boolean)")
                connection.execute(text("INSERT INTO generated_answers VALUES ('saved', CAST(:quality AS jsonb), 'safety-fallback', 'Employee text', 9)"), {'quality': json.dumps({'passed': False, 'owner_rules': {'technical_error': True, 'checked': False}})})
                with Operations.context(MigrationContext.configure(connection)):
                    migration.upgrade(); migration.upgrade()
                    self.assertEqual(tuple(connection.exec_driver_sql('SELECT quality_passed, quality_technical, quality_pending, quality_attention, text, revision FROM generated_answers').one()), (False, True, True, False, 'Employee text', 9))
                    connection.execute(text('UPDATE generated_answers SET quality = CAST(:quality AS jsonb)'), {'quality': json.dumps({'passed': True, 'owner_rules': {'passed': True, 'checked': True}, 'repair_audit': {'rules_rechecked_at': 'today'}})})
                    self.assertEqual(tuple(connection.exec_driver_sql('SELECT quality_passed, quality_technical, quality_pending, quality_attention FROM generated_answers').one()), (True, False, False, False))
                    migration.downgrade()
                connection.exec_driver_sql('SET LOCAL search_path TO public')
                connection.exec_driver_sql('DROP SCHEMA ' + schema + ' CASCADE')
        finally:
            engine.dispose()

    def test_verified_positive_stale_status_and_short_praise_fast_lane(self):
        from app.services import manual_review_condition
        from app.batch_processing import fast_condition
        url = make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database, 'wb_workbench_tests')
        engine = create_engine(url); Base.metadata.create_all(engine); factory = sessionmaker(engine)
        prefix = 'positive-fast-' + uuid4().hex
        try:
            with factory() as db:
                db.add(Product(id=prefix, name='Лампочки')); db.flush()
                for suffix, text, passed, checked in [('verified','Отличные лампочки.',True,True),
                    ('pending','Хорошая штука',False,False),('complaint','Отлично, но не работает',False,True)]:
                    db.add(Review(id=prefix+suffix, wb_review_id=prefix+suffix, product_id=prefix,
                        text=text, rating=5, status='manual_review', risk='NORMAL', manual=False)); db.flush()
                    db.add(Draft(id=prefix+suffix, review_id=prefix+suffix, text='Reply', original='Reply',
                        quality={'passed':passed,'text_issues':[], 'owner_rules':{'passed':passed,
                            'checked':checked,'status':'pending' if not checked else 'verified','violations':[]}}))
                db.commit()
                base = select(Review.id).outerjoin(Draft, Draft.review_id == Review.id).where(Review.id.startswith(prefix))
                self.assertEqual(set(db.scalars(base.where(manual_review_condition()))), {prefix+'complaint'})
                self.assertEqual(set(db.scalars(base.where(fast_condition()))), {prefix+'verified',prefix+'pending'})
        finally:
            with factory() as db:
                db.execute(delete(Draft).where(Draft.id.startswith(prefix)))
                db.execute(delete(Review).where(Review.id.startswith(prefix)))
                db.execute(delete(Product).where(Product.id == prefix)); db.commit()
            engine.dispose()

    def test_technical_filter_never_hides_low_ratings_or_content_defects(self):
        from app.services import manual_review_condition, technical_review_condition
        url = make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database, 'wb_workbench_tests')
        engine = create_engine(url); Base.metadata.create_all(engine); factory = sessionmaker(engine)
        prefix = 'rule-retry-' + uuid4().hex
        try:
            with factory() as db:
                db.add(Product(id=prefix, name='Test')); db.flush()
                for suffix, rating, issues in [('positive',5,[]),('negative',3,[]),('defect',5,['Неверный ответ'])]:
                    db.add(Review(id=prefix+suffix, wb_review_id=prefix+suffix, product_id=prefix,
                        text='Test', rating=rating, status='manual_review', risk='NORMAL', manual=False))
                    db.flush()
                    db.add(Draft(id=prefix+suffix, review_id=prefix+suffix, text='Reply', original='Reply',
                        model='safety-fallback-1.2', quality={'passed':False,'text_issues':issues,
                        'owner_rules':{'passed':False,'technical_error':True,'violations':[]}}))
                db.commit()
                base = select(Review.id).outerjoin(Draft, Draft.review_id == Review.id).where(Review.id.startswith(prefix))
                self.assertEqual(set(db.scalars(base.where(manual_review_condition()))), {prefix+'negative', prefix+'defect'})
                self.assertEqual(len(list(db.scalars(base.where(technical_review_condition())))), 3)
        finally:
            with factory() as db:
                db.execute(delete(Draft).where(Draft.id.startswith(prefix)))
                db.execute(delete(Review).where(Review.id.startswith(prefix)))
                db.execute(delete(Product).where(Product.id == prefix)); db.commit()
            engine.dispose()

    def test_bulk_manifest_double_click_and_pagination_on_postgresql(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        from app import bulk_publication as bulk
        url = make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database, 'wb_workbench_tests')
        self.assertTrue(url.drivername.startswith('postgresql'))
        engine = create_engine(url); Base.metadata.create_all(engine)
        factory = sessionmaker(engine, expire_on_commit=False)
        prefix, aid, jid = 'bulk-ci-'+uuid4().hex, None, None
        try:
            with factory() as db:
                db.add(StoreProfile(id=prefix, name='Test WB', provider='wb'))
                db.add(Product(id=prefix, name='Test')); db.flush()
                for i in range(105):
                    rid = prefix+str(i).zfill(3)
                    db.add(Review(id=rid, wb_review_id=rid, wb_account_id=prefix, product_id=prefix,
                                  marketplace='wb', rating=5, text='', status='draft_ready'))
                db.flush()
                for i in range(105):
                    rid = prefix+str(i).zfill(3)
                    db.add(Draft(id=rid, review_id=rid, text='Добрый день! Спасибо за высокую оценку!',
                                 original='Добрый день! Спасибо за высокую оценку!', quality={'passed': True}))
                db.commit()
            def click():
                with factory() as db:
                    return bulk.start(db, prefix, 'ci-actor').id
            with ThreadPoolExecutor(max_workers=2) as executor:
                ids = list(executor.map(lambda _: click(), range(2)))
            self.assertEqual(ids[0], ids[1]); aid = ids[0]
            with factory() as db:
                jid = db.get(Action, aid).payload['prepare_job_id']
            with patch.object(bulk, 'Session', factory), patch.object(bulk, 'matching_owner_rules', return_value=[]):
                bulk.prepare_step(jid)
            with factory() as db:
                parent = db.get(Action, aid)
                self.assertEqual(parent.status, 'pending')
                self.assertEqual(parent.payload['total'], 105)
                page = bulk.preview(db, parent, 100)
                self.assertEqual(len(page['items']), 5)
                self.assertEqual(page['items'][0]['review_id'], prefix+'100')
                from app import bulk_exclusions as exclusions
                exclusions.save_chunk(db, parent, [{'review_id': prefix+'100', 'reason': 'check_timeout',
                    'at': '2026-10-27T00:00:00+00:00', 'retrospective': True}])
                db.commit()
                filtered = exclusions.page(db, parent, reason='check_timeout', sort='rating_desc')
                self.assertEqual(filtered['total'], 1)
                self.assertEqual(filtered['items'][0]['id'], prefix+'100')
                # Two independent JSON-flattening subqueries must keep their
                # own kind/parent bindings when retrying recovery errors.
                from app import bulk_recovery as recovery
                manifests = list(db.scalars(select(Action).where(Action.kind == bulk.MANIFEST_KIND,
                    Action.payload['parent_id'].as_string() == aid)))
                for manifest in manifests:
                    manifest.payload = {**manifest.payload, 'items': [item for item in manifest.payload['items'] if item['review_id'] != prefix+'100']}
                db.commit()
                recovery_id = recovery.start(db, parent, 'ci-actor')['id']
                self.assertEqual(recovery.start(db, parent, 'ci-actor')['id'], recovery_id)
                recovery_job = db.get(Job, recovery_id)
                self.assertEqual(recovery_job.result['total'], 1)
                chunk = db.scalar(select(Action).where(Action.kind == recovery.ITEMS, Action.payload['parent_id'].as_string() == recovery_id))
                chunk.payload = {**chunk.payload, 'items': [{**chunk.payload['items'][0], 'reason': 'error'}]}
                recovery_job.status = 'completed'
                db.commit()
                retry = recovery.start(db, parent, 'ci-actor', retry_errors=True)
                self.assertEqual(retry['total'], 1)
        finally:
            with factory() as db:
                recovery_ids = list(db.scalars(select(Job.id).where(Job.kind == 'wb_excluded_recovery', Job.result['account_id'].as_string() == prefix)))
                if recovery_ids:
                    db.execute(delete(Action).where(Action.payload['parent_id'].as_string().in_(recovery_ids)))
                    db.execute(delete(Job).where(Job.id.in_(recovery_ids)))
                if aid:
                    db.execute(delete(Action).where(Action.payload['parent_id'].as_string() == aid))
                    db.execute(delete(Action).where(Action.id == aid))
                if jid:
                    db.execute(delete(Job).where(Job.id == jid))
                db.execute(delete(Draft).where(Draft.id.startswith(prefix)))
                db.execute(delete(Review).where(Review.id.startswith(prefix)))
                db.execute(delete(Product).where(Product.id == prefix))
                db.execute(delete(StoreProfile).where(StoreProfile.id == prefix)); db.commit()
            engine.dispose()

    def test_manual_queue_counts_match_rows_without_a_cartesian_join(self):
        from app.main import work_queue
        url=make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database,'wb_workbench_tests')
        self.assertTrue(url.drivername.startswith('postgresql'))
        engine=create_engine(url);Base.metadata.create_all(engine);factory=sessionmaker(engine)
        prefix='manual-queue-'+uuid4().hex
        try:
            with factory() as db:
                db.add(StoreProfile(id=prefix,name='Test',provider='wb'))
                db.add(Product(id=prefix,name='Test'));db.flush()
                for suffix,rating,market,passed in [('negative',2,'wb',None),('failed',5,'wb',False),('good',5,'wb',True),('question',0,'wb_question',None)]:
                    db.add(Review(id=prefix+suffix,wb_review_id=prefix+suffix,wb_account_id=prefix,product_id=prefix,rating=rating,text='',marketplace=market,manual=False));db.flush()
                    if passed is not None:db.add(Draft(id=prefix+suffix,review_id=prefix+suffix,text='Reply',original='Reply',quality={'passed':passed}))
                db.commit()
                result=work_queue({'role':'owner'},db,store_id=prefix,view='manual')
                self.assertEqual(result['total'],2)
                self.assertEqual({row['id'] for row in result['items']},{prefix+'negative',prefix+'failed'})
        finally:
            with factory() as db:
                db.execute(delete(Draft).where(Draft.id.startswith(prefix)))
                db.execute(delete(Review).where(Review.id.startswith(prefix)))
                db.execute(delete(Product).where(Product.id==prefix))
                db.execute(delete(StoreProfile).where(StoreProfile.id==prefix));db.commit()
            engine.dispose()

    def test_catalog_trust_and_queue_json(self):
        url = make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database, 'wb_workbench_tests')
        self.assertTrue(url.drivername.startswith('postgresql'))
        engine = create_engine(url)
        Base.metadata.create_all(engine)
        factory = sessionmaker(engine)
        prefix = 'operations-' + uuid4().hex
        try:
            with factory() as db:
                for suffix, source, conflict in [('a','https://docs.brand.test/instruction',False),('b','https://brand.test.evil/instruction',False),('c','https://brand.test/instruction',True)]:
                    db.add(Product(id=prefix+suffix,name=suffix,facts=[{'kind':'instruction','verification_status':'VERIFIED','source':source,'conflict':conflict}]))
                    set_setting(db,'official_domain:'+prefix+suffix,'brand.test')
                db.add(Job(id=prefix,kind='reviews',result={'retry_at':0}))
                db.commit()
                ids=list(db.scalars(select(Product.id).where(Product.id.startswith(prefix),knowledge_condition(db))))
                self.assertEqual(ids,[prefix+'a'])
                self.assertIsNotNone(next_job(db,('reviews',)))
        finally:
            with factory() as db:
                db.execute(delete(Product).where(Product.id.startswith(prefix)))
                db.execute(delete(Setting).where(Setting.key.startswith('official_domain:'+prefix)))
                db.execute(delete(Job).where(Job.id==prefix));db.commit()
            engine.dispose()


    def test_complaint_draft_insert_never_overwrites_concurrent_manual_record(self):
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        from app.complaint_automation import _insert_draft
        url = make_url(os.environ['DATABASE_URL']); self.assertEqual(url.database, 'wb_workbench_tests')
        engine = create_engine(url); Base.metadata.create_all(engine); factory = sessionmaker(engine)
        review = SimpleNamespace(id='complaint-race-' + uuid4().hex)
        key = 'review-complaint:' + review.id
        def create(index):
            with factory() as db:
                inserted = _insert_draft(db, review, {'revision': 1, 'source': 'automatic', 'status': 'draft', 'text': str(index)})
                db.commit()
                return inserted
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [pool.submit(create, index) for index in range(2)]
                self.assertEqual(sorted(future.result(timeout=10) for future in results), [False, True])
            with factory() as db:
                row = db.get(Setting, key)
                self.assertEqual(row.value['status'], 'draft')
                manual = {'revision': 7, 'status': 'pending', 'text': 'Manual complaint'}
                row.value = manual
                db.commit()
            self.assertFalse(create(3))
            with factory() as db:
                self.assertEqual(db.get(Setting, key).value, manual)
        finally:
            with engine.begin() as connection:
                connection.execute(delete(Setting).where(Setting.key == key))
            engine.dispose()


    def test_complaint_moderation_summary_scopes_and_groups_real_postgres_json(self):
        from app.complaint_automation import moderation_summary
        url = make_url(os.environ['DATABASE_URL']); self.assertEqual(url.database, 'wb_workbench_tests')
        engine = create_engine(url); Base.metadata.create_all(engine); factory = sessionmaker(engine)
        prefix = 'complaint-moderation-' + uuid4().hex
        try:
            with factory() as db:
                db.add(Product(id=prefix+'p', name='Test product', brand=prefix, part_number='A17'))
                db.flush()
                for index, (store, source, status, reason) in enumerate((
                        (prefix, 'automatic', 'approved', 'unrelated'),
                        (prefix, 'automatic', 'rejected', 'unrelated'),
                        (prefix, 'automatic', 'approved', 'abuse'),
                        (prefix, 'manual', 'approved', 'unrelated'),
                        (prefix+'other', 'automatic', 'approved', 'unrelated'),
                        (prefix, 'automatic', 'draft', 'unrelated'))):
                    rid = prefix + str(index)
                    db.add(Review(id=rid, wb_review_id=rid, wb_account_id=store,
                                  product_id=prefix+'p', marketplace='wb', rating=1, text='Synthetic feedback'))
                    set_setting(db, 'review-complaint:'+rid,
                                {'source': source, 'status': status, 'reason': reason})
                db.flush()
                self.assertEqual(moderation_summary(db, prefix), {
                    'approved': 2, 'rejected': 1, 'source': 'local',
                    'by_reason': {'unrelated': {'approved': 1, 'rejected': 1},
                                  'abuse': {'approved': 1, 'rejected': 0}}})
                db.rollback()
        finally:
            engine.dispose()

    def test_delivery_diagnostics_exact_readback_and_index_on_postgres(self):
        from datetime import datetime, timedelta, timezone
        from sqlalchemy import text
        from app.db import Account, Publication
        from app.delivery_diagnostics import confirmed_delivery, delivery_query
        url = make_url(os.environ['DATABASE_URL'])
        # This runtime fixture is only for the existing disposable localhost CI
        # service. All schema and fixture writes are rolled back, never shared.
        self.assertEqual(url.database, 'wb_workbench_tests')
        self.assertEqual(url.host, '127.0.0.1')
        self.assertEqual(url.username, 'test_runner')
        self.assertTrue(url.drivername.startswith('postgresql'))
        engine = create_engine(url, connect_args={'options': '-c statement_timeout=5000 -c lock_timeout=5000'})
        schema = 'delivery_observation_' + uuid4().hex
        current = datetime(2026, 12, 25, 9, tzinfo=timezone.utc)
        start = (current - timedelta(minutes=30)).isoformat()
        confirmation = (current - timedelta(minutes=20)).isoformat()
        try:
            with engine.connect() as conn:
                tx = conn.begin()
                try:
                    conn.exec_driver_sql('CREATE SCHEMA ' + schema)
                    conn.exec_driver_sql('SET LOCAL search_path TO ' + schema)
                    for model in (StoreProfile, Account, Setting, Product, Review, Publication):
                        model.__table__.create(conn)
                    with sessionmaker(bind=conn)() as db:
                        db.add_all([StoreProfile(id='main', name='Synthetic store', provider='ozon'),
                            StoreProfile(id='other', name='Other store', provider='ozon'),
                            Product(id='product', name='Synthetic product')])
                        db.flush()
                        for rid, store, rating, sections, scheduled, remote in (
                                ('low', 'main', 1, {'supplement': 'Synthetic detail'}, 'schedule', 'published'),
                                ('empty', 'main', 3, {'comment': ' \t\n '}, 'schedule', 'published'),
                                ('high', 'main', 5, {'advantages': 'Synthetic detail'}, 'schedule', 'published'),
                                ('manual', 'main', 2, {}, '', 'published'),
                                ('unconfirmed', 'main', 2, {}, 'schedule', 'answer_pending'),
                                ('other', 'other', 2, {}, 'schedule', 'published')):
                            db.add(Review(id=rid, wb_review_id='external-'+rid, wb_account_id=store,
                                product_id='product', marketplace='ozon', rating=rating, text='',
                                sections=sections, is_answered=True))
                            db.flush()
                            db.add(Publication(id='pub-'+rid, review_id=rid, action_id='action-'+rid,
                                scheduled_job_id=scheduled, status='published', confirmed_at=confirmation))
                            set_setting(db, 'publication-attempt:pub-'+rid, {
                                'identity': {'provider': 'ozon', 'store_id': store, 'connection': 'a'*64},
                                'text': 'Synthetic answer',
                                'review_id': rid, 'external_id': 'external-'+rid,
                                'marketplace': 'ozon', 'action_id': 'action-'+rid,
                                'outcome': 'published', 'remote_state': remote,
                                'attempted_at': start, 'reconciled_at': confirmation,
                            })
                        db.flush()
                        result = confirmed_delivery(db, 'main', start, current=current)
                        self.assertEqual(result['confirmed_scheduled'],
                            {'low_text': 1, 'low_no_text': 1, 'high_text': 1, 'high_no_text': 0})
                        db.execute(text('SET LOCAL enable_seqscan = off'))
                        query = delivery_query('main', 'ozon', start, current.isoformat())
                        sql = str(query.compile(dialect=conn.dialect, compile_kwargs={'literal_binds': True}))
                        plan = str(db.execute(text('EXPLAIN ' + sql)).all())
                        self.assertIn('ix_publication_jobs_confirmed_at', plan)
                finally:
                    if tx.is_active:
                        tx.rollback()
        finally:
            engine.dispose()
