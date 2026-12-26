"""One durable review repair worker per connected marketplace store."""
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import String, and_, case, cast, false, func, or_, select, tuple_

from .db import Account, Draft, GenerationClaim, IS_SQLITE, Job, Publication, Review, ReviewLibraryAuditRow, Session, StoreProfile, now, setting
from .generation_control import GenerationBusy
from .safety import ReplyValidationError
from .rule_retry import MAX_CHECK_FAILURES, retry_delay, verification_failure

KIND = 'review_minion'
PROVIDERS = ('wb', 'ozon', 'yandex')
RECENT_NEGATIVE_BURST = 3
RECENT_MISSING_PROOF_BURST = 3
HANDOFF_FAIR_CYCLE = 7


def recent_negative_cutoff(current):
    return (datetime.fromtimestamp(current, timezone.utc) - timedelta(days=7)).isoformat()


def recent_negative_review(current, recovery=None):
    """Late WB receipts meet the same existing recent-low boundary."""
    cutoff = recent_negative_cutoff(current)
    return and_(Review.rating.between(1, 3), or_(func.coalesce(Review.created_at, '') >= cutoff,
        and_(Review.marketplace == 'wb', func.coalesce(Review.received_at, '') >= cutoff),
        func.coalesce(recovery, False) if recovery is not None else false()))


def is_recent_negative(rating, provider, created_at, received_at, current, recovery=False):
    cutoff = recent_negative_cutoff(current)
    return 1 <= rating <= 3 and bool((created_at and created_at >= cutoff)
        or (provider == 'wb' and received_at and received_at >= cutoff) or recovery)


def enqueue(db, store):
    job_id = f'{KIND}:{store.id}'
    job = db.get(Job, job_id)
    if job is None:
        if IS_SQLITE:
            from sqlalchemy.dialects.sqlite import insert
        else:
            from sqlalchemy.dialects.postgresql import insert
        db.execute(insert(Job).values(id=job_id, kind=KIND, priority=220, result={
            'account_id': store.id, 'automated_repair': True,
            'message': 'Миньон готов проверять сложные отзывы',
        }).on_conflict_do_nothing(index_elements=['id']))
    elif job.status == 'failed' and not job.cancel_requested:
        from datetime import datetime
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update()
            .execution_options(populate_existing=True))
        if job.status != 'failed' or job.cancel_requested:
            return
        state = job.result or {}
        finished = state.get('finished_at')
        if finished and datetime.fromisoformat(finished).timestamp() + 300 > time.time():
            return
        restart(job)


def restart(job):
    state = {**(job.result or {})}
    for key in ('failure_attempts', 'finished_at', 'error_type', 'detail', 'retry_at', 'wait_reason'):
        state.pop(key, None)
    job.status, job.cancel_requested = 'queued', False
    job.result = {**state, 'message': 'Миньон возобновит проверку отзывов'}


def enabled_for(db, schedule, provider=None):
    from .review_autonomy import enabled
    return (schedule.get('enabled') and schedule.get('drafts_enabled')
        and (setting(db, 'review_minions_enabled', False) or enabled(schedule, provider))
        and setting(db, 'assistant_enabled', True))


def eligible_review(autonomous=False):
    return and_(
        Review.marketplace.in_(PROVIDERS), Review.is_answered == False,
        Review.status.in_(('manual_review', 'draft_ready')),
        True if autonomous else and_(Review.manual == False, Review.safety_critical == False, Review.risk == 'NORMAL'),
        ~and_(Review.marketplace == 'ozon', func.trim(Review.text) == ''),
        ~select(Publication.id).where(Publication.review_id == Review.id,
            Publication.status != 'retryable').exists(),
    )


def interrupted_text_check():
    proof = Draft.quality['owner_rules']
    return and_(func.trim(Review.text) != '', or_(
        and_(Draft.quality_technical == True, or_(
            func.coalesce(proof['retryable'].as_boolean(), True),
            proof['failure_code'].as_string() == 'retry_exhausted')),
        func.coalesce(proof['continuation'].as_boolean(), False),
    ))


def handoff_context(db, draft, review):
    """Route a stale publication candidate to the ordinary repair worker."""
    from .review_autonomy import active, evidence_key
    key = None
    if active(db, review.marketplace):
        from .db import Product
        from .services import matching_owner_rules, review_verified_facts
        product = db.get(Product, review.product_id)
        if product:
            rules = matching_owner_rules(db, product)
            key = evidence_key(review, product, rules, review_verified_facts(db, review, product, rules), draft.text)
    return handoff(db, draft, review, context_changed=True, context_key=key)


def handoff(db, draft, review, *, context_changed=False, context_key=None):
    """Wake the durable store worker after a retryable verification failure."""
    from .editorial_trial import draft_trial
    if draft_trial(draft):
        return None
    proof = (draft.quality or {}).get('owner_rules') or {}
    if not enabled_for(db, setting(db, 'automation_schedule', {}), review.marketplace):
        return None
    if not context_changed and (not proof.get('technical_error') or proof.get('continuation')
        or (proof.get('retryable') is False and proof.get('failure_code') != 'retry_exhausted')
        or not (review.text or '').strip() or review.marketplace not in PROVIDERS):
        return None
    store = db.get(StoreProfile, review.wb_account_id)
    if not store or store.provider != review.marketplace or not db.get(Account, store.id):
        return None
    from .review_autonomy import active
    if not db.scalar(select(Review.id).where(Review.id == review.id, eligible_review(active(db,review.marketplace)))):
        return None
    enqueue(db, store)
    job = db.scalar(select(Job).where(Job.id == f'{KIND}:{store.id}').with_for_update()
        .execution_options(populate_existing=True))
    if job.status not in ('queued', 'running') or job.cancel_requested:
        return None
    audit = db.get(ReviewLibraryAuditRow, (job.id, review.id))
    if not audit:
        audit = ReviewLibraryAuditRow(job_id=job.id, review_id=review.id)
        db.add(audit)
    if context_changed:
        from .review_context import context_proof
        key = context_key or context_proof(review, draft.text)
        if audit.status in ('retry', 'ready_to_deliver') or (
                (audit.status == 'handoff' or context_key and audit.status in ('attention', 'blocked', 'technical_attention'))
                and (audit.verification_progress or {}).get('_context_handoff') == key):
            return job
    elif (audit.verification_progress or {}).get('_minion_revision') == draft.revision:
        if audit.status == 'retry':
            return job  # Keep the repair proposal and any model backoff.
        if audit.status not in ('handoff', 'verified'):
            return job  # This exact revision already has a decision.
    audit.status, audit.attempts, audit.retry_at = 'handoff', 0, 0
    audit.verification_progress = {'_minion_revision': draft.revision}
    if context_changed:
        audit.verification_progress = {**audit.verification_progress, '_context_handoff': key}
    job.result = {**job.result, 'handoff_at': now(), 'retry_at': 0,
        'message': 'Миньон подхватил прерванную проверку'}
    return job


def continuation_check(current):
    audit = ReviewLibraryAuditRow
    progress = audit.verification_progress
    return and_(audit.status == 'retry', audit.retry_at <= current,
        progress['_minion_revision'].as_integer() == Draft.revision,
        or_(progress['continuation'].as_boolean() == True,
            progress['_minion_pending_repair']['proof']['continuation'].as_boolean() == True))


def no_current_dedicated_check(store_id):
    """Preserve queued/retrying exact checks; discover only unclaimed work.

    Use bounded store-scoped subqueries rather than a correlated scan of the
    targeted-job backlog for every saved draft. A legacy single-draft check
    with no revision reserved all versions until that check finishes.
    """
    state = Job.result
    ids = state['draft_ids']
    # Match the final remaining entry rather than the original first entry:
    # a manual retry may reuse a batch whose earlier items already finished.
    # Compare cursor as text with length-1, avoiding a cast of a malformed
    # cursor to an integer. Only extract an index from a real nonempty array.
    length = case((func.substr(func.ltrim(cast(ids, String)), 1, 1) == '[',
        func.json_array_length(ids)), else_=0)
    last_index = length - 1
    single = and_(length > 0, cast(func.coalesce(state['cursor'].as_string(), '0'), String)
        == cast(last_index, String))
    # Both PostgreSQL JSON and SQLite JSON1 accept an integer operand here.
    last = case((single, ids.op('->>', return_type=String)(last_index.self_group())), else_=None)
    scanning = and_(Job.status == 'running', state['technical_scan'].as_boolean().is_(True))
    scan_target = case((scanning, state['current_draft_id'].as_string()), else_=None)
    target = func.coalesce(scan_target, state['retry_draft_id'].as_string(), last)
    saved_revision = cast(func.coalesce(state['repair_revision'].as_string(),
        state['target_revision'].as_string()), String)
    # Malformed legacy JSON is unknown rather than an integer-cast failure
    # across the entire store. Treat unknown like the existing no-revision
    # reservation; recognize only canonical nonnegative integer revisions.
    valid_revision = and_(saved_revision.regexp_match(r'^(0|[1-9][0-9]{0,9})$'),
        ~saved_revision.regexp_match(r'[^0-9]'),
        or_(func.length(saved_revision) < 10, saved_revision <= '2147483647'))
    revision = case((scan_target.is_not(None), None), (valid_revision, saved_revision), else_=None)
    pending = (Job.kind == 'draft_recheck', Job.status.in_(('queued', 'running')),
        Job.cancel_requested == False, state['account_id'].as_string() == store_id,
        target.is_not(None))
    return and_(~tuple_(Draft.id, cast(Draft.revision, String)).in_(select(target, revision).where(
        *pending, revision.is_not(None))), ~Draft.id.in_(select(target).where(
        *pending, revision.is_(None))))


def recent_missing_proof(store, current, audit):
    """Only newly discoverable saved passes; verification and delivery remain separate."""
    from .negative_review_priority import textual_review
    cutoff = recent_negative_cutoff(current)
    progress_revision = audit.verification_progress['_minion_revision'].as_integer()
    proof = Draft.quality['owner_rules']
    return and_(Review.marketplace == store.provider, Review.status == 'draft_ready',
        or_(Review.created_at >= cutoff, Review.received_at >= cutoff),
        Review.manual == False, Review.safety_critical == False, Review.risk == 'NORMAL',
        or_(Review.rating.between(1, 3), and_(Review.rating.between(4, 5), textual_review())),
        Draft.updated_by == '', Draft.text == Draft.original,
        func.json_array_length(Draft.edits) == 0,
        Draft.quality_passed == True, Draft.quality_attention == False,
        Draft.quality_pending == False, Draft.quality_technical == False,
        proof['checked'].as_boolean().is_(True), proof['passed'].as_boolean().is_(True),
        proof['technical_error'].as_boolean().is_not(True), proof['continuation'].as_boolean().is_not(True),
        func.coalesce(proof['retry_at'].as_float(), 0) <= current,
        func.coalesce(Draft.quality['confirmed_repair']['status'].as_string(), '').notin_(('pending', 'blocked')),
        func.coalesce(Draft.quality['delivery_evidence_key'].as_string(), '') == '',
        # Never reopen an existing decision/retry for this exact revision or
        # infer a revision from legacy audit rows with unknown provenance.
        or_(audit.review_id.is_(None), and_(progress_revision.is_not(None), progress_revision != Draft.revision)),
        ~select(Publication.id).where(Publication.review_id == Review.id).exists(),
        no_current_dedicated_check(store.id))


def handoff_fair_turn(state):
    turn = state.get('handoff_fair_turn', 0)
    return turn if type(turn) is int and 0 <= turn < HANDOFF_FAIR_CYCLE else 0


def ordinary_handoffs(job, store, current):
    """Existing due handoffs only, not a new verification or delivery lane."""
    audit = ReviewLibraryAuditRow
    proof = Draft.quality['owner_rules']
    return (select(Review.id).join(Draft, Draft.review_id == Review.id)
        .join(audit, and_(audit.job_id == job.id, audit.review_id == Review.id))
        .where(Review.wb_account_id == store.id, Review.marketplace == store.provider,
            eligible_review(True), audit.status == 'handoff', audit.retry_at <= current,
            # Exact JSON numeric revision: missing, textual or stale revisions
            # are not promoted. Do not cast untrusted JSON to INTEGER.
            cast(audit.verification_progress['_minion_revision'], String) == cast(Draft.revision, String),
            Review.manual == False, Review.safety_critical == False, Review.risk == 'NORMAL',
            Review.rating.between(1, 5), Draft.updated_by == '', Draft.text == Draft.original,
            func.json_array_length(Draft.edits) == 0,
            func.coalesce(proof['retry_at'].as_float(), 0) <= current,
            func.coalesce(Draft.quality['confirmed_repair']['status'].as_string(), '').notin_(('pending','blocked')),
            ~select(Publication.id).where(Publication.review_id == Review.id).exists(),
            ~select(GenerationClaim.review_id).where(GenerationClaim.review_id == Review.id,
                GenerationClaim.expires_at >= current).exists(),
            no_current_dedicated_check(store.id)))


def fair_handoff(db, job, store, current, baseline_id, baseline_rating, baseline_created, baseline_received):
    """Replace only a demonstrably ordinary handoff within the same band."""
    query = ordinary_handoffs(job, store, current)
    if not db.scalar(query.where(Review.id == baseline_id).limit(1)):
        return baseline_id, False
    turn = handoff_fair_turn(job.result)
    # Exact-current handoffs cannot be recent-missing-proof recoveries.
    # Preserve the existing recent-negative lane boundary and counters.
    recent_negative = recent_negative_review(current)
    baseline_recent_negative = is_recent_negative(baseline_rating, store.provider,
        baseline_created, baseline_received, current)
    query = query.where(recent_negative if baseline_recent_negative else ~recent_negative)
    if turn < 3:
        query = query.where(Review.rating.between(1, 3))
    elif turn < 6:
        from .negative_review_priority import textual_review
        query = query.where(Review.rating.between(4, 5), textual_review())
    # Prefer the oldest waiting handoff within the requested cohort; the
    # seventh turn is deliberately available to any ordinary handoff.
    chosen = db.scalar(query.order_by(ReviewLibraryAuditRow.updated_at,
        Review.created_at, Review.id).limit(1))
    return chosen or baseline_id, True


def candidate(db, job, current, *, with_lane=False, with_handoff=False):
    audit = ReviewLibraryAuditRow
    changed = func.coalesce(audit.verification_progress['_minion_revision'].as_integer(), -1) != Draft.revision
    handed_off = func.coalesce(audit.status == 'handoff', False)
    fresh = or_(audit.review_id.is_(None), changed, handed_off)
    retry = and_(audit.status == 'retry', audit.retry_at <= current)
    from .review_autonomy import active
    store = db.get(StoreProfile, job.result['account_id'])
    autonomous = bool(store and active(db, store.provider))
    connected = bool(autonomous and db.get(Account, store.id))
    recovery = recent_missing_proof(store, current, audit) if connected else false()
    deferred = and_(audit.status == 'technical_attention', audit.retry_at <= current,
        or_(Draft.quality['owner_rules']['failure_code'].as_string() == 'retry_exhausted',
            audit.verification_progress['_autonomy_deferred'].as_boolean() == True)) if autonomous else False
    from .auto_review_repair import LIVE_REPAIR_VERSION
    # Revisit old content failures once when the live repair algorithm has
    # materially improved. This is not a permanent hot retry loop. Restrict
    # the recovery lane to ordinary, untouched textual drafts; protected
    # reviews, reservations and manual edits retain their existing handling.
    improved_repair = and_(
        audit.status == 'attention',
        func.coalesce(audit.verification_progress['_live_repair_version'].as_string(), '') != LIVE_REPAIR_VERSION,
        Review.manual == False, Review.safety_critical == False, Review.risk == 'NORMAL',
        func.trim(Review.text) != '', Draft.quality_attention == True, Draft.quality_technical == False,
        Draft.quality_passed == False, Draft.updated_by == '', Draft.text == Draft.original,
        func.json_array_length(Draft.edits) == 0,
    ) if autonomous else False
    prefer_fresh = job.result.get('last_lane') == 'retry'
    progress = audit.verification_progress
    repaired = progress['_minion_pending_repair']['proof']
    remaining = (func.coalesce(repaired['semantic_groups'].as_integer(), progress['semantic_groups'].as_integer(), 1000)
        - func.coalesce(repaired['verified_groups'].as_integer(), progress['verified_groups'].as_integer(), 0))
    continuing = func.coalesce(continuation_check(current), False)
    order = [continuing.desc(), case((continuing, remaining), else_=0)]
    if autonomous:
        # Keep started verification ahead of new work. Give recent complaints
        # three turns, then a turn to other eligible work if any exists.
        recent_negative = recent_negative_review(current, recovery)
        ordinary_turn = int(job.result.get('recent_negative_streak', 0)) >= RECENT_NEGATIVE_BURST
        order.append(case((recent_negative, int(ordinary_turn)), else_=int(not ordinary_turn)))
    order.append(handed_off.desc())
    if autonomous:
        # Renewed evidence is useful live work, but give existing work a
        # turn after a small burst. Do not outrank a saved continuation or
        # explicit handoff in its current lane.
        ordinary_turn = int(job.result.get('recent_missing_proof_streak', 0)) >= RECENT_MISSING_PROOF_BURST
        order.append(case((recovery, int(ordinary_turn)), else_=int(not ordinary_turn)))
    order.append(fresh.desc() if prefer_fresh else fresh.asc())
    recent_stamp = case((Review.created_at >= Review.received_at, Review.created_at), else_=Review.received_at)
    order.extend([case((recovery, recent_stamp), else_=Review.created_at).desc(), Review.id])
    query = (select(Review.id, recovery.label('recent_missing_proof'), Review.rating, Review.created_at,
        Review.received_at, handed_off.label('handoff')).join(Draft, Draft.review_id == Review.id)
        .outerjoin(audit, and_(audit.job_id == job.id, audit.review_id == Review.id))
        .where(
            Review.wb_account_id == job.result['account_id'], eligible_review(autonomous),
            ~select(GenerationClaim.review_id).where(GenerationClaim.review_id == Review.id,
                GenerationClaim.expires_at >= current).exists(),
            or_(and_(Draft.quality_attention == True, Draft.quality_technical == False),
                interrupted_text_check(), audit.status.in_(('retry', 'handoff')), deferred,
                # A nontechnical pending check may have no attention flag.
                # Recover all textual reviews through the ordinary verifier,
                # regardless of rating; retain the existing low-rating lane
                # for eligible reviews without text. Selection is not approval.
                and_(or_(Review.rating.between(1, 3),
                         and_(Review.rating.between(4, 5), func.trim(Review.text) != '')),
                     Draft.quality_pending == True,
                     Draft.quality_technical == False) if autonomous else False,
                recovery,
                and_(or_(Review.manual == True, Review.safety_critical == True, Review.risk != 'NORMAL'),
                     func.coalesce(Draft.quality['protected_delivery']['passed'].as_boolean(),False)==False) if autonomous else False),
            or_(fresh, retry, deferred, improved_repair),
        ).order_by(*order).limit(1))
    row = db.execute(query).one_or_none()
    if not row:
        return None
    review_id, recovering = row[0], bool(row[1])
    fair = False
    if connected and not recovering and row[5]:
        review_id, fair = fair_handoff(db, job, store, current, review_id, row[2], row[3], row[4])
    if with_handoff:
        return review_id, recovering, fair
    return (review_id, recovering) if with_lane else review_id


async def run_step(job_id, session_factory=Session):
    from .review_library_audit import inspect_review

    with session_factory() as db:
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if not job or job.cancel_requested:
            return
        schedule = setting(db, 'automation_schedule', {})
        store = db.get(StoreProfile, job.result['account_id'])
        from .review_autonomy import active
        autonomous = bool(store and active(db, store.provider))
        enabled = enabled_for(db, schedule, store.provider if store else None)
        delivery = db.scalar(select(ReviewLibraryAuditRow).where(
            ReviewLibraryAuditRow.job_id == job_id, ReviewLibraryAuditRow.status == 'ready_to_deliver')
            .order_by(ReviewLibraryAuditRow.updated_at, ReviewLibraryAuditRow.review_id).limit(1))
        current = time.time()
        choice = candidate(db, job, current, with_handoff=True) if enabled and not delivery else None
        recover_missing_proof = bool(choice and choice[1])
        review_id = delivery.review_id if delivery else choice[0] if choice else None
        if not review_id:
            job.status = 'queued'
            job.result = {**job.result, 'handoff_at': None, 'continuation_pending': False, 'retry_at': time.time() + 120,
                'wait_reason': 'idle' if enabled else 'disabled',
                'message': 'Ожидает сложных отзывов' if enabled else 'Подготовка ответов выключена'}
            db.commit()
            return
        selected = db.get(Review, review_id) if autonomous and not delivery else None
        recent_negative = bool(selected and is_recent_negative(selected.rating, selected.marketplace,
            selected.created_at, selected.received_at, current, recover_missing_proof))
        revision = ((delivery.verification_progress or {}).get('_minion_revision') if delivery else
            db.scalar(select(Draft.revision).where(Draft.review_id == review_id)))
        prior = db.get(ReviewLibraryAuditRow, (job_id, review_id))
        same_revision = bool(prior and (prior.verification_progress or {}).get('_minion_revision') == revision)
        previous_attempts = prior.attempts if same_revision else 0
        prior_meta = dict(prior.verification_progress or {}) if prior and same_revision else {}
        fair_handoff_slice = bool(choice and choice[2] and same_revision and prior.status == 'handoff')
        from .auto_review_repair import LIVE_REPAIR_VERSION
        if (autonomous and same_revision and prior.status == 'attention'
                and prior_meta.get('_live_repair_version') != LIVE_REPAIR_VERSION):
            previous_attempts = 0  # One new repair cycle, not old exhausted counters.
        if (autonomous and same_revision and prior.status == 'technical_attention'
                and prior.retry_at <= time.time()):
            # Exhaustion of a temporary service error is not a permanent manual task.
            # Start a new bounded cycle; retain the text, completed groups and all guards.
            previous_attempts = 0
            prior.attempts, prior.status, prior.retry_at = 0, 'retry', 0
            prior.verification_progress = {**prior_meta, 'check_failures': 0}
            draft = db.scalar(select(Draft).where(Draft.review_id == review_id, Draft.revision == revision))
            if draft:
                quality = draft.quality or {}
                rules = quality.get('owner_rules') or {}
                if rules.get('failure_code') == 'retry_exhausted':
                    draft.quality = {**quality, 'passed': False, 'owner_rules': {
                        **rules, 'passed': False, 'checked': False, 'retryable': True, 'check_failures': 0}}
            db.commit()
        if prior and not same_revision:
            prior.verification_progress = None
            db.commit()

    try:
        if delivery:
            outcome = {'status': 'verified', 'input_key': delivery.input_key, 'template_id': delivery.template_id}
        else:
            outcome = await inspect_review(job_id, review_id, session_factory, live_minion=True)
    except GenerationBusy:
        outcome = {'status': 'retry', 'failure_code': 'generation_busy', 'issues': ['Черновик уже обрабатывается']}
    except ReplyValidationError as error:
        # The candidate is invalid, not the entire store worker. In particular
        # auto_review_repair validates the new model output before committing it.
        # Keep the original draft and use the existing per-review retry budget.
        # Other ValueErrors remain visible as real job failures.
        outcome = {'status': 'retry', 'failure_code': 'invalid_reply_content',
                   'issues': [str(error)]}
    except (TimeoutError, ValueError) as error:
        failure = verification_failure(error)
        if failure['failure_code'] == 'verification_error' and not str(error).startswith((
                'Некорректный ответ модели', 'Локальная модель не завершила ответ')):
            raise
        outcome = {'status': 'retry' if failure['retryable'] or failure['failure_code'] == 'verification_error'
            else 'technical_attention', 'failure_code': failure['failure_code'], 'issues': [
                'Модель вернула неполный ответ' if failure['failure_code'] == 'verification_error' else failure['reason']]}
    except Exception as error:
        from .batch_processing import transient
        if not transient(error):
            raise
        outcome = {'status': 'retry', 'issues': [verification_failure(error)['reason']]}

    with session_factory() as db:
        job = db.get(Job, job_id)
        if not job or job.cancel_requested:
            return
        checked_revision = revision + int(bool(outcome.get('auto_repaired')))
        if outcome['status'] == 'verified':
            from .scheduled_publication import queue_minion_reply
            delivery_issue = queue_minion_reply(db, review_id, checked_revision)
            if delivery_issue:
                outcome = {**outcome, 'status': 'retry', 'continuation': False,
                    'issues': [delivery_issue], 'failure_code': 'delivery_recheck'}
        # Lease contention is not a failed model check. A competing operation
        # can acquire the review after candidate selection; retry without
        # consuming the verification budget or discarding completed groups.
        busy = outcome.get('failure_code') == 'generation_busy'
        attempts = previous_attempts + int(not outcome.get('continuation') and not busy)
        stopped = outcome['status'] == 'technical_attention' or (
            outcome['status'] == 'retry' and not busy and attempts >= MAX_CHECK_FAILURES)
        deferred_retry = bool(stopped and autonomous and (outcome.get('failure_code') in ('supervisor_unavailable','protected_check_unavailable','retry_exhausted') or outcome['status']=='retry'))
        if stopped:
            draft = db.scalar(select(Draft).where(Draft.review_id == review_id,
                Draft.revision == checked_revision).with_for_update())
            if draft and draft.quality_passed is not True and outcome.get('failure_code') not in ('supervisor_unavailable','protected_check_unavailable'):
                quality = draft.quality or {}
                rules = quality.get('owner_rules') or {}
                failure_code = ('retry_exhausted' if outcome['status'] == 'retry' else
                                outcome.get('failure_code') or rules.get('failure_code') or 'minion_stopped')
                deferred_retry = deferred_retry or bool(autonomous and failure_code == 'retry_exhausted')
                draft.quality = {**quality, 'passed': False, 'owner_rules': {
                    **rules, 'status': 'error', 'retryable': False, 'technical_error': True,
                    'continuation': False, 'checked': False, 'passed': False, 'retry_at': 0,
                    'failure_code': failure_code}}
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update()
            .execution_options(populate_existing=True))
        if job.cancel_requested:
            return
        row = db.get(ReviewLibraryAuditRow, (job_id, review_id))
        if row is None:
            row = ReviewLibraryAuditRow(job_id=job_id, review_id=review_id, status='retry')
            db.add(row)
        row.attempts = attempts
        row.status = 'technical_attention' if stopped else outcome['status']
        row.retry_at = time.time() + (0 if outcome.get('continuation') else retry_delay(row.attempts)) if row.status == 'retry' else 0
        if not busy:
            row.input_key = outcome.get('input_key', '')
            row.template_id = outcome.get('template_id', '')
        row.issues = outcome.get('issues', [])
        row.updated_at = now()
        row.verification_progress = {**(row.verification_progress or {}), '_minion_revision': checked_revision}
        if outcome.get('failure_code') == 'invalid_reply_content':
            # Do not resume a rejected, uncommitted candidate on every retry.
            # The saved reply, its revision, and completed checks of that
            # original text remain intact. Nothing becomes publication proof.
            row.verification_progress.pop('_minion_pending_repair', None)
            row.verification_progress.pop('_minion_pending_supervisor', None)
            row.verification_progress['_last_failure_code'] = 'invalid_reply_content'
        elif not busy:
            row.verification_progress.pop('_last_failure_code', None)
        if row.status == 'attention':
            row.verification_progress = {**row.verification_progress, '_live_repair_version': LIVE_REPAIR_VERSION}
        if prior_meta.get('_context_handoff'):
            row.verification_progress = {**row.verification_progress, '_context_handoff': prior_meta['_context_handoff']}
        if deferred_retry:
            from .review_autonomy import retry_delay as deferred_delay
            cycle = int(prior_meta.get('_autonomy_retry_round', 0)) + 1
            row.retry_at = time.time() + deferred_delay(cycle)
            row.verification_progress = {**row.verification_progress, '_autonomy_retry_round': cycle, '_autonomy_deferred': True}
            row.issues = [*row.issues, 'Временная ошибка: запланирован автоматический повтор.']
        elif prior_meta.get('_autonomy_retry_round') and row.status == 'retry':
            row.verification_progress = {**row.verification_progress, '_autonomy_retry_round': prior_meta['_autonomy_retry_round']}
        db.flush()
        more_handoffs = db.scalar(select(ReviewLibraryAuditRow.review_id)
            .join(Review, Review.id == ReviewLibraryAuditRow.review_id).join(Draft, Draft.review_id == Review.id)
            .where(ReviewLibraryAuditRow.job_id == job.id, ReviewLibraryAuditRow.status == 'handoff',
                eligible_review(autonomous)).limit(1))
        more_continuations = db.scalar(select(ReviewLibraryAuditRow.review_id)
            .join(Review, Review.id == ReviewLibraryAuditRow.review_id).join(Draft, Draft.review_id == Review.id)
            .where(ReviewLibraryAuditRow.job_id == job.id, eligible_review(autonomous), continuation_check(time.time())).limit(1))
        job.status = 'queued'
        state = {k: v for k, v in job.result.items() if k not in ('failure_attempts', 'error_type', 'detail')}
        new_handoff = state.get('handoff_at') if more_handoffs else None
        if fair_handoff_slice and not busy:
            state['handoff_fair_turn'] = (handoff_fair_turn(state) + 1) % HANDOFF_FAIR_CYCLE
        if autonomous and not delivery:
            state['recent_negative_streak'] = (min(RECENT_NEGATIVE_BURST,
                int(state.get('recent_negative_streak', 0)) + 1) if recent_negative else 0)
            state['recent_missing_proof_streak'] = (min(RECENT_MISSING_PROOF_BURST,
                int(state.get('recent_missing_proof_streak', 0)) + 1) if recover_missing_proof else 0)
        job.result = {**state, 'processed': job.result.get('processed', 0) + int(row.status != 'retry'),
            'verified': job.result.get('verified', 0) + int(row.status == 'verified'),
            'needs_person': job.result.get('needs_person', 0) + int(row.status in ('attention', 'blocked', 'technical_attention') and not deferred_retry),
            'handoff_at': new_handoff, 'continuation_pending': bool(more_continuations),
            'retry_at': 0 if new_handoff or more_continuations else time.time() + 5,
            'last_progress_at': now(), 'wait_reason': 'cadence',
            'last_lane': 'retry' if same_revision else 'new',
            'last_item_failure_code': outcome.get('failure_code') or '',
            'invalid_reply_retries': int(state.get('invalid_reply_retries', 0)) +
                int(outcome.get('failure_code') == 'invalid_reply_content'),
            'message': ('Ответ не прошёл проверку содержания; повтор отложен для этого отзыва'
                        if outcome.get('failure_code') == 'invalid_reply_content'
                        else 'Миньон завершил этап проверки')}
        learn_case = row.status == 'attention' and bool(row.issues) and setting(db, 'auto_case_rules_enabled', False)
        if row.status == 'verified' and not delivery:
            # This durable worker never becomes completed during ordinary
            # operation. A genuinely verified slice demonstrates recovery of
            # the STORE JOB, not that every deferred review is now valid.
            # Idle, retry and attention slices cannot clear the old incident.
            from . import notification_center
            notification_center.safely(db, notification_center.resolve_incident,
                                       'job:review_minion', job.result['account_id'])
        db.commit()

    if learn_case:
        # A scoped policy change can queue a new audit. Save the minion's
        # result first so it cannot overwrite that audit's updated state.
        from .library_workspace import suggest_case_rule
        with session_factory() as db:
            draft = db.scalar(select(Draft).where(Draft.review_id == review_id))
            review = db.get(Review, review_id)
            if draft and draft.revision == checked_revision and review and not review.is_answered:
                row = db.get(ReviewLibraryAuditRow, (job_id, review_id))
                if row:
                    suggest_case_rule(db, row, review)
                    db.commit()
