"""Close an unarmed, finished pilot. Never edit its selection or grant permissions."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from sqlalchemy import select
from . import canary_successor as successor, live_canary as gate, pending_canary as pending
from .db import (Account, Action, Draft, Job, Publication, Review, Session, Setting,
                 StoreProfile, User, now, setting)
from .publication_reconciliation import account_identity, key
from .scheduled_publication import authorized_job, blocked_reason

DENIED = 'Пробный режим не закрыт. Требуется сверка исходной задачи и отзыва.'
_scope = ContextVar('retired_pilot_scheduled_review', default=None)


def require(ok):
    if not ok:
        raise ValueError(DENIED)


def _schedule(db, actor):
    s = setting(db, 'automation_schedule', {})
    require(not gate.enabled() and isinstance(s, dict) and actor and not blocked_reason(db, s)
            and s.get('publication_authorized_by') == actor and gate.owner_ok(db, actor)
            and s.get('enabled') is True and s.get('publication_enabled') is True
            and s.get('publication_authorization') and s.get('publication_reviews') is True
            and setting(db, 'test_mode') is False and setting(db, 'safe_mode') is False
            and setting(db, 'assistant_enabled') is True)
    return s


def _snapshot(db, actor, lock=False):
    from .editorial_trial import locked_mode_values
    if lock:
        require(locked_mode_values(db) == (False, False))
        for name in ('assistant_enabled', 'automation_schedule', 'safe_mode'):
            successor.row(db, name, lock=True)
        db.get(User, actor, with_for_update=True, populate_existing=True)
    s = _schedule(db, actor)
    require(s.get('publication_markets') == gate.MARKETS and s.get('publication_questions') is False
            and s.get('publication_review_since') and not successor.exists(db)
            and not successor.row(db, gate.STATE_SETTING_NAME) and not successor.row(db, pending.RETIREMENT))
    value = pending.state(db, lock=lock)
    require(set(value) == {'claim','config','completed'} and value['completed'] == []
            and isinstance(value['claim'], dict))
    c = value['claim']
    require(set(c) == {'actor_id','job_id','review_id','store_id','product_id','version',
                       'created_at','received_at','config','review_input'}
            and all(isinstance(v,str) and v for k,v in c.items() if k != 'version')
            and type(c['version']) is int and c['version'] == 1 and c['actor_id'] == actor
            and gate.HEXSHA.fullmatch(c['config']) and c['config'] == value['config']
            and gate.HEXSHA.fullmatch(c['review_input']))
    def get(model, pk):
        return db.get(model, pk, with_for_update=lock, populate_existing=True)
    job = get(Job, c['job_id'])
    require(job and job.kind == 'single_draft' and job.status == 'completed' and not job.cancel_requested
            and job.result.get('pending_canary') == c and job.result.get('selected_ids') == [c['review_id']]
            and job.result.get('requested_by') == actor and job.result.get('account_id') == c['store_id']
            and job.result.get('processed') == 1 and job.result.get('failed') == 0)
    review = get(Review, c['review_id'])
    require(review and review.marketplace == 'wb' and review.wb_account_id == c['store_id']
            and review.product_id == c['product_id'] and review.created_at == c['created_at']
            and review.received_at == c['received_at'] and review.wb_review_id
            and 1 <= review.rating <= 3 and not review.is_answered and not review.existing_answer)
    draft = db.scalar(select(Draft).where(Draft.review_id == review.id).with_for_update() if lock
                      else select(Draft).where(Draft.review_id == review.id))
    require(draft and draft.text.strip() and gate.SOURCE not in (draft.quality or {})
            and pending.MARKER not in (draft.quality or {})
            and not db.scalar(select(Publication.id).where(Publication.review_id == review.id)))
    store = get(StoreProfile,c['store_id'])
    account = get(Account,c['store_id'])
    require(store and store.provider == 'wb' and account and account.encrypted_token)
    return review, dict(version=1, actor_id=actor, selection=gate.fingerprint(value),
        identity=account_identity(db,store), review_id=review.id, external_id=review.wb_review_id,
        context=gate.fingerprint([review.rating,review.text,review.sections,draft.id,draft.revision,draft.text]),
        schedule=gate.fingerprint(s))


async def retire(*, actor_id, selection):
    """Deployment-only invocation with explicit owner and independently pinned selection."""
    with Session() as db:
        review, snapshot = _snapshot(db, actor_id)
        require(selection == snapshot['selection'])
        # The scheduled delivery window does not determine the historical pilot date.
        since = gate.provider_time(review.created_at).isoformat()
        await gate.remote_preflight(db, review, review_since=since)
        observed = now()
    with Session() as db:
        _, current = _snapshot(db, actor_id, lock=True)
        require(snapshot == current and 0 <= (datetime.now(timezone.utc)-gate.utc(observed)).total_seconds() <= 30)
        value = dict(current, remote_state='absent', observed_at=observed, closed_at=now())
        db.add(Setting(key=pending.RETIREMENT, value={**value,'digest':gate.fingerprint(value)}))
        db.commit()


def allowed(db, value, receipt, provider, body):
    try:
        proof = dict(receipt)
        digest = proof.pop('digest')
        require(gate.fingerprint(proof) == digest and proof['version'] == 1
                and proof['remote_state'] == 'absent' and proof['selection'] == gate.fingerprint(value)
                and proof['actor_id'] == value['claim']['actor_id']
                and proof['review_id'] == value['claim']['review_id']
                and gate.utc(proof['observed_at']) <= gate.utc(proof['closed_at']) <= datetime.now(timezone.utc))
        schedule = _schedule(db, proof['actor_id'])
        external = body['id' if provider == 'wb' else 'review_id']
        return bool(isinstance(external,str) and external.strip() and
                    (provider != 'wb' or external != proof['external_id']) and
                    schedule['publication_markets'].get(provider) is True)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return False


@contextmanager
def reservation(action_id, publication_id):
    token = _scope.set((action_id,publication_id))
    try:
        yield
    finally:
        _scope.reset(token)


def scheduled_write(db, provider, body):
    """The retirement record never authorizes a raw write, even on an allowed market."""
    if not _scope.get():
        return False
    action_id, pid = _scope.get()
    try:
        pub = db.get(Publication,pid)
        require(pub and pub.action_id == action_id and pub.status == 'in_flight' and pub.scheduled_job_id)
        schedule, job = authorized_job(db,pub.scheduled_job_id)
        review = db.get(Review,pub.review_id)
        action = db.get(Action,action_id)
        attempt = setting(db,key(pub),{})
        require(review and not review.is_answered and review.marketplace == provider
                and job.result['account_id'] == review.wb_account_id and action and action.kind == 'publish'
                and action.payload['scheduled_job_id'] == job.id and action.payload['test_mode'] is False
                and not action.payload.get('live_canary') and not attempt.get('live_canary')
                and attempt['identity'] == account_identity(db,db.get(StoreProfile,review.wb_account_id))
                and attempt['action_id'] == action_id and attempt['review_id'] == review.id
                and attempt['external_id'] == review.wb_review_id and attempt['marketplace'] == provider
                and body == {'id' if provider=='wb' else 'review_id':review.wb_review_id,'text':attempt['text']})
        draft = db.get(Draft,attempt['draft_id'])
        require(draft and draft.review_id == review.id and draft.text == attempt['text']
                and draft.revision == attempt['revision'] and not any(
                    k in (draft.quality or {}) for k in (gate.SOURCE,pending.MARKER)))
        from .scheduled_publication import _restore_window
        return _restore_window(review,schedule) and schedule.get(
            'publication_low_ratings' if review.rating <= 3 else 'publication_reviews') is True
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
