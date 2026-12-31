import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from app import main
from app.db import Session, setting, set_setting


def run_ticks(monkeypatch, count, enqueue, maintenance):
    observed = []
    sleep = asyncio.sleep

    async def tick(seconds):
        assert seconds == 30
        await sleep(0)
        if len(observed) == count:
            raise asyncio.CancelledError
        with Session() as db:
            observed.append(setting(db, 'worker_heartbeat'))

    dispatch = AsyncMock()
    monkeypatch.setattr(main.asyncio, 'sleep', tick)
    monkeypatch.setattr(main, 'queue_scheduled_jobs', enqueue)
    monkeypatch.setattr(main, 'scheduler_maintenance', maintenance)
    monkeypatch.setattr(main, 'run_job_queue', dispatch)
    monkeypatch.setattr(main.ollama, 'health_check', AsyncMock(return_value={'models': ['test']}))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main.scheduler_loop())
    with Session() as db:
        observed.append(setting(db, 'worker_heartbeat'))
    assert enqueue.call_count == count
    return observed, dispatch.await_count


@pytest.mark.parametrize('failed_key', ['worker_heartbeat', 'scheduler_status'])
def test_observation_failure_rolls_back_until_next_regular_tick(monkeypatch, caplog, failed_key):
    previous = {'at': '2020-01-01T00:00:00+00:00', 'scheduler': 'ok', 'model': 'ok'}
    with Session.begin() as db:
        set_setting(db, 'worker_heartbeat', previous)

    def fail_once(db, key, value):
        set_setting(db, key, value)
        if key == failed_key:
            db.flush()
            monkeypatch.setattr(main, 'set_setting', set_setting)
            raise RuntimeError('private-database-detail')

    monkeypatch.setattr(main, 'set_setting', fail_once)
    failed_enqueue = failed_key == 'scheduler_status'
    enqueue = Mock(side_effect=[ValueError('private-queue-detail') if failed_enqueue else None, None])
    states, dispatched = run_ticks(monkeypatch, 2, enqueue, AsyncMock())
    assert states[:2] == [previous, previous]
    assert states[2]['scheduler'] == states[2]['model'] == 'ok'
    assert states[2]['at'] != previous['at']
    assert dispatched == (1 if failed_enqueue else 2)
    with Session() as db:
        assert setting(db, 'scheduler_status') is None
    assert 'Scheduler heartbeat failed: RuntimeError' in caplog.text
    assert 'private-' not in caplog.text


def test_failed_maintenance_is_reported_once_and_replaced(monkeypatch, caplog):
    maintenance = AsyncMock(side_effect=[ValueError('private-maintenance-detail'), None])
    states, dispatched = run_ticks(monkeypatch, 3, Mock(), maintenance)
    assert [state['scheduler'] for state in states[1:]] == ['ok', 'error', 'ok']
    assert maintenance.await_count == dispatched == 2
    assert caplog.text.count('Scheduler tick failed: ValueError') == 1
    assert 'private-' not in caplog.text
