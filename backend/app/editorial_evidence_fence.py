"""Native opt-in evidence writer/read fence. No activation command or egress.

Every row mutation of a current/possible brand identity, exact settings/rule
or assortment dependency participates through DB triggers (including imports
and direct DML). Writer conflicts abort rather than wait while holding row
locks. Exact readers hold shared predicate locks through the existing outcome
transaction. Ordinary OFF writes take only a shared activation barrier.
"""
from sqlalchemy import text

PREFIX='wb-editorial-evidence-v1:'
BARRIER=73126
STORE_NAMESPACE=73125
TABLES=('products','app_settings','memories','store_listings')

WRITER_SQL="""CREATE OR REPLACE FUNCTION editorial_evidence_writer_v1() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE keys text[] := ARRAY[]::text[]; k text; candidate text;
BEGIN
 -- All current-image evidence writers participate even before first opt-in.
 PERFORM pg_advisory_xact_lock_shared(73126,1);
 IF NOT EXISTS (SELECT 1 FROM editorial_gate_activations) THEN
   IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
 END IF;
 IF TG_OP='TRUNCATE' THEN
   RAISE EXCEPTION 'Active editorial evidence cannot be truncated' USING ERRCODE='55000';
 END IF;
 IF TG_TABLE_NAME='products' THEN
   IF TG_OP<>'INSERT' THEN keys:=keys||ARRAY['product:'||OLD.id,'brand:'||lower(btrim(coalesce(OLD.brand,'')))]; END IF;
   IF TG_OP<>'DELETE' THEN keys:=keys||ARRAY['product:'||NEW.id,'brand:'||lower(btrim(coalesce(NEW.brand,'')))]; END IF;
 ELSIF TG_TABLE_NAME='store_listings' THEN
   IF TG_OP<>'INSERT' THEN keys:=keys||ARRAY['assortment:'||OLD.store_id]; END IF;
   IF TG_OP<>'DELETE' THEN keys:=keys||ARRAY['assortment:'||NEW.store_id]; END IF;
 ELSIF TG_TABLE_NAME='app_settings' THEN
   IF TG_OP<>'INSERT' THEN keys:=keys||ARRAY['setting:'||OLD.key]; END IF;
   IF TG_OP<>'DELETE' THEN keys:=keys||ARRAY['setting:'||NEW.key]; END IF;
   keys:=ARRAY(SELECT item FROM unnest(keys) item WHERE item IN ('setting:review-template-edits','setting:review-template-shared-aliases','setting:review-editorial-gate-v1')
      OR starts_with(item,'setting:official_domain:') OR starts_with(item,'setting:owner-auto-part-type-v2:'));
 ELSIF TG_TABLE_NAME='memories' THEN
   IF NOT pg_try_advisory_xact_lock(73124,1) THEN
     RAISE EXCEPTION 'Editorial rule evidence is busy; retry transaction' USING ERRCODE='40001';
   END IF;
 END IF;
 FOR k IN SELECT DISTINCT item FROM unnest(keys) item ORDER BY item LOOP
   IF NOT pg_try_advisory_xact_lock(hashtextextended('wb-editorial-evidence-v1:'||k,0)) THEN
     RAISE EXCEPTION 'Editorial evidence is busy; retry transaction' USING ERRCODE='40001';
   END IF;
 END LOOP;
 IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END $$"""

ACTIVATION_SQL="""CREATE OR REPLACE FUNCTION editorial_activation_barrier_v1() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 -- Same order as current publisher: store transition, then global barrier.
 PERFORM pg_advisory_xact_lock(73125,hashtext(NEW.store_id));
 PERFORM pg_advisory_xact_lock(73126,1);
 RETURN NEW;
END $$"""
TRUNCATE_SQL="""CREATE OR REPLACE FUNCTION editorial_history_truncate_v1() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Editorial history is append-only' USING ERRCODE='55000'; END $$"""


def install(connection):
    if connection.dialect.name!='postgresql':return
    for sql in (WRITER_SQL,ACTIVATION_SQL,TRUNCATE_SQL):connection.exec_driver_sql(sql)
    for table in TABLES:
        name='editorial_evidence_write_'+table
        connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS {name} ON {table}')
        connection.exec_driver_sql(f'CREATE TRIGGER {name} BEFORE INSERT OR UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION editorial_evidence_writer_v1()')
        connection.exec_driver_sql(f'ALTER TABLE {table} ENABLE ALWAYS TRIGGER {name}')
        name='editorial_evidence_truncate_'+table
        connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS {name} ON {table}')
        connection.exec_driver_sql(f'CREATE TRIGGER {name} BEFORE TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION editorial_evidence_writer_v1()')
        connection.exec_driver_sql(f'ALTER TABLE {table} ENABLE ALWAYS TRIGGER {name}')
    for table in ('editorial_gate_activations','editorial_audit_receipts'):
        name='editorial_history_truncate_'+table
        connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS {name} ON {table}')
        connection.exec_driver_sql(f'CREATE TRIGGER {name} BEFORE TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION editorial_history_truncate_v1()')
        connection.exec_driver_sql(f'ALTER TABLE {table} ENABLE ALWAYS TRIGGER {name}')
    for table in ('editorial_gate_activations','editorial_audit_receipts'):
        connection.exec_driver_sql(f'ALTER TABLE {table} ENABLE ALWAYS TRIGGER editorial_immutable_{table}')
    table='editorial_gate_activations';name='editorial_activation_barrier'
    connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS {name} ON {table}')
    connection.exec_driver_sql(f'CREATE TRIGGER {name} BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION editorial_activation_barrier_v1()')
    connection.exec_driver_sql(f'ALTER TABLE {table} ENABLE ALWAYS TRIGGER {name}')


def ready(db):
    if db.bind.dialect.name!='postgresql':return True # synthetic SQLite semantics only
    expected={(table,'editorial_evidence_write_'+table,'editorial_evidence_writer_v1','A',31) for table in TABLES}
    expected|={(table,'editorial_evidence_truncate_'+table,'editorial_evidence_writer_v1','A',34) for table in TABLES}
    expected|={(table,'editorial_history_truncate_'+table,'editorial_history_truncate_v1','A',34) for table in ('editorial_gate_activations','editorial_audit_receipts')}
    expected.add(('editorial_gate_activations','editorial_activation_barrier','editorial_activation_barrier_v1','A',7))
    expected|={(table,'editorial_immutable_'+table,'editorial_append_only_v1','A',27) for table in ('editorial_gate_activations','editorial_audit_receipts')}
    actual=set(db.execute(text("""SELECT c.relname,t.tgname,p.proname,t.tgenabled::text,t.tgtype::integer FROM pg_trigger t
       JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_proc p ON p.oid=t.tgfoid
       WHERE n.nspname=current_schema() AND NOT t.tgisinternal AND starts_with(t.tgname,'editorial_')""")).all())
    if not expected<=actual:return False
    bodies={name:sql.split('AS $$',1)[1].rsplit('$$',1)[0] for name,sql in (
        ('editorial_evidence_writer_v1',WRITER_SQL),('editorial_activation_barrier_v1',ACTIVATION_SQL),('editorial_history_truncate_v1',TRUNCATE_SQL))}
    bodies['editorial_append_only_v1']=" BEGIN RAISE EXCEPTION 'Editorial audit evidence is append-only'; END; "
    found=dict(db.execute(text("SELECT p.proname,p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=current_schema() AND p.proname IN ('editorial_evidence_writer_v1','editorial_activation_barrier_v1','editorial_history_truncate_v1','editorial_append_only_v1')")).all())
    return found==bodies


def acquire(db,keys):
    if db.bind.dialect.name!='postgresql':return True
    if not db.scalar(text('SELECT pg_try_advisory_xact_lock_shared(73126,1)')):return False
    for key in sorted(set(keys)):
        if not db.scalar(text('SELECT pg_try_advisory_xact_lock_shared(hashtextextended(:key,0))'),{'key':PREFIX+key}):return False
    return True


def lock_current(db,review,product):
    if db.bind.dialect.name!='postgresql':return True
    if not ready(db):return False
    # The brand predicate is intentionally wider than a normalized article:
    # it covers new same-brand rows, legacy fact arrays and changed identity.
    # No catalog-wide lock; unrelated brands and listings remain writable.
    brand=db.scalar(text("SELECT lower(btrim(coalesce(:brand,'')))"),{'brand':product.brand})
    keys={'product:'+product.id,'brand:'+brand,'setting:review-template-edits','setting:review-template-shared-aliases','setting:review-editorial-gate-v1'}
    from .editorial_evidence_observation import dependencies
    from .shared_marketplaces import product_identity
    if identity:=product_identity(product):keys.add('brand:'+identity[0])
    if product.brand.strip().casefold()=='eikosha':keys.add('assortment:'+review.wb_account_id)
    if not acquire(db,keys):return False
    _,_,ids,settings=dependencies(db,review,product)
    keys={'product:'+pid for pid in ids}|{'setting:'+key for key in settings}
    if not acquire(db,keys):return False
    # The long-lived provider session uses expire_on_commit=False. Refresh
    # every current dependency after the common locks, including absent keys.
    from sqlalchemy import select
    from sqlalchemy.orm.util import identity_key
    from .db import Setting,Memory
    setting_keys=set(settings)|{'review-template-shared-aliases'}
    for key in setting_keys:
        cached=db.identity_map.get(identity_key(Setting,(key,)))
        if cached is not None:db.expire(cached)
    list(db.scalars(select(Setting).where(Setting.key.in_(setting_keys)).execution_options(populate_existing=True)))
    list(db.scalars(select(Memory).where(Memory.enabled==True).execution_options(populate_existing=True)))
    return True
