"""Observe seller-side WB answer corrections; never publish or learn product facts."""
import hashlib
import time
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import literal, select

from .db import Action, Activity, Memory, Publication, Review, Setting, StoreProfile, now
from .publication_reconciliation import account_identity
from .review_context import buyer_message
from .reply_policy import analyze_customer_message, missing_complaints, semantic_reply_issues
from .safety import mask_vin

SOURCE = 'wb_external_reply_edit'
REVERSION_CONFIRM_SECONDS = 60
SHIPMENT_RULE = (
    'При отзывах о неполной комплектации и ненадлежащей упаковке учитывай обе претензии, '
    'приноси извинения за недостачу и состояние упаковки. Не подменяй эти замечания жалобой на запах. '
    'Для Wildberries до получения товара объясни возможность отказа в ПВЗ; после получения '
    'предлагай подходящий способ обращения. Точное количество и состав комплектации указывай '
    'только по подтверждённым данным конкретного товара.'
)
COVERAGE_RULE = (
    'В ответах на отзывы учитывай все существенные замечания покупателя, включая достоинства, '
    'недостатки и дополнения. Не заменяй фактическую претензию предположением. '
    'Перед отправкой проверь, что ответ относится к каждой проблеме, а сведения о товаре подтверждены.'
)


def normalized(value):
    return ' '.join((value or '').split())


def digest(value):
    return hashlib.sha256(normalized(value).encode()).hexdigest()


def seller_answer(item):
    answer = item.get('answer') if isinstance(item, dict) else None
    if not isinstance(answer, dict) or not isinstance(answer.get('text'), str):
        return ''
    # Do not learn from a rejected or pending moderation answer.
    if str(answer.get('state') or '').casefold() in (
            'rejected', 'banned', 'pending', 'answer_pending', 'reviewrequired', 'unmoderated'):
        return ''
    return mask_vin(answer['text']).strip()


def published_baselines(db, account_id, external_ids):
    """Batch read only immutable, successful publication evidence for this store."""
    result = {}
    external_ids = list(external_ids)
    for start in range(0, len(external_ids), 500):
        rows = db.execute(select(Review.wb_review_id, Publication.id, Setting.value)
            .join(Publication, Publication.review_id == Review.id)
            .join(Setting, Setting.key == literal('publication-attempt:') + Publication.id)
            .where(Review.wb_account_id == account_id, Review.marketplace == 'wb',
                   Review.wb_review_id.in_(external_ids[start:start+500]),
                   Publication.status == 'published', Publication.confirmed_at != '')).all()
        for external_id, publication_id, state in rows:
            if isinstance(state, dict) and state.get('outcome') == 'published':
                result[str(external_id)] = (publication_id, state)
    return result


def confirmed_original(row, baseline, identity):
    if not baseline or not identity:
        return ''
    _, state = baseline
    if (state.get('identity') != identity or state.get('review_id') != row.id
            or str(state.get('external_id')) != str(row.wb_review_id)
            or state.get('marketplace') != 'wb'):
        return ''
    return mask_vin(str(state.get('text') or '')).strip()


def suggestion(review, before, after):
    """Suggest only fixed behavioural rules, not claims copied from seller/buyer text."""
    if (getattr(review, 'sections', None) or {}).get('_context_pending'):
        return ''
    analysis = analyze_customer_message(buyer_message(review), review.rating)
    missing_before = set(missing_complaints(analysis, before))
    missing_after = set(missing_complaints(analysis, after))
    if not missing_before or missing_after or not missing_before - missing_after:
        return ''
    if {'MISSING_PARTS', 'PACKAGING_ISSUE'} <= set(analysis['complaints']):
        return SHIPMENT_RULE
    return COVERAGE_RULE


def propose_rule(db, rule, store_id, review_id):
    """Existing owner-only confirmation path; exact stable ID prevents duplicates."""
    if not rule:
        return ''
    from .rule_duplicates import duplicate_rule, identity
    payload = {'kind': 'REVIEW_RULE', 'scope': 'global', 'text': rule}
    candidate = Memory(**payload)
    if duplicate_rule(db, candidate):
        return ''
    for pending in db.scalars(select(Action).where(Action.kind == 'memory', Action.status == 'pending')):
        if identity(Memory(**pending.payload)) == identity(candidate):
            return pending.id
    action_id = str(uuid5(NAMESPACE_URL, SOURCE + ':' + digest(rule)))
    if db.get(Action, action_id):
        # A previously rejected/approved proposal must not reappear every sync.
        return ''
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    insert = sqlite_insert if db.get_bind().dialect.name == 'sqlite' else pg_insert
    db.execute(insert(Action).values(id=action_id, kind='memory', status='pending',
        payload=payload, created_at=now(),
        result={'source': SOURCE, 'store_id': store_id, 'review_id': review_id})
        .on_conflict_do_nothing(index_elements=['id']))
    return action_id


async def observe(db, row, product, review_context, item, baseline, identity, read_detail):
    """Return the safe displayed answer, recording a verified change at most once.

    The list alone cannot establish a changed reply. Cross-check the separate
    WB detail endpoint, preserve the last confirmed text on empty/stale reads,
    and never treat the first sync of an unrelated external answer as an edit.
    """
    incoming = seller_answer(item)
    original = confirmed_original(row, baseline, identity)
    if not original:
        return incoming
    current = row.existing_answer or original
    if not incoming:
        return current
    if normalized(incoming) == normalized(original) and normalized(current) == normalized(original):
        return current
    state_key = SOURCE + ':' + row.id
    # History may already have been imported before this feature was installed;
    # anchor the first correction to the immutable original publication, not
    # the potentially overwritten Review.existing_answer field.
    state = db.get(Setting, state_key)
    history = state.value if state and isinstance(state.value, dict) else {}
    if history.get('identity') != identity:
        history = {}
    previous = history.get('current') or original
    known = set(history.get('seen', [])) | {digest(original)}
    if digest(incoming) == digest(previous) and not history.get('pending_reversion'):
        return previous
    # Previously seen text may be a genuine manual restoration, not just a stale read.
    # Cross-check it with the detail endpoint and require a second observation.
    try:
        detail = await read_detail(row.wb_review_id)
    except (ValueError, OSError):
        # An unavailable detail read is not proof of an edit.
        return current
    if (not isinstance(detail, dict) or str(detail.get('id')) != str(row.wb_review_id)
            or digest(seller_answer(detail)) != digest(incoming)
            or str((detail.get('productDetails') or {}).get('nmId', row.product_id)) != str(row.product_id)):
        return current
    # Serialize only confirmed changes. Do not hold a row lock during HTTP.
    locked = db.scalar(select(Review).where(Review.id == row.id).with_for_update()
        .execution_options(populate_existing=True))
    if not locked or locked.wb_account_id != row.wb_account_id or locked.marketplace != 'wb':
        return current
    store = db.get(StoreProfile, locked.wb_account_id)
    if not store or account_identity(db, store) != identity:
        return current
    state = db.scalar(select(Setting).where(Setting.key == state_key).execution_options(populate_existing=True))
    history = state.value if state and isinstance(state.value, dict) else {}
    if history.get('identity') != identity:
        history = {}
    previous = history.get('current') or original
    known = set(history.get('seen', [])) | {digest(original)}
    fingerprint = digest(incoming)
    if fingerprint == digest(previous):
        if history.get('pending_reversion'):
            db.merge(Setting(key=state_key, value={key: value for key, value in history.items() if key != 'pending_reversion'}))
        return previous
    if fingerprint in known:
        pending = history.get('pending_reversion') or {}
        current_time = time.time()
        if pending.get('digest') != fingerprint or current_time - float(pending.get('first_seen', 0)) < REVERSION_CONFIRM_SECONDS:
            if pending.get('digest') != fingerprint:
                db.merge(Setting(key=state_key, value={**history, 'identity':identity, 'current':previous,
                    'seen':sorted(known), 'pending_reversion':{'digest':fingerprint, 'first_seen':current_time}}))
            return previous
    rule = suggestion(review_context, previous, incoming)
    action_id = propose_rule(db, rule, locked.wb_account_id, locked.id)
    details = {
        'event': SOURCE, 'store_id': locked.wb_account_id, 'product_id': locked.product_id,
        'before': previous, 'after': incoming, 'rule': rule, 'proposal_action_id': action_id,
        'issues_before': semantic_reply_issues(review_context, product, previous),
        'issues_after': semantic_reply_issues(review_context, product, incoming),
    }
    if rule:
        details['scope'] = 'global'
    db.add(Activity(timestamp=now(), user_id='system', username='system', method='SYNC',
        path='/drafts/external-wb-edit', status=200, entity_type='review', entity_id=locked.id,
        details=details))
    db.merge(Setting(key=state_key, value={'identity': identity, 'current': incoming,
        'seen': sorted(known | {digest(previous), digest(incoming)}), 'observed_at': now()}))
    return incoming
