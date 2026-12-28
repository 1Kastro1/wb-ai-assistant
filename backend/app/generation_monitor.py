"""Bounded, store-scoped timing summaries without buyer text or model prompts."""
from collections import Counter
from statistics import median, mean
from math import ceil, isfinite
from sqlalchemy import select, func, case
from datetime import datetime, timedelta, timezone
from .db import Draft, Review, Job, GenerationOutcome, setting


def recent_generation(db, store_id, minutes=30):
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    # Old outcomes deliberately have no timestamp: no invented historical rate.
    saved, verified = db.execute(select(func.count(func.distinct(GenerationOutcome.review_id)), func.count(func.distinct(case((Draft.quality_passed == True, GenerationOutcome.review_id), else_=None))))
        .select_from(GenerationOutcome).join(Review, Review.id == GenerationOutcome.review_id)
        .outerjoin(Draft, Draft.review_id == Review.id)
        .where(GenerationOutcome.created_at >= cutoff, Review.wb_account_id == store_id,
               GenerationOutcome.category == 'generated')).one()
    return {'window_minutes': minutes, 'saved': saved or 0, 'verified': verified or 0,
            'saved_per_minute': round((saved or 0) / minutes, 2)}

GENERATION_KINDS = ('drafts', 'question_drafts', 'single_draft', 'single_question_draft')


def valid_seconds(value, positive=False):
    return (type(value) in (int, float) and isfinite(value)
            and (value > 0 if positive else value >= 0))


def phase_stats(values):
    values = sorted(values)
    return {'samples': len(values),
            'p50_seconds': round(median(values), 2) if values else None,
            'p95_seconds': round(values[ceil(len(values) * .95) - 1], 2) if values else None}


def verification_route(quality):
    """Describe the stored final rule verdict, not a count of model requests."""
    from .rule_execution import complete_verdict
    proof = quality.get('owner_rules')
    if not isinstance(proof, dict) or not proof:
        return 'unknown'
    if quality.get('passed') is not True or not complete_verdict(proof):
        return 'unconfirmed'
    method = proof.get('verification_method')
    if method in ('learned_exact_context', 'learned_equivalent_context', 'learned_positive_group', 'learned_scoped_exact_context'):
        return 'library'
    if method == 'exact_input_cache':
        return 'exact_cache'
    if method == 'model':
        return 'model'
    if isinstance(method, str) and method.startswith('local_'):
        return 'local'
    return 'unknown'


def valid_count(value):
    return type(value) is int and value >= 0


def request_totals(timings):
    """Summarize actual recorded requests, not inferred calls from reply routes."""
    rows = [value['model_requests'] for value in timings
            if isinstance(value.get('model_requests'), dict)
            and valid_count(value['model_requests'].get('attempts'))]
    if not rows:
        return None
    result = {'sample_drafts': len(rows), 'attempts': 0, 'without_requests': 0,
              'responses': 0, 'repeat_generation_requests': 0, 'load_samples': 0,
              'load_seconds': None, 'prompt_samples': 0, 'prompt_tokens': None}
    loads, prompts = [], []
    for row in rows:
        result['attempts'] += row['attempts']
        result['without_requests'] += int(row['attempts'] == 0)
        if valid_count(row.get('responses')):
            result['responses'] += min(row['responses'], row['attempts'])
        phases = row.get('by_phase')
        if isinstance(phases, dict):
            generation = sum(phases[k] for k in ('generation', 'reply_candidate')
                             if valid_count(phases.get(k)))
            result['repeat_generation_requests'] += max(0, generation - 1)
        if valid_count(row.get('load_samples')) and row['load_samples'] and valid_seconds(row.get('load_seconds')):
            result['load_samples'] += row['load_samples']
            loads.append(row['load_seconds'])
        if valid_count(row.get('prompt_samples')) and row['prompt_samples'] and valid_count(row.get('prompt_tokens')):
            result['prompt_samples'] += row['prompt_samples']
            prompts.append(row['prompt_tokens'])
    result['load_seconds'] = round(sum(loads), 2) if loads else None
    result['prompt_tokens'] = sum(prompts) if prompts else None
    return result


def timing_summary(qualities, jobs):
    measured = [value for value in qualities if isinstance(value, dict)
                and isinstance(value.get('timing'), dict) and value['timing']]
    timings = [value['timing'] for value in measured]
    verification_routes = Counter(verification_route(value) for value in measured)
    initial = [value['initial_text_accepted'] for value in timings
               if type(value.get('initial_text_accepted')) is bool]
    routes = Counter(value.get('route', 'rules') for value in timings
                     if isinstance(value.get('route', 'rules'), str))
    reasons = Counter(value['fallback_reason'] for value in timings
                      if isinstance(value.get('fallback_reason'), str) and value['fallback_reason'])
    job_timings = [(item.get('result') or {}).get('timing', {}) for item in jobs
                   if isinstance(item.get('result') or {}, dict)]
    queues = [value['queue_seconds'] for value in job_timings if isinstance(value, dict)
              and valid_seconds(value.get('queue_seconds'))]
    totals = [value['total_seconds'] for value in timings if valid_seconds(value.get('total_seconds'))]
    checks = [(value.get('owner_rules') or {}).get('verification_seconds') for value in qualities
              if isinstance(value, dict) and isinstance(value.get('owner_rules') or {}, dict)]
    checks = [value for value in checks if valid_seconds(value)]
    model_times = [value['model_seconds'] for value in timings
                   if valid_seconds(value.get('model_seconds'), positive=True)]
    phases = {key: phase_stats(values) for key, values in
              [('reply', totals), ('queue', queues), ('verification', checks), ('model', model_times)]}
    return {'measured_drafts': len(timings), 'sample_jobs': len(jobs),
            'median_reply_seconds': phases['reply']['p50_seconds'],
            'mean_reply_seconds': round(mean(totals), 2) if totals else None,
            'model_requests': request_totals(timings),
            'initial_text': {'samples': len(initial), 'accepted': sum(initial)},
            'median_queue_seconds': phases['queue']['p50_seconds'],
            'median_verification_seconds': phases['verification']['p50_seconds'],
            'verification_samples': phases['verification']['samples'],
            'median_model_seconds': phases['model']['p50_seconds'],
            'model_samples': phases['model']['samples'],
            'phase_stats': phases,
            'failed_jobs': sum(item.get('status') == 'failed' for item in jobs),
            'routes': dict(routes), 'verification_routes': dict(verification_routes),
            'fallback_reasons': dict(reasons)}


def generation_metrics(db, store_id):
    qualities = list(db.scalars(select(Draft.quality).join(Review, Review.id == Draft.review_id)
                               .where(Review.wb_account_id == store_id)
                               .order_by(Review.created_at.desc()).limit(500)))
    jobs = list(db.scalars(select(Job).where(Job.kind.in_(GENERATION_KINDS),
                                           Job.result['account_id'].as_string() == store_id)
                          .order_by(Job.created_at.desc()).limit(200)))
    result = timing_summary(qualities, [{'status': job.status, 'result': job.result} for job in jobs])
    result['recent_generation'] = recent_generation(db, store_id, minutes=60)
    # This is the age of an eligible queued job, not the age of a customer
    # review. Continuous background repair jobs are intentionally excluded.
    current = datetime.now(timezone.utc)
    count, oldest = db.execute(select(func.count(Job.id), func.min(Job.created_at)).where(
        Job.kind.in_(GENERATION_KINDS), Job.status == 'queued', Job.cancel_requested == False,
        Job.result['account_id'].as_string() == store_id,
        func.coalesce(Job.result['retry_at'].as_float(), 0) <= current.timestamp())).one()
    age = None
    if oldest:
        try:
            created = datetime.fromisoformat(oldest.replace('Z', '+00:00'))
            if created.tzinfo is not None:
                seconds = (current - created).total_seconds()
                age = round(seconds, 2) if seconds >= 0 else None
        except (ValueError, TypeError):
            pass
    result['ready_queue'] = {'jobs': count, 'oldest_age_seconds': age}
    # Reuse the existing store-specific aggregate edit counters; not an error
    # rate or a count of unique drafts. Legacy mixed counters are not included.
    result['manual_edits'] = {}
    for actor, prefix in (('owner', 'learned_owner_edit_preferences_v2:'),
                          ('staff', 'learned_staff_edit_preferences_v2:')):
        data = setting(db, prefix + store_id, None)
        value = data.get('edit_count') if isinstance(data, dict) else None
        result['manual_edits'][actor] = value if valid_count(value) else None
    return result
