import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, func
from app import main, notification_center as center
from app.db import Job, Notification, Session, setting, set_setting
from app.publication_errors import PublicationError


def test_repeated_incident_preserves_acknowledgement_and_telegram_then_archives(client):
    with Session() as db:
        center.report_incident(db, 'job:reviews', 'API недоступен', 'Ошибка доступа', 'error', 'owner')
        db.commit()
        first = center.snapshot(db, 'owner')['items'][0]
        center.mark_telegram_sent(db, first)
        db.commit()
    assert client.post('/notifications/read-all').status_code == 200
    with Session() as db:
        for i in range(10):
            center.report_incident(db, 'job:reviews', 'API недоступен', 'Ошибка доступа', 'error', 'owner', touch=True)
        db.commit()
        data = center.snapshot(db, 'owner')
        assert data['active_count'] == 1 and data['unread'] == 0
        assert data['items'][0]['id'] == first['id']
        assert data['items'][0]['telegram_sent']
        assert center.pending_telegram(db) == []
        center.resolve_incident(db, 'job:reviews', 'owner')
        db.commit()
        data = center.snapshot(db, 'owner')
        assert data['active_count'] == 0
        assert len(data['history']) == 1 and data['history'][0]['kind'] == 'resolved:job:reviews'
        center.report_incident(db, 'job:reviews', 'API недоступен', 'Ошибка доступа', 'error', 'owner')
        db.commit()
        assert center.snapshot(db, 'owner')['unread'] == 1
        assert len(center.pending_telegram(db)) == 1


def test_legacy_backlog_remains_history_and_cannot_flood_telegram(client):
    with Session() as db:
        for i in range(227):
            db.add(Notification(id='legacy-'+str(i), kind='negative_reviews', title='Негативные отзывы',
                                message='В очереди остались отзывы', severity='warning', store_id='owner'))
        db.add(Notification(id='old-error', kind='job_failed', title='Старая ошибка',
                            message='Историческое событие', severity='error'))
        db.commit()
        assert center.pending_telegram(db) == []
        count = db.scalar(select(func.count()).select_from(Notification))
    data = client.get('/notifications').json()
    assert data['active_count'] == 0 and data['unread'] == 0 and not data['items']
    assert len(data['history']) == data['history_limit'] == 100
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Notification)) == count == 228


def test_review_import_with_negative_backlog_is_quiet(client, seeded, monkeypatch):
    class Provider:
        async def sync_reviews(self, *args, **kwargs):
            return 4
    monkeypatch.setattr(main, 'provider_for', lambda store: Provider())
    with Session() as db:
        db.add(Job(id='negative-import', kind='reviews', result={'account_id': 'owner'}))
        db.commit()
    asyncio.run(main.execute_job('negative-import'))
    with Session() as db:
        assert db.get(Job, 'negative-import').status == 'completed'
        assert db.scalar(select(func.count()).select_from(Notification)) == 0


def test_actual_job_retries_are_quiet_and_success_closes_exhausted_failure(client, monkeypatch):
    fail = True
    class Provider:
        async def sync_reviews(self, *args, **kwargs):
            if fail:
                raise ValueError('wb: HTTP 403. Проверьте ключ и права доступа.')
            return 0
    monkeypatch.setattr(main, 'provider_for', lambda store: Provider())
    with Session() as db:
        db.add(Job(id='broken', kind='reviews', max_attempts=2, result={'account_id': 'owner'}))
        db.commit()
    asyncio.run(main.execute_job('broken'))
    with Session() as db:
        assert db.get(Job, 'broken').status == 'queued'
        assert center.snapshot(db, 'owner')['active_count'] == 0
    asyncio.run(main.execute_job('broken'))
    with Session() as db:
        assert db.get(Job, 'broken').status == 'failed'
        data = center.snapshot(db, 'owner')
        assert data['active_count'] == 1 and data['items'][0]['severity'] == 'error'
        center.report_incident(db, 'job:reviews', 'API другого магазина', 'Ошибка', 'error', 'other')
        db.add(Job(id='recovered', kind='reviews', result={'account_id': 'owner'}))
        db.commit()
    fail = False
    asyncio.run(main.execute_job('recovered'))
    with Session() as db:
        data = center.snapshot(db, 'owner')
        assert data['active_count'] == 1 and data['items'][0]['store_id'] == 'other'
        assert any(row['kind'] == 'resolved:job:reviews' and row['store_id'] == 'owner'
                   for row in data['history'])


def test_validation_failures_are_quiet_warnings_not_a_permission_to_publish():
    with Session() as db:
        job = Job(id='validation', kind='drafts', status='failed', cancel_requested=False,
                  result={'detail': 'Ответ должен содержать от 2 до 5000 символов'})
        center.job_outcome(db, job, 'owner')
        center.job_outcome(db, job, 'owner')
        assert center.snapshot(db, 'owner')['active_count'] == 1
        assert center.snapshot(db, 'owner')['items'][0]['severity'] == 'warning'
        assert center.pending_telegram(db) == []
        job.status, job.result = 'completed', {'processed': 1, 'failed': 1}
        center.job_outcome(db, job, 'owner')
        assert center.snapshot(db, 'owner')['active_count'] == 1
        job.result = {'processed': 1, 'failed': 0}
        center.job_outcome(db, job, 'owner')
        assert center.snapshot(db, 'owner')['active_count'] == 0


def test_publication_access_requires_real_definitive_evidence():
    with Session() as db:
        center.publication_access_outcome(db, 'owner', 'retryable',
            PublicationError('wb: HTTP 429', outcome='rejected', retryable=True))
        assert center.snapshot(db, 'owner')['active_count'] == 0
        center.publication_access_outcome(db, 'owner', 'rejected',
            PublicationError('wb: HTTP 403', outcome='rejected'))
        assert center.snapshot(db, 'owner')['active_count'] == 1
        center.publication_access_outcome(db, 'owner', 'uncertain')
        assert center.snapshot(db, 'owner')['active_count'] == 1
        center.publication_access_outcome(db, 'owner', 'answer_pending')
        assert center.snapshot(db, 'owner')['active_count'] == 0


def test_model_requires_sustained_failure_and_closes_on_recovery():
    start = datetime.now(timezone.utc)
    with Session() as db:
        previous = {}
        for seconds in (0, 30, 60, 90, 120):
            state = {'at': (start + timedelta(seconds=seconds)).isoformat(),
                     'model': 'unavailable', 'scheduler': 'ok'}
            previous = center.observe_runtime(db, state, previous)
            assert center.snapshot(db, 'owner')['active_count'] == int(seconds >= 120)
        assert len(center.pending_telegram(db)) == 1
        state = {'at': (start + timedelta(seconds=150)).isoformat(), 'model': 'ok', 'scheduler': 'ok'}
        center.observe_runtime(db, state, previous)
        assert center.snapshot(db, 'owner')['active_count'] == 0


def test_paused_publication_is_not_a_critical_telegram_alert():
    with Session() as db:
        schedule = {'enabled': True, 'publication_enabled': True, 'min_quality': 96}
        set_setting(db, 'automation_schedule', schedule)
        set_setting(db, 'safe_mode', True)
        db.flush()
        heartbeat = {'at': datetime.now(timezone.utc).isoformat(), 'model': 'ok', 'scheduler': 'ok'}
        center.observe_runtime(db, heartbeat)
        data = center.snapshot(db, 'owner')
        assert data['items'][0]['kind'] == 'incident:publication_blocked'
        assert data['items'][0]['severity'] == 'warning'
        assert center.pending_telegram(db) == []
        assert setting(db, 'automation_schedule') == schedule
        assert setting(db, 'safe_mode') is True
        set_setting(db, 'automation_schedule', {**schedule, 'publication_enabled': False})
        db.flush()
        center.observe_runtime(db, heartbeat)
        assert center.snapshot(db, 'owner')['active_count'] == 0


def test_stopped_worker_is_detected_without_a_worker_write():
    current = datetime.now(timezone.utc)
    with Session() as db:
        assert center.active_items(db, 'owner', current=current) == []
        set_setting(db, 'worker_heartbeat', {'at': (current-timedelta(minutes=6)).isoformat(),
                    'scheduler': 'ok', 'model': 'ok'})
        db.flush()
        assert center.active_items(db, 'owner', current=current)[0]['kind'] == 'incident:worker'
        assert center.pending_telegram(db) == []
        set_setting(db, 'worker_heartbeat', {'at': current.isoformat(), 'scheduler': 'ok', 'model': 'ok'})
        db.flush()
        assert center.active_items(db, 'owner', current=current) == []


def test_database_health_closes_and_personal_scope_is_preserved():
    with Session() as db:
        center.database_outcome(db, False)
        center.database_outcome(db, False)
        center.report_incident(db, 'private', 'Personal', 'Private', user_id='other')
        assert center.snapshot(db, 'owner')['active_count'] == 1
        assert center.snapshot(db, 'other')['active_count'] == 2
        center.database_outcome(db, True)
        assert center.snapshot(db, 'owner')['active_count'] == 0
        assert center.snapshot(db, 'other')['active_count'] == 1


def test_background_notification_snapshot_omits_only_history(client):
    with Session() as db:
        center.report_incident(db, 'test-active', 'Active', 'Synthetic')
        center.report_incident(db, 'test-history', 'History', 'Synthetic')
        center.resolve_incident(db, 'test-history')
        db.commit()
    full = client.get('/notifications').json()
    compact = client.get('/notifications?history=false').json()
    for key in ('items', 'active_count', 'unread', 'history_limit'):
        assert full[key] == compact[key]
    assert full['history']
    assert compact['history'] == []


def test_telegram_dispatch_is_independent_of_maintenance_lock(client, monkeypatch):
    from unittest.mock import AsyncMock

    send = AsyncMock(side_effect=(ValueError('synthetic temporary failure'), True))
    monkeypatch.setattr(main, 'send_telegram', send)
    with Session() as db:
        center.report_incident(db, 'critical', 'Проверьте ключ', 'Доступ отклонён', 'error', 'owner')
        db.commit()

    async def scenario():
        async with main.maintenance_lock:
            await asyncio.wait_for(main.scheduler_telegram(), timeout=1)
            with Session() as db:
                assert len(center.pending_telegram(db)) == 1
            await asyncio.wait_for(main.scheduler_telegram(), timeout=1)
            await asyncio.wait_for(main.scheduler_telegram(), timeout=1)

    asyncio.run(scenario())
    assert send.await_count == 2
    with Session() as db:
        assert center.pending_telegram(db) == []
        assert center.snapshot(db, 'owner')['items'][0]['telegram_sent']


def test_telegram_does_not_send_an_incident_resolved_during_the_batch(client, monkeypatch):
    from unittest.mock import AsyncMock

    with Session() as db:
        center.report_incident(db, 'first', 'Первый', 'Ошибка', 'error', 'owner')
        center.report_incident(db, 'second', 'Второй', 'Ошибка', 'error', 'other')
        db.commit()
        first, second = center.pending_telegram(db)

    async def deliver(db, text):
        with Session() as other:
            center.resolve_incident(other, second['kind'].removeprefix('incident:'), second['store_id'])
            other.commit()
        return True

    send = AsyncMock(side_effect=deliver)
    monkeypatch.setattr(main, 'send_telegram', send)
    asyncio.run(main.scheduler_telegram())
    send.assert_awaited_once()
    assert first['title'] in send.await_args.args[1]
    with Session() as db:
        assert center.pending_telegram(db) == []
