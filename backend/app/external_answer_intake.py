"""One owner-selected, quarantine-only external answer; never grants a send proof.

The random capabilities identify assigned workflow roles, not an attested AI
provider/model or a new login. No ordinary Draft is mutated or approved.
"""
import hashlib
import json
import os
import re
import secrets
import time
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from sqlalchemy import select, text

from .db import Account, Activity, Draft, Product, Publication, Review, Setting, StoreProfile, User, now
from .publication_reconciliation import account_identity
from .review_context import buyer_message
from .safety import mask_vin, validate_reply

PREFIX = 'external-answer-intake-v1:'
LEASE_SECONDS = 1800
BOUND = 'Контекст изменился или задание истекло. Нужен новый выбор владельца.'
CHECKS = ('context', 'rules', 'facts', 'tone')
ACTIVATION_KEY = PREFIX + 'activation'
TERMINAL = ('checked_quarantine', 'rejected_quarantine', 'revoked')
Short = Annotated[str, Field(min_length=1, max_length=128)]
Note = Annotated[str, Field(min_length=1, max_length=500)]
Link = Annotated[str, Field(min_length=1, max_length=300)]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class ActivationInput(Input):
    confirm: StrictBool


class Selection(Input):
    item_id: Short
    store_id: Short
    audience: Literal['reviews', 'questions']
    draft_id: Short | None
    revision: Annotated[StrictInt, Field(ge=1)] | None


class Selected(Selection):
    public_safe: StrictBool
    approved_input_key: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    author_principal: Short
    reviewer_principal: Short


class AuthorResult(Input):
    input_key: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    text: Annotated[str, Field(min_length=2, max_length=5000)]
    citations: list[Link] = Field(default_factory=list, max_length=8)


class ReviewResult(Input):
    input_key: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    candidate_key: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    context: StrictBool
    rules: StrictBool
    facts: StrictBool
    tone: StrictBool
    issues: list[Note] = Field(default_factory=list, max_length=8)


def _feature_row(db, *, ensure=False):
    """Lock the durable activation first, then a selected review and lease."""
    if ensure:
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        insert = sqlite_insert if db.get_bind().dialect.name == 'sqlite' else pg_insert
        db.execute(insert(Setting).values(key=ACTIVATION_KEY, value={'enabled': False})
                   .on_conflict_do_nothing(index_elements=['key']))
    row = _locked_setting(db, ACTIVATION_KEY)
    if os.getenv('WB_EXTERNAL_REPLY_INTAKE') != '1':
        _disable_row(row, 'environment_off')
        db.commit()
        raise HTTPException(404, 'Внешняя подготовка не включена')
    return row


def _disable_row(row, reason, owner_id=None):
    if row and row.value.get('enabled') is True:
        row.value = {'enabled': False, 'epoch': secrets.token_hex(32), 'deactivated_at': now(),
                     'reason': reason, 'deactivated_by': owner_id}


def invalidate_startup(db):
    # Every API start and supported DB restore require fresh owner activation;
    # normal unused installations have no activation row and are not changed.
    _disable_row(_locked_setting(db, ACTIVATION_KEY), 'api_startup')


def activate(db, owner_id, body):
    _transaction(db)
    if os.getenv('WB_EXTERNAL_REPLY_INTAKE') != '1':
        _feature_row(db)
    if body.confirm is not True:
        raise HTTPException(422, 'Владелец должен явно включить пилот')
    row = _feature_row(db, ensure=True)
    if row.value.get('enabled') is True:
        raise HTTPException(409, 'Пилот уже включён; сначала выключите его для новой активации')
    row.value = {'enabled': True, 'epoch': secrets.token_hex(32), 'activated_at': now(), 'activated_by': owner_id}
    db.commit()
    return {'enabled': True, 'publication_allowed': False}


def deactivate(db, owner_id, body):
    _transaction(db)
    if body.confirm is not True:
        raise HTTPException(422, 'Владелец должен явно выключить пилот')
    row = _feature_row(db)
    _disable_row(row, 'owner_deactivated', owner_id)
    db.commit()
    return {'enabled': False, 'publication_allowed': False}


def _epoch(row):
    if not row or row.value.get('enabled') is not True or not row.value.get('epoch'):
        raise HTTPException(409, 'Владелец должен явно активировать пилот.')
    return row.value['epoch']


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), default=str).encode()).hexdigest()


def _token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _private(value):
    # Pattern checks are deliberately conservative, not full anonymization.
    # The owner must also approve the exact outbound preview.
    return (mask_vin(value) != value
            or bool(re.search(r'[\w.+-]+@[\w.-]+\.[A-Za-zА-Яа-я]{2,}', value))
            or bool(re.search(r'(?<!\d)(?:\+?7|8)(?:[\s()\-]*\d){10}(?!\d)', value))
            or bool(re.search(r'(?<!\d)\+\d{1,3}\s*\(?\d[\d ()-]{7,16}\d(?!\d)', value))
            or bool(re.search(r'\b(?:заказ(?:а)?|номер\s+заказа|телефон|номер\s+телефона|паспорт|снилс)\s*(?:№|номер|id|#|:)?\s*(?:\d[\s()-]*){5,}', value, re.I))
            or bool(re.search(r'\b(?:мой\s+адрес|адрес\s+доставки|мои\s+данные|фио|фамилия|мое\s+имя)\s*[:=]', value, re.I)))


def _public_source(value):
    # Claimed citations are never fetched; don't expose credential-bearing or
    # private source URLs to a role. Preserve ordinary labels and safe HTTPS.
    if not isinstance(value, str) or not value:
        return ''
    if '://' not in value:
        return value if len(value) <= 300 and not _private(value) else ''
    try:
        url = urlsplit(value)
        host = url.hostname or ''
        # A plain domain (not IP, localhost, userinfo, local alias or secret
        # query); a numeric id is useful for manufacturer pages.
        allowed_query = not url.query or re.fullmatch(r'id=[0-9]{1,15}', url.query)
        if (url.scheme != 'https' or url.username or url.password or url.port not in (None, 443)
                or url.fragment or not allowed_query or len(value) > 300 or _private(value)
                or not re.fullmatch(r'[A-Za-z0-9.-]+\.[A-Za-z]{2,63}', host)
                or host.casefold().endswith(('.local', '.internal', '.localhost', '.test', '.invalid'))
                or any(c in value for c in ('\r', '\n', '\t', ' '))):
            return ''
        return value
    except ValueError:
        return ''


def _safe_payload(value):
    if any(_private(v) for v in _strings(value)):
        raise HTTPException(409, 'Пилот не передаёт персональные данные или VIN/FRAME')
    if len(json.dumps(value, ensure_ascii=False).encode()) > 180000:
        raise HTTPException(409, 'Полный контекст слишком велик для пилота; не сокращаем правила или факты')


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _transaction(db):
    if db.get_bind().dialect.name == 'sqlite':
        db.execute(text('BEGIN IMMEDIATE'))


def _lock_review(db, item_id):
    return db.scalar(select(Review).where(Review.id == item_id).with_for_update()
                     .execution_options(populate_existing=True))


def _locked_setting(db, key):
    return db.scalar(select(Setting).where(Setting.key == key).with_for_update()
                     .execution_options(populate_existing=True))


def _context(db, review, store_id, audience):
    if not review or review.wb_account_id != store_id:
        raise HTTPException(404, 'Выбранное обращение не найдено')
    actual = 'questions' if review.marketplace.endswith('_question') else 'reviews'
    store = db.get(StoreProfile, store_id, populate_existing=True)
    if (actual != audience or not store or not db.get(Account, store_id)
            or store.provider != review.marketplace.removesuffix('_question')
            or review.marketplace not in ('wb', 'ozon', 'yandex', 'wb_question')):
        raise HTTPException(409, BOUND)
    if (review.is_answered or review.existing_answer or review.status not in ('unanswered', 'manual_review', 'draft_ready')
            or review.risk != 'NORMAL' or review.safety_critical or review.manual
            or (review.sections or {}).get('_context_pending')
            or db.scalar(select(Publication.id).where(Publication.review_id == review.id))):
        raise HTTPException(409, 'Обращение уже обрабатывается, отправлено или требует особой ручной проверки')
    draft = db.scalar(select(Draft).where(Draft.review_id == review.id).with_for_update()
                      .execution_options(populate_existing=True))
    product = db.get(Product, review.product_id, populate_existing=True)
    if not product or product.marketplace != store.provider or not review.wb_review_id or not buyer_message(review).strip():
        raise HTTPException(409, 'Нужны текст обращения и карточка товара')
    if audience == 'questions':
        from .fitment_catalog import vehicle_identifiers, oem_numbers
        if vehicle_identifiers(buyer_message(review)) or oem_numbers(buyer_message(review)):
            # An external specialist cannot attest the protected catalog lookup.
            raise HTTPException(409, 'Подбор по VIN/FRAME или OEM остаётся в защищённом каталоге')
    from .services import matching_owner_rules, review_verified_facts, trusted_product_facts, owner_business_facts
    from .rule_execution import verification_key
    rules = matching_owner_rules(db, product, for_questions=audience == 'questions')
    facts = (trusted_product_facts(db, product) + owner_business_facts(product, rules)
             if audience == 'questions' else review_verified_facts(db, review, product, rules))
    public_context = {
        'item_id': review.id, 'store_id': store_id, 'audience': audience, 'marketplace': review.marketplace,
        'message': buyer_message(review), 'rating': review.rating,
        'draft_id': draft.id if draft else None, 'revision': draft.revision if draft else None,
        'previous_text': draft.text if draft else '',
        'product': {k: str(getattr(product, k, None) or '') for k in ('id', 'name', 'brand', 'category', 'part_number')},
        'owner_rules': rules,
        'evidence': [{'text': f.get('text', ''), 'source': _public_source(f.get('source'))} for f in facts],
    }
    _safe_payload(public_context)
    # Exact raw input + full ordered rules/facts + exact revision. Include
    # account identity privately; never return it or its credential hash.
    key = _digest([PREFIX, account_identity(db, store), review.id, review.wb_review_id,
                   review.product_id, review.marketplace, review.sections, review.status,
                   public_context, {'model': draft.model, 'quality': draft.quality} if draft else None,
                   verification_key(public_context['previous_text'], review, product, rules, facts)])
    return public_context, key


def _lease_key(lease_id): return PREFIX + 'lease:' + lease_id


def _active_key(item_id): return PREFIX + 'active:' + item_id


def _audit(db, state, event, role):
    # Audit within the same transaction. No tokens, source text, or owner
    # cookies in the audit. Principal names were declared by owner, not vendor.
    principal = state['owner'] if role == 'owner' else state[role + '_principal']
    db.add(Activity(user_id=principal if role == 'owner' else 'external:' + principal,
        username=principal, method='POST', path='/external-answer-intake/' + event, status=200,
        entity_type='external_answer', entity_id=state['item_id'],
        details={'event': event, 'lease_id': state['lease_id'], 'store_id': state['store_id'],
                 'audience': state['audience'], 'role': role, 'assurance': 'owner_session' if role == 'owner' else 'role_capability',
                 'input_key': state['input_key'], 'candidate_key': state.get('candidate_key'),
                 'status': state['status'], 'publication_allowed': False}))


def _selection_context(db, selected_store, body, activation):
    if selected_store != body.store_id:
        raise HTTPException(404, 'Выберите магазин')
    review = _lock_review(db, body.item_id)
    context, key = _context(db, review, body.store_id, body.audience)
    if (context['draft_id'], context['revision']) != (body.draft_id, body.revision):
        raise HTTPException(409, BOUND)
    return review, context, _digest([activation, key])


def preview(db, selected_store, body):
    _transaction(db)
    activation = _epoch(_feature_row(db))
    _, context, key = _selection_context(db, selected_store, body, activation)
    db.commit()  # release locks before the HTTP middleware appends its audit row
    # Owner must inspect the exact proposed payload, not just approve an
    # aggregate or assert that all items are anonymous.
    return {'context': context, 'input_key': key, 'public_safe_confirmation_required': True,
            'publication_allowed': False}


def create(db, owner_id, selected_store, body):
    _transaction(db)
    activation = _epoch(_feature_row(db))
    roles = [body.author_principal.strip(), body.reviewer_principal.strip()]
    if (not all(roles) or roles[0].casefold() == roles[1].casefold()
            or any(not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', r) for r in roles)):
        raise HTTPException(422, 'Автор и проверяющий должны быть двумя разными участниками')
    review, context, key = _selection_context(db, selected_store, body, activation)
    if body.public_safe is not True or body.approved_input_key != key:
        raise HTTPException(409, 'Владелец должен подтвердить именно выданный безопасный контекст.')
    current = _locked_setting(db, _active_key(body.item_id))
    if current:
        previous = _locked_setting(db, _lease_key(current.value['lease_id']))
        if (previous and previous.value.get('activation') == activation
                and previous.value['expires_at'] > time.time() and previous.value['status'] not in TERMINAL):
            raise HTTPException(409, 'Действующее задание уже выдано')
    lease_id = uuid4().hex
    author, reviewer = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    state = {'lease_id': lease_id, 'item_id': review.id, 'store_id': body.store_id, 'audience': body.audience,
             'owner': owner_id, 'status': 'author_pending', 'created_at': now(), 'expires_at': time.time() + LEASE_SECONDS,
             'activation': activation, 'owner_public_safe': True,
             'input_key': key, 'draft_id': context['draft_id'], 'revision': context['revision'],
             'author_principal': roles[0], 'reviewer_principal': roles[1],
             'author_hash': _token_digest(author), 'reviewer_hash': _token_digest(reviewer)}
    db.add(Setting(key=_lease_key(lease_id), value=state))
    if current: current.value = {'lease_id': lease_id}
    else: db.add(Setting(key=_active_key(review.id), value={'lease_id': lease_id}))
    _audit(db, state, 'selected', 'owner')
    db.commit()
    # Returned exactly once to the owner, who distributes separately.
    return {**_view(state), 'author_capability': author, 'reviewer_capability': reviewer}


def _view(state):
    return {k: state[k] for k in ('lease_id', 'item_id', 'store_id', 'audience', 'status', 'created_at', 'expires_at',
            'input_key', 'draft_id', 'revision', 'author_principal', 'reviewer_principal') if k in state} | {
        'candidate': state.get('candidate'), 'candidate_key': state.get('candidate_key'),
        'external_verdict': state.get('external_verdict'), 'assurance': 'role_capability_only',
        'publication_allowed': False, 'local_verification_required': True}


def _load(db, lease_id, *, role=None, token=None, owner_id=None):
    _transaction(db)
    activation_row = _feature_row(db)
    if role: _epoch(activation_row)
    if not re.fullmatch(r'[0-9a-f]{32}', lease_id):
        raise HTTPException(404, 'Задание не найдено')
    snapshot = db.get(Setting, _lease_key(lease_id))
    if not snapshot:
        raise HTTPException(404, 'Задание не найдено')
    # Serialize on activation, review, then lease, as creation does.
    review = _lock_review(db, snapshot.value['item_id'])
    row = _locked_setting(db, _lease_key(lease_id))
    state = row.value
    if role:
        if not isinstance(token, str) or not 1 <= len(token) <= 128 or not secrets.compare_digest(
                state[role + '_hash'], _token_digest(token)):
            raise HTTPException(404, 'Задание не найдено')
    elif state['owner'] != owner_id:
        raise HTTPException(404, 'Задание не найдено')
    return row, state, review, activation_row


def _fresh(db, state, review, activation_row):
    activation = _epoch(activation_row)
    current = db.get(Setting, _active_key(state['item_id']), populate_existing=True)
    owner = db.get(User, state['owner'], populate_existing=True)
    if (not current or current.value.get('lease_id') != state['lease_id']
            or not owner or not owner.enabled or owner.role != 'owner'
            or state.get('activation') != activation or state.get('owner_public_safe') is not True
            or state['expires_at'] <= time.time() or state['status'] == 'revoked'):
        raise HTTPException(409, BOUND)
    context, key = _context(db, review, state['store_id'], state['audience'])
    if _digest([activation, key]) != state['input_key']:
        raise HTTPException(409, BOUND)
    if state.get('candidate_key') and state['candidate_key'] != _candidate_key(state, state.get('candidate')):
        raise HTTPException(409, BOUND)
    verdict = state.get('external_verdict')
    if verdict and (verdict.get('input_key') != state['input_key'] or verdict.get('candidate_key') != state.get('candidate_key')
                    or verdict.get('reviewer_principal') != state['reviewer_principal']):
        raise HTTPException(409, BOUND)
    return context


def context(db, lease_id, role, token):
    row, state, review, activation = _load(db, lease_id, role=role, token=token)
    expected = 'author_pending' if role == 'author' else 'review_pending'
    if state['status'] != expected: raise HTTPException(409, 'Этап уже завершён или не начат')
    fresh = _fresh(db, state, review, activation)
    db.commit()
    return {'context': fresh, 'input_key': state['input_key'], 'lease_id': lease_id,
            'role': role, 'expires_at': state['expires_at'], 'publication_allowed': False,
            **({'candidate': state['candidate'], 'candidate_key': state['candidate_key']} if role == 'reviewer' else {})}


def _candidate_key(state, candidate):
    return _digest([state['lease_id'], state['input_key'], candidate, state['author_principal']])


def submit(db, lease_id, token, body):
    row, state, review, activation = _load(db, lease_id, role='author', token=token)
    _fresh(db, state, review, activation)
    if state['status'] != 'author_pending' or body.input_key != state['input_key']:
        raise HTTPException(409, BOUND)
    _safe_payload({'answer': body.text, 'citations': body.citations})
    if validate_reply(body.text) != body.text:
        raise HTTPException(422, 'Отправьте точный обычный текст без разметки')
    if any(_public_source(link) != link or not link.startswith('https://') for link in body.citations):
        raise HTTPException(422, 'Допустимы только безопасные HTTPS-ссылки без секретных параметров')
    candidate = {'text': body.text, 'claimed_citations': body.citations, 'citations_verified': False}
    key = _candidate_key(state, candidate)
    state = {**state, 'status': 'review_pending', 'candidate': candidate, 'candidate_key': key, 'submitted_at': now()}
    row.value = state
    _audit(db, state, 'candidate', 'author')
    db.commit()
    return {'lease_id': lease_id, 'candidate_key': key, 'status': state['status'], 'publication_allowed': False}


def check(db, lease_id, token, body):
    row, state, review, activation = _load(db, lease_id, role='reviewer', token=token)
    _fresh(db, state, review, activation)
    if (state['status'] != 'review_pending' or body.input_key != state['input_key']
            or state.get('candidate_key') != _candidate_key(state, state.get('candidate'))
            or body.candidate_key != state.get('candidate_key')):
        raise HTTPException(409, BOUND)
    _safe_payload({'issues': body.issues})
    checks = {k: getattr(body, k) for k in CHECKS}
    clear = all(checks.values())
    if clear == bool(body.issues):
        raise HTTPException(422, 'Укажите замечания при отклонении и не указывайте при положительном заключении')
    verdict = {'checks': checks, 'issues': body.issues, 'input_key': state['input_key'], 'candidate_key': state['candidate_key'],
               'reviewer_principal': state['reviewer_principal'], 'checked_at': now(),
               'assurance': 'role_capability_only', 'provider_model_verified': False}
    state = {**state, 'status': 'checked_quarantine' if clear else 'rejected_quarantine', 'external_verdict': verdict}
    row.value = state
    _audit(db, state, 'external_verdict', 'reviewer')
    db.commit()
    return {'lease_id': lease_id, 'status': state['status'], 'publication_allowed': False}


def inspect(db, owner_id, lease_id):
    row, state, review, activation = _load(db, lease_id, owner_id=owner_id)
    try: _fresh(db, state, review, activation)
    except HTTPException: fresh = False
    else: fresh = True
    db.commit()
    return {**_view(state), 'context_current': fresh}


def revoke(db, owner_id, lease_id):
    row, state, _, _ = _load(db, lease_id, owner_id=owner_id)
    if state['status'] == 'revoked': raise HTTPException(409, 'Задание уже отозвано')
    state = {**state, 'status': 'revoked', 'revoked_at': now()}
    row.value = state
    _audit(db, state, 'revoked', 'owner')
    db.commit()
    return _view(state)
