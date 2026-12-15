from datetime import datetime, timedelta, timezone
from app.db import Session, Job, set_setting
from app.background_health import background_health
from app.server_diagnostics import resource_snapshot, queue_snapshot
from fastapi.testclient import TestClient
from app.main import app


def test_container_resource_limits_are_not_confused_with_host_ram(tmp_path):
    values = {'memory.current':'1024', 'memory.max':'max', 'cpu.max':'150000 100000'}
    data = resource_snapshot(tmp_path, read=lambda key: values.get(key, ''))
    assert data['api_container']['memory_bytes'] == 1024
    assert data['api_container']['memory_limit_bytes'] is None
    assert data['api_container']['cpu_quota_cores'] == 1.5
    assert data['data_disk']['total_bytes'] > 0


def test_queue_age_excludes_backoff_and_cancelled_jobs(client):
    current = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
    old = (current - timedelta(minutes=5)).isoformat()
    recent = (current - timedelta(minutes=2)).isoformat()
    with Session() as db:
        db.add_all([
            Job(id='due',kind='drafts',status='queued',created_at=old,result={'last_served_at':recent}),
            Job(id='deferred',kind='drafts',status='queued',created_at=old,result={'retry_at':current.timestamp()+60}),
            Job(id='cancelled',kind='drafts',status='queued',created_at=old,cancel_requested=True),
            Job(id='working',kind='drafts',status='running',created_at=old),
        ])
        db.commit()
        result = queue_snapshot(db,current)
        assert result == {'ready_jobs':1,'running_jobs':1,'deferred_jobs':1,'oldest_ready_age_seconds':120}


def test_background_requires_fresh_heartbeat_from_expected_release(client, monkeypatch):
    current = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
    monkeypatch.setenv('WB_RELEASE_SHA','a'*40)
    with Session() as db:
        heartbeat = {'at':current.isoformat(),'scheduler':'ok','model':'ok','revision':'b'*40}
        set_setting(db,'worker_heartbeat',heartbeat)
        db.commit()
        assert background_health(db,current)['status'] == 'degraded'
        heartbeat['revision'] = 'a'*40
        set_setting(db,'worker_heartbeat',heartbeat)
        db.commit()
        assert background_health(db,current)['status'] == 'ok'
        heartbeat['at'] = (current + timedelta(seconds=5)).isoformat()
        set_setting(db,'worker_heartbeat',heartbeat)
        db.commit()
        assert background_health(db,current)['status'] == 'degraded'


def test_diagnostics_are_owner_only(client):
    response = client.get('/system/diagnostics')
    assert response.status_code == 200
    assert set(response.json()) == {'observed_at','revision','resources','queue','health','request_metrics'}
    user = client.post('/users',json={'username':'diagnostic-member','display_name':'Test member',
                       'password':'temporary-password-123','position':'Менеджер WB'})
    assert user.status_code == 200
    with TestClient(app,headers={'Origin':'http://127.0.0.1:3000'}) as member:
        logged = member.post('/auth/login',json={'username':'diagnostic-member','password':'temporary-password-123'})
        member.headers['X-CSRF-Token'] = logged.json()['csrf']
        assert member.post('/auth/password',json={'current_password':'temporary-password-123',
                           'new_password':'personal-password-123'}).status_code == 200
        logged = member.post('/auth/login',json={'username':'diagnostic-member','password':'personal-password-123'})
        member.headers['X-CSRF-Token'] = logged.json()['csrf']
        assert member.get('/system/diagnostics').status_code == 403
    client.cookies.clear()
    assert client.get('/system/diagnostics').status_code == 401
