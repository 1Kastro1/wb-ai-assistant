"""Read-only, store-scoped, bounded-cardinality review pipeline diagnostics.

A recorded text/quality flag is not an authorization or current proof of
publication eligibility. No model calls, network requests or queue mutations.
"""
from datetime import datetime, timezone
from sqlalchemy import and_, case, func, or_, select
from prometheus_client import CollectorRegistry, Gauge, generate_latest, CONTENT_TYPE_LATEST
from .db import Account, Draft, Publication, Review, ReviewLibraryAuditRow, StoreProfile, setting
from .read_cache import cached_read

MARKETS = ('wb','ozon','yandex')
STATES = ('sent_confirmed','answered_other','publication_conflict','moderation','sending',
          'publication_retry','verification_retry','technical','no_draft','checking',
          'stored_pass','attention')
RATINGS = ('1','2','3','4','5','other')


def snapshot(db, store_id):
    return cached_read(db, ('autonomy-diagnostics-v1', store_id),
                       lambda: _snapshot(db, store_id), seconds=30)


def _snapshot(db, store_id, current=None):
    from .attention_queue import automatic_publication, publication_schedule
    from .background_health import background_health
    from .review_autonomy import enabled
    current = current or datetime.now(timezone.utc)
    ts = current.timestamp()
    audit = ReviewLibraryAuditRow
    # Match the durable minion row and the exact saved draft revision. Old
    # failures must not mark a newer revision as still waiting for a retry.
    deferred = and_(audit.retry_at > ts,
        or_(audit.status == 'retry', and_(audit.status == 'technical_attention',
            audit.verification_progress['_autonomy_deferred'].as_boolean() == True)))
    retry_join = and_(audit.review_id == Review.id,
        audit.job_id == 'review_minion:' + Review.wb_account_id,
        audit.verification_progress['_minion_revision'].as_integer() == Draft.revision)
    # Mutually exclusive states, not overlapping counters. Confirmed delivery
    # requires a publication record AND an observed answered flag.
    state = case(
        (and_(Review.is_answered == True, Publication.status == 'published', Publication.confirmed_at != ''), 'sent_confirmed'),
        (Review.is_answered == True, 'answered_other'),
        (Publication.status.in_(('uncertain','mismatch','rejected','published')), 'publication_conflict'),
        (Publication.status == 'answer_pending', 'moderation'),
        (Review.status == 'publishing', 'sending'),
        (Publication.status == 'retryable', 'publication_retry'),
        (deferred, 'verification_retry'),
        (Draft.id.is_(None), 'no_draft'),
        (Draft.quality_technical == True, 'technical'),
        (Draft.quality_pending == True, 'checking'),
        (and_(Draft.quality_passed == True, Draft.quality_attention == False), 'stored_pass'),
        else_='attention').label('state')
    rating = case((Review.rating.between(1,5), Review.rating), else_=0).label('rating')
    query = select(Review.marketplace.label('market'), rating, state, func.count().label('count')
        ).select_from(Review).outerjoin(Draft, Draft.review_id == Review.id
        ).outerjoin(Publication, Publication.review_id == Review.id
        ).outerjoin(audit, retry_join).where(Review.wb_account_id == store_id,
            Review.marketplace.in_(MARKETS)).group_by(Review.marketplace, rating, state)
    counts = {key:0 for key in STATES}
    by_rating = {value:{key:0 for key in STATES} for value in RATINGS}
    by_market = {value:{key:0 for key in STATES} for value in MARKETS}
    for market, stars, status, number in db.execute(query):
        label = str(stars) if stars else 'other'
        counts[status] += number
        by_rating[label][status] += number
        by_market[market][status] += number
    total = sum(counts.values())
    answered = counts['sent_confirmed'] + counts['answered_other']
    pending = total - answered
    schedule, block = publication_schedule(db)
    store = db.get(StoreProfile, store_id)
    provider = store.provider if store and store.provider in MARKETS else None
    connected = bool(store and db.get(Account,store.id))
    health = background_health(db,current)
    return {
        'observed_at': current.isoformat(), 'provider':provider, 'total':total,
        'answered':answered, 'unanswered':pending,
        'counts':counts, 'by_rating':by_rating, 'by_market':by_market,
        'mode': {
            'autonomous_configured':bool(schedule.get('autonomous_reviews')),
            'autonomous_active':bool(provider and enabled(schedule,provider) and setting(db,'assistant_enabled',True)),
            'connected':connected,
            'publication_high_enabled':bool(connected and provider and automatic_publication(schedule,provider,rating=5)),
            'publication_low_enabled':bool(connected and provider and automatic_publication(schedule,provider,rating=1)),
            'publication_block':block,
        },
        'health': {key:health[key] for key in ('worker','model','queue','status')},
        'note':'Сохранённая положительная оценка черновика не гарантирует допуск к отправке. '
               'Ответ без подтверждения не приписывается ассистенту. '
               'Показаны все импортированные отзывы выбранного магазина, включая недоступные для отправки.',
    }


def exposition(data):
    # Fresh registry per request; no global/process labels, user IDs,
    # account IDs, raw model errors, credentials or customer content.
    registry = CollectorRegistry()
    counts = Gauge('wb_assistant_reviews','Imported reviews by observed pipeline state',
                   ['state'],registry=registry)
    stars = Gauge('wb_assistant_reviews_by_rating','Imported reviews by rating and observed state',
                  ['rating','state'],registry=registry)
    for state in STATES:
        counts.labels(state=state).set(data['counts'][state])
        for rating in RATINGS:
            stars.labels(rating=rating,state=state).set(data['by_rating'][rating][state])
    health = Gauge('wb_assistant_component_healthy','Shared background component health',
                   ['component'],registry=registry)
    for component in ('worker','model','queue'):
        health.labels(component=component).set(int(data['health'][component]=='ok'))
    mode = Gauge('wb_assistant_review_mode_enabled','Selected store configuration indicators',
                 ['mode'],registry=registry)
    for flag in ('autonomous_configured','autonomous_active','connected','publication_high_enabled','publication_low_enabled'):
        mode.labels(mode=flag).set(int(data['mode'][flag]))
    return generate_latest(registry), CONTENT_TYPE_LATEST
