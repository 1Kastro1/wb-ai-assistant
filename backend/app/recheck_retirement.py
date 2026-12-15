"""Bounded retirement of no-longer-applicable automatic single-draft checks.

Never approve a draft, modify its text, remove a job, or replace a current
check with a broader scan. The dispatcher calls this between completed slices.
"""
from sqlalchemy import and_, or_, select, func
from .db import Job, Draft, Review, now
from .queue_policy import targeted_background


def obsolete_reason(job, draft, review):
    state = job.result or {}
    if (job.kind != 'draft_recheck' or job.status != 'queued' or job.cancel_requested
            or state.get('check_only') is not True
            or type(state.get('target_revision')) is not int
            or state.get('retry_draft_id') != draft.id
            or state.get('draft_ids') != [draft.id]
            or state.get('cursor', 0) != 0
            or draft.review_id != review.id
            or state.get('account_id') != review.wb_account_id
            or 'repair_revision' in state
            or any(state.get(key) for key in ('manual_check', 'manual_batch',
                'requested_by', 'requested_check_at', 'policy_scan',
                'policy_regeneration', 'positive_recheck', 'context_guidance_repair',
                'rule_change', 'technical_scan'))):
        return None
    from .confirmed_reply_repair import repair_unverified
    if repair_unverified(draft.quality):
        return None
    if review.is_answered and review.status == 'published':
        return 'already_published'
    # An old revision cannot verify the new text. Retire only when the newer
    # draft has no outstanding quality/repair flags; even then do not certify
    # its evidence or touch any independent publication gates.
    if (not review.is_answered and review.status not in
            ('publishing', 'published', 'pending_confirmation')
            and draft.revision > state['target_revision']
            and draft.quality_passed is True
            and not draft.quality_pending and not draft.quality_technical):
        return 'obsolete_revision'
    return None


def retire_obsolete(db, *, limit=50, account_id=None):
    """Retain history and lock/revalidate each candidate before changing it.

    Keep transaction ownership with the caller. PostgreSQL skip-locked reads
    avoid waiting on an owner's edit, synchronization or a concurrent job
    mutation. The ordinary worker is between slices when calling this.
    """
    state = Job.result
    clean_request = and_(
        func.coalesce(state['requested_by'].as_string(), '') == '',
        func.coalesce(state['requested_check_at'].as_string(), '') == '',
        state['manual_batch'].as_boolean().is_not(True),
        state['rule_change'].as_boolean().is_not(True),
        state['technical_scan'].as_boolean().is_not(True),
        state['draft_ids'][0].as_string() == Draft.id,
        state['draft_ids'][1].as_string().is_(None),
        func.coalesce(state['cursor'].as_integer(), 0) == 0,
        func.coalesce(Draft.quality['confirmed_repair']['status'].as_string(), '').notin_(
            ('pending', 'blocked')))
    candidates = (select(Job.id, Draft.id, Review.id).select_from(Job)
        .join(Draft, Draft.id == state['retry_draft_id'].as_string())
        .join(Review, Review.id == Draft.review_id)
        .where(Job.status == 'queued', Job.cancel_requested == False,
               targeted_background(Job), clean_request,
               state['account_id'].as_string() == Review.wb_account_id,
               or_(and_(Review.is_answered == True, Review.status == 'published'),
                   and_(Review.is_answered == False, Review.status.notin_(
                       ('publishing', 'published', 'pending_confirmation')),
                       Draft.revision > state['target_revision'].as_integer(),
                       Draft.quality_passed == True, Draft.quality_pending == False,
                       Draft.quality_technical == False))))
    if account_id is not None:
        candidates = candidates.where(Review.wb_account_id == account_id)
    rows = db.execute(candidates.order_by(Job.created_at, Job.id).limit(
        max(1, min(100, int(limit))))).all()

    def locked(model, identity):
        return db.scalar(select(model).where(model.id == identity)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True))

    retired = 0
    for job_id, draft_id, review_id in rows:
        # The manual recheck endpoint locks the draft before looking up its
        # active job. Follow the same order and never wait on other writers.
        draft = locked(Draft, draft_id)
        if draft is None:
            continue
        review = locked(Review, review_id)
        if review is None:
            continue
        job = locked(Job, job_id)
        if job is None:
            continue
        reason = obsolete_reason(job, draft, review)
        if reason is None:
            continue
        stamp = now()
        message = ('Обращение уже опубликовано' if reason == 'already_published'
                   else 'Версия черновика устарела')
        job.status, job.cancel_requested = 'cancelled', True
        job.result = {**job.result, 'retirement_reason': reason, 'retired_at': stamp,
                      'finished_at': stamp,
                      'message': message + '. Проверка не выполнялась.'}
        retired += 1
    return retired
