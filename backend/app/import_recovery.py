"""Bounded recovery for scheduled imports. Never used for remote writes."""
import re

import httpx

IMPORT_KINDS = ('products', 'reviews', 'questions')
BACKOFF_SECONDS = (15 * 60, 30 * 60, 60 * 60)


def enabled(schedule, kind):
    return bool(schedule.get('enabled') and schedule.get('sync_enabled', True)
                and (kind == 'products' or schedule.get(kind + '_sync_enabled',
                                                        schedule.get('sync_enabled', True))))


def temporary(error):
    # The egress guard normalizes HTTP and network errors into safe messages.
    # Do not retry arbitrary validation/decryption errors as if they were I/O.
    if isinstance(error, (TimeoutError, ConnectionError, httpx.TransportError)):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        return code in (408, 420, 429) or 500 <= code < 600
    message = str(error or '').casefold()
    return bool(re.search(r'\bhttp (?:408|420|429|5\d{2})\b', message)
                or re.match(r'^не удалось установить соединение с (?:сервером wildberries|внешним сервисом)\b',
                            message))


def delay(result, error):
    if not result.get('scheduled') or not temporary(error):
        return None
    used = int(result.get('import_recovery_attempts', 0))
    return BACKOFF_SECONDS[used] if 0 <= used < len(BACKOFF_SECONDS) else None
