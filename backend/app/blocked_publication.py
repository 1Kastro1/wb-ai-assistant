"""Reconcile one old, locally refused scheduled write. Never call publish here."""
import asyncio
import time
from uuid import uuid4

from sqlalchemy import select, text

from . import live_canary, scheduled_publication as queue
from .db import (Account, Action, Audit, Draft, Publication, Product, Review, Session, Setting,
                 StoreProfile, User, now, setting, set_setting)
from .pending_canary import RETIREMENT
from .publication_reconciliation import account_identity, key

LOCAL_DENIAL = 'WB WRITE заблокирован режимом безопасности'
DENIED = 'Недостаточно доказательств локального отказа. Повтор не разрешён.'
STALE = 'Параметры сверки изменились. Нужна новая проверка.'
TTL = 120


def _scope(db, review, schedule, actor_id, store_id):
    from .pending_canary import publication_fenced
    provider = review.marketplace
    if (provider not in ('wb', 'ozon') or not store_id or review.wb_account_id != store_id
            or not review.wb_review_id or review.is_answered or review.existing_answer
            or review.status not in ('draft_ready', 'manual_review')
            or not actor_id or schedule.get('publication_authorized_by') != actor_id
            or schedule.get('enabled') is not True or schedule.get('publication_enabled') is not True
            or not schedule.get('publication_authorization') or queue.blocked_reason(db, schedule)
            or (schedule.get('publication_markets') or {}).get(provider) is not True
            or live_canary.enabled() or not schedule.get('publication_review_since')
            or not queue._restore_window(review, schedule)
            or publication_fenced(db, provider, 'publish',
                                  {'id' if provider == 'wb' else 'review_id': review.wb_review_id})):
        raise ValueError(STALE)


def _binding(publication, review, draft, schedule):
    return live_canary.fingerprint([publication.id, publication.scheduled_job_id,
        schedule['publication_authorization'], schedule['publication_authorized_by'],
        schedule['publication_review_since'], review.product_id, review.text, review.sections,
        review.created_at, review.rating, review.risk, review.manual, review.safety_critical,
        draft.id, draft.revision, draft.text, draft.quality])


def _ozon_corrected_proof(db, review, draft, original, action):
    """Require independent, current evidence even if ordinary automation is off."""
    from .review_autonomy import evidence_key, independent_clear
    from .review_context import context_current
    from .services import matching_owner_rules, review_verified_facts
    quality = draft.quality or {}
    verdict = quality.get('owner_rules') or {}
    product = db.get(Product, review.product_id)
    if (not product or not action or draft.text == original.get('text')
            or any('comment_id' in item for item in (action.result or {}).get('items', []))
            or quality.get('passed') is not True or verdict.get('checked') is not True
            or verdict.get('passed') is not True or verdict.get('technical_error')
            or verdict.get('issues') or verdict.get('violations')
            or not context_current(review, draft.text, verdict)
            or not (live_canary.utc(original['updated_at']) < live_canary.utc(verdict.get('checked_at')) <= live_canary.utc(now()))):
        return False
    rules = matching_owner_rules(db, product)
    facts = review_verified_facts(db, review, product, rules)
    expected = evidence_key(review, product, rules, facts, draft.text)
    return (quality.get('delivery_evidence_key') == expected
            and independent_clear(quality.get('independent_review'), expected))


def admissible(db, publication, review, state, schedule):
    """Only the scheduler may use a fresh, exact receipt. Generic retry stays off."""
    if not schedule or publication.confirmed_at or state.get('retryable') is not False:
        return False
    try:
        receipt = setting(db, state['blocked_readback'], {})
        _scope(db, review, schedule, receipt['actor_id'], receipt['store_id'])
        draft = db.get(Draft, state['draft_id'])
        store = db.get(StoreProfile, review.wb_account_id)
        if 'corrected_revision' in receipt:
            action = db.get(Action, publication.action_id)
            audit = db.get(Audit, receipt['audit_id'])
            if (not draft or draft.revision != receipt['corrected_revision']
                    or not action or receipt['old_action'] != live_canary.fingerprint([action.payload, action.result, action.status])
                    or not audit or receipt['old_audit'] != live_canary.fingerprint([audit.timestamp, audit.host, audit.status, audit.provider, audit.operation])):
                return False
            if review.marketplace == 'ozon' and not _ozon_corrected_proof(db, review, draft, state, action):
                return False
        return bool(draft and draft.review_id == review.id and store
            and receipt['publication_id'] == publication.id
            and receipt['closed_at'] == setting(db, RETIREMENT, {}).get('closed_at')
            and state['identity'] == account_identity(db, store)
            and state['external_id'] == review.wb_review_id and state['marketplace'] == review.marketplace
            and state['review_id'] == review.id and state['action_id'] == publication.action_id
            and receipt['remote_state'] == 'absent' and 0 <= time.time() - receipt['checked_at'] <= TTL
            and receipt['binding'] == _binding(publication, review, draft, schedule)
            and state == {**receipt['attempt'], 'blocked_readback': state['blocked_readback']})
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def _candidate(db, publication_id, actor_id, store_id, *, lock=False, corrected_revision=None):
    if not all(isinstance(value, str) and value.strip() for value in (publication_id, actor_id, store_id)):
        raise ValueError(DENIED)
    try:
        return _load_candidate(db, publication_id, actor_id, store_id, lock=lock, corrected_revision=corrected_revision)
    except (AttributeError, KeyError, TypeError, IndexError, OverflowError):
        # Older JSON may predate the attempt schema. Never infer missing proof.
        raise ValueError(DENIED) from None


def _load_candidate(db, publication_id, actor_id, store_id, *, lock, corrected_revision=None):
    def get(model, pk):
        return db.get(model, pk, with_for_update=lock, populate_existing=True)

    row = get(Setting, 'automation_schedule')
    schedule = row.value if row else {}
    get(User, actor_id)
    review_id = db.scalar(select(Publication.review_id).where(Publication.id == publication_id))
    if not review_id:
        raise ValueError(DENIED)
    review = get(Review, review_id)
    pub = get(Publication, publication_id)
    if not review or not pub or pub.review_id != review.id or pub.confirmed_at or not pub.scheduled_job_id:
        raise ValueError(DENIED)
    _scope(db, review, schedule, actor_id, store_id)
    store = get(StoreProfile, store_id)
    account = get(Account, store_id)
    action = get(Action, pub.action_id)
    attempt = get(Setting, key(pub))
    if (not store or store.provider != review.marketplace or not account or not account.encrypted_token
            or not action or action.kind != 'publish' or action.status != 'needs_review'
            or not attempt or not isinstance(attempt.value, dict)):
        raise ValueError(DENIED)
    original = dict(attempt.value)
    previous = original.pop('blocked_readback', None)
    if 'blocked_readback' in attempt.value and (not isinstance(previous, str) or not previous):
        raise ValueError(DENIED)
    if previous:
        receipt = setting(db, previous, {})
        if (pub.status != 'retryable' or receipt.get('attempt') != original
                or time.time() - receipt.get('checked_at', time.time()) <= TTL):
            raise ValueError(DENIED)
    elif pub.status != 'rejected':
        raise ValueError(DENIED)
    payload, result = action.payload, action.result
    if (original.get('outcome') != 'not_sent' or original.get('last_error') != LOCAL_DENIAL
            or original.get('retryable') is not False or type(original.get('attempt_number')) is not int
            or original['attempt_number'] != 1 or not isinstance(original.get('draft_id'), str)
            or original.get('previous_action_ids') != [] or original.get('identity') != account_identity(db, store)
            or original.get('review_id') != review.id or original.get('external_id') != review.wb_review_id
            or original.get('marketplace') != review.marketplace or original.get('action_id') != action.id
            or any(k in original for k in ('comment_id', 'live_canary', 'legacy_identity_unknown',
                                          'remote_state', 'reconciled_at', 'blocked_origin'))
            or payload.get('test_mode') is not False or result.get('test_mode') is not False
            or 'live_canary' in payload or 'live_canary' in result or 'bulk_parent' in payload
            or payload.get('scheduled_job_id') != pub.scheduled_job_id
            or result.get('confirmed_by') != actor_id or len(payload.get('items', [])) != 1
            or len(result.get('items', [])) != 1 or result['items'][0].get('review_id') != review.id
            or result['items'][0].get('status') != 'rejected'):
        raise ValueError(DENIED)
    item = payload['items'][0]
    draft = get(Draft, original.get('draft_id'))
    if (not draft or draft.review_id != review.id or item.get('kind') != 'review'
            or item.get('rating') != review.rating or not draft.text.strip()
            or any(item.get(k) != original.get(k) for k in ('review_id', 'draft_id', 'revision', 'text'))
            or type(original.get('revision')) is not int or original['revision'] < 1
            or not isinstance(original.get('text'), str) or not original['text'].strip()):
        raise ValueError(DENIED)
    if corrected_revision is None:
        if original['revision'] != draft.revision or original['text'] != draft.text:
            raise ValueError(DENIED)
    else:
        # Only an explicit, newer revision that has passed the ordinary
        # quality pipeline; the old Action and attempt are still compared
        # byte for byte, and remain archived when the new Action is created.
        from .review_context import context_current
        quality = draft.quality or {}
        verdict = quality.get('owner_rules') or {}
        if (review.marketplace not in ('wb', 'ozon') or type(corrected_revision) is not int
                or draft.revision != corrected_revision or corrected_revision <= original['revision']
                or quality.get('passed') is not True or verdict.get('passed') is not True
                or verdict.get('checked') is not True
                or not context_current(review, draft.text, verdict)
                or not (live_canary.utc(original['updated_at']) < live_canary.utc(verdict.get('checked_at')) <= live_canary.utc(now()))):
            raise ValueError(DENIED)
        if review.marketplace == 'ozon' and not _ozon_corrected_proof(db, review, draft, original, action):
            raise ValueError(DENIED)
    # Legacy network audit has no action ID. Require both the attempt-specific
    # guard exception and exactly one corroborating local block in its interval.
    closed = setting(db, RETIREMENT, {}).get('closed_at')
    start, end = original.get('attempted_at'), original.get('updated_at')
    utc = live_canary.utc
    if not (utc(action.created_at) <= utc(start) <= utc(end) <= utc(result.get('confirmed_at'))
            < utc(closed) <= utc(now())):
        raise ValueError(DENIED)
    audit = db.scalars(select(Audit).where(Audit.provider == store.provider, Audit.operation == 'publish',
        Audit.timestamp.between(start, end)).limit(2)).all()
    if len(audit) != 1 or audit[0].host != 'blocked' or audit[0].status != 'BLOCKED':
        raise ValueError(DENIED)
    proof = dict(attempt=original, publication_id=pub.id, scheduled_job_id=pub.scheduled_job_id,
                 store_id=store.id, actor_id=actor_id, audit_id=audit[0].id, closed_at=closed,
                 binding=_binding(pub, review, draft, schedule), previous=previous,
                 **({'corrected_revision': corrected_revision,
                     'old_action': live_canary.fingerprint([action.payload, action.result, action.status]),
                     'old_audit': live_canary.fingerprint([audit[0].timestamp, audit[0].host, audit[0].status, audit[0].provider, audit[0].operation])}
                    if corrected_revision is not None else {}))
    return proof, pub, review, draft, schedule, store


async def reconcile_blocked(publication_id, *, actor_id, store_id, corrected_revision=None):
    """One explicit ID, no marketplace writes. Revalidate under locks after I/O."""
    with Session() as db:
        proof, _, review, _, schedule, _ = _candidate(db, publication_id, actor_id, store_id, corrected_revision=corrected_revision)
        db.commit()
        try:
            await asyncio.wait_for(live_canary.remote_preflight(db, review,
                review_since=schedule['publication_review_since']), timeout=25)
        except (ValueError, TimeoutError, AttributeError, TypeError, KeyError):
            raise ValueError('Маркетплейс не подтвердил точный отзыв без ответа. Повтор не разрешён.') from None
        checked_at = time.time()
    with Session() as db:
        if db.get_bind().dialect.name == 'sqlite':
            db.execute(text('BEGIN IMMEDIATE'))
        current, pub, review, draft, schedule, store = _candidate(db, publication_id, actor_id, store_id, lock=True, corrected_revision=corrected_revision)
        if current != proof:
            raise ValueError(STALE)
        receipt = 'blocked-publication-readback:' + str(uuid4())
        db.add(Setting(key=receipt, value={**proof, 'checked_at': checked_at, 'remote_state': 'absent'}))
        set_setting(db, key(pub), {**proof['attempt'], 'blocked_readback': receipt})
        pub.status = 'retryable'
        if not review.manual:
            review.status = 'draft_ready'
        db.flush()
        if reason := queue.eligibility_reason(db, review, draft, schedule):
            raise ValueError(reason)
        if not db.scalar(queue.candidate_query(store_id, schedule).where(Review.id == review.id)):
            raise ValueError(STALE)
        queue.enqueue(db, dict(schedule), store, time.time(), target={review.id: draft.revision})
        db.commit()
        return {'status': 'queued', 'publication_id': publication_id, 'review_id': review.id}
