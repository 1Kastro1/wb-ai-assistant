"""One owner-authorized successor to a proven pre-send failed WB preparation.

The deploy owner independently verifies ancestry/runtime continuity and pins a
read-only local attestation. This module cannot establish host history itself.
No remote attestation ingestion, no config writes, no publish permission.
"""
import hashlib
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import select
from . import live_canary as gate
from .config import DATA

AUTH = 'live-canary-successor-authorization-v2'
CLAIM = 'live-canary-successor-claim-v2'
PATH = Path('/run/secrets/wb_canary_successor_attestation')
FENCE_ROOT = DATA / 'live-canary-successor-v2'
MARKERS = ('authorized','claimed','armed','egress')
MAX_BYTES = 8192
COVERAGE = frozenset(('runtime_real0_continuous','old_cutoff_gap_covered','image_source_unchanged',
    'no_alternate_write_path','db_lineage_intact','no_app_write_since_cutoff','descendant_tree_verified',
    'new_release_real0_attested'))


def row(db,key,*,lock=False):
    from .db import Setting
    q=select(Setting).where(Setting.key==key)
    if lock:q=q.with_for_update(nowait=True)
    return db.scalar(q.execution_options(populate_existing=True))


def marker_present(name):
    try:
        # A symlink or inaccessible marker is uncertainty, not absence.
        if FENCE_ROOT.is_symlink():return True
        os.lstat(FENCE_ROOT/name);return True
    except FileNotFoundError:return False
    except OSError:return True


def marker_value(name):
    try:
        directory=os.open(FENCE_ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
            try:
                require(stat.S_ISREG(os.fstat(fd).st_mode))
                value=os.read(fd,65).decode('ascii')
                return value if gate.HEXSHA.fullmatch(value) else None
            finally:os.close(fd)
        finally:os.close(directory)
    except (OSError,ValueError,UnicodeError):return None


def burn(name,value):
    # A DB-only restore cannot make an earlier durable authorization fresh.
    # Burn before COMMIT; crash/uncertain persistence is intentionally HOLD.
    require(name in MARKERS and gate.HEXSHA.fullmatch(value))
    try:
        FENCE_ROOT.mkdir(mode=0o700,exist_ok=True)
        parent=os.open(FENCE_ROOT.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:os.fsync(parent)
        finally:os.close(parent)
        directory=os.open(FENCE_ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
            try:
                require(os.write(fd,value.encode('ascii'))==64);os.fsync(fd)
            finally:os.close(fd)
            os.fsync(directory)
        finally:os.close(directory)
    except (OSError,ValueError):raise ValueError(gate.DENIED) from None


def exists(db):
    return row(db,AUTH) is not None or row(db,CLAIM) is not None or any(marker_present(k) for k in MARKERS)


def require(value):
    if not value:raise ValueError(gate.DENIED)


def local_manifest(cfg):
    """Only deployment-pinned immutable local file; never an API body or URL."""
    pin=os.environ.get('WB_CANARY_SUCCESSOR_ATTESTATION_SHA256','')
    tree=os.environ.get('WB_CANARY_SUCCESSOR_TREE','')
    require(cfg and gate.HEXSHA.fullmatch(pin) and gate.RELEASE.fullmatch(tree))
    try:
        fd=os.open(PATH,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            st=os.fstat(fd)
            require(stat.S_ISREG(st.st_mode) and not st.st_mode & 0o222 and 0<st.st_size<=MAX_BYTES)
            raw=os.read(fd,MAX_BYTES+1)
        finally:os.close(fd)
        require(len(raw)==st.st_size and hashlib.sha256(raw).hexdigest()==pin)
        def unique(pairs):
            obj={}
            for key,val in pairs:
                require(key not in obj);obj[key]=val
            return obj
        m=json.loads(raw,object_pairs_hook=unique)
        require(isinstance(m,dict) and set(m)=={'version','old_config','old_snapshot_sha256',
            'new_release','new_tree','new_config_sha256','coverage_from','coverage_until','verified_at','coverage'})
        require(type(m['version']) is int and m['version']==1 and m['new_release']==cfg['release']
            and m['new_tree']==tree and m['new_config_sha256']==gate.fingerprint(cfg)
            and isinstance(m['old_snapshot_sha256'],str) and gate.HEXSHA.fullmatch(m['old_snapshot_sha256']))
        old=m['old_config']
        require(isinstance(old,dict) and set(old)=={'release','cutoff','models','primary'}
            and isinstance(old['release'],str) and gate.RELEASE.fullmatch(old['release']) and old['release']!=cfg['release']
            and isinstance(old['models'],dict) and old['primary'] in old['models'])
        coverage=m['coverage']
        require(isinstance(coverage,dict) and set(coverage)==COVERAGE and all(v is True for v in coverage.values()))
        require(gate.utc(m['coverage_from'])<=gate.utc(old['cutoff'])<gate.utc(cfg['cutoff'])
            <=gate.utc(m['coverage_until'])<=gate.utc(m['verified_at'])<=datetime.now(timezone.utc))
        return m,pin
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
        raise ValueError(gate.DENIED) from None


def no_send_history(db,old_cutoff):
    """DB evidence corroborates trusted continuous REAL0 coverage, not vice versa."""
    from .db import Action,Publication,Setting,Audit,Activity
    from .ozon_one_shot_proof import marker_present
    require(row(db,gate.STATE_SETTING_NAME) is None)
    require(not any(row(db,k) is not None for k in ('ozon-one-shot-intent-v2','ozon-one-shot-intent-disabled-v2')))
    require(not any(marker_present(k) for k in ('owner_intent','owner_intent_disabled','owner_intent_revoked')))
    require(not db.scalar(select(Activity.id).where(Activity.method=='POST',Activity.status.between(200,299),
        (Activity.path.in_(('/settings/live-canary/arm','/settings/live-canary/close','/review-library/ozon-one-shot/approve',
        '/review-library/ozon-one-shot/revoke')) | Activity.path.like('/settings/live-canary/%/confirm'))).limit(1)))
    require(not any(os.environ.get(k) for k in ('WB_OZON_TEST_APPROVAL_ONLY','WB_OZON_TEST_CANDIDATE_ONLY','WB_OZON_ONE_SHOT_EXECUTION')))
    # Never infer historical safety from empty logs. Malformed timestamps or
    # dangling/incomplete records are uncertainty, not a clean pre-send state.
    for a in db.scalars(select(Action).where(Action.kind.like('%publish%'))):
        require(isinstance(a.payload,dict) and 'live_canary' not in a.payload
            and gate.utc(a.created_at)<old_cutoff)
    # Strict actions must never be disguised under a different kind.
    require(not db.scalar(select(Action.id).where(Action.payload['live_canary'].as_string().is_not(None)).limit(1)))
    for p,a in db.execute(select(Publication,Action).outerjoin(Action,Action.id==Publication.action_id)):
        require(a is not None and gate.utc(a.created_at)<old_cutoff
            and p.status in ('published','simulated','rejected','cancelled','retryable')
            and (not p.confirmed_at or gate.utc(p.confirmed_at)<old_cutoff))
    for value in db.scalars(select(Setting.value).where(Setting.key.like('publication-attempt:%'))):
        require(isinstance(value,dict) and 'live_canary' not in value and gate.utc(value.get('attempted_at'))<old_cutoff)
    for ts in db.scalars(select(Audit.timestamp).where(Audit.operation.in_(('publish','question_publish')),
            Audit.status!='BLOCKED')):
        require(gate.utc(ts)<old_cutoff)


def old_snapshot(db,old_state,old_cfg,*,lock=False):
    """Opaque immutable evidence binding; no buyer text or credentials exported."""
    from .db import Job,Review,Draft,Publication
    from . import pending_canary as pending
    require(isinstance(old_state,dict) and set(old_state)<= {'claim','config','completed','seal_failure'}
        and old_state.get('config')==gate.fingerprint(old_cfg) and old_state.get('completed')==[])
    claim=old_state.get('claim')
    require(isinstance(claim,dict) and set(claim)=={'version','job_id','actor_id','store_id','review_id',
        'product_id','config','review_input','created_at','received_at'} and claim.get('version')==1
        and claim.get('config')==old_state['config'])
    def find(cls,id):
        q=select(cls).where(cls.id==id)
        if lock:q=q.with_for_update(nowait=True)
        return db.scalar(q.execution_options(populate_existing=True))
    j=find(Job,claim['job_id']);r=find(Review,claim['review_id'])
    require(j and j.kind=='single_draft' and j.status in ('completed','failed','cancelled')
        and j.max_attempts==1 and type(j.attempts) is int and 0<=j.attempts<=1
        and isinstance(j.result,dict) and j.result.get('pending_canary')==claim
        and j.result.get('selected_ids')==[claim['review_id']])
    finished=gate.utc(j.result.get('finished_at'))
    require(gate.utc(old_cfg['cutoff'])<=finished<=datetime.now(timezone.utc))
    require(r and r.marketplace=='wb' and r.rating in (1,2,3) and r.wb_account_id==claim['store_id']
        and r.product_id==claim['product_id'] and r.created_at==claim['created_at']
        and r.received_at==claim['received_at'] and not r.is_answered and not r.existing_answer
        and gate.new_review(r,old_cfg)
        and not db.scalar(select(Publication.id).where(Publication.review_id==r.id)))
    q=select(Draft).where(Draft.review_id==r.id)
    if lock:q=q.with_for_update(nowait=True)
    d=db.scalar(q.execution_options(populate_existing=True))
    if d:
        require(d.revision==1 and d.original==d.text and d.edits==[] and isinstance(d.quality,dict)
            and pending.MARKER not in d.quality and gate.SOURCE not in d.quality)
    else:
        require(j.status!='completed')
    return {'version':1,'selection':old_state,'job_status':j.status,'finished_at':j.result['finished_at'],
        'attempts':j.attempts,'provider_identity':gate.fingerprint([r.marketplace,r.wb_account_id,r.wb_review_id]),
        'draft':{'id':d.id,'revision':d.revision,'text_sha256':gate.digest(d.text)} if d else None}


def preparation_mode(db,cfg):
    from . import pending_canary as pending
    from .db import setting
    return (os.environ.get('WB_ENABLE_REAL_PUBLISH')=='0' and
        setting(db,'test_mode',None) is True and setting(db,'editorial_action_cards_enabled',None) is False
        and pending.prep_mode(db,cfg))


def preflight(db,actor,store,cfg,*,lock=False):
    from . import pending_canary as pending
    from .db import User,Setting
    require(preparation_mode(db,cfg) and gate.owner_ok(db,actor))
    if lock:
        gate.locked_state(db)
        db.scalar(select(User).where(User.id==actor).with_for_update(nowait=True).execution_options(populate_existing=True))
        list(db.scalars(select(Setting).where(Setting.key.in_(('automation_schedule','assistant_enabled','active_store:'+actor)))
                .order_by(Setting.key).with_for_update(nowait=True).execution_options(populate_existing=True)))
        require(preparation_mode(db,cfg) and gate.owner_ok(db,actor))
    old=pending.state(db,lock=lock)
    require(old and old.get('claim',{}).get('actor_id')==actor and old.get('claim',{}).get('store_id')==store)
    from .db import setting,StoreProfile
    profile=db.get(StoreProfile,store,populate_existing=True)
    require(profile and profile.provider=='wb' and setting(db,'active_store:'+actor,None)==store)
    m,pin=local_manifest(cfg)
    snapshot=old_snapshot(db,old,m['old_config'],lock=lock)
    require(gate.fingerprint(snapshot)==m['old_snapshot_sha256'] and gate.utc(snapshot['finished_at'])<=gate.utc(m['coverage_until']))
    no_send_history(db,gate.utc(m['old_config']['cutoff']))
    return m,pin,snapshot


def preview(db,actor,store,cfg):
    try:
        if exists(db):return None
        m,pin,_=preflight(db,actor,store,cfg)
        return {'state':'authorize_successor','successor':{'release':m['new_release'],'tree':m['new_tree'],'attestation_sha256':pin}}
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):return None


def authorize(db,actor,store,cfg,release,tree,pin,ack):
    """One explicit owner consent, no review selected and no send operation."""
    from .db import Setting
    require(ack is True)
    gate.locked_state(db)
    require(not exists(db))
    m,actual,snapshot=preflight(db,actor,store,cfg,lock=True)
    require((release,tree,pin)==(m['new_release'],m['new_tree'],actual))
    activation=datetime.now(timezone.utc).isoformat()
    require(gate.utc(activation)>gate.utc(cfg['cutoff']))
    # INSERT ONLY. Old selection remains active denial fence until a second
    # explicit owner action selects a distinct review after this timestamp.
    event={'version':1,'actor_id':actor,'store_id':store,'config':gate.fingerprint(cfg),
        'release':release,'tree':tree,'attestation_sha256':pin,'activated_at':activation,
        'manifest':m,'old_snapshot':snapshot}
    burn('authorized',gate.fingerprint(event))
    db.add(Setting(key=AUTH,value=event))
    db.commit()
    return {'state':'successor_waiting','test_only':True,'publication_allowed':False}


def authorization(db,cfg,actor=None,*,lock=False):
    try:
        a=row(db,AUTH,lock=lock)
        if not a:return None
        v=a.value
        m,pin=local_manifest(cfg)
        require(isinstance(v,dict) and v.get('version')==1 and v.get('manifest')==m and v.get('attestation_sha256')==pin
            and v.get('config')==gate.fingerprint(cfg) and v.get('release')==cfg['release'] and v.get('tree')==m['new_tree']
            and (actor is None or v.get('actor_id')==actor)
            and gate.utc(cfg['cutoff'])<gate.utc(v['activated_at'])<=datetime.now(timezone.utc)
            and gate.fingerprint(v['old_snapshot'])==m['old_snapshot_sha256']
            and marker_value('authorized')==gate.fingerprint(v))
        return v
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):return None


def waiting(db,actor,store,cfg,*,lock=False):
    try:
        v=authorization(db,cfg,actor,lock=lock)
        if (not v or row(db,CLAIM,lock=lock) is not None or v.get('store_id')!=store
                or any(marker_present(k) for k in ('claimed','armed','egress'))):return None
        m,pin,s=preflight(db,actor,store,cfg,lock=lock)
        require(v['old_snapshot']==s)
        return v
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):return None


def candidate(v,review):
    try:
        cutoff=gate.utc(v['activated_at'])
        old=v['old_snapshot']
        return (review.id!=old['selection']['claim']['review_id'] and review.wb_account_id==v['store_id']
            and gate.fingerprint([review.marketplace,review.wb_account_id,review.wb_review_id])!=old['provider_identity']
            and cutoff<=gate.provider_time(review.created_at)<=datetime.now(timezone.utc)
            and cutoff<=gate.utc(review.received_at)<=datetime.now(timezone.utc))
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):return False


def record_claim(db,v,claim,review):
    from .db import Setting
    require(row(db,CLAIM,lock=True) is None and candidate(v,review) and claim.get('successor_authorization')==gate.fingerprint(v))
    event={'version':1,'authorization':gate.fingerprint(v),'claim':claim,
        'provider_identity':gate.fingerprint([review.marketplace,review.wb_account_id,review.wb_review_id])}
    burn('claimed',gate.fingerprint(event))
    db.add(Setting(key=CLAIM,value=event))


def scope_current(db,review,cfg,actor,active):
    """Once successor ledger exists, it must match exact immutable candidate."""
    if not exists(db):return 'successor_authorization' not in (active or {}).get('claim',{})
    v=authorization(db,cfg,actor)
    c=row(db,CLAIM)
    if not v:return False
    if not c:
        return bool(active and active.get('config')!=gate.fingerprint(cfg) and candidate(v,review)
            and waiting(db,actor,review.wb_account_id,cfg))
    value=c.value
    return bool(isinstance(value,dict) and marker_value('claimed')==gate.fingerprint(value) and value.get('authorization')==gate.fingerprint(v)
        and active and value.get('claim')==active.get('claim')
        and value.get('claim',{}).get('successor_authorization')==gate.fingerprint(v)
        and value.get('claim',{}).get('review_id')==review.id and candidate(v,review)
        and value.get('provider_identity')==gate.fingerprint([review.marketplace,review.wb_account_id,review.wb_review_id]))


def arm_fingerprint(action_id,actor_id,binding):
    return gate.fingerprint([action_id,actor_id,binding])


def burn_arm(db,action_id,actor_id,binding):
    if exists(db):
        require(not marker_present('armed') and not marker_present('egress'))
        burn('armed',arm_fingerprint(action_id,actor_id,binding))


def arm_current(db,state):
    if not exists(db):return True
    return marker_value('armed')==arm_fingerprint(state.get('action_id'),state.get('actor_id'),state.get('binding'))


def burn_egress(db,state):
    if exists(db):
        require(arm_current(db,state) and not marker_present('egress'))
        burn('egress',arm_fingerprint(state.get('action_id'),state.get('actor_id'),state.get('binding')))
