"""Sanitized Ollama request timing; a transport response is not a quality verdict."""
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from math import isfinite

logger = logging.getLogger(__name__)
PHASES = {'OWNER_RULES': 'owner_rules', 'REPLY_SUPERVISOR': 'supervisor',
          'FAST': 'structured', 'STANDARD': 'generation', 'REPLY_CANDIDATE': 'reply_candidate'}
OUTCOMES = {'response', 'context_limit', 'cancelled', 'timeout', 'request_error', 'invalid_model_response'}
REASONS = {'stop', 'length', 'load', 'unload'}


def counter(result, key):
    value = result.get(key)
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else '-'


def seconds(result, key):
    value = counter(result, key)
    return round(value / 1e9, 3) if type(value) is int else '-'


_capture = ContextVar('reply_model_requests', default=None)


@contextmanager
def capture_requests():
    """Aggregate only numeric request metadata within one preparation task."""
    data = {'attempts': 0, 'responses': 0, 'by_phase': {}, 'elapsed_seconds': 0.0,
            'load_samples': 0, 'load_seconds': 0.0, 'prompt_samples': 0, 'prompt_tokens': 0}
    token = _capture.set(data)
    try:
        yield
    finally:
        _capture.reset(token)


def request_summary():
    data = _capture.get()
    if data is None:
        return None
    return {**data, 'by_phase': dict(data['by_phase']),
            'elapsed_seconds': round(data['elapsed_seconds'], 3),
            'load_seconds': round(data['load_seconds'], 3)}


def collect_request(task, elapsed, outcome, result):
    data = _capture.get()
    if data is None:
        return
    phase = PHASES.get(task, 'other')
    data['attempts'] += 1
    data['responses'] += int(outcome == 'response')
    data['by_phase'][phase] = data['by_phase'].get(phase, 0) + 1
    if type(elapsed) in (float, int) and isfinite(elapsed) and elapsed >= 0:
        data['elapsed_seconds'] += elapsed
    load = counter(result, 'load_duration')
    if type(load) is int:
        data['load_samples'] += 1
        data['load_seconds'] += load / 1e9
    prompt = counter(result, 'prompt_eval_count')
    if type(prompt) is int:
        data['prompt_samples'] += 1
        data['prompt_tokens'] += prompt


def log_request(task, context, elapsed, http_timeout, outcome, result=None, *, estimated_tokens=None):
    """Emit slow/failed attempts at WARNING, short responses at INFO.

    Never log prompts, answers, customer identifiers, model tags, URLs or
    exception strings. Ollama duration fields are nanoseconds. Missing metrics
    remain unknown rather than being presented as zero-duration work.
    """
    result = result if isinstance(result, dict) else {}
    collect_request(task, elapsed, outcome, result)
    reason = result.get('done_reason')
    reason = reason if isinstance(reason, str) and reason in REASONS else '-'
    level = logging.WARNING if outcome != 'response' or elapsed >= 30 else logging.INFO
    logger.log(level,
        'model_request phase=%s outcome=%s context=%s http_timeout_s=%s elapsed_s=%.3f '
        'load_s=%s prompt_tokens=%s prompt_s=%s output_tokens=%s output_s=%s total_s=%s done_reason=%s estimated_request_tokens=%s',
        PHASES.get(task, 'other'), outcome if outcome in OUTCOMES else 'other',
        context, http_timeout, elapsed, seconds(result, 'load_duration'),
        counter(result, 'prompt_eval_count'), seconds(result, 'prompt_eval_duration'),
        counter(result, 'eval_count'), seconds(result, 'eval_duration'),
        seconds(result, 'total_duration'), reason,
        counter({'estimate': estimated_tokens}, 'estimate'))
