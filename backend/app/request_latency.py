"""Bounded process-local timings of fixed read routes; no request payloads."""
import math
import time
from collections import defaultdict, deque
from threading import Lock


ROUTES = frozenset((
    '/system/status', '/system/queue-page', '/system/diagnostics',
    '/dashboard/activity', '/dashboard/incoming', '/analytics',
    '/analytics/marketplaces', '/quality-report', '/generation/metrics',
    '/reviews/page', '/reviews/facets', '/reviews/counts',
    '/questions/page', '/questions/stats', '/products/page',
    '/jobs', '/sync/status', '/auto-replies/status', '/notifications',
    '/stores', '/actions', '/security', '/registration-requests',
))


class RequestTimings:
    def __init__(self, *, capacity=256, window=900, clock=time.monotonic):
        self.capacity = capacity
        self.window = window
        self.clock = clock
        self.samples = defaultdict(lambda: deque(maxlen=capacity))
        self.lock = Lock()

    def record(self, route, elapsed_ms, status):
        if route not in ROUTES or not math.isfinite(elapsed_ms) or elapsed_ms < 0:
            return
        with self.lock:
            self.samples[route].append((self.clock(), elapsed_ms, status))

    def snapshot(self):
        with self.lock:
            cutoff = self.clock() - self.window
            recent = {route: [sample for sample in samples if sample[0] >= cutoff]
                      for route, samples in self.samples.items()}
        rows = []
        for route, samples in recent.items():
            if not samples:
                continue
            values = sorted(sample[1] for sample in samples)
            count = len(values)
            rows.append({'route': route, 'samples': count,
                'p50_ms': round(values[math.ceil(count * .50) - 1], 1),
                'p95_ms': round(values[math.ceil(count * .95) - 1], 1),
                'max_ms': round(values[-1], 1),
                'errors': sum(sample[2] >= 400 for sample in samples),
                'server_errors': sum(sample[2] >= 500 for sample in samples)})
        return {'scope': 'api-process', 'window_seconds': self.window,
                'max_samples_per_route': self.capacity,
                'routes': sorted(rows, key=lambda row: (-row['p95_ms'], row['route']))}


request_timings = RequestTimings()
