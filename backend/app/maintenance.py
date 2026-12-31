import argparse
import getpass
import sqlite3
import os
import secrets
import subprocess
from contextlib import closing
from datetime import datetime
from pathlib import Path
from argon2 import PasswordHasher
from argon2.low_level import hash_secret_raw, Type
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.exceptions import InvalidTag
from .config import DATA, DATABASE, DATABASE_URL
from .db import Session, Setting, setting, set_setting, IS_SQLITE, engine, GenerationClaim, GenerationOutcome


PORTABLE_MAGIC = b'WBAIPORT1'
PORTABLE_HEADER = len(PORTABLE_MAGIC) + 16 + 12

SUPPORTED_BACKUP_REVISIONS=tuple(f'{number:04d}' for number in range(1,26))
AUTH_TABLES=('wb_accounts','sessions','users','registration_requests','team_invites')


def _ensure_queue_tables():
    # Older supported copies predate these additive runtime tables. They are
    # needed immediately after restore, before the next application restart.
    with engine.begin() as connection:
        GenerationClaim.__table__.create(connection, checkfirst=True)
        GenerationOutcome.__table__.create(connection, checkfirst=True)
    # Restoring a supported older file must make new read projections usable
    # immediately, without waiting for an application restart.
    from alembic.config import Config
    from alembic import command
    cfg = Config(str(Path(__file__).parent.parent / 'alembic.ini'))
    cfg.set_main_option('script_location', str(Path(__file__).parent.parent / 'migrations'))
    command.upgrade(cfg, 'head')


def _table_exists(connection,table):
    return bool(connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())


def _strip_authentication(connection):
    for table in AUTH_TABLES:
        if _table_exists(connection,table):connection.execute('DELETE FROM '+table)
    connection.execute("DELETE FROM app_settings WHERE key='password_hash'")
    connection.execute("DELETE FROM app_settings WHERE key='external-answer-intake-v1:activation'")
    # Runtime leases must never block resumed work after restoring a copy.
    if _table_exists(connection, 'generation_claims'):
        connection.execute('DELETE FROM generation_claims')


def _enrollment_snapshot(connection):
    result={}
    for table in ('registration_requests','team_invites'):
        if _table_exists(connection,table):
            cursor=connection.execute('SELECT * FROM '+table)
            result[table]=([item[0] for item in cursor.description],cursor.fetchall())
    return result


def _restore_enrollment(connection,snapshot):
    for table,(columns,rows) in snapshot.items():
        if _table_exists(connection,table):
            names=','.join('"'+column.replace('"','""')+'"' for column in columns)
            placeholders=','.join('?' for _ in columns)
            connection.executemany('INSERT OR REPLACE INTO '+table+'('+names+') VALUES('+placeholders+')',rows)



def _portable_key(password, salt):
    if len(password) < 12:
        raise ValueError('Пароль копии должен содержать не менее 12 символов')
    return hash_secret_raw(password.encode(), salt, time_cost=3, memory_cost=65536, parallelism=2, hash_len=32, type=Type.ID)


def portable_backup(password):
    if not IS_SQLITE:
        raise ValueError('Переносимая копия доступна для SQLite. PostgreSQL копируется сервером через pg_dump')
    source_name = backup()
    source = DATA / 'backups' / source_name
    # Re-apply the allowlist immediately before encryption. This also protects
    # against a future change to the ordinary local-backup implementation.
    with closing(sqlite3.connect(source)) as sanitized:
        sanitized.execute('PRAGMA journal_mode=DELETE')
        _strip_authentication(sanitized)
        sanitized.commit()
        sanitized.execute('VACUUM')
    _check_backup_database(source)
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    header = PORTABLE_MAGIC + salt + nonce
    destination = DATA / 'exports' / (datetime.now().strftime('wb-assistant-%Y%m%d-%H%M%S-%f') + '.wbai')
    encryptor = Cipher(algorithms.AES(_portable_key(password, salt)), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(header)
    with source.open('rb') as incoming, destination.open('wb') as outgoing:
        outgoing.write(header)
        while chunk := incoming.read(1024 * 1024):
            outgoing.write(encryptor.update(chunk))
        outgoing.write(encryptor.finalize())
        outgoing.write(encryptor.tag)
    return destination


def _decrypt_portable(source, destination, password):
    size = source.stat().st_size
    if size <= PORTABLE_HEADER + 16:
        raise ValueError('Файл резервной копии повреждён')
    with source.open('rb') as incoming:
        header = incoming.read(PORTABLE_HEADER)
        if not header.startswith(PORTABLE_MAGIC):
            raise ValueError('Неизвестный формат резервной копии')
        salt = header[len(PORTABLE_MAGIC):len(PORTABLE_MAGIC)+16]
        nonce = header[-12:]
        incoming.seek(-16, os.SEEK_END)
        tag = incoming.read(16)
        incoming.seek(PORTABLE_HEADER)
        remaining = size - PORTABLE_HEADER - 16
        decryptor = Cipher(algorithms.AES(_portable_key(password, salt)), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(header)
        try:
            with destination.open('wb') as outgoing:
                while remaining:
                    chunk = incoming.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError('Файл резервной копии повреждён')
                    remaining -= len(chunk)
                    outgoing.write(decryptor.update(chunk))
                outgoing.write(decryptor.finalize())
        except InvalidTag:
            destination.unlink(missing_ok=True)
            raise ValueError('Неверный пароль или повреждённая резервная копия') from None


def _check_backup_database(path):
    with closing(sqlite3.connect(path)) as source:
        if source.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Резервная копия повреждена')
        version = source.execute("SELECT version_num FROM alembic_version").fetchone() if source.execute("SELECT 1 FROM sqlite_master WHERE name='alembic_version'").fetchone() else None
        if not version or version[0] not in SUPPORTED_BACKUP_REVISIONS:
            raise ValueError('Версия резервной копии не поддерживается')
        enrollment=sum(source.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('registration_requests','team_invites') if _table_exists(source,table))
        users = source.execute('SELECT count(*) FROM users').fetchone()[0] if source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone() else 0
        if source.execute('SELECT count(*) FROM wb_accounts').fetchone()[0] or source.execute('SELECT count(*) FROM sessions').fetchone()[0] or users or enrollment or source.execute("SELECT count(*) FROM app_settings WHERE key='password_hash'").fetchone()[0]:
            raise ValueError('Копия содержит запрещённые секреты')


def portable_verify(source_path, password):
    """Exercise decryption and SQLite integrity without touching the live database."""
    temp_path = DATA / 'temp' / f'portable-check-{secrets.token_hex(12)}.db'
    try:
        _decrypt_portable(Path(source_path), temp_path, password)
        _check_backup_database(temp_path)
        with closing(sqlite3.connect(temp_path)) as source:
            reviews = source.execute('SELECT count(*) FROM reviews').fetchone()[0]
            drafts = source.execute('SELECT count(*) FROM generated_answers').fetchone()[0]
        return {'ok': True, 'reviews': reviews, 'drafts': drafts}
    finally:
        temp_path.unlink(missing_ok=True)


def portable_restore(source_path, password):
    temp_path = DATA / 'temp' / f'portable-{secrets.token_hex(12)}.db'
    try:
        _decrypt_portable(Path(source_path), temp_path, password)
        _check_backup_database(temp_path)
        backup()
        from .ozon_candidate_provenance import restore_snapshot, block_restore
        from .editorial_restore_history import snapshot as editorial_snapshot,prepare_staged
        with closing(sqlite3.connect(DATABASE)) as target:
            previous_phase1 = restore_snapshot(target)
            previous_editorial = editorial_snapshot(target)
            password_row = target.execute("SELECT value FROM app_settings WHERE key='password_hash'").fetchone()
            users = target.execute('SELECT id,username,display_name,password_hash,role,position,permissions,store_ids,enabled,must_change_password,created_at FROM users').fetchall() if target.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone() else []
            sessions = target.execute('SELECT id,expires,csrf,user_id FROM sessions').fetchall()
            enrollment = _enrollment_snapshot(target)
        prepare_staged(temp_path,previous_editorial)
        with closing(sqlite3.connect(temp_path)) as source, closing(sqlite3.connect(DATABASE)) as target:
            source.backup(target)
            block_restore(target,previous_phase1)
            if password_row:
                target.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES('password_hash',?)", password_row)
            target.executemany('INSERT OR REPLACE INTO users(id,username,display_name,password_hash,role,position,permissions,store_ids,enabled,must_change_password,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)', users)
            target.executemany('INSERT OR REPLACE INTO sessions(id,expires,csrf,user_id) VALUES(?,?,?,?)', sessions)
            _restore_enrollment(target,enrollment)
            target.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES('test_mode','true')")
            # Restoring a historical backup is not consent to an experimental route.
            target.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES('editorial_action_cards_enabled','false')")
            target.execute("DELETE FROM app_settings WHERE key='external-answer-intake-v1:activation'")
            # A restored snapshot must never revive a live one-shot approval.
            target.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES('live-canary-approval-v1',?)", ('{"status":"restore_blocked"}',))
            # Restored product facts cannot rearm a historical owner-type receipt.
            target.execute("DELETE FROM app_settings WHERE key LIKE 'owner-auto-part-type-v2:%'")
            target.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES('safe_mode','true')")
            target.commit()
        _ensure_queue_tables()
        return {'ok': True, 'secrets_restored': False, 'safe_mode': True, 'test_mode': True}
    finally:
        temp_path.unlink(missing_ok=True)


def backup():
    if not IS_SQLITE:
        destination = DATA / 'backups' / (datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.dump')
        try:
            subprocess.run(['pg_dump', '--format=custom', '--no-owner', '--file', str(destination), DATABASE_URL.replace('postgresql+psycopg://','postgresql://',1)], check=True, timeout=600, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            destination.unlink(missing_ok=True)
            raise ValueError('Не удалось создать серверную копию PostgreSQL') from None
        for obsolete in sorted((DATA / 'backups').glob('*.dump'), key=lambda p:p.stat().st_mtime, reverse=True)[10:]: obsolete.unlink(missing_ok=True)
        return destination.name
    destination = DATA / 'backups' / (datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.db')
    with closing(sqlite3.connect(DATABASE)) as source, closing(sqlite3.connect(destination)) as target:
        source.backup(target)
        # Make the .db file self-contained before deleting secrets. Otherwise
        # those DELETEs can remain only in a sidecar WAL that is not exported.
        target.execute('PRAGMA journal_mode=DELETE')
        target.execute('PRAGMA secure_delete=ON')
        # Exclude credentials and browser sessions from portable backups.
        _strip_authentication(target)
        target.commit()
        target.execute('VACUUM')
        if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Проверка резервной копии не пройдена')
    backups = sorted((DATA / 'backups').glob('*.db'), key=lambda path: path.stat().st_mtime, reverse=True)
    for obsolete in backups[10:]:
        obsolete.unlink(missing_ok=True)
    return destination.name


def restore(name):
    source_path = (DATA / 'backups' / name).resolve()
    if source_path.parent != (DATA / 'backups').resolve() or source_path.suffix != '.db' or not source_path.is_file():
        raise ValueError('Выберите существующую локальную резервную копию .db')
    staged_path=DATA/'temp'/('local-restore-'+secrets.token_hex(12)+'.db')
    try:
        with closing(sqlite3.connect(source_path)) as source:
            if source.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Резервная копия повреждена')
            if not source.execute("SELECT 1 FROM sqlite_master WHERE name='alembic_version'").fetchone():
                raise ValueError('Неизвестный формат резервной копии')
            if source.execute('SELECT version_num FROM alembic_version').fetchone()[0] not in SUPPORTED_BACKUP_REVISIONS:
                raise ValueError('Версия резервной копии не поддерживается')
            # Never modify the original backup. The complete editorial history
            # merge and invalidation must succeed before overwriting the target.
            with closing(sqlite3.connect(staged_path)) as staged:source.backup(staged)
        backup()
        from .ozon_candidate_provenance import restore_snapshot, block_restore
        from .editorial_restore_history import snapshot as editorial_snapshot,prepare_staged
        with closing(sqlite3.connect(DATABASE)) as target:
            previous_phase1 = restore_snapshot(target)
            previous_editorial = editorial_snapshot(target)
        prepare_staged(staged_path,previous_editorial)
        with closing(sqlite3.connect(staged_path)) as source,closing(sqlite3.connect(DATABASE)) as target:
            source.backup(target)
            block_restore(target,previous_phase1)
            _strip_authentication(target)
            target.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES('test_mode','true')")
            # Restoring a historical backup is not consent to an experimental route.
            target.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES('editorial_action_cards_enabled','false')")
            target.execute("DELETE FROM app_settings WHERE key='external-answer-intake-v1:activation'")
            # A restored snapshot must never revive a live one-shot approval.
            target.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES('live-canary-approval-v1',?)", ('{"status":"restore_blocked"}',))
            # Restored product facts cannot rearm a historical owner-type receipt.
            target.execute("DELETE FROM app_settings WHERE key LIKE 'owner-auto-part-type-v2:%'")
            target.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES('safe_mode','true')")
            target.commit()
        _ensure_queue_tables()
    finally:staged_path.unlink(missing_ok=True)


def setup():
    with Session() as db:
        if setting(db, 'password_hash'):
            print('Пароль уже установлен.')
            return
        password = getpass.getpass('Создайте пароль (минимум 12 символов): ')
        if len(password) < 12 or password != getpass.getpass('Повторите пароль: '):
            raise ValueError('Пароли не совпадают или слишком короткие')
        set_setting(db, 'password_hash', PasswordHasher().hash(password))
        db.commit()
        print('Пароль сохранён локально в виде Argon2-хеша.')


def database_health():
    if not IS_SQLITE:
        with Session() as db:
            db.execute(__import__('sqlalchemy').text('SELECT 1'))
        return {'status': 'ok', 'engine': 'postgresql'}
    with closing(sqlite3.connect(DATABASE, timeout=30)) as db:
        checkpoint = db.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone()
        result = db.execute('PRAGMA quick_check').fetchone()[0]
    return {'status': 'ok' if result == 'ok' else 'failed', 'engine': 'sqlite', 'check': result, 'checkpoint': list(checkpoint or ())}


def recovery_snapshot(retain=10):
    """Private server recovery copy. Unlike portable exports it keeps team accounts and encrypted tokens."""
    if not IS_SQLITE:
        raise ValueError('Для PostgreSQL используйте pg_dump; контейнер создаёт серверные копии отдельно')
    folder = DATA / 'recovery-snapshots'
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / (datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.db')
    with closing(sqlite3.connect(DATABASE, timeout=30)) as source, closing(sqlite3.connect(destination)) as target:
        source.backup(target)
        if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            destination.unlink(missing_ok=True)
            raise ValueError('Проверка аварийной копии не пройдена')
    for obsolete in sorted(folder.glob('*.db'), key=lambda p: p.stat().st_mtime, reverse=True)[retain:]:
        obsolete.unlink(missing_ok=True)
    return destination.name


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['setup', 'backup', 'restore'])
    parser.add_argument('name', nargs='?')
    args = parser.parse_args()
    if args.command == 'setup':
        setup()
    elif args.command == 'backup':
        print(backup())
    else:
        if not args.name:
            raise SystemExit('Укажите имя файла резервной копии')
        restore(args.name)
        setup()
