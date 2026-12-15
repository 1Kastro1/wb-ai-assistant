from app.request_latency import RequestTimings


def test_latency_registry_is_bounded_and_expires_without_recording_request_data():
    now = [1000.0]
    timings = RequestTimings(capacity=4, window=60, clock=lambda: now[0])
    timings.record('/reviews/page?q=private', 5000, 200)
    timings.record('/drafts/private-id', 5000, 200)
    for elapsed, status in ((1, 200), (10, 200), (20, 200), (30, 503), (40, 403)):
        timings.record('/reviews/page', elapsed, status)
    assert timings.snapshot() == {'scope': 'api-process', 'window_seconds': 60,
        'max_samples_per_route': 4, 'routes': [{'route': '/reviews/page',
            'samples': 4, 'p50_ms': 20, 'p95_ms': 40, 'max_ms': 40,
            'errors': 2, 'server_errors': 1}]}
    now[0] += 61
    assert timings.snapshot()['routes'] == []
    timings.record('/dashboard/activity', 8, 200)
    assert [row['route'] for row in timings.snapshot()['routes']] == ['/dashboard/activity']


def test_diagnostics_reports_only_fixed_route_names(client):
    assert client.get('/reviews/facets?unused=synthetic-private-marker').status_code == 200
    response = client.get('/system/diagnostics')
    assert response.status_code == 200
    data = response.json()['request_metrics']
    assert data['scope'] == 'api-process'
    assert any(row['route'] == '/reviews/facets' for row in data['routes'])
    assert 'synthetic-private-marker' not in response.text
