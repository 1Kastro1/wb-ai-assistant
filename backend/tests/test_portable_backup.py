import sqlite3
from sqlalchemy import delete, select, func

from app.db import Session, Review, Job


PASSWORD='portable-backup-password-123'


def test_revision_0014_restore_migrates_quality_flags_before_first_read(client, seeded):
    from app.maintenance import backup, restore
    from app.config import DATA
    from app.db import engine, Draft, GenerationOutcome
    with Session() as db:
        db.add(Draft(id='manual-saved', review_id='r1', text='Employee text', original='Original', revision=9,
                     quality={'passed': False, 'owner_rules': {'technical_error': True, 'checked': False}}))
        db.commit()
    name = backup()
    with sqlite3.connect(DATA / 'backups' / name) as copy:
        for field in ('passed', 'technical', 'pending', 'attention'):
            copy.execute('ALTER TABLE generated_answers DROP COLUMN quality_' + field)
        copy.execute('DROP INDEX ix_generation_outcomes_created_at')
        copy.execute('ALTER TABLE generation_outcomes DROP COLUMN created_at')
        copy.execute("UPDATE alembic_version SET version_num='0014'")
        copy.commit()
    engine.dispose()
    restore(name)
    with Session() as db:
        saved = db.get(Draft, 'manual-saved')
        assert (saved.text, saved.original, saved.revision) == ('Employee text', 'Original', 9)
        assert saved.quality_technical and saved.quality_pending and not saved.quality_attention
        assert db.scalar(select(func.count()).select_from(GenerationOutcome)) == 0


def test_older_backup_restores_queue_tables_before_restart(client, seeded):
    from app.maintenance import backup, restore
    from app.config import DATA
    from app.db import engine, GenerationClaim, GenerationOutcome
    name = backup()
    with sqlite3.connect(DATA / 'backups' / name) as copy:
        copy.execute('DROP TABLE generation_claims')
        copy.execute('DROP TABLE generation_outcomes')
        copy.execute("UPDATE alembic_version SET version_num='0012'")
        copy.commit()
    engine.dispose()
    restore(name)
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(GenerationClaim)) == 0
        assert db.scalar(select(func.count()).select_from(GenerationOutcome)) == 0


def test_current_backup_excludes_enrollment_secrets_and_restore_keeps_local_requests(client,seeded,tmp_path):
    from app.db import RegistrationRequest,TeamInvite,GenerationClaim,GenerationOutcome
    from app.maintenance import _decrypt_portable,_check_backup_database
    import pytest
    with Session() as db:
        db.add(RegistrationRequest(id='pending-local',username='pending.local',password_hash='private-registration-hash',receipt_hash='private-receipt'))
        db.add(TeamInvite(token_hash='private-invite',position='operator',store_ids=['owner'],created_by='owner',expires=9999999999))
        db.add(GenerationClaim(review_id='r1', token='old-worker', expires_at=9999999999))
        db.add(GenerationOutcome(job_id='restored-job', review_id='r1', attention=True))
        db.commit()
    exported=client.post('/portable/export',json={'password':PASSWORD})
    assert exported.status_code==200,exported.text
    encrypted=tmp_path/'enrollment.wbai';decrypted=tmp_path/'enrollment.db'
    encrypted.write_bytes(exported.content);_decrypt_portable(encrypted,decrypted,PASSWORD)
    _check_backup_database(decrypted)
    with sqlite3.connect(decrypted) as check:
        assert check.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0025'
        assert check.execute('SELECT count(*) FROM generation_claims').fetchone()[0]==0
        assert check.execute('SELECT count(*) FROM generation_outcomes').fetchone()[0]==1
        for table in ('users','sessions','registration_requests','team_invites'):
            assert check.execute('SELECT count(*) FROM '+table).fetchone()[0]==0
    restored=client.post('/portable/restore',data={'password':PASSWORD},files={'file':('shop.wbai',exported.content,'application/octet-stream')})
    assert restored.status_code==200,restored.text
    with Session() as db:
        assert db.get(RegistrationRequest,'pending-local').username=='pending.local'
        assert db.get(TeamInvite,'private-invite').created_by=='owner'
        assert db.get(GenerationClaim, 'r1') is None
        assert db.get(GenerationOutcome, ('restored-job', 'r1')).attention
    with sqlite3.connect(decrypted) as check:
        check.execute("INSERT INTO registration_requests(id,username,password_hash,receipt_hash,status,created_at,reviewed_at,reviewed_by) VALUES('leak','leak','secret','receipt','pending','test','','')")
        check.commit()
    with pytest.raises(ValueError,match='секреты'):_check_backup_database(decrypted)


def test_encrypted_portable_export_and_restore(client,seeded,tmp_path):
    plain=client.post('/backup').json()['file']
    from app.config import DATA
    with sqlite3.connect(DATA/'backups'/plain) as check:
        assert check.execute('SELECT count(*) FROM sessions').fetchone()[0]==0
    exported=client.post('/portable/export',json={'password':PASSWORD})
    assert exported.status_code==200
    assert exported.content.startswith(b'WBAIPORT1')
    assert exported.headers['x-backup-encrypted']=='AES-256-GCM'
    assert exported.headers['x-secrets-included']=='false'
    assert b'owner-hash' not in exported.content
    encrypted=tmp_path/'export.wbai';decrypted=tmp_path/'export.db';encrypted.write_bytes(exported.content)
    from app.maintenance import _decrypt_portable
    _decrypt_portable(encrypted,decrypted,PASSWORD)
    with sqlite3.connect(decrypted) as check:
        assert check.execute('SELECT count(*) FROM wb_accounts').fetchone()[0]==0
        assert check.execute('SELECT count(*) FROM sessions').fetchone()[0]==0
        assert check.execute("SELECT count(*) FROM app_settings WHERE key='password_hash'").fetchone()[0]==0

    with Session() as db:
        db.execute(delete(Review))
        db.commit()
        assert db.scalar(select(func.count()).select_from(Review))==0

    restored=client.post('/portable/restore',data={'password':PASSWORD},files={'file':('shop.wbai',exported.content,'application/octet-stream')})
    assert restored.status_code==200
    assert restored.json()['secrets_restored'] is False
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Review))==4

    # The current computer keeps its own login session after data restoration.
    assert client.get('/reviews').status_code==200


def test_portable_restore_rejects_wrong_password(client,seeded):
    exported=client.post('/portable/export',json={'password':PASSWORD})
    restored=client.post('/portable/restore',data={'password':'wrong-password-123'},files={'file':('shop.wbai',exported.content,'application/octet-stream')})
    assert restored.status_code==400
    assert 'Неверный пароль' in restored.json()['detail']


def test_portable_restore_waits_for_active_jobs(client,seeded):
    exported=client.post('/portable/export',json={'password':PASSWORD})
    with Session() as db:
        db.add(Job(id='active-during-restore',kind='reviews',status='queued'))
        db.commit()
    restored=client.post('/portable/restore',data={'password':PASSWORD},files={'file':('shop.wbai',exported.content,'application/octet-stream')})
    assert restored.status_code==400
    assert 'очереди' in restored.json()['detail']


def test_encrypted_folder_sync(client,seeded,tmp_path):
    configured=client.patch('/settings/portable-sync',json={'enabled':True,'directory':str(tmp_path),'password':PASSWORD,'hours':24})
    assert configured.status_code==200, configured.text
    assert configured.json()['configured'] is True
    synced=client.post('/portable/sync-now')
    assert synced.status_code==200
    destination=tmp_path/synced.json()['file']
    assert destination.read_bytes().startswith(b'WBAIPORT1')
    verified=client.post('/portable/verify')
    assert verified.status_code==200
    assert verified.json()['ok'] is True
    assert verified.json()['reviews']==4
    assert verified.json()['file']==destination.name


def test_folder_sync_detects_corrupt_backup_without_touching_database(client,seeded,tmp_path):
    client.patch('/settings/portable-sync',json={'enabled':True,'directory':str(tmp_path),'password':PASSWORD,'hours':24})
    synced=client.post('/portable/sync-now')
    destination=tmp_path/synced.json()['file']
    data=bytearray(destination.read_bytes());data[-20]^=1;destination.write_bytes(data)
    verified=client.post('/portable/verify')
    assert verified.status_code==400
    assert 'повреждённая' in verified.json()['detail']
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Review))==4


def test_local_restore_requires_fresh_editorial_opt_in(client,seeded):
    from app.maintenance import backup,restore
    from app.db import engine,set_setting,setting
    from app.editorial_trial import enabled_for
    from app.config import DATA
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',True)
        set_setting(db,'unrelated_test_marker',{'retained':True})
        set_setting(db,'ozon-candidate-provenance-v1',{'state':'sealed','receipt':'a'*64});db.commit()
    name=backup()
    with sqlite3.connect(DATA/'backups'/name) as old:
        assert old.execute("SELECT value FROM app_settings WHERE key='editorial_action_cards_enabled'").fetchone()[0]=='true'
    with Session() as db:
        set_setting(db,'editorial_action_cards_enabled',False)
        set_setting(db,'ozon-candidate-provenance-v1',{'state':'claimed','receipt':'b'*64});db.commit()
    engine.dispose();restore(name)
    with Session() as db:
        assert setting(db,'test_mode',False) is True and setting(db,'safe_mode',False) is True
        assert setting(db,'editorial_action_cards_enabled',True) is False and not enabled_for(db)
        assert setting(db,'unrelated_test_marker')=={'retained':True}
        assert setting(db,'ozon-candidate-provenance-v1')=={'state':'restore_blocked','receipts':['a'*64,'b'*64]}
        assert db.scalar(select(func.count()).select_from(Review))==4


def test_portable_restore_requires_fresh_editorial_opt_in(client,seeded,tmp_path):
    from app.db import set_setting,setting
    from app.editorial_trial import enabled_for
    from app.maintenance import _decrypt_portable
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',True)
        set_setting(db,'unrelated_test_marker',{'retained':True})
        set_setting(db,'ozon-candidate-provenance-v1',{'state':'sealed','receipt':'a'*64});db.commit()
    exported=client.post('/portable/export',json={'password':PASSWORD})
    assert exported.status_code==200
    encrypted=tmp_path/'old.wbai';decrypted=tmp_path/'old.db';encrypted.write_bytes(exported.content)
    _decrypt_portable(encrypted,decrypted,PASSWORD)
    with sqlite3.connect(decrypted) as old:
        assert old.execute("SELECT value FROM app_settings WHERE key='editorial_action_cards_enabled'").fetchone()[0]=='true'
    with Session() as db:
        set_setting(db,'editorial_action_cards_enabled',False)
        set_setting(db,'ozon-candidate-provenance-v1',{'state':'claimed','receipt':'b'*64});db.commit()
    restored=client.post('/portable/restore',data={'password':PASSWORD},files={'file':('old.wbai',exported.content,'application/octet-stream')})
    assert restored.status_code==200,restored.text
    with Session() as db:
        assert setting(db,'test_mode',False) is True and setting(db,'safe_mode',False) is True
        assert setting(db,'editorial_action_cards_enabled',True) is False and not enabled_for(db)
        assert setting(db,'unrelated_test_marker')=={'retained':True}
        assert setting(db,'ozon-candidate-provenance-v1')=={'state':'restore_blocked','receipts':['a'*64,'b'*64]}
        assert db.scalar(select(func.count()).select_from(Review))==4


def test_scoped_model_certificate_history_restored_but_not_reusable(client,seeded):
    from app.db import VerifiedReplyText,VerifiedReplyContext
    from app.scoped_template_proof import KIND
    from app.maintenance import backup,restore
    from app.config import DATA
    from app.template_integrity import archived
    with Session() as db:
        db.add(VerifiedReplyText(id='synthetic-cert-text',text='Synthetic source content'))
        db.flush()
        db.add(VerifiedReplyContext(id='synthetic-cert',template_id='synthetic-cert-text',
            kind=KIND, context_key='synthetic-key',verdict={'passed':True,'checked':True},
            source_review_id='r1',source_marketplace='wb'))
        db.commit()
    name=backup()
    restore(name)
    with Session() as db:
        row=db.get(VerifiedReplyContext,'synthetic-cert')
        assert row and row.verdict['passed'] is True and archived(row.verdict)
    # The input backup itself has not been edited or retroactively revoked.
    with sqlite3.connect(DATA/'backups'/name) as original:
        raw=original.execute("SELECT verdict FROM verified_reply_contexts WHERE id='synthetic-cert'").fetchone()[0]
        assert 'library_quarantine' not in raw
