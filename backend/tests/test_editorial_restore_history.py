"""Synthetic SQLite restore compatibility; immutable editorial evidence is not consent."""
import sqlite3
import pytest
from sqlalchemy import select
from app import editorial_audit_gate as gate
from app.db import Session,EditorialGateActivation,EditorialAuditReceipt,Job,Review,StoreProfile,User,now,set_setting,setting,engine
from app.editorial_restore_history import marker_id,MARKER_VERSION
from app.maintenance import backup,restore
from app.config import DATA


def history(db,identifier,release,owner):
    activation=EditorialGateActivation(id='activation-'+identifier,store_id='owner',marketplace='wb',owner_id=owner,
        version=gate.VERSION,release_sha=release,authorized_at=now())
    receipt=EditorialAuditReceipt(id='receipt-'+identifier,review_id='r1',account_id='owner',marketplace='wb',draft_id='draft-'+identifier,
        revision=1,input_key='input-'+identifier,audit_job_id='audit-'+identifier,proof={'historical':True},created_at=now())
    db.add_all([activation,receipt]);db.flush()
    return activation.id,receipt.id


def configure(db,owner,release):
    set_setting(db,gate.KEY,{'version':gate.VERSION,'state':'enforce','owner_id':owner,'store_ids':['owner'],'release_sha':release})


def assert_blocked(db,activation_ids,receipt_ids):
    for identifier in activation_ids:
        original=db.get(EditorialGateActivation,identifier);tombstone=db.get(EditorialGateActivation,marker_id(identifier))
        assert original and original.version==gate.VERSION
        assert tombstone and tombstone.version==MARKER_VERSION and tombstone.release_sha==tombstone.id
    for identifier in receipt_ids:assert db.get(EditorialAuditReceipt,identifier).proof=={'historical':True}
    assert setting(db,gate.KEY)['state']=='restore_blocked'
    assert setting(db,'safe_mode',False) is True and setting(db,'test_mode',False) is True


def test_local_restore_older_copy_preserves_live_history_and_blocks_old_activation(client,seeded,monkeypatch):
    monkeypatch.setenv('WB_RELEASE_SHA','a'*40)
    old=backup()
    # Synthetic pre-editorial schema to exercise table recreation before live
    # overwrite, not an actual user backup or production database.
    with sqlite3.connect(DATA/'backups'/old) as copy:
        copy.execute('DROP TABLE editorial_audit_receipts');copy.execute('DROP TABLE editorial_gate_activations')
        copy.execute("UPDATE alembic_version SET version_num='0022'");copy.commit()
    with Session() as db:
        owner=db.scalar(select(User.id).where(User.role=='owner'));aid,rid=history(db,'newer','a'*40,owner);configure(db,owner,'a'*40);db.commit()
        assert gate.scope(db,db.get(Review,'r1'))[0]=='on'
    engine.dispose();restore(old)
    with Session() as db:
        assert_blocked(db,[aid],[rid]);configure(db,owner,'a'*40);db.commit()
        # Even restoring a syntactically valid old config cannot reuse the
        # old activation; the append-only tombstone is authoritative.
        assert gate.scope(db,db.get(Review,'r1'))[0]=='invalid'
        assert db.get(Review,'r1') is not None


def test_portable_restore_unions_source_and_destination_evidence_and_requires_fresh_release(client,seeded,monkeypatch):
    monkeypatch.setenv('WB_RELEASE_SHA','a'*40)
    with Session() as db:
        owner=db.scalar(select(User.id).where(User.role=='owner'));a,r1=history(db,'source','a'*40,owner);configure(db,owner,'a'*40)
        db.add(Job(id='historical-editorial-runtime',kind='editorial_checked_drafts',status='completed',result={'account_id':'owner'}));db.commit()
    exported=client.post('/portable/export',json={'password':'synthetic-backup-password-123'});assert exported.status_code==200
    with Session() as db:
        b,r2=history(db,'destination','b'*40,owner);configure(db,owner,'b'*40);db.commit()
    response=client.post('/portable/restore',data={'password':'synthetic-backup-password-123'},files={'file':('synthetic.wbai',exported.content,'application/octet-stream')})
    assert response.status_code==200,response.text
    with Session() as db:
        assert_blocked(db,[a,b],[r1,r2]);assert db.get(Job,'historical-editorial-runtime') is not None
        for release in ('a'*40,'b'*40):
            monkeypatch.setenv('WB_RELEASE_SHA',release);configure(db,owner,release);db.commit()
            assert gate.scope(db,db.get(Review,'r1'))[0]=='invalid'
        # Explicit synthetic new release record is necessary, never an old
        # restored approval. Existing safe/test flags remain locked separately.
        monkeypatch.setenv('WB_RELEASE_SHA','c'*40);c,_=history(db,'fresh','c'*40,owner);configure(db,owner,'c'*40);db.commit()
        assert gate.scope(db,db.get(Review,'r1'))[0]=='on' and db.get(EditorialGateActivation,marker_id(c)) is None
        assert setting(db,'safe_mode') is True and setting(db,'test_mode') is True


def test_conflicting_restore_history_rejected_before_destination_overwrite(client,seeded,monkeypatch):
    monkeypatch.setenv('WB_RELEASE_SHA','a'*40)
    with Session() as db:
        owner=db.scalar(select(User.id).where(User.role=='owner'));aid,rid=history(db,'original','a'*40,owner);configure(db,owner,'a'*40);db.commit()
    name=backup()
    # Deliberately corrupt a disposable synthetic copy, never the active DB.
    with sqlite3.connect(DATA/'backups'/name) as copy:
        copy.execute('DROP TRIGGER IF EXISTS editorial_immutable_editorial_audit_receipts_update')
        copy.execute("UPDATE editorial_audit_receipts SET proof='{}' WHERE id=?",(rid,));copy.commit()
    with pytest.raises(ValueError,match='Конфликт неизменяемой истории'):restore(name)
    with Session() as db:
        assert db.get(EditorialAuditReceipt,rid).proof=={'historical':True}
        assert db.get(EditorialGateActivation,marker_id(aid)) is None and gate.scope(db,db.get(Review,'r1'))[0]=='on'
