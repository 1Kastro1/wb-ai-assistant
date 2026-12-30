"""Local contract for a future, documented Wildberries complaints API.

There is deliberately no guessed URL, network transport, browser automation
or enabled setting. When WB publishes the method, implement its exact contract
in a separate reviewed adapter, with authorization and reconciliation.
"""
from dataclasses import dataclass
import hashlib

from .review_complaints import REASONS, complaint_status

PUBLIC_API_SUPPORTED = False
UNAVAILABLE_REASON = 'Wildberries не предоставил публичный метод подачи жалоб на отзывы.'


@dataclass(frozen=True)
class ComplaintIntent:
    store_id: str
    review_id: str
    external_review_id: str
    reason: str
    text: str
    revision: int
    review_proof: str
    local_operation_key: str


def prepare_intent(review, draft, *, db=None):
    """Build a local intent only; this is not a WB request schema."""
    from .complaint_automation import proof, stale
    if db is not None:
        from .complaint_observations import is_reported
        if is_reported(db, review):
            raise ValueError('Жалоба уже подана в WB. Повторная подача не требуется.')
    from .complaint_agent import proposal, POLICY_VERSION as AI_POLICY
    from .complaint_automation import candidate, POLICY_VERSION as RULE_POLICY
    if (review.marketplace != 'wb' or not review.wb_account_id or not review.wb_review_id
            or not draft or complaint_status(draft) != 'draft' or draft.get('submitted')
            or draft.get('source') != 'automatic' or stale(review, draft)):
        raise ValueError('Жалоба не является актуальным автоматическим черновиком.')
    if draft.get('reason') not in REASONS or not 50 <= len(draft.get('text') or '') <= 1000:
        raise ValueError('Недопустимое основание или длина жалобы.')
    method = draft.get('verification')
    # Broader semantic screening creates a candidate for human review, never
    # an eligible automated transport intent, even if a transport is added.
    from .complaint_semantic import METHOD as SEMANTIC_METHOD
    if method == SEMANTIC_METHOD:
        raise ValueError('Смысловая проверка требует ручной сверки полного отзыва.')
    if method == 'exact_rule' and draft.get('policy_version') == RULE_POLICY:
        expected = candidate(review)
    elif method == 'two_models' and draft.get('policy_version') == AI_POLICY:
        models = draft.get('verification_models') or []
        if len(models) != 2 or models[0] == models[1]:
            raise ValueError('Нет независимого подтверждения основания.')
        expected = proposal(review)
    else:
        expected = None
    if not expected or any(draft.get(key) != expected.get(key) for key in ('reason', 'text', 'evidence')):
        raise ValueError('Необходимо заново проверить основание и текст жалобы.')
    revision = draft.get('revision')
    if type(revision) is not int or revision < 1:
        raise ValueError('Недопустимая версия черновика.')
    # This identity guards local duplicate attempts; do not assume WB supports
    # a corresponding HTTP idempotency header.
    identity = hashlib.sha256((review.wb_account_id + '\0' + review.wb_review_id).encode()).hexdigest()
    return ComplaintIntent(review.wb_account_id, review.id, review.wb_review_id, draft['reason'],
                           draft['text'], revision, proof(review), identity)


class ComplaintSubmissionUnavailable(RuntimeError):
    pass


class PublicComplaintTransport:
    supported = PUBLIC_API_SUPPORTED

    async def submit(self, intent: ComplaintIntent):
        raise ComplaintSubmissionUnavailable(UNAVAILABLE_REASON)

    async def reconcile(self, intent: ComplaintIntent):
        raise ComplaintSubmissionUnavailable(UNAVAILABLE_REASON)
