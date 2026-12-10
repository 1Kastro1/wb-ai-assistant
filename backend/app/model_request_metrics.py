"""Sanitized Ollama request timing; a transport response is not a quality verdict."""
import logging

logger = logging.getLogger(__name__)
PHASES = {'OWNER_RULES': 'owner_rules', 'REPLY_SUPERVISOR': 'supervisor',
          'FAST': 'structured', 'STANDARD': 'generation', 'REPLY_CANDIDATE': 'reply_candidate'}
OUTCOMES = {'response', 'context_limit', 'cancelled', 'timeout', 'request_error'}
REASONS = {'stop', 'length', 'load', 'unload'}


def counter(result, key):
    value = result.get(key)
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else '-'


def seconds(result, key):
    value = counter(result, key)
    return round(value / 1e9, 3) if type(value) is int else '-'


def log_request(task, context, elapsed, http_timeout, outcome, result=None, *, estimated_tokens=None):
    """Emit slow/failed attempts at WARNING, short responses at INFO.

    Never log prompts, answers, customer identifiers, model tags, URLs or
    exception strings. Ollama duration fields are nanoseconds. Missing metrics
    remain unknown rather than being presented as zero-duration work.
    """
    result = result if isinstance(result, dict) else {}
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
