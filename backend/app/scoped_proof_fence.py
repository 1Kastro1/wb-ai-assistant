"""Transactional native fence for exact, reusable scoped template certificates.

No certificate -> normal READ COMMITTED writers take only the existing shared
activation barrier. After the first certificate only the matching dependency
keys conflict. A pre-existing REPEATABLE READ transaction cannot see a later
activation in its snapshot, so its writers must participate unconditionally.
"""
from sqlalchemy import text
from . import editorial_evidence_fence as e3

MARKER = 'scoped_template_proof_activation'
WRITER = 'scoped_template_writer_v1'
ACTIVATOR = 'scoped_template_activate_v1'
# Retain the proven E3 predicate key derivation; the *additional* writer
# acts for scoped proofs independently, without changing 0024 or its attestation.
_guard = 'IF NOT EXISTS (SELECT 1 FROM editorial_gate_activations) THEN'
assert e3.WRITER_SQL.count(_guard) == 1
WRITER_SQL = e3.WRITER_SQL.replace('editorial_evidence_writer_v1()', WRITER+'()').replace(_guard,
    "IF current_setting('transaction_isolation') = 'read committed' AND NOT EXISTS (SELECT 1 FROM "+MARKER+") THEN")
ACTIVATOR_SQL = f"""CREATE OR REPLACE FUNCTION {ACTIVATOR}() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 IF NOT pg_try_advisory_xact_lock(73126,1) THEN
   RAISE EXCEPTION 'Scoped certificate activation busy' USING ERRCODE='40001';
 END IF;
 RETURN NEW;
END $$"""

def _triggers():
    for table in e3.TABLES:
        yield table, 'scoped_cert_write_'+table, WRITER, 'INSERT OR UPDATE OR DELETE', 'ROW', 31
        yield table, 'scoped_cert_truncate_'+table, WRITER, 'TRUNCATE', 'STATEMENT', 34
    yield MARKER, 'scoped_cert_activate', ACTIVATOR, 'INSERT', 'ROW', 7
    yield MARKER, 'scoped_cert_immutable', 'editorial_append_only_v1', 'UPDATE OR DELETE', 'ROW', 27
    yield MARKER, 'scoped_cert_sticky', 'editorial_history_truncate_v1', 'TRUNCATE', 'STATEMENT', 34

def install(connection):
    if connection.dialect.name != 'postgresql': return
    connection.exec_driver_sql(f'CREATE TABLE {MARKER} (active boolean PRIMARY KEY CHECK(active))')
    for sql in (WRITER_SQL, ACTIVATOR_SQL):
        connection.exec_driver_sql(sql)
    for table, name, fun, op, level, _ in _triggers():
        connection.exec_driver_sql(f'CREATE TRIGGER {name} BEFORE {op} ON {table} FOR EACH {level} EXECUTE FUNCTION {fun}()')
        connection.exec_driver_sql(f'ALTER TABLE {table} ENABLE ALWAYS TRIGGER {name}')

def _installed(db):
    if db.bind.dialect.name != 'postgresql' or not e3.ready(db): return False
    if db.scalar(text("SHOW transaction_isolation")) != 'read committed': return False
    actual = set(db.execute(text("""SELECT c.relname,t.tgname,p.proname,t.tgenabled::text,t.tgtype::integer
       FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
       JOIN pg_proc p ON p.oid=t.tgfoid AND p.pronamespace=n.oid WHERE n.nspname=current_schema()
       AND NOT t.tgisinternal AND starts_with(t.tgname,'scoped_cert_') AND t.tgqual IS NULL""")).all())
    if not {(t,n,f,'A',k) for t,n,f,_,_,k in _triggers()} <= actual: return False
    expected = {name: sql.split('AS $$',1)[1].rsplit('$$',1)[0] for name,sql in (
        (WRITER,WRITER_SQL),(ACTIVATOR,ACTIVATOR_SQL))}
    found = dict(db.execute(text("""SELECT p.proname,p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
      WHERE n.nspname=current_schema() AND p.pronargs=0 AND p.provolatile='v'
      AND p.proname IN ('scoped_template_writer_v1','scoped_template_activate_v1')""")).all())
    return expected == found

def _active(db):
    return bool(db.scalar(text(f'SELECT EXISTS (SELECT 1 FROM {MARKER} WHERE active)')))

def ready(db):
    if db.bind.dialect.name == 'sqlite': return True # isolated synthetic semantics
    return _installed(db) and _active(db)

def activate(db):
    """Call before materializing any new scoped source certificate, same transaction."""
    if db.bind.dialect.name == 'sqlite': return True
    if not _installed(db): return False
    if _active(db): return True
    if not db.scalar(text('SELECT pg_try_advisory_xact_lock(73126,1)')): return False
    db.execute(text(f'INSERT INTO {MARKER}(active) VALUES(true) ON CONFLICT DO NOTHING'))
    return True

def lock_current(db,review,product):
    """Call before refreshing source/target and evaluating final send in same transaction."""
    if db.bind.dialect.name == 'sqlite': return True
    return (ready(db) and db.scalar(text('SELECT pg_try_advisory_xact_lock_shared(73124,1)'))
            and e3.lock_current(db,review,product))
