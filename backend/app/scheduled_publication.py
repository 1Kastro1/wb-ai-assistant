"""Durable, explicitly enabled publication of verified saved replies. No generation."""
import asyncio
import time
from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import select, func, or_, and_
from .db import Session, Setting, Job, User, StoreProfile, Account, Review, Draft, Product, Publication, Action, Activity, setting, now

KIND = 'scheduled_publication'
PROVIDERS = ('wb', 'ozon', 'yandex')
BATCH_SIZE = 200
LIVE_BURST = 8
ARCHIVE_BACKOFF_SECONDS = 60
FIELDS = ('publication_enabled', 'publication_hours', 'publication_reviews', 'publication_questions', 'publication_low_ratings', 'publication_all_low_ratings', 'autonomous_reviews')


def market_enabled(schedule, provider):
    return (schedule.get('publication_markets') or {}).get(provider, True)


def availability_reason(db):
    from .config import REAL_PUBLISH
    if not REAL_PUBLISH or setting(db, 'test_mode', True) or setting(db, 'safe_mode', False):
        return 'Для автоматической отправки нужен рабочий режим с разрешённой публикацией.'
    if not setting(db, 'assistant_enabled', True):
        return 'Ассистент выключен.'
    return ''


def blocked_reason(db, schedule):
    reason = availability_reason(db)
    if reason:
        return reason
    actor = db.get(User, schedule.get('publication_authorized_by', ''))
    if not actor or not actor.enabled or actor.role != 'owner':
        return 'Владелец должен включить и сохранить автоматическую выгрузку.'
    return ''


def authorized_job(db, job_id, *, lock=False):
    statement = select(Setting).where(Setting.key == 'automation_schedule')
    row = db.scalar(statement.with_for_update() if lock else statement)
    schedule = dict(row.value or {}) if row else {}
    job = db.get(Job, job_id, populate_existing=True)
    if (not job or job.kind != KIND or job.cancel_requested or job.status not in ('queued', 'running')
        or not schedule.get('enabled') or not schedule.get('publication_enabled')
        or not schedule.get('publication_authorization')
        or schedule.get('publication_authorization') != (job.result or {}).get('authorization')):
        raise ValueError('Автоматическая выгрузка остановлена или расписание изменилось.')
    reason = blocked_reason(db, schedule)
    store_id = (job.result or {}).get('account_id')
    store = db.get(StoreProfile, store_id)
    if reason or not store or store.provider not in PROVIDERS or not db.get(Account, store_id):
        raise ValueError(reason or 'Магазин больше не подключён.')
    if not market_enabled(schedule, store.provider):
        raise ValueError('Автоматическая выгрузка для этого маркетплейса выключена.')
    return schedule, job


RESTORE_WINDOW = 'Отзыв вне периода возобновлённой выгрузки.'
RESTORE_QUALITY = 'Для выгрузки нужна актуальная проверка с оценкой не ниже порога магазина.'
RESTORE_PAUSE = 15


def _restore_window(review, schedule):
    """Compare provider instants, not the import time of an archive page."""
    lower = schedule.get('publication_review_since')
    if lower is None or review.marketplace.endswith('_question'):
        return True
    try:
        return datetime.fromisoformat(review.created_at) >= datetime.fromisoformat(lower)
    except (ValueError, TypeError):
        return False


def candidate_query(store_id, schedule, cursor=None):
    question = Review.marketplace.like('%_question')
    kinds = []
    if schedule.get('publication_reviews', True):
        kinds.append(and_(~question, Review.rating >= 4))
    if schedule.get('publication_low_ratings', False):
        kinds.append(and_(~question, Review.rating.between(1, 3)))
    if schedule.get('publication_questions', True):
        kinds.append(question)
    query = select(Review).join(Draft, Draft.review_id == Review.id).where(
        Review.wb_account_id == store_id, Review.is_answered == False, or_(Review.status == 'draft_ready', and_(
            Review.status == 'manual_review', Review.rating >= 4, ~question, Draft.quality_technical == True), and_(
            Review.status == 'manual_review', Review.rating.between(1, 3), ~question,
            bool(schedule.get('publication_low_ratings', False)))),
        or_(and_(Review.manual == False, Review.safety_critical == False, Review.risk == 'NORMAL'),
            and_(~question,Draft.quality['protected_delivery']['passed'].as_boolean()==True)
            if schedule.get('autonomous_reviews') else False),
        or_(and_(Draft.quality_passed == True, Draft.quality_pending == False, Draft.quality_technical == False,
                 Draft.quality_attention == False),
            and_(Review.rating >= 4, ~question, Draft.quality_technical == True)),
        or_(*kinds) if kinds else False,
        ~select(Publication.id).where(Publication.review_id == Review.id,
            Publication.status != 'retryable').correlate(Review).exists())
    # Exclude known unsupported cases before scanning, not thousands of times
    # in the send loop. The provider's actual publication guard remains intact.
    query = query.where(~and_(Review.marketplace == 'ozon', func.trim(Review.text) == ''))
    from .manual_question_draft import MODEL as MANUAL_QUESTION,FIT_MODEL as MANUAL_FIT
    query=query.where(~Draft.model.in_((MANUAL_QUESTION,MANUAL_FIT)))
    lower = schedule.get('publication_review_since')
    if isinstance(lower, str) and lower:
        # Coarse index bound. Recheck the exact instant even on priority handoffs.
        query = query.where(or_(question, Review.created_at >= lower[:10]))
    if cursor:
        query = query.where(or_(Review.created_at < cursor[0],
            and_(Review.created_at == cursor[0], Review.id < cursor[1])))
    return query.order_by(Review.created_at.desc(), Review.id.desc())


def recover_positive_verdict(db, review, draft):
    """Fresh local verification of unchanged saved praise, without generation.

    Runs before eligibility, never grants publication authorization. All normal
    schedule, revision, provider and duplicate-publication guards still run.
    """
    from .rule_retry import technical_check
    from .rule_execution import verified_positive_reply
    from .services import assess_reply, review_verified_facts, matching_owner_rules
    from .owner_reply_policy import saved_rule_quality, attach_rule_quality
    from .editorial_trial import draft_trial
    if not review or not draft or draft_trial(draft) or not technical_check(draft.quality):
        return False
    review = db.scalar(select(Review).where(Review.id == review.id).with_for_update().execution_options(populate_existing=True))
    draft = db.scalar(select(Draft).where(Draft.id == draft.id).with_for_update().execution_options(populate_existing=True))
    if (not review or not draft or draft_trial(draft) or review.is_answered or review.status not in ('draft_ready', 'manual_review') or
        db.scalar(select(Publication.id).where(Publication.review_id == review.id))):
        return False
    product = db.get(Product, review.product_id)
    rules = matching_owner_rules(db, product)
    if not verified_positive_reply(draft.text, review, rules, product=product):
        return False
    facts = review_verified_facts(db, review, product, rules)
    quality = assess_reply(review, product, draft.text, facts)
    verdict = saved_rule_quality(draft.text, rules, review=review)
    if not quality['passed'] or not verdict['passed']:
        return False
    draft.quality = attach_rule_quality({**(draft.quality or {}), **quality,
                                      'text_issues': list(quality.get('issues', []))}, verdict)
    review.status = 'draft_ready'
    from .learned_reply_templates import remember_template
    remember_template(db, review, product, rules, facts, draft)
    db.flush()
    return True


def eligibility_reason(db, review, draft, schedule):
    from .manual_question_draft import is_manual
    if is_manual(draft):return 'Собственный ответ на вопрос отправляется только после явного подтверждения.'
    from .editorial_trial import draft_trial,BLOCKED as TRIAL_BLOCKED
    if draft_trial(draft):
        return TRIAL_BLOCKED
    from .pending_canary import RETIREMENT
    retired = setting(db, RETIREMENT)
    if review and isinstance(retired, dict) and review.id == retired.get('review_id'):
        return TRIAL_BLOCKED
    from .editorial_audit_gate import issue as editorial_issue
    if reason:=editorial_issue(db,review,draft):return reason
    from .services import matching_owner_rules, saved_rule_quality, validate_reply
    low = bool(review and not review.marketplace.endswith('_question') and 1 <= review.rating <= 3)
    if not review or not draft or review.is_answered or review.status not in (('draft_ready', 'manual_review') if low else ('draft_ready',)):
        return 'Ответ больше не готов к отправке.'
    if schedule.get('publication_review_since') is not None and not review.marketplace.endswith('_question'):
        from .live_canary import SOURCE
        from .pending_canary import MARKER
        if any(tag in (draft.quality or {}) for tag in (SOURCE, MARKER)):
            return TRIAL_BLOCKED
    if not _restore_window(review, schedule):
        return RESTORE_WINDOW
    from .publication_constraints import publication_restriction
    restriction = publication_restriction(review)
    if restriction:
        return restriction
    if (review.sections or {}).get('_context_pending'):
        return 'Wildberries ещё не передал связанный отзыв. Выгрузка продолжится после синхронизации.'
    question = review.marketplace.endswith('_question')
    provider = review.marketplace.removesuffix('_question')
    store = db.get(StoreProfile, review.wb_account_id)
    if not store or provider != store.provider or provider not in PROVIDERS:
        return 'Маркетплейс обращения не совпадает с магазином.'
    from .protected_review_delivery import protected, admitted
    from .review_autonomy import delivery_checks_enabled, enabled, EVIDENCE_STALE
    if protected(review):
        if question or not delivery_checks_enabled(schedule,review.marketplace):
            return 'Нужна личная проверка или этот тип ответов выключен.'
        product=db.get(Product,review.product_id)
        from .services import review_verified_facts
        if not product:
            return 'Товар не найден.'
        rules=matching_owner_rules(db,product)
        if not admitted(review,product,draft,rules,review_verified_facts(db,review,product,rules),schedule):
            return EVIDENCE_STALE
    if (not question and (not schedule.get('publication_low_ratings', False) if low else not schedule.get('publication_reviews', True)) or
        question and not schedule.get('publication_questions', True)):
        return 'Нужна личная проверка или этот тип ответов выключен.'
    if low and not schedule.get('publication_all_low_ratings', False):
        from .low_rating_templates import approved_template
        if not approved_template(db, review, draft):
            return 'Для низкой оценки нет подходящего проверенного шаблона. Нужна личная проверка.'
    publication = db.scalar(select(Publication).where(Publication.review_id == review.id))
    if publication:
        from .publication_reconciliation import can_retry
        if not can_retry(db, publication, review, schedule=schedule):
            return 'Публикация уже выполнялась или ожидает безопасного повтора.'
    from .confirmed_reply_repair import BLOCKED, UNCHECKED, confirmed_issue, repair_unverified
    if confirmed_issue(review, draft.text):
        from .review_autonomy import CONTENT_STALE
        return CONTENT_STALE if not question and enabled(schedule, review.marketplace) else BLOCKED
    if repair_unverified(draft.quality):
        return EVIDENCE_STALE if not question and enabled(schedule, review.marketplace) else UNCHECKED
    quality = draft.quality or {}
    if quality.get('passed') is not True or quality.get('text_issues'):
        return 'Сначала завершите проверку текста.'
    if quality.get('owner_rules') is not None and not isinstance(quality['owner_rules'], dict):
        return 'Сначала завершите проверку правил.'
    previous = quality.get('owner_rules') or {}
    from .review_context import STALE_CONTEXT, context_current
    if not context_current(review, draft.text, previous):
        return STALE_CONTEXT
    if (previous.get('technical_error') or previous.get('checked') is False or
        previous.get('status') in ('error', 'pending') or previous.get('violations') or
        previous and previous.get('passed') is not True):
        return 'Сначала завершите проверку правил.'
    product = db.get(Product, review.product_id)
    from .production_date import publication_issue
    if question and (date_issue := publication_issue(db, review, product, draft.text)):
        return date_issue
    rules = matching_owner_rules(db, product, for_questions=question)
    from .simple_question_templates import STALE, stale_question_template
    if question and stale_question_template(db, review, draft, product, rules):
        return STALE
    if not saved_rule_quality(draft.text, rules, quality.get('owner_rules'), review=review)['passed']:
        return EVIDENCE_STALE if not question and enabled(schedule, review.marketplace) else 'Сначала проверьте ответ по актуальным правилам.'
    if question:
        from .question_research import publication_issue as official_publication_issue
        if issue := official_publication_issue(review, product, draft):
            return issue
        from .fitment_catalog import uniqom_publication_issue
        if issue := uniqom_publication_issue(db, review, product, draft):
            return issue
        if quality.get('fitment', {}).get('status') in ('NEEDS_CATALOG', 'CONFLICT'):
            return 'Нужна проверка применяемости по каталогу.'
    try:
        if validate_reply(draft.text) != draft.text or provider == 'yandex' and len(draft.text) > 4096:
            from .review_autonomy import CONTENT_STALE
            return CONTENT_STALE if not question and enabled(schedule, review.marketplace) else 'Текст требует исправления перед отправкой.'
        if not question:
            from .reply_policy import semantic_reply_issues
            from .services import assess_reply, review_verified_facts
            facts = review_verified_facts(db, review, product, rules)
            if semantic_reply_issues(review, product, draft.text, verified_facts=facts):
                from .review_autonomy import enabled, CONTENT_STALE
                return CONTENT_STALE if enabled(schedule, review.marketplace) else 'Ответ не соответствует содержанию отзыва.'
            from .review_autonomy import delivery_issue, enabled, CONTENT_STALE
            assessment = assess_reply(review, product, draft.text, facts)
            if not assessment['passed']:
                return CONTENT_STALE if enabled(schedule, review.marketplace) else 'Текст не прошёл актуальную оценку качества.'
            if issue := delivery_issue(review, product, draft, rules, facts, schedule):
                return issue
            if schedule.get('publication_review_since') is not None:
                minimum = schedule.get('min_quality', 96)
                if (previous.get('checked') is not True or not previous.get('checked_at')
                        or any(type(score) not in (int, float) or not minimum <= score <= 100
                               for score in (quality.get('score'), assessment.get('score')))):
                    return RESTORE_QUALITY
    except ValueError:
        from .review_autonomy import CONTENT_STALE
        return CONTENT_STALE if not question and enabled(schedule, review.marketplace) else 'Текст требует проверки.'
    return ''


def enqueue(db, schedule, store, current, *, target=None):
    if not schedule.get('publication_enabled') or not market_enabled(schedule, store.provider) or blocked_reason(db, schedule):
        return False
    if not schedule.get('publication_ready_since'):
        activation=setting(db,'live-review-pipeline-v1',{}) or {}
        schedule['publication_ready_since']=activation.get('at') or datetime.fromtimestamp(current-86400,timezone.utc).isoformat()
    last_key = f'last_publication:{store.id}'
    if not target and current - float(schedule.get(last_key, 0)) < int(schedule.get('publication_hours', 1)) * 3600:
        return False
    active = db.scalar(select(Job).where(Job.kind == KIND, Job.status.in_(('queued', 'running')),
        Job.cancel_requested == False, Job.result['account_id'].as_string() == store.id,
        Job.result['authorization'].as_string() == schedule.get('publication_authorization'))
        .order_by(Job.created_at).limit(1).with_for_update().execution_options(populate_existing=True))
    if active:
        if target:
            state = dict(active.result or {})
            archive_retry = state.pop('archive_retry_at', None)
            if archive_retry is not None and state.get('retry_at') == archive_retry:
                state['retry_at'] = 0
            active.result = {**state, 'priority_reviews': {**state.get('priority_reviews', {}), **target},
                'has_priority_reviews': True}
        elif (active.result or {}).get('priority_only'):
            active.result = {**active.result, 'priority_only': False}
            schedule[last_key] = current
        return False
    result = {
        'account_id': store.id, 'scheduled': True, 'authorization': schedule.get('publication_authorization'),
        'requested_by': schedule.get('publication_authorized_by'), 'cursor': None,
        'ready_since':schedule['publication_ready_since'],
        'scanned': 0, 'skipped': 0, 'published': 0, 'uncertain': 0,
        'message': 'Плановая выгрузка готовых ответов поставлена в очередь'}
    if target:
        result.update(priority_reviews=target, has_priority_reviews=True, priority_only=True,
            message='Проверенный ответ готов к отправке')
    else:
        schedule[last_key] = current
    db.add(Job(id=str(uuid4()), kind=KIND, priority=180, max_attempts=3, result=result))
    return True


def queue_verified_reply(db, review_id, revision, *, from_minion=False):
    row = db.scalar(select(Setting).where(Setting.key == 'automation_schedule').with_for_update()
        .execution_options(populate_existing=True))
    schedule = dict(row.value or {}) if row else {}
    if not (schedule.get('enabled') and schedule.get('publication_enabled')
        and schedule.get('publication_authorization')):
        return
    pair = db.execute(select(Review, Draft).join(Draft).where(Review.id == review_id,
        Draft.revision == revision, Review.status == 'draft_ready', Review.is_answered == False,
        Draft.quality_passed == True,
        Draft.quality['owner_rules']['checked'].as_boolean() == True,
        Draft.quality['owner_rules']['passed'].as_boolean() == True)).one_or_none()
    if not pair:
        return
    review, draft = pair
    store = db.get(StoreProfile, review.wb_account_id)
    if store and db.get(Account, store.id) and market_enabled(schedule, store.provider):
        reason = eligibility_reason(db, review, draft, schedule)
        if not reason:
            enqueue(db, schedule, store, time.time(), target={review_id: revision})
        else:
            from .review_autonomy import enabled, recoverable_delivery_issue
            if enabled(schedule, review.marketplace) and recoverable_delivery_issue(reason):
                if from_minion:
                    # Do not silently discard a new failure while this audit row
                    # is ready_to_deliver. The caller retains the bounded retry.
                    return reason
                from .review_minions import handoff_context
                handoff_context(db, draft, review)


def queue_minion_reply(db, review_id, revision):
    return queue_verified_reply(db, review_id, revision, from_minion=True)


def handoff_verified_draft(db, review, draft):
    """After the draft commit, queue its exact verified revision for delivery."""
    from .editorial_trial import draft_trial
    if draft_trial(draft):
        return
    proof = (draft.quality or {}).get('owner_rules') or {}
    if review.status == 'draft_ready' and proof.get('checked_at') and proof.get('passed') is True:
        queue_verified_reply(db, review.id, draft.revision)
        db.commit()


def consume_priority(job, review_id, revision):
    pending = dict(job.result.get('priority_reviews', {}))
    if pending.get(review_id) == revision:
        pending.pop(review_id)
    job.result = {**job.result, 'priority_reviews': pending, 'has_priority_reviews': bool(pending)}


def publication_counts(db, job):
    rows = db.execute(select(Publication.status, func.count())
        .where(Publication.scheduled_job_id == job.id).group_by(Publication.status)).all()
    counts = dict(rows)
    return {'published': counts.get('published', 0),
        'uncertain': sum(counts.get(key, 0) for key in ('in_flight', 'uncertain', 'mismatch')),
        'moderation': counts.get('answer_pending', 0), 'retryable': counts.get('retryable', 0),
        'rejected': counts.get('rejected', 0)}


def refresh_counts(db, job):
    job.result = {**(job.result or {}), **publication_counts(db, job)}


def finish(db, job, schedule, message):
    refresh_counts(db, job)
    job.status, job.progress = 'completed', 100
    state = dict(job.result or {})
    if not state.get('completion_logged'):
        actor = db.get(User, schedule['publication_authorized_by'])
        db.add(Activity(user_id=schedule['publication_authorized_by'], username=actor.username if actor else 'automation',
            method='POST', path='/jobs/scheduled-publication', status=200,
            details={'event': 'scheduled_publication_completed', 'store_id': state['account_id'], 'job_id': job.id,
                'published': state['published'], 'uncertain': state['uncertain']}))
    job.result = {**state, 'completion_logged': True, 'finished_at': now(), 'updated_at': now(), 'message': message}
    db.commit()


async def run_step(job_id, session_factory=Session):
    from .services import confirm_action
    started = time.monotonic()
    only_archive_skips = True
    for index in range(BATCH_SIZE):
        # Skip-only scans perform no provider await. Cooperate with peer
        # marketplaces and timers between committed items, outside a session.
        await asyncio.sleep(0)
        with session_factory() as db:
            try:
                schedule, job = authorized_job(db, job_id)
            except ValueError as error:
                job = db.get(Job, job_id)
                if job and job.status in ('queued', 'running'):
                    job.status = 'cancelled'
                    job.result = {**(job.result or {}), 'message': str(error), 'finished_at': now()}
                    db.commit()
                return
            state = dict(job.result or {})
            priority = next(iter(state.get('priority_reviews', {}).items()), None)
            # Each ambiguous attempt has a durable read-only reconciliation.
            # Its unique reservation blocks that review, not unrelated replies.
            from .publication_reconciliation import enqueue_due
            enqueue_due(db)
            # Approval time has its own cursor: a newly verified old review
            # must not wait behind the remaining archive scan.
            checked_at=Draft.quality['owner_rules']['checked_at'].as_string()
            activation=setting(db,'live-review-pipeline-v1',{}) or {}
            ready_since=state.get('ready_since') or schedule.get('publication_ready_since') or activation.get('at') or job.created_at
            candidates = candidate_query(state['account_id'], schedule)
            fresh=candidates.order_by(None).where(checked_at>=ready_since)
            ready_cursor=state.get('ready_cursor')
            if ready_cursor:
                fresh=fresh.where(or_(checked_at>ready_cursor[0],and_(checked_at==ready_cursor[0],Review.id>ready_cursor[1])))
            from_ready = False
            archive = None
            if not priority and not state.get('priority_only') and state.get('live_streak', 0) >= LIVE_BURST:
                archive = db.scalar(candidate_query(state['account_id'], schedule, state.get('cursor')).limit(1))
            if archive is not None:
                priority = None
                review = archive
            elif priority:
                pair = db.execute(candidates.add_columns(Draft)
                    .where(Review.id == priority[0], Draft.revision == priority[1])).one_or_none()
                if pair is None:
                    job = db.scalar(select(Job).where(Job.id == job_id).with_for_update()
                        .execution_options(populate_existing=True))
                    consume_priority(job, *priority)
                    job.status = 'cancelled' if job.cancel_requested else 'queued'
                    db.commit()
                    if job.cancel_requested or time.monotonic() - started >= 15:
                        return
                    continue
                review, draft = pair
            elif state.get('priority_only'):
                review = None
            else:
                review = db.scalar(fresh.order_by(checked_at, Review.id).limit(1))
                from_ready = review is not None
                if review is None:
                    review = db.scalar(candidate_query(state['account_id'], schedule, state.get('cursor')).limit(1))
            if not review:
                job = db.scalar(select(Job).where(Job.id == job_id).with_for_update()
                    .execution_options(populate_existing=True))
                if job.result.get('priority_reviews'):
                    job.status = 'cancelled' if job.cancel_requested else 'queued'
                    db.commit()
                    if job.cancel_requested or time.monotonic() - started >= 15:
                        return
                    continue
                finish(db, job, schedule, 'Выгрузка завершена. Новые готовые ответы попадут в следующий запуск.')
                return
            cursor = [review.created_at, review.id]
            review_id = review.id
            if not priority:
                draft = db.scalar(select(Draft).where(Draft.review_id == review.id))
            if from_ready:
                ready_cursor=[draft.quality['owner_rules']['checked_at'],review.id]
            if not priority:
                recover_positive_verdict(db, review, draft)
            reason = eligibility_reason(db, review, draft, schedule)
            from .confirmed_reply_repair import BLOCKED
            from .review_autonomy import recoverable_delivery_issue
            if recoverable_delivery_issue(reason):
                from .review_minions import handoff_context
                if not handoff_context(db, draft, review):
                    from .rule_change_recheck import enqueue_draft
                    enqueue_draft(db, draft, review, actor_id=schedule.get('publication_authorized_by', ''))
            elif reason == BLOCKED:
                from .draft_audit import manually_edited
                from .rule_retry import enqueue as enqueue_recheck
                if not manually_edited(draft) and not db.scalar(
                        select(Publication.id).where(Publication.review_id == review_id)):
                    enqueue_recheck(db, draft, review, schedule.get('publication_authorized_by', ''),
                                    confirmed_repair=True)
            elif not priority and reason and ('правил' in reason or 'проверку текста' in reason):
                from .rule_change_recheck import enqueue_draft
                enqueue_draft(db, draft, review, actor_id=schedule.get('publication_authorized_by', ''))
            if not reason and review.marketplace in ('wb','ozon'):
                from .editorial_audit_gate import lock_transition,scope as editorial_scope
                lock_transition(db,review.wb_account_id)
                if editorial_scope(db,review)[0]!='off':
                    current_review=db.scalar(select(Review).where(Review.id==review_id).with_for_update().execution_options(populate_existing=True))
                    current_draft=db.scalar(select(Draft).where(Draft.review_id==review_id).with_for_update().execution_options(populate_existing=True))
                    if (not current_review or not current_draft or current_review.wb_account_id!=state['account_id']
                            or (priority and current_draft.revision!=priority[1])):reason='Черновик или магазин изменился; нужна новая проверка.'
                    else:
                        review,draft=current_review,current_draft
                        reason=eligibility_reason(db,review,draft,schedule)
            aid = None
            backlog = (not reason and not review.marketplace.endswith('_question')
                       and schedule.get('publication_review_since') is not None
                       and schedule.get('publication_resume_at')
                       and datetime.fromisoformat(review.created_at) < datetime.fromisoformat(schedule['publication_resume_at']))
            if not reason:
                action = Action(id=str(uuid4()), kind='publish', payload={
                    'scheduled_job_id': job_id, 'items': [{'review_id': review.id, 'draft_id': draft.id,
                        'revision': draft.revision, 'text': draft.text, 'rating': review.rating,
                        'manual': False, 'kind': 'question' if review.marketplace.endswith('_question') else 'review'}],
                    'excluded': [], 'test_mode': False})
                db.add(action); db.commit(); aid = action.id
                try:
                    await confirm_action(db, aid, actor_id=schedule['publication_authorized_by'], scheduled_job_id=job_id)
                except ValueError as error:
                    db.rollback()
                    action = db.get(Action, aid)
                    if action and action.status == 'pending':
                        action.status = 'cancelled'; db.commit()
                    reason = str(error)
            # Keep pending updates to an existing repair worker and audit row.
            job = db.scalar(select(Job).where(Job.id == job_id).with_for_update()
                .execution_options(populate_existing=True))
            if priority:
                consume_priority(job, *priority)
            outcome = db.scalar(select(Publication.status).where(Publication.review_id == review_id,
                Publication.scheduled_job_id == job_id)) if aid else None
            reasons=dict((job.result or {}).get('skip_reasons') or {})
            if reason:
                reason_key=reason[:160] if reason[:160] in reasons or len(reasons)<20 else 'Другие причины'
                reasons[reason_key]=int(reasons.get(reason_key,0))+1
            job.result = {**job.result, 'cursor': state.get('cursor') if from_ready or priority else cursor,
                'live_streak': min(LIVE_BURST, state.get('live_streak', 0) + 1) if from_ready or priority else 0,
                'ready_cursor':ready_cursor, 'scanned': int((job.result or {}).get('scanned', 0)) + 1,
                'processed': int((job.result or {}).get('scanned', 0)) + 1,
                'published': int((job.result or {}).get('published', 0)) + int(outcome == 'published'),
                'uncertain': int((job.result or {}).get('uncertain', 0)) + int(outcome in ('in_flight', 'uncertain', 'mismatch')),
                'skipped': int((job.result or {}).get('skipped', 0)) + int(bool(reason)),
                'last_reason': reason, 'updated_at': now(), 'last_served_at': now(),
                'message': 'Ответ передан на публикацию' if aid and not reason else 'Проверяем готовность ответов к отправке',
                'skip_reasons':reasons}
            job.status = 'cancelled' if job.cancel_requested else 'queued'
            only_archive_skips = only_archive_skips and not (from_ready or priority or aid) and bool(reason)
            slice_done = time.monotonic() - started >= 15 or index + 1 == BATCH_SIZE
            if (slice_done and only_archive_skips and job.status == 'queued'
                    and not job.result.get('priority_reviews') and not job.result.get('retry_at')):
                retry_at = time.time() + ARCHIVE_BACKOFF_SECONDS
                job.result = {**job.result, 'retry_at': retry_at, 'archive_retry_at': retry_at}
            if backlog and aid and job.status == 'queued':
                # Yield between backlog sends. New approvals do not clear this delay.
                job.result = {**job.result, 'retry_at': max(time.time() + RESTORE_PAUSE,
                              float(job.result.get('retry_at') or 0))}
                slice_done = True
            db.commit()
            if job.status in ('completed', 'cancelled') or slice_done:
                return


def runtime(db, schedule):
    reason = blocked_reason(db, schedule) if schedule.get('publication_enabled') else ''
    stores = []
    for store in db.scalars(select(StoreProfile).where(StoreProfile.provider.in_(PROVIDERS)).order_by(StoreProfile.created_at)):
        connected = db.get(Account, store.id) is not None
        job = db.scalar(select(Job).where(Job.kind == KIND, Job.result['account_id'].as_string() == store.id)
            .order_by(Job.created_at.desc()).limit(1))
        state = {**(job.result or {}), **publication_counts(db, job)} if job else {}
        pending = job and job.status in ('queued', 'running') and not job.cancel_requested
        selected = market_enabled(schedule, store.provider)
        last = float(schedule.get(f'last_publication:{store.id}', 0))
        due = max(time.time(), last + int(schedule.get('publication_hours', 1)) * 3600)
        stores.append({'id': store.id, 'name': store.name, 'provider': store.provider, 'connected': connected, 'enabled': selected,
            'status': job.status if job else 'idle', 'job_id': job.id if job else None,
            'scanned': state.get('scanned', 0), 'published': state.get('published', 0),
            'skipped': state.get('skipped', 0), 'uncertain': state.get('uncertain', 0),
            'message': state.get('message', ''), 'last_reason': state.get('last_reason', ''), 'finished_at': state.get('finished_at'),
            'updated_at': state.get('updated_at'), 'next_at': datetime.fromtimestamp(due, timezone.utc).isoformat()
            if connected and selected and schedule.get('publication_enabled') and not reason and not pending else None})
    return {'available': not availability_reason(db), 'availability_reason': availability_reason(db), 'blocked_reason': reason, 'stores': stores}


