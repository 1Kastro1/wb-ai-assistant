"""Actionable incidents, not an event counter. Reuse notification storage.

One durable incident per operation and store; recovery archives the episode.
Historical events are retained but are not evidence of an ongoing failure.
No schema change and no changes to publication or retry policy.
"""
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import case, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .db import Notification, now, setting
from . import import_recovery

ACTIVE = 'incident:'
RESOLVED = 'resolved:'
HISTORY = 'history:'
HISTORY_LIMIT = 100
HEALTH_GRACE_SECONDS = 120
WORKER_GRACE_SECONDS = 300

OPERATIONS = {
    'products': 'Синхронизация товаров', 'reviews': 'Синхронизация отзывов',
    'questions': 'Синхронизация вопросов', 'drafts': 'Подготовка ответов на отзывы',
    'question_drafts': 'Подготовка ответов на вопросы',
    'single_draft': 'Подготовка ответа на отзыв', 'single_question_draft': 'Подготовка ответа на вопрос',
    'scheduled_publication': 'Автоматическая публикация', 'publication_reconcile': 'Сверка публикаций',
    'wb_publish_prepare': 'Подготовка выгрузки', 'wb_publish_send': 'Выгрузка ответов',
    'wb_exclusions_audit': 'Проверка исключённых ответов', 'wb_excluded_recovery': 'Восстановление ответов',
    'draft_audit': 'Исправление ответов', 'draft_recheck': 'Проверка ответов',
    'review_library_audit': 'Проверка библиотеки ответов', 'review_minion': 'Обработка отзывов',
    'fitment_minion': 'Проверка применяемости', 'knowledge_research': 'Поиск знаний',
    'review_complaint_scan': 'Проверка оснований для жалоб',
}
IMPORTS = {'products', 'reviews', 'questions'}
PUBLICATIONS = {'scheduled_publication', 'wb_publish_send', 'publication_reconcile'}
GENERATION = {'drafts', 'question_drafts', 'single_draft', 'single_question_draft',
              'draft_audit', 'draft_recheck', 'review_library_audit', 'review_minion'}
CONTENT_ERRORS = ('ответ должен содержать от 2 до 5000 символов',
                  'технический json или служебная разметка вместо ответа покупателю')
AUTH_ERRORS = ('сначала сохраните wb api token', 'сначала подключите api выбранного магазина',
               'доступ api-ключа', 'недействительный api-ключ', 'invalid api key',
               'invalid token', 'unauthorized', 'authentication failed')


def safely(db, operation, *args):
    """Incident storage must not change the result of a real job or write."""
    db.flush()
    try:
        with db.begin_nested():
            return operation(db, *args)
    except SQLAlchemyError:
        logging.getLogger(__name__).warning('Could not update notification incident')
        return None


def incident_id(kind, store_id='', user_id=''):
    return str(uuid5(NAMESPACE_URL, 'wb-assistant:notification:' +
                     json.dumps([kind, store_id, user_id], ensure_ascii=False)))


def _put(db, key, title, message, severity, store_id='', user_id='', *, touch=False, historical=False):
    """Atomic upsert. Acknowledgement and Telegram delivery survive repeats."""
    kind = (HISTORY if historical else ACTIVE) + key
    table = Notification.__table__
    insert = pg_insert if db.get_bind().dialect.name == 'postgresql' else sqlite_insert
    values = dict(id=incident_id(kind, store_id, user_id), kind=kind, title=title[:200],
                  message=message[:2000], severity=severity, store_id=store_id, user_id=user_id,
                  read=historical, telegram_sent=historical, created_at=now())
    stmt = insert(table).values(**values)
    changed = or_(table.c.title != stmt.excluded.title, table.c.message != stmt.excluded.message,
                  table.c.severity != stmt.excluded.severity)
    fields = {name: getattr(stmt.excluded, name) for name in ('title', 'message', 'severity', 'created_at')}
    # Escalation reopens the unread marker but never resends an already
    # delivered critical alert for this same unresolved incident.
    fields['read'] = case((table.c.severity != stmt.excluded.severity, historical), else_=table.c.read)
    db.execute(stmt.on_conflict_do_update(index_elements=[table.c.id], set_=fields,
                                        where=True if touch else changed))


def report_incident(db, key, title, message, severity='warning', store_id='', user_id='', *, touch=False):
    _put(db, key, title, message, severity, store_id, user_id, touch=touch)


def resolve_incident(db, key, store_id='', user_id=''):
    # Archive the episode atomically, freeing the deterministic active ID for
    # a genuinely new occurrence. No table references notification IDs.
    # Preserve the last failure timestamp, not an invented recovery timestamp.
    kind = ACTIVE + key
    table = Notification.__table__
    db.execute(table.update().where(table.c.id == incident_id(kind, store_id, user_id),
                                    table.c.kind == kind)
               .values(id=str(uuid4()), kind=RESOLVED + key, read=True, telegram_sent=True))


def _status_code(error):
    response = getattr(error, 'response', None)
    return getattr(response, 'status_code', None) or getattr(error, 'status_code', None)


def is_access_error(error, detail=''):
    detail = str(detail or error or '').lower()
    return (_status_code(error) in (401, 403)
            or bool(re.search(r'\bhttp\s+(401|403)\b', detail))
            or any(s in detail for s in AUTH_ERRORS))


def is_connection_error(error, detail):
    detail = str(detail or error or '').lower()
    return (_status_code(error) in (500, 502, 503, 504)
            or bool(re.search(r'\bhttp\s+(500|502|503|504)\b', detail))
            or 'не удалось установить соединение' in detail
            or 'ошибка соединения' in detail)


def publication_access_outcome(db, store_id, status, error=None):
    """Observe a real automatic write, never infer write access from a read."""
    from .publication_errors import PublicationError
    if isinstance(error, PublicationError) and not error.retryable and error.outcome in ('not_sent', 'rejected') and is_access_error(error):
        report_incident(db, 'publication_access', 'Маркетплейс отклонил публикацию',
                        'API не разрешил отправить ответ. Проверьте ключ и права публикации.',
                        'error', store_id)
    elif error is None and status in ('published', 'answer_pending'):
        resolve_incident(db, 'publication_access', store_id)


def job_outcome(db, job, store_id, error=None):
    """Queued retries are quiet; surface an exhausted operation only once."""
    if job.status not in ('failed', 'completed') or job.cancel_requested:
        return
    kind = job.kind
    result = job.result or {}
    key = 'job:' + kind
    label = OPERATIONS.get(kind, 'Фоновое задание')
    if job.status == 'failed':
        detail = str(result.get('detail') or error or result.get('message') or '').lower()
        # Interactive single-answer failures are already visible to the
        # requesting user. Do not turn each failed draft into a global alarm.
        if kind in ('single_draft', 'single_question_draft'):
            _put(db, 'validation:' + kind, label,
                 'Подготовка отдельного ответа не завершилась. Подробности сохранены в задании.',
                 'info', store_id, touch=True, historical=True)
            return
        credentials = kind in IMPORTS | PUBLICATIONS and is_access_error(error, detail)
        if credentials:
            report_incident(db, key, 'API маркетплейса отклонил доступ',
                            label + ': проверьте подключение и разрешения API.',
                            'error', store_id, touch=True)
        elif (kind in IMPORTS | PUBLICATIONS and is_connection_error(error, detail)) or (
                kind in IMPORTS and result.get('scheduled') and import_recovery.temporary(error or detail)):
            report_incident(db, key, 'Маркетплейс недоступен',
                            label + ': соединение не восстановилось после повторных попыток.',
                            'error', store_id, touch=True)
        else:
            # Keep genuine terminal validation failures visible but quiet:
            # one warning, never Telegram, no bypass of the quality gate.
            message = ('Ответ не прошёл проверку формата. Подробности в журнале задания.'
                       if any(s in detail for s in CONTENT_ERRORS) else
                       'Автоматическое задание завершилось с ошибкой. Подробности в журнале заданий.')
            report_incident(db, key, label + ': задание не завершено',
                            message, 'warning', store_id, touch=True)
        return
    # Cancellation or a partially successful run is not proof of recovery.
    # An empty publication run has not established that write access works.
    if any(result.get(name) for name in ('failed', 'failures', 'failed_ids', 'uncertain',
                                         'blocked', 'job_error', 'auto_send_error',
                                         'retryable', 'rejected', 'warning')):
        return
    if kind == 'publication_reconcile':
        if result.get('last_error') or result.get('remote_state') != 'published':
            return
    elif kind in PUBLICATIONS and not result.get('published'):
        return
    if kind in GENERATION and not (result.get('processed') or result.get('checked') or result.get('verified')):
        return
    resolve_incident(db, key, store_id)


def database_outcome(db, healthy):
    if healthy:
        resolve_incident(db, 'database')
    else:
        report_incident(db, 'database', 'Ошибка проверки базы данных',
                        'Проверка целостности базы не пройдена. Требуется проверка сервера.', 'error')


def _track(previous, state, field, timestamp):
    key = field + '_unavailable_since'
    if state[field] == 'ok':
        return None
    # Do not let a stale heartbeat before a restart count as a continuous
    # outage. The heartbeat is normally renewed every 30 seconds.
    try:
        last = datetime.fromisoformat(previous.get('at', ''))
        current = datetime.fromisoformat(timestamp)
        continuous = timedelta(0) <= current - last <= timedelta(seconds=WORKER_GRACE_SECONDS)
    except (TypeError, ValueError):
        continuous = False
    return (previous.get(key) if continuous and previous.get(field) != 'ok' else None) or timestamp


def observe_runtime(db, state, previous=None):
    """Observe the existing scheduler heartbeat; no extra polling loop."""
    from .automation_schedule import normalize_schedule
    from .scheduled_publication import blocked_reason

    previous = previous or {}
    schedule = normalize_schedule(setting(db, 'automation_schedule', {}))
    enabled = bool(setting(db, 'assistant_enabled', True))
    timestamp = state['at']
    for field, title, message in (
        ('model', 'AI-модель недоступна', 'Локальная модель не отвечает или не сообщает доступные модели.'),
        ('scheduler', 'Планировщик недоступен', 'Фоновая очередь не может планировать задания.'),
    ):
        since = _track(previous, state, field, timestamp)
        if since:
            state[field + '_unavailable_since'] = since
        if not enabled or state[field] == 'ok':
            resolve_incident(db, field)
        elif since:
            try:
                sustained = datetime.fromisoformat(timestamp) - datetime.fromisoformat(since) >= timedelta(seconds=HEALTH_GRACE_SECONDS)
            except (TypeError, ValueError):
                sustained = False
                state[field + '_unavailable_since'] = timestamp
            if sustained:
                report_incident(db, field, title, message, 'error')
    reason = blocked_reason(db, schedule) if enabled and schedule.get('enabled') and schedule.get('publication_enabled') else ''
    if reason:
        # Intentionally selected safety/test mode is visible, but does not
        # trigger an emergency Telegram message. Never change those settings.
        severity = 'warning' if setting(db, 'test_mode', True) or setting(db, 'safe_mode', False) else 'error'
        report_incident(db, 'publication_blocked', 'Автопубликация недоступна', reason, severity)
    else:
        resolve_incident(db, 'publication_blocked')
    return state


def visible_to(user_id):
    return or_(Notification.user_id == '', Notification.user_id == user_id)


def active_items(db, user_id, *, current=None):
    items = [dict(row) for row in db.execute(select(Notification.__table__)
             .where(visible_to(user_id), Notification.kind.like(ACTIVE + '%'))
             .order_by(Notification.created_at.desc(), Notification.id)).mappings()]
    # A stopped worker cannot write its own incident. Report an actual stale
    # heartbeat at read time, without treating startup/no data as a failure.
    heartbeat = setting(db, 'worker_heartbeat', {}) or {}
    current = current or datetime.now(timezone.utc)
    try:
        last = datetime.fromisoformat(heartbeat.get('at', ''))
        offline = current - last >= timedelta(seconds=WORKER_GRACE_SECONDS)
    except (TypeError, ValueError):
        offline = False
    if offline and setting(db, 'assistant_enabled', True):
        # Last model/scheduler observations are stale too, so avoid presenting
        # them as additional independent live outages.
        items = [item for item in items if item['kind'] not in (ACTIVE + 'model', ACTIVE + 'scheduler')]
        items.insert(0, dict(id='worker-offline', kind=ACTIVE+'worker', title='Фоновый обработчик недоступен',
            message='Последний сигнал от worker получен более пяти минут назад. Проверьте сервер.',
            severity='error', user_id='', store_id='', read=True, telegram_sent=True,
            created_at=heartbeat['at']))
    return items


def snapshot(db, user_id, unread=False, *, include_history=True):
    items = active_items(db, user_id)
    history = [] if unread or not include_history else [dict(row) for row in db.execute(select(Notification.__table__)
              .where(visible_to(user_id), ~Notification.kind.like(ACTIVE + '%'))
              .order_by(Notification.created_at.desc(), Notification.id).limit(HISTORY_LIMIT)).mappings()]
    return {'active_count': len(items), 'unread': sum(not item['read'] for item in items),
            'items': [item for item in items if not unread or not item['read']],
            'history': [] if unread else history, 'history_limit': HISTORY_LIMIT}


def pending_telegram(db):
    # Old negative-review alerts and historical failures must never be
    # replayed on deployment. Only new, unresolved critical incidents qualify.
    return [dict(row) for row in db.execute(select(Notification.__table__).where(Notification.kind.like(ACTIVE + '%'),
        Notification.severity == 'error', Notification.telegram_sent == False)
        .order_by(Notification.created_at, Notification.id).limit(10)).mappings()]


def still_pending_telegram(db, incident):
    # A previous message in the same batch can take time to send. Check that
    # this incident is still active and critical before starting its send.
    return db.scalar(select(Notification.id).where(Notification.id == incident['id'],
        Notification.kind == incident['kind'], Notification.severity == 'error',
        Notification.telegram_sent == False)) is not None


def mark_telegram_sent(db, incident):
    # The scheduler can resolve an incident while a network send is awaiting.
    # Do not update or resurrect the archived episode via a stale ORM object.
    table = Notification.__table__
    db.execute(table.update().where(table.c.id == incident['id'], table.c.kind == incident['kind'])
               .values(telegram_sent=True))
