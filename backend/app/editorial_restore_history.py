"""Preserve immutable editorial evidence across supported SQLite restores.

Merge into a disposable staged copy before overwriting the destination. A
restore is never authorization: append immutable tombstones for every old
activation, even when the incoming backup predates the editorial schema.
"""
import hashlib,json,sqlite3
from contextlib import closing
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

MARKER_VERSION='editorial-restored-activation-v1'
TABLES={
    'editorial_gate_activations':('id','store_id','marketplace','owner_id','version','release_sha','authorized_at'),
    'editorial_audit_receipts':('id','review_id','account_id','marketplace','draft_id','revision','input_key','audit_job_id','proof','created_at'),
}


def marker_id(activation_id):
    return 'restore-blocked-'+hashlib.sha256(str(activation_id).encode()).hexdigest()


def snapshot(connection):
    from .editorial_audit_gate import KEY
    histories={}
    for table,columns in TABLES.items():
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
            histories[table]=connection.execute('SELECT '+','.join(columns)+' FROM '+table).fetchall()
        else:histories[table]=[]
    state=connection.execute('SELECT 1 FROM app_settings WHERE key=?',(KEY,)).fetchone()
    return {'histories':histories,'has_config':bool(state)}


def _merged(incoming,previous):
    result={}
    for table in TABLES:
        records={}
        for row in [*incoming['histories'][table],*previous['histories'][table]]:
            if row[0] in records and records[row[0]]!=row:
                raise ValueError('Конфликт неизменяемой истории проверки в резервной копии')
            records[row[0]]=row
        result[table]=records
    return result


def prepare_staged(path,previous):
    """Modify only a disposable backup copy. Any conflict aborts before restore."""
    from .editorial_audit_gate import KEY,VERSION
    from .db import EditorialGateActivation,EditorialAuditReceipt
    from .editorial_action_index import install_immutability
    try:
        with closing(sqlite3.connect(path)) as incoming:
            # Restored source certificates cannot provide current live proof.
            # Preserve the copied rows, quarantine only their reuse authority.
            if incoming.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='verified_reply_contexts'").fetchone():
                from .scoped_template_proof import KIND
                cursor=incoming.execute('SELECT id,verdict FROM verified_reply_contexts WHERE kind=?',(KIND,))
                for identifier,raw in cursor:
                    verdict=json.loads(raw)
                    if not isinstance(verdict,dict):
                        raise ValueError('Некорректная история проверки шаблона в резервной копии')
                    verdict['library_quarantine']={'reasons':['Восстановленная проверка требует нового доказательства'], 'kind':'scoped_restore_requires_fresh_model_proof'}
                    incoming.execute('UPDATE verified_reply_contexts SET verdict=? WHERE id=?',(json.dumps(verdict,ensure_ascii=False),identifier))
                incoming.commit()
            source=snapshot(incoming)
        merged=_merged(source,previous)
        if not (source['has_config'] or previous['has_config'] or any(merged.values())):return
        # Old supported schema versions may not contain the new history tables.
        # Create the exact metadata in the private staged copy only.
        engine=create_engine('sqlite+pysqlite:///'+str(path))
        try:
            with engine.begin() as conn:
                EditorialGateActivation.__table__.create(conn,checkfirst=True)
                EditorialAuditReceipt.__table__.create(conn,checkfirst=True)
                install_immutability(conn)
        finally:engine.dispose()
        activations=merged['editorial_gate_activations']
        for identifier,row in list(activations.items()):
            if row[4]!=VERSION:continue
            tombstone=marker_id(identifier)
            expected=(tombstone,row[1],row[2],row[3],MARKER_VERSION,tombstone,'restore_blocked')
            if tombstone in activations and activations[tombstone]!=expected:
                raise ValueError('Конфликт неизменяемой истории проверки в резервной копии')
            # Deterministic non-authorizing tombstone; repeated restores of
            # the same old record create the same immutable marker.
            activations[tombstone]=expected
        with closing(sqlite3.connect(path)) as target:
            incoming=snapshot(target)
            for table,columns in TABLES.items():
                existing={row[0] for row in incoming['histories'][table]}
                values=[row for identifier,row in merged[table].items() if identifier not in existing]
                if values:
                    target.executemany('INSERT INTO '+table+'('+','.join(columns)+') VALUES('+','.join('?' for _ in columns)+')',values)
            target.execute('INSERT OR REPLACE INTO app_settings(key,value) VALUES(?,?)',(KEY,json.dumps({'state':'restore_blocked','version':MARKER_VERSION})))
            # Runtime driver jobs are not consent or new evidence. Preserve
            # their records, but do not resume a restored activation lane.
            if target.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
                target.execute("UPDATE jobs SET status='cancelled',cancel_requested=1 WHERE kind='editorial_checked_drafts' AND status IN ('queued','running')")
            target.commit()
    except (sqlite3.Error,SQLAlchemyError) as error:
        raise ValueError('Не удалось сохранить неизменяемую историю проверки при восстановлении') from error
