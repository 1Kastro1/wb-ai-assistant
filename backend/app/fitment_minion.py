"""Server-owned part lookup and verified technical question retries."""
import time
from datetime import datetime, timedelta, timezone
from sqlalchemy import and_, or_, select
from .db import Account, Draft, Job, Review, Session, StoreProfile, Product, Publication, setting
from .generation_control import GenerationBusy, ReviewSkipped
from .vehicle_identifiers import vehicle_identifiers
from .fitment_catalog import oem_numbers, uniqom_publication_issue
from .shared_marketplaces import internet_fitment_enabled
from . import question_research as official

KIND = 'fitment_minion'
MARKETS = ('wb', 'ozon', 'yandex')
PAGE_SIZE = 40
RETRY_SECONDS = 300


def enabled(db, schedule):
    return bool(schedule.get('enabled') and schedule.get('question_drafts_enabled')
                and setting(db, 'assistant_enabled', True))


def enqueue(db, store, schedule):
    if store.provider not in MARKETS or not enabled(db, schedule):
        return
    job_id = f'{KIND}:{store.id}'
    if not db.get(Job, job_id):
        db.add(Job(id=job_id, kind=KIND, priority=235, max_attempts=1000000,
            result={'account_id': store.id, 'processed': 0, 'confirmed': 0, 'pending_catalog': 0,
                    'message': 'Миньон подбора деталей ожидает вопросы с VIN или FRAME'}))


def retryable_draft(db, question, draft):
    from .draft_audit import manually_edited
    if (not question or not draft or question.is_answered or question.manual
            or not question.marketplace.endswith('_question')
            or question.status in ('publishing', 'pending_confirmation', 'published')
            or not str(draft.model or '').startswith(('catalog-fitment-', 'question-web-', 'question-safety-'))
            or manually_edited(draft)
            or db.scalar(select(Publication.id).where(Publication.review_id == question.id))):
        return False
    product = db.get(Product, question.product_id)
    technical=official.kind(question,product)
    if technical:
        if not official.publication_issue(question, product, draft):
            return False
        stamp = (draft.quality or {}).get('question_research', {}).get('checked_at')
        wait = official.RETRY_SECONDS
    elif str(draft.model or '').startswith(('question-web-', 'question-safety-')):
        return False
    else:
        if not internet_fitment_enabled(db, question.wb_account_id):
            return False
        fit = (draft.quality or {}).get('fitment') or {}
        pending = fit.get('status') in ('NEEDS_CATALOG', 'CONFLICT')
        if not pending and not (fit.get('uniqom_api') and uniqom_publication_issue(
                db, question, product, draft)):
            return False
        stamp = fit.get('checked_at') or (fit.get('internet') or {}).get('checked_at')
        wait = RETRY_SECONDS
    if stamp:
        try:
            if time.time() - datetime.fromisoformat(stamp).timestamp() < wait:
                return False
        except (ValueError, TypeError):
            pass
    return True


async def run_step(job_id, session_factory=Session):
    from .services import generate_draft
    from .production_date import single_request

    with session_factory() as db:
        job = db.get(Job, job_id)
        if not job or job.cancel_requested:
            return
        state = job.result or {}
        store = db.get(StoreProfile, state.get('account_id'))
        schedule = setting(db, 'automation_schedule', {})
        if not store or not db.get(Account, store.id) or not enabled(db, schedule):
            job.status = 'queued'
            job.result = {**state, 'retry_at': time.time() + 120, 'wait_reason': 'disabled'}
            db.commit()
            return
        recent = (datetime.now(timezone.utc) - timedelta(days=max(1, int(schedule.get('drafts_days', 7))))).isoformat()
        retry = or_(Draft.model.startswith('catalog-fitment-'),
                    Draft.model.startswith('question-web-'),Draft.model.startswith('question-safety-'))
        query = select(Review, Draft).outerjoin(Draft, Draft.review_id == Review.id).where(
            Review.wb_account_id == store.id, Review.marketplace == store.provider + '_question',
            Review.is_answered == False, Review.status.not_in(('publishing', 'pending_confirmation', 'published')),
            Review.manual == False,
            or_(and_(Draft.id.is_(None), or_(Review.created_at >= recent, Review.received_at >= recent)),
                retry))
        if cursor := state.get('cursor'):
            query = query.where(or_(Review.created_at < cursor[0],
                and_(Review.created_at == cursor[0], Review.id > cursor[1])))
        rows = list(db.execute(query.order_by(Review.created_at.desc(), Review.id).limit(PAGE_SIZE)))
        cursor = None
        for question, existing in rows:
            cursor = [question.created_at, question.id]
            technical = official.kind(question, db.get(Product, question.product_id))
            if not (vehicle_identifiers(question.text) or oem_numbers(question.text) or technical) or single_request(question):
                continue
            if existing and not retryable_draft(db, question, existing):
                continue
            try:
                if existing:
                    draft = await generate_draft(db, question.id, catalog_only=True, retry_fitment_revision=existing.revision)
                else:
                    draft = await generate_draft(db, question.id, skip_existing=True, catalog_only=True)
            except ReviewSkipped:
                continue
            except GenerationBusy:
                job.result = {**state, 'retry_at': time.time() + 15, 'wait_reason': 'cadence'}
                break
            fitment = (draft.get('quality') or {}).get('fitment') or {}
            status = fitment.get('status')
            research = (draft.get('quality') or {}).get('question_research') or {}
            state = {**state, 'processed': state.get('processed', 0) + 1,
                'technical_verified': state.get('technical_verified',0) + int(research.get('status')=='verified'),
                'technical_pending': state.get('technical_pending',0) + int(research.get('status')=='pending'),
                'confirmed': state.get('confirmed', 0) + int(status in ('FIT', 'ALTERNATIVE')),
                'pending_catalog': state.get('pending_catalog', 0) + int(status in ('NEEDS_CATALOG', 'CONFLICT')),
                'message': ('Ответ проверен по официальным источникам' if research.get('status')=='verified'
                            else 'Официальные сведения уточняются' if research
                            else 'Подбор проверен по каталогу' if status in ('FIT', 'ALTERNATIVE')
                            else 'Вопрос сохранён для проверки по каталогу')}
            job.result = {**state, 'cursor': cursor, 'retry_at': time.time() + 10, 'wait_reason': 'cadence'}
            break
        else:
            job.result = {**state, 'cursor': cursor if len(rows) == PAGE_SIZE else None,
                'retry_at': time.time() + (10 if len(rows) == PAGE_SIZE else 120), 'wait_reason': 'idle'}
        job.status = 'queued'
        db.commit()
