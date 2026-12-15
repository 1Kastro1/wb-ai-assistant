"""Bounded, store-scoped timing summaries without buyer text or model prompts."""
from collections import Counter
from statistics import median
from math import ceil, isfinite
from sqlalchemy import select, func, case
from datetime import datetime, timedelta, timezone
from .db import Draft, Review, Job, GenerationOutcome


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
    if method in ('learned_exact_context', 'learned_equivalent_context', 'learned_positive_group'):
        return 'library'
    if method == 'exact_input_cache':
        return 'exact_cache'
    if method == 'model':
        return 'model'
    if isinstance(method, str) and method.startswith('local_'):
        return 'local'
    return 'unknown'


def timing_summary(qualities, jobs):
    measured = [value for value in qualities if isinstance(value, dict)
                and isinstance(value.get('timing'), dict) and value['timing']]
    timings = [value['timing'] for value in measured]
    verification_routes = Counter(verification_route(value) for value in measured)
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
    return timing_summary(qualities, [{'status': job.status, 'result': job.result} for job in jobs])
