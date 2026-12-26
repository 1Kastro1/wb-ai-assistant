"""Isolated native PostgreSQL test of one-row publication and archive disarm transaction.

Synthetic fixture only; explicit CI database whitelist. Never executes deployment.
"""
import copy
import hashlib
import json
import os
import unittest
from urllib.parse import urlsplit
from uuid import uuid4

SQL = r"""BEGIN;
SET LOCAL statement_timeout='5s';
SET LOCAL lock_timeout='3s';
SELECT set_config('wb.disarm_expected_sha', :'oldsha', true);
-- Prevent a concurrent archive insert/update during the zero-job proof.
LOCK TABLE jobs IN SHARE MODE;
DO $guard$
DECLARE prior_raw json; prior jsonb; expected jsonb; post jsonb; test jsonb; row_count integer;
BEGIN
 SELECT value::jsonb INTO STRICT test FROM app_settings WHERE key='test_mode' FOR UPDATE;
 IF test IS DISTINCT FROM 'true'::jsonb THEN RAISE EXCEPTION 'TEST_REQUIRED'; END IF;
 SELECT value::json INTO STRICT prior_raw FROM app_settings WHERE key='automation_schedule' FOR UPDATE;
 prior := prior_raw::jsonb;
 IF encode(sha256(convert_to(prior_raw::text,'UTF8')),'hex') IS DISTINCT FROM current_setting('wb.disarm_expected_sha')
   OR prior->'publication_enabled' IS DISTINCT FROM 'true'::jsonb
   OR prior->'publication_markets' IS DISTINCT FROM '{"wb":true,"ozon":true,"yandex":false}'::jsonb
   OR prior->'drafts_all_history' IS DISTINCT FROM 'true'::jsonb
 THEN RAISE EXCEPTION 'ARMED_PIN_MISMATCH'; END IF;
 IF EXISTS (SELECT 1 FROM jobs WHERE kind='drafts' AND status IN ('queued','running') AND NOT cancel_requested AND COALESCE(NULLIF(result::jsonb->'archive','null'::jsonb),'false'::jsonb) IS DISTINCT FROM 'false'::jsonb) THEN RAISE EXCEPTION 'ACTIVE_ARCHIVE_JOB'; END IF;
 expected := prior || '{"publication_enabled":false,"publication_markets":{"wb":false,"ozon":false,"yandex":false},"drafts_all_history":false}'::jsonb;
 UPDATE app_settings SET value=expected WHERE key='automation_schedule';
 GET DIAGNOSTICS row_count = ROW_COUNT;
 IF row_count <> 1 THEN RAISE EXCEPTION 'ROW_COUNT'; END IF;
 SELECT value::jsonb INTO STRICT post FROM app_settings WHERE key='automation_schedule';
 IF post IS DISTINCT FROM expected OR (post-'publication_enabled'-'publication_markets'-'drafts_all_history') IS DISTINCT FROM (prior-'publication_enabled'-'publication_markets'-'drafts_all_history')
   OR (SELECT value::jsonb FROM app_settings WHERE key='test_mode') IS DISTINCT FROM 'true'::jsonb
   OR EXISTS (SELECT 1 FROM jobs WHERE kind='drafts' AND status IN ('queued','running') AND NOT cancel_requested AND COALESCE(NULLIF(result::jsonb->'archive','null'::jsonb),'false'::jsonb) IS DISTINCT FROM 'false'::jsonb)
 THEN RAISE EXCEPTION 'POST_POLICY_MISMATCH'; END IF;
END;
$guard$;
COMMIT;
"""

@unittest.skipUnless(os.environ.get("WB_POSTGRES_TEST") == "1", "native PG fixture only")
class PublicationArchiveDisarmTransactionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        url = os.environ.get("DATABASE_URL", "").replace("postgresql+psycopg://", "postgresql://", 1)
        parsed = urlsplit(url)
        assert parsed.scheme == "postgresql" and parsed.hostname == "127.0.0.1"
        assert parsed.port == 5432 and parsed.path == "/wb_workbench_tests"
        assert parsed.username == "test_runner" and not parsed.query and not parsed.fragment
        cls.url = url
        cls.schema = "disarm_fixture_" + uuid4().hex
        cls.conn = psycopg.connect(url, autocommit=True)
        cls.conn.execute("CREATE SCHEMA " + cls.schema)
        cls.conn.execute("SET search_path TO " + cls.schema)
        cls.conn.execute("CREATE TABLE app_settings(key text PRIMARY KEY,value json NOT NULL)")
        cls.conn.execute("CREATE TABLE jobs(id text PRIMARY KEY,kind text NOT NULL,status text NOT NULL,result json NOT NULL,cancel_requested boolean NOT NULL)")

    @classmethod
    def tearDownClass(cls):
        cls.conn.execute("DROP SCHEMA " + cls.schema + " CASCADE")
        cls.conn.close()

    def setUp(self):
        self.base = {
            "publication_enabled": True, "publication_markets": {"wb": True,"ozon": True,"yandex": False},
            "drafts_all_history": True, "drafts_since": "2026-01-01T00:00:00Z",
            "other": {"nested": [1,"ёжик",None,False]}, "last_publication:synthetic": 987.5,
            "auto_propose": True, "publication_authorized_by": "synthetic",
        }
        self.setup_rows(self.base)
        self.conn.execute("TRUNCATE jobs")
        for row in [
            ('queued-fresh','drafts','queued',{'archive':False},False),
            ('running-fresh','drafts','running',{},False),
            ('null-archive','drafts','queued',{'archive':None},False),
            ('completed-archive','drafts','completed',{'archive':True},False),
            ('cancelled-archive','drafts','queued',{'archive':True},True),
            ('unrelated-job','question_drafts','queued',{'archive':True},False),
        ]:self.add_job(*row)

    def add_job(self,id,kind,status,result,cancel_requested):
        self.conn.execute("INSERT INTO jobs VALUES (%s,%s,%s,%s::json,%s)",(id,kind,status,json.dumps(result),cancel_requested))

    def setup_rows(self, schedule, test=True):
        self.conn.execute("TRUNCATE app_settings")
        self.conn.execute("INSERT INTO app_settings VALUES (%s,%s::json),(%s,%s::json)",
                          ("test_mode",json.dumps(test),"sentinel",json.dumps({"safe":False})))
        if schedule is not None:
            self.conn.execute("INSERT INTO app_settings VALUES (%s,%s::json)",
                              ("automation_schedule",json.dumps(schedule,ensure_ascii=False)))

    def snapshot(self):
        return self.conn.execute("""SELECT jsonb_build_object('settings',
          (SELECT jsonb_object_agg(key,value) FROM app_settings),'jobs',
          (SELECT jsonb_agg(to_jsonb(j) ORDER BY id) FROM jobs j))""").fetchone()[0]

    def digest(self):
        row = self.conn.execute("SELECT value::text FROM app_settings WHERE key='automation_schedule'").fetchone()
        return hashlib.sha256(row[0].encode("utf-8")).hexdigest() if row else "0"*64

    def execute_exact(self, pin=None):
        pin = pin or self.digest()
        assert len(pin)==64 and all(ch in "0123456789abcdef" for ch in pin)
        # Reproduce psql's safe literal expansion of the single hex variable.
        text = SQL.replace(":'oldsha'", "'" + pin + "'")
        assert text != SQL
        try:
            self.conn.execute(text)
        except self.psycopg.Error:
            self.conn.execute("ROLLBACK")
            raise

    def reject_unchanged(self, pin=None):
        before = self.snapshot()
        with self.assertRaises(self.psycopg.Error):
            self.execute_exact(pin)
        self.assertEqual(self.snapshot(), before)

    def test_exact_disarm_preserves_all_other_rows_and_keys(self):
        before = self.snapshot()
        self.execute_exact()
        expected = copy.deepcopy(before)
        expected["settings"]["automation_schedule"].update(
            publication_enabled=False,publication_markets={"wb":False,"ozon":False,"yandex":False},drafts_all_history=False)
        self.assertEqual(self.snapshot(), expected)
        self.reject_unchanged()  # repeat does not rearm

    def test_stale_digest_rollback(self):
        self.reject_unchanged("f"*64)

    def test_wrong_input_rollback(self):
        cases = [
            ("TEST false",self.base,False),
            ("global false",{**self.base,"publication_enabled":False},True),
            ("Yandex on",{**self.base,"publication_markets":{"wb":True,"ozon":True,"yandex":True}},True),
            ("WB off",{**self.base,"publication_markets":{"wb":False,"ozon":True,"yandex":False}},True),
            ("unknown market",{**self.base,"publication_markets":{"wb":True,"ozon":True,"yandex":False,"extra":False}},True),
            ("archive false",{**self.base,"drafts_all_history":False},True),
            ("archive malformed",{**self.base,"drafts_all_history":"true"},True),
            ("archive missing",{k:v for k,v in self.base.items() if k!="drafts_all_history"},True),
            ("missing schedule",None,True),
            ("numeric flag",{**self.base,"publication_markets":{"wb":1,"ozon":True,"yandex":False}},True),
        ]
        for label,schedule,test in cases:
            with self.subTest(label=label):
                self.setup_rows(schedule,test)
                self.reject_unchanged()

    def test_missing_test_row(self):
        self.conn.execute("DELETE FROM app_settings WHERE key='test_mode'")
        self.reject_unchanged()

    def test_postcondition_mismatch_rolls_back(self):
        self.conn.execute("""CREATE FUNCTION synthetic_corrupt() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN NEW.value := (NEW.value::jsonb||'{"unexpected":true}'::jsonb)::json; RETURN NEW; END $$""")
        self.conn.execute("""CREATE TRIGGER synthetic_corrupt BEFORE UPDATE ON app_settings FOR EACH ROW
                           WHEN (OLD.key='automation_schedule') EXECUTE FUNCTION synthetic_corrupt()""")
        try:
            before=self.snapshot()
            with self.assertRaisesRegex(self.psycopg.Error,"POST_POLICY_MISMATCH"):
                self.execute_exact()
            self.assertEqual(self.snapshot(),before)
        finally:
            self.conn.execute("DROP TRIGGER synthetic_corrupt ON app_settings")
            self.conn.execute("DROP FUNCTION synthetic_corrupt()")

    def test_concurrent_writer_lock_timeout_rolls_back(self):
        before=self.snapshot()
        pin=self.digest()
        with self.psycopg.connect(self.url, autocommit=True) as locker:
            locker.execute("SET search_path TO " + self.schema)
            locker.execute("BEGIN")
            try:
                locker.execute("SELECT value FROM app_settings WHERE key='automation_schedule' FOR UPDATE")
                with self.assertRaises(self.psycopg.errors.LockNotAvailable):
                    self.execute_exact(pin)
            finally:
                locker.execute("ROLLBACK")
        self.assertEqual(self.snapshot(),before)

    def test_active_archive_or_malformed_archive_fails_without_cancel_or_write(self):
        values=[True,"true","false",1,0,[],{},[1]]
        for status in ('queued','running'):
            for i,value in enumerate(values):
                with self.subTest(status=status,value=value):
                    jid='active-archive-'+status+'-'+str(i)
                    self.add_job(jid,'drafts',status,{'archive':value},False)
                    try:
                        before=self.snapshot()
                        with self.assertRaisesRegex(self.psycopg.Error,"ACTIVE_ARCHIVE_JOB"):
                            self.execute_exact()
                        self.assertEqual(self.snapshot(),before)
                    finally:self.conn.execute("DELETE FROM jobs WHERE id=%s",(jid,))

    def test_postcondition_archive_insert_rolls_back_both_rows(self):
        # Same-transaction trigger simulates a hidden side effect; the zero-job
        # postcondition must catch it even though no competing writer can enter.
        self.conn.execute("""CREATE FUNCTION synthetic_enqueue_archive() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN INSERT INTO jobs VALUES ('unexpected-archive','drafts','queued','{\"archive\":true}'::json,false); RETURN NEW; END $$""")
        self.conn.execute("""CREATE TRIGGER synthetic_enqueue_archive BEFORE UPDATE ON app_settings FOR EACH ROW
                           WHEN (OLD.key='automation_schedule') EXECUTE FUNCTION synthetic_enqueue_archive()""")
        try:
            before=self.snapshot()
            with self.assertRaisesRegex(self.psycopg.Error,"POST_POLICY_MISMATCH"):
                self.execute_exact()
            self.assertEqual(self.snapshot(),before)
        finally:
            self.conn.execute("DROP TRIGGER synthetic_enqueue_archive ON app_settings")
            self.conn.execute("DROP FUNCTION synthetic_enqueue_archive()")

    def test_jobs_writer_lock_timeout_rolls_back(self):
        before=self.snapshot();pin=self.digest()
        with self.psycopg.connect(self.url, autocommit=True) as locker:
            locker.execute("SET search_path TO " + self.schema)
            locker.execute("BEGIN")
            try:
                locker.execute("INSERT INTO jobs VALUES ('concurrent-archive','drafts','queued','{\"archive\":true}'::json,false)")
                with self.assertRaises(self.psycopg.errors.LockNotAvailable):
                    self.execute_exact(pin)
            finally:locker.execute("ROLLBACK")
        self.assertEqual(self.snapshot(),before)
