from app.auth_throttle import MAX_FAILURES, WINDOW_SECONDS, login_blocked, record_failure


def test_per_account_limit_and_expiry():
    attempts = {}
    for i in range(5):
        assert not login_blocked(attempts, 'owner', 100 + i)
        record_failure(attempts, 'owner', 100 + i)
    assert login_blocked(attempts, 'owner', 105)
    assert not login_blocked(attempts, 'owner', 100 + WINDOW_SECONDS)
    assert len(attempts['owner']) == 4


def test_password_spraying_is_bounded_even_with_unique_usernames():
    attempts = {}
    for i in range(MAX_FAILURES):
        user = f'unknown-{i}'
        assert not login_blocked(attempts, user, 100)
        record_failure(attempts, user, 100)
    assert login_blocked(attempts, 'new-username', 101)
    assert not login_blocked(attempts, 'new-username', 100 + WINDOW_SECONDS)
    assert attempts == {}


def test_health_reports_only_valid_public_release_sha(client, monkeypatch):
    monkeypatch.setenv('WB_RELEASE_SHA', 'a' * 40)
    assert client.get('/health').json()['revision'] == 'a' * 40
    monkeypatch.setenv('WB_RELEASE_SHA', 'invalid')
    assert 'revision' not in client.get('/health').json()
