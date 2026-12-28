"""Reuse one complete model proof only for an identical current scoped review.

No fuzzy matching, alias promotion, publication approval or receipt stamping.
A source-specific proof stays source-specific and is never learned recursively.
"""
from copy import deepcopy
import hashlib
import json
import time
from sqlalchemy import select
from .db import Review, StoreProfile, Account, VerifiedReplyContext, VerifiedReplyText

KIND = 'scoped_exact_v1'
METHOD = 'learned_scoped_exact_context'


def claimed(draft):
    proof = (getattr(draft, 'quality', None) or {}).get('owner_rules') or {}
    return proof.get('verification_method') == METHOD or bool(proof.get('scoped_certificate_id'))


def _native_ready(db, *, activate=False):
    if db.bind.dialect.name != 'postgresql':
        # SQLite covers isolated local TEST semantics only, never live reuse.
        from .db import setting
        return db.bind.dialect.name == 'sqlite' and setting(db,'test_mode',True) is True
    from . import scoped_proof_fence
    return scoped_proof_fence.activate(db) if activate else scoped_proof_fence.ready(db)



def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _binding(db, review, product, answer, rules, facts):
    from .editorial_scope_binding import current
    from .learned_reply_templates import context_key
    from .review_context import context_proof
    from .model_router import ModelRouter
    if not getattr(review, 'wb_account_id', ''):
        return None
    if review.marketplace not in ('wb','ozon'):
        return None
    store = db.get(StoreProfile, review.wb_account_id)
    account = db.get(Account, review.wb_account_id)
    if not store or store.provider != review.marketplace or not account or not account.encrypted_token:
        return None
    from .publication_reconciliation import account_identity
    status, scope = current(db, review, product, answer, rules)
    key = context_key(review, product, rules, facts)
    if status != 'scoped' or not key:
        return None
    # context_key covers account/product/rating/names/rules/facts; context_proof
    # additionally retains exact raw sections and message, not normalized text.
    return _hash([KIND, scope, key, context_proof(review, answer), account_identity(db, store), ModelRouter().choose('OWNER_RULES')])


def _model_proof(proof, review, product, answer, rules, facts):
    from .rule_execution import complete_verdict, verification_key, select_rules
    from .owner_reply_policy import fingerprint, semantic_rules
    from .review_context import context_current, needs_context_check
    from .rule_check_plan import prepare
    from .model_router import ModelRouter
    if (not complete_verdict(proof) or proof.get('verification_method') != 'model'
            or proof.get('fingerprint') != fingerprint(rules)
            or not context_current(review, answer, proof)):
        return False
    progress = proof.get('group_progress') or {}
    expiry = progress.get('expires_at')
    n = proof.get('semantic_groups')
    if (type(n) is not int or n <= 0 or type(proof.get('verified_groups')) is not int
            or type(progress.get('version')) is not int or progress.get('version') != 1
            or not isinstance(progress.get('completed'),list)
            or any(type(index) is not int for index in progress['completed'])
            or progress.get('completed') != list(range(n))
            or type(expiry) not in (int, float) or not time.time() < expiry <= time.time()+86400
            or progress.get('input') != verification_key(answer, review, product, rules, facts, '', ModelRouter().choose('OWNER_RULES'))):
        return False
    selected, _ = select_rules(rules, review, product)
    # Accept only actual complete saved-text verification; no generation repair.
    msg, payload, schema, groups = prepare(review, product, semantic_rules(selected), facts, answer,
        check_only=True, style_rules=rules, verify_context=needs_context_check(review))
    partition = hashlib.sha256(json.dumps([groups, msg[0], schema, payload], ensure_ascii=False).encode()).hexdigest()
    return len(groups) == n and progress.get('partition') == partition


def _safe(review, product, answer, rules, facts, assess):
    from .reply_text_integrity import text_issues, fact_issues, reusable_context_issues
    from .template_suitability import matches_review_tone
    from .owner_reply_policy import local_issues
    from .lid_contact_guard import issues as lid_issues
    from .safety import validate_reply
    try:
        return (validate_reply(answer) == answer and not text_issues(answer)
                and not fact_issues(answer, facts, product) and not reusable_context_issues(review, answer)
                and not local_issues(answer, rules, review) and not lid_issues(review, product, facts, answer)
                and matches_review_tone(review, answer) and assess(answer)['passed'] is True)
    except ValueError:
        return False


def remember_scoped(db, review, product, rules, facts, draft):
    from .verified_reply_library import body, insert
    from .services import assess_reply
    quality = draft.quality or {}
    proof = quality.get('owner_rules') or {}
    answer = draft.text
    key = _binding(db, review, product, answer, rules, facts)
    if (not key or quality.get('passed') is not True or quality.get('text_issues')
            or proof.get('library_quarantine') or
            any((quality.get(field) or {}).get('status') == 'attention' or (quality.get(field) or {}).get('issues')
                for field in ('reply_supervisor', 'independent_review'))
            or not _model_proof(proof, review, product, answer, rules, facts)
            or not _safe(review, product, answer, rules, facts, lambda text: assess_reply(review, product, text, facts))):
        return False
    if not _native_ready(db, activate=True):
        return False
    tid, presentation = body(db, answer)
    # Immutable individual check: do not replace a historical proof or derive
    # another proof from a reused verdict. Current scope is part of the key.
    identifier = _hash([key, review.id, tid, proof['group_progress']])
    db.execute(insert()(VerifiedReplyContext).values(id=identifier, template_id=tid,
        context_key=key, kind=KIND, verdict=deepcopy(proof), presentation=presentation,
        source_review_id=review.id, source_marketplace=review.marketplace, verified_at=time.time())
        .on_conflict_do_nothing(index_elements=['id']))
    return True


def load_scoped(db, review, product, rules, facts, assess, answer, *, certificate_id=None, lock=False):
    from .verified_reply_library import render
    from .template_integrity import active
    from .owner_reply_policy import saved_rule_quality
    key = _binding(db, review, product, answer, rules, facts)
    if not key or not _native_ready(db) or not _safe(review, product, answer, rules, facts, assess):
        return None
    query = (select(VerifiedReplyContext, VerifiedReplyText.text)
        .join(VerifiedReplyText, VerifiedReplyText.id == VerifiedReplyContext.template_id)
        .where(VerifiedReplyContext.kind == KIND, VerifiedReplyContext.context_key == key,
               VerifiedReplyContext.source_marketplace == review.marketplace, active(VerifiedReplyContext))
        .order_by(VerifiedReplyContext.verified_at.desc(), VerifiedReplyContext.id).limit(12))
    if certificate_id:
        query = query.where(VerifiedReplyContext.id == certificate_id)
    if lock:
        query = query.with_for_update(read=True, nowait=True)
    rows = db.execute(query.execution_options(populate_existing=True)).all()
    for entry, stored in rows:
        try:
            if render(stored, entry.presentation) != answer:
                continue
        except ValueError:
            continue
        source_query = select(Review).where(Review.id == entry.source_review_id).execution_options(populate_existing=True)
        if lock:
            source_query = source_query.with_for_update(read=True, nowait=True)
        source = db.scalar(source_query)
        proof = entry.verdict or {}
        if (not source or _binding(db, source, product, answer, rules, facts) != key
                or not _model_proof(proof, source, product, answer, rules, facts)
                or not saved_rule_quality(answer, rules, proof, review=review)['passed']):
            continue
        # The source model proof remains unmodified in its own durable row.
        # A new draft records the provenance of reuse, not a new model execution.
        verdict = deepcopy(proof)
        # No model execution or group progress is minted for the target.
        # Only the historical source receipt contains its actual model steps.
        for key_name in ('group_progress', 'input_key', 'resumed_groups', 'planned_timeout_seconds'):
            verdict.pop(key_name,None)
        verdict.update(verification_method=METHOD, semantic_groups=0, verified_groups=0,
                       scoped_source_group_count=proof['semantic_groups'],
                       scoped_source_proof_digest=_hash(proof),
                       template_source=source.id, template_key=key,
                       scoped_certificate_id=entry.id, verification_seconds=0)
        return answer, verdict
    return None


def publication_issue(db, review, draft, *, lock=False):
    """An additional AND at every common reservation/final provider fence."""
    from .review_autonomy import EVIDENCE_STALE
    if not claimed(draft):
        return ''
    proof = (draft.quality or {}).get('owner_rules') or {}
    certificate_id = proof.get('scoped_certificate_id')
    if proof.get('verification_method') != METHOD or not isinstance(certificate_id, str) or not certificate_id:
        return EVIDENCE_STALE
    from .editorial_audit_gate import _context
    from .services import assess_reply
    from sqlalchemy.exc import DBAPIError
    try:
        # A lock conflict fails closed without poisoning the caller's
        # transaction. Successful shared locks survive savepoint release.
        with db.begin_nested():
            ctx = _context(db, review, draft, lock=lock, nonblocking=lock)
            if not ctx:
                return EVIDENCE_STALE
            product,rules,facts = ctx
            found = load_scoped(db, review, product, rules, facts,
                lambda text: assess_reply(review, product, text, facts), draft.text,
                certificate_id=certificate_id, lock=lock)
            if (not found or found[1].get('template_source') != proof.get('template_source')
                    or found[1].get('template_key') != proof.get('template_key')
                    or found[1].get('scoped_source_proof_digest') != proof.get('scoped_source_proof_digest')
                    or 'group_progress' in proof):
                return EVIDENCE_STALE
    except (DBAPIError, ValueError, TypeError, KeyError, AttributeError):
        return EVIDENCE_STALE
    return ''
