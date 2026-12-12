"""Read-only release gate; never sends a marketplace request or mutates data."""
import argparse
import json
import re
import time
from urllib.request import Request, urlopen


def read_json(origin, path):
    request = Request(origin.rstrip('/') + path, headers={'Cache-Control': 'no-cache'})
    with urlopen(request, timeout=5) as response:
        if response.status != 200:
            raise RuntimeError('Unexpected HTTP status')
        return json.load(response)


def check(origin, expected_revision='', *, read=read_json, open_url=urlopen):
    api = read(origin, '/api/health')
    if api.get('status') != 'ok' or api.get('database') != 'ok':
        raise RuntimeError('API or database is not ready')
    if expected_revision and api.get('revision') != expected_revision:
        raise RuntimeError('Served release differs from expected revision')
    background = read(origin, '/api/health/background')
    if any(background.get(key) != 'ok' for key in ('status', 'worker', 'model', 'queue')):
        raise RuntimeError('Worker, model or queue is not ready')
    if expected_revision and background.get('revision') != expected_revision:
        raise RuntimeError('Worker heartbeat does not match expected release')
    with open_url(Request(origin.rstrip('/') + '/', headers={'Cache-Control': 'no-cache'}), timeout=5) as response:
        if response.status != 200:
            raise RuntimeError('Frontend is not ready')


def wait_until_ready(origin, revision='', attempts=60, delay=2):
    if revision and not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Invalid release revision')
    for attempt in range(attempts):
        try:
            check(origin, revision)
            print('Release gate passed: frontend, API, database, worker, model and queue.')
            return
        except (OSError, ValueError, RuntimeError) as error:
            if attempt == attempts - 1:
                raise RuntimeError('Release gate failed: ' + type(error).__name__) from None
            time.sleep(delay)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', default='https://assistant.blackmindworks.com')
    parser.add_argument('--expected-release', default='')
    args = parser.parse_args()
    wait_until_ready(args.origin, args.expected_release)
