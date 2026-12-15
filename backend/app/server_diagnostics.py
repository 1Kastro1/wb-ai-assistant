"""Owner-only, read-only resource diagnostics; no secrets, paths or review bodies."""
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import case, func, select

from .background_health import background_health
from .config import DATA
from .db import Job
from .read_cache import cached_read
from .request_latency import request_timings


CGROUP = Path('/sys/fs/cgroup')


def read_cgroup(name):
    try:
        return (CGROUP / name).read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return ''


def number(value):
    return int(value) if re.fullmatch(r'[0-9]{1,20}', value or '') else None


def resource_snapshot(data_path=DATA, read=read_cgroup):
    try:
        usage = shutil.disk_usage(data_path)
        disk = {'total_bytes': usage.total, 'free_bytes': usage.free}
    except OSError:
        disk = {'total_bytes': None, 'free_bytes': None}
    try:
        visible_cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        visible_cpus = os.cpu_count()

    # Cgroup v2 reports the application container, not the entire VPS or
    # Ollama. On unsupported platforms leave those measurements unknown.
    current = number(read('memory.current'))
    limit = number(read('memory.max'))
    quota = None
    cpu_max = read('cpu.max').split()
    if len(cpu_max) == 2:
        amount, period = map(number, cpu_max)
        if amount is not None and period:
            quota = round(amount / period, 2)
    return {
        'data_disk': disk,
        'api_container': {'memory_bytes': current, 'memory_limit_bytes': limit,
                          'visible_cpus': visible_cpus, 'cpu_quota_cores': quota},
    }


def seconds_since(value, current):
    try:
        parsed = datetime.fromisoformat(value)
        seconds = (current - parsed).total_seconds()
    except (TypeError, ValueError):
        return None
    return round(seconds) if seconds >= 0 else None


def queue_snapshot(db, current):
    active = Job.cancel_requested == False
    due = (Job.status == 'queued') & active & (
        func.coalesce(Job.result['retry_at'].as_float(), 0) <= current.timestamp())
    last_served = func.coalesce(Job.result['last_served_at'].as_string(), Job.created_at)
    count, oldest, running, deferred = db.execute(select(
        func.sum(case((due, 1), else_=0)),
        func.min(case((due, last_served))),
        func.sum(case((Job.status == 'running', 1), else_=0)),
        func.sum(case(((Job.status == 'queued') &
            (func.coalesce(Job.result['retry_at'].as_float(), 0) > current.timestamp()), 1), else_=0))
    ).select_from(Job).where(active, Job.status.in_(('queued', 'running')))).one()
    return {'ready_jobs': count or 0, 'running_jobs': running or 0, 'deferred_jobs': deferred or 0,
            'oldest_ready_age_seconds': seconds_since(oldest, current) if count else None}


def snapshot(db, current=None):
    current = current or datetime.now(timezone.utc)
    release = os.environ.get('WB_RELEASE_SHA', '')
    return {
        'observed_at': current.isoformat(),
        'revision': release if re.fullmatch(r'[0-9a-f]{40}', release) else None,
        'resources': resource_snapshot(),
        'queue': queue_snapshot(db, current),
        'health': background_health(db, current),
    }


def diagnostics_router(owner, database):
    router = APIRouter(prefix='/system', tags=['operations'])

    @router.get('/diagnostics')
    def diagnostics(auth: dict = Depends(owner), db=Depends(database)):
        return {**cached_read(db, ('server-diagnostics-v1',), lambda: snapshot(db), seconds=5),
                'request_metrics': request_timings.snapshot()}

    return router
