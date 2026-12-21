"""Cooperative, durable scheduling. Never discard a job to let another run."""
import time
from datetime import datetime, timezone, timedelta
from sqlalchemy import select, func, case, or_
from sqlalchemy.orm import aliased
from .db import Job


class QueueYield(Exception):
    """The current import committed its cursor and can safely resume later."""


def minion_handoff_pending():
    return (Job.kind == 'review_minion') & or_(
        Job.result['handoff_at'].as_string().is_not(None),
        Job.result['continuation_pending'].as_boolean() == True)


def next_job(db, kinds=None, *, account_ids=None):
    statement = select(Job).where(Job.status == 'queued', Job.cancel_requested == False,
        func.coalesce(Job.result['retry_at'].as_float(), 0) <= time.time())
    # Archive inspection is ordinary resumable background work. Safe mode,
    # assistant state and publication consent retain their own independent gates.
    # Never suppress checks needed by the publisher, or new-review imports.
    if kinds is not None:
        statement = statement.where(Job.kind.in_(kinds))
    if account_ids is not None:
        statement = statement.where(Job.result['account_id'].as_string().in_(account_ids))
    return db.scalar(statement.order_by(*queue_ordering()).limit(1))


def targeted_background(job):
    """Ordinary per-revision background checks, not explicit repair requests.

    Thousands of these jobs may exist, each with a distinct saved draft and
    continuation. Treat them as a scheduling lane without replacing the jobs
    or changing their evidence, retry deadlines, revisions or permissions.
    """
    state = job.result
    return ((job.kind == 'draft_recheck')
            & state['check_only'].as_boolean().is_(True)
            & state['target_revision'].as_integer().is_not(None)
            & state['retry_draft_id'].as_string().is_not(None)
            & state['manual_check'].as_boolean().is_not(True)
            & state['repair_revision'].as_integer().is_(None)
            & state['policy_scan'].as_boolean().is_not(True)
            & state['policy_regeneration'].as_boolean().is_not(True)
            & state['positive_recheck'].as_boolean().is_not(True)
            & state['context_guidance_repair'].as_boolean().is_not(True))


def fresh_review_generation(job):
    return ((job.kind == 'drafts') & job.result['fresh_reviews'].as_boolean().is_(True)
            & job.result['archive'].as_boolean().is_not(True))


def ready_fresh_reviews(db):
    return bool(db.scalar(select(Job.id).where(fresh_review_generation(Job), Job.status == 'queued',
        Job.cancel_requested == False,
        func.coalesce(Job.result['retry_at'].as_float(), 0) <= time.time()).limit(1)))


def queue_ordering():
    # Direct clicks first, then the owner's priority WB recovery. A retry whose
    # backoff has not expired stays out of the queue; imports can use that gap.
    urgent_positive = ((Job.result['positive_recheck'].as_boolean() == True)
                       & Job.result['background'].as_boolean().is_not(True))
    served = func.coalesce(Job.result['last_served_at'].as_string(), Job.created_at)
    current = datetime.now(timezone.utc)
    cutoff = (current - timedelta(seconds=60)).isoformat()
    # An already approved publication gets one ordinary slice after waiting.
    # Its next checkpoint refreshes last_served_at, so other work still runs.
    overdue_send = Job.kind.in_(('wb_publish_send', 'scheduled_publication', 'publication_reconcile')) & (served < cutoff)
    generation_cutoff = (current - timedelta(minutes=5)).isoformat()
    batch_generation = or_(Job.kind.in_(('drafts', 'question_drafts','review_library_audit','review_minion','fitment_minion','review_complaint_scan')),
        (Job.kind == 'draft_recheck') & or_(Job.result['policy_scan'].as_boolean() == True,
            Job.result['policy_regeneration'].as_boolean() == True,
            Job.result['target_revision'].as_integer().is_not(None),
            (Job.result['positive_recheck'].as_boolean() == True) & (Job.result['background'].as_boolean() == True)))
    manual_check = ((Job.result['retry_draft_id'].as_string().is_not(None))
                    & (Job.result['manual_check'].as_boolean() == True))
    direct_request = or_(Job.kind.in_(('single_draft', 'single_question_draft')), manual_check)
    direct_waiting = select(Job.id).where(Job.status == 'queued', Job.cancel_requested == False,
        direct_request,
        func.coalesce(Job.result['retry_at'].as_float(), 0) <= time.time()).correlate(None).exists()
    overdue_generation = batch_generation & (served < generation_cutoff) & ~direct_waiting
    # Imports must age into the same fair, oldest-served band. Otherwise a
    # continuous rotation of model checks/publication can starve fresh reviews
    # for days, even though the import's numeric priority is reasonable.
    # Each import yields only after committing its resume checkpoint.
    overdue_sync = Job.kind.in_(('products', 'reviews', 'questions')) & (served < generation_cutoff)
    fresh_cutoff = (current - timedelta(seconds=30)).isoformat()
    fresh_due = (fresh_generation(Job) & (served < fresh_cutoff) & ~direct_waiting)
    direct_delivery = (Job.kind == 'scheduled_publication') & (Job.result['has_priority_reviews'].as_boolean() == True)
    def ready_expedited(condition):
        return select(Job.id).where(Job.status == 'queued', Job.cancel_requested == False,
            condition, func.coalesce(Job.result['retry_at'].as_float(), 0) <= time.time()).correlate(None).exists()

    handoff_waiting = ready_expedited(minion_handoff_pending())
    expedited_waiting = or_(ready_expedited(direct_delivery), handoff_waiting)
    aged = or_(overdue_send, overdue_sync, direct_request & (served < cutoff) & expedited_waiting, overdue_generation)
    # A large backlog of aged jobs used to bury even a fresh job waiting for
    # minutes. Give live generation turns ahead of that backlog, reserving one
    # aged turn per minute while live work is moving so history still advances.
    peer = aliased(Job)
    peer_served = peer.result['last_served_at'].as_string()
    fresh_waiting = select(peer.id).where(fresh_generation(peer), peer.status == 'queued',
        peer.cancel_requested == False, func.coalesce(peer_served, peer.created_at) < fresh_cutoff,
        func.coalesce(peer.result['retry_at'].as_float(), 0) <= time.time()).correlate(None).exists()
    live_recent = select(peer.id).where(fresh_generation(peer), peer_served >= cutoff).correlate(None).exists()
    background_recent = select(peer.id).where(archive_generation(peer),
        peer_served >= cutoff).correlate(None).exists()
    background_turn = overdue_generation & archive_generation(Job) & live_recent & ~background_recent
    approved_send = overdue_send & (Job.kind != 'scheduled_publication')
    library = Job.kind == 'review_library_audit'
    ready_review = ready_expedited(fresh_review_generation(Job))
    # A legacy priority=1 archive is not urgent. Give fresh reviews the
    # first turn, then let an aged library slice run even when other archive
    # jobs are continuously ready. last_served_at prevents repeated turns.
    library_due = library & overdue_generation & (~ready_review | live_recent)
    priority_aged = aged & ~library & (~(fresh_waiting | expedited_waiting) | approved_send | direct_request)
    # Persistent handoffs must not starve other review minions or leave
    # newly imported reviews without a draft. After the existing five-minute
    # aging threshold, give those ready jobs a turn in the same oldest-served
    # band. Restrict generation promotion to fresh review batches: thousands
    # of historical rechecks must not flood this expedited band.
    # Manual requests, approved delivery, backoff and cancellation rules
    # remain unchanged.
    fresh_review_batch = fresh_review_generation(Job)
    peer_review_turn = or_(Job.kind == 'review_minion', fresh_review_batch) & overdue_generation & handoff_waiting
    # The complaint scanner is not an unlimited archive recheck. Its
    # bounded page must receive a turn even when continuous minion handoffs
    # or thousands of older policy checks fill the ordinary aged band.
    # After a slice execute_job refreshes last_served_at, so the reserved
    # band cannot monopolize the queue. Keep direct user requests and aged
    # confirmed sends/reconciliation ahead. Ordinary publication can still
    # run in the existing parallel I/O lane during a complaint scan.
    complaint_overdue = (Job.kind == 'review_complaint_scan') & (served < generation_cutoff)
    complaint_due = complaint_overdue & ~direct_waiting
    complaint_waiting = ready_expedited(complaint_overdue) & ~direct_waiting
    # Without a ready overdue complaint, preserve the original ordering of
    # older imports, confirmed sends and policy checks exactly. In particular,
    # an absent, cancelled, running, delayed or recently served complaint
    # must not raise the priority of sends above the oldest-served band.
    # A queue of distinct saved revisions must not receive thousands of
    # consecutive oldest-served turns ahead of imports and store workers.
    # After one targeted slice, let overdue peers run during the existing
    # one-minute rotation window. The completion timestamp (also on finished
    # jobs) is refreshed by execute_job, so a long model call still yields.
    # No sleep, cancellation, new job, or loss of partial verification.
    recent_target = select(peer.id).where(targeted_background(peer),
        peer.cancel_requested == False, peer.status != 'cancelled',
        peer_served >= cutoff).correlate(None).exists()
    overdue_peer = ready_expedited(
        ~targeted_background(Job) & or_(overdue_sync, overdue_generation, overdue_send))
    yield_targeted = targeted_background(Job) & recent_target & overdue_peer

    interactive = case((complaint_waiting & priority_aged & approved_send, -10),
                       (complaint_due, -9),
                       (yield_targeted, 4),
                       (priority_aged, -8), (direct_delivery, -7),
                       (or_(minion_handoff_pending(), peer_review_turn, library_due), -6),
                       (background_turn & ~library, -5),
                       (fresh_due, -4), (aged & ~library, -3), (urgent_positive, -1),
                       (Job.kind.in_(('single_draft', 'single_question_draft')), 0),
                       (manual_check, 1),
                       (Job.kind == 'wb_excluded_recovery', 2), (fresh_review_batch, 2),
                       (library, 5), else_=3)
    requested_check = case((Job.result['retry_draft_id'].as_string().is_not(None),
        func.coalesce(Job.result['requested_check_at'].as_string(), Job.created_at)), else_='')
    return (interactive, case((aged, ''), else_=requested_check).desc(), served, Job.priority, Job.created_at, Job.id)


def fresh_generation(job):
    return or_(job.kind == 'fitment_minion', job.kind.in_(('drafts', 'question_drafts')) &
               job.result['fresh_reviews'].as_boolean().is_(True))


def archive_generation(job):
    return ~fresh_generation(job) & job.kind.in_(
        ('drafts', 'question_drafts', 'draft_recheck', 'draft_audit', 'review_library_audit', 'review_minion', 'review_complaint_scan'))


def other_waiting(db, job_id, *, priority_only=False):
    query = select(Job.id).where(Job.id != job_id, Job.status == 'queued',
        Job.cancel_requested == False, func.coalesce(Job.result['retry_at'].as_float(), 0) <= time.time())
    if priority_only:
        query = query.where(minion_handoff_pending())
    return bool(db.scalar(query.limit(1)))

