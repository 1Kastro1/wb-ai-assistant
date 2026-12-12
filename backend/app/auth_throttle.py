"""Bounded in-process login throttling; call while holding the login lock.

This is not a distributed limiter. The reverse proxy must also enforce a
trusted-client rate limit before a multi-instance API is deployed.
"""
WINDOW_SECONDS = 300
PER_ACCOUNT = 5
MAX_FAILURES = 200
MAX_KEYS = 4096


def login_blocked(attempts_by_user, username, now):
    """Prune every expired bucket, including usernames never used again."""
    total = 0
    for key, times in list(attempts_by_user.items()):
        valid = [t for t in times if 0 <= now - t < WINDOW_SECONDS]
        if valid:
            attempts_by_user[key] = valid
            total += len(valid)
        else:
            del attempts_by_user[key]
    return (len(attempts_by_user.get(username, ())) >= PER_ACCOUNT
            or total >= MAX_FAILURES
            or (username not in attempts_by_user and len(attempts_by_user) >= MAX_KEYS))


def record_failure(attempts_by_user, username, now):
    attempts_by_user.setdefault(username, []).append(now)
