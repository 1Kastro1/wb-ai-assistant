"""Exercise scheduling and JSON failure predicates against disposable PostgreSQL."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from app.db import Base, Product, Review, Draft, Job
from app.draft_audit import automatic_check_condition
from app.queue_policy import next_job, queue_ordering, targeted_background


@unittest.skipUnless(os.environ.get('WB_POSTGRES_TEST') == '1', 'Disposable PostgreSQL required')
class QueueVerificationPostgres(unittest.TestCase):
    def engine(self):
        url=make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database,'wb_workbench_tests')
        self.assertTrue(url.drivername.startswith('postgresql'))
        engine=create_engine(url);Base.metadata.create_all(engine)
        return engine


    def test_event_worker_uses_scope_and_cooldown_on_postgres(self):
        # The same entry point as the worker, with only synthetic answers.
        # All mutations, including commits within run_draft_batch, are inside
        # savepoints of a disposable schema transaction which is rolled back.
        engine = self.engine()
        try:
            with engine.connect() as connection:
                transaction = connection.begin()
                try:
                    schema = 'event_worker_' + uuid4().hex
                    connection.exec_driver_sql('CREATE SCHEMA ' + schema)
                    connection.exec_driver_sql('SET LOCAL search_path TO ' + schema)
                    Base.metadata.create_all(connection, checkfirst=False)
                    factory = sessionmaker(bind=connection, join_transaction_mode='create_savepoint')
                    assert_event_worker_scope(self, factory)
                finally:
                    transaction.rollback()
        finally:
            engine.dispose()

    def test_minion_dedicated_remaining_target_and_running_scan_on_postgres(self):
        import time
        from test_recent_missing_proof_minion import seed, add
        from app.review_minions import candidate
        from app.rule_retry import enqueue as retry_enqueue
        engine = self.engine()
        try:
            with engine.connect() as connection:
                transaction = connection.begin()
                try:
                    schema = 'minion_cursor_' + uuid4().hex
                    connection.exec_driver_sql('CREATE SCHEMA ' + schema)
                    connection.exec_driver_sql('SET LOCAL search_path TO ' + schema)
                    Base.metadata.create_all(connection, checkfirst=False)
                    with sessionmaker(bind=connection, join_transaction_mode='create_savepoint')() as db:
                        job = seed(db)
                        add(db, 'ready')
                        add(db, 'scanning')
                        add(db, 'invalid-revision')
                        db.add_all([
                            Job(id='existing', kind='draft_recheck', status='queued', result={
                                'account_id':'sample','check_only':True,
                                'draft_ids':['finished','ready'],'cursor':1}),
                            Job(id='scan', kind='draft_recheck', status='running', result={
                                'account_id':'sample','technical_scan':True,
                                'current_draft_id':'scanning','target_revision':0}),
                        ])
                        db.flush()
                        self.assertEqual(retry_enqueue(db, db.get(Draft,'ready'), db.get(Review,'ready'),
                            manual=True).id, 'existing')
                        db.flush()
                        self.assertTrue(db.get(Job,'existing').result['manual_check'])
                        db.add_all([
                            Job(id='broken', kind='draft_recheck', status='queued', result={
                                'account_id':'sample','check_only':True,
                                'draft_ids':'invalid shape','cursor':'broken'}),
                            Job(id='bad-revision', kind='draft_recheck', status='queued', result={
                                'account_id':'sample','check_only':True,
                                'retry_draft_id':'invalid-revision','target_revision':{'invalid':0}}),
                        ])
                        db.flush()
                        self.assertIsNone(candidate(db, job, time.time()))
                        add(db, 'unclaimed')
                        self.assertEqual(candidate(db, job, time.time()), 'unclaimed')
                finally:
                    transaction.rollback()
        finally:
            engine.dispose()

    def test_current_handoff_cohorts_use_bounded_fair_turn_on_postgres(self):
        import time
        from test_handoff_fairness import handoff, bulk_handoffs
        from test_recent_missing_proof_minion import seed
        from app.review_minions import candidate
        engine = self.engine()
        try:
            with engine.connect() as connection:
                transaction = connection.begin()
                try:
                    schema = 'handoff_fair_' + uuid4().hex
                    connection.exec_driver_sql('CREATE SCHEMA ' + schema)
                    connection.exec_driver_sql('SET LOCAL search_path TO ' + schema)
                    Base.metadata.create_all(connection, checkfirst=False)
                    with sessionmaker(bind=connection, join_transaction_mode='create_savepoint')() as db:
                        job=seed(db)
                        bulk_handoffs(db, count=512, targeted=256)
                        handoff(db,'baseline',created_days=7,audit_days=1)
                        handoff(db,'old-low',rating=2,text='Synthetic complaint',audit_days=30)
                        handoff(db,'old-text',rating=5,text='',sections={'comment':'Synthetic detail'},audit_days=31)
                        handoff(db,'older-manual',rating=2,text='Synthetic complaint',audit_days=40,manual=True)
                        handoff(db,'older-unknown',rating=2,text='Synthetic complaint',audit_days=40,
                            audit_fields={'verification_progress':{}})
                        self.assertEqual(candidate(db,job,time.time()),'old-low')
                        job.result={**job.result,'handoff_fair_turn':3};db.flush()
                        self.assertEqual(candidate(db,job,time.time()),'old-text')
                        job.result={**job.result,'handoff_fair_turn':6};db.flush()
                        self.assertEqual(candidate(db,job,time.time()),'old-text')
                        self.assertEqual(db.get(Job,'synthetic-check-bulk-000511').status,'queued')
                finally:
                    transaction.rollback()
        finally:
            engine.dispose()

    def test_native_postgres_handoff_scale_and_actual_plans(self):
        # Disposable CI database only. A conservative statement timeout is an
        # infrastructure guard, not a fragile latency performance assertion.
        from handoff_scale_pg import assert_native_scale
        url = make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database,'wb_workbench_tests')
        self.assertEqual(url.host,'127.0.0.1')
        self.assertEqual(url.username,'test_runner')
        self.assertTrue(url.drivername.startswith('postgresql'))
        engine = self.engine()
        try:
            with engine.connect() as connection:
                transaction = connection.begin()
                try:
                    schema = 'handoff_scale_' + uuid4().hex
                    connection.exec_driver_sql('CREATE SCHEMA ' + schema)
                    connection.exec_driver_sql('SET LOCAL search_path TO ' + schema)
                    connection.exec_driver_sql("SET LOCAL statement_timeout = '180s'")
                    Base.metadata.create_all(connection, checkfirst=False)
                    with sessionmaker(bind=connection, join_transaction_mode='create_savepoint')() as db:
                        assert_native_scale(self,db)
                finally:
                    transaction.rollback()
        finally:
            engine.dispose()

    def test_only_retryable_or_new_pending_drafts_enter_automatic_checker(self):
        engine=self.engine();prefix='failure-'+uuid4().hex
        try:
            with sessionmaker(engine)() as db:
                db.add(Product(id=prefix,name='Test'));db.flush()
                for suffix,rules in [
                    ('retry',{'checked':False,'passed':False,'technical_error':True,'retryable':True}),
                    ('legacy',{'checked':False,'passed':False,'technical_error':True}),
                    ('pending',{'checked':False,'passed':False}),
                    ('blocked',{'checked':False,'passed':False,'technical_error':False,'retryable':False,'status':'blocked'}),
                    ('passed',{'checked':True,'passed':True})]:
                    rid=prefix+suffix
                    db.add(Review(id=rid,wb_review_id=rid,product_id=prefix,rating=5,text='Test',risk='NORMAL',manual=False));db.flush()
                    db.add(Draft(id=rid,review_id=rid,text='Saved text',original='Saved text',revision=9,
                        quality={'passed':rules['passed'],'owner_rules':rules}))
                db.flush()
                rows=set(db.scalars(select(Draft.id).join(Review).where(Draft.id.startswith(prefix),automatic_check_condition())))
                self.assertEqual(rows,{prefix+'retry',prefix+'legacy',prefix+'pending'})
                self.assertEqual(db.get(Draft,prefix+'blocked').text,'Saved text')
                db.rollback()
        finally:engine.dispose()

    def test_old_imports_share_the_oldest_served_band_with_checks_and_publications(self):
        engine=self.engine();prefix='sync-fair-'+uuid4().hex
        current=datetime.now(timezone.utc);old=(current-timedelta(days=5)).isoformat()
        try:
            with sessionmaker(engine)() as db:
                for kind in ('products','reviews','questions'):
                    db.add(Job(id=prefix+kind,kind=kind,priority=200,created_at=old,
                        result={'last_served_at':old,'checkpoint':{'processed':51100}}))
                recent=(current-timedelta(minutes=6)).isoformat()
                for suffix,kind,flags in [('check','draft_recheck',{'technical_scan':True,'policy_scan':True}),
                    ('send','scheduled_publication',{}),('reconcile','publication_reconcile',{})]:
                    db.add(Job(id=prefix+suffix,kind=kind,priority=45,created_at=recent,
                        result={'last_served_at':recent,**flags}))
                db.flush();served=[]
                for _ in range(3):
                    job=db.scalar(select(Job).where(Job.id.startswith(prefix)).order_by(*queue_ordering()).limit(1))
                    served.append(job.kind)
                    job.result={**job.result,'last_served_at':current.isoformat()};db.flush()
                    self.assertEqual(job.result['checkpoint'],{'processed':51100})
                self.assertEqual(set(served),{'products','reviews','questions'})
                db.rollback()
        finally:engine.dispose()


    def test_complaint_reserve_only_changes_order_while_ready_and_overdue(self):
        engine = self.engine()
        prefix = 'complaint-fair-' + uuid4().hex
        current = datetime.now(timezone.utc)
        old = (current - timedelta(days=1)).isoformat()
        due = (current - timedelta(minutes=6)).isoformat()
        try:
            with sessionmaker(engine)() as db:
                jobs = [
                    Job(id=prefix+'import', kind='reviews', created_at=old,
                        result={'account_id':prefix, 'checkpoint':{'processed':51100}}),
                    Job(id=prefix+'send', kind='publication_reconcile', created_at=due,
                        result={'account_id':prefix}),
                    Job(id=prefix+'complaint', kind='review_complaint_scan', created_at=due,
                        result={'account_id':prefix}),
                ]
                db.add_all(jobs)
                db.flush()
                def pick():
                    return next_job(db, account_ids=[prefix]).id
                complaint = jobs[2]
                # No reserved turn while backoff is active.
                complaint.result = {**complaint.result, 'retry_at':current.timestamp()+600}
                db.flush()
                self.assertEqual(pick(), jobs[0].id)
                # Due complaints follow confirmed sends, but precede old imports.
                complaint.result = {**complaint.result, 'retry_at':0}
                db.flush()
                self.assertEqual(pick(), jobs[1].id)
                jobs[1].status = 'completed'
                db.flush()
                self.assertEqual(pick(), complaint.id)
                # The same durable job returns to ordinary rotation after a page.
                complaint.result = {**complaint.result, 'last_served_at':current.isoformat()}
                db.flush()
                self.assertEqual(pick(), jobs[0].id)
                self.assertEqual(jobs[0].result['checkpoint'], {'processed':51100})
                db.rollback()
        finally:
            engine.dispose()


    def test_waiting_review_minions_share_handoff_band(self):
        engine = self.engine()
        try:
            with sessionmaker(engine)() as db:
                assert_review_minion_rotation(self, db)
                db.rollback()
        finally:
            engine.dispose()


    def test_fresh_reviews_share_the_handoff_band_without_promoting_history(self):
        engine = self.engine()
        try:
            with sessionmaker(engine)() as db:
                assert_fresh_review_generation_rotation(self, db)
                db.rollback()
        finally:
            engine.dispose()

    def test_large_targeted_backlog_yields_to_overdue_peers(self):
        engine = self.engine()
        try:
            with sessionmaker(engine)() as db:
                assert_targeted_rotation(self, db)
                db.rollback()
        finally:
            engine.dispose()

    def test_recent_current_review_uses_existing_target_turn(self):
        from test_recent_targeted_queue import populate
        engine = self.engine()
        try:
            with sessionmaker(engine)() as db:
                current,store,old,recent,target=populate(db, prefix='receipt-fair-'+uuid4().hex, count=512)
                target('invalid-revision', receipt_days=0, job_minutes=12,
                       state={'target_revision': 'broken'})
                target('invalid-cursor', receipt_days=0, job_minutes=12,
                       state={'cursor': {'invalid': 0}})
                db.flush()
                winner=next_job(db,account_ids=[store])
                self.assertEqual(winner.id,recent[0].id)
                winner.status='completed'
                winner.result={**winner.result,'last_served_at':current.isoformat()}
                recent[1].is_answered=True
                recent[1].status='published'
                recent[2].revision=6
                new=target('text-section',text='',sections={'comment':'Synthetic text'},
                           created_days=0,job_minutes=12)
                db.flush()
                self.assertEqual(next_job(db,account_ids=[store]).id,old[-1].id)
                winner.result={**winner.result,'last_served_at':(current-timedelta(minutes=2)).isoformat()}
                db.flush()
                self.assertEqual(next_job(db,account_ids=[store]).id,new[0].id)
                db.rollback()
        finally:
            engine.dispose()

    def test_saturated_fresh_text_proof_lane_postgres(self):
        from test_fresh_text_proof_lane import assert_saturated_fresh_proof
        engine = self.engine()
        try:
            with engine.connect() as connection:
                transaction = connection.begin()
                try:
                    schema = 'fresh_proof_' + uuid4().hex
                    connection.exec_driver_sql('CREATE SCHEMA ' + schema)
                    connection.exec_driver_sql('SET LOCAL search_path TO ' + schema)
                    connection.exec_driver_sql("SET LOCAL statement_timeout = '180s'")
                    Base.metadata.create_all(connection, checkfirst=False)
                    with sessionmaker(bind=connection, join_transaction_mode='create_savepoint')() as db:
                        assert_saturated_fresh_proof(db, count=7006)
                finally:
                    transaction.rollback()
        finally:
            engine.dispose()

    def test_dense_completion_and_progress_guards_postgres(self):
        from test_fresh_text_proof_lane import (assert_dense_fresh_completion, assert_progress_preference_guards,
            assert_service_time_rollover)
        engine=self.engine()
        try:
            for run in (assert_dense_fresh_completion,assert_progress_preference_guards,assert_service_time_rollover):
                with engine.connect() as connection:
                    transaction=connection.begin()
                    try:
                        schema='completion_'+uuid4().hex
                        connection.exec_driver_sql('CREATE SCHEMA '+schema)
                        connection.exec_driver_sql('SET LOCAL search_path TO '+schema)
                        connection.exec_driver_sql("SET LOCAL statement_timeout = '180s'")
                        Base.metadata.create_all(connection,checkfirst=False)
                        with sessionmaker(bind=connection,join_transaction_mode='create_savepoint')() as db:
                            if run is assert_dense_fresh_completion:
                                run(db,unrelated=174000)
                            else:
                                run(db)
                    finally:
                        transaction.rollback()
        finally:
            engine.dispose()

    def test_reserved_completion_rechecks_after_concurrent_precheck_postgres(self):
        """Two committed sessions; no stale promotion or fresh-turn bypass."""
        import time
        from unittest.mock import patch
        from sqlalchemy import func
        from app import queue_policy
        from app.db import GenerationClaim
        from test_recent_targeted_queue import populate
        from test_fresh_text_proof_lane import pending,saturated
        # A real commit is required for the second session to see the writer.
        # Do not let those committed jobs leak into public.jobs: queue ordering
        # deliberately consults global handoff/direct/cooldown markers.
        admin=self.engine();schema='race_completion_'+uuid4().hex;engine=None
        try:
            with admin.begin() as connection:
                connection.exec_driver_sql('CREATE SCHEMA '+schema)
            engine=create_engine(admin.url,connect_args={'options':'-csearch_path='+schema})
            Base.metadata.create_all(engine,checkfirst=False)
            factory=sessionmaker(engine)
            with factory() as setup:
                current,store,_,(job,review,draft),target=populate(setup,prefix='race-completion-'+uuid4().hex,count=0)
                gen,minion=saturated(setup,current,store);pending(draft)
                job_id,review_id,draft_id,minion_id=job.id,review.id,draft.id,minion.id
                setup.commit()
            due_at=time.time()
            statement=select(Job).where(Job.status=='queued',Job.cancel_requested==False,
                func.coalesce(Job.result['retry_at'].as_float(),0)<=due_at,
                Job.result['account_id'].as_string()==store)
            for change in ('revision','claim','backoff','direct','cooldown'):
                with factory() as selector,factory() as writer:
                    baseline=selector.get(Job,minion_id);original=selector.scalar;fired=[]
                    def after_precheck(query,*args,**kwargs):
                        value=original(query,*args,**kwargs)
                        if value==job_id and not fired:
                            fired.append(change)
                            j=writer.get(Job,job_id)
                            if change=='revision':writer.get(Draft,draft_id).revision+=1
                            elif change=='claim':writer.add(GenerationClaim(review_id=review_id,token='synthetic-race',expires_at=due_at+90))
                            elif change=='backoff':j.result={**j.result,'retry_at':due_at+90}
                            elif change=='direct':writer.add(Job(id=store+'direct',kind='single_draft',result={'account_id':'foreign'}))
                            elif change=='cooldown':j.result={**j.result,'last_served_at':current.isoformat()}
                            writer.commit()
                        return value
                    with patch.object(selector,'scalar',side_effect=after_precheck):
                        self.assertIsNone(queue_policy.reserve_fresh_text_check(selector,statement,baseline,current,due_at,[store]),change)
                    self.assertEqual(fired,[change]);selector.rollback()
                    j=writer.get(Job,job_id)
                    if change=='revision':writer.get(Draft,draft_id).revision-=1
                    elif change=='claim':writer.delete(writer.get(GenerationClaim,review_id))
                    elif change=='backoff':j.result={**j.result,'retry_at':0}
                    elif change=='direct':writer.delete(writer.get(Job,store+'direct'))
                    elif change=='cooldown':j.result={k:v for k,v in j.result.items() if k!='last_served_at'}
                    writer.commit()
                    self.assertEqual(queue_policy.reserve_fresh_text_check(selector,statement,baseline,current,due_at,[store]).id,job_id)
                    self.assertEqual(selector.get(Job,job_id).attempts,0)
                    selector.rollback()
            # Negative precheck may miss concurrent arrival; no stale result
            # is promoted. The next invocation sees the now-due exact job.
            with factory() as selector,factory() as writer:
                j=writer.get(Job,job_id);j.result={**j.result,'retry_at':due_at+90};writer.commit()
                baseline=selector.get(Job,minion_id);original=selector.scalar;calls=[]
                def after_negative(query,*args,**kwargs):
                    value=original(query,*args,**kwargs);calls.append(value)
                    if len(calls)==3:
                        j=writer.get(Job,job_id);j.result={**j.result,'retry_at':0};writer.commit()
                    return value
                with patch.object(selector,'scalar',side_effect=after_negative):
                    self.assertIsNone(queue_policy.reserve_fresh_text_check(selector,statement,baseline,current,due_at,[store]))
                self.assertEqual(calls,[None,None,None])
                self.assertEqual(queue_policy.reserve_fresh_text_check(selector,statement,baseline,current,due_at,[store]).id,job_id)
        finally:
            if engine is not None:
                engine.dispose()
            try:
                with admin.begin() as connection:
                    connection.exec_driver_sql('DROP SCHEMA IF EXISTS '+schema+' CASCADE')
            finally:
                admin.dispose()

    def test_retirement_keeps_current_checks_and_explicit_requests(self):
        engine = self.engine()
        try:
            with sessionmaker(engine)() as db:
                assert_targeted_retirement(self, db)
                db.rollback()
        finally:
            engine.dispose()

    def test_compact_queue_summary_with_large_backlog(self):
        engine = self.engine()
        try:
            with sessionmaker(engine)() as db:
                assert_compact_queue(self, db)
                db.rollback()
        finally:
            engine.dispose()


def assert_review_minion_rotation(test, db):
    prefix = 'minion-fair-' + uuid4().hex
    current = datetime.now(timezone.utc)
    def stamp(**delta):
        return (current - timedelta(**delta)).isoformat()

    def add(name, kind='review_minion', age=0, flags=None, **fields):
        account = prefix + name
        job = Job(id=account, kind=kind, priority=220, created_at=stamp(days=2),
            result={'account_id': account, 'last_served_at': stamp(minutes=age),
                    **(flags or {})}, **fields)
        db.add(job)
        return job

    wb = add('wb', flags={'handoff_at': stamp(days=1), 'retry_at': 0,
                          'recent_negative_streak': 2})
    ozon = add('ozon', age=17*60, flags={'retry_at': current.timestamp()-60})
    yandex = add('yandex', age=20*60, flags={'retry_at': current.timestamp()-60})
    delayed = add('delayed', age=30*60, flags={'retry_at': current.timestamp()+3600})
    canceled = add('canceled', age=30*60, cancel_requested=True)
    running = add('running', age=30*60, status='running')
    delivery = add('delivery', kind='scheduled_publication',
                   flags={'has_priority_reviews': True})
    reconcile = add('reconcile', kind='publication_reconcile', age=10)
    db.flush()
    accounts = [job.id for job in (wb, ozon, yandex, delayed, canceled, running, delivery, reconcile)]
    def pick():
        return next_job(db, account_ids=accounts).id

    # Approved delivery/reconciliation keep their higher bands.
    test.assertEqual(pick(), reconcile.id)
    reconcile.status = 'completed'
    db.flush()
    test.assertEqual(pick(), delivery.id)
    delivery.status = 'completed'
    db.flush()

    # Real-world shape: WB has a durable handoff, the other stores are due
    # and have waited many hours. Delayed/cancelled/running jobs remain excluded.
    for peer in (yandex, ozon):
        test.assertEqual(pick(), peer.id)
        peer.result = {**peer.result, 'last_served_at': current.isoformat()}
        db.flush()
    test.assertEqual(pick(), wb.id)
    test.assertEqual(wb.result['recent_negative_streak'], 2)
    test.assertEqual(wb.result['handoff_at'], stamp(days=1))

    # The same fairness applies when the expedite marker is a continuation.
    wb.result = {**wb.result, 'handoff_at': None, 'continuation_pending': True}
    ozon.result = {**ozon.result, 'last_served_at': stamp(minutes=6)}
    db.flush()
    test.assertEqual(pick(), ozon.id)
    ozon.result = {**ozon.result, 'last_served_at': stamp(minutes=4)}
    db.flush()
    test.assertEqual(pick(), wb.id)

    # A direct user request already waiting beyond its existing threshold
    # retains its protection even while a minion handoff is pending.
    direct = add('direct', kind='single_draft', age=2)
    accounts.append(direct.id)
    db.flush()
    test.assertEqual(pick(), direct.id)
    direct.status = 'completed'
    db.flush()

    # Without a due handoff, preserve the normal fresh-generation preference.
    wb.result = {**wb.result, 'continuation_pending': False}
    ozon.result = {**ozon.result, 'last_served_at': stamp(minutes=20)}
    fresh = add('fresh', kind='drafts', age=2, flags={'fresh_reviews': True})
    accounts.append(fresh.id)
    db.flush()
    test.assertEqual(pick(), fresh.id)


class QueueMinionFairnessSQLite(unittest.TestCase):
    def test_waiting_review_minions_share_handoff_band(self):
        engine = create_engine('sqlite://')
        try:
            Job.__table__.create(engine)
            with sessionmaker(engine)() as db:
                assert_review_minion_rotation(self, db)
                db.rollback()
        finally:
            engine.dispose()


    def test_fresh_reviews_share_the_handoff_band_without_promoting_history(self):
        engine = create_engine('sqlite://')
        try:
            Job.__table__.create(engine)
            with sessionmaker(engine)() as db:
                assert_fresh_review_generation_rotation(self, db)
                db.rollback()
        finally:
            engine.dispose()


def assert_fresh_review_generation_rotation(test, db):
    prefix = 'fresh-fair-' + uuid4().hex
    current = datetime.now(timezone.utc)

    def stamp(minutes):
        return (current - timedelta(minutes=minutes)).isoformat()

    accounts = []

    def add(name, kind, age, flags=None, unserved=False, **fields):
        account = prefix + name
        state = {'account_id': account, 'checkpoint': {'processed': 25}, **(flags or {})}
        if not unserved:
            state['last_served_at'] = stamp(age)
        job = Job(id=account, kind=kind, priority=220, created_at=stamp(age+10),
                  result=state, **fields)
        accounts.append(account)
        db.add(job)
        return job

    handoff = add('handoff', 'review_minion', 1, {'handoff_at': stamp(60)})
    peer = add('peer', 'review_minion', 6)
    fresh_flags = {'fresh_reviews': True, 'scheduled': True, 'retry_at': 0}
    never_served = add('new', 'drafts', 1440, fresh_flags, unserved=True)
    wb = add('wb', 'drafts', 1250, fresh_flags)
    ozon = add('ozon', 'drafts', 1240, fresh_flags)
    recent = add('recent', 'drafts', 4, fresh_flags)
    # Older archive work must not enter the expedited review band.
    archive = add('archive', 'drafts', 4000, {'fresh_reviews': False})
    recheck = add('recheck', 'draft_recheck', 5000, {'policy_scan': True})
    delayed = add('delayed', 'drafts', 3000,
                  {**fresh_flags, 'retry_at': current.timestamp()+3600})
    canceled = add('canceled', 'drafts', 3000, fresh_flags, cancel_requested=True)
    running = add('running', 'drafts', 3000, fresh_flags, status='running')
    delivery = add('delivery', 'scheduled_publication', 0, {'has_priority_reviews': True})
    reconcile = add('reconcile', 'publication_reconcile', 2)
    db.flush()

    def pick():
        return next_job(db, account_ids=accounts).id

    test.assertEqual(pick(), reconcile.id)
    reconcile.status = 'completed'
    db.flush()
    test.assertEqual(pick(), delivery.id)
    delivery.status = 'completed'
    db.flush()

    # Each ready, long-waiting fresh batch wins exactly one cooperative
    # turn before its refreshed last-served time restores normal priority.
    for job in (never_served, wb, ozon, peer):
        test.assertEqual(pick(), job.id)
        test.assertEqual(job.result['checkpoint'], {'processed': 25})
        job.result = {**job.result, 'last_served_at': current.isoformat()}
        db.flush()
    test.assertEqual(pick(), handoff.id)
    test.assertEqual(handoff.result['handoff_at'], stamp(60))
    test.assertEqual(recent.result['last_served_at'], stamp(4))

    # A user-requested draft keeps its existing aged priority over both lanes.
    direct = add('direct', 'single_draft', 2)
    wb.result = {**wb.result, 'last_served_at': stamp(60)}
    db.flush()
    test.assertEqual(pick(), direct.id)
    direct.status = 'completed'
    db.flush()
    test.assertEqual(pick(), wb.id)

    # A handoff in backoff is not an expedited waiter. Normal fresh and
    # archive ordering applies; no delayed, canceled or running job is taken.
    wb.result = {**wb.result, 'last_served_at': current.isoformat()}
    handoff.result = {**handoff.result, 'retry_at': current.timestamp()+3600}
    # Remove completed slices from this final scenario so the only fresh
    # due job is the recent batch, ahead of the historical backlog.
    for job in (never_served, wb, ozon, peer):
        job.status = 'completed'
    db.flush()
    test.assertEqual(pick(), recent.id)
    test.assertEqual(archive.result['checkpoint'], {'processed': 25})
    test.assertEqual(recheck.result['checkpoint'], {'processed': 25})


def assert_targeted_rotation(test, db):
    prefix = 'targeted-fair-' + uuid4().hex
    current = datetime.now(timezone.utc)
    def stamp(minutes):
        return (current - timedelta(minutes=minutes)).isoformat()

    def add(name, kind, minutes, flags=None, **fields):
        row = Job(id=prefix+name, kind=kind, created_at=stamp(minutes),
                  result={'account_id':prefix, **(flags or {})}, **fields)
        db.add(row)
        return row

    def target(name, minutes, **flags):
        return add(name, 'draft_recheck', minutes, {
            'target_revision': 5, 'retry_draft_id':prefix+'draft-'+name,
            'check_only':True, 'draft_ids':[prefix+'draft-'+name],
            **flags})

    targets = [target('old-%04d' % i, 1000-i) for i in range(128)]
    imports = [add('reviews', 'reviews', 40, {'checkpoint':{'processed':100}}),
               add('questions', 'questions', 30)]
    minion = add('minion', 'review_minion', 20)
    send = add('reconcile', 'publication_reconcile', 10)
    db.flush()
    pick = lambda: next_job(db, account_ids=[prefix]).id
    original = dict(targets[0].result)
    test.assertEqual(pick(), targets[0].id)
    targets[0].status = 'completed'
    targets[0].result = {**original, 'last_served_at': current.isoformat()}
    db.flush()

    # Each overdue peer receives a turn while a recent targeted check exists.
    # Ordinary jobs retain their existing priority order.
    peers = {j.id:j for j in [*imports,minion,send]}
    for _ in range(len(peers)):
        winner = pick()
        test.assertIn(winner, peers)
        row = peers.pop(winner)
        row.result = {**row.result, 'last_served_at':current.isoformat()}
        db.flush()
    # With no overdue peers, don't idle or delay remaining targeted work.
    test.assertEqual(pick(), targets[1].id)
    test.assertEqual(imports[0].result['checkpoint'], {'processed':100})
    test.assertEqual(targets[0].result['draft_ids'], original['draft_ids'])
    test.assertEqual(targets[1].result['target_revision'], 5)

    # A new overdue peer cannot suspend the archive indefinitely: after
    # the time window expires, the old target receives another normal turn.
    imports[0].result = {**imports[0].result,'last_served_at':stamp(20)}
    targets[0].result = {**original, 'last_served_at':stamp(2)}
    db.flush()
    test.assertEqual(pick(), targets[1].id)

    # Backoff or cancellation of the peer cannot suppress the targeted lane.
    targets[0].result = {**original,'last_served_at':current.isoformat()}
    imports[0].result = {**imports[0].result,'retry_at':current.timestamp()+3600}
    db.flush()
    test.assertEqual(pick(), targets[1].id)
    imports[0].result = {**imports[0].result,'retry_at':0}
    imports[0].cancel_requested = True
    db.flush()
    test.assertEqual(pick(), targets[1].id)

    # Manual requests, confirmed repairs and streaming scans are not ordinary
    # targeted checks even when they happen to have a target revision.
    exceptional = [target('manual', 2000, manual_check=True),
                   target('repair', 2000, repair_revision=5),
                   target('scan', 2000, policy_scan=True),
                   target('regenerate', 2000, policy_regeneration=True),
                   target('positive', 2000, positive_recheck=True),
                   target('context', 2000, context_guidance_repair=True)]
    db.flush()
    eligible = set(db.scalars(select(Job.id).where(Job.id.startswith(prefix),
                                                   targeted_background(Job))))
    test.assertEqual(eligible, {j.id for j in targets})
    test.assertTrue(all(j.status == 'queued' for j in exceptional))
    # The existing expedited positive-check band is intentionally unchanged.
    for row in exceptional[1:]:
        row.status = 'completed'
    db.flush()
    test.assertEqual(pick(), exceptional[0].id)


class TargetedQueueFairnessSQLite(unittest.TestCase):
    def test_large_targeted_backlog_yields_to_overdue_peers(self):
        engine = create_engine('sqlite://')
        try:
            # Targeted dispatch now inspects the exact target relation. This
            # synthetic orphan-only lane fixture also needs those empty tables.
            Base.metadata.create_all(engine)
            with sessionmaker(engine)() as db:
                assert_targeted_rotation(self, db)
                db.rollback()
        finally:
            engine.dispose()


def retirement_fixture(db, prefix):
    db.add(Product(id=prefix, name='Synthetic item'))
    db.flush()
    quality = {'passed': False, 'owner_rules':{'checked':False,'passed':False,
        'status':'pending','continuation':True,'group_progress':{'completed':[0]}}}
    approved = {'passed':True,'owner_rules':{'checked':True,'passed':True}}
    rows = {}

    def add(name, *, revision=5, answered=False, status='draft_ready',
            q=None, target=5, flags=None, job_fields=None, foreign=False):
        rid = prefix+name
        review = Review(id=rid, wb_review_id=rid, product_id=prefix, rating=5,
            text='Synthetic feedback', wb_account_id=prefix, is_answered=answered,
            status=status)
        db.add(review)
        db.flush()
        draft = Draft(id=rid, review_id=rid, text='Saved response',
            original='Original response', revision=revision, quality=q or quality,
            edits=[{'by':'owner','old':'Original response','new':'Saved response'}])
        db.add(draft)
        db.flush()
        job = Job(id=rid,kind='draft_recheck',result={'account_id':prefix if not foreign else prefix+'other',
            'target_revision':target,'retry_draft_id':rid,'draft_ids':[rid],
            'check_only':True,'retry_at':123,'check_retries':2,**(flags or {})},
            **(job_fields or {}))
        db.add(job)
        rows[name] = (job,draft,review)

    add('published', answered=True,status='published')
    add('stale',revision=6,q=approved)
    add('current')
    add('stale-pending',revision=6)
    add('publishing',answered=True,status='publishing')
    add('manual',answered=True,status='published',flags={'manual_check':True})
    add('requested',answered=True,status='published',flags={'requested_by':'operator'})
    add('repair',answered=True,status='published',flags={'repair_revision':5})
    add('repair-proof',answered=True,status='published',q={**quality,'confirmed_repair':{'status':'pending'}})
    add('scan',answered=True,status='published',flags={'policy_scan':True})
    add('foreign',answered=True,status='published',foreign=True)
    add('running',answered=True,status='published',job_fields={'status':'running'})
    add('cancelled',answered=True,status='published',job_fields={'cancel_requested':True})
    add('future',revision=4,q=approved)
    add('multi',answered=True,status='published',flags={'draft_ids':[prefix+'multi',prefix+'current']})
    add('question',answered=False,revision=6,q=approved,status='pending_confirmation')
    db.flush()
    rows['question'][2].marketplace='wb_question'
    db.flush()
    return rows


def assert_targeted_retirement(test, db):
    from app.recheck_retirement import retire_obsolete
    import copy
    prefix='retire-'+uuid4().hex
    rows=retirement_fixture(db,prefix)
    saved={name:copy.deepcopy((draft.text,draft.revision,draft.edits,draft.quality,
            review.status,review.is_answered,job.result)) for name,(job,draft,review) in rows.items()}
    # Bounded batches are idempotent and preserve the original job records.
    test.assertEqual(retire_obsolete(db,limit=1,account_id=prefix),1)
    db.flush()
    test.assertEqual(retire_obsolete(db,account_id=prefix),1)
    db.flush()
    test.assertEqual(retire_obsolete(db,account_id=prefix),0)
    for name,(job,draft,review) in rows.items():
        old=saved[name]
        test.assertEqual((draft.text,draft.revision,draft.edits,draft.quality,
                          review.status,review.is_answered),old[:6])
        if name in ('published','stale'):
            test.assertEqual(job.status,'cancelled')
            test.assertTrue(job.cancel_requested)
            test.assertEqual(job.result['retirement_reason'],
                'already_published' if name=='published' else 'obsolete_revision')
            test.assertEqual({key:job.result[key] for key in old[6]},old[6])
        else:
            test.assertEqual(job.result,old[6])
            test.assertEqual(job.status,'running' if name=='running' else 'queued')


class TargetedRetirementSQLite(unittest.TestCase):
    def test_retirement_keeps_current_checks_and_explicit_requests(self):
        engine=create_engine('sqlite://')
        try:
            Base.metadata.create_all(engine)
            with sessionmaker(engine)() as db:
                assert_targeted_retirement(self,db)
                db.rollback()
        finally:
            engine.dispose()


def assert_compact_queue(test, db):
    from app.queue_summary import queue_summary, sample_query, SAMPLE_LIMIT
    prefix = 'compact-' + uuid4().hex
    current = datetime.now(timezone.utc)
    old = (current - timedelta(hours=2)).isoformat()
    recent = (current - timedelta(minutes=5)).isoformat()
    future = current.timestamp() + 600
    def add(name, kind='draft_recheck', store=prefix, status='queued', flags=None, **kw):
        db.add(Job(id=prefix+name,kind=kind,status=status,created_at=old,
            result={'account_id':store,'last_served_at':old,**(flags or {})},**kw))
    for i in range(256):
        add(str(i),flags={'target_revision':1,'retry_draft_id':str(i),
                          'last_progress_at':recent if i == 255 else old})
    add('retry',flags={'retry_at':future})
    add('idle',flags={'retry_at':future,'wait_reason':'idle'})
    add('run',kind='reviews',status='running')
    add('publication',kind='scheduled_publication')
    add('regen',flags={'policy_regeneration':True})
    add('cancelled',cancel_requested=True)
    add('completed',status='completed')
    add('other',store=prefix+'other')
    db.flush()
    query=select(Job).where(Job.status.in_(('queued','running')),Job.cancel_requested==False,
                            Job.result['account_id'].as_string()==prefix)
    snapshot=queue_summary(db,query,current.timestamp())
    test.assertEqual(snapshot['tasks_total'],261)
    test.assertEqual(snapshot['running_jobs'],1)
    test.assertEqual(snapshot['queued_jobs'],260)
    test.assertEqual(snapshot['retry_jobs'],1)
    test.assertEqual(len(snapshot['queue_groups']),1)
    group=snapshot['queue_groups'][0]
    test.assertEqual(group['store_id'],prefix)
    test.assertEqual(group['last_progress_at'],recent)
    test.assertEqual(group['stages']['verification'],
        {'running':0,'queued':256,'retry':1,'retry_at':future,'waiting_since':old})
    test.assertEqual(group['stages']['sync']['running'],1)
    test.assertEqual(group['stages']['publication']['queued'],1)
    test.assertEqual(group['stages']['generation']['queued'],1)
    sample=list(db.scalars(sample_query(query,current.timestamp())))
    test.assertEqual(len(sample),SAMPLE_LIMIT)
    test.assertEqual(sample[0].id,prefix+'run')
    test.assertTrue(all(j.result['account_id']==prefix and not j.cancel_requested for j in sample))
    test.assertEqual(queue_summary(db,query.where(Job.id==prefix+'missing'),current.timestamp()),
        {'tasks_total':0,'running_jobs':0,'queued_jobs':0,'retry_jobs':0,'queue_groups':[]})


class CompactQueueSQLite(unittest.TestCase):
    def test_compact_queue_summary_with_large_backlog(self):
        engine=create_engine('sqlite://')
        try:
            Job.__table__.create(engine)
            with sessionmaker(engine)() as db:
                assert_compact_queue(self,db)
                db.rollback()
        finally:
            engine.dispose()


def assert_event_worker_scope(test, factory):
    import asyncio
    from app.automation_schedule import REVIEW_RETRY_OWNER, enqueue_review_generation, normalize_schedule
    from app.batch_processing import run_draft_batch
    from app.db import Account, GenerationClaim, GenerationOutcome, Publication, StoreProfile, set_setting
    current = datetime.now(timezone.utc)
    fresh = current.isoformat()
    old = (current-timedelta(days=30)).isoformat()
    sid = 'event-pg-' + uuid4().hex
    with factory() as db:
        db.add_all([StoreProfile(id=sid,provider='wb',name='Synthetic'),
                    Account(id=sid,encrypted_token='unused'),Product(id=sid,name='Synthetic')])
        db.flush()
        for rid, created, received, rating, status in (
            ('history',old,old,2,'unanswered'), ('fresh',fresh,fresh,3,'unanswered'),
            ('late',old,fresh,2,'unanswered'), ('retry',fresh,fresh,1,'unanswered'),
            ('claimed',fresh,fresh,1,'unanswered'), ('reserved',old,old,1,'unanswered'),
            ('moderation',old,old,1,'answer_pending')):
            db.add(Review(id=rid, wb_review_id=rid, product_id=sid, wb_account_id=sid,
                marketplace='wb', rating=rating, text='Синтетическое замечание',
                created_at=created, received_at=received, status=status))
        db.flush()
        db.add_all([GenerationOutcome(job_id=REVIEW_RETRY_OWNER,review_id='retry',
            category='review_retry',created_at=fresh),
            GenerationClaim(review_id='claimed',token='test',expires_at=current.timestamp()+600),
            Publication(id='reserved',review_id='reserved',action_id='',status='uncertain')])
        schedule=normalize_schedule({'enabled':True,'drafts_enabled':True,'drafts_all_history':True})
        set_setting(db,'automation_schedule',schedule)
        db.flush()
        test.assertTrue(enqueue_review_generation(db,schedule,db.get(StoreProfile,sid),current.timestamp()))
        db.flush()
        jobs=list(db.scalars(select(Job).where(Job.kind=='drafts')))
        archive,=[j.id for j in jobs if j.result['archive']]
        recent,=[j.id for j in jobs if not j.result['archive']]
        db.commit()

    seen=[]
    async def generate(db,rid,instruction=''):
        seen.append(rid)
        db.add(Draft(id='draft-'+rid,review_id=rid,text='Synthetic answer',original='Synthetic answer'))
        db.commit()
        return {'id':'draft-'+rid}
    async def between():
        pass
    for jid, expected in ((archive,{'history'}),(recent,{'fresh','late'})):
        seen.clear()
        result,_=asyncio.run(run_draft_batch(jid,generate,between,session_factory=factory))
        test.assertEqual(set(seen),expected)
        test.assertEqual(result['processed'],len(expected))
        test.assertEqual(result['remaining'],0)
    with factory() as db:
        test.assertEqual(db.get(Publication,'reserved').status,'uncertain')
        test.assertEqual(len(list(db.scalars(select(Publication)))),1)
        test.assertIsNotNone(db.get(GenerationClaim,'claimed'))
        test.assertIsNotNone(db.get(GenerationOutcome,(REVIEW_RETRY_OWNER,'retry')))


class EventWorkerScopeSQLite(unittest.TestCase):
    def test_event_worker_scope(self):
        engine=create_engine('sqlite://')
        try:
            Base.metadata.create_all(engine)
            assert_event_worker_scope(self,sessionmaker(engine))
        finally:
            engine.dispose()
