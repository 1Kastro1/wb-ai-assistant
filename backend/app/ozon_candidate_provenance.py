"""One-shot TEST-only candidate origin ledger. Not a publication or learning permit.

The private Setting is not a draft annotation: deleting/rewriting a draft or
receipt does not reopen enrollment. No recheck path can create a seal.
"""
import asyncio
import json
import os
from datetime import datetime, timezone
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import select
from uuid import uuid4
from sqlalchemy.orm import sessionmaker

from . import config as appconfig
from .db import Account, Draft, Review, Setting, StoreProfile
from .live_canary import (HEXSHA, LICENSES, RELEASE, digest, fingerprint,
                          new_review, provider_time, utc)
from .publication_reconciliation import account_identity

KEY = 'ozon-candidate-provenance-v1'
MODE_EPOCH = 'ozon-candidate-provenance-mode-epoch-v1'
MODE_KEYS = ('test_mode','editorial_action_cards_enabled','automation_schedule','safe_mode','assistant_enabled')
MODE = 'I_EXPLICITLY_AUTHORIZE_ONE_TEST_CANDIDATE'
# A process cannot retrospectively enroll reviews that predate its startup.
# Restart conservatively reduces eligibility; it never reopens the ledger.
STARTED = datetime.now(timezone.utc)
_capture = ContextVar('ozon_phase1_candidate_origin', default=None)
FENCE_ROOT = appconfig.DATA / 'ozon-candidate-provenance-v1'


@contextmanager
def capture(claim,bind=None):
    token = _capture.set({'attempts':0,'first':None,'proofs':{},'claim':claim,'bind':bind} if claim else None)
    try:
        yield
    finally:
        _capture.reset(token)


def note_model_request(phase, body):
    captured = _capture.get()
    if captured is None or phase not in ('REPLY_CANDIDATE','STANDARD'):
        return
    captured['attempts'] += 1
    if (captured['attempts'] == 1 and phase == 'REPLY_CANDIDATE' and body.get('model') == appconfig.MODEL
            and dispatch_allowed(captured.get('claim'),captured.get('bind'))):
        captured['first'] = fingerprint(body)


def note_model_response(phase, body, content, actual_model):
    # Only ordinary actual successful model responses. No raw prompt or
    # response leaves this function or is stored by the provenance layer.
    captured = _capture.get()
    if (captured is None or captured['attempts'] != 1 or phase != 'REPLY_CANDIDATE'
            or captured['first'] != fingerprint(body) or body.get('model') != appconfig.MODEL
            or actual_model != body.get('model')):
        return
    if not isinstance(content, str) or not content.strip():
        return
    values = [content.strip()]
    if phase == 'REPLY_CANDIDATE':
        try:
            payload = json.loads(content)
            if set(payload) != {'variants'} or not isinstance(payload['variants'], list):
                return
            values = payload['variants']
        except (ValueError,TypeError,AttributeError):
            if content.lstrip().startswith(('{','[','```')):
                return
    proof = (fingerprint(body), digest(content))
    for value in values:
        if isinstance(value, str) and value.strip():
            captured['proofs'].setdefault(digest(value.strip()), set()).add(proof)


def candidate_origin(value):
    captured = _capture.get()
    proofs = captured['proofs'].get(digest(value), set()) if captured is not None and captured['attempts']==1 else set()
    return next(iter(proofs)) if len(proofs) == 1 else None


def config():
    if os.environ.get('WB_OZON_TEST_CANDIDATE_ONLY') != MODE:
        return None
    try:
        release = os.environ.get('WB_RELEASE_SHA', '')
        cutoff = os.environ.get('WB_OZON_TEST_CANDIDATE_SINCE', '')
        models = json.loads(os.environ.get('WB_OZON_TEST_CANDIDATE_MODELS', '{}'))
        names = {appconfig.MODEL}
        if appconfig.SUPERVISOR_MODEL:
            names.add(appconfig.SUPERVISOR_MODEL)
        if not RELEASE.fullmatch(release) or utc(cutoff) > datetime.now(timezone.utc) or set(models) != names:
            return None
        for model, p in models.items():
            if (':' not in model or '/' in model or 'cloud' in model.casefold()
                    or model.casefold().split(':')[0] == 'qwen2.5' and model.casefold().split(':')[-1].startswith('3b')
                    or not isinstance(p, dict) or set(p) != {'digest', 'license'}
                    or p['license'] not in LICENSES or not isinstance(p['digest'], str)
                    or not HEXSHA.fullmatch(p['digest'])):
                return None
        return {'release': release, 'cutoff': cutoff, 'models': models, 'primary': appconfig.MODEL}
    except (ValueError, TypeError, AttributeError):
        return None


def disarmed(db):
    from .live_canary import enabled as v1_enabled
    from .pending_canary import fence_exists
    def current(key, default=None):
        row = db.get(Setting, key, populate_existing=True)
        return row.value if row else default
    schedule = current('automation_schedule', {})
    markets = schedule.get('publication_markets') if isinstance(schedule, dict) else None
    return (not appconfig.REAL_PUBLISH and not v1_enabled() and not fence_exists(db)
            and current('test_mode', False) is True
            and current('editorial_action_cards_enabled', False) is False
            and current('assistant_enabled', True) is True
            and isinstance(schedule, dict) and schedule.get('publication_enabled') is False
            and isinstance(markets, dict) and set(markets) == {'wb', 'ozon', 'yandex'}
            and all(value is False for value in markets.values()))


def _mode_projection(key, value):
    if key in ('test_mode','safe_mode','assistant_enabled'):
        return value is True
    if key == 'editorial_action_cards_enabled':
        return value is False
    if not isinstance(value,dict):
        return False,False,False,False,False
    markets=value.get('publication_markets')
    return (value.get('publication_enabled') is False,
            isinstance(markets,dict) and set(markets)=={'wb','ozon','yandex'},
            *(isinstance(markets,dict) and markets.get(market) is False for market in ('wb','ozon','yandex')))


def _epoch_insert(db, *, change):
    dialect=db.get_bind().dialect.name
    if dialect=='postgresql':
        from sqlalchemy.dialects.postgresql import insert
    elif dialect=='sqlite':
        from sqlalchemy.dialects.sqlite import insert
    else:
        return
    statement=insert(Setting).values(key=MODE_EPOCH,value={'epoch':uuid4().hex})
    db.execute(statement.on_conflict_do_update(index_elements=['key'],set_={'value':statement.excluded.value})
               if change else statement.on_conflict_do_nothing(index_elements=['key']))


def mode_epoch(db, *, locked=False):
    query=select(Setting.value).where(Setting.key==MODE_EPOCH)
    value=db.scalar(query.with_for_update() if locked else query)
    return value.get('epoch') if isinstance(value,dict) else None


def note_mode_write(db,key,value):
    # The supported setting writers share this path. Ignore unrelated
    # scheduler timestamps and make no default writes without phase1 opt-in.
    if key not in MODE_KEYS or (os.environ.get('WB_OZON_TEST_CANDIDATE_ONLY')!=MODE and not _read_marker('enrolled')):
        return
    old=db.scalar(select(Setting.value).where(Setting.key==key).with_for_update())
    if _mode_projection(key,old)!=_mode_projection(key,value):
        _epoch_insert(db,change=True)


def dispatch_allowed(claim, bind):
    # Fresh short read at the actual first candidate dispatch, never a lock
    # across inference. Ordinary drafting still runs if provenance is denied.
    if not isinstance(claim,dict) or bind is None:
        return False
    try:
        cfg=config()
        with sessionmaker(bind=getattr(bind,'engine',bind),expire_on_commit=False)() as tx:
            row=tx.get(Setting,KEY)
            return bool(cfg and disarmed(tx) and row and row.value==claim
                        and claim.get('state')=='claimed' and claim.get('config')==fingerprint(cfg)
                        and claim.get('epoch') and claim['epoch']==mode_epoch(tx)
                        and _read_marker('claimed')==claim.get('receipt'))
    except Exception:
        return False


def receipt_key(review):
    return fingerprint([review.marketplace, review.wb_account_id, review.wb_review_id])


def receipt_input(review):
    return fingerprint([review.id, review.wb_account_id, receipt_key(review), review.product_id,
                        review.rating, review.text, review.sections, review.created_at,
                        review.received_at, review.risk, review.manual, review.safety_critical,
                        review.topics])


def connection(db, review):
    store = db.get(StoreProfile, review.wb_account_id, populate_existing=True)
    if not store or store.provider != 'ozon' or not db.get(Account, store.id, populate_existing=True):
        return None
    return fingerprint(account_identity(db, store))


def eligible(review, cfg):
    from .review_prompt_facets import complete_text_review
    return (review.marketplace == 'ozon' and new_review(review, cfg)
            and complete_text_review(review) and not (review.sections or {}).get('_context_pending')
            and bool(review.wb_review_id) and review.status == 'unanswered')



def _marker(name, value):
    if not hasattr(os, 'O_DIRECTORY'):
        return False
    try:
        # The Docker backend and worker share DATA, separate from postgres_data.
        # This one-shot fence survives an ordinary database-only restore.
        FENCE_ROOT.mkdir(mode=0o700, exist_ok=True)
        for directory in (FENCE_ROOT.parent, FENCE_ROOT):
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        fd = os.open(FENCE_ROOT / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'w') as stream:
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            fd = os.open(FENCE_ROOT, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return True
    except OSError:
        return False


def _read_marker(name):
    try:
        with (FENCE_ROOT / name).open('r') as stream:
            value = stream.read(129)
        return value if HEXSHA.fullmatch(value) else None
    except (OSError, UnicodeError):
        return None


def restore_snapshot(connection):
    # SQLite maintenance runs while ordinary jobs are quiescent.
    try:
        row=connection.execute('SELECT value FROM app_settings WHERE key=?',(KEY,)).fetchone()
        value=json.loads(row[0]) if row else {}
        receipts=[value.get('receipt'), *(value.get('receipts') or [])]
        sources=[value.get('source'), *(value.get('sources') or [])]
        return ({r for r in receipts if isinstance(r,str) and HEXSHA.fullmatch(r)},
                {r for r in sources if isinstance(r,str) and HEXSHA.fullmatch(r)})
    except (ValueError,TypeError,AttributeError):
        return set(),set()


def block_restore(connection, previous):
    receipts,sources=restore_snapshot(connection)
    receipts.update(previous[0]);sources.update(previous[1])
    if external:=_read_marker('enrolled'):
        receipts.add(external)
    if source:=_read_marker('source'):
        sources.add(source)
    tombstone={'state':'restore_blocked','receipts':sorted(receipts)}
    if sources:tombstone['sources']=sorted(sources)
    connection.execute('INSERT OR REPLACE INTO app_settings(key,value) VALUES(?,?)',
                       (KEY,json.dumps(tombstone)))


def enroll(db, review, *, explicit_provider_date, confirmed_absent):
    """Only invoked for an actual new row in the Ozon sync path, in its transaction."""
    cfg = config()
    if not cfg or review.marketplace != 'ozon' or not explicit_provider_date:
        return
    try:
        if provider_time(explicit_provider_date) < max(STARTED, utc(cfg['cutoff'])):
            return
    except (ValueError, TypeError, AttributeError, OverflowError):
        return
    if db.get(Setting, KEY):
        return
    # Burn the single slot even if this receipt cannot be approved. A later
    # delete/recreate or change in flags cannot turn it into a first ingress.
    db.flush()
    # Read eligibility and epoch under the same short mode/schedule/epoch
    # locks. A writer cannot commit a disarm transition between these reads.
    from .editorial_trial import locked_mode_values
    locked_mode_values(db)
    db.scalar(select(Setting).where(Setting.key=='automation_schedule').with_for_update().execution_options(populate_existing=True))
    _epoch_insert(db,change=False)
    epoch=mode_epoch(db,locked=True)
    if not epoch:
        return
    identity = connection(db, review)
    state = 'enrolled' if confirmed_absent is True and disarmed(db) and identity and eligible(review, cfg) else 'withheld'
    source=fingerprint(review.id)
    if not _marker('enrolled', receipt_key(review)) or not _marker('source',source):
        return
    values = {'state': state, 'receipt': receipt_key(review), 'source':source, 'input': receipt_input(review),
              'connection': identity, 'config': fingerprint(cfg),'epoch':epoch}
    dialect = db.get_bind().dialect.name
    if dialect == 'postgresql':
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == 'sqlite':
        from sqlalchemy.dialects.sqlite import insert
    else:
        return
    db.execute(insert(Setting).values(key=KEY, value=values).on_conflict_do_nothing(index_elements=['key']))


def lock(db):
    if db.get_bind().dialect.name == 'sqlite':
        from sqlalchemy import text
        db.execute(text("UPDATE app_settings SET value=value WHERE key=:key"), {'key': KEY})
    return db.scalar(select(Setting).where(Setting.key == KEY).with_for_update().execution_options(populate_existing=True))


def claim(db, review_id):
    """Durably consume first attempt before inference, even if ordinary route fails."""
    # Do not commit any caller-owned transaction. Existing generation claims
    # serialize ordinary work; this independent ledger survives their rollback.
    review = db.get(Review, review_id)
    if not review or review.marketplace != 'ozon' or not db.get(Setting, KEY, populate_existing=True):
        return None
    with sessionmaker(bind=db.get_bind(), expire_on_commit=False)() as tx:
        review = tx.get(Review, review_id)
        if not review or review.marketplace != 'ozon' or not tx.get(Setting, KEY):
            return None
        row = lock(tx)
        value = row.value if row else {}
        if value.get('state') != 'enrolled' or value.get('receipt') != receipt_key(review):
            return None
        cfg = config()
        allowed = (cfg and disarmed(tx) and eligible(review, cfg)
                   and value.get('config') == fingerprint(cfg)
                   and value.get('epoch') and value['epoch']==mode_epoch(tx)
                   and value.get('input') == receipt_input(review)
                   and value.get('connection') == connection(tx, review)
                   and not tx.scalar(select(Draft.id).where(Draft.review_id == review.id))
                   and _read_marker('enrolled') == value.get('receipt')
                   and _marker('claimed',value['receipt']))
        row.value = {**value, 'state': 'claimed' if allowed else 'withheld'}
        tx.commit()
        return dict(row.value) if allowed else None


async def attest():
    cfg = config()
    if not cfg:
        return None
    try:
        from .integrations import ollama
        tags = await asyncio.wait_for(ollama.health_check(), timeout=5)
        for name, proof in cfg['models'].items():
            matches = [m for m in tags.get('models', []) if isinstance(m, dict) and m.get('name') == name]
            if len(matches) != 1 or str(matches[0].get('digest', '')).removeprefix('sha256:') != proof['digest']:
                return None
        return cfg
    except Exception:
        return None


def context_key(review, product, rules, facts):
    from .rule_execution import verification_key
    return verification_key('', review, product, rules, facts)


def fresh_context(db, review_id):
    """Independent committed snapshot; no caller ORM identities or torn reads."""
    from sqlalchemy.orm import Session as ReadSession
    from .db import Product
    from .services import matching_owner_rules, review_verified_facts
    try:
        bind=db.get_bind()
        with getattr(bind,'engine',bind).connect() as conn:
            if conn.dialect.name=='postgresql':
                conn=conn.execution_options(isolation_level='REPEATABLE READ')
                conn.exec_driver_sql('SET TRANSACTION READ ONLY')
            elif conn.dialect.name=='sqlite':
                conn.exec_driver_sql('BEGIN')
            else:
                return None
            with ReadSession(bind=conn,autoflush=False,join_transaction_mode='rollback_only') as fresh:
                review=fresh.get(Review,review_id)
                product=fresh.get(Product,review.product_id) if review else None
                if not review or not product:
                    return None
                rules=matching_owner_rules(fresh,product)
                facts=review_verified_facts(fresh,review,product,rules)
                return receipt_input(review),context_key(review,product,rules,facts)
    except Exception:
        return None


def seal(db, draft, review, quality, claimed, before, after, candidate_sha,
         generation_context, origin):
    """Origin only. Never sets passed, rule proof, approval, permit or destination."""
    from .editorial_trial import claims
    from .services import matching_owner_rules, review_verified_facts
    from .db import Product
    if not (claimed and before and before == after == config() and disarmed(db)
            and eligible(review, before) and candidate_sha == digest(draft.text)
            and not claims(quality, draft.model) and draft.model == before['primary']
            and not quality.get('hybrid_generation') and not quality.get('confirmed_repair')
            and isinstance(origin,tuple) and len(origin)==2 and all(isinstance(v,str) and HEXSHA.fullmatch(v) for v in origin)
            and generation_context):
        return False
    timing = quality.get('timing') or {}
    requests = timing.get('model_requests') or {}
    phases = requests.get('by_phase') or {}
    if (timing.get('route') != 'model' or timing.get('route_detail') or timing.get('fallback_reason')
            or type(requests.get('responses')) is not int or requests['responses'] < 1
            or not any(type(phases.get(k)) is int and phases[k] > 0 for k in ('reply_candidate', 'generation'))):
        return False
    from .editorial_trial import locked_mode_values
    locked_mode_values(db)
    db.scalar(select(Setting).where(Setting.key == 'automation_schedule').with_for_update().execution_options(populate_existing=True))
    if not disarmed(db):
        return False
    # No inference under these locks; the immutable receipt and facts are
    # re-read before the ledger and draft commit in one transaction.
    current = db.scalar(select(Review).where(Review.id==review.id).with_for_update().execution_options(populate_existing=True))
    if not current or not eligible(current, before):
        return False
    row = lock(db)
    if not row or row.value != claimed or claimed.get('state') != 'claimed':
        return False
    if not claimed.get('epoch') or claimed['epoch']!=mode_epoch(db,locked=True):
        row.value={**claimed,'state':'withheld'}
        return False
    if (claimed.get('input') != receipt_input(review) or claimed.get('connection') != connection(db, review)
            or claimed.get('config') != fingerprint(before)
            or db.scalar(select(Draft.id).where(Draft.review_id == review.id))):
        return False
    product = db.scalar(select(Product).where(Product.id==review.product_id).with_for_update().execution_options(populate_existing=True))
    if not product:
        return False
    rules = matching_owner_rules(db, product)
    facts = review_verified_facts(db, review, product, rules)
    if (generation_context != context_key(review, product, rules, facts)
            or fresh_context(db,review.id)!=(claimed['input'],generation_context)):
        row.value={**claimed,'state':'withheld'}
        return False
    if (_read_marker('enrolled') != claimed['receipt'] or _read_marker('claimed') != claimed['receipt']
            or not _marker('sealed', fingerprint([claimed['receipt'],candidate_sha]))):
        return False
    row.value = {**claimed, 'state': 'sealed', 'body': candidate_sha,
                 'context': generation_context, 'request_sha256': origin[0], 'response_sha256': origin[1],
                 'draft': fingerprint(draft.id), 'model': draft.model, 'revision': 1}
    return True


def source_matches_snapshot(db, draft, review, product, rules, facts):
    """Hash-match diagnostic for caller snapshots (may be stale); not current proof.

    No approval/publish consumer; a future phase must re-read every source under
    a consistent transaction, freshly attest local weights and run all checks.
    """
    cfg = config()
    row = db.get(Setting, KEY, populate_existing=True)
    s = row.value if row else {}
    from .editorial_trial import claims
    quality = draft.quality or {}
    return bool(cfg and disarmed(db) and review.marketplace == 'ozon' and new_review(review, cfg)
                and not claims(quality, draft.model) and not quality.get('confirmed_repair')
                and not quality.get('hybrid_generation') and s.get('state') == 'sealed'
                and _read_marker('enrolled') == s.get('receipt') and _read_marker('claimed') == s.get('receipt')
                and _read_marker('sealed') == fingerprint([s.get('receipt'),s.get('body')])
                and all(isinstance(s.get(k),str) and HEXSHA.fullmatch(s[k]) for k in ('request_sha256','response_sha256'))
                and s.get('config') == fingerprint(cfg) and s.get('epoch') and s['epoch']==mode_epoch(db)
                and s.get('input') == receipt_input(review) and s.get('connection') == connection(db, review)
                and draft.review_id == review.id and s.get('draft') == fingerprint(draft.id)
                and draft.revision == s.get('revision') == 1 and not draft.edits and draft.original == draft.text
                and s.get('body') == digest(draft.text) and s.get('model') == draft.model == cfg['primary']
                and s.get('context') == context_key(review, product, rules, facts))


def learning_blocked(db, review):
    """The one explicitly enrolled receipt is never an auto-learning example."""
    if getattr(review,'marketplace','') != 'ozon' or not getattr(review,'wb_review_id',None):
        return False
    row = db.get(Setting, KEY, populate_existing=True)
    s = row.value if row else {}
    key = receipt_key(review)
    return (_read_marker('enrolled') == key
            or s.get('state') in ('enrolled','claimed','sealed','withheld') and s.get('receipt') == key
            or s.get('state') == 'restore_blocked' and key in (s.get('receipts') or []))


def source_learning_blocked(db,source):
    """Legacy backfills may refer to a now-deleted source review."""
    if not source:
        return False
    review=db.get(Review,source)
    if review:
        return learning_blocked(db,review)
    row=db.get(Setting,KEY,populate_existing=True)
    s=row.value if row else {}
    key=fingerprint(source)
    return (_read_marker('source')==key
            or s.get('state') in ('enrolled','claimed','sealed','withheld') and s.get('source')==key
            or s.get('state')=='restore_blocked' and key in (s.get('sources') or []))
