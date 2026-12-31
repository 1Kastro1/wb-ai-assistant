import json
import os
import re
import zipfile
import csv
import secrets
import time
import hashlib
from .auth_throttle import login_blocked, record_failure
from .account_routes import account_router
from .server_diagnostics import diagnostics_router
import asyncio
import inspect
import shutil
from datetime import datetime, timedelta, timezone
from uuid import uuid4, uuid5, NAMESPACE_URL
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from typing import Annotated, Literal
from fastapi import FastAPI, Depends, Request, Response, HTTPException, UploadFile, File, Form, BackgroundTasks, Query
from fastapi.responses import JSONResponse, FileResponse
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from pydantic import BaseModel, Field, ConfigDict, StrictBool
from sqlalchemy import select, delete, text, func, case
from sqlalchemy.exc import IntegrityError
from .db import *
from .config import ORIGIN, ORIGINS, DATA, DATABASE, DATABASE_URL, MODEL, REAL_PUBLISH, SQLITE_STARTUP_HEALTH
from .security import digest, encrypt_secret, decrypt_secret, guard
from .integrations import ollama, wb, ozon, yandex, wb_token, provider_for, web_research
from .shared_marketplaces import internet_fitment_enabled, resolve_listing
from .product_search import product_search_condition
from .services import reviews_search, reviews_page, review_filter_counts, review_facets, analytics, quality_report, generate_draft, edit_draft, propose_publish, confirm_action, question_intent, remember_web_instruction_sources, draft_public, review_items
from .assistant import assistant
from .compatibility import import_catalog, validate_vin, check_compatibility
from .safety import mask_vin
from .maintenance import backup, portable_backup, portable_restore, portable_verify, database_health, recovery_snapshot
from . import voice
from .activity_history import activity_page, rule_details
from .generation_monitor import generation_metrics
from .read_cache import cached_read, clear_reads
from .request_latency import ROUTES as TIMED_READ_ROUTES, request_timings
from . import notification_center
from .process_lock import ProcessLock
from .batch_processing import cancellable_batch
from .automation_schedule import normalize_schedule, enqueue_due_jobs, enqueue_generation
from .queue_policy import next_job, other_waiting, QueueYield
from .queue_overview import queue_overview
from .product_search import knowledge_condition, priority_products
from .reviewed_knowledge import product_scope,product_owned,knowledge_report,refresh_reviewed_knowledge
from .fitment_catalog import import_cross_catalog, catalog_summary, VIN as FITMENT_VIN, vehicle_identifiers, vin_key, oem_numbers, fitment_answer, save_question_evidence


def recover_inflight_publications(db):
    for action in db.scalars(select(Action).where(Action.status == 'executing')):
        action.status = 'needs_review'
        action.result = {'message': 'Работа была прервана. Сверьте результат с WB до дальнейших действий.'}
    for publication in db.scalars(select(Publication).where(Publication.status == 'in_flight')):
        publication.status = 'uncertain'
        review = db.get(Review, publication.review_id)
        if review:
            review.status = 'manual_review'


@asynccontextmanager
async def lifespan(app):
    from alembic.config import Config
    from alembic import command
    cfg = Config(str(Path(__file__).parent.parent / 'alembic.ini'))
    cfg.set_main_option('script_location', str(Path(__file__).parent.parent / 'migrations'))
    command.upgrade(cfg, 'head')
    with Session() as db:
        from .verified_reply_library import install_default_complaint_templates
        install_default_complaint_templates(db)
        db.merge(StoreProfile(id='owner', name='Мой магазин', provider='wb'))
        legacy_hash = setting(db, 'password_hash')
        if legacy_hash and not db.scalar(select(func.count()).select_from(User)):
            db.add(User(id='owner', username='owner', display_name='Владелец', password_hash=legacy_hash, role='owner', position='Владелец', permissions=['*'], store_ids=['*'], enabled=True, must_change_password=False))
        if not setting(db, 'active_store'):
            set_setting(db, 'active_store', 'owner')
        if os.environ.get('WB_BACKGROUND_ROLE') != 'worker':
            from .external_answer_intake import invalidate_startup
            invalidate_startup(db)
        if os.environ.get('WB_BACKGROUND_ROLE') == 'api':
            recover_inflight_publications(db)
        db.commit()
    # A deployment/process restart must never resurrect a prior one-shot
    # consent. No marker is written on an ordinary unused installation.
    from .ozon_one_shot_proof import invalidate_existing_intent
    if not invalidate_existing_intent():
        import logging
        logging.getLogger(__name__).error('Пробное согласие заблокировано: не удалось записать защитный маркер.')
    if os.environ.get('WB_BACKGROUND_ROLE') == 'api':
        yield
        return
    with Session() as db:
        for job in db.scalars(select(Job).where(Job.status.in_(['queued','running']))):
            resumable_import = job.kind in ('products', 'reviews', 'questions')
            resumable_batch = job.kind in ('drafts', 'question_drafts', 'draft_audit', 'draft_recheck', 'review_library_audit', 'review_minion', 'fitment_minion', 'knowledge_research', 'wb_publish_prepare', 'wb_publish_send', 'wb_exclusions_audit', 'wb_excluded_recovery', 'scheduled_publication', 'publication_reconcile', 'review_complaint_scan', 'editorial_checked_drafts')
            waiting_reply = job.status == 'queued' and job.kind in ('single_draft', 'single_question_draft')
            stopped_review=job.kind=='drafts' and bool((job.result or {}).get('review_auto_stop_after_current'))
            if (resumable_import or resumable_batch or waiting_reply) and not job.cancel_requested and not stopped_review:
                job.status = 'queued'
                message = ('Проверка оснований для жалоб продолжится на сервере' if job.kind == 'review_complaint_scan' else
                           'Продолжение синхронизации после перезапуска' if resumable_import else 'Подготовка ответов продолжится на сервере')
                job.result = {**(job.result or {}), 'message': message}
            elif job.cancel_requested or stopped_review:
                job.status, job.result = 'cancelled', {**(job.result or {}), 'message': 'Задание отменено', 'current_reviews': []}
            else:
                job.status, job.result = 'interrupted', {**(job.result or {}), 'message':'Приложение перезапущено; повторите задание'}
        for job in db.scalars(select(Job).where(Job.status == 'completed', Job.progress < 100)):
            job.progress = 100
        if os.environ.get('WB_BACKGROUND_ROLE') != 'worker':
            recover_inflight_publications(db)
        row = db.scalar(select(Setting).where(Setting.key=='automation_schedule').with_for_update())
        from .automation_schedule import enqueue_review_work_for_connected_stores
        schedule = normalize_schedule(row.value if row else {})
        previous = dict(schedule)
        enqueue_review_work_for_connected_stores(db,schedule,time.time())
        if schedule != previous:
            set_setting(db,'automation_schedule',schedule)
        db.commit()
    from . import fbs_monitor, dimension_monitor
    fbs_task = asyncio.create_task(fbs_monitor.loop())
    dimension_task = asyncio.create_task(dimension_monitor.loop())
    scheduler_task = asyncio.create_task(scheduler_loop())
    queue_task = asyncio.create_task(run_job_queue())
    try:
        yield
    finally:
        dimension_task.cancel()
        fbs_task.cancel()
        scheduler_task.cancel()
        queue_task.cancel()
        await asyncio.gather(dimension_task, fbs_task, scheduler_task, queue_task, return_exceptions=True)


app = FastAPI(title='Ассистент маркетплейсов', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.state.maintenance = False
def allowed_origin(origin):
    return origin in ORIGINS


app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True, allow_methods=['GET', 'POST', 'PATCH', 'DELETE'], allow_headers=['Content-Type', 'X-CSRF-Token'])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver', 'assistant.blackmindworks.com'] + (['backend'] if os.environ.get('WB_CONTAINER') == '1' else []))


@app.middleware('http')
async def boundary(request, call_next):
    if app.state.maintenance and request.url.path != '/portable/restore':
        return JSONResponse({'detail': 'Выполняется восстановление данных. Повторите запрос после завершения.'}, 503)
    origin = request.headers.get('origin')
    if origin and not allowed_origin(origin):
        return JSONResponse({'detail': 'Недопустимый Origin'}, 403)
    upload_limit = 1024 * 1024 * 1024 if request.url.path == '/portable/restore' else 12 * 1024 * 1024
    try:
        length = int(request.headers.get('content-length', '0'))
    except ValueError:
        return JSONResponse({'detail': 'Некорректный размер запроса'}, 400)
    if length < 0:
        return JSONResponse({'detail': 'Некорректный размер запроса'}, 400)
    if length > upload_limit:
        return JSONResponse({'detail': 'Слишком большой запрос'}, 413)
    if request.method in ('POST', 'PATCH', 'DELETE') and not allowed_origin(origin):
        return JSONResponse({'detail': 'Нужен локальный Origin'}, 403)
    response = await call_next(request)
    actor = getattr(request.state, 'actor', None)
    if request.method in ('POST', 'PATCH', 'DELETE') and response.status_code < 400:
        clear_reads()
    if actor and request.method in ('POST', 'PATCH', 'DELETE') and (response.status_code < 400 or response.status_code >= 500):
        try:
            with Session() as audit_db:
                parts = [part for part in request.url.path.split('/') if part]
                entity_type = parts[0] if parts else ''
                entity_id = parts[1] if len(parts) > 1 and len(parts[1]) < 100 else ''
                audit_db.add(Activity(user_id=actor['user_id'], username=actor['username'], method=request.method, path=request.url.path[:300], status=response.status_code, entity_type=entity_type, entity_id=entity_id, details={'query_keys':sorted(request.query_params.keys()), **getattr(request.state,'activity_details',{})}))
                audit_db.commit()
        except Exception as error:
            import logging
            logging.getLogger(__name__).error('Activity audit write failed: %s', type(error).__name__)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@app.middleware('http')
async def measure_workspace_reads(request, call_next):
    # Only a fixed route allowlist: never record query parameters, identifiers,
    # headers, user identity, request bodies or responses.
    route = request.url.path
    if request.method != 'GET' or route not in TIMED_READ_ROUTES:
        return await call_next(request)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        request_timings.record(route, (time.perf_counter() - started) * 1000, status)


@app.exception_handler(ValueError)
async def value_error(request, exc):
    return JSONResponse({'detail': str(exc)}, 400)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Pydantic's default errors include the raw submitted input (possibly tokens).
    return JSONResponse({'detail': 'Проверьте формат и обязательные поля запроса'}, 422)


def database():
    with Session() as db:
        yield db


DB = Annotated[object, Depends(database)]


def authorize(request: Request):
    cookie = request.cookies.get('wb_session', '')
    with Session() as db:
        session = db.get(LoginSession, digest(cookie)) if cookie else None
        user = db.get(User, session.user_id) if session else None
        if not session or session.expires < time.time() or not user or not user.enabled:
            raise HTTPException(401, 'Войдите в приложение')
        if user.must_change_password and request.url.path not in ('/auth/session', '/auth/password', '/auth/logout'):
            raise HTTPException(403, 'Сначала замените временный пароль')
        if request.method not in ('GET', 'HEAD') and not secrets.compare_digest(session.csrf, request.headers.get('x-csrf-token', '')):
            raise HTTPException(403, 'Неверный CSRF-токен')
        request.state.actor = {'user_id': user.id, 'username': user.username}
        permissions = ['*'] if user.role == 'owner' else (user.permissions or permission_preset(user.position))
        return {'csrf': session.csrf, 'user_id': user.id, 'username': user.username, 'display_name': user.display_name, 'role': user.role, 'position': user.position, 'permissions': permissions, 'store_ids': user.store_ids or [], 'must_change_password': user.must_change_password, 'can_manage_wb': '*' in permissions or 'wb:operate' in permissions}


AUTH = Annotated[dict, Depends(authorize)]


def owner(auth: AUTH):
    if auth['role'] != 'owner':
        raise HTTPException(403, 'Это действие доступно только владельцу')
    return auth


OWNER = Annotated[dict, Depends(owner)]


def wb_operator(auth: AUTH):
    if '*' not in auth.get('permissions', []) and 'wb:operate' not in auth.get('permissions', []):
        raise HTTPException(403, 'Операции Wildberries доступны владельцу и менеджеру WB')
    return auth


WB_OPERATOR = Annotated[dict, Depends(wb_operator)]


def marketplace_operator(auth: AUTH):
    if '*' not in auth.get('permissions', []) and not any(p.endswith(':operate') for p in auth.get('permissions', [])):
        raise HTTPException(403, 'Нужны права менеджера маркетплейса')
    return auth


MARKET_OPERATOR = Annotated[dict, Depends(marketplace_operator)]


def permission_preset(position):
    provider = {'Менеджер WB':'wb', 'Менеджер Ozon':'ozon', 'Менеджер Яндекс Маркет':'yandex'}.get(position)
    return ['data:read', 'assistant:use'] + ([provider + ':operate'] if provider else [])


def can(auth, permission):
    if '*' not in auth.get('permissions', []) and permission not in auth.get('permissions', []):
        raise HTTPException(403, 'Недостаточно прав для этого действия')


def can_operate_store(auth, store):
    if not store:
        raise HTTPException(404, 'Магазин не найден')
    allowed = auth.get('store_ids') or []
    if auth['role'] != 'owner' and '*' not in allowed and store.id not in allowed:
        raise HTTPException(403, 'Вам доступен просмотр магазина, но операции не назначены владельцем')
    can(auth, store.provider + ':operate')


def active_store(db, auth):
    key = 'active_store:' + auth['user_id']
    store_id = setting(db, key, setting(db, 'active_store', 'owner'))
    if not db.get(StoreProfile, store_id):
        store_id = db.scalar(select(StoreProfile.id).order_by(StoreProfile.created_at).limit(1)) or ''
    return store_id


# Feature-gated, quarantine-only external answer workflow. The role requests
# have a unique per-lease capability, never an owner session or WB token.
from . import external_answer_intake as external_intake


@app.post('/external-answer-intake/activate')
def external_answer_activate(body: external_intake.ActivationInput, auth: OWNER, db: DB):
    return external_intake.activate(db,auth['user_id'],body)


@app.post('/external-answer-intake/deactivate')
def external_answer_deactivate(body: external_intake.ActivationInput, auth: OWNER, db: DB):
    return external_intake.deactivate(db,auth['user_id'],body)


@app.post('/external-answer-intake/preview')
def external_answer_preview(body: external_intake.Selection, auth: OWNER, db: DB):
    return external_intake.preview(db,active_store(db,auth),body)


@app.post('/external-answer-intake/selected')
def external_answer_selected(body: external_intake.Selected, auth: OWNER, db: DB):
    return external_intake.create(db, auth['user_id'], active_store(db, auth), body)


@app.get('/external-answer-intake/{lease_id}/owner')
def external_answer_owner(lease_id: str, auth: OWNER, db: DB):
    return external_intake.inspect(db, auth['user_id'], lease_id)


@app.post('/external-answer-intake/{lease_id}/revoke')
def external_answer_revoke(lease_id: str, auth: OWNER, db: DB):
    return external_intake.revoke(db, auth['user_id'], lease_id)


@app.get('/external-answer-intake/{lease_id}/context/{role}')
def external_answer_context(lease_id: str, role: Literal['author','reviewer'], request: Request, db: DB):
    return external_intake.context(db, lease_id, role, request.headers.get('x-reply-lease'))


@app.post('/external-answer-intake/{lease_id}/candidate')
def external_answer_candidate(lease_id: str, body: external_intake.AuthorResult, request: Request, db: DB):
    return external_intake.submit(db, lease_id, request.headers.get('x-reply-lease'), body)


@app.post('/external-answer-intake/{lease_id}/verdict')
def external_answer_verdict(lease_id: str, body: external_intake.ReviewResult, request: Request, db: DB):
    return external_intake.check(db, lease_id, request.headers.get('x-reply-lease'), body)


class Payload(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Password(Payload):
    username: str = Field(default='owner', min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class SetupPassword(Payload):
    username: str = Field(default='owner', min_length=3, max_length=64)
    display_name: str = Field(default='Владелец', min_length=2, max_length=100)
    password: str = Field(min_length=12, max_length=1024)
    confirmation: str = Field(min_length=12, max_length=1024)


login_attempts = {}
login_lock = asyncio.Lock()
setup_lock = asyncio.Lock()
register_lock = asyncio.Lock()
SESSION_SECONDS = 30 * 24 * 3600


def normalized_username(value):
    username = value.strip().lower()
    if not username.replace('.', '').replace('_', '').replace('-', '').isalnum():
        raise ValueError('Логин может содержать буквы, цифры, точку, дефис и подчёркивание')
    return username


def session_response(user, csrf):
    permissions = ['*'] if user.role == 'owner' else (user.permissions or permission_preset(user.position))
    return {'csrf': csrf, 'user': {'id': user.id, 'username': user.username, 'display_name': user.display_name, 'role': user.role, 'position': user.position, 'permissions': permissions, 'store_ids': user.store_ids or [], 'must_change_password': user.must_change_password, 'can_manage_wb': '*' in permissions or 'wb:operate' in permissions}}


def set_session_cookie(response, request, token):
    forwarded = request.headers.get('x-forwarded-proto', '')
    secure = forwarded == 'https' or request.headers.get('origin', '').startswith('https://')
    response.set_cookie('wb_session', token, httponly=True, secure=secure, samesite='strict', max_age=SESSION_SECONDS, path='/')


@app.get('/health')
def health(db: DB):
    db.execute(text('SELECT 1'))
    revision = os.environ.get('WB_RELEASE_SHA', '')
    release = {'revision': revision} if re.fullmatch(r'[0-9a-f]{40}', revision) else {}
    return {'status': 'ok', 'database': 'ok', **release}


@app.get('/health/background')
def health_background(db: DB):
    from .background_health import background_health
    return background_health(db)


@app.post('/auth/login')
async def login(body: Password, response: Response, request: Request, db: DB):
    async with login_lock:
        current = time.time()
        username = normalized_username(body.username)
        if login_blocked(login_attempts, username, current):
            raise HTTPException(429, 'Слишком много попыток. Повторите через 5 минут')
        user = db.scalar(select(User).where(User.username == username))
        if not user:
            pending = db.scalar(select(RegistrationRequest).where(RegistrationRequest.username == username, RegistrationRequest.status == 'pending'))
            if pending:
                try:
                    PasswordHasher().verify(pending.password_hash, body.password)
                except (VerificationError, InvalidHashError):
                    pass
                else:
                    raise HTTPException(403, 'Ваша заявка ожидает одобрения владельцем')
            record_failure(login_attempts, username, current)
            if not db.scalar(select(func.count()).select_from(User)):
                raise HTTPException(409, 'Сначала создайте аккаунт владельца')
            raise HTTPException(401, 'Неверный логин или пароль')
        if not user.enabled:
            raise HTTPException(403, 'Учётная запись отключена владельцем')
        try:
            PasswordHasher().verify(user.password_hash, body.password)
        except (VerificationError, InvalidHashError):
            record_failure(login_attempts, username, current)
            raise HTTPException(401, 'Неверный пароль') from None
        login_attempts.pop(username, None)
        token, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
        db.execute(delete(LoginSession).where(LoginSession.expires < current))
        db.add(LoginSession(id=digest(token), expires=int(current + SESSION_SECONDS), csrf=csrf, user_id=user.id))
        db.commit()
        set_session_cookie(response, request, token)
        return session_response(user, csrf)


@app.get('/auth/status')
def auth_status(db: DB):
    return {'initialized': bool(db.scalar(select(func.count()).select_from(User)) or setting(db, 'password_hash'))}


class InviteInput(Payload):
    position: Literal['Менеджер WB', 'Менеджер Ozon', 'Менеджер Яндекс Маркет'] = 'Менеджер WB'
    store_ids: list[str] = Field(default_factory=lambda: ['*'], max_length=100)
    days: int = Field(default=7, ge=1, le=30)


class RegisterInput(Payload):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=12, max_length=1024)


class RegistrationReceipt(Payload):
    receipt: str = Field(min_length=32, max_length=128)


class RegistrationDecision(Payload):
    decision: Literal['accept', 'reject']
    position: Literal['Менеджер WB', 'Менеджер Ozon', 'Менеджер Яндекс Маркет'] = 'Менеджер WB'


REGISTRATION_APPROVER = 'ismailov.kamil'
registration_attempts = {}


def registration_owner(auth):
    if auth['role'] != 'owner' or auth['username'] != REGISTRATION_APPROVER:
        raise HTTPException(403, 'Заявками управляет ismailov.kamil')


@app.post('/auth/invites')
def create_invite(body: InviteInput, auth: OWNER, db: DB):
    if '*' in body.store_ids:
        store_ids = ['*']
    else:
        available = set(db.scalars(select(StoreProfile.id)))
        store_ids = list(dict.fromkeys(body.store_ids))
        if not store_ids or not set(store_ids) <= available:
            raise ValueError('Выберите доступные магазины')
    token = secrets.token_urlsafe(32)
    invitation = TeamInvite(token_hash=digest(token), position=body.position, store_ids=store_ids,
                            created_by=auth['user_id'], expires=int(time.time()) + body.days * 86400)
    db.add(invitation)
    db.commit()
    return {'invite': token, 'position': invitation.position, 'expires': invitation.expires,
            'store_ids': store_ids}


@app.get('/auth/invites/{token}')
def invite_details(token: str, db: DB):
    invitation = db.get(TeamInvite, digest(token)) if 32 <= len(token) <= 128 else None
    if not invitation or invitation.used_by or invitation.expires < time.time():
        raise HTTPException(404, 'Приглашение недействительно или уже использовано')
    return {'position': invitation.position, 'expires': invitation.expires}


@app.post('/auth/register')
async def register_colleague(body: RegisterInput, request: Request, db: DB):
    username = normalized_username(body.username)
    if len(username) < 3:
        raise ValueError('Логин должен содержать не менее 3 символов')
    async with register_lock:
        current = time.time()
        key = request.client.host if request.client else 'unknown'
        for old_key in list(registration_attempts):
            registration_attempts[old_key] = [t for t in registration_attempts[old_key] if current - t < 600]
            if not registration_attempts[old_key]:
                del registration_attempts[old_key]
        attempts = registration_attempts.setdefault(key, [])
        if len(attempts) >= 20 or len(registration_attempts) > 5000:
            raise HTTPException(429, 'Слишком много заявок. Повторите через 10 минут')
        attempts.append(current)
        approver = db.scalar(select(User).where(User.username == REGISTRATION_APPROVER, User.enabled == True, User.role == 'owner'))
        if not approver:
            raise HTTPException(503, 'Регистрация временно недоступна. Обратитесь к владельцу')
        if db.scalar(select(User.id).where(User.username == username)) or db.scalar(select(RegistrationRequest.id).where(RegistrationRequest.username == username)):
            raise HTTPException(409, 'Этот логин уже занят или заявка уже отправлена. Попробуйте войти либо выберите другой логин')
        receipt = secrets.token_urlsafe(32)
        item = RegistrationRequest(id=str(uuid4()), username=username, password_hash=PasswordHasher().hash(body.password), receipt_hash=digest(receipt), status='pending')
        db.add(item)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, 'Заявка с таким логином уже отправлена') from None
    return {'status': 'pending', 'username': username, 'receipt': receipt}


@app.post('/auth/registration/status')
def registration_status(body: RegistrationReceipt, db: DB):
    item = db.scalar(select(RegistrationRequest).where(RegistrationRequest.receipt_hash == digest(body.receipt)))
    if not item:
        raise HTTPException(404, 'Заявка не найдена')
    return {'status': item.status, 'username': item.username}


@app.get('/registration-requests')
def registration_requests(auth: AUTH, db: DB):
    registration_owner(auth)
    return [{'id': item.id, 'username': item.username, 'created_at': item.created_at}
            for item in db.scalars(select(RegistrationRequest).where(RegistrationRequest.status == 'pending').order_by(RegistrationRequest.created_at))]


@app.post('/registration-requests/{request_id}/decision')
async def registration_decide(request_id: str, body: RegistrationDecision, request: Request, auth: AUTH, db: DB):
    registration_owner(auth)
    async with register_lock:
        db.rollback()
        db.execute(text('BEGIN IMMEDIATE' if IS_SQLITE else 'BEGIN'))
        item = db.scalar(select(RegistrationRequest).where(RegistrationRequest.id == request_id).with_for_update())
        if not item:
            raise HTTPException(404, 'Заявка не найдена')
        if item.status != 'pending':
            raise HTTPException(409, 'Эта заявка уже рассмотрена. Обновите список')
        if body.decision == 'accept':
            if db.scalar(select(User.id).where(User.username == item.username)):
                raise HTTPException(409, 'Такой пользователь уже существует')
            stores = list(db.scalars(select(StoreProfile.id).where(StoreProfile.provider == provider_for_position(body.position))))
            user = User(id=str(uuid4()), username=item.username, display_name=item.username, password_hash=item.password_hash,
                        role='member', position=body.position, permissions=permission_preset(body.position),
                        store_ids=stores, enabled=True, must_change_password=False)
            db.add(user)
            item.status = 'accepted'
        else:
            item.status = 'rejected'
        item.password_hash = ''
        item.reviewed_at, item.reviewed_by = now(), auth['user_id']
        request.state.activity_details = {'event': 'registration_' + item.status, 'target_username': item.username}
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, 'Пользователь уже создан. Обновите список') from None
    return {'status': item.status}


def provider_for_position(position):
    return {'Менеджер WB': 'wb', 'Менеджер Ozon': 'ozon', 'Менеджер Яндекс Маркет': 'yandex'}[position]


@app.post('/auth/setup')
async def auth_setup(body: SetupPassword, response: Response, request: Request, db: DB):
    if body.password != body.confirmation:
        raise ValueError('Пароли не совпадают')
    async with setup_lock:
        db.rollback()
        db.execute(text('BEGIN IMMEDIATE' if IS_SQLITE else 'BEGIN'))
        if db.scalar(select(func.count()).select_from(User)) or setting(db, 'password_hash'):
            raise HTTPException(409, 'Пароль владельца уже создан')
        username = normalized_username(body.username)
        password_hash = PasswordHasher().hash(body.password)
        set_setting(db, 'password_hash', password_hash)
        user = User(id='owner', username=username, display_name=body.display_name.strip(), password_hash=password_hash, role='owner', position='Владелец', permissions=['*'], store_ids=['*'], enabled=True, must_change_password=False)
        db.add(user)
        token, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
        db.add(LoginSession(id=digest(token), expires=int(time.time() + SESSION_SECONDS), csrf=csrf, user_id='owner'))
        db.commit()
        set_session_cookie(response, request, token)
        return session_response(user, csrf)


@app.get('/auth/session')
def session(auth: AUTH):
    return {'csrf': auth['csrf'], 'user': {k: auth[k] for k in ('user_id','username','display_name','role','position','permissions','store_ids','must_change_password','can_manage_wb')} | {'id':auth['user_id']}}


@app.post('/auth/logout')
def logout(request: Request, response: Response, auth: AUTH, db: DB):
    db.execute(delete(LoginSession).where(LoginSession.id == digest(request.cookies['wb_session'])))
    db.commit()
    response.delete_cookie('wb_session')
    return {'ok': True}


app.include_router(account_router(authorize, database, login_lock, login_attempts))
app.include_router(diagnostics_router(owner, database))


class TeamUserInput(Payload):
    username: str = Field(min_length=3, max_length=64)
    display_name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=12, max_length=1024)
    position: Literal['Менеджер WB', 'Менеджер Ozon', 'Менеджер Яндекс Маркет'] = 'Менеджер WB'


class TeamUserState(Payload):
    enabled: bool | None = None
    display_name: str | None = Field(default=None, min_length=2, max_length=100)
    position: Literal['Менеджер WB', 'Менеджер Ozon', 'Менеджер Яндекс Маркет'] | None = None
    permissions: list[str] | None = None
    store_ids: list[str] | None = None


class TeamPassword(Payload):
    password: str = Field(min_length=12, max_length=1024)


class OwnPassword(Payload):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


def public_user(user):
    return {k: getattr(user, k) for k in ('id', 'username', 'display_name', 'role', 'position', 'permissions', 'store_ids', 'enabled', 'must_change_password', 'created_at')}


@app.get('/users')
def users_list(auth: OWNER, db: DB):
    return [public_user(user) for user in db.scalars(select(User).order_by(User.role.desc(), User.username)).all()]


@app.get('/team/activity')
def team_activity(auth: OWNER, db: DB):
    return [public(item) for item in db.scalars(select(Activity).order_by(Activity.id.desc()).limit(200)).all()]


@app.get('/activity/page')
def user_activity(auth: AUTH, db: DB, q: str = '', user_id: str = '', before: int = 0, limit: int = 50, category: str = 'all'):
    if category not in ('all', 'errors', 'rules', 'answers', 'jobs', 'settings'):
        raise HTTPException(422, 'Неизвестный тип события')
    return activity_page(db,auth,q,user_id,before,limit,category)


@app.get('/team/dashboard')
def team_dashboard(auth: OWNER, db: DB, days: int = 30):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1,min(days,365)))).isoformat()
    users = list(db.scalars(select(User).order_by(User.display_name)))
    result = []
    for user in users:
        actions = db.scalar(select(func.count()).select_from(Activity).where(Activity.user_id == user.id, Activity.timestamp >= cutoff)) or 0
        drafts = db.scalar(select(func.count()).select_from(Draft).where(Draft.updated_by == user.id)) or 0
        result.append({'user':public_user(user), 'actions':actions, 'drafts':drafts})
    return {'period_days':days, 'members':result, 'totals':{'users':len(users),'actions':sum(x['actions'] for x in result),'drafts':sum(x['drafts'] for x in result)}}


@app.post('/users')
def users_create(body: TeamUserInput, auth: OWNER, db: DB):
    username = normalized_username(body.username)
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(409, 'Пользователь с таким логином уже существует')
    user = User(id=str(uuid4()), username=username, display_name=body.display_name.strip(), password_hash=PasswordHasher().hash(body.password), role='member', position=body.position, permissions=permission_preset(body.position), store_ids=[], enabled=True, must_change_password=True)
    db.add(user)
    db.commit()
    return public_user(user)


@app.patch('/users/{user_id}')
def users_state(user_id: str, body: TeamUserState, auth: OWNER, db: DB):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, 'Пользователь не найден')
    if user.role == 'owner' and body.enabled is False:
        raise ValueError('Учётную запись владельца нельзя отключить')
    if body.enabled is not None:
        user.enabled = body.enabled
    if body.display_name is not None:
        user.display_name = body.display_name.strip()
    if body.position is not None and user.role != 'owner':
        user.position = body.position
        if body.permissions is None: user.permissions = permission_preset(body.position)
    if body.permissions is not None and user.role != 'owner':
        allowed = {'data:read','assistant:use','wb:operate','ozon:operate','yandex:operate','drafts:publish'}
        user.permissions = [item for item in dict.fromkeys(body.permissions) if item in allowed]
    if body.store_ids is not None and user.role != 'owner':
        existing = set(db.scalars(select(StoreProfile.id)))
        user.store_ids = [item for item in dict.fromkeys(body.store_ids) if item in existing]
    if body.enabled is False:
        db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    db.commit()
    return public_user(user)


@app.delete('/users/{user_id}')
def users_delete(user_id: str, request: Request, auth: OWNER, db: DB):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, 'Пользователь не найден')
    if user.id == auth['user_id'] or user.role == 'owner':
        raise HTTPException(409, 'Аккаунт владельца и собственный аккаунт удалить нельзя')
    request.state.activity_details = {'event': 'user_deleted', 'target_username': user.username}
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    # Preserve authored drafts, rules and audit history; only remove account access.
    registration = db.scalar(select(RegistrationRequest).where(RegistrationRequest.username == user.username))
    if registration:
        registration.status = 'deleted'
    db.delete(user)
    db.commit()
    return {'ok': True}


@app.post('/users/{user_id}/password')
def users_password(user_id: str, body: TeamPassword, auth: OWNER, db: DB):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, 'Пользователь не найден')
    user.password_hash = PasswordHasher().hash(body.password)
    user.must_change_password = True
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    db.commit()
    return {'ok': True}


@app.post('/auth/password')
def own_password(body: OwnPassword, auth: AUTH, db: DB):
    user = db.get(User, auth['user_id'])
    try:
        PasswordHasher().verify(user.password_hash, body.current_password)
    except (VerificationError, InvalidHashError):
        raise HTTPException(401, 'Текущий пароль указан неверно') from None
    user.password_hash = PasswordHasher().hash(body.new_password)
    user.must_change_password = False
    if user.role == 'owner':
        set_setting(db, 'password_hash', user.password_hash)
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    db.commit()
    return {'ok': True, 'login_required': True}


@app.get('/security')
def security(auth: OWNER, db: DB):
    audit = db.scalars(select(Audit).order_by(Audit.id.desc()).limit(30)).all()
    active = active_store(db, auth)
    return {'privacy_mode': 'SERVER_SHARED', 'safe_mode': setting(db, 'safe_mode', False), 'test_mode': setting(db, 'test_mode', True), 'cloud_ai': False, 'web_research': True, 'search_provider': setting(db, 'search_provider', 'duckduckgo'), 'search_configured': bool(db.get(Account, 'search:tavily')), 'telemetry': False, 'database': 'POSTGRESQL' if DATABASE_URL.startswith('postgresql') else 'SQLITE', 'token': 'ENCRYPTED' if db.get(Account, active) else 'NOT_CONNECTED', 'active_store': active, 'backend': 'server', 'model': MODEL, 'real_publish_enabled': REAL_PUBLISH, 'audit': [public(a) for a in audit], 'backups': sorted(p.name for p in (DATA / 'backups').glob('*.db' if DATABASE_URL.startswith('sqlite:') else '*.dump'))[-10:]}


@app.get('/system/status')
def system_status(auth: AUTH, db: DB, scope: Literal['selected', 'all'] = 'selected',
                  compact: bool = False):
    all_stores = scope == 'all' and auth['role'] == 'owner'
    schedule = setting(db, 'automation_schedule', {})
    latest = {}
    for kind in (() if all_stores else ('reviews', 'questions', 'products', 'drafts')):
        job = db.scalar(select(Job).where(Job.kind == kind, Job.status == 'completed', Job.result['account_id'].as_string() == active_store(db, auth)).order_by(Job.created_at.desc()).limit(1))
        latest[kind] = public(job) if job else None
    backups = sorted((DATA / 'backups').glob('*.db' if DATABASE_URL.startswith('sqlite:') else '*.dump'), key=lambda path: path.stat().st_mtime, reverse=True)[:10]
    try: health = database_health()
    except Exception as error: health = {'status':'failed','detail':type(error).__name__}
    database_bytes = (db.scalar(select(func.pg_database_size(func.current_database()))) or 0) if DATABASE_URL.startswith('postgresql') else (DATABASE.stat().st_size if DATABASE.exists() else 0)
    return {
        **({'scope': 'all'} if all_stores else {}),
        **queue_overview(db, auth, active_store(db, auth), all_stores=all_stores, compact=compact),
        'database_mb': round(database_bytes / 1024 / 1024, 1),
        'automation_enabled': bool(schedule.get('enabled')),
        'auto_replies_enabled': bool(schedule.get('enabled') and schedule.get('drafts_enabled')),
        'scheduler': setting(db, 'scheduler_status', {'state': 'waiting'}),
        'latest': latest,
        'active_jobs': db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(['queued', 'running']))) or 0,
        'backups': [{'name': path.name, 'size_mb': round(path.stat().st_size / 1024 / 1024, 1), 'created_at': datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()} for path in backups],
        'database_health': health,
        'startup_recovery': SQLITE_STARTUP_HEALTH,
        **({} if compact else {'notifications_unread': sum(not item['read'] for item in notification_center.active_items(db, auth['user_id']))}),
    }


@app.get('/system/queue-page')
def inspect_queue(auth: AUTH, db: DB, scope: Literal['selected', 'all'] = 'selected',
                  view: Literal['active', 'history'] = 'active',
                  offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=50)):
    from .queue_inspection import queue_page
    return queue_page(db, auth, active_store(db, auth),
                      all_stores=scope == 'all', view=view, offset=offset, limit=limit)


class Modes(Payload):
    safe_mode: bool
    test_mode: bool


class Performance(Payload):
    mode: str


class SkillEngineSettings(Payload):
    enabled: bool


@app.get('/ai-skills')
def ai_skills(auth: OWNER, db: DB):
    from .skill_engine import ENABLED, catalog

    enabled = bool(setting(db, ENABLED, False))
    return {'enabled': enabled, 'skills': catalog(active=enabled),
            'model': MODEL, 'performance_mode': setting(db, 'performance_mode', 'normal')}


@app.patch('/ai-skills')
def set_ai_skills(body: SkillEngineSettings, auth: OWNER, db: DB):
    from .skill_engine import ENABLED

    set_setting(db, ENABLED, body.enabled)
    db.commit()
    return ai_skills(auth, db)


@app.get('/settings/performance')
def performance_get(auth: AUTH, db: DB):
    return {'mode':setting(db,'performance_mode','normal')}


@app.patch('/settings/performance')
def performance_set(body: Performance, auth: OWNER, db: DB):
    from .model_router import ModelRouter
    if body.mode not in ModelRouter.PROFILES:
        raise ValueError('Неизвестный режим производительности')
    set_setting(db,'performance_mode',body.mode)
    db.commit()
    return {'mode':body.mode}


class AssistantEnabled(Payload):
    enabled: bool


@app.get('/settings/assistant')
def assistant_status(auth: AUTH, db: DB):
    return {'enabled': bool(setting(db, 'assistant_enabled', True))}


@app.patch('/settings/assistant')
def assistant_toggle(body: AssistantEnabled, auth: OWNER, db: DB):
    # Same lock order as imports and the independent review toggle. Keep the
    # established global stop behaviour, without racing a scheduler save.
    row = (db.scalar(select(Setting).where(Setting.key=='automation_schedule').with_for_update())
           if not body.enabled else None)
    set_setting(db, 'assistant_enabled', body.enabled)
    if not body.enabled:
        schedule = dict(row.value or {}) if row else {}
        schedule['drafts_enabled'] = False
        schedule['question_drafts_enabled'] = False
        schedule['generation_enabled'] = False
        schedule['publication_enabled'] = False
        schedule['enabled'] = bool(schedule.get('sync_enabled', schedule.get('enabled', False)))
        set_setting(db, 'automation_schedule', schedule)
        for job in db.scalars(select(Job).where(Job.kind.in_(['drafts','question_drafts','single_draft','single_question_draft','scheduled_publication']), Job.status.in_(['queued', 'running']))):
            job.cancel_requested = True
            if job.status == 'queued':
                job.status = 'cancelled'
    db.commit()
    return {'enabled': body.enabled}


@app.get('/settings/editorial-action-cards')
def editorial_cards_status(auth: OWNER, db: DB):
    from .editorial_trial import enabled_for
    return {'enabled':enabled_for(db),'test_only':True,'publication_allowed':False}


@app.patch('/settings/editorial-action-cards')
def editorial_cards_toggle(body: AssistantEnabled, auth: OWNER, db: DB):
    from .editorial_trial import locked_mode_values
    test_mode,_=locked_mode_values(db)
    if body.enabled and not test_mode:
        db.rollback()
        raise ValueError('Редакционные карточки доступны только в явно включённом тестовом режиме')
    set_setting(db,'editorial_action_cards_enabled',body.enabled)
    db.commit()
    return editorial_cards_status(auth,db)


class LiveCanaryArm(Payload):
    review_id: str = Field(min_length=1,max_length=200)
    draft_id: str = Field(min_length=1,max_length=100)
    revision: int = Field(ge=1)
    text_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    ui_scope: Literal['wb_negative'] | None = None

class LiveCanaryReadback(Payload):
    action_id: str = Field(min_length=1,max_length=100)
    provider_readback_verified: bool

@app.get('/settings/live-canary/preview')
async def live_canary_preview(auth: OWNER, db: DB, response: Response):
    from . import live_canary, live_canary_view
    response.headers['Cache-Control'] = 'no-store'
    cfg = await live_canary.attest() if live_canary.enabled() else None
    return live_canary_view.preview(db, auth['user_id'], active_store(db, auth), cfg)


class LiveCanarySuccessor(Payload):
    release: str = Field(pattern=r'^[0-9a-f]{40}$')
    tree: str = Field(pattern=r'^[0-9a-f]{40}$')
    attestation_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    authorize_new_preparation: StrictBool


@app.post('/settings/live-canary/successor/authorize')
async def live_canary_successor(body: LiveCanarySuccessor, auth: OWNER, db: DB):
    from . import live_canary, canary_successor
    cfg=await live_canary.attest()
    return canary_successor.authorize(db,auth['user_id'],active_store(db,auth),cfg,body.release,body.tree,
        body.attestation_sha256,body.authorize_new_preparation)


class LiveCanaryPrepare(Payload):
    review_id: str = Field(min_length=1,max_length=200)
    review_pin: str = Field(pattern=r'^[0-9a-f]{64}$')

@app.post('/settings/live-canary/prepare')
async def live_canary_prepare(body: LiveCanaryPrepare, auth: OWNER, db: DB, background: BackgroundTasks):
    from . import live_canary, pending_canary
    cfg=await live_canary.attest()
    result=pending_canary.create_job(db,auth['user_id'],body.review_id,cfg,body.review_pin)
    background.add_task(run_job_queue)
    return result

@app.post('/settings/live-canary/arm')
async def live_canary_arm(body: LiveCanaryArm, auth: OWNER, db: DB, request: Request):
    from . import live_canary
    cfg=await live_canary.attest()
    result=live_canary.arm(db,auth['user_id'],body.review_id,body.draft_id,body.revision,body.text_sha256,cfg,
        ui_scope=body.ui_scope,ui_store=active_store(db,auth) if body.ui_scope else None)
    request.state.activity_details={'event':'live_canary_arm','test_mode':True}
    return result

@app.post('/settings/live-canary/{aid}/confirm')
async def live_canary_confirm(aid: str, auth: OWNER, db: DB, request: Request):
    async with action_lock:
        result=await confirm_action(db,aid,actor_id=auth['user_id'],live_canary=True)
    request.state.activity_details={'event':'live_canary_attempt','test_mode':True}
    return result

@app.post('/settings/live-canary/close')
async def live_canary_close(body: LiveCanaryReadback, auth: OWNER, db: DB, request: Request):
    from . import live_canary
    result=await live_canary.close_after_readback(db,auth['user_id'],body.action_id,body.provider_readback_verified)
    request.state.activity_details={'event':'live_canary_owner_readback','test_mode':True}
    return result

class OzonOneShotApproval(Payload):
    review_id: str = Field(min_length=1,max_length=200)
    draft_id: str = Field(min_length=1,max_length=100)
    revision: int = Field(ge=1,strict=True)
    text_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    proof_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    store_display_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    acknowledge: bool = Field(strict=True)

class OzonOneShotWithdrawal(Payload):
    intent_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


@app.get('/review-library/ozon-one-shot')
def ozon_one_shot_status(auth: OWNER):
    from .ozon_one_shot_proof import status
    return status()


@app.post('/review-library/ozon-one-shot/approve')
def ozon_one_shot_approve(body: OzonOneShotApproval, auth: OWNER, request: Request):
    from .ozon_one_shot_proof import approve
    result=approve(auth['user_id'],body.review_id,body.draft_id,body.revision,
                   body.text_sha256,body.proof_sha256,body.store_display_sha256,body.acknowledge)
    request.state.activity_details={'event':'ozon_one_shot_local_approval','test_only':True}
    return result


@app.post('/review-library/ozon-one-shot/revoke')
def ozon_one_shot_revoke(body: OzonOneShotWithdrawal, auth: OWNER, request: Request):
    from .ozon_one_shot_proof import revoke
    result=revoke(auth['user_id'],body.intent_sha256)
    request.state.activity_details={'event':'ozon_one_shot_local_withdrawal','test_only':True}
    return result


@app.patch('/settings/modes')
def modes(body: Modes, auth: OWNER, db: DB):
    from .live_canary import enabled as canary_guard_enabled
    if not body.test_mode and canary_guard_enabled():
        raise ValueError('Во время пробной отправки общий тестовый режим должен оставаться включённым')
    if not body.test_mode and not REAL_PUBLISH:
        raise ValueError('Сначала отдельно разрешите реальную публикацию при запуске')
    from .editorial_trial import locked_mode_values
    previous_test_mode,_=locked_mode_values(db)
    set_setting(db, 'safe_mode', body.safe_mode)
    set_setting(db, 'test_mode', body.test_mode)
    # Turning test mode back on is not fresh permission for the experiment.
    if not body.test_mode or not previous_test_mode:
        set_setting(db,'editorial_action_cards_enabled',False)
    db.commit()
    return {'ok': True}


class Token(Payload):
    token: str = Field(min_length=10, max_length=4096)


class SearchProviderInput(Payload):
    provider: str
    api_key: str = Field(default='', max_length=4096)


class TelegramInput(Payload):
    bot_token: str = Field(default='', max_length=4096)
    chat_id: str = Field(default='', max_length=100)
    enabled: bool = False


class StoreInput(Payload):
    name: str = Field(min_length=2, max_length=100)
    provider: Literal['wb','ozon','yandex'] = 'wb'
    client_id: str = Field(default='', max_length=200)
    business_id: str = Field(default='', max_length=100)


class StoreConnection(Payload):
    token: str = Field(min_length=10, max_length=4096)
    client_id: str = Field(default='', max_length=200)
    business_id: str = Field(default='', max_length=100)


class ScheduleInput(Payload):
    autonomous_reviews: bool | None = None
    drafts_all_history: bool | None = None
    publication_low_ratings: bool | None = None
    publication_all_low_ratings: bool | None = None
    publication_markets: dict[str, bool] | None = None
    publication_enabled: bool | None = None
    publication_hours: int | None = Field(default=None, ge=1, le=168)
    publication_reviews: bool | None = None
    publication_questions: bool | None = None
    sync_hours: int | None = Field(default=None, ge=1, le=168)
    sync_enabled: bool | None = None
    generation_enabled: bool | None = None
    reviews_sync_enabled: bool | None = None
    questions_sync_enabled: bool | None = None
    question_drafts_hours: int | None = Field(default=None, ge=1, le=168)
    enabled: bool = False
    reviews_hours: int = Field(default=3, ge=1, le=168)
    products_hours: int = Field(default=24, ge=1, le=720)
    questions_hours: int = Field(default=3, ge=1, le=168)
    backup_hours: int = Field(default=24, ge=1, le=720)
    drafts_enabled: bool = False
    drafts_hours: int = Field(default=6, ge=1, le=168)
    question_drafts_enabled: bool = False
    auto_propose: bool = False
    min_quality: int = Field(default=96, ge=70, le=100)
    max_proposals: int = Field(default=100, ge=1, le=100)
    drafts_days: int = Field(default=7, ge=1, le=90)


@app.post('/settings/wb-token')
def token(body: Token, auth: OWNER, db: DB):
    active = active_store(db, auth)
    # Re-saving a rotated or restored token must not be blocked by data that already
    # belongs to this explicit store profile. This also prevents the shared team
    # connection from appearing to "fall off" after the first synchronization.
    from .fbs_monitor import invalidate_connection
    from .penalty_connection import lock_store
    lock_store(db,active)
    invalidate_connection(db,active,body.token)
    from .dimension_monitor import invalidate_connection as invalidate_dimensions
    invalidate_dimensions(db,active,body.token)
    db.merge(Account(id=active, encrypted_token=encrypt_secret(body.token)))
    db.commit()
    return {'token': 'ENCRYPTED'}


@app.post('/settings/wb-test')
async def wb_test(auth: WB_OPERATOR, db: DB):
    store_id = active_store(db, auth)
    can_operate_store(auth, db.get(StoreProfile, store_id))
    await guard.request('wb', 'ping', token=wb_token(db, store_id))
    return {'ok': True}


@app.get('/settings/search')
def search_settings(auth: AUTH, db: DB):
    provider = setting(db, 'search_provider', 'duckduckgo')
    return {'provider': provider, 'configured': bool(db.get(Account, 'search:tavily')), 'status': 'Надёжный API подключён' if provider == 'tavily' and db.get(Account, 'search:tavily') else 'Резервный поиск без гарантии доступности'}


@app.patch('/settings/search')
def search_settings_update(body: SearchProviderInput, auth: OWNER, db: DB):
    if body.provider not in ('duckduckgo', 'tavily'):
        raise ValueError('Поддерживаются DuckDuckGo и Tavily')
    if body.provider == 'tavily' and not body.api_key and not db.get(Account, 'search:tavily'):
        raise ValueError('Для Tavily нужен API-ключ')
    if body.api_key:
        db.merge(Account(id='search:tavily', encrypted_token=encrypt_secret(body.api_key)))
    set_setting(db, 'search_provider', body.provider)
    db.commit()
    return search_settings(auth, db)


def add_notification(db, kind, title, message, severity='info', store_id='', user_id=''):
    item = Notification(id=str(uuid4()), kind=kind, title=title[:200], message=message[:2000], severity=severity, store_id=store_id, user_id=user_id)
    db.add(item)
    return item


@app.get('/fbs-monitor/{store_id}')
def fbs_monitor_status(store_id: str, auth: OWNER, db: DB):
    from . import fbs_monitor
    store = db.get(StoreProfile, store_id)
    if not store or store.provider != 'wb':
        raise HTTPException(404, 'Магазин WB не найден')
    if active_store(db,auth)!=store_id:
        raise HTTPException(409, 'Выбранный магазин изменился. Откройте контроль заново')
    return fbs_monitor.public_state(db, store_id)


class FbsMonitorSettings(Payload):
    enabled: bool


@app.patch('/fbs-monitor/{store_id}')
def fbs_monitor_configure(store_id: str, body: FbsMonitorSettings, auth: OWNER, db: DB):
    from . import fbs_monitor
    store = db.get(StoreProfile, store_id)
    if not store or store.provider != 'wb':
        raise HTTPException(404, 'Магазин WB не найден')
    if active_store(db,auth)!=store_id:
        raise HTTPException(409, 'Выбранный магазин изменился. Откройте контроль заново')
    from .penalty_connection import effective_account, lock_store
    lock_store(db,store_id)
    if body.enabled and not effective_account(db,store_id):
        raise HTTPException(400, 'Подключите отдельный токен WB с категорией Маркетплейс')
    fbs_monitor.set_enabled(db,store_id,auth['user_id'],body.enabled)
    db.commit()
    return {'enabled':body.enabled}


def dimension_monitor_store(db,auth,store_id):
    store=db.get(StoreProfile,store_id)
    if not store or store.provider!='wb':
        raise HTTPException(404,'Магазин WB не найден')
    if active_store(db,auth)!=store_id:
        raise HTTPException(409,'Выбранный магазин изменился. Откройте контроль заново')
    return store


@app.get('/dimension-monitor/{store_id}')
def dimension_monitor_status(store_id: str, auth: OWNER, db: DB):
    from . import dimension_monitor
    dimension_monitor_store(db,auth,store_id)
    return dimension_monitor.public_state(db,store_id)


class DimensionMonitorSettings(Payload):
    enabled: bool


@app.patch('/dimension-monitor/{store_id}')
def dimension_monitor_configure(store_id: str, body: DimensionMonitorSettings, auth: OWNER, db: DB):
    from . import dimension_monitor
    dimension_monitor_store(db,auth,store_id)
    from .penalty_connection import effective_account, lock_store
    lock_store(db,store_id)
    if body.enabled and not effective_account(db,store_id):
        raise HTTPException(400,'Подключите токен WB с категорией Аналитика')
    dimension_monitor.configure(db,store_id,auth['user_id'],body.enabled)
    db.commit()
    return dimension_monitor.public_state(db,store_id)


class PenaltyConnectionInput(Payload):
    token: str | None = Field(default=None,min_length=10,max_length=4096)
    disconnect: bool = False


@app.get('/analytics/dimensions/connection')
def penalty_connection_status(store_id: str, auth: OWNER, db: DB):
    from .penalty_connection import public_connection
    dimension_monitor_store(db,auth,store_id)
    return public_connection(db,store_id)


@app.patch('/analytics/dimensions/connection')
def penalty_connection_change(store_id: str, body: PenaltyConnectionInput, auth: OWNER, db: DB):
    from .penalty_connection import change
    dimension_monitor_store(db,auth,store_id)
    result=change(db,store_id,auth['user_id'],body.token,body.disconnect)
    db.commit()
    return result


@app.get('/notifications')
def notifications(auth: AUTH, db: DB, unread: bool = False, history: bool = True):
    return notification_center.snapshot(db, auth['user_id'], unread, include_history=history)


@app.post('/notifications/read-all')
def notifications_read(auth: AUTH, db: DB):
    for item in db.scalars(select(Notification).where(Notification.read == False, notification_center.visible_to(auth['user_id']), Notification.kind.like(notification_center.ACTIVE + '%'))): item.read = True
    db.commit(); return {'ok':True}


@app.get('/settings/telegram')
def telegram_get(auth: OWNER, db: DB):
    value = setting(db, 'telegram', {})
    return {'enabled':bool(value.get('enabled')), 'chat_id':value.get('chat_id',''), 'configured':bool(db.get(Account,'telegram:bot'))}


async def send_telegram(db, text_value):
    value, row = setting(db, 'telegram', {}), db.get(Account, 'telegram:bot')
    if not value.get('enabled') or not row: return False
    token = decrypt_secret(row.encrypted_token)
    await guard.request('telegram','send',url=f'https://api.telegram.org/bot{token}/sendMessage',body={'chat_id':value.get('chat_id'), 'text':text_value[:4000]})
    return True


@app.patch('/settings/telegram')
def telegram_set(body: TelegramInput, auth: OWNER, db: DB):
    if body.enabled and not body.chat_id.strip(): raise ValueError('Укажите Chat ID Telegram')
    if body.bot_token: db.merge(Account(id='telegram:bot', encrypted_token=encrypt_secret(body.bot_token.strip())))
    if body.enabled and not (body.bot_token or db.get(Account,'telegram:bot')): raise ValueError('Укажите токен Telegram-бота')
    set_setting(db, 'telegram', {'enabled':body.enabled,'chat_id':body.chat_id.strip()}); db.commit()
    return telegram_get(auth, db)


@app.post('/settings/telegram/test')
async def telegram_test(auth: OWNER, db: DB):
    if not await send_telegram(db, 'Ассистент маркетплейсов: уведомления подключены.'): raise ValueError('Сначала включите Telegram и сохраните настройки')
    return {'ok':True}


@app.get('/stores')
def stores(auth: AUTH, db: DB):
    from .scheduled_publication import market_enabled, blocked_reason
    schedule = normalize_schedule(setting(db, 'automation_schedule', {}))
    publication_on = bool(schedule['enabled'] and schedule['publication_enabled'])
    publication_blocked = bool(blocked_reason(db, schedule)) if publication_on else False
    allowed = auth.get('store_ids') or []
    rows = list(db.scalars(select(StoreProfile).order_by(StoreProfile.created_at)))
    assigned = lambda store: auth['role'] == 'owner' or '*' in allowed or store.id in allowed
    active = active_store(db, auth) if rows else ''
    return {'active': active, 'items': [{**public(s), 'config': {k:v for k,v in (s.config or {}).items() if k in ('client_id','business_id')} if assigned(s) else {},
                                      'connected': bool(db.get(Account, s.id)), 'accessible': True,
                                      'publication_state': ('disabled' if not publication_on or not market_enabled(schedule, s.provider)
                                          else 'paused' if publication_blocked or not db.get(Account, s.id) else 'enabled') if auth['role'] == 'owner' else None,
                                      'can_operate': assigned(s) and ('*' in auth.get('permissions', []) or s.provider + ':operate' in auth.get('permissions', [])),
                                      'reviews': db.scalar(select(func.count()).select_from(Review).where(Review.wb_account_id == s.id, ~Review.marketplace.like('%_question'))) or 0,
                                      'questions': db.scalar(select(func.count()).select_from(Review).where(Review.wb_account_id == s.id, Review.marketplace.like('%_question'))) or 0} for s in rows]}


@app.post('/stores')
def create_store(body: StoreInput, auth: OWNER, db: DB):
    store = StoreProfile(id='store-' + uuid4().hex[:12], name=body.name.strip(), provider=body.provider, config={'client_id':body.client_id.strip(), 'business_id':body.business_id.strip()})
    db.add(store)
    db.commit()
    return public(store)


@app.post('/stores/{store_id}/activate')
def activate_store(store_id: str, auth: AUTH, db: DB):
    if not db.get(StoreProfile, store_id):
        raise HTTPException(404)
    set_setting(db, 'active_store:' + auth['user_id'], store_id)
    if auth['role'] == 'owner': set_setting(db, 'active_store', store_id)
    db.commit()
    return {'active': store_id}


@app.post('/stores/{store_id}/connection')
def connect_store(store_id: str, body: StoreConnection, auth: OWNER, db: DB):
    store = db.get(StoreProfile, store_id)
    if not store: raise HTTPException(404, 'Магазин не найден')
    if store.provider == 'ozon' and not body.client_id.strip():
        raise ValueError('Укажите Client-Id Ozon')
    if store.provider == 'yandex' and not body.business_id.strip().isdigit():
        raise ValueError('Укажите числовой Business ID Яндекс Маркета')
    store.config = {'client_id':body.client_id.strip(), 'business_id':body.business_id.strip()}
    from .fbs_monitor import invalidate_connection
    from .penalty_connection import lock_store
    lock_store(db,store_id)
    invalidate_connection(db,store_id,body.token)
    from .dimension_monitor import invalidate_connection as invalidate_dimensions
    invalidate_dimensions(db,store_id,body.token)
    db.merge(Account(id=store_id, encrypted_token=encrypt_secret(body.token)))
    db.commit()
    return {'ok':True, 'provider':store.provider, 'token':'ENCRYPTED'}


@app.post('/stores/{store_id}/test')
async def test_store(store_id: str, auth: AUTH, db: DB):
    store = db.get(StoreProfile, store_id)
    if not store: raise HTTPException(404, 'Магазин не найден')
    can_operate_store(auth, store)
    if store.provider == 'wb':
        await guard.request('wb','ping',token=wb_token(db,store.id))
    else:
        await provider_for(store).test(db, store.id)
    return {'ok':True, 'provider':store.provider}


@app.get('/settings/review-policy')
def review_policy_get(auth: OWNER, db: DB):
    from .review_regeneration import runtime
    return runtime(db)


@app.post('/settings/review-policy/regenerate')
def review_policy_regenerate(auth: OWNER, db: DB, background: BackgroundTasks):
    from .review_regeneration import enqueue_all, runtime
    enqueue_all(db, auth['user_id'])
    background.add_task(run_job_queue)
    return runtime(db)


@app.get('/settings/schedule')
def schedule_get(auth: AUTH, db: DB):
    from .automation_schedule import schedule_status
    schedule = normalize_schedule(setting(db, 'automation_schedule', {}))
    from .scheduled_publication import runtime
    visible = {key: value for key, value in schedule.items() if key not in ('publication_authorized_by', 'publication_authorization')}
    result = {**visible, 'runtime': schedule_status(db, schedule, active_store(db, auth), time.time()), 'publication_runtime': runtime(db, schedule) if auth['role'] == 'owner' else {}}
    if auth['role'] == 'owner':
        from .complaint_automation import status as complaint_status
        stores = db.scalars(select(StoreProfile).where(StoreProfile.provider == 'wb')
                            .order_by(StoreProfile.created_at, StoreProfile.id))
        result['complaint_automation'] = [complaint_status(db, store, can_configure=True) for store in stores]
    return result


@app.patch('/settings/schedule')
def schedule_set(body: ScheduleInput, auth: OWNER, db: DB, background: BackgroundTasks):
    row = db.scalar(select(Setting).where(Setting.key == 'automation_schedule').with_for_update())
    current = normalize_schedule(row.value if row else {})
    updates = {key: value for key, value in body.model_dump(exclude_unset=True).items() if value is not None}
    if 'publication_markets' in updates:
        if set(updates['publication_markets']) - {'wb', 'ozon', 'yandex'}:
            raise ValueError('Неизвестный маркетплейс в расписании выгрузки.')
        updates['publication_markets'] = {**current['publication_markets'], **updates['publication_markets']}
    value = {**current, **updates}
    if 'sync_hours' in updates:
        hours = updates['sync_hours']
        value.update(sync_hours=hours, reviews_hours=hours, questions_hours=hours)
    if 'sync_enabled' in updates:
        value['reviews_sync_enabled'] = value['questions_sync_enabled'] = updates['sync_enabled']
    if 'generation_enabled' in updates:
        value['drafts_enabled'] = value['question_drafts_enabled'] = updates['generation_enabled']
        if 'drafts_hours' in updates and 'question_drafts_hours' not in updates:
            value['question_drafts_hours'] = updates['drafts_hours']
    controls = ('reviews_sync_enabled', 'questions_sync_enabled', 'drafts_enabled', 'question_drafts_enabled', 'publication_enabled')
    if any(key in updates for key in (*controls, 'sync_enabled', 'generation_enabled')):
        value['enabled'] = any(value[key] for key in controls)
    elif 'enabled' in updates:
        value['reviews_sync_enabled'] = value['questions_sync_enabled'] = value['enabled']
    value = normalize_schedule(value)
    if value.get('generation_enabled') and not setting(db, 'assistant_enabled', True):
        raise ValueError('Сначала включите ассистента для подготовки ответов')
    from .scheduled_publication import FIELDS, availability_reason
    publication_changed = any(key in updates and value.get(key) != current.get(key) for key in FIELDS)
    changed_markets = {provider for provider in ('wb', 'ozon', 'yandex')
                       if value['publication_markets'][provider] != current['publication_markets'][provider]}
    publication_requested = publication_changed or bool(changed_markets) or updates.get('publication_enabled') is True
    if value.get('publication_enabled') and publication_requested:
        reason = availability_reason(db)
        if reason:
            raise ValueError(reason)
        if not (value.get('publication_reviews') or value.get('publication_questions') or value.get('publication_low_ratings')):
            raise ValueError('Выберите ответы на отзывы или вопросы для автоматической выгрузки.')
        if publication_changed or not current.get('publication_authorization'):
            value.update(publication_authorized_by=auth['user_id'], publication_authorization=str(uuid4()), publication_authorized_at=now())
    if publication_changed:
        for pending_job in db.scalars(select(Job).where(Job.kind == 'scheduled_publication', Job.status.in_(('queued', 'running')))):
            pending_job.cancel_requested = True
            if pending_job.status == 'queued': pending_job.status = 'cancelled'
        for key in list(value):
            if key.startswith('last_publication:'): value.pop(key)
    elif changed_markets:
        # The existing consent remains valid for unaffected markets. Recheck the
        # market switch under the same settings lock immediately before reserving.
        affected = list(db.scalars(select(StoreProfile.id).where(StoreProfile.provider.in_(changed_markets))))
        for pending_job in db.scalars(select(Job).where(Job.kind == 'scheduled_publication',
                Job.status.in_(('queued', 'running')), Job.result['account_id'].as_string().in_(affected))):
            pending_job.cancel_requested = True
            if pending_job.status == 'queued': pending_job.status = 'cancelled'
        for store_id in affected:
            value.pop('last_publication:' + store_id, None)
    # Start newly enabled tasks promptly; changing an interval keeps its last run.
    reset_kinds = []
    for kind, field in (('reviews', 'reviews_sync_enabled'), ('questions', 'questions_sync_enabled'),
                        ('question_drafts', 'question_drafts_enabled')):
        if value['enabled'] and value.get(field) and not (current['enabled'] and current.get(field)):
            reset_kinds.append(kind)
    for key in list(value):
        if any(key == 'last_' + kind or key.startswith('last_' + kind + ':') for kind in reset_kinds):
            value.pop(key)
    if value.get('drafts_enabled'):
        value['drafts_since'] = ('' if value.get('drafts_all_history') else (datetime.now(timezone.utc) - timedelta(days=int(value.get('drafts_days', 7)))).isoformat())
    value = normalize_schedule(value)
    if current['enabled'] and current.get('drafts_enabled') and not (value['enabled'] and value.get('drafts_enabled')):
        from .automation_schedule import stop_automatic_review_jobs
        stop_automatic_review_jobs(db)
    if current['enabled'] and current.get('question_drafts_enabled') and not (value['enabled'] and value.get('question_drafts_enabled')):
        for job in db.scalars(select(Job).where(
            Job.kind=='question_drafts', Job.status.in_(('queued', 'running')),
            Job.result['manual_batch'].as_boolean().is_not(True))):
            job.cancel_requested = True
            if job.status == 'queued':
                job.status = 'cancelled'
            job.result = {**(job.result or {}), 'message':'Генерация по расписанию выключена'}
    enqueue_due_jobs(db, value, time.time())
    set_setting(db, 'automation_schedule', value)
    db.commit()
    background.add_task(run_job_queue)
    return schedule_get(auth, db)


def automated_draft_scope(account_id):
    from .automation_schedule import review_automation_scope
    return review_automation_scope(account_id)


def auto_replies_status(db,auth=None):
    schedule = normalize_schedule(setting(db, 'automation_schedule', {}))
    from .automation_schedule import review_preparation_enabled
    enabled = review_preparation_enabled(db,schedule)
    account_id=active_store(db,auth) if auth else setting(db,'active_store','owner')
    current_job = db.scalar(select(Job).where(automated_draft_scope(account_id), Job.status.in_(['queued', 'running'])).order_by(Job.created_at.desc()).limit(1))
    last_job = db.scalar(select(Job).where(automated_draft_scope(account_id), Job.status.not_in(['queued', 'running'])).order_by(Job.created_at.desc()).limit(1))
    # Both inboxes already poll this endpoint. Include the independent question
    # schedule without adding another network request or changing any settings.
    question_enabled = bool(schedule.get('enabled') and schedule.get('question_drafts_enabled'))
    question_hours = max(1, int(schedule.get('question_drafts_hours', 6)))
    question_last = float(schedule.get(f'last_question_drafts:{account_id}',
                          schedule.get('last_question_drafts', 0) if account_id == 'owner' else 0))
    return {
        'account_id': account_id,
        'enabled': enabled,
        'state': current_job.status if enabled and current_job else ('active' if enabled else 'paused'),
        # Legacy consumers retain the stored field, not a fictional next run.
        'interval_hours': max(1, int(schedule.get('drafts_hours', 6))),
        'next_run_at': None,
        'trigger': 'incoming_reviews',
        'current_job': public(current_job) if current_job else None,
        'last_job': public(last_job) if last_job else None,
        'questions': {
            'enabled': question_enabled,
            'interval_hours': question_hours,
            'next_run_at': int(max(time.time(), question_last + question_hours * 3600) * 1000) if question_enabled else None,
        },
        'publication_scope': {
            'questions': bool(schedule.get('publication_questions', True)),
            'reviews': bool(schedule.get('publication_reviews', True) or schedule.get('publication_low_ratings')),
        },
    }


@app.get('/auto-replies/status')
def get_auto_replies_status(auth: AUTH, db: DB):
    return auto_replies_status(db,auth)


@app.post('/auto-replies/start')
async def start_auto_replies(background: BackgroundTasks, auth: MARKET_OPERATOR, db: DB):
    if not setting(db, 'assistant_enabled', True):
        raise ValueError('Сначала включите ассистента')
    store = db.get(StoreProfile, active_store(db, auth))
    if not store: raise HTTPException(404, 'Магазин не найден')
    can_operate_store(auth, store)
    row = db.scalar(select(Setting).where(Setting.key=='automation_schedule').with_for_update())
    schedule = normalize_schedule(row.value if row else {})
    schedule.update(enabled=True, drafts_enabled=True, generation_enabled=True)
    from .automation_schedule import enqueue_review_generation
    enqueue_review_generation(db,schedule,store,time.time())
    set_setting(db, 'automation_schedule', schedule)
    db.commit()
    result = auto_replies_status(db,auth)
    result['job'] = result['current_job']
    background.add_task(run_job_queue)
    return result


@app.post('/auto-replies/pause')
def pause_auto_replies(auth: MARKET_OPERATOR, db: DB):
    store = db.get(StoreProfile, active_store(db, auth))
    if not store: raise HTTPException(404, 'Магазин не найден')
    can_operate_store(auth, store)
    row = db.scalar(select(Setting).where(Setting.key=='automation_schedule').with_for_update())
    schedule = normalize_schedule(row.value if row else {})
    schedule['drafts_enabled'] = False
    schedule['generation_enabled'] = bool(schedule.get('question_drafts_enabled'))
    schedule['enabled'] = any(schedule.get(field) for field in (
        'reviews_sync_enabled','questions_sync_enabled','question_drafts_enabled','publication_enabled'))
    set_setting(db, 'automation_schedule', schedule)
    from .automation_schedule import stop_automatic_review_jobs
    stop_automatic_review_jobs(db,store.id)
    db.commit()
    return auto_replies_status(db,auth)


@app.get('/ollama')
async def ollama_status(auth: AUTH):
    try:
        models = await ollama.list_models()
        return {'available': True, 'models': [m['name'] for m in models], 'selected': MODEL}
    except ValueError:
        return {'available': False, 'models': [], 'selected': MODEL, 'message': 'Локальный AI не запущен'}


sync_lock = asyncio.Lock()
job_dispatch_lock = asyncio.Lock()
maintenance_lock = ProcessLock('maintenance')
sync_schedule_lock = asyncio.Lock()


async def run_sync_job(job_id):
    async with sync_lock, maintenance_lock:
        from .pipeline_dispatch import run_slice
        await run_slice(job_id, execute_job, session_factory=Session)


async def run_waiting_sync(kinds=('products', 'reviews', 'questions', 'single_draft', 'single_question_draft',
        'scheduled_publication','publication_reconcile','wb_publish_send')):
    from .pipeline_dispatch import parallel_slice
    if parallel_slice.get():
        # The outer check/audit owns one explicit I/O lane. Do not recursively
        # start imports or another model request from an import callback.
        await asyncio.sleep(0)
        return
    # Called only by the worker while it holds both execution locks. Use a
    # separate session after committing a draft, so imports cannot be rolled
    # back with a later generation failure or overlap restore/maintenance.
    # Bulk generation and audits must return to the outer dispatcher. Nesting
    # them here suspends the parent batch until every descendant finishes and
    # defeats its cooperative time slice, starving queued review batches.
    await asyncio.sleep(0)  # Let HTTP requests run even when no interactive job is queued.
    with Session() as db:
        pending = next_job(db, kinds)
        pending_id = pending.id if pending else None
    if pending_id:
        await execute_job(pending_id)


async def run_waiting_interactive():
    # Only the current lock-owning worker calls this after an import commit.
    # Never start another import recursively from an interactive draft.
    await run_waiting_sync(('single_draft', 'single_question_draft'))


async def run_waiting_questions():
    await run_waiting_sync(('single_draft', 'single_question_draft', 'questions'))


async def execute_job(job_id):
    with Session() as db:
        job = db.scalar(select(Job).where(Job.id==job_id).with_for_update())
        if not job or job.cancel_requested:
            if job:
                job.status, job.result = 'cancelled', {**(job.result or {}), 'message': 'Задание отменено', 'current_reviews': []}
                db.commit()
            return
        if job.status != 'queued':
            return
        started_clock = time.monotonic()
        queue_seconds = max(0, time.time() - datetime.fromisoformat((job.result or {}).get('queued_at') or job.created_at).timestamp())
        previous_timing = (job.result or {}).get('timing') or {}
        manual_batch = bool((job.result or {}).get('manual_batch'))
        requested_by = (job.result or {}).get('requested_by', '')
        job_metadata = {key: job.result[key] for key in ('operation_key', 'operation_requested_ids', 'skipped') if key in (job.result or {})}
        job.result = {**(job.result or {}), 'started_at': (job.result or {}).get('started_at') or now(), 'last_served_at': now(), 'retry_at': 0}
        job.status, job.progress, job.attempts = 'running', max(1,job.progress), job.attempts + 1
        kind = job.kind
        account_id = (job.result or {}).get('account_id') or setting(db, 'active_store', 'owner')
        start_checkpoint = (job.result or {}).get('checkpoint') or {}
        db.commit()
        def update_progress(value):
            db.refresh(job)
            job.progress = value
            db.commit()
        def cancelled():
            db.refresh(job)
            return job.cancel_requested
        def schedule_after_import(store, imported_kind):
            row = db.scalar(select(Setting).where(Setting.key == 'automation_schedule').with_for_update())
            schedule = normalize_schedule(row.value if row else {})
            enqueue_generation(db, schedule, store, 'drafts' if imported_kind == 'reviews' else 'question_drafts',
                               time.time())
            set_setting(db, 'automation_schedule', schedule)

        last_receipt_probe = started_clock
        def save_checkpoint(value):
            nonlocal last_receipt_probe
            db.refresh(job)
            job.result = {**(job.result or {}), 'checkpoint': value, 'account_id': account_id,
                          'updated_at': now(), 'message': f'Сохранён прогресс: {value.get("processed", 0)} записей'}
            db.commit()
            current_clock = time.monotonic()
            if kind == 'reviews' and current_clock - last_receipt_probe >= 30:
                last_receipt_probe = current_clock
                # A long import can hand its committed new reviews to the
                # model without waiting for every history page to be read.
                store = db.get(StoreProfile, account_id)
                if store and not job.cancel_requested:
                    schedule_after_import(store, kind)
                    db.commit()
            if current_clock - started_clock >= 30 and other_waiting(db, job_id):
                raise QueueYield()
        failure_error = None
        try:
            if kind in ('wb_publish_prepare', 'wb_publish_send', 'wb_exclusions_audit'):
                from .bulk_publication import prepare_step, send_step
                if kind == 'wb_publish_prepare':
                    await asyncio.to_thread(prepare_step, job_id)
                elif kind == 'wb_exclusions_audit':
                    from .bulk_exclusions import audit_step
                    await asyncio.to_thread(audit_step, job_id)
                else:
                    await send_step(job_id)
                db.refresh(job)
            elif kind == 'scheduled_publication':
                from .scheduled_publication import run_step
                await run_step(job_id)
                db.refresh(job)
            elif kind == 'review_complaint_scan':
                from .complaint_automation import run_step_with_models
                await run_step_with_models(job_id, Session)
                db.refresh(job)
            elif kind == 'editorial_checked_drafts':
                from .editorial_runtime import run_step
                await run_step(job_id,Session)
                db.refresh(job)
            elif kind == 'review_minion':
                from .review_minions import run_step
                await run_step(job_id, session_factory=Session)
                db.refresh(job)
            elif kind == 'fitment_minion':
                from .fitment_minion import run_step
                await run_step(job_id, session_factory=Session)
                db.refresh(job)
            elif kind == 'publication_reconcile':
                from .publication_reconciliation import run_step
                await run_step(job_id)
                db.refresh(job)
            elif kind == 'wb_excluded_recovery':
                from .bulk_recovery import run_step
                await run_step(job_id)
                db.refresh(job)
            elif kind == 'knowledge_research':
                from .knowledge_queue import research_step
                await research_step(job_id)
                db.refresh(job)
            elif kind == 'review_library_audit':
                from .review_library_audit import step
                await step(job_id)
                db.refresh(job)
            elif kind in ('draft_audit', 'draft_recheck'):
                from .draft_audit import repair_step, recheck_step
                await (repair_step(job_id) if kind == 'draft_audit' else recheck_step(job_id))
                db.refresh(job)
            elif kind in ('drafts', 'question_drafts', 'single_draft', 'single_question_draft'):
                since = (job.result or {}).get('since', '')
                is_questions = kind in ('question_drafts', 'single_question_draft')
                is_single = kind in ('single_draft', 'single_question_draft')
                # The batch runner owns short checkpoint sessions and one session per lane.
                # Keep the outer job fresh after concurrent fast/model completions.
                job.result = {**(job.result or {}), 'account_id': account_id}
                db.commit()
                batch_result, single_draft = await cancellable_batch(job_id, generate_draft, run_waiting_sync, Session)
                db.refresh(job)
                processed, failed, total = (batch_result.get(key, 0) for key in ('processed', 'failed', 'total'))
                selected_ids = list(batch_result.get('selected_ids') or [])
                failures = batch_result.get('failures', [])
                failed_ids = batch_result.get('failed_ids', [])
                schedule = setting(db, 'automation_schedule', {})
                proposal_id = None
                if schedule.get('auto_propose') and not is_questions and not is_single and not manual_batch:
                    minimum = max(70, min(100, int(schedule.get('min_quality', 96))))
                    limit = max(1, min(100, int(schedule.get('max_proposals', 100))))
                    candidate_rows = db.execute(
                        select(Review.id, Draft.quality).join(Draft, Draft.review_id == Review.id).where(
                            Review.wb_account_id == account_id,
                            Review.is_answered == False,
                            Review.status == 'draft_ready',
                            Review.rating >= 4,
                            Review.manual == False,
                        ).order_by(Review.created_at.desc()).limit(limit * 5)
                    ).all()
                    candidates = [rid for rid, quality in candidate_rows if (quality or {}).get('passed') and int((quality or {}).get('score', 0)) >= minimum][:limit]
                    if candidates:
                        proposal_id = propose_publish(db, candidates)['id']
                job = db.get(Job, job_id)
                if is_single and (total != 1 or single_draft is None):
                    raise ValueError('Отзыв или вопрос изменился. Обновите страницу')
                job.status, job.progress = ('queued', job.progress) if batch_result.get('yielded') else ('completed', 100)
                job.result = {
                    **batch_result,
                    'processed': processed,
                    'failed': failed,
                    'total': total,
                    'account_id': account_id,
                    'since': since,
                    'failures': failures,
                    'failed_ids': failed_ids,
                    'message': 'Прогресс сохранён; обработка продолжится по очереди' if batch_result.get('yielded') else f'Подготовлено ответов на вопросы: {processed}. Ошибок: {failed}.' if is_questions else f'Подготовлено черновиков: {processed}. Требуют ручной проверки: {failed}.',
                    'proposal_id': proposal_id, 'selected_ids': selected_ids, 'manual_batch': manual_batch, 'requested_by': requested_by,
                    **({'draft': single_draft} if is_single else {}),
                }
            else:
                store = db.get(StoreProfile, account_id)
                provider = provider_for(store) if store else None
                if not provider:
                    raise ValueError('Провайдер магазина не поддерживается')
                operation = provider.sync_products if kind == 'products' else provider.sync_questions if kind == 'questions' else provider.sync_reviews
                try:
                    options = {'resume': start_checkpoint, 'checkpoint': save_checkpoint, 'between_pages': run_waiting_interactive}
                    if (kind in ('reviews', 'products') and store.provider == 'yandex') or (kind == 'products' and store.provider == 'ozon'):
                        options['between_pages'] = run_waiting_questions
                    parameters = inspect.signature(operation).parameters
                    if (kind == 'reviews' and store.provider == 'ozon'
                            and job.result.get('scheduled') is True and 'allow_fresh_head' in parameters):
                        options['allow_fresh_head'] = True
                    if 'between_pages' not in parameters and not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
                        options.pop('between_pages', None)
                    if operation: count = await operation(db, account_id, update_progress, cancelled, **options)
                except TypeError as exc:
                    if 'unexpected keyword argument' not in str(exc):
                        raise
                    try:
                        count = await operation(db, account_id, update_progress, cancelled)
                    except TypeError as legacy_exc:
                        if 'positional' not in str(legacy_exc):
                            raise
                        count = await operation(db)
                job.status, job.progress, job.result = 'completed', 100, {'processed':count, 'account_id': account_id, 'finished_at': now()}
                if kind == 'products' and store.provider in ('ozon', 'yandex'):
                    job.result = {**job.result, 'warning': setting(db, store.provider + '-catalog-warning:' + store.id, '')}
                if kind in ('reviews', 'questions'):
                    schedule_after_import(store, kind)
            job.result = {**(job.result or {}), 'failure_attempts':0}
        except QueueYield as yielded:
            db.refresh(job)
            job.status = 'queued'
            previous_failures = (job.result or {}).get('failure_attempts', 0)
            job.result = {**(job.result or {}), 'failure_attempts':0, 'last_served_at': now(), 'message': 'Прогресс сохранён; очередь передана следующему заданию'}
            from .ozon_reviews import FreshHeadDeferred
            if isinstance(yielded, FreshHeadDeferred):
                # New-head errors do not increment OR reset the existing
                # historical failure budget; normal progress yields still do.
                job.result = {**job.result, 'failure_attempts': previous_failures,
                              'retry_at': yielded.retry_at, 'wait_reason': 'retry',
                              'message': 'Новые отзывы Ozon: ожидание повторной попытки; история сохранена'}
        except asyncio.CancelledError:
            db.rollback()
            db.expire_all()
            job = db.get(Job, job_id)
            if asyncio.current_task().cancelling() and not job.cancel_requested:
                # Preserve resumable imports when the worker shuts down. Manual
                # cancellation is raised by cancelled(), without task.cancel().
                job.status = 'queued' if kind in ('products', 'reviews', 'questions', 'drafts', 'question_drafts', 'draft_audit', 'draft_recheck', 'review_library_audit', 'review_minion', 'fitment_minion', 'knowledge_research', 'wb_publish_prepare', 'wb_publish_send', 'wb_exclusions_audit', 'wb_excluded_recovery', 'scheduled_publication', 'publication_reconcile', 'review_complaint_scan', 'editorial_checked_drafts') else 'interrupted'
                job.result = {**(job.result or {}), 'account_id': account_id,
                              'message': 'Работа прервана перезапуском приложения'}
                db.commit()
                raise
            job.status, job.result = 'cancelled', {**(job.result or {}), 'message': 'Задание отменено', 'account_id': account_id}
        except Exception as error:
            failure_error = error
            db.rollback()
            db.expire_all()
            job = db.get(Job, job_id)
            failure_attempts = int((job.result or {}).get('failure_attempts', 0)) + 1
            job.result = {**(job.result or {}), 'failure_attempts': failure_attempts}
            if failure_attempts < min(job.max_attempts, 5) and not job.cancel_requested:
                job.status, job.result = 'queued', {**(job.result or {}), 'message': 'Ожидает повторной попытки', 'account_id': account_id, 'detail': (str(error) or type(error).__name__)[:500], 'retry_at': time.time() + min(300, 30 * 2 ** min(job.attempts - 1, 3))}
                job.result = {**job.result, 'wait_reason': 'retry'}
            else:
                default_message = 'Автоответы не завершены. Проверьте локальную модель и повторите задание.' if kind in ('drafts','question_drafts','single_draft','single_question_draft') else 'Синхронизация не завершена.'
                if kind == 'scheduled_publication': default_message = 'Автоматическая выгрузка не завершена. Проверьте состояние магазинов.'
                if kind == 'review_complaint_scan': default_message = 'Проверка оснований для жалоб не завершена.'
                detail = (str(error) or type(error).__name__)[:500]
                message = f'{default_message} {detail}'
                job.status, job.result = 'failed', {**(job.result or {}), 'message':message, 'account_id': account_id, 'error_type': type(error).__name__, 'detail': detail, 'finished_at': now()}
                actor = db.get(User, requested_by) if requested_by else None
                db.add(Activity(user_id=requested_by or 'system', username=actor.username if actor else 'system',
                                method='POST', path='/jobs/' + job_id, status=500,
                                details={'event': 'job_failed', 'job_kind': kind}))
        if kind == 'review_minion' and job.cancel_requested:
            job.status = 'cancelled'
            job.result = {**(job.result or {}), 'message': 'Миньон остановлен'}
        elapsed = round(time.monotonic() - started_clock, 2)
        timing = {'queue_seconds':round(queue_seconds, 2), 'processing_seconds':elapsed,
            'total_processing_seconds':round(previous_timing.get('total_processing_seconds', 0)+elapsed, 2),
            'slices':int(previous_timing.get('slices', 0))+1}
        job.result = {**job_metadata, **(job.result or {}), 'last_served_at':now(), 'timing':timing}
        if job.status == 'queued':
            job.result = {**job.result, 'queued_at':now()}
            job.result.pop('finished_at', None)
        else:
            job.result = {**job.result, 'finished_at':now()}
        notification_center.safely(db, notification_center.job_outcome, job, account_id, failure_error)
        db.commit()


_next_recheck_retirement = 0.0


async def run_job_queue():
    global _next_recheck_retirement
    if os.environ.get('WB_BACKGROUND_ROLE') == 'api':
        return  # The persistent worker consumes committed jobs, including after a crash.
    async with job_dispatch_lock:
        while True:
            if time.monotonic() >= _next_recheck_retirement:
                _next_recheck_retirement = time.monotonic() + 60
                # Between slices, under the same lock order as execution.
                # This is bounded housekeeping, not a model or network task.
                async with sync_lock, maintenance_lock:
                    from .recheck_retirement import retire_obsolete
                    with Session() as db:
                        try:
                            retire_obsolete(db)
                            db.commit()
                        except Exception as error:
                            db.rollback()
                            import logging
                            logging.getLogger(__name__).warning(
                                'Targeted recheck retirement deferred: %s', type(error).__name__)
            with Session() as db:
                job = next_job(db)
                job_id = job.id if job else None
            if not job_id:
                return
            await run_sync_job(job_id)
            with Session() as db:
                retry = db.get(Job, job_id)
                if retry and retry.status == 'queued':
                    await asyncio.sleep(2)


def update_schedule_times(changes):
    with Session() as db:
        row = db.scalar(select(Setting).where(Setting.key == 'automation_schedule').with_for_update())
        value = {**(row.value if row else {}), **changes}
        set_setting(db, 'automation_schedule', value)
        db.commit()


def queue_scheduled_jobs(current=None):
    # No network awaits inside the settings transaction. Changing a setting in
    # the API cannot be overwritten later by a stale scheduler snapshot.
    with Session() as db:
        row = db.scalar(select(Setting).where(Setting.key == 'automation_schedule').with_for_update())
        value = normalize_schedule(row.value if row else {})
        enqueue_due_jobs(db, value, time.time() if current is None else current)
        from .publication_reconciliation import enqueue_due
        enqueue_due(db)
        set_setting(db, 'automation_schedule', value)
        db.commit()


async def scheduler_maintenance():
    try:
        def index_existing_review_templates():
            from .learned_reply_templates import backfill_shared_replies
            with Session() as db:
                backfill_shared_replies(db)
                db.commit()
        await asyncio.to_thread(index_existing_review_templates)
        with Session() as db:
            schedule = normalize_schedule(setting(db, 'automation_schedule', {}))
        current = time.time()
        if current - float(schedule.get('last_database_check', 0)) >= 3600:
            try:
                health = await asyncio.to_thread(database_health)
            except Exception:
                health = {'status': 'failed'}
            update_schedule_times({'last_database_check': current})
            with Session() as db:
                notification_center.safely(db, notification_center.database_outcome, health.get('status') == 'ok')
                db.commit()
        if DATABASE_URL.startswith('sqlite:') and current - float(schedule.get('last_recovery_snapshot', 0)) >= 6 * 3600:
            async with maintenance_lock:
                await asyncio.to_thread(recovery_snapshot, 10)
            update_schedule_times({'last_recovery_snapshot': current})
        if schedule.get('enabled') and current - float(schedule.get('last_backup', 0)) >= max(1, int(schedule.get('backup_hours', 24))) * 3600:
            async with maintenance_lock:
                await asyncio.to_thread(backup)
                if DATABASE_URL.startswith('sqlite:'):
                    await asyncio.to_thread(recovery_snapshot)
            update_schedule_times({'last_backup': current})
        with Session() as db:
            portable_sync = setting(db, 'portable_sync', {'enabled': False})
            sync_account = db.get(Account, 'portable:sync')
            password = decrypt_secret(sync_account.encrypted_token) if portable_sync.get('enabled') and sync_account else None
        if password and current - float(portable_sync.get('last_sync', 0)) >= max(1, int(portable_sync.get('hours', 24))) * 3600:
            destination = Path(str(portable_sync.get('directory', ''))).expanduser().resolve()
            if not destination.is_dir():
                raise ValueError('Папка синхронизации недоступна')
            async with maintenance_lock:
                export = await asyncio.to_thread(portable_backup, password)
                copied = await asyncio.to_thread(shutil.copy2, export, destination / export.name)
                verified = await asyncio.to_thread(portable_verify, copied, password)
            for obsolete in sorted(destination.glob('wb-assistant-*.wbai'), key=lambda path:path.stat().st_mtime, reverse=True)[10:]:
                obsolete.unlink(missing_ok=True)
            with Session() as db:
                latest = setting(db, 'portable_sync', {})
                latest.update(last_sync=current,last_verified=current,last_verified_counts={'reviews':verified['reviews'],'drafts':verified['drafts']},last_file=Path(copied).name,last_error='')
                set_setting(db, 'portable_sync', latest)
                db.commit()
        with Session() as db:
            pending_notifications = notification_center.pending_telegram(db)
            for notification in pending_notifications:
                store = db.get(StoreProfile, notification['store_id']) if notification['store_id'] else None
                context = (store.name + '\n') if store else ''
                if await send_telegram(db, notification['title'] + '\n' + context + notification['message']):
                    notification_center.mark_telegram_sent(db, notification)
                    db.commit()
            set_setting(db, 'scheduler_status', {'state': 'ok', 'checked_at': now(), 'last_error': ''})
            db.commit()
    except Exception as error:
        with Session() as db:
            set_setting(db, 'scheduler_status', {'state': 'error', 'checked_at': now(), 'last_error': type(error).__name__})
            db.commit()


async def scheduler_loop():
    maintenance_task = None
    try:
        while True:
            await asyncio.sleep(30)
            scheduler_state = 'ok'
            try:
                queue_scheduled_jobs()
                # Backups may wait for the batch lock for a long time. Their
                # separate task must not prevent the next scheduled sync tick.
                if maintenance_task is None or maintenance_task.done():
                    if maintenance_task:
                        maintenance_task.result()
                    maintenance_task = asyncio.create_task(scheduler_maintenance())
                if not job_dispatch_lock.locked():
                    asyncio.create_task(run_job_queue())
            except Exception as error:
                scheduler_state = 'error'
                with Session() as db:
                    set_setting(db, 'scheduler_status', {'state': 'error', 'checked_at': now(), 'last_error': type(error).__name__})
                    db.commit()
            model_state = 'ok'
            try:
                result = await asyncio.wait_for(ollama.health_check(), timeout=5)
                if not result.get('models'):
                    model_state = 'unavailable'
            except Exception:
                model_state = 'unavailable'
            with Session() as db:
                previous = setting(db, 'worker_heartbeat', {}) or {}
                heartbeat = {'at': now(), 'scheduler': scheduler_state, 'model': model_state}
                release = os.environ.get('WB_RELEASE_SHA', '')
                if re.fullmatch(r'[0-9a-f]{40}', release):
                    heartbeat['revision'] = release
                notification_center.safely(db, notification_center.observe_runtime, heartbeat, previous)
                set_setting(db, 'worker_heartbeat', heartbeat)
                db.commit()
    finally:
        if maintenance_task:
            maintenance_task.cancel()
            await asyncio.gather(maintenance_task, return_exceptions=True)


@app.post('/jobs/sync/{kind}')
async def schedule_sync(kind: str, background: BackgroundTasks, auth: AUTH, db: DB, store_id: str = ''):
    if kind not in ('products','reviews','questions'):
        raise HTTPException(404)
    active = store_id or active_store(db, auth)
    store = db.get(StoreProfile, active)
    if not store: raise HTTPException(404, 'Магазин не найден')
    can_operate_store(auth, store)
    if store.provider == 'wb': wb_token(db, active)
    elif not db.get(Account, active): raise ValueError('Сначала подключите API выбранного магазина')
    async with sync_schedule_lock:
        existing = db.scalar(select(Job).where(
            Job.kind == kind, Job.status.in_(['queued', 'running']),
            Job.cancel_requested == False,
            func.coalesce(Job.result['account_id'].as_string(), 'owner') == active,
        ).order_by(Job.created_at.asc()))
        if existing:
            background.add_task(run_job_queue)
            return public(existing)
        job = Job(id=str(uuid4()), kind=kind, result={'account_id': active})
        db.add(job)
        db.commit()
    background.add_task(run_job_queue)
    return public(job)


selected_drafts_lock = asyncio.Lock()


class AllDraftsInput(Payload):
    manual_start: bool = False


@app.post('/jobs/drafts')
async def schedule_all_drafts(background: BackgroundTasks, auth: AUTH, db: DB, body: AllDraftsInput | None = None):
    can(auth, 'assistant:use')
    active = active_store(db, auth)
    store = db.get(StoreProfile, active)
    if not store: raise HTTPException(404, 'Магазин не найден')
    can_operate_store(auth, store)
    manual = bool(body and body.manual_start)
    if manual and not setting(db, 'assistant_enabled', True):
        raise ValueError('Сначала включите ассистента')
    async with selected_drafts_lock:
        pending = db.scalars(select(Job).where(Job.kind == 'drafts', Job.status.in_(['queued', 'running']), Job.cancel_requested == False, func.coalesce(Job.result['account_id'].as_string(), 'owner') == active).order_by(Job.created_at.asc()))
        for existing in pending:
            # A page selection or a date-limited scheduled run cannot stand in
            # for an explicit request to process the entire store.
            if ((existing.result or {}).get('scheduled') or (existing.result or {}).get('selected_ids')
                    or (existing.result or {}).get('since')):
                continue
            background.add_task(run_job_queue)
            return public(existing)
        result = {'account_id': active, 'manual_requested':True,
                  'message': 'Подготовка ответов поставлена в очередь'}
        if manual:
            total = db.scalar(select(func.count()).select_from(Review).outerjoin(Draft, Draft.review_id == Review.id).where(
                Review.wb_account_id == active, Review.is_answered == False,
                Review.status != 'publishing', ~Review.marketplace.like('%_question'), Draft.id.is_(None))) or 0
            result.update(manual_batch=True, requested_by=auth['user_id'], total=total, processed=0, failed=0)
        job = Job(id=str(uuid4()), kind='drafts', priority=45 if manual else 50, result=result)
        db.add(job)
        db.commit()
        background.add_task(run_job_queue)
        return public(job)


class SelectedDraftsInput(Payload):
    review_ids: list[str] = Field(min_length=1, max_length=100)
    operation_key: str = Field(default='', max_length=80)


@app.post('/jobs/selected-drafts')
async def schedule_selected_drafts(body: SelectedDraftsInput, background: BackgroundTasks, auth: MARKET_OPERATOR, db: DB):
    async with selected_drafts_lock:
        can(auth, 'assistant:use')
        if not setting(db, 'assistant_enabled', True):
            raise ValueError('Сначала включите ассистента')
        active = active_store(db, auth)
        store = db.get(StoreProfile, active)
        if not store:
            raise HTTPException(404, 'Магазин не найден')
        can_operate_store(auth, store)
        ids = list(dict.fromkeys(body.review_ids))
        rows = list(db.scalars(select(Review).where(Review.id.in_(ids), Review.wb_account_id == active, ~Review.marketplace.like('%_question'))))
        if len(rows) != len(ids):
            raise HTTPException(404, 'Один из выбранных отзывов недоступен')
        if body.operation_key:
            previous = db.scalar(select(Job).where(Job.kind == 'drafts', Job.result['operation_key'].as_string() == body.operation_key, Job.result['requested_by'].as_string() == auth['user_id'], Job.result['account_id'].as_string() == active))
            if previous:
                if sorted((previous.result or {}).get('operation_requested_ids') or []) != sorted(ids):
                    raise HTTPException(409, 'Этот запрос уже использован для другой подборки')
                return public(previous)
        pending = list(db.scalars(select(Job).where(
            Job.kind == 'drafts', Job.status.in_(['queued', 'running']), Job.cancel_requested == False,
            Job.result['account_id'].as_string() == active,
        ).order_by(Job.created_at.asc())))
        covering = next((job for job in pending if not (job.result or {}).get('selected_ids') and not (job.result or {}).get('since')), None)
        if covering:
            return public(covering)
        existing_ids = set(db.scalars(select(Draft.review_id).where(Draft.review_id.in_(ids))))
        eligible = sorted(row.id for row in rows if not row.is_answered and row.status != 'publishing' and row.id not in existing_ids)
        covered_ids = {rid for job in pending for rid in (job.result or {}).get('selected_ids', [])}
        uncovered = [rid for rid in eligible if rid not in covered_ids]
        if eligible and not uncovered:
            return public(next(job for job in pending if set((job.result or {}).get('selected_ids') or []) & set(eligible)))
        eligible = uncovered
        for job in db.scalars(select(Job).where(Job.kind == 'drafts', Job.status.in_(['queued', 'running']), Job.result['account_id'].as_string() == active)):
            if (job.result or {}).get('manual_batch') and sorted((job.result or {}).get('selected_ids') or []) == eligible:
                return public(job)
        if not eligible:
            raise HTTPException(409, 'У выбранных отзывов уже есть ответы или черновики. Ваши правки сохранены')
        job = Job(id=str(uuid4()), kind='drafts', priority=45, max_attempts=1,
                  result={'account_id': active, 'selected_ids': eligible, 'requested_by': auth['user_id'],
                          'manual_batch': True, 'operation_key': body.operation_key, 'operation_requested_ids': sorted(ids), 'requested_total': len(ids), 'total': len(ids), 'remaining': len(eligible), 'processed': 0, 'failed': 0,
                          'skipped': len(ids) - len(eligible), 'message': 'Выбранные отзывы поставлены в очередь'})
        db.add(job)
        db.commit()
        background.add_task(run_job_queue)
        return public(job)


@app.get('/generation/metrics')
def reply_generation_metrics(auth: OWNER, db: DB):
    return generation_metrics(db, active_store(db, auth))


@app.get('/generation/diagnostics')
def reply_generation_diagnostics(auth: OWNER, db: DB):
    from .autonomy_diagnostics import snapshot
    return snapshot(db, active_store(db, auth))


@app.get('/generation/diagnostics/delivery')
def reply_delivery_diagnostics(auth: OWNER, db: DB, since: str):
    from .delivery_diagnostics import confirmed_delivery, DeliveryInputError, DeliveryWindowTooLarge
    try:
        data = confirmed_delivery(db, active_store(db, auth), since)
    except DeliveryInputError as error:
        raise HTTPException(422, str(error)) from None
    except DeliveryWindowTooLarge:
        raise HTTPException(422, 'Слишком большой объём сверок. Укажите более позднее начало проверки.') from None
    return JSONResponse(data, headers={'Cache-Control': 'no-store'})


@app.get('/generation/diagnostics/prometheus')
def reply_diagnostics_prometheus(auth: OWNER, db: DB):
    from .autonomy_diagnostics import snapshot, exposition
    payload, content_type = exposition(snapshot(db, active_store(db, auth)))
    return Response(content=payload, headers={'Content-Type':content_type,'Cache-Control':'no-store'})


@app.get('/jobs/drafts/preview')
def preview_all_drafts(auth: AUTH, db: DB):
    active = active_store(db, auth)
    base = select(func.count()).select_from(Review).outerjoin(Draft, Draft.review_id == Review.id).where(
        Review.wb_account_id == active,
        Review.is_answered == False,
        Review.status != 'publishing',
        Draft.id.is_(None),
    )
    total = db.scalar(base) or 0
    quick = db.scalar(base.where(Review.text == '', Review.rating >= 4)) or 0
    ai = max(0, total - quick)
    estimated_seconds = quick * 0.05 + ai * 25
    return {'total': total, 'quick': quick, 'ai': ai, 'estimated_minutes': max(1, round(estimated_seconds / 60)) if total else 0}


@app.get('/jobs')
def jobs(auth: AUTH, db: DB, request: Request, compact: bool = False):
    # Long all-store batches must remain visible even after hundreds of newer
    # individual replies have pushed them out of the recent history window.
    active_first = case((Job.status.in_(['queued', 'running']), 0), else_=1)
    if compact:
        fields = ('account_id', 'requested_by', 'manual_batch', 'operation_key', 'total', 'processed', 'failed',
                  'message', 'timing', 'started_at', 'finished_at', 'updated_at', 'failures', 'selected_ids', 'since', 'last_served_at', 'retry_at', 'detail', 'checked', 'changed', 'manual_preserved',
                  'skipped', 'attention', 'manual_errors', 'remaining', 'retrying', 'current_reviews', 'queue_version', 'requested_total',
                  'retry_draft_id', 'check_retries', 'manual_check','manual_question_check')
        columns = [column for column in Job.__table__.columns if column.name != 'result']
        query = select(*columns, *(Job.result[key].label('r_' + key) for key in fields))
        if auth['role'] != 'owner':
            query = query.where(Job.result['account_id'].as_string() == active_store(db, auth))
        rows = []
        for row in db.execute(query.order_by(active_first, Job.created_at.desc()).limit(100)).mappings():
            rows.append({**{column.name: row[column.name] for column in columns},
                         'result': {key: row['r_' + key] for key in fields if row['r_' + key] is not None}})
        etag = '"' + hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest() + '"'
        if request.headers.get('if-none-match') == etag:
            return Response(status_code=304, headers={'ETag': etag})
        return JSONResponse(rows, headers={'ETag': etag})
    query = select(Job)
    if auth['role'] != 'owner':
        query = query.where(Job.result['account_id'].as_string() == active_store(db, auth))
    rows = list(db.scalars(query.order_by(active_first, Job.created_at.desc()).limit(100)))
    return [public(j) for j in rows]


@app.post('/jobs/{jid}/cancel')
def cancel_job(jid: str, auth: MARKET_OPERATOR, db: DB):
    job = db.get(Job, jid)
    if not job or job.status not in ('queued', 'running'):
        raise ValueError('Это задание уже завершено')
    if auth['role'] != 'owner' and (job.result or {}).get('account_id') != active_store(db, auth):
        raise HTTPException(404, 'Задание не найдено')
    job_store = (job.result or {}).get('account_id')
    if job_store:
        can_operate_store(auth, db.get(StoreProfile, job_store))
    elif auth['role'] != 'owner':
        raise HTTPException(403, 'Это задание доступно только владельцу')
    if job.kind == 'publication_reconcile':
        raise HTTPException(409, 'Сверка уже отправленных ответов завершится автоматически')
    job.cancel_requested = True
    if job.kind in ('wb_publish_prepare', 'wb_publish_send'):
        parent = db.get(Action, (job.result or {}).get('parent_id', ''))
        if parent and parent.status in ('preparing', 'pending', 'sending'):
            parent.status = 'cancelled'
    if job.status == 'queued':
        job.status = 'cancelled'
    job.result = {**(job.result or {}), 'message': 'Остановка подготовки ответов' if job.status == 'running' else 'Задание отменено'}
    db.commit()
    return public(job)


@app.post('/jobs/{jid}/retry')
async def retry_job(jid: str, background: BackgroundTasks, auth: MARKET_OPERATOR, db: DB):
    job = db.get(Job, jid)
    if not job or job.status not in ('failed', 'interrupted', 'cancelled'):
        raise ValueError('Повтор доступен только для незавершённого задания')
    if auth['role'] != 'owner' and (job.result or {}).get('account_id') != active_store(db, auth):
        raise HTTPException(404, 'Задание не найдено')
    job_store = (job.result or {}).get('account_id')
    if job_store:
        can_operate_store(auth, db.get(StoreProfile, job_store))
    elif auth['role'] != 'owner':
        raise HTTPException(403, 'Это задание доступно только владельцу')
    job.status, job.cancel_requested, job.progress, job.attempts = 'queued', False, 0, 0
    if job.kind == 'review_minion':
        from .review_minions import restart
        restart(job)
    db.commit()
    background.add_task(run_job_queue)
    return public(job)


@app.get('/jobs/{jid}')
def get_job(jid: str, auth: AUTH, db: DB):
    job = db.get(Job,jid)
    if not job:
        raise HTTPException(404)
    if auth['role'] != 'owner' and (job.result or {}).get('account_id') != active_store(db, auth):
        raise HTTPException(404)
    return public(job)


@app.get('/sync/status')
def sync_status(auth: AUTH, db: DB):
    ranked = select(Job.id, func.row_number().over(
        partition_by=(Job.kind, Job.status, Job.result['account_id'].as_string()),
        order_by=(Job.created_at.desc(), Job.id.desc())).label('rank')).where(
            Job.kind.in_(['products', 'reviews', 'questions'])).subquery()
    jobs = list(db.scalars(select(Job).join(ranked, Job.id == ranked.c.id).where(ranked.c.rank == 1)
                          .order_by(Job.created_at.desc(), Job.id.desc())))
    result = []
    for store in db.scalars(select(StoreProfile).order_by(StoreProfile.created_at)):
        kinds = {}
        for kind in ('products', 'reviews', 'questions'):
            matching = [job for job in jobs if job.kind == kind and (job.result or {}).get('account_id') == store.id]
            # An older running import takes precedence over a queued duplicate.
            latest = next((job for job in matching if job.status == 'running'), None) or (matching[0] if matching else None)
            success = next((job for job in matching if job.status == 'completed'), None)
            kinds[kind] = {
                'state': latest.status if latest else 'never',
                'progress': latest.progress if latest else 0,
                'phase': (latest.result or {}).get('checkpoint', {}).get('phase', '') if latest else '',
                'updated_at': (latest.result or {}).get('updated_at', '') if latest else '',
                'message': (latest.result or {}).get('message', '') if latest else '',
                'processed': (latest.result or {}).get('processed', (latest.result or {}).get('checkpoint', {}).get('processed', 0)) if latest else 0,
                'last_success_at': (success.result or {}).get('finished_at', success.created_at) if success else '',
                'last_success_count': (success.result or {}).get('processed', 0) if success else 0,
                'job_id': latest.id if latest else '',
            }
        result.append({'store_id': store.id, 'store_name': store.name, 'provider': store.provider, 'kinds': kinds})
    return {'stores': result}


@app.post('/sync/{kind}')
async def sync(kind: str, auth: MARKET_OPERATOR, db: DB):
    store = db.get(StoreProfile, active_store(db, auth))
    if not store: raise HTTPException(404, 'Магазин не найден')
    can_operate_store(auth, store)
    if kind == 'products' and store.provider not in ('wb', 'yandex', 'ozon'):
        raise ValueError('Отдельная загрузка каталога для этого маркетплейса пока недоступна')
    provider = provider_for(store)
    if sync_lock.locked():
        raise ValueError('Синхронизация уже выполняется')
    async with sync_lock, maintenance_lock:
        if kind == 'products':
            count = await provider.sync_products(db, store.id)
        elif kind == 'reviews':
            count = await provider.sync_reviews(db, store.id)
        elif kind == 'questions':
            count = await provider.sync_questions(db, store.id)
        else:
            raise HTTPException(404)
    return {'processed': count}


@app.get('/reviews')
def reviews(auth: AUTH, db: DB, q: str = '', unanswered: bool = False, max_rating: int = 5, days: int = 0, product_id: str = '', limit: int = 100, attention: bool = False):
    return reviews_search(db, q, unanswered, max_rating, days, product_id, limit, account_id=active_store(db, auth), attention=attention)


@app.get('/reviews/page')
def reviews_paginated(auth: AUTH, db: DB, q: str = '', unanswered: bool = False, max_rating: int = 5, days: int = 0, product_id: str = '', limit: int = 30, offset: int = 0, attention: bool = False, view: Literal['all', 'positive', 'negative', 'rating_only', 'with_text', 'manual', 'wrong_item', 'no_effect', 'odor', 'context'] = 'all', review_ids: str = '', ratings: list[int] = Query(default=[]), text_status: Literal['all', 'with_text', 'rating_only'] = 'all', answer_status: Literal['all', 'answered', 'unanswered'] = 'all', draft_status: Literal['all', 'generated', 'missing'] = 'all', manual_only: bool = False, technical_only: bool = False, brands: list[str] = Query(default=[]), categories: list[str] = Query(default=[]), dashboard_period: Literal['', 'today', 'week', 'month'] = '', rolling_days: int = 0, sentiment: Literal['all', 'positive', 'negative', 'mixed', 'unknown'] = 'all'):
    if len(ratings) > 5 or any(r < 1 or r > 5 for r in ratings) or any(len(values) > 100 or any(len(value) > 200 for value in values) for values in (brands, categories)):
        raise HTTPException(422, 'Недопустимые значения фильтра')
    return reviews_page(db, q=q, unanswered=unanswered, max_rating=max_rating, days=days, product_id=product_id, limit=limit, offset=offset, account_id=active_store(db, auth), attention=attention, view=view, review_ids=review_ids, ratings=ratings, text_status=text_status, answer_status=answer_status, draft_status=draft_status, manual_only=manual_only, technical_only=technical_only, brands=brands, categories=categories, dashboard_period=dashboard_period, sentiment=sentiment, rolling_days=rolling_days)


@app.get('/reviews/facets')
def reviews_available_filters(auth: AUTH, db: DB):
    store = active_store(db, auth)
    return cached_read(db, ('review-facets', store), lambda: review_facets(db, store), seconds=15)


@app.get('/reviews/counts')
def review_counts(auth: AUTH, db: DB, q: str = ''):
    store = active_store(db, auth)
    return cached_read(db, ('review-counts', store, q), lambda: review_filter_counts(db, q=q, account_id=store))


@app.get('/drafts/{did}')
def current_draft(did: str, auth: AUTH, db: DB):
    item = db.get(Draft, did)
    review = db.get(Review, item.review_id) if item else None
    if not review or review.wb_account_id != active_store(db, auth):
        raise HTTPException(404, 'Черновик не найден')
    return draft_public(db, item)


@app.get('/drafts/{did}/rules')
def current_draft_rules(did: str, auth: AUTH, db: DB):
    item = db.get(Draft, did)
    review = db.get(Review, item.review_id) if item else None
    if not review or review.wb_account_id != active_store(db, auth):
        raise HTTPException(404, 'Черновик не найден')
    product = db.get(Product, review.product_id)
    if not product:
        raise HTTPException(404, 'Товар не найден')
    from .rule_report import draft_rule_report
    return draft_rule_report(db, item, review, product)


@app.get('/questions/page')
def questions_paginated(auth: AUTH, db: DB, q: str = '', unanswered: bool = False, status: str = '', kind: str = '', limit: int = 30, offset: int = 0, product_id: str = '', days: int = 0, dashboard_period: Literal['', 'today', 'week', 'month'] = '', rolling_days: int = 0):
    limit, offset = min(200, max(1, limit)), max(0, offset)
    conditions = [Review.wb_account_id == active_store(db, auth), Review.marketplace.like('%_question')]
    if product_id:
        conditions.append(Review.product_id == product_id)
    if dashboard_period:
        from .incoming_volume import dashboard_period_conditions
        conditions.extend(dashboard_period_conditions(Review.created_at, dashboard_period))
    elif rolling_days > 0:
        conditions.append(Review.created_at >= (datetime.now(timezone.utc)-timedelta(days=min(365,rolling_days))).isoformat())
    elif days > 0:
        start = datetime.now(timezone(timedelta(hours=3))).replace(hour=0, minute=0, second=0, microsecond=0) if days == 1 else datetime.now(timezone.utc) - timedelta(days=min(days,3650))
        conditions.append(Review.created_at >= start.isoformat())
    if q:
        conditions.append(Review.text.contains(q, autoescape=True) | Product.name.contains(q, autoescape=True) | Product.brand.contains(q, autoescape=True))
    if unanswered:
        conditions.append(Review.is_answered == False)
    if status == 'answered':
        conditions.append(Review.is_answered == True)
    elif status == 'draft':
        conditions.extend((Review.is_answered == False, Review.status.in_(['draft_ready','pending_confirmation'])))
    query = select(Review).join(Product).where(*conditions)
    ordered = query.order_by(Review.created_at.desc(), Review.id)
    if kind:
        # Preserve the exact existing intent classifier and stable ordering.
        # Read only ID/text while counting; retain only the requested page.
        # Never instantiate every matching Review and its JSON context.
        page_ids = []
        total = 0
        narrow = ordered.with_only_columns(Review.id, Review.text, maintain_column_froms=True)
        for rid, body in db.execute(narrow.execution_options(yield_per=1000)):
            if question_intent(body) != kind:
                continue
            if offset <= total < offset + limit:
                page_ids.append(rid)
            total += 1
        found = {row.id: row for row in db.scalars(select(Review).where(Review.id.in_(page_ids)))} if page_ids else {}
        rows = [found[rid] for rid in page_ids if rid in found]
    else:
        total = db.scalar(select(func.count()).select_from(Review).join(Product).where(*conditions)) or 0
        rows = list(db.scalars(ordered.offset(offset).limit(limit)))
    items = review_items(db, rows)
    for item in items:
        item['question_type'] = question_intent(item['text'])
    return {'items': items, 'total': total, 'limit': limit, 'offset': offset, 'has_more': offset + len(items) < total}


@app.get('/questions/stats')
def question_stats(auth: AUTH, db: DB):
    active = active_store(db, auth)
    return cached_read(db, ('question-stats', active), lambda: _question_stats(db, active), seconds=10)


def _question_stats(db, active):
    base = [Review.wb_account_id == active, Review.marketplace.like('%_question')]
    result = {'total': 0, 'unanswered': 0, 'drafts': 0, 'answered': 0, 'types': {}}
    query = select(Review.text, Review.is_answered, Review.status).where(*base)
    for body, answered, status in db.execute(query.execution_options(yield_per=1000)):
        label = question_intent(body)
        result['types'][label] = result['types'].get(label, 0) + 1
        result['total'] += 1
        result['answered' if answered else 'unanswered'] += 1
        result['drafts'] += int(not answered and status in ('draft_ready', 'pending_confirmation'))
    return result


@app.get('/products')
def products(auth: AUTH, db: DB, q: str = ''):
    store = db.get(StoreProfile, active_store(db, auth))
    scope = product_scope(store)
    return [public(p) for p in db.scalars(select(Product).where(scope, product_search_condition(q)).limit(200))]


@app.get('/products/knowledge')
def product_knowledge_report(auth: AUTH,db: DB):
    return knowledge_report(db,db.get(StoreProfile,active_store(db,auth)))


@app.post('/products/knowledge/refresh')
async def product_knowledge_refresh(request: Request,auth: OWNER,db: DB):
    store=db.get(StoreProfile,active_store(db,auth))
    if not store:raise HTTPException(404,'Магазин не выбран')
    result=await asyncio.to_thread(refresh_reviewed_knowledge,db,store)
    request.state.activity_details={'event':'product_knowledge_refreshed','changed_products':result['changed_products'],'added_facts':result['added_facts']}
    return result


@app.post('/products/knowledge/research')
async def urgent_knowledge_research(background: BackgroundTasks, auth: OWNER, db: DB):
    from .knowledge_queue import urgent_product_ids
    store_id = active_store(db, auth)
    existing = db.scalar(select(Job).where(Job.kind == 'knowledge_research', Job.status.in_(('queued', 'running')),
                                         Job.result['account_id'].as_string() == store_id))
    if not existing:
        ids = urgent_product_ids(db, store_id)
        existing = Job(id=str(uuid4()), kind='knowledge_research', priority=150, max_attempts=1000,
                       result={'account_id': store_id, 'product_ids': ids, 'total': len(ids), 'cursor': 0,
                               'message': 'Поиск инструкций для товаров с неотвеченными вопросами и жалобами'})
        db.add(existing); db.commit()
    background.add_task(run_job_queue)
    return public(existing)


@app.get('/products/page')
def products_paginated(auth: AUTH, db: DB, q: str = '', limit: int = 60, offset: int = 0, knowledge: str = 'all', sort: Literal['source','name','name-desc','article'] = 'source'):
    limit, offset = min(200, max(1, limit)), max(0, offset)
    store = db.get(StoreProfile, active_store(db, auth))
    scope = product_scope(store)
    if knowledge not in ('all', 'ready', 'missing', 'priority', 'identity'):
        raise HTTPException(422, 'Неизвестный фильтр сведений')
    conditions = [scope]
    if knowledge in ('ready', 'missing'):
        trusted = knowledge_condition(db)
        conditions.append(trusted if knowledge == 'ready' else ~trusted)
    if knowledge == 'identity':
        from .product_identity import identity_conflict_condition
        conditions.append(identity_conflict_condition())
    if knowledge == 'priority':
        conditions.extend([~knowledge_condition(db), Product.id.in_(priority_products(store.id))])
    query = select(Product).where(*conditions)
    count_query = select(func.count()).select_from(Product).where(*conditions)
    if q:
        condition = product_search_condition(q)
        query, count_query = query.where(condition), count_query.where(condition)
    domains={row.key.removeprefix('official_domain:'):row.value for row in db.scalars(select(Setting).where(Setting.key.startswith('official_domain:')))}
    from .product_identity import identity_warning
    # Sort the whole selected catalog before pagination, ignoring differences
    # in letter case (SQLite lower() does not handle Cyrillic).
    def folded(column):
        value = func.coalesce(column, '')
        if db.bind.dialect.name == 'sqlite':
            return func.unicode_casefold(value)
        return func.lower(func.translate(value, 'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ', 'абвгдеёжзийклмнопрстуфхцчшщъыьэюя'))
    name_key = func.replace(folded(Product.name), 'ё', 'е')
    article_key = folded(func.trim(Product.part_number))
    order = (name_key.desc(), Product.id) if sort == 'name-desc' else (case((article_key == '', 1), else_=0), article_key, name_key, Product.id) if sort == 'article' else (name_key, Product.id)
    items = [{**public(p), 'official_domain': domains.get(p.id, ''), 'identity_warning': identity_warning(p)}
             for p in db.scalars(query.order_by(*order).offset(offset).limit(limit))]
    total = db.scalar(count_query) or 0
    return {'items': items, 'total': total, 'limit': limit, 'offset': offset, 'has_more': offset + len(items) < total, 'knowledge': knowledge}


from .verified_instructions import attach_verified_instructions


class Fact(Payload):
    text: str = Field(min_length=2, max_length=2000)
    source: str = Field(min_length=2, max_length=1000)
    kind: str = Field(default='instruction', pattern='^(instruction|restriction|faq|feature|product_type)$')


class OfficialDomain(Payload):
    domain: str = Field(min_length=4, max_length=255)


def official_host(db, product):
    return str(setting(db, f'official_domain:{product.id}', '') or '').lower()


def official_source(db, product, source):
    parsed = urlsplit(source)
    host = (parsed.hostname or '').lower()
    allowed = official_host(db, product)
    return parsed.scheme == 'https' and bool(allowed) and (host == allowed or host.endswith('.' + allowed))


@app.post('/products/{pid}/official-domain')
def product_official_domain(pid: str, body: OfficialDomain, auth: OWNER, db: DB):
    store = db.get(StoreProfile, active_store(db, auth))
    product = db.get(Product, pid)
    if not product_owned(db,store,product):
        raise HTTPException(404, 'Товар не найден')
    raw = body.domain.strip().lower()
    parsed = urlsplit(raw if '://' in raw else 'https://' + raw)
    host = parsed.hostname or ''
    if parsed.scheme != 'https' or not host or host in ('localhost', '127.0.0.1') or '.' not in host or parsed.username or parsed.password or parsed.port or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        raise ValueError('Укажите только официальный домен производителя, например example.com')
    set_setting(db, f'official_domain:{pid}', host)
    db.commit()
    return {'domain': host}


@app.post('/products/{pid}/facts')
def product_fact(pid: str, body: Fact, auth: OWNER, db: DB):
    store_id = active_store(db, auth)
    store = db.get(StoreProfile, store_id)
    can_operate_store(auth, store)
    product = db.get(Product, pid)
    if not product_owned(db,store,product):
        raise HTTPException(404)
    if body.kind == 'product_type':
        from .fitment_review_template import persist_owner_type, SOURCE
        if body.source != SOURCE:
            raise ValueError('Требуется подтверждение типа владельцем.')
        product = db.scalar(select(Product).where(Product.id==pid).with_for_update().execution_options(populate_existing=True))
        persist_owner_type(db,product,store,body.text,auth['user_id'])
        db.commit()
        return public(product)
    if body.source != 'Карточка товара' and not official_source(db, product, body.source):
        raise ValueError('Источник должен быть карточкой товара или страницей на подтверждённом домене производителя')
    product.facts = product.facts + [{**body.model_dump(), 'verified_at': now(), 'verification_status': 'VERIFIED'}]
    db.commit()
    return public(product)


@app.post('/products/{pid}/research')
async def research_product(pid: str, auth: MARKET_OPERATOR, db: DB):
    store_id = active_store(db, auth)
    store = db.get(StoreProfile, store_id)
    can_operate_store(auth, store)
    product = db.get(Product, pid)
    if not product_owned(db,store,product):
        raise HTTPException(404, 'Товар не найден')
    saved = attach_verified_instructions(db, product)
    from .services import trusted_product_facts
    # Save the reviewed catalog even if an external search is slow or unavailable.
    db.commit()
    sources, warnings = [], []
    for kind, topic in (('instruction', 'инструкция применения'), ('feature', 'характеристики состав комплектация')):
        try:
            found = await asyncio.wait_for(web_research.search_instructions(product, db, topic), timeout=12)
            sources.extend({**item, 'kind': kind} for item in found)
        except (asyncio.TimeoutError, ValueError):
            warnings.append('Часть интернет-источников сейчас недоступна. Сохранённые сведения доступны.')
    unique_sources = {}
    for item in sources:
        unique_sources.setdefault(item['url'], item)
    sources = list(unique_sources.values())
    db.refresh(product)
    if sources:
        remember_web_instruction_sources(product, sources)
        db.commit()
    return {'product': public(product), 'found': len(sources), 'saved_instructions': saved,
            'verified_instructions': any(f.get('kind')=='instruction' for f in trusted_product_facts(db, product)),
            'message': warnings[0] if warnings else ''}


@app.post('/products/{pid}/facts/{fact_index}/verify')
def verify_product_fact(pid: str, fact_index: int, auth: OWNER, db: DB):
    store_id = active_store(db, auth)
    store = db.get(StoreProfile, store_id)
    product = db.get(Product, pid)
    if not product_owned(db,store,product):
        raise HTTPException(404, 'Товар не найден')
    facts = list(product.facts or [])
    if fact_index < 0 or fact_index >= len(facts):
        raise HTTPException(404, 'Источник не найден')
    fact = dict(facts[fact_index])
    if fact.get('verification_status') != 'WEB_UNVERIFIED' or not official_source(db, product, fact.get('source', '')):
        raise ValueError('Подтвердить можно только страницу на указанном официальном домене производителя')
    fact['verification_status'] = 'VERIFIED'
    fact['verified_at'] = now()
    fact['verified_by'] = auth['user_id']
    facts[fact_index] = fact
    product.facts = facts
    db.commit()
    return public(product)


@app.delete('/products/{pid}/facts/{fact_index}')
def product_fact_delete(pid: str, fact_index: int, auth: MARKET_OPERATOR, db: DB):
    store_id = active_store(db, auth)
    store = db.get(StoreProfile, store_id)
    can_operate_store(auth, store)
    product = db.scalar(select(Product).where(Product.id==pid).with_for_update().execution_options(populate_existing=True))
    if not product_owned(db,store,product):
        raise HTTPException(404, 'Товар не найден')
    facts = list(product.facts or [])
    if fact_index < 0 or fact_index >= len(facts):
        raise HTTPException(404, 'Факт не найден')
    removed = facts.pop(fact_index)
    from .fitment_review_template import revoke_owner_type
    revoke_owner_type(db,removed)
    product.facts = facts
    db.commit()
    return {'removed': removed, 'facts': facts}


@app.get('/analytics')
def stats(auth: AUTH, db: DB, days: int = 0, product_id: str = ''):
    store = active_store(db, auth)
    return cached_read(db, ('analytics', store, days, product_id), lambda: analytics(db, days, product_id, store))


@app.get('/dashboard/incoming')
def dashboard_incoming(auth: AUTH, db: DB, store_id: str, period: Literal['today', 'week', 'month'] = 'today',
                       mode: Literal['incoming', 'answered'] = 'incoming', include_summary: bool = False):
    from .incoming_volume import incoming_volume

    if not db.get(StoreProfile, store_id):
        raise HTTPException(404, 'Магазин не найден')
    if include_summary and store_id != active_store(db, auth):
        raise HTTPException(403, 'Сначала выберите магазин')
    return cached_read(db, ('dashboard-incoming', store_id, period, mode, include_summary),
        lambda: incoming_volume(db, store_id, period, mode=mode, include_summary=include_summary), seconds=20)


@app.get('/analytics/control')
def dashboard_control(auth: AUTH, db: DB, days: int = 0):
    from .store_control import store_control
    return store_control(db, active_store(db, auth), days)


@app.get('/dashboard/activity')
def dashboard_activity(auth: AUTH, db: DB, period: Literal['today', 'week', 'month'] = 'today',
                       mode: Literal['incoming', 'answered'] = 'incoming'):
    # The existing marketplace overview permits authenticated read-only access
    # to every store. No credentials, review bodies or operations are exposed.
    from .incoming_volume import incoming_volume

    return cached_read(db, ('dashboard-activity', period, mode),
        lambda: incoming_volume(db, None, period, mode=mode), seconds=20)


@app.get('/analytics/marketplaces')
def marketplace_stats(auth: AUTH, db: DB, days: int = 0):
    key = ('marketplaces', max(0, min(days, 365)), auth['role'],
           tuple(sorted(auth.get('store_ids') or [])), tuple(sorted(auth.get('permissions') or [])))
    return cached_read(db, key, lambda: _marketplace_stats(auth, db, days))


def _marketplace_stats(auth, db, days=0):
    days = max(0, min(days, 365))
    allowed = auth.get('store_ids') or []
    stores = list(db.scalars(select(StoreProfile).order_by(StoreProfile.created_at)))
    keys = ('reviews', 'reviews_unanswered', 'reviews_negative', 'reviews_answered', 'reviews_drafts',
            'questions', 'questions_unanswered', 'questions_answered', 'questions_drafts')
    totals = dict.fromkeys(keys, 0)
    rows = []
    is_question = Review.marketplace.like('%_question')
    for store in stores:
        filters = [Review.wb_account_id == store.id]
        if days:
            filters.append(Review.created_at >= (datetime.now(timezone.utc) - timedelta(days=days)).isoformat())
        counts = db.execute(select(
            func.sum(case((~is_question, 1), else_=0)),
            func.sum(case(((~is_question) & (Review.is_answered == False), 1), else_=0)),
            func.sum(case(((~is_question) & (Review.rating <= 3), 1), else_=0)),
            func.sum(case(((~is_question) & (Review.is_answered == True), 1), else_=0)),
            func.sum(case(((~is_question) & (Review.is_answered == False) & Draft.id.is_not(None), 1), else_=0)),
            func.sum(case((is_question, 1), else_=0)),
            func.sum(case((is_question & (Review.is_answered == False), 1), else_=0)),
            func.sum(case((is_question & (Review.is_answered == True), 1), else_=0)),
            func.sum(case((is_question & (Review.is_answered == False) & Draft.id.is_not(None), 1), else_=0)),
        ).select_from(Review).outerjoin(Draft, Draft.review_id == Review.id).where(*filters)).one()
        sync = {}
        for kind in ('products', 'reviews', 'questions'):
            latest = db.scalar(select(Job).where(Job.kind == kind, Job.result['account_id'].as_string() == store.id).order_by(Job.created_at.desc()).limit(1))
            sync[kind] = {'status': latest.status, 'started_at': latest.created_at, 'progress': latest.progress,
                          'processed': (latest.result or {}).get('processed', (latest.result or {}).get('checkpoint', {}).get('processed', 0)), 'message': (latest.result or {}).get('message', '')} if latest else None
        item = {'id': store.id, 'name': store.name, 'provider': store.provider, 'sync': sync,
                'accessible': True,
                'can_operate': (auth['role'] == 'owner' or '*' in allowed or store.id in allowed) and ('*' in auth.get('permissions', []) or store.provider + ':operate' in auth.get('permissions', [])),
                'connected': bool(db.get(Account, store.id)),
                **{key: int(value or 0) for key, value in zip(keys, counts)}}
        rows.append(item)
        for key in keys:
            totals[key] += item[key]
    trend = []
    if stores:
        since = (datetime.now(timezone.utc) - timedelta(days=13)).date()
        day = func.substr(Review.created_at, 1, 10).label('day')
        trend_rows = db.execute(select(
            day,
            func.sum(case((~is_question, 1), else_=0)),
            func.sum(case((is_question, 1), else_=0)),
            func.sum(case(((~is_question) & (Review.rating <= 3), 1), else_=0)),
        ).where(Review.wb_account_id.in_([store.id for store in stores]), Review.created_at >= since.isoformat())
          .group_by('day')).all()
        by_day = {day: (int(reviews or 0), int(questions or 0), int(negative or 0))
                  for day, reviews, questions, negative in trend_rows}
        trend = [{'date': (since + timedelta(days=offset)).isoformat(),
                  'reviews': by_day.get((since + timedelta(days=offset)).isoformat(), (0, 0, 0))[0],
                  'questions': by_day.get((since + timedelta(days=offset)).isoformat(), (0, 0, 0))[1],
                  'negative': by_day.get((since + timedelta(days=offset)).isoformat(), (0, 0, 0))[2]}
                 for offset in range(14)]
    return {'days': days, 'totals': totals, 'stores': rows, 'trend': trend}


@app.get('/work-queue')
def work_queue(auth: AUTH, db: DB, kind: str = '', store_id: str = '', limit: int = 50, offset: int = 0, view: str = 'all'):
    from .services import manual_review_condition
    if kind not in ('', 'reviews', 'questions'):
        raise HTTPException(422, 'Неизвестный тип обращения')
    ids = [s.id for s in db.scalars(select(StoreProfile)) if not store_id or s.id == store_id]
    if not ids:
        return {'items': [], 'total': 0, 'limit': limit, 'offset': offset}
    from .attention_queue import personal_condition, publication_schedule
    queue_schedule, _ = publication_schedule(db)
    conditions = [Review.wb_account_id.in_(ids), Review.is_answered == False]
    if kind:
        conditions.append(Review.marketplace.like('%_question') if kind == 'questions' else ~Review.marketplace.like('%_question'))
    if view not in ('all', 'recent', 'backlog', 'manual', 'attention', 'technical', 'pending', 'ready', 'missing'):
        raise HTTPException(422, 'Неизвестный вид очереди')
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    draft_exists = select(Draft.id).where(Draft.review_id == Review.id).correlate(Review).exists()
    if view == 'recent': conditions.append(Review.created_at >= cutoff)
    if view == 'backlog': conditions.append(Review.created_at < cutoff)
    if view == 'manual':
        from .services import manual_review_condition
        draft_attention = select(Draft.id).where(Draft.review_id == Review.id,
            manual_review_condition()).correlate(Review).exists()
        conditions.append((Review.manual == True) | (Review.risk != 'NORMAL') |
                          ((Review.status == 'manual_review') & ~draft_exists) |
                          ((~Review.marketplace.like('%_question')) & (Review.rating <= 3)) | draft_attention)
    if view == 'attention':
        conditions.append(personal_condition(queue_schedule))
    if view in ('technical', 'pending'):
        flag = Draft.quality_technical if view == 'technical' else Draft.quality_pending
        conditions.append(select(Draft.id).where(Draft.review_id == Review.id, flag == True).correlate(Review).exists())
    if view == 'missing': conditions.append(~draft_exists)
    if view == 'ready': conditions.extend([Review.manual == False, Review.status == 'draft_ready', select(Draft.id).where(Draft.review_id == Review.id, Draft.quality_passed == True).correlate(Review).exists()])
    limit, offset = min(100, max(1, limit)), max(0, offset)
    total = db.scalar(select(func.count()).select_from(Review)
        .outerjoin(Draft, Draft.review_id == Review.id).where(*conditions)) or 0
    rows = db.execute(select(Review, Product.name, StoreProfile.name, StoreProfile.provider, Draft.id, Draft.quality, personal_condition(queue_schedule)).join(Product, Product.id == Review.product_id).join(StoreProfile, StoreProfile.id == Review.wb_account_id).outerjoin(Draft, Draft.review_id == Review.id).where(*conditions).order_by(Review.manual.desc(), Review.created_at.desc(), Review.id).offset(offset).limit(limit)).all()
    from .attention_queue import automatic_publication
    return {'items': [{'auto_publication':automatic_publication(queue_schedule,provider,review.marketplace.endswith('_question'),review.rating),
                       'id': review.id, 'store_id': review.wb_account_id, 'store_name': name, 'provider': provider,
                       'kind': 'questions' if review.marketplace.endswith('_question') else 'reviews',
                       'product': product, 'text': review.text, 'rating': review.rating, 'created_at': review.created_at,
                       'manual': bool(requires_manual), 'status': review.status, 'has_draft': draft_id is not None,
                       'draft_id': draft_id,
                       'verification_state': ('technical' if (quality or {}).get('owner_rules', {}).get('technical_error') or (quality or {}).get('owner_rules', {}).get('status') == 'error' else 'pending' if (quality or {}).get('owner_rules', {}).get('status') == 'pending' or (quality or {}).get('owner_rules', {}).get('checked') is False else 'passed' if (quality or {}).get('passed') else 'attention'),
                       'verification_passed': bool((quality or {}).get('passed')),
                       'reasons': list(dict.fromkeys(([{'HIGH': 'Описан опасный симптом', 'CAUTION': 'Шум или скрип требуют внимания'}.get(review.risk, 'Отмечено для ручной проверки')] if review.manual else []) + list((quality or {}).get('issues') or ([] if not requires_manual else ['Нужно личное решение: проверьте содержание отзыва и сохранённый ответ.']))))[:5]}
                      for review, product, name, provider, draft_id, quality, requires_manual in rows],
            'total': total, 'limit': limit, 'offset': offset}


@app.get('/quality-report')
def reply_quality(auth: AUTH, db: DB, days: int = 30):
    store = active_store(db, auth)
    return cached_read(db, ('quality', store, days), lambda: quality_report(db, days, store))


class DraftInput(Payload):
    instruction: str = Field(default='', max_length=1000)


class SingleDraftJobInput(DraftInput):
    review_id: str = Field(min_length=1, max_length=200)


@app.post('/jobs/single-draft')
async def schedule_single_draft(body: SingleDraftJobInput, background: BackgroundTasks, auth: MARKET_OPERATOR, db: DB):
    if not setting(db, 'assistant_enabled', True):
        raise ValueError('Сначала включите ассистента')
    review = db.get(Review, body.review_id)
    if not review or review.wb_account_id != active_store(db, auth) or review.is_answered or review.status == 'publishing':
        raise HTTPException(404, 'Неотвеченный отзыв или вопрос не найден')
    store = db.get(StoreProfile, review.wb_account_id)
    if not store:
        raise HTTPException(404, 'Магазин не найден')
    can_operate_store(auth, store)
    kind = 'single_question_draft' if review.marketplace.endswith('_question') else 'single_draft'
    for existing in db.scalars(select(Job).where(Job.kind == kind, Job.status.in_(['queued', 'running']))):
        if body.review_id in (existing.result or {}).get('selected_ids', []):
            return public(existing)
    job = Job(id=str(uuid4()), kind=kind, priority=40, max_attempts=1,
              result={'account_id': store.id, 'selected_ids': [body.review_id], 'instruction': body.instruction, 'requested_by': auth['user_id'],
                      'message': 'Подготовка ответа поставлена в очередь'})
    db.add(job)
    db.commit()
    background.add_task(run_job_queue)
    return public(job)


@app.post('/reviews/{rid}/draft')
async def draft(rid: str, body: DraftInput, auth: MARKET_OPERATOR, db: DB):
    review = db.get(Review, rid)
    if not review or review.wb_account_id != active_store(db, auth): raise HTTPException(404, 'Отзыв не найден')
    store = db.get(StoreProfile, review.wb_account_id)
    if not store: raise HTTPException(404, 'Магазин не найден')
    can_operate_store(auth, store)
    result = await generate_draft(db, rid, body.instruction)
    item = db.get(Draft, result['id'])
    item.updated_by = auth['user_id']
    if not item.created_by: item.created_by = auth['user_id']
    db.commit()
    return public(item)


@app.post('/questions/{qid}/draft')
async def question_draft(qid: str, body: DraftInput, auth: MARKET_OPERATOR, db: DB):
    question = db.get(Review, qid)
    if not question or not question.marketplace.endswith('_question') or question.wb_account_id != active_store(db, auth):
        raise HTTPException(404, 'Вопрос не найден')
    can_operate_store(auth, db.get(StoreProfile, question.wb_account_id))
    result = await generate_draft(db, qid, body.instruction)
    item = db.get(Draft, result['id'])
    item.updated_by = auth['user_id']
    if not item.created_by:
        item.created_by = auth['user_id']
    db.commit()
    return public(item)


class ManualQuestionDraft(Payload):
    text: str = Field(min_length=2,max_length=5000)
    revision: int | None = Field(default=None,ge=1)


@app.post('/questions/{qid}/manual-draft')
def manual_question_draft(qid: str, body: ManualQuestionDraft, auth: OWNER, db: DB):
    store=active_store(db,auth)
    can_operate_store(auth,db.get(StoreProfile,store))
    from .manual_question_draft import save
    try:
        draft,job=save(db,qid,store,auth['user_id'],body.text,body.revision)
    except LookupError as error:raise HTTPException(404,str(error)) from None
    except RuntimeError as error:raise HTTPException(409,str(error)) from None
    return {'draft':draft,'verification_job':job}


@app.post('/questions/{qid}/publish')
def question_publish(qid: str, auth: MARKET_OPERATOR, db: DB):
    question = db.get(Review, qid)
    if not question or not question.marketplace.endswith('_question') or question.wb_account_id != active_store(db, auth):
        raise HTTPException(404, 'Вопрос не найден')
    can_operate_store(auth, db.get(StoreProfile, question.wb_account_id))
    return propose_publish(db, [qid])


class QuestionDraftBatch(Payload):
    question_ids: list[str] = Field(default_factory=list, max_length=100)


@app.post('/jobs/question-drafts')
async def schedule_question_drafts(body: QuestionDraftBatch, background: BackgroundTasks, auth: MARKET_OPERATOR, db: DB):
    if not setting(db, 'assistant_enabled', True):
        raise ValueError('Сначала включите ассистента')
    active = active_store(db, auth)
    store = db.get(StoreProfile, active)
    if not store: raise HTTPException(404, 'Магазин не найден')
    can_operate_store(auth, store)
    selected = list(dict.fromkeys(body.question_ids))
    if selected:
        valid = set(db.scalars(select(Review.id).where(Review.id.in_(selected), Review.wb_account_id == active, Review.marketplace.like('%_question'), Review.is_answered == False)))
        if valid != set(selected):
            raise ValueError('В выборке есть недоступные или уже отвеченные вопросы')
    existing = next((job for job in db.scalars(select(Job).where(Job.kind == 'question_drafts', Job.status.in_(['queued','running']))) if (job.result or {}).get('account_id') == active), None)
    if existing:
        return public(existing)
    job = Job(id=str(uuid4()), kind='question_drafts', priority=50, result={'account_id': active, 'selected_ids': selected, 'manual_batch': True, 'message': 'Подготовка ответов на вопросы поставлена в очередь'})
    db.add(job); db.commit(); background.add_task(run_job_queue)
    return public(job)


@app.get('/jobs/question-drafts/preview')
def preview_question_drafts(auth: AUTH, db: DB):
    active = active_store(db, auth)
    total = db.scalar(select(func.count()).select_from(Review).outerjoin(Draft, Draft.review_id == Review.id).where(Review.wb_account_id == active, Review.marketplace.like('%_question'), Review.is_answered == False, Review.status != 'publishing', Draft.id.is_(None))) or 0
    return {'total': total, 'estimated_minutes': max(1, round(total * 25 / 60)) if total else 0}


class ReviewComplaintInput(Payload):
    reason: Literal['competitor', 'unrelated', 'spam', 'profanity', 'political', 'abuse', 'other']
    evidence: str = Field(default='', max_length=1500)


class ReviewComplaintDraft(ReviewComplaintInput):
    text: str = Field(max_length=1000)
    revision: int = Field(default=0, ge=0)
    submitted: bool | None = None
    status: Literal['draft', 'pending', 'approved', 'rejected'] | None = None


def complaint_review(db, auth, review_id, *, lock=False):
    from .review_context import buyer_message
    query = select(Review).where(Review.id == review_id, Review.wb_account_id == active_store(db, auth),
                                Review.marketplace == 'wb', Review.rating.between(1, 3))
    review = db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
    if not review or not buyer_message(review).strip():
        raise HTTPException(404, 'Текстовый отзыв Wildberries не найден')
    can_operate_store(auth, db.get(StoreProfile, review.wb_account_id))
    return review


@app.get('/reviews/{review_id}/complaint')
def get_review_complaint(review_id: str, auth: MARKET_OPERATOR, db: DB):
    from .review_complaints import REASONS, draft_key, complaint_status
    from .complaint_observations import is_reported
    from .review_context import buyer_message
    from .complaint_automation import stale
    review = complaint_review(db, auth, review_id)
    product = db.get(Product, review.product_id)
    draft = setting(db, draft_key(review), None)
    if stale(review, draft):
        draft = {**draft, 'auto_stale': True}
    return {
        'reasons': REASONS, 'draft': draft, 'wb_reported': is_reported(db, review),
        'can_mark_hidden': bool(auth['role'] == 'owner' and draft and
                                complaint_status(draft) in ('draft', 'pending', 'wb_reported')),
        'review': {
            'id': review.id, 'external_id': review.wb_review_id,
            'product_id': review.product_id, 'product': product.name if product else '',
            'image_url': product.image_url if product else '',
            'rating': review.rating, 'date': review.created_at,
            'text': mask_vin(buyer_message(review)),
            'seller_answer': mask_vin(review.existing_answer or ''),
        },
    }


class ComplaintAutomationInput(Payload):
    enabled: bool
    semantic_enabled: bool | None = None
    # The settings screen controls every WB store independently of the
    # currently selected marketplace. Keep older single-store clients valid.
    store_id: str | None = Field(default=None, min_length=1, max_length=200)


@app.get('/review-complaints/automation')
def complaint_automation_status(auth: MARKET_OPERATOR, db: DB):
    from .complaint_automation import status
    store = db.get(StoreProfile, active_store(db, auth))
    can_operate_store(auth, store)
    return status(db, store, can_configure=auth['role'] == 'owner')


@app.patch('/review-complaints/automation')
def complaint_automation_set(body: ComplaintAutomationInput, auth: OWNER, db: DB):
    from .complaint_automation import config_key, state_key, status
    store = db.get(StoreProfile, body.store_id or active_store(db, auth))
    can_operate_store(auth, store)
    if store.provider != 'wb':
        raise HTTPException(400, 'Автоподготовка жалоб доступна для Wildberries')
    db.scalar(select(Setting).where(Setting.key == 'automation_schedule').with_for_update())
    from .complaint_automation import KIND, desired, enqueue
    schedule = setting(db, 'automation_schedule', {}) or {}
    was_enabled = desired(db, store.id, schedule)
    config = dict(setting(db, config_key(store.id), {}) or {})
    config['enabled'] = body.enabled
    if body.semantic_enabled is not None:
        config['semantic_enabled'] = body.semantic_enabled
    set_setting(db, config_key(store.id), config)
    db.flush()
    if body.enabled and not was_enabled:
        state = setting(db, state_key(store.id), {}) or {}
        set_setting(db, state_key(store.id), {**state, 'next_due': 0})
        db.flush()
        # The existing scheduler lock serializes this with other enqueues.
        # Start only a local scan, never a marketplace write or reply task.
        enqueue(db, store, schedule, time.time())
    elif not body.enabled:
        for job in db.scalars(select(Job).where(
            Job.kind == KIND, Job.status == 'queued',
            Job.result['account_id'].as_string() == store.id)):
            job.status, job.cancel_requested = 'cancelled', True
            job.result = {**(job.result or {}), 'message': 'Автоподготовка жалоб на паузе'}
    db.commit()
    return status(db, store, can_configure=True)


@app.get('/review-complaints')
def list_review_complaints(auth: MARKET_OPERATOR, db: DB,
                           status: Literal['all', 'draft', 'pending', 'resolved', 'approved', 'rejected', 'wb_reported', 'owner_hidden'] = 'all',
                           offset: Annotated[int, Query(ge=0)] = 0,
                           limit: Annotated[int, Query(ge=1, le=50)] = 20,
                           article: Annotated[str, Query(max_length=80)] = '',
                           reason: Literal['competitor', 'unrelated', 'spam', 'profanity', 'political', 'abuse', 'other'] | None = None,
                           rating: Annotated[int | None, Query(ge=1, le=5)] = None):
    from .review_complaints import REASONS, complaint_status
    from .complaint_automation import status as automation_status, stale
    store = db.get(StoreProfile, active_store(db, auth))
    can_operate_store(auth, store)
    if store.provider != 'wb':
        return {'items': [], 'has_more': False, 'reasons': REASONS}
    complaint_state = func.coalesce(Setting.value['status'].as_string(), case(
        (Setting.value['submitted'].as_boolean().is_(True), 'pending'), else_='draft'))
    query = select(Setting.value, Product.name, Product.image_url, Review).select_from(Setting).join(
        Review, Setting.key == ('review-complaint:' + Review.id)
    ).join(Product, Product.id == Review.product_id).where(
        Setting.key.startswith('review-complaint:'), Review.wb_account_id == store.id, Review.marketplace == 'wb')
    if status == 'resolved':
        query = query.where(complaint_state.in_(('approved', 'rejected', 'owner_hidden')))
    elif status == 'pending':
        query = query.where(complaint_state.in_(('pending', 'wb_reported')))
    elif status != 'all':
        query = query.where(complaint_state == status)
    if article.strip():
        query = query.where(Review.product_id.contains(article.strip(), autoescape=True))
    if reason is not None:
        query = query.where(Setting.value['reason'].as_string() == reason)
    if rating is not None:
        query = query.where(Review.rating == rating)
    rows = db.execute(query.order_by(Setting.value['updated_at'].as_string().desc().nulls_last(), Review.id)
                      .offset(offset).limit(limit + 1)).all()
    from .complaint_automation import moderation_summary
    automation = automation_status(db, store, can_configure=auth['role'] == 'owner')
    automation['moderation'] = moderation_summary(db, store.id)
    return {'has_more': len(rows) > limit, 'reasons': REASONS,
            'automation': automation, 'items': [
        {'id': review.id, 'product_id': review.product_id, 'product': name,
         'image_url': image_url, 'rating': review.rating, 'date': review.created_at,
         'reason': REASONS.get(value.get('reason'), 'Другое'), 'text': value.get('text') or '',
         'status': complaint_status(value), 'updated_at': value.get('updated_at'),
         'source': value.get('source', 'manual'), 'verification': value.get('verification'),
         'auto_stale': stale(review, value)}
        for value, name, image_url, review in rows[:limit]
    ]}


@app.post('/reviews/{review_id}/complaint/suggest')
async def suggest_review_complaint(review_id: str, body: ReviewComplaintInput, auth: MARKET_OPERATOR, db: DB):
    from .review_complaints import suggest, complaint_status, draft_key
    from .complaint_observations import is_reported
    from .complaint_automation import proof
    review = complaint_review(db, auth, review_id)
    def reject_closed(current):
        existing = setting(db, draft_key(current), {}) or {}
        if is_reported(db, current) or complaint_status(existing) in ('wb_reported', 'owner_hidden'):
            raise HTTPException(409, 'Жалоба уже подана в WB или отзыв скрыт. Новый черновик не нужен.')
    reject_closed(review)
    input_proof = proof(review)
    if not setting(db, 'assistant_enabled', True):
        raise HTTPException(409, 'Ассистент выключен. Черновик можно заполнить вручную.')
    product = db.get(Product, review.product_id)
    try:
        suggestion = await suggest(review, product, body.reason, body.evidence)
    except (ValueError, TimeoutError, KeyError, TypeError, AttributeError):
        raise HTTPException(503, 'Ollama не подготовила черновик. Попробуйте ещё раз или заполните текст вручную.') from None
    # The model runs without a row lock. Re-open a fresh transaction before
    # returning suggestions so an intervening WB observation/owner mark wins.
    db.rollback()
    latest = complaint_review(db, auth, review_id, lock=True)
    reject_closed(latest)
    if proof(latest) != input_proof:
        raise HTTPException(409, 'Отзыв изменился. Откройте форму заново.')
    return suggestion


class ComplaintHiddenInput(Payload):
    revision: int = Field(ge=0)


@app.post('/reviews/{review_id}/complaint/hidden')
def hide_review_complaint_locally(review_id: str, body: ComplaintHiddenInput, auth: OWNER, db: DB):
    from .review_complaints import complaint_status, draft_key
    review = complaint_review(db, auth, review_id, lock=True)
    key = draft_key(review)
    previous = setting(db, key, None)
    if not previous:
        raise HTTPException(404, 'Сохранённая жалоба не найдена')
    if body.revision != previous.get('revision', 0):
        raise HTTPException(409, 'Жалоба изменилась в другой вкладке. Откройте форму заново.')
    previous_status = complaint_status(previous)
    if previous_status == 'owner_hidden':
        return previous
    if previous_status not in ('draft', 'pending', 'wb_reported'):
        raise HTTPException(409, 'Решение по жалобе уже отмечено.')
    draft = {**previous, 'status': 'owner_hidden', 'status_source': 'owner_observed_hidden',
             'previous_status': previous_status, 'revision': body.revision + 1, 'updated_at': now()}
    set_setting(db, key, draft)
    db.commit()
    return draft


@app.put('/reviews/{review_id}/complaint')
def save_review_complaint(review_id: str, body: ReviewComplaintDraft, auth: MARKET_OPERATOR, db: DB):
    from .review_complaints import clean_text, complaint_status, draft_key
    from .complaint_observations import is_reported
    review = complaint_review(db, auth, review_id, lock=True)
    key = draft_key(review)
    previous = setting(db, key, {}) or {}
    revision = previous.get('revision', 0)
    if body.revision != revision:
        raise HTTPException(409, 'Жалоба изменилась в другой вкладке. Скопируйте свои правки и откройте форму заново.')
    text = clean_text(body.text)
    status = body.status
    previous_status = complaint_status(previous)
    if previous_status == 'owner_hidden':
        raise HTTPException(409, 'Владелец уже отметил, что отзыв скрыт.')
    if is_reported(db, review) or previous_status == 'wb_reported':
        # A provider report marker is not a moderation outcome or proof that
        # our local draft was ever submitted. Only record a manually observed
        # decision on an existing case without changing the prior evidence.
        if (previous_status not in ('pending', 'wb_reported', 'approved', 'rejected')
                or status not in ('approved', 'rejected')
                or any(previous.get(k, '') != v for k, v in
                       [('reason', body.reason), ('text', text), ('evidence', clean_text(body.evidence))])):
            raise HTTPException(409, 'Жалоба уже подана в WB. Можно только отметить решение из кабинета.')
        if previous_status in ('approved', 'rejected') and status != previous_status:
            raise HTTPException(409, 'Решение по жалобе уже отмечено.')
        draft = {**previous, 'status': status, 'revision': revision + 1, 'updated_at': now(),
                 'status_source': ('manual_wb_reported' if previous_status == 'wb_reported'
                                   else previous.get('status_source', 'manual'))}
        set_setting(db, key, draft)
        db.commit()
        return draft
    if status is None:
        status = complaint_status(previous)
        if body.submitted is not None and body.submitted != (status != 'draft'):
            status = 'pending' if body.submitted else 'draft'
    if status == 'draft' and len(text) < 50:
        raise HTTPException(422, 'Описание жалобы должно содержать от 50 до 1000 символов.')
    draft = {'reason': body.reason, 'evidence': clean_text(body.evidence), 'text': text, 'revision': revision + 1,
             'status': status, 'submitted': status != 'draft', 'updated_at': now()}
    # A status-only edit does not erase the agent's provenance. Any edited
    # ground or evidence becomes manual and must not train the agent.
    unchanged = all(draft.get(field) == previous.get(field) for field in ('reason', 'evidence', 'text'))
    if unchanged and previous.get('source') == 'automatic':
        draft.update({field: previous[field] for field in (
            'source', 'review_proof', 'policy_version', 'policy_url',
            'verification', 'verification_models') if field in previous})
    if status != 'draft':
        draft['status_source'] = 'manual'
    set_setting(db, key, draft)
    db.commit()
    return draft


class DraftEdit(Payload):
    text: str = Field(min_length=2, max_length=5000)
    revision: int


@app.patch('/drafts/{did}')
def draft_edit(did: str, body: DraftEdit, auth: MARKET_OPERATOR, db: DB):
    existing = db.get(Draft, did)
    review = db.get(Review, existing.review_id) if existing else None
    if not review or review.wb_account_id != active_store(db, auth):
        raise HTTPException(404, 'Черновик не найден')
    store = db.get(StoreProfile, review.wb_account_id)
    can_operate_store(auth, store)
    if existing.revision != body.revision:
        raise HTTPException(409, 'Черновик изменён другим пользователем. Сверьте версии перед сохранением')
    result = edit_draft(db, did, body.text, body.revision, auth['user_id'])
    return draft_public(db, db.get(Draft, did))


class DraftFeedback(Payload):
    rating: str = Field(pattern='^(positive|negative)$')
    reasons: list[str] = Field(default_factory=list, max_length=5)


@app.post('/drafts/{did}/recheck-rules')
def retry_draft_rules(did: str, background: BackgroundTasks, auth: MARKET_OPERATOR, db: DB, store_id: str = ''):
    existing = db.scalar(select(Draft).where(Draft.id == did).with_for_update())
    review = db.get(Review, existing.review_id) if existing else None
    scope = store_id if store_id and auth['role'] == 'owner' else active_store(db, auth)
    if not review or review.wb_account_id != scope:
        raise HTTPException(404, 'Черновик не найден')
    can_operate_store(auth, db.get(StoreProfile, review.wb_account_id))
    if review.is_answered or review.status == 'publishing':
        raise HTTPException(409, 'Ответ уже отправляется или опубликован')
    from .rule_retry import enqueue
    job = enqueue(db, existing, review, auth['user_id'], manual=True)
    db.commit()
    background.add_task(run_job_queue)
    return public(job)


@app.post('/drafts/{did}/feedback')
def draft_feedback(did: str, body: DraftFeedback, auth: MARKET_OPERATOR, db: DB):
    draft = db.get(Draft, did)
    review = db.get(Review, draft.review_id) if draft else None
    if not draft or not review or review.wb_account_id != active_store(db, auth):
        raise HTTPException(404, 'Черновик не найден')
    store = db.get(StoreProfile, review.wb_account_id)
    can_operate_store(auth, store)
    reasons = [reason.strip()[:100] for reason in body.reasons if reason.strip()][:5]
    quality = dict(draft.quality or {})
    quality['owner_feedback'] = {'rating': body.rating, 'reasons': reasons, 'at': now()}
    draft.quality = quality
    key = 'reply_feedback:' + review.wb_account_id
    summary = setting(db, key, {'positive': 0, 'negative': 0, 'reasons': {}})
    summary[body.rating] = int(summary.get(body.rating, 0)) + 1
    for reason in reasons:
        summary.setdefault('reasons', {})[reason] = int(summary['reasons'].get(reason, 0)) + 1
    set_setting(db, key, summary)
    db.commit()
    return {'ok': True, 'feedback': quality['owner_feedback']}


class PublishInput(Payload):
    review_ids: list[str] = Field(min_length=1, max_length=100)


class BulkPublishInput(Payload):
    store_id: str = Field(min_length=1, max_length=200)
    include_excluded: bool = False
    excluded_ack: bool = False
    rating_scope: Literal['all', 'positive'] = 'all'


def wb_bulk_store(db, auth, store_id):
    if active_store(db, auth) != store_id:
        raise HTTPException(409, 'Выбранный магазин изменился. Откройте отправку заново')
    store = db.get(StoreProfile, store_id)
    can_operate_store(auth, store)
    if store.provider not in ('wb', 'ozon', 'yandex'):
        raise HTTPException(400, 'Эта отправка недоступна для выбранного магазина')
    return store


def wb_bulk_parent(db, auth, store_id, aid):
    from .bulk_publication import parent_for
    wb_bulk_store(db, auth, store_id)
    parent = parent_for(db, aid, store_id)
    if not parent:
        raise HTTPException(404, 'Пакет отправки не найден')
    return parent


@app.get('/publications/wb/all')
@app.get('/publications/reviews/all')
def wb_bulk_status(store_id: str, auth: MARKET_OPERATOR, db: DB, rating_scope: Literal['all', 'positive'] = 'all'):
    from .bulk_publication import PARENT_KIND, view, scope_condition
    wb_bulk_store(db, auth, store_id)
    parent = db.scalar(select(Action).where(Action.kind == PARENT_KIND,
        Action.payload['account_id'].as_string() == store_id,
        scope_condition(rating_scope)).order_by(Action.created_at.desc()).limit(1))
    return view(db, parent) if parent else None


@app.post('/publications/wb/all')
@app.post('/publications/reviews/all')
def wb_bulk_prepare(body: BulkPublishInput, auth: MARKET_OPERATOR, db: DB):
    from .bulk_publication import start, view
    wb_bulk_store(db, auth, body.store_id)
    return view(db, start(db, body.store_id, auth['user_id'], body.include_excluded, body.rating_scope))


@app.get('/publications/wb/all/{aid}/items')
@app.get('/publications/reviews/all/{aid}/items')
def wb_bulk_preview(aid: str, store_id: str, auth: MARKET_OPERATOR, db: DB, offset: int = 0):
    from .bulk_publication import preview
    if offset < 0:
        raise HTTPException(422, 'Неверная страница')
    return preview(db, wb_bulk_parent(db, auth, store_id, aid), offset)


@app.post('/publications/reviews/all/launch')
def reviews_bulk_launch(body: BulkPublishInput, auth: MARKET_OPERATOR, db: DB):
    from .bulk_publication import launch, view
    wb_bulk_store(db, auth, body.store_id)
    return view(db, launch(db, body.store_id, auth['user_id'], body.rating_scope))


@app.post('/publications/wb/all/{aid}/confirm')
@app.post('/publications/reviews/all/{aid}/confirm')
def wb_bulk_confirm(aid: str, body: BulkPublishInput, auth: MARKET_OPERATOR, db: DB):
    from .bulk_publication import confirm, view
    parent = wb_bulk_parent(db, auth, body.store_id, aid)
    return view(db, confirm(db, parent, auth['user_id'], REAL_PUBLISH, body.excluded_ack))


@app.post('/publications/wb/all/{aid}/exclusions/audit')
def wb_bulk_exclusions_audit(aid: str, body: BulkPublishInput, auth: MARKET_OPERATOR, db: DB):
    from .bulk_exclusions import start_audit, summary
    parent = wb_bulk_parent(db, auth, body.store_id, aid)
    start_audit(db, parent, auth['user_id'])
    return summary(db, parent)


@app.get('/publications/wb/all/{aid}/exclusions')
def wb_bulk_exclusions(aid: str, store_id: str, auth: MARKET_OPERATOR, db: DB,
                       reason: str = '', q: str = '', sort: str = 'newest', offset: int = 0):
    from .bulk_exclusions import page, summary
    if offset < 0 or len(q) > 300:
        raise HTTPException(422, 'Недопустимый фильтр')
    parent = wb_bulk_parent(db, auth, store_id, aid)
    return {**page(db, parent, reason, q, sort, offset), **summary(db, parent)}


@app.get('/publications/wb/all/{aid}/exclusions/summary')
def wb_bulk_exclusions_summary(aid: str, store_id: str, auth: MARKET_OPERATOR, db: DB):
    from .bulk_exclusions import summary
    return summary(db, wb_bulk_parent(db, auth, store_id, aid))


class RecoveryInput(BulkPublishInput):
    retry_errors: bool = False


@app.post('/publications/wb/all/{aid}/exclusions/recovery')
def wb_bulk_recovery(aid: str, body: RecoveryInput, auth: MARKET_OPERATOR, db: DB):
    from .bulk_recovery import start
    return start(db, wb_bulk_parent(db, auth, body.store_id, aid), auth['user_id'], body.retry_errors)


@app.post('/publications/wb/all/{aid}/exclusions/recovery/stop')
def wb_bulk_recovery_stop(aid: str, body: BulkPublishInput, auth: MARKET_OPERATOR, db: DB):
    from .bulk_recovery import stop
    return stop(db, wb_bulk_parent(db, auth, body.store_id, aid))


@app.post('/publications/wb/all/{aid}/cancel')
@app.post('/publications/reviews/all/{aid}/cancel')
def wb_bulk_cancel(aid: str, body: BulkPublishInput, auth: MARKET_OPERATOR, db: DB):
    from .bulk_publication import cancel, view
    parent = wb_bulk_parent(db, auth, body.store_id, aid)
    cancel(db, parent)
    return view(db, parent)


@app.post('/actions/publish')
def publish_proposal(body: PublishInput, auth: MARKET_OPERATOR, db: DB):
    active = active_store(db, auth)
    store = db.get(StoreProfile, active)
    can_operate_store(auth, store)
    if any(not (review := db.get(Review, rid)) or review.wb_account_id != active for rid in body.review_ids):
        raise HTTPException(404, 'В выборке есть отзыв другого магазина')
    return propose_publish(db, body.review_ids)


@app.get('/actions')
def actions(auth: AUTH, db: DB):
    active_statuses = ['pending', 'executing', 'needs_review']
    rows = list(db.scalars(select(Action).where(Action.status.in_(active_statuses),
        Action.kind.in_(('publish', 'memory')), Action.payload['bulk_parent'].as_string().is_(None)
        ).order_by(Action.created_at.desc()).limit(100)))
    if auth['role'] == 'owner':
        return [public(a) for a in rows]
    active = active_store(db, auth)
    return [public(a) for a in rows if a.kind == 'publish' and all((review := db.get(Review, item.get('review_id'))) and review.wb_account_id == active for item in (a.payload or {}).get('items', []))]


@app.post('/publications/reconcile')
def reconcile_publications(background: BackgroundTasks, auth: WB_OPERATOR, db: DB):
    from .publication_reconciliation import PENDING, schedule_reconciliation
    active = active_store(db, auth)
    store = db.get(StoreProfile, active)
    can_operate_store(auth, store)
    if not store or store.provider != 'wb':
        raise HTTPException(409, 'Выберите магазин Wildberries')
    wb_token(db, active)
    pending = select(Publication, Review).join(Review, Review.id == Publication.review_id).where(
        Publication.status.in_(PENDING), Review.wb_account_id == active, Review.marketplace == 'wb')
    remaining = db.scalar(select(func.count()).select_from(pending.subquery())) or 0
    row = db.execute(pending.limit(1)).first()
    if row:
        schedule_reconciliation(db, *row, delay=0, resume=True)
        db.commit()
        background.add_task(run_job_queue)
    return {'queued': remaining}


@app.delete('/actions/{aid}')
def remove_action(aid: str, auth: OWNER, db: DB):
    action = db.get(Action, aid)
    if not action:
        raise HTTPException(404, 'Запись действия не найдена')
    if action.kind != 'memory' or action.status in ('pending', 'executing'):
        raise ValueError('Можно удалить только завершённую или отменённую запись о правиле')
    db.delete(action)
    db.commit()
    return {'ok': True, 'id': aid}


class Confirm(Payload):
    manual_ack: bool = False


action_lock = asyncio.Lock()


@app.post('/actions/{aid}/confirm')
async def confirmation(aid: str, body: Confirm, request: Request, auth: AUTH, db: DB):
    action = db.get(Action, aid)
    if action and action.kind not in ('publish', 'memory'):
        raise HTTPException(400, 'Используйте отдельное подтверждение пакета Wildberries')
    if action and action.kind == 'publish':
        marketplace_operator(auth)
        active = active_store(db, auth)
        store = db.get(StoreProfile, active)
        can_operate_store(auth, store)
        if any(not (review := db.get(Review, item['review_id'])) or review.wb_account_id != active for item in action.payload['items']):
            raise HTTPException(404, 'Действие другого магазина')
    elif action and action.kind == 'memory':
        owner(auth)
    async with action_lock:
        result = await confirm_action(db, aid, body.manual_ack, auth['user_id'])
        if action and action.kind == 'memory' and result.get('status') == 'completed':
            request.state.activity_details = rule_details(action.payload,'rule_added')
        return result


@app.post('/actions/{aid}/cancel')
def cancel(aid: str, request: Request, auth: AUTH, db: DB):
    action = db.get(Action, aid)
    if action and action.kind not in ('publish', 'memory'):
        raise HTTPException(400, 'Используйте остановку пакета Wildberries')
    if not action or action.status != 'pending':
        raise ValueError('Действие уже обработано')
    if action.kind == 'publish':
        marketplace_operator(auth)
        active = active_store(db, auth)
        store = db.get(StoreProfile, active)
        can_operate_store(auth, store)
        if any(not (review := db.get(Review, item['review_id'])) or review.wb_account_id != active for item in action.payload['items']):
            raise HTTPException(404, 'Действие другого магазина')
    else:
        owner(auth)
    action.status = 'cancelled'
    if action.kind == 'publish':
        for item in action.payload['items']:
            review = db.get(Review, item['review_id'])
            if review.status == 'pending_confirmation':
                review.status = 'manual_review' if review.manual else 'draft_ready'
    db.commit()
    if action.kind == 'memory':
        request.state.activity_details = rule_details(action.payload,'rule_rejected')
    return {'ok': True}


class MemoryInput(Payload):
    text: str = Field(min_length=2, max_length=2000)
    kind: Literal['GLOBAL_RULE', 'REVIEW_RULE', 'QUESTION_RULE'] = 'REVIEW_RULE'
    scope: str = 'global'


class CreateMemoryInput(MemoryInput):
    kind: Literal['REVIEW_RULE', 'QUESTION_RULE']
    operation_id: str = Field(min_length=16, max_length=100, pattern=r'^[a-zA-Z0-9-]+$')


@app.post('/memory')
def create_memory(body: CreateMemoryInput, request: Request, auth: OWNER, db: DB):
    from .rule_duplicates import rule_write
    with rule_write(db):
        value, scope = body.text.strip(), body.scope.strip()
        if len(value) < 2 or not re.fullmatch(r'global|(?:brand|product|category):\S[^\r\n]*', scope):
            raise HTTPException(422, 'Введите текст правила и область применения')
        from .rule_duplicates import require_unique
        mid = str(uuid5(NAMESPACE_URL, 'memory:' + auth['user_id'] + ':' + body.operation_id))
        item = db.get(Memory, mid)
        if item and (item.text, item.kind, item.scope) != (value, body.kind, scope):
            raise HTTPException(409, 'Этот запрос уже использован для другого правила')
        if not item:
            item = Memory(id=mid, text=value, kind=body.kind, scope=scope, enabled=True)
            require_unique(db, item)
            db.add(item)
            actor = db.get(User, auth['user_id'])
            set_setting(db, 'memory-meta:' + mid, {'created_at': now(),
                        'created_by_name': actor.display_name if actor else auth.get('username', '')})
            try:
                from .rule_change_recheck import rule_changed, snapshot
                rule_changed(db, None, snapshot(item), auth['user_id'])
                db.commit()
            except IntegrityError:
                db.rollback()
                item = db.get(Memory, mid)
                if not item or (item.text, item.kind, item.scope) != (value, body.kind, scope):
                    raise HTTPException(409, 'Правило изменилось; обновите страницу') from None
        request.state.activity_details = rule_details(public(item), 'rule_added')
        return {**public(item), **setting(db, 'memory-meta:' + mid, {})}


@app.post('/memory/propose')
def memory_propose(body: MemoryInput, request: Request, auth: AUTH, db: DB):
    from .rule_duplicates import rule_write
    with rule_write(db):
        from .rule_duplicates import require_unique, identity
        candidate = Memory(**body.model_dump())
        require_unique(db, candidate)
        for pending in db.scalars(select(Action).where(Action.kind == 'memory', Action.status == 'pending')):
            if identity(Memory(**pending.payload)) == identity(candidate):
                return public(pending)
        action = Action(id=str(uuid4()), kind='memory', payload=body.model_dump())
        db.add(action)
        db.commit()
        request.state.activity_details = rule_details(action.payload,'rule_proposed')
        return public(action)


@app.patch('/actions/{aid}/memory')
def memory_scope(aid: str, body: MemoryInput, request: Request, auth: OWNER, db: DB):
    from .rule_duplicates import rule_write
    with rule_write(db):
        from .rule_duplicates import require_unique
        action = db.get(Action, aid)
        if not action or action.status != 'pending' or action.kind != 'memory':
            raise ValueError('Нет ожидающего предложения памяти')
        require_unique(db, Memory(**body.model_dump()))
        action.payload = body.model_dump()
        db.commit()
        request.state.activity_details = rule_details(action.payload,'rule_updated')
        return public(action)


@app.get('/memory')
def memories(auth: AUTH, db: DB):
    from .memory_listing import list_rules
    return list_rules(db)


class MemoryEnabled(Payload):
    enabled: bool


class MemoryKind(Payload):
    kind: Literal['REVIEW_RULE', 'QUESTION_RULE']


@app.patch('/memory/{mid}/kind')
def memory_kind(mid: str, body: MemoryKind, request: Request, auth: OWNER, db: DB):
    from .rule_duplicates import rule_write
    with rule_write(db):
        from .rule_duplicates import require_unique
        item = db.get(Memory, mid)
        if not item:
            raise HTTPException(404, 'Правило не найдено')
        from .rule_change_recheck import rule_changed, snapshot
        before = snapshot(item)
        require_unique(db, Memory(text=item.text, scope=item.scope, kind=body.kind), exclude=mid)
        item.kind = body.kind
        meta = setting(db, 'memory-meta:' + mid, {})
        actor = db.get(User, auth['user_id'])
        set_setting(db, 'memory-meta:' + mid, {**meta, 'updated_at': now(),
                    'updated_by_name': actor.display_name if actor else auth.get('username', '')})
        rule_changed(db, before, snapshot(item), auth['user_id'])
        db.commit()
        request.state.activity_details = rule_details(public(item), 'rule_updated')
        return {**public(item), **setting(db, 'memory-meta:' + mid, {})}


@app.patch('/memory/{mid}/enabled')
def memory_enabled(mid: str, body: MemoryEnabled, request: Request, auth: OWNER, db: DB):
    from .rule_duplicates import rule_write
    with rule_write(db):
        from .rule_duplicates import require_unique
        item=db.get(Memory,mid)
        if not item:raise HTTPException(404,'Правило не найдено')
        from .rule_change_recheck import rule_changed, snapshot
        before = snapshot(item)
        if body.enabled:
            require_unique(db, item, exclude=mid)
        item.enabled=body.enabled
        meta=setting(db,'memory-meta:'+mid,{})
        actor=db.get(User,auth['user_id'])
        set_setting(db,'memory-meta:'+mid,{**meta,'updated_at':now(),'updated_by_name':actor.display_name if actor else auth.get('username','')})
        rule_changed(db, before, snapshot(item), auth['user_id'])
        db.commit()
        request.state.activity_details={**rule_details(public(item),'rule_updated'),'event':'rule_enabled' if item.enabled else 'rule_disabled'}
        return {**public(item),**setting(db,'memory-meta:'+mid,{})}


class RulePreviewInput(Payload):
    text: str = Field(min_length=2,max_length=2000)
    example: str = Field(min_length=1,max_length=5000)
    rating: int = Field(ge=1,le=5,default=3)
    product_id: str = ''
    kind: Literal['REVIEW_RULE', 'QUESTION_RULE'] = 'REVIEW_RULE'


@app.post('/memory/preview')
async def memory_preview(body: RulePreviewInput, auth: AUTH, db: DB):
    from .owner_reply_rules import matching_owner_rules, owner_business_facts
    from .owner_reply_policy import enforce_owner_rules, attach_rule_quality
    from .safety import rule_reply,safe_fallback_reply,validate_reply,classify
    from .reply_policy import customer_reply_policy
    from .services import trusted_product_facts,assess_reply
    product=db.get(Product,body.product_id) if body.product_id else Product(id='preview',name='Товар',brand='',category='',facts=[])
    if not product:raise HTTPException(404,'Товар не найден')
    if body.product_id and not product_owned(db,db.get(StoreProfile,active_store(db,auth)),product):raise HTTPException(404,'Товар не найден в выбранном магазине')
    facts=trusted_product_facts(db,product) if body.product_id else []
    for_questions = body.kind == 'QUESTION_RULE'
    rules = list(dict.fromkeys([*matching_owner_rules(db, product, for_questions=for_questions), body.text]))
    facts += owner_business_facts(product, rules)
    if for_questions:
        from .rule_preview import preview_question
        return await preview_question(db, product, body.example, rules, facts, active_store(db, auth))
    review=Review(id='preview',product_id=product.id,rating=body.rating,text=body.example,risk=classify(body.example,product.name+' '+product.category)['risk'])
    from .rule_execution import select_rules, positive_template
    context_rules = select_rules(rules, review, product)[0]
    local_positive = positive_template(review, rules, product=product)
    reply=local_positive or rule_reply(review,product,facts=facts)
    note='Предварительный ответ. Правило и ответ не сохраняются.'
    if review.risk=='NORMAL' and not local_positive:
        try:
            from .model_context import draft_messages
            from .reply_policy import generation_policy
            messages=draft_messages(generation_policy(), {'buyer_message':body.example,'rating':body.rating,
                'product':product.name},context_rules,facts)
            reply=await asyncio.wait_for(ollama.chat(messages),timeout=12)
        except Exception:
            reply=reply or safe_fallback_reply(review,product,facts=facts)
            note='Показан ответ по проверенным сценариям. Свободную формулировку правила сейчас не удалось проверить; ограничения на слова применены.'
    try:reply=validate_reply(mask_vin(reply))
    except ValueError:
        reply=safe_fallback_reply(review,product,facts=facts)
        try:reply=validate_reply(mask_vin(reply))
        except ValueError:raise HTTPException(422,'Правило не позволяет составить корректный пример. Уточните ограничения.') from None
        note='Показан безопасный сценарий. Пример с новым правилом требует дополнительной проверки.'
    reply, rule_quality = await enforce_owner_rules(
        reply, review, product, rules, facts,
        lambda value: assess_reply(review,product,value,facts),
        protected=review.risk != 'NORMAL', check_seconds=5, allow_fast_positive=bool(local_positive))
    quality = attach_rule_quality(assess_reply(review,product,reply,facts), rule_quality)
    return {'text':reply,'quality':quality,'note':note}


@app.delete('/memory/{mid}')
def memory_delete(mid: str, request: Request, auth: OWNER, db: DB):
    from .rule_duplicates import rule_write
    with rule_write(db):
        existing = db.get(Memory,mid)
        from .rule_change_recheck import rule_changed, snapshot
        before = snapshot(existing)
        details = rule_details(public(existing),'rule_deleted') if existing else {}
        result = db.execute(delete(Memory).where(Memory.id == mid))
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(404, 'Правило уже удалено или не найдено')
        rule_changed(db, before, None, auth['user_id'])
        db.commit()
        request.state.activity_details = details
        return {'ok': True, 'id': mid}


class Chat(Payload):
    text: str = Field(min_length=1, max_length=5000)
    conversation_id: str | None = None
    selection: dict[str,str] = Field(default_factory=dict)
    voice_mode: bool = False


chat_lock = asyncio.Lock()


@app.post('/chat')
async def chat(body: Chat, request: Request, auth: AUTH, db: DB):
    if not setting(db, 'assistant_enabled', True):
        raise ValueError('Ассистент отключён владельцем')
    async with chat_lock:
        store_id = active_store(db, auth)
        store = db.get(StoreProfile, store_id)
        selection = {**body.selection, 'active_store_id':store_id}
        assigned = auth['role'] == 'owner' or '*' in (auth.get('store_ids') or []) or store_id in (auth.get('store_ids') or [])
        allowed = assigned and ('*' in auth.get('permissions', []) or bool(store and store.provider + ':operate' in auth.get('permissions', [])))
        result = await assistant.send(db, body.text, body.conversation_id, selection, body.voice_mode, allowed)
        data = result.get('data')
        if isinstance(data,dict) and data.get('kind') == 'memory' and isinstance(data.get('payload'),dict):
            request.state.activity_details = rule_details(data['payload'],'rule_proposed')
        return result


class VoiceText(Payload):
    text: str = Field(min_length=1, max_length=3000)
    speaker: str = Field(default='aidar', max_length=20)


@app.get('/voice/status')
def voice_status(auth: AUTH):
    return voice.status()


@app.post('/voice/tts')
async def voice_tts(body: VoiceText, auth: AUTH):
    audio = await asyncio.to_thread(voice.synthesize, body.text, body.speaker)
    return Response(content=audio, media_type='audio/wav', headers={'Content-Disposition':'inline; filename="assistant.wav"'})


@app.post('/voice/stt')
async def voice_stt(auth: AUTH, audio: UploadFile = File(...)):
    if audio.content_type not in ('audio/wav', 'audio/x-wav', 'application/octet-stream'):
        raise ValueError('Поддерживается запись WAV')
    raw = await audio.read(12 * 1024 * 1024 + 1)
    text_value = await asyncio.to_thread(voice.transcribe, raw)
    return {'text': text_value}


@app.post('/voice/wake')
async def voice_wake(auth: AUTH, wake_word: str = Form(...), audio: UploadFile = File(...)):
    word = ''.join(character for character in wake_word.lower().strip() if character.isalnum() or character in (' ', '-'))[:30]
    if not word:
        raise ValueError('Укажите ключевое слово')
    if audio.content_type not in ('audio/wav', 'audio/x-wav', 'application/octet-stream'):
        raise ValueError('Поддерживается запись WAV')
    raw = await audio.read(12 * 1024 * 1024 + 1)
    text_value = await asyncio.to_thread(voice.transcribe, raw, [word, '[unk]'])
    return {'text': text_value}


@app.get('/conversations')
def conversations(auth: AUTH, db: DB):
    return [public(c) for c in db.scalars(select(Conversation))]


@app.get('/conversations/{cid}')
def history(cid: str, auth: AUTH, db: DB):
    return [public(m) for m in db.scalars(select(Message).where(Message.conversation_id == cid).order_by(Message.created_at))]


class Title(Payload):
    title: str = Field(min_length=1, max_length=100)


@app.patch('/conversations/{cid}')
def rename(cid: str, body: Title, auth: AUTH, db: DB):
    conversation = db.get(Conversation, cid)
    if not conversation:
        raise HTTPException(404)
    conversation.title = body.title
    db.commit()
    return {'ok': True}


@app.delete('/conversations/{cid}')
def remove_conversation(cid: str, auth: AUTH, db: DB):
    db.execute(delete(Conversation).where(Conversation.id == cid))
    db.commit()
    return {'ok': True}


# Financial documents are owner-only until a dedicated delegated permission is added.
def penalty_artifact_store(db, auth, store_id):
    if active_store(db, auth) != store_id:
        raise HTTPException(409, 'Выбранный магазин изменился. Откройте артефакт заново.')
    store = db.get(StoreProfile, store_id)
    can_operate_store(auth, store)
    if store.provider != 'wb':
        raise HTTPException(400, 'Сторнирование габаритов доступно только для Wildberries.')
    return store


@app.get('/penalty-journal/{store_id}')
def penalty_journal_list(store_id: str, auth: OWNER, db: DB):
    from . import penalty_journal as j
    penalty_artifact_store(db, auth, store_id)
    return j.read(db,store_id)


@app.post('/penalty-journal/{store_id}/dimensions')
async def penalty_journal_dimensions(store_id: str, auth: OWNER, db: DB, metadata: str=Form(...),file: UploadFile=File(...)):
    from . import penalty_journal as j
    from .penalty_artifacts import AppealInput,MAX_UPLOAD,prepare_appeal
    penalty_artifact_store(db,auth,store_id)
    try:payload=AppealInput.model_validate_json(metadata)
    except ValueError:raise ValueError('Проверьте исходные материалы.') from None
    if payload.store_id!=store_id or not (file.filename or '').lower().endswith('.xlsx'):raise ValueError('Проверьте магазин и исходный XLSX.')
    draft=await asyncio.to_thread(prepare_appeal,await file.read(MAX_UPLOAD+1),payload)
    penalty_artifact_store(db,auth,store_id)
    item=j.enqueue(db,store_id,j.dimension_case(draft,payload))
    db.commit();return item


class PenaltyFbsInput(Payload):
    finance: str=Field(max_length=256000)
    scans: str=Field(max_length=256000)
    report: str=Field(max_length=100)
    line: str=Field(max_length=100)


@app.post('/penalty-journal/{store_id}/fbs')
def penalty_journal_fbs(store_id: str,body: PenaltyFbsInput,auth: OWNER,db: DB):
    from . import penalty_journal as j
    penalty_artifact_store(db,auth,store_id)
    item=j.enqueue(db,store_id,j.fbs_case(store_id,body.finance,body.scans,body.report,body.line))
    db.commit();return item


class PenaltyJournalUpdate(Payload):
    action: Literal['sent','response']
    ticket_id: str|None=Field(default=None,max_length=100)
    sent_at: str|None=Field(default=None,max_length=10)
    response_at: str|None=Field(default=None,max_length=10)
    result: str|None=Field(default=None,max_length=20)


@app.patch('/penalty-journal/{store_id}/{item_id}')
def penalty_journal_update(store_id: str,item_id: str,body: PenaltyJournalUpdate,auth: OWNER,db: DB):
    from . import penalty_journal as j
    penalty_artifact_store(db,auth,store_id)
    item=j.change(db,store_id,item_id,**body.model_dump())
    db.commit();return item


@app.post('/artifacts/wb-penalties/preview')
async def penalty_artifact_preview(auth: OWNER, db: DB, store_id: str = Form(...),
                                   file: UploadFile = File(...)):
    from .penalty_artifacts import MAX_UPLOAD, parse_report
    penalty_artifact_store(db, auth, store_id)
    if not (file.filename or '').lower().endswith('.xlsx'):
        raise ValueError('Выберите исходный XLSX отчёта по удержаниям.')
    raw = await file.read(MAX_UPLOAD + 1)
    return await asyncio.to_thread(parse_report, raw)


@app.post('/artifacts/wb-penalties/prepare')
async def penalty_artifact_prepare(auth: OWNER, db: DB, metadata: str = Form(...),
                                   file: UploadFile = File(...)):
    from .penalty_artifacts import AppealInput, MAX_UPLOAD, prepare_appeal
    try:
        payload = AppealInput.model_validate_json(metadata)
    except ValueError:
        raise ValueError('Проверьте период, артикул, ID замера и подтверждение материалов.') from None
    penalty_artifact_store(db, auth, payload.store_id)
    if not (file.filename or '').lower().endswith('.xlsx'):
        raise ValueError('Выберите исходный XLSX отчёта по удержаниям.')
    raw = await file.read(MAX_UPLOAD + 1)
    return await asyncio.to_thread(prepare_appeal, raw, payload)


@app.post('/artifacts/wb-penalties/package')
async def penalty_artifact_package(auth: OWNER, db: DB, metadata: str = Form(...),
                                   file: UploadFile = File(...),
                                   photos: list[UploadFile] = File(default=[])):
    from .penalty_artifacts import AppealInput, MAX_UPLOAD, bundle
    try:
        payload = AppealInput.model_validate_json(metadata)
    except ValueError:
        raise ValueError('Проверьте период, артикул, ID замера и подтверждение материалов.') from None
    penalty_artifact_store(db, auth, payload.store_id)
    if not (file.filename or '').lower().endswith('.xlsx') or len(photos) > 3:
        raise ValueError('Выберите XLSX и не более трёх фотографий.')
    raw = await file.read(MAX_UPLOAD + 1)
    left = MAX_UPLOAD - len(raw)
    if left < 0:
        raise ValueError('Отчёт превышает 10 МБ.')
    attachments = []
    for photo in photos:
        data = await photo.read(left + 1)
        left -= len(data)
        if left < 0:
            raise ValueError('Суммарный размер отчёта и фото превышает 10 МБ.')
        attachments.append(data)
    artifact = await asyncio.to_thread(bundle, raw, payload, attachments)
    filename = f'wb-appeal-{payload.nm_id}-{payload.measurement_id}.zip'
    return Response(content=artifact, media_type='application/zip',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"'})


@app.post('/catalog/import')
async def catalog_import(auth: OWNER, db: DB, file: UploadFile = File(...), source: str = Form(...), verified: bool = Form(False)):
    raw = await file.read(10 * 1024 * 1024 + 1)
    try:
        return import_catalog(db, raw, file.filename or '', source, verified)
    except (KeyError, TypeError, UnicodeError, StopIteration):
        raise ValueError('Неверный формат каталога') from None


@app.get('/fitment/catalogs')
def fitment_catalogs(auth: AUTH, db: DB):
    return catalog_summary(db,active_store(db,auth))


@app.post('/fitment/catalogs/import')
async def fitment_catalog_upload(auth: OWNER, db: DB, file: UploadFile=File(...), source: str=Form(...), verified: bool=Form(False), complete: bool=Form(False), mapping: str=Form('{}')):
    source=source.strip()
    if not 2<=len(source)<=1000:raise ValueError('Укажите название или ссылку на источник каталога')
    raw=await file.read(10*1024*1024+1)
    from .workspace_tools import parse_mapping,preview_cross_catalog
    from .fitment_catalog import FIELDS
    columns=parse_mapping(mapping,FIELDS)
    try:
        preview=await asyncio.to_thread(preview_cross_catalog,db,raw,file.filename or '',active_store(db,auth),columns)
        if not preview['can_import']:raise ValueError('Исправьте ошибки в предварительном просмотре перед импортом')
        return await asyncio.to_thread(import_cross_catalog,db,raw,file.filename or '',active_store(db,auth),source,verified,complete,columns)
    except (KeyError,TypeError,UnicodeError,StopIteration,zipfile.BadZipFile,csv.Error):raise ValueError('Не удалось прочитать каталог. Проверьте формат XLSX или CSV') from None


@app.post('/fitment/catalogs/preview')
async def fitment_catalog_preview(auth: OWNER, db: DB, file: UploadFile=File(...), mapping: str=Form('{}')):
    from .workspace_tools import parse_mapping,preview_cross_catalog
    from .fitment_catalog import FIELDS
    raw=await file.read(10*1024*1024+1)
    try:return await asyncio.to_thread(preview_cross_catalog,db,raw,file.filename or '',active_store(db,auth),parse_mapping(mapping,FIELDS))
    except (KeyError,TypeError,UnicodeError,StopIteration,zipfile.BadZipFile,csv.Error):raise ValueError('Не удалось прочитать файл. Используйте XLSX или CSV UTF-8') from None


class CatalogEnabled(Payload):
    active: bool


@app.post('/fitment/catalogs/{catalog_id}/enabled')
def fitment_catalog_enabled(catalog_id: str, body: CatalogEnabled, auth: OWNER, db: DB):
    item=db.get(FitmentImport,catalog_id)
    if not item or item.store_id!=active_store(db,auth):raise HTTPException(404,'Каталог не найден')
    item.active=body.active;db.commit()
    return {'ok':True}


@app.get('/fitment/template')
def fitment_template(auth: AUTH):
    return Response('\ufeffbrand;part_number;product_id;wb_nm_id;oe_number;oe_brand;category;make;model;year_from;year_to;body;engine_code;vin;fit;stock;cross_brand;cross_number\r\n',media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="cross-catalog-template.csv"'})


@app.get('/fitment/questions')
def fitment_pending_questions(auth: AUTH, db: DB):
    questions=list(db.scalars(select(Review).where(Review.wb_account_id==active_store(db,auth),Review.marketplace.like('%_question'),Review.is_answered==False).order_by(Review.created_at.desc()).limit(200)))
    return [{'id':q.id,'text':q.text,'product_id':q.product_id,'vin':next(iter(vehicle_identifiers(q.text)),''),'oe_number':next(iter(oem_numbers(q.text)),'') if len(oem_numbers(q.text))==1 else '', 'name':db.get(Product,q.product_id).name} for q in questions if question_intent(q.text)=='совместимость'][:50]


@app.get('/fitment/internet/settings')
def internet_fitment_settings(auth: AUTH,db: DB):
    from .fitment_categories import CATALOG_SYSTEMS
    from .fitment_minion import KIND, enabled as minion_enabled
    from .uniqom_api import configured
    store = active_store(db, auth)
    job = db.get(Job, f'{KIND}:{store}')
    state = job.result if job else {}
    return {'enabled':internet_fitment_enabled(db, store),'providers':['Uniqom API — поиск товаров и подтверждение OEM','Uniqom — оригинальные каталоги через браузер','PartSouq — публичный каталог OEM','NHTSA vPIC — сведения об автомобиле'],'timeout_seconds':30,'all_categories':True,'uniqom_mode':'api_crosses' if configured(db) else 'browser','uniqom_configured':configured(db),'systems':[{'id':key,'label':label} for key,label,_ in CATALOG_SYSTEMS],
            'minion': {'enabled': minion_enabled(db, setting(db, 'automation_schedule', {})), 'confirmed': state.get('confirmed', 0), 'pending_catalog': state.get('pending_catalog', 0)}}


class InternetFitmentSettings(Payload):
    enabled: bool


@app.post('/fitment/internet/settings')
def internet_fitment_settings_update(body: InternetFitmentSettings,auth: OWNER,db: DB):
    set_setting(db,'internet-fitment-enabled:shared',body.enabled);db.commit()
    return {'enabled':body.enabled}


class UniqomSettings(Payload):
    api_key: str = Field(default='', max_length=512, repr=False)
    disconnect: bool = False


@app.post('/fitment/uniqom/settings')
async def uniqom_settings_update(body: UniqomSettings, auth: OWNER, db: DB):
    from .uniqom_api import ACCOUNT_ID, catalog, configured
    if body.disconnect:
        if body.api_key:
            raise HTTPException(422, 'Выберите сохранение или отключение ключа.')
        row = db.get(Account, ACCOUNT_ID)
        if row:
            db.delete(row)
        db.commit()
        return {'configured': False}
    key = body.api_key.strip()
    if not key or any(c.isspace() or ord(c) < 33 for c in key):
        raise HTTPException(422, 'Введите API-ключ Uniqom без пробелов.')
    # The sample in Uniqom's own API documentation tests read access without
    # sending a customer's VIN or changing carts, orders or marketplace data.
    try:
        await asyncio.wait_for(catalog.search(key, 'S-15'), timeout=8)
    except (ValueError, TimeoutError):
        raise HTTPException(400, 'Не удалось проверить API Uniqom. Уточните ключ и разрешённый IP сервера.') from None
    db.merge(Account(id=ACCOUNT_ID, encrypted_token=encrypt_secret(key)))
    db.commit()
    return {'configured': configured(db)}


def fitment_research_question(qid,auth,db):
    q=db.get(Review,qid)
    if not q or q.wb_account_id!=active_store(db,auth) or not q.marketplace.endswith('_question'):raise HTTPException(404,'Вопрос не найден')
    return q,db.get(Product,q.product_id)


@app.get('/fitment/questions/{qid}/research')
def fitment_last_research(qid: str,auth: AUTH,db: DB):
    from .internet_fitment import last_research, target_part
    from .fitment_categories import category_plan
    from .verified_instructions import manufacturer_articles
    q,p=fitment_research_question(qid,auth,db)
    articles={re.sub(r'[^A-ZА-ЯЁ0-9]','',article.upper()):article for article in manufacturer_articles(p)}
    article=p.part_number or (next(iter(articles.values())) if len(articles)==1 else '')
    return {**last_research(db,q,p),'coverage':category_plan(p,target_part(p)),'saved_fitment':fitment_answer(db,q,p),'product':{'id':p.id,'brand':p.brand,'part_number':article,'name':p.name,'category':p.category},'can_confirm':auth['role']=='owner'}


class FitmentResearchInput(Payload):
    refresh: bool=False


@app.post('/fitment/questions/{qid}/research')
async def fitment_research(qid: str,body: FitmentResearchInput,auth: MARKET_OPERATOR,db: DB):
    from .internet_fitment import research_question
    q,p=fitment_research_question(qid,auth,db)
    can_operate_store(auth,db.get(StoreProfile,q.wb_account_id))
    if not internet_fitment_enabled(db, q.wb_account_id):raise ValueError('Владелец может включить интернет-подбор в разделе Товары')
    return await research_question(db,q,p,body.refresh)


class FitmentEvidenceInput(Payload):
    brand: str=Field(min_length=1,max_length=100)
    part_number: str=Field(min_length=1,max_length=100)
    wb_nm_id: str=Field(default='',max_length=12)
    product_id: str=Field(default='',max_length=200)
    source: str=Field(min_length=8,max_length=1000)
    fit: bool=True
    oe_brand: str=Field(default='',max_length=100)
    oe_number: str=Field(default='',max_length=40)
    remember_cross: bool=False


@app.post('/fitment/questions/{question_id}/evidence')
def fitment_question_evidence(question_id: str, body: FitmentEvidenceInput, auth: OWNER, db: DB):
    store=active_store(db,auth);q=db.get(Review,question_id)
    if not q or q.wb_account_id!=store or not q.marketplace.endswith('_question'):raise HTTPException(404,'Вопрос не найден')
    vins=set(vehicle_identifiers(q.text))
    oems=oem_numbers(q.text)
    if len(vins)>1 or len(oems)>1 or (not vins and not oems):raise ValueError('Для подтверждения нужен один полный VIN, Frame или оригинальный OEM-номер в вопросе покупателя')
    p=db.get(Product,q.product_id)
    host=(urlsplit(body.source).hostname or '').lower();official=str(setting(db,'official_domain:'+p.id,'')).lower()
    if not body.source.startswith('https://') or not (host in ('uniqom.ru','partsouq.com') or host.endswith('.uniqom.ru') or (official and (host==official or host.endswith('.'+official)))):raise ValueError('Используйте ссылку UNIQOM, PartSouq или официальный домен производителя из карточки товара')
    reference=body.product_id or body.wb_nm_id
    values=body.model_dump()
    if reference:
        linked=resolve_listing(db,store,reference,q.product_id)
        from .fitment_catalog import norm
        if not linked:raise ValueError('Нужен товар из ассортимента выбранного магазина')
        if linked.brand and norm(linked.brand)!=norm(body.brand):raise ValueError('Бренд не совпадает с карточкой товара')
        if linked.part_number and norm(linked.part_number)!=norm(body.part_number):raise ValueError('Артикул производителя не совпадает с карточкой товара')
        values['product_id']=linked.id
        if linked.marketplace!='wb':values['wb_nm_id']=''
    expected=(q.wb_account_id,q.product_id,q.text)
    result=save_question_evidence(db,q,p,values)
    from .fitment_pending_draft import prepare
    pending=prepare(db,question_id,auth['user_id'],expected)
    return {'ok':True,**result,**pending,'message':('Подбор и черновик сохранены. Ответ ожидает полной проверки.' if pending.get('draft') else 'Подбор сохранён. Ранее отредактированный ответ сохранён без изменений.' if pending.get('draft_preserved') else 'Подбор сохранён. Наличие альтернативного товара не подтверждено.' if pending.get('stock_unconfirmed') else 'Результат подбора сохранён. Подготовьте новый вариант ответа на вопрос.')}


@app.get('/catalog')
def catalog(auth: AUTH, db: DB):
    return {'sources': [public(s) for s in db.scalars(select(CatalogSource))], 'imports': [public(s) for s in db.scalars(select(CatalogImport))], 'parts': [public(s) for s in db.scalars(select(CatalogPart).limit(200))]}


class VehicleInput(Payload):
    vin: str = ''
    profile: dict = Field(default_factory=dict)


@app.post('/vin')
def vin(body: VehicleInput, auth: AUTH, db: DB):
    value = validate_vin(body.vin)
    # Salted fingerprint is local; full VIN is not persisted.
    salt = setting(db, 'vin_salt')
    if not salt:
        salt = secrets.token_hex(32)
        set_setting(db, 'vin_salt', salt)
        db.commit()
    hashed = digest(salt + value)
    known = db.get(VinSession, hashed)
    if body.profile:
        if not body.profile.get('source') or not body.profile.get('verified'):
            raise ValueError('Нужен источник и ручное подтверждение профиля')
        profile = {k: v for k, v in body.profile.items() if k not in ('vin', 'VIN')}
        vehicle = Vehicle(id=known.vehicle_id if known else str(uuid4()), profile=profile)
        db.merge(vehicle)
        db.flush()
        db.merge(VinSession(vin_hash=hashed, vin_mask=mask_vin(value), vehicle_id=vehicle.id))
        db.commit()
        return {'status': 'MANUAL_VERIFIED', 'vehicle_id': vehicle.id, 'profile': profile, 'vin_mask': mask_vin(value)}
    if known:
        return {'status': 'LOCAL_MATCH', 'profile': db.get(Vehicle, known.vehicle_id).profile, 'vin_mask': known.vin_mask}
    return {'status': 'INSUFFICIENT_DATA', 'vin_mask': mask_vin(value), 'message': 'VIN корректен по формату. В локальной базе нет расшифровки. Введите профиль из проверенного источника.'}


class Fitment(Payload):
    vehicle: dict
    part_number: str = ''
    oe: str = ''
    same_brand: str = ''
    category: str = ''


@app.post('/compatibility')
def fitment(body: Fitment, auth: AUTH, db: DB):
    return check_compatibility(db, **body.model_dump())


class BrandInput(Payload):
    brand: str = Field(min_length=1, max_length=100)
    category: str = ''
    priority: int = 100
    enabled: bool = True


@app.get('/brands')
def brands(auth: AUTH, db: DB):
    return [public(b) for b in db.scalars(select(BrandPreference))]


@app.post('/brands')
def brand_save(body: BrandInput, auth: OWNER, db: DB):
    db.merge(BrandPreference(**body.model_dump()))
    db.commit()
    return {'ok': True}


@app.post('/backup')
def backup_create(auth: OWNER):
    return {'file': backup(), 'secrets_included': False}


class PortablePassword(Payload):
    password: str = Field(min_length=12, max_length=1024)


portable_lock = asyncio.Lock()


class PortableSyncInput(Payload):
    enabled: bool = False
    directory: str = Field(default='', max_length=1000)
    password: str = Field(default='', max_length=1024)
    hours: int = Field(default=24, ge=1, le=720)


def portable_sync_public(db):
    value = setting(db, 'portable_sync', {'enabled':False,'directory':'','hours':24})
    return {**value,'configured':bool(db.get(Account,'portable:sync'))}


@app.get('/settings/portable-sync')
def portable_sync_get(auth: AUTH, db: DB):
    return portable_sync_public(db)


@app.patch('/settings/portable-sync')
def portable_sync_set(body: PortableSyncInput, auth: OWNER, db: DB):
    destination = Path(body.directory).expanduser().resolve() if body.directory else None
    if body.enabled and (not destination or not destination.is_dir()):
        raise ValueError('Выберите существующую папку Google Drive, OneDrive или другую папку синхронизации')
    account = db.get(Account,'portable:sync')
    if body.password:
        if len(body.password) < 12:
            raise ValueError('Пароль синхронизации должен содержать не менее 12 символов')
        db.merge(Account(id='portable:sync',encrypted_token=encrypt_secret(body.password)))
        account = True
    if body.enabled and not account:
        raise ValueError('Задайте отдельный пароль зашифрованной синхронизации')
    current = setting(db,'portable_sync',{})
    current.update(enabled=body.enabled,directory=str(destination) if destination else '',hours=body.hours)
    set_setting(db,'portable_sync',current);db.commit()
    return portable_sync_public(db)


@app.post('/portable/sync-now')
async def portable_sync_now(auth: OWNER, db: DB):
    config=setting(db,'portable_sync',{})
    account=db.get(Account,'portable:sync')
    destination=Path(str(config.get('directory',''))).expanduser().resolve()
    if not config.get('enabled') or not account or not destination.is_dir():
        raise ValueError('Сначала настройте зашифрованную синхронизацию')
    async with portable_lock:
        password=decrypt_secret(account.encrypted_token)
        export=await asyncio.to_thread(portable_backup,password)
        copied=await asyncio.to_thread(shutil.copy2,export,destination/export.name)
        verified=await asyncio.to_thread(portable_verify,copied,password)
    config.update(last_sync=time.time(),last_verified=time.time(),last_verified_counts={'reviews':verified['reviews'],'drafts':verified['drafts']},last_file=Path(copied).name,last_error='')
    set_setting(db,'portable_sync',config);db.commit()
    return {'ok':True,'file':Path(copied).name}


@app.post('/portable/verify')
async def portable_sync_verify(auth: OWNER, db: DB):
    config = setting(db, 'portable_sync', {})
    account = db.get(Account, 'portable:sync')
    directory = Path(str(config.get('directory', ''))).expanduser().resolve()
    filename = str(config.get('last_file', ''))
    if not account or not directory.is_dir() or not filename or Path(filename).name != filename or not filename.endswith('.wbai'):
        raise ValueError('Сначала создайте зашифрованную копию')
    source = (directory / filename).resolve()
    if source.parent != directory or not source.is_file():
        raise ValueError('Последняя зашифрованная копия не найдена')
    async with portable_lock:
        result = await asyncio.to_thread(portable_verify, source, decrypt_secret(account.encrypted_token))
    return {**result, 'file': filename}


@app.post('/portable/export')
async def portable_export(body: PortablePassword, auth: OWNER):
    path = await asyncio.to_thread(portable_backup, body.password)
    return FileResponse(path, media_type='application/octet-stream', filename=path.name, headers={'X-Backup-Encrypted':'AES-256-GCM','X-Secrets-Included':'false'})


@app.post('/portable/restore')
async def portable_import(auth: OWNER, password: str = Form(...), file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith('.wbai'):
        raise ValueError('Выберите зашифрованную копию .wbai')
    if len(password) < 12:
        raise ValueError('Пароль копии должен содержать не менее 12 символов')
    upload = DATA / 'temp' / f'upload-{uuid4().hex}.wbai'
    size = 0
    try:
        with upload.open('wb') as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > 1024 * 1024 * 1024:
                    raise ValueError('Резервная копия слишком большая')
                output.write(chunk)
        with Session() as db:
            active_jobs = db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(['queued', 'running']))) or 0
        if active_jobs:
            raise ValueError('Сначала дождитесь завершения или отмените задания в очереди')
        async with portable_lock, maintenance_lock:
            app.state.maintenance = True
            try:
                return await asyncio.to_thread(portable_restore, upload, password)
            finally:
                app.state.maintenance = False
    finally:
        upload.unlink(missing_ok=True)


@app.get('/export/reviews')
def export_reviews(auth: AUTH, db: DB):
    # Explicit allowlist; never export ORM internals, accounts, settings or sessions.
    return [{'id': r.id, 'rating': r.rating, 'text': mask_vin(r.text), 'status': r.status} for r in db.scalars(select(Review))]




@app.get('/review-library/status')
def review_library_status(auth: OWNER, db: DB):
    from .review_library_audit import report
    return report(db)


@app.get('/review-library/cases')
def review_library_cases(auth: OWNER, db: DB, view: str = 'attention',
                         offset: int = Query(default=0, ge=0), limit: int = Query(default=20, ge=1, le=50)):
    if view not in ('attention','retry','verified','history'):
        raise HTTPException(422, 'Неизвестный раздел библиотеки')
    from .library_workspace import cases
    return cases(db,view,offset,limit)


@app.get('/review-library/template-integrity')
def review_library_integrity(auth: OWNER, db: DB):
    from .template_integrity import report
    return report(db)


@app.get('/review-library/similarity')
def review_library_similarity(auth: OWNER, db: DB, kind: Literal['templates', 'rules'] = 'templates'):
    from .local_similarity import report
    return report(db, kind)


@app.get('/review-library/editorial-templates')
def editorial_template_catalog(auth: OWNER, db: DB):
    from .review_action_cards import owner_approved_catalog,contextual_instruction_examples
    from .editorial_trial import enabled_for
    return {'items':owner_approved_catalog(),'contextual_examples':contextual_instruction_examples(),
            'enabled':enabled_for(db),'test_only':True,'publication_allowed':False}


@app.get('/review-library/templates')
def review_library_templates(auth: OWNER, db: DB, marketplace: Literal['', 'wb', 'ozon', 'yandex'] = '',
                             q: str = Query(default='', max_length=120),
                             offset: int = Query(default=0, ge=0), limit: int = Query(default=20, ge=1, le=50),
                             brand: str = Query(default='', max_length=160),
                             category: str = Query(default='', max_length=160),
                             sort: Literal['recent', 'topic'] = 'recent',
                             topic: str = Query(default='', max_length=160)):
    from .verified_reply_library import saved_review_templates
    return saved_review_templates(db, marketplace, q, offset, limit, brand=brand, category=category, sort=sort, topic=topic)


class ReviewTemplateEdit(Payload):
    text: str = Field(min_length=1, max_length=5000)
    revision: int = Field(ge=0)
    complaint: str | None = Field(default=None, max_length=240)


class ReviewTemplateCreate(Payload):
    text: str = Field(min_length=1, max_length=5000)
    brand: str = Field(default='', max_length=160)
    category: str = Field(min_length=1, max_length=160)
    complaint: str = Field(default='', max_length=240)
    product_id: str = Field(default='', max_length=160)
    product_marketplace: Literal['','wb','ozon','yandex'] = ''


@app.get('/review-library/template-product')
def review_library_template_product(auth: OWNER, db: DB, product_id: str = Query(min_length=1,max_length=160), marketplace: Literal['wb','ozon','yandex']='wb'):
    from .scoped_review_templates import selected_product
    try:return selected_product(db,product_id,marketplace)
    except ValueError as error:raise HTTPException(422,str(error)) from error


@app.get('/review-library/template-options')
def review_library_template_options(auth: OWNER, db: DB):
    from .verified_reply_library import template_creation_options
    return template_creation_options(db)


@app.post('/review-library/templates', status_code=201)
def review_library_template_create(body: ReviewTemplateCreate, auth: OWNER, db: DB):
    from .verified_reply_library import create_template, TemplateConflict
    try:
        result = create_template(db, body.text, body.brand, body.category, body.complaint,body.product_id,body.product_marketplace)
    except TemplateConflict as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    db.commit()
    return result


@app.patch('/review-library/templates/{template_id}')
def review_library_template_edit(template_id: str, body: ReviewTemplateEdit, auth: OWNER, db: DB):
    from .verified_reply_library import edit_template, TemplateConflict
    try:
        result = edit_template(db, template_id, body.text, body.revision, body.complaint)
    except TemplateConflict as error:
        raise HTTPException(409, str(error)) from error
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    db.commit()
    return result
