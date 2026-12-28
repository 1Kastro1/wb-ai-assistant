"""Read-only exact publication/manifest reservations; indexed in PostgreSQL.

Historical malformed direct actions have no authenticated account scope, so
remain ambiguous everywhere. A malformed manifest may be scoped only via its
existing typed parent and current store identity. No action/history row edits.
"""
from sqlalchemy import select,cast,func,text
from sqlalchemy.dialects.postgresql import JSONB
from .db import Action,StoreProfile

KINDS=('publish','wb_publish_manifest')
PREDICATE="kind IN ('publish','wb_publish_manifest')"
MALFORMED_SQL="""CREATE OR REPLACE FUNCTION editorial_action_malformed_v1(j jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
 SELECT CASE WHEN jsonb_typeof(j) IS DISTINCT FROM 'object'
         OR jsonb_typeof(j->'items') IS DISTINCT FROM 'array' THEN true
 ELSE EXISTS (SELECT 1 FROM jsonb_array_elements(j->'items') AS t(v)
      WHERE jsonb_typeof(v) IS DISTINCT FROM 'object'
         OR jsonb_typeof(v->'review_id') IS DISTINCT FROM 'string'
         OR btrim(v->>'review_id')='') END
$$"""
MEMBERSHIP_INDEX="CREATE INDEX IF NOT EXISTS ix_actions_editorial_items ON actions USING gin ((payload::jsonb) jsonb_path_ops) WHERE "+PREDICATE
MALFORMED_INDEX="CREATE INDEX IF NOT EXISTS ix_actions_editorial_malformed ON actions (kind) WHERE "+PREDICATE+" AND editorial_action_malformed_v1(payload::jsonb)"


def install_indexes(connection):
    if connection.dialect.name=='postgresql':
        for statement in (MALFORMED_SQL,MEMBERSHIP_INDEX,MALFORMED_INDEX):connection.exec_driver_sql(statement)


def malformed(payload):
    return (not isinstance(payload,dict) or not isinstance(payload.get('items'),list)
        or any(not isinstance(item,dict) or not isinstance(item.get('review_id'),str) or not item['review_id'].strip()
               for item in payload['items']))


def _scoped_manifest(db,kind,payload):
    if kind!='wb_publish_manifest' or not isinstance(payload,dict) or not isinstance(payload.get('parent_id'),str):return None
    parent=db.get(Action,payload['parent_id'])
    if not parent or parent.kind!='wb_publish_all' or not isinstance(parent.payload,dict):return None
    account=parent.payload.get('account_id');store=db.get(StoreProfile,account) if isinstance(account,str) and account else None
    if not store or store.provider!=parent.payload.get('provider','wb'):return None
    return store.id


def protection(db,review_id,account):
    if db.bind.dialect.name=='postgresql':
        doc=cast(Action.payload,JSONB)
        # Constant partial-index predicate; review id remains a bound value.
        scope=text(PREDICATE)
        exact=db.scalar(select(Action.id).where(scope,doc.contains({'items':[{'review_id':review_id}]})).limit(1))
        if exact:return 'publication_protected'
        rows=db.execute(select(Action.kind,Action.payload).where(scope,func.editorial_action_malformed_v1(doc)))
    else:
        all_rows=db.execute(select(Action.kind,Action.payload).where(Action.kind.in_(KINDS)))
        rows=[]
        for kind,payload in all_rows:
            if isinstance(payload,dict) and isinstance(payload.get('items'),list) and any(
                isinstance(item,dict) and item.get('review_id')==review_id for item in payload['items']):return 'publication_protected'
            if malformed(payload):rows.append((kind,payload))
    for kind,payload in rows:
        scoped=_scoped_manifest(db,kind,payload)
        if scoped is None or scoped==account:return 'ambiguous_action'
    return ''


def install_immutability(connection):
    tables=('editorial_audit_receipts','editorial_gate_activations')
    if connection.dialect.name=='postgresql':
        connection.exec_driver_sql("""CREATE OR REPLACE FUNCTION editorial_append_only_v1() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Editorial audit evidence is append-only'; END; $$""")
        for table in tables:
            name='editorial_immutable_'+table
            connection.exec_driver_sql(f"""DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='{name}' AND tgrelid='{table}'::regclass)
THEN CREATE TRIGGER {name} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION editorial_append_only_v1(); END IF; END $$""")
    elif connection.dialect.name=='sqlite':
        for table in tables:
            for operation in ('UPDATE','DELETE'):
                connection.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS editorial_immutable_{table}_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'Editorial audit evidence is append-only'); END")
