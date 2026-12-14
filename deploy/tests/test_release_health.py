import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('release_health', Path(__file__).parents[1] / 'check_release_health.py')
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)


class Response:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.api = {'status': 'ok', 'database': 'ok', 'revision': 'a' * 40}
        self.background = dict.fromkeys(('status', 'worker', 'model', 'queue'), 'ok')
        self.background['revision'] = 'a' * 40

    def check(self, revision='a' * 40):
        health.check('http://127.0.0.1:3100', revision,
                     read=lambda origin, path: self.background if path.endswith('/background') else self.api,
                     open_url=lambda *args, **kwargs: Response())

    def test_healthy_matching_release(self):
        self.check()

    def test_wrong_release_is_not_accepted(self):
        with self.assertRaises(RuntimeError):
            self.check('b' * 40)

    def test_background_failure_prevents_success(self):
        for field in ('worker', 'model', 'queue'):
            self.background[field] = 'unavailable'
            with self.assertRaises(RuntimeError):
                self.check()
            self.background[field] = 'ok'

    def test_database_failure_prevents_success(self):
        self.api['database'] = 'failed'
        with self.assertRaises(RuntimeError):
            self.check()

    def test_old_worker_heartbeat_cannot_approve_new_release(self):
        self.background['revision'] = 'b' * 40
        with self.assertRaises(RuntimeError):
            self.check()
        self.background.pop('revision')
        with self.assertRaises(RuntimeError):
            self.check()
