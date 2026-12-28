from datetime import datetime, timezone
import re
import sqlite3
from sqlalchemy import create_engine, event, String, Text, Integer, Boolean, JSON, ForeignKey, UniqueConstraint, Float, Computed, Index
from .draft_flags import DraftFlag
from .catalog_lookup_sql import brand_lookup_key, article_lookup_key
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.dialects.postgresql import JSONB
from .config import DATABASE, DATABASE_URL


def now():
    return datetime.now(timezone.utc).isoformat()


class Base(DeclarativeBase):
    pass


IS_SQLITE = DATABASE_URL.startswith('sqlite:')
engine = create_engine(DATABASE_URL, connect_args={'check_same_thread': False, 'timeout': 30} if IS_SQLITE else {'connect_timeout': 15}, pool_pre_ping=True)


@event.listens_for(Engine, 'connect')
def register_sqlite_casefold(connection, _):
    # Every SQLite engine serving application queries needs this deterministic
    # SQL function, including independently constructed/test engines.
    # Do not change connection pragmas or PostgreSQL connections here.
    if isinstance(connection, sqlite3.Connection):
        connection.create_function('unicode_casefold', 1, lambda value: str(value or '').casefold(), deterministic=True)


@event.listens_for(engine, 'connect')
def pragmas(connection, _):
    if not IS_SQLITE:
        return
    # SQLite's built-in lower() only handles ASCII. Review topics contain Cyrillic.
    connection.create_function('unicode_dislike', 1, lambda value: int(bool(re.search(r'(?<!\w)не\s+понрав', str(value or '').casefold()))), deterministic=True)
    connection.create_function('unicode_no_effect', 1, lambda value: int(bool(re.search(r'(?<!\w)не\s+(?:помог|работает|отмыл|очищает|очистил)', str(value or '').casefold()))), deterministic=True)
    connection.execute('PRAGMA foreign_keys=ON')
    connection.execute('PRAGMA journal_mode=WAL')
    # Prefer durability over a small write-speed gain. FULL makes SQLite wait
    # until committed WAL frames reach durable storage before reporting success.
    connection.execute('PRAGMA synchronous=FULL')
    connection.execute('PRAGMA wal_autocheckpoint=250')
    connection.execute('PRAGMA journal_size_limit=33554432')
    connection.execute('PRAGMA busy_timeout=30000')


Session = sessionmaker(engine, expire_on_commit=False)


class Setting(Base):
    __tablename__ = 'app_settings'
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class Account(Base):
    __tablename__ = 'wb_accounts'
    id: Mapped[str] = mapped_column(String, primary_key=True, default='owner')
    encrypted_token: Mapped[str] = mapped_column(Text)


class StoreProfile(Base):
    __tablename__ = 'store_profiles'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    provider: Mapped[str] = mapped_column(String, default='wb')
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[str] = mapped_column(String, default=now)


class User(Base):
    __tablename__ = 'users'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    username: Mapped[str] = mapped_column(String, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String, default='member')
    position: Mapped[str] = mapped_column(String, default='Менеджер WB')
    permissions: Mapped[list] = mapped_column(JSON, default=list)
    store_ids: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[str] = mapped_column(String, default=now)


class RegistrationRequest(Base):
    __tablename__ = 'registration_requests'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    username: Mapped[str] = mapped_column(String, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(Text)
    receipt_hash: Mapped[str] = mapped_column(String, unique=True)
    status: Mapped[str] = mapped_column(String, default='pending')
    created_at: Mapped[str] = mapped_column(String, default=now)
    reviewed_at: Mapped[str] = mapped_column(String, default='')
    reviewed_by: Mapped[str] = mapped_column(String, default='')


class TeamInvite(Base):
    __tablename__ = 'team_invites'
    token_hash: Mapped[str] = mapped_column(String, primary_key=True)
    position: Mapped[str] = mapped_column(String)
    store_ids: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, default=now)
    expires: Mapped[int] = mapped_column(Integer)
    used_by: Mapped[str] = mapped_column(String, default='')


class LoginSession(Base):
    __tablename__ = 'sessions'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    expires: Mapped[int] = mapped_column(Integer)
    csrf: Mapped[str] = mapped_column(String)
    user_id: Mapped[str] = mapped_column(String, default='owner')


class Activity(Base):
    __tablename__ = 'user_activity'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[str] = mapped_column(String, default=now)
    user_id: Mapped[str] = mapped_column(String)
    username: Mapped[str] = mapped_column(String)
    method: Mapped[str] = mapped_column(String)
    path: Mapped[str] = mapped_column(String)
    status: Mapped[int] = mapped_column(Integer)
    entity_type: Mapped[str] = mapped_column(String, default='')
    entity_id: Mapped[str] = mapped_column(String, default='')
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class Product(Base):
    __tablename__ = 'products'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    brand: Mapped[str] = mapped_column(String, default='')
    category: Mapped[str] = mapped_column(String, default='')
    image_url: Mapped[str] = mapped_column(String, default='')
    part_number: Mapped[str] = mapped_column(String, default='')
    facts: Mapped[list] = mapped_column(JSON, default=list)
    marketplace: Mapped[str] = mapped_column(String, default='wb')
    __table_args__ = (
        Index('ix_products_brand_article_lookup',brand_lookup_key(brand),article_lookup_key(part_number)),
        Index('ix_products_legacy_brand_lookup',brand_lookup_key(brand),
            postgresql_where=part_number=='',sqlite_where=part_number==''),
    )


class Review(Base):
    __tablename__ = 'reviews'
    __table_args__ = (UniqueConstraint('wb_account_id', 'wb_review_id'),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    wb_account_id: Mapped[str] = mapped_column(String, default='owner')
    wb_review_id: Mapped[str] = mapped_column(String)
    product_id: Mapped[str] = mapped_column(ForeignKey('products.id'))
    rating: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    sections: Mapped[dict] = mapped_column(JSON, default=dict, server_default='{}')
    created_at: Mapped[str] = mapped_column(String, default=now)
    is_answered: Mapped[bool] = mapped_column(Boolean, default=False)
    received_at: Mapped[str] = mapped_column(String, default=now, server_default='', index=True)
    existing_answer: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String, default='unanswered')
    risk: Mapped[str] = mapped_column(String, default='NORMAL')
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    safety_critical: Mapped[bool] = mapped_column(Boolean, default=False)
    topics: Mapped[list] = mapped_column(JSON, default=list)
    marketplace: Mapped[str] = mapped_column(String, default='wb')


class Draft(Base):
    __tablename__ = 'generated_answers'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    review_id: Mapped[str] = mapped_column(ForeignKey('reviews.id'), unique=True)
    text: Mapped[str] = mapped_column(Text)
    original: Mapped[str] = mapped_column(Text)
    edits: Mapped[list] = mapped_column(JSON, default=list)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    model: Mapped[str] = mapped_column(String, default='rules-v1')
    prompt_version: Mapped[str] = mapped_column(String, default='1.0')
    quality: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), 'postgresql'), default=dict)
    quality_passed: Mapped[bool | None] = mapped_column(Boolean, Computed(DraftFlag('passed')), nullable=True)
    quality_technical: Mapped[bool] = mapped_column(Boolean, Computed(DraftFlag('technical')))
    quality_pending: Mapped[bool] = mapped_column(Boolean, Computed(DraftFlag('pending')))
    quality_attention: Mapped[bool] = mapped_column(Boolean, Computed(DraftFlag('attention')))
    created_by: Mapped[str] = mapped_column(String, default='')
    updated_by: Mapped[str] = mapped_column(String, default='')


class Notification(Base):
    __tablename__ = 'notifications'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    message: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String, default='info')
    user_id: Mapped[str] = mapped_column(String, default='')
    store_id: Mapped[str] = mapped_column(String, default='')
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    telegram_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[str] = mapped_column(String, default=now)


class Action(Base):
    __tablename__ = 'actions'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String, default='pending')
    created_at: Mapped[str] = mapped_column(String, default=now)
    result: Mapped[dict] = mapped_column(JSON, default=dict)


class Publication(Base):
    __tablename__ = 'publication_jobs'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    review_id: Mapped[str] = mapped_column(ForeignKey('reviews.id'), unique=True)
    action_id: Mapped[str] = mapped_column(String)
    scheduled_job_id: Mapped[str] = mapped_column(String, default='', server_default='', index=True)
    status: Mapped[str] = mapped_column(String)
    confirmed_at: Mapped[str] = mapped_column(String, default='', server_default='', index=True)


class Memory(Base):
    __tablename__ = 'memories'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String, default='GLOBAL_RULE')
    scope: Mapped[str] = mapped_column(String, default='global')
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class Conversation(Base):
    __tablename__ = 'conversations'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String, default='Новый разговор')
    context: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[str] = mapped_column(Text, default='')


class Message(Base):
    __tablename__ = 'messages'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey('conversations.id', ondelete='CASCADE'))
    role: Mapped[str] = mapped_column(String)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, default=now)


class Audit(Base):
    __tablename__ = 'network_audit'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[str] = mapped_column(String, default=now)
    provider: Mapped[str] = mapped_column(String)
    host: Mapped[str] = mapped_column(String)
    operation: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)


class ToolCall(Base):
    __tablename__ = 'tool_calls'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    timestamp: Mapped[str] = mapped_column(String, default=now)


class CatalogSource(Base):
    __tablename__ = 'catalog_sources'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)


class FitmentImport(Base):
    __tablename__ = 'fitment_imports'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    store_id: Mapped[str] = mapped_column(String, index=True)
    source: Mapped[str] = mapped_column(String)
    digest: Mapped[str] = mapped_column(String)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    complete: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    rows: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[str] = mapped_column(String, default=now)


class StoreListing(Base):
    __tablename__ = 'store_listings'
    store_id: Mapped[str] = mapped_column(String, primary_key=True)
    product_id: Mapped[str] = mapped_column(String, primary_key=True)
    seen_at: Mapped[str] = mapped_column(String, default=now)


class CatalogPart(Base):
    __tablename__ = 'catalog_parts'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey('catalog_sources.id'))
    brand: Mapped[str] = mapped_column(String)
    part_number: Mapped[str] = mapped_column(String)
    product_id: Mapped[str] = mapped_column(String, default='')
    category: Mapped[str] = mapped_column(String, default='')


class OE(Base):
    __tablename__ = 'part_oe_numbers'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    part_id: Mapped[str] = mapped_column(ForeignKey('catalog_parts.id'))
    number: Mapped[str] = mapped_column(String)


class Cross(Base):
    __tablename__ = 'part_crosses'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    part_id: Mapped[str] = mapped_column(ForeignKey('catalog_parts.id'))
    number: Mapped[str] = mapped_column(String)


class Application(Base):
    __tablename__ = 'part_applications'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    part_id: Mapped[str] = mapped_column(ForeignKey('catalog_parts.id'))
    data: Mapped[dict] = mapped_column(JSON)
    verified_at: Mapped[str] = mapped_column(String, default=now)


class CatalogImport(Base):
    __tablename__ = 'catalog_imports'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(String)
    rows: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String, unique=True)
    created_at: Mapped[str] = mapped_column(String, default=now)


class Vehicle(Base):
    __tablename__ = 'vehicles'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    profile: Mapped[dict] = mapped_column(JSON)


class VinSession(Base):
    __tablename__ = 'vin_sessions'
    vin_hash: Mapped[str] = mapped_column(String, primary_key=True)
    vin_mask: Mapped[str] = mapped_column(String)
    vehicle_id: Mapped[str] = mapped_column(ForeignKey('vehicles.id'))


class BrandPreference(Base):
    __tablename__ = 'brand_preferences'
    brand: Mapped[str] = mapped_column(String, primary_key=True)
    category: Mapped[str] = mapped_column(String, default='')
    priority: Mapped[int] = mapped_column(Integer, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class CompatibilityCheck(Base):
    __tablename__ = 'compatibility_checks'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    result: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String, default=now)


class GenerationClaim(Base):
    __tablename__ = 'generation_claims'
    review_id: Mapped[str] = mapped_column(String, primary_key=True)
    token: Mapped[str] = mapped_column(String)
    expires_at: Mapped[float] = mapped_column(Float)


class GenerationOutcome(Base):
    __tablename__ = 'generation_outcomes'
    job_id: Mapped[str] = mapped_column(String, primary_key=True)
    review_id: Mapped[str] = mapped_column(String, primary_key=True)
    attention: Mapped[bool] = mapped_column(Boolean, default=False)
    category: Mapped[str] = mapped_column(String, default='generated', server_default='generated')
    created_at: Mapped[str] = mapped_column(String, default=now, server_default='', index=True)


class Job(Base):
    __tablename__ = 'jobs'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default='queued')
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[str] = mapped_column(String, default=now)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=2)


class EditorialGateActivation(Base):
    """Append-only opt-in record; missing configuration cannot silently reopen sends."""
    __tablename__ = 'editorial_gate_activations'
    __table_args__ = (UniqueConstraint('store_id','release_sha'),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    store_id: Mapped[str] = mapped_column(String,index=True)
    marketplace: Mapped[str] = mapped_column(String)
    owner_id: Mapped[str] = mapped_column(String)
    version: Mapped[str] = mapped_column(String)
    release_sha: Mapped[str] = mapped_column(String)
    authorized_at: Mapped[str] = mapped_column(String)


class EditorialAuditReceipt(Base):
    """Append-only proof for one exact draft revision/context; not send consent."""
    __tablename__ = 'editorial_audit_receipts'
    __table_args__ = (UniqueConstraint('draft_id','revision','input_key'),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    review_id: Mapped[str] = mapped_column(String, index=True)
    account_id: Mapped[str] = mapped_column(String)
    marketplace: Mapped[str] = mapped_column(String)
    draft_id: Mapped[str] = mapped_column(String, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    input_key: Mapped[str] = mapped_column(String)
    audit_job_id: Mapped[str] = mapped_column(String)
    proof: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String, default=now)


class VerifiedReplyText(Base):
    __tablename__ = 'verified_reply_texts'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, default=now)


class VerifiedReplyContext(Base):
    __tablename__ = 'verified_reply_contexts'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    template_id: Mapped[str] = mapped_column(ForeignKey('verified_reply_texts.id'), index=True)
    context_key: Mapped[str] = mapped_column(String, index=True)
    kind: Mapped[str] = mapped_column(String, index=True)
    verdict: Mapped[dict] = mapped_column(JSON, default=dict)
    presentation: Mapped[list] = mapped_column(JSON, default=list)
    source_review_id: Mapped[str] = mapped_column(String, default='')
    source_marketplace: Mapped[str] = mapped_column(String, default='')
    verified_at: Mapped[float] = mapped_column(Float, default=0)


class ReviewLibraryAuditRow(Base):
    __tablename__ = 'review_library_audit_rows'
    job_id: Mapped[str] = mapped_column(ForeignKey('jobs.id', ondelete='CASCADE'), primary_key=True)
    review_id: Mapped[str] = mapped_column(ForeignKey('reviews.id', ondelete='CASCADE'), primary_key=True)
    status: Mapped[str] = mapped_column(String, index=True)
    input_key: Mapped[str] = mapped_column(String, default='')
    template_id: Mapped[str] = mapped_column(String, default='')
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    retry_at: Mapped[float] = mapped_column(Float, default=0, index=True)
    issues: Mapped[list] = mapped_column(JSON, default=list)
    verification_progress: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default=now)


def setting(db, key, default=None):
    row = db.get(Setting, key)
    return row.value if row else default


def set_setting(db, key, value):
    if key in ('test_mode','editorial_action_cards_enabled','automation_schedule','safe_mode','assistant_enabled'):
        from .ozon_candidate_provenance import note_mode_write
        note_mode_write(db,key,value)
    db.merge(Setting(key=key, value=value))


def public(row):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}
