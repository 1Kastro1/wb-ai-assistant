"""Opt-in autonomous review processing. No change to deployment or publish consent."""
from .db import setting

MARKETS = ('wb', 'ozon', 'yandex')
EVIDENCE_STALE = 'Ответ ожидает повторной проверки по актуальным сведениям о товаре и правилам.'
CONTENT_STALE = 'Ответ не прошёл актуальную проверку содержания; требуется автоматическое исправление.'
INDEPENDENT_REQUIRED = 'Ответ ожидает независимой проверки.'


def enabled(schedule, provider=None):
    """Preparation can continue during a publication pause; the send gate cannot."""
    return bool(schedule.get('autonomous_reviews') and schedule.get('enabled')
                and schedule.get('drafts_enabled')
                and (provider is None or provider in MARKETS
                     and (schedule.get('publication_markets') or {}).get(provider, True)))


def active(db, provider=None):
    return enabled(setting(db, 'automation_schedule', {}), provider) and bool(
        setting(db, 'assistant_enabled', True))


def evidence_key(review, product, rules, facts, answer):
    from .rule_execution import verification_key
    return verification_key(answer, review, product, rules, facts)


def simple_certified(review, product, rules, answer):
    from .rule_execution import verified_positive_reply
    return verified_positive_reply(answer, review, rules, product=product)


def record_evidence(quality, review, product, rules, facts, answer):
    proof = quality.get('owner_rules') or {}
    if (quality.get('passed') is True and proof.get('passed') is True
            and proof.get('checked') is True and not proof.get('technical_error')
            and not proof.get('issues') and not proof.get('violations')):
        quality['delivery_evidence_key'] = evidence_key(review, product, rules, facts, answer)
    else:
        quality.pop('delivery_evidence_key', None)
    return quality


def delivery_issue(review, product, draft, rules, facts, schedule):
    if not enabled(schedule, review.marketplace):
        return ''
    if simple_certified(review, product, rules, draft.text):
        return ''
    key = evidence_key(review, product, rules, facts, draft.text)
    if (draft.quality or {}).get('delivery_evidence_key') != key:
        return EVIDENCE_STALE
    if needs_independent(review, product, rules, draft.text) and not independent_clear(
            (draft.quality or {}).get('independent_review'), key):
        return INDEPENDENT_REQUIRED
    return ''


def retry_delay(round_number):
    """A temporary outage is revisited slowly, without monopolising the worker."""
    return min(6 * 3600, 3600 * (2 ** min(3, max(0, int(round_number) - 1))))


def needs_independent(review, product, rules, answer):
    from .model_router import ModelRouter
    return ModelRouter.supervisor_available() and not simple_certified(review, product, rules, answer)


def independent_clear(proof, key):
    from .model_router import ModelRouter
    if not ModelRouter.supervisor_available() or not isinstance(proof, dict):
        return False
    model = ModelRouter().choose('REPLY_SUPERVISOR')['model']
    return bool(proof.get('status') == 'clear' and not proof.get('issues')
                and proof.get('input_key') == key and proof.get('model') == model
                and proof.get('mode') == 'enforce')


async def certify(review, product, rules, facts, answer, previous=None):
    """No new fact or approval is produced; an independent veto binds exact input."""
    from .reply_supervisor import check_reply
    from .model_router import ModelRouter
    key = evidence_key(review, product, rules, facts, answer)
    if not needs_independent(review, product, rules, answer):
        return None
    if independent_clear(previous, key):
        return previous
    verdict = await check_reply(review, answer, facts)
    return {**verdict, 'model': ModelRouter().choose('REPLY_SUPERVISOR')['model'],
            'mode': 'enforce', 'input_key': key}
