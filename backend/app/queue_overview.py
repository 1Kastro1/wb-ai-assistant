"""Small operational snapshot; no review bodies, secrets or model prompts."""
import time
import json
from datetime import datetime, timezone
from sqlalchemy import select, func
from .db import Job, StoreProfile, setting, public
from .config import DATA

LABELS = {'review_minion': 'Миньон сложных отзывов', 'review_library_audit':'Проверка отзывов и обучение шаблонов','publication_reconcile': 'Сверка отправленных ответов', 'scheduled_publication': 'Автоматическая выгрузка готовых ответов', 'products': 'Обновление товаров', 'reviews': 'Обновление отзывов', 'questions': 'Обновление вопросов',
          'drafts': 'Ответы на отзывы', 'question_drafts': 'Ответы на вопросы', 'fitment_minion': 'Миньон подбора деталей',
          'single_draft': 'Ответ на отзыв', 'single_question_draft': 'Ответ на вопрос',
          'draft_audit': 'Перепроверка черновиков', 'draft_recheck': 'Проверка правил ответа',
          'knowledge_research': 'Поиск инструкций для важных товаров',
          'wb_publish_prepare': 'Список ответов для маркетплейса',
          'wb_exclusions_audit': 'Причины исключения ответов Wildberries',
          'wb_excluded_recovery': 'Новые ответы на исключённые отзывы Wildberries',
          'wb_publish_send': 'Публикация подтверждённых ответов'}


def job_stage(kind,state):
    if kind in ('scheduled_publication','wb_publish_send','wb_publish_prepare','publication_reconcile'):return 'publication'
    if kind in ('review_library_audit','review_minion'):return 'verification'
    if kind in ('products','reviews','questions'):return 'sync'
    if kind=='draft_recheck' and not state.get('policy_regeneration') or kind=='draft_audit':return 'verification'
    return 'generation'


def retry_pending(state, timestamp):
    return (state.get('retry_at') or 0) > timestamp and state.get('wait_reason') not in (
        'idle', 'disabled', 'cadence', 'moderation')


def queue_overview(db, auth, store_id, *, all_stores=False, compact=False):
    all_stores = all_stores and auth['role'] == 'owner'
    if compact:
        from .read_cache import cached_read
        # The compact projection contains only the same authorized queue/store
        # data as the full status endpoint. Never cache permission decisions.
        key = ('queue-home-summary', auth['role'], None if all_stores else store_id, all_stores)
        return cached_read(db, key, lambda: _queue_overview(
            db, auth, store_id, all_stores=all_stores, compact=True), seconds=10)
    return _queue_overview(db, auth, store_id, all_stores=all_stores)


def _queue_overview(db, auth, store_id, *, all_stores=False, compact=False):
    timestamp = time.time()
    query = select(Job).where(Job.status.in_(('queued', 'running')), Job.cancel_requested == False)
    if auth['role'] != 'owner':
        query = query.where(Job.result['account_id'].as_string() == store_id)
    summary = {}
    if compact:
        from .queue_summary import queue_summary, sample_query
        summary = queue_summary(db, query, timestamp)
        rows = list(db.scalars(sample_query(query, timestamp)))
    else:
        from .queue_policy import queue_ordering
        rows = list(db.scalars(query.order_by((Job.status == 'running').desc(),
            (func.coalesce(Job.result['retry_at'].as_float(), 0) > timestamp), *queue_ordering())))
    stores = {s.id: s for s in db.scalars(select(StoreProfile))}
    running = [j for j in rows if j.status == 'running']
    tasks = []
    for job in rows:
        state = job.result or {}
        store = stores.get(state.get('account_id'))
        retry_at = state.get('retry_at') or 0
        retrying = retry_pending(state, timestamp)
        waiting = job.status == 'queued'
        blocker = next((j for j in running if j.id != job.id), None)
        reason = ('Повтор после временной ошибки' if retrying else
                  state.get('message', '') if waiting and retry_at > timestamp else
                  'Выполняется: ' + LABELS.get(blocker.kind, blocker.kind) if waiting and blocker else
                  'Ожидает свободного места в очереди' if waiting else 'Выполняется на сервере')
        if job.kind == 'wb_excluded_recovery':
            reason = 'Приоритет Wildberries. ' + reason
        tasks.append({'id': job.id, 'kind': job.kind, 'label': 'Обновление ответов по правилам' if state.get('policy_regeneration') else LABELS.get(job.kind, job.kind),
                      'store_id': state.get('account_id'), 'store_name': store.name if store else 'Общие задачи',
                      'provider': store.provider if store else '', 'status': job.status,
                      'stage_key': job_stage(job.kind,state), 'last_progress_at':state.get('last_progress_at'),
                      'last_served_at':state.get('last_served_at'), 'started_at':state.get('started_at'),
                      'detail':state.get('detail',''), 'progress': job.progress, 'reason': reason,
                      'retry_at': retry_at, 'retry_pending': retrying, 'wait_reason': state.get('wait_reason'),
                      'created_at': job.created_at, 'updated_at': state.get('last_progress_at') or state.get('updated_at') or state.get('last_served_at') or state.get('started_at') or job.created_at,
                      'processed': state.get('processed', state.get('checked', state.get('checkpoint', {}).get('processed', 0))),
                      'total': state.get('total'), 'message': state.get('message', ''),
                      'saved': state.get('saved') if state.get('policy_regeneration') else state.get('processed') if job.kind in ('drafts', 'question_drafts', 'single_draft', 'single_question_draft') else None,
                      'verified': state.get('verified'), 'failed': state.get('failed', 0),
                      'attention': state.get('attention', 0), 'deferred': state.get('deferred', 0),
                      'stage': 'Сверка результата отправки' if job.kind == 'publication_reconcile' else 'Отправка готовых ответов' if job.kind == 'scheduled_publication' else 'Проверка сохранённого текста' if state.get('check_only') or state.get('positive_recheck') else 'Генерация ответов' if 'draft' in job.kind else 'Синхронизация',
                      'blocking_job': blocker.id if waiting and blocker else None})
    # Only a latest failed import is an unresolved sync incident. Old failures
    # remain in history after a later successful attempt.
    incidents = []
    for sid in (stores if all_stores else [store_id]):
        for kind in ('products', 'reviews', 'questions'):
            job = db.scalar(select(Job).where(Job.kind == kind,
                Job.status != 'cancelled',
                Job.result['account_id'].as_string() == sid)
                .order_by(Job.created_at.desc(), Job.id.desc()).limit(1))
            if job and job.status in ('failed', 'interrupted'):
                incidents.append({'kind': kind, 'message': (job.result or {}).get('message', 'Сбой синхронизации'),
                                  'job_id': job.id, **({'store_id': sid, 'store_name': stores[sid].name} if all_stores else {})})
    scheduler = setting(db, 'scheduler_status', {})
    try:
        backup = json.loads((DATA / 'backups/server-status.json').read_text(encoding='utf-8'))
        backup = {key: backup.get(key) for key in ('created_at', 'name', 'size_mb', 'catalog_verified', 'restore_tested')}
    except (OSError, ValueError, TypeError):
        backup = None
    try:
        restore = json.loads((DATA / 'backups/restore-status.json').read_text(encoding='utf-8'))
        restore = {key: restore[key] for key in ('name', 'tested_at')}
    except (OSError, ValueError, TypeError, KeyError):
        restore = None
    from .generation_monitor import recent_generation
    from .pipeline_overview import overview
    from .background_health import background_health
    background = background_health(db)
    visible_stores=stores if auth['role']=='owner' else {k:v for k,v in stores.items() if k==store_id}
    return {'observed_at': datetime.now(timezone.utc).isoformat(), 'tasks': tasks, 'server_backup': backup,
            'restore_check': restore,
            'generation_window': None if all_stores else recent_generation(db, store_id), 'market_processes':overview(db,visible_stores),
            'running_jobs': len(running), 'queued_jobs': sum(j.status == 'queued' for j in rows),
            'retry_jobs': sum(retry_pending(j.result or {}, timestamp) for j in rows),
            **summary,
            'sync_incidents': incidents,
            'background_health': background,
            'needs_attention': bool(incidents or scheduler.get('state') == 'error' or background['status'] != 'ok')}

