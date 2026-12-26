"""Concurrency regression. Only an explicitly named disposable PostgreSQL database is allowed."""
import os
import time
import unittest
from uuid import uuid4
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from app.db import Base, Product, Review, Draft, StoreProfile
from app.services import edit_draft


@unittest.skipUnless(os.environ.get('WB_POSTGRES_TEST')=='1','Dedicated PostgreSQL test database required')
class PostgresDraftConflicts(unittest.TestCase):
    def test_two_simultaneous_edits_cannot_overwrite_the_same_revision(self):
        url=make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database,'wb_workbench_tests','Never use a production database')
        self.assertTrue(url.drivername.startswith('postgresql'))
        engine=create_engine(url,connect_args={'options':'-c statement_timeout=5000 -c lock_timeout=5000'})
        Base.metadata.create_all(engine)
        factory=sessionmaker(bind=engine,expire_on_commit=False)
        prefix='test-'+uuid4().hex
        with factory() as db:
            db.add(StoreProfile(id=prefix,name='Test store',provider='wb'))
            db.add(Product(id=prefix,name='Test product'));db.flush()
            db.add(Review(id=prefix,wb_review_id=prefix,wb_account_id=prefix,product_id=prefix,rating=5,text='',status='unanswered'));db.flush()
            db.add(Draft(id=prefix,review_id=prefix,text='Здравствуйте! Спасибо за Вашу оценку.',original='original',revision=1));db.commit()
        barrier=Barrier(3)
        def update(text):
            with factory() as db:
                barrier.wait(timeout=5)
                try:edit_draft(db,prefix,text,1,learn_preferences=False);return 'saved'
                except ValueError as error:db.rollback();return 'conflict' if 'изменился' in str(error) else str(error)
        with factory() as gate,ThreadPoolExecutor(max_workers=2) as workers:
            # Hold the review row so both edits start before either may finish.
            gate.execute(select(Review).where(Review.id==prefix).with_for_update())
            first=workers.submit(update,'Здравствуйте! Спасибо за высокую оценку товара.')
            second=workers.submit(update,'Здравствуйте! Благодарим за Вашу оценку и выбор товара.')
            barrier.wait(timeout=5);time.sleep(.2);gate.commit()
            self.assertEqual(sorted([first.result(timeout=10),second.result(timeout=10)]),['conflict','saved'])
        with factory() as db:self.assertEqual(db.get(Draft,prefix).revision,2)
        engine.dispose()


    def test_editorial_opt_in_and_mode_off_serialize_with_absent_flag(self):
        """Verify the actual advisory transaction lock, not a SQLite mock."""
        from copy import deepcopy
        from threading import Event
        from unittest.mock import patch
        from sqlalchemy import text,delete
        from app import main,editorial_trial as trial
        from app.db import Setting,setting,set_setting
        url=make_url(os.environ['DATABASE_URL'])
        self.assertEqual(url.database,'wb_workbench_tests','Never use a production database')
        self.assertTrue(url.drivername.startswith('postgresql'))
        engine=create_engine(url,connect_args={'options':'-c statement_timeout=5000 -c lock_timeout=5000'})
        Base.metadata.create_all(engine)
        factory=sessionmaker(bind=engine,expire_on_commit=False)
        keys=('test_mode','editorial_action_cards_enabled','safe_mode')
        with factory() as db:
            prior={key:deepcopy(db.get(Setting,key).value) for key in keys if db.get(Setting,key)}
        try:
            with patch.object(main,'REAL_PUBLISH',True):
                for first in ('enable','off'):
                    with self.subTest(first=first):
                        with factory() as db:
                            db.execute(delete(Setting).where(Setting.key.in_(keys)))
                            set_setting(db,'test_mode',True)
                            db.commit()  # editorial flag intentionally does not exist
                        held=Event();release=Event();second_started=Event()
                        def worker(which,hold=False):
                            with factory() as db:
                                if hold:
                                    self.assertEqual(trial.locked_mode_values(db),(True,False))
                                    held.set()
                                    self.assertTrue(release.wait(5))
                                else:
                                    second_started.set()
                                try:
                                    if which=='enable':
                                        main.editorial_cards_toggle(main.AssistantEnabled(enabled=True),{'role':'owner'},db)
                                    else:
                                        main.modes(main.Modes(safe_mode=False,test_mode=False),{'role':'owner'},db)
                                    return True
                                except ValueError:
                                    db.rollback()
                                    return False
                        with ThreadPoolExecutor(max_workers=2) as workers:
                            a=workers.submit(worker,first,True)
                            try:
                                self.assertTrue(held.wait(5))
                                # Actual server rejects a competing advisory lock,
                                # proving the missing-row case has a transaction gate.
                                with factory() as probe:
                                    self.assertIs(probe.scalar(text('SELECT pg_try_advisory_xact_lock(73124, 2)')),False)
                                    probe.rollback()
                                b=workers.submit(worker,'off' if first=='enable' else 'enable')
                                self.assertTrue(second_started.wait(5))
                                time.sleep(.15)
                                self.assertFalse(b.done(),'Second transaction crossed the mode lock')
                            finally:
                                release.set()
                            self.assertIs(a.result(timeout=10),True)
                            self.assertIs(b.result(timeout=10),first=='enable')
                        with factory() as db:
                            self.assertIs(setting(db,'test_mode',True),False)
                            self.assertIs(setting(db,'editorial_action_cards_enabled',True),False)
                            main.modes(main.Modes(safe_mode=False,test_mode=True),{'role':'owner'},db)
                            self.assertFalse(trial.enabled_for(db))
                            self.assertIs(setting(db,'editorial_action_cards_enabled',True),False)
        finally:
            with factory() as db:
                db.execute(delete(Setting).where(Setting.key.in_(keys)))
                for key,value in prior.items():
                    set_setting(db,key,value)
                db.commit()
            engine.dispose()


if __name__=='__main__':unittest.main()
