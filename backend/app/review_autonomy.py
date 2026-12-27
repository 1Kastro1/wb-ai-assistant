"""Opt-in autonomous review processing. No change to deployment or publish consent."""
from .db import setting

MARKETS = ('wb', 'ozon', 'yandex')
EVIDENCE_STALE = 'Ответ ожидает повторной проверки по актуальным сведениям о товаре и правилам.'
CONTENT_STALE = 'Ответ не прошёл актуальную проверку содержания; требуется автоматическое исправление.'
INDEPENDENT_REQUIRED = 'Ответ ожидает независимой проверки.'


def delivery_checks_enabled(schedule, provider=None):
    # Stopping preparation is not consent to lower the evidence standard for
    # already saved replies. These checks do not by themselves authorize a send.
    return bool(schedule.get('autonomous_reviews') and schedule.get('enabled')
                and (provider is None or provider in MARKETS
                     and (schedule.get('publication_markets') or {}).get(provider, True)))


def enabled(schedule, provider=None):
    return bool(schedule.get('drafts_enabled') and delivery_checks_enabled(schedule,provider))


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
    from .editorial_trial import claims
    from .review_fact_modality import issues as receipt_modality_issues
    from .lid_contact_guard import issues as lid_contact_issues
    from .fitment_review_template import issues as fitment_review_issues
    from .owner_positive_observation import issues as reviewed_praise_issues
    if defects:=lid_contact_issues(review,product,facts,answer)+fitment_review_issues(review,product,facts,answer)+reviewed_praise_issues(review,product,answer,facts):
        quality.pop('delivery_evidence_key',None)
        quality['passed']=False
        quality['issues']=list(dict.fromkeys([*(quality.get('issues') or []),*defects]))
        quality['text_issues']=list(dict.fromkeys([*(quality.get('text_issues') or []),*defects]))
        return quality
    if claims(quality) or receipt_modality_issues(review,answer):
        quality.pop('delivery_evidence_key',None)
        return quality
    proof = quality.get('owner_rules') or {}
    if (quality.get('passed') is True and proof.get('passed') is True
            and proof.get('checked') is True and not proof.get('technical_error')
            and not proof.get('issues') and not proof.get('violations')):
        quality['delivery_evidence_key'] = evidence_key(review, product, rules, facts, answer)
    else:
        quality.pop('delivery_evidence_key', None)
    return quality


def delivery_issue(review, product, draft, rules, facts, schedule):
    from .editorial_trial import draft_trial,BLOCKED
    if draft_trial(draft):
        return BLOCKED
    from .review_fact_modality import issues as receipt_modality_issues
    from .lid_contact_guard import issues as lid_contact_issues
    from .fitment_review_template import publication_issue
    if issue:=publication_issue(review,product,draft,rules,facts):return issue
    from .owner_positive_observation import publication_issue as reviewed_praise_issue
    if issue:=reviewed_praise_issue(review,product,draft,rules,facts):return issue
    if receipt_modality_issues(review,draft.text) or lid_contact_issues(review,product,facts,draft.text):
        return CONTENT_STALE
    if not delivery_checks_enabled(schedule, review.marketplace):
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
    verdict = await check_reply(review, answer, facts, enforce=True)
    return {**verdict, 'model': ModelRouter().choose('REPLY_SUPERVISOR')['model'],
            'mode': 'enforce', 'input_key': key}


def recoverable_delivery_issue(reason):
    from .review_context import STALE_CONTEXT
    return reason in (EVIDENCE_STALE, CONTENT_STALE, INDEPENDENT_REQUIRED, STALE_CONTEXT)


def assess_public_text(review, answer, quality):
    """The minion must reject the same text defects as the final send gate.

    Do not silently normalize a checked revision: the exact changed text must
    acquire its own proof. This function never mutates the caller's verdict.
    """
    from .safety import validate_reply
    from .confirmed_reply_repair import confirmed_issue
    issues = []
    try:
        if validate_reply(answer) != answer:
            issues.append('Текст требует нормализации перед отправкой')
    except ValueError as error:
        issues.append(str(error))
    if review.marketplace == 'yandex' and len(answer) > 4096:
        issues.append('Ответ превышает ограничение длины Яндекс Маркета')
    if issue := confirmed_issue(review, answer):
        issues.append(issue)
    if not issues:
        return quality
    return {**quality, 'passed': False,
        'issues': list(dict.fromkeys([*(quality.get('issues') or []), *issues])),
        'text_issues': list(dict.fromkeys([*(quality.get('text_issues') or []), *issues]))}


def completed_confirmed_repair(review, answer, quality, previous):
    """Keep repair history but do not retain a stale pending/blocked marker."""
    from .confirmed_reply_repair import confirmed_issue, repair_unverified
    proof = quality.get('owner_rules') or {}
    if (repair_unverified(previous) and quality.get('delivery_evidence_key')
            and quality.get('passed') is True and proof.get('checked') is True
            and proof.get('passed') is True and not proof.get('technical_error')
            and not proof.get('issues') and not proof.get('violations')
            and not confirmed_issue(review, answer)):
        quality['confirmed_repair'] = {**previous['confirmed_repair'], 'status': 'rechecked'}
    return quality
