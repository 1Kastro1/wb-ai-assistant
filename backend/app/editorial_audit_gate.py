"""Additional default-off editorial gate for routine WB/Ozon sends.

No activation API/command, scheduler enrollment, provider route or settings
write. Source-only core: a future reviewed rollout must install the migration,
complete native concurrency tests, bind a versioned owner-authorized record,
and enroll current/new drafts before turning on this additional requirement.
"""
from copy import deepcopy
import os,re,hashlib
from datetime import datetime,timezone
from sqlalchemy import select,text as sql_text
from .db import Account, Draft, EditorialAuditReceipt, EditorialGateActivation, Job, Product, Review, ReviewLibraryAuditRow, Setting, StoreProfile, User, now
from . import unpublished_draft_triage as triage

KEY='review-editorial-gate-v1'
VERSION='editorial-mandatory-receipt-v1'
WAIT='Ответ ожидает автоматической проверки содержания и правил по текущей версии.'
HOLD='Подтверждённая проверка не совпадает с текущим черновиком; отправка отложена.'
CONFIG='Новый контроль ответов не настроен; отправка отложена.'


def lock_transition(db,account):
    """Shared native-PG reservation/write vs future rollout lock per store.

    Any eventual activation transaction MUST acquire this exact lock before
    writing its immutable release/store record and configuration, and drain
    already executing old-image workers. SQLite has no advisory equivalent and
    is used only for synthetic semantics, not an activation-race proof.
    """
    if db.bind.dialect.name=='postgresql':
        db.execute(sql_text('SELECT pg_advisory_xact_lock(73125, hashtext(:account))'),{'account':str(account)})


def lock_action_stores(db,review_ids):
    stores=db.scalars(select(Review.wb_account_id).where(Review.id.in_(review_ids),Review.marketplace.in_(triage.MARKETS)).distinct())
    for account in sorted(set(stores)):lock_transition(db,account)


def scope(db,review,*,lock=False):
    if not review or review.marketplace not in triage.MARKETS:return 'off',None
    release=os.environ.get('WB_RELEASE_SHA','')
    history=list(db.scalars(select(EditorialGateActivation).where(EditorialGateActivation.store_id==review.wb_account_id)
        .execution_options(populate_existing=True)))
    activation=next((item for item in history if item.release_sha==release),None)
    from .editorial_restore_history import marker_id,MARKER_VERSION
    if activation and any(item.id==marker_id(activation.id) and item.version==MARKER_VERSION for item in history):return 'invalid',None
    query=select(Setting).where(Setting.key==KEY).execution_options(populate_existing=True)
    row=db.scalar(query.with_for_update(read=True) if lock and history else query)
    if row is None:return ('invalid',None) if history else ('off',None)
    value=row.value
    if (not isinstance(value,dict) or value.get('version')!=VERSION or value.get('state')!='enforce'
            or not isinstance(value.get('store_ids'),list) or not value['store_ids']
            or any(not isinstance(item,str) or not item for item in value['store_ids'])):return 'invalid',None
    if review.wb_account_id not in value['store_ids']:return ('invalid',None) if history else ('off',None)
    if (not activation or not re.fullmatch(r'[a-f0-9]{40}',release) or activation.release_sha!=release
            or value.get('release_sha')!=release or activation.version!=VERSION
            or activation.marketplace!=review.marketplace or activation.owner_id!=value.get('owner_id')
            or not activation.authorized_at):return 'invalid',None
    try:authorized=datetime.fromisoformat(activation.authorized_at)
    except (ValueError,TypeError):return 'invalid',None
    if authorized.tzinfo is None or authorized>datetime.now(timezone.utc):return 'invalid',None
    query=select(User).where(User.id==activation.owner_id).execution_options(populate_existing=True)
    owner=db.scalar(query.with_for_update(read=True) if lock else query)
    if not owner or not owner.enabled or owner.role!='owner':return 'invalid',None
    store=db.scalar(select(StoreProfile).where(StoreProfile.id==review.wb_account_id).execution_options(populate_existing=True))
    if not store or store.provider!=review.marketplace:return 'invalid',None
    from .editorial_evidence_fence import ready
    if not ready(db):return 'invalid',None
    return 'on',value


def _context(db,review,draft,*,lock=False,nonblocking=False):
    from .owner_reply_rules import matching_owner_rules
    from .services import review_verified_facts
    product=db.scalar(select(Product).where(Product.id==review.product_id).with_for_update(nowait=nonblocking).execution_options(populate_existing=True)) if lock else db.get(Product,review.product_id)
    if not product or product.marketplace!=review.marketplace:return None
    if lock:
        # Bind the actual marketplace connection as well as local store id.
        db.scalar(select(StoreProfile).where(StoreProfile.id==review.wb_account_id).with_for_update(nowait=nonblocking).execution_options(populate_existing=True))
        db.scalar(select(Account).where(Account.id==review.wb_account_id).with_for_update(nowait=nonblocking).execution_options(populate_existing=True))
        from .rule_duplicates import try_rules_lock
        if db.bind.dialect.name=='postgresql':
            if not db.scalar(sql_text('SELECT pg_try_advisory_xact_lock_shared(73124,1)')):return None
        elif not try_rules_lock(db):return None
        from .editorial_evidence_fence import lock_current
        if not lock_current(db,review,product):return None
    rules=matching_owner_rules(db,product);facts=review_verified_facts(db,review,product,rules)
    return product,rules,facts


def receipt_key(db,review,draft,product,rules,facts):
    from .rule_execution import verification_key
    from .review_context import buyer_message
    from .model_router import ModelRouter
    router=ModelRouter();profiles=[router.choose('OWNER_RULES'),router.choose('REPLY_SUPERVISOR') if router.supervisor_available() else None]
    # Status/Action/Publication transitions are intentionally excluded: the
    # exact content remains the same from draft_ready to reserved publishing.
    from .publication_reconciliation import account_identity
    store=db.get(StoreProfile,review.wb_account_id)
    from .editorial_evidence_observation import revision as evidence_revision
    current_evidence=evidence_revision(db,review,product,rules,facts)
    return triage.digest([VERSION,os.environ.get('WB_RELEASE_SHA',''),current_evidence,account_identity(db,store) if store else None,review.id,review.marketplace,review.wb_account_id,review.wb_review_id,
        review.product_id,review.rating,review.text,review.sections,buyer_message(review),review.created_at,
        review.received_at,review.risk,review.manual,review.safety_critical,draft.id,draft.revision,draft.text,
        product.id,product.marketplace,profiles,(draft.quality or {}).get('scoped_owner_template'),(draft.quality or {}).get('editorial_scope_binding'),verification_key(draft.text,review,product,rules,facts)])


def _receipt_valid(db,review,draft,product,rules,facts,receipt,key):
    from .review_autonomy import simple_certified,independent_clear,evidence_key
    if (not receipt or receipt.review_id!=review.id or receipt.account_id!=review.wb_account_id
            or receipt.marketplace!=review.marketplace or receipt.draft_id!=draft.id or receipt.revision!=draft.revision
            or receipt.input_key!=key or not isinstance(receipt.proof,dict)):return False
    proof=receipt.proof.get('owner_rules');independent=receipt.proof.get('independent_review')
    quality=draft.quality or {}
    content,_,binding=triage._bound_content_state(db,review,product,rules,facts,draft.text,marked=bool(quality.get('scoped_owner_template')))
    return bool(content=='pass' and binding==quality.get('editorial_scope_binding')==receipt.proof.get('article_scope')
        and triage.proof_current(review,product,rules,facts,draft.text,proof)
        and (simple_certified(review,product,rules,draft.text) or independent_clear(independent,evidence_key(review,product,rules,facts,draft.text))))


def issue(db,review,draft,*,lock=False,allow_reserved=False):
    """Extra AND only. Missing/invalid receipt never grants permission.

    Call under existing review→draft locks at a final reservation/write fence.
    The ordinary rule/consent/reconciliation/canary/provider checks stay intact.
    """
    from .scoped_template_proof import publication_issue as scoped_issue
    if reason := scoped_issue(db, review, draft, lock=lock):
        return reason
    state,_=scope(db,review,lock=lock)
    if state=='off':return ''
    if state!='on':return CONFIG
    if (not draft or draft.review_id!=review.id or review.is_answered or review.existing_answer
            or review.status not in (('draft_ready','manual_review','pending_confirmation','publishing') if allow_reserved else ('draft_ready','manual_review','pending_confirmation'))
            or review.manual or review.safety_critical or review.risk!='NORMAL' or (review.sections or {}).get('_context_pending')):return HOLD
    try:
        ctx=_context(db,review,draft,lock=lock)
        if not ctx:return HOLD
        product,rules,facts=ctx;key=receipt_key(db,review,draft,product,rules,facts)
        receipt=db.scalar(select(EditorialAuditReceipt).where(EditorialAuditReceipt.draft_id==draft.id,
            EditorialAuditReceipt.revision==draft.revision,EditorialAuditReceipt.input_key==key))
        if not receipt:return WAIT
        return '' if _receipt_valid(db,review,draft,product,rules,facts,receipt,key) else HOLD
    except (ValueError,TypeError,KeyError,AttributeError):return HOLD


async def promote_verified(job_id,review_id,session_factory,*,handoff=False,routine=False):
    """Explicit CAS consumer of a real staged proof. No registration/activation.

    The optional handoff invokes only the already-authorized normal queue. It
    is false by default; no new direct provider call or scheduler activation.
    """
    from .generation_control import exclusive_generation,GenerationBusy
    async def work():
        with session_factory() as db:
            candidate=db.get(Review,review_id)
            if not candidate:return 'stale'
            lock_transition(db,candidate.wb_account_id)
            db.expire_all()
            review,draft=triage._get_pair(db,review_id,lock=True)
            if not review or not draft:return 'stale'
            enabled,activation=scope(db,review,lock=True)
            if enabled!='on':return 'disabled'
            if routine:
                from .automation_schedule import review_preparation_enabled
                from .db import setting
                if not review_preparation_enabled(db) or setting(db,'safe_mode',False):return 'disabled'
            job=db.get(Job,job_id)
            if not job or job.result.get('requested_by')!=activation['owner_id']:return 'held'
            if routine and job.result.get('release_sha')!=activation['release_sha']:return 'held'
            ctx=_context(db,review,draft,lock=True)
            if not ctx:return 'busy'
            product,rules,facts=ctx
            row=db.scalar(select(ReviewLibraryAuditRow).where(ReviewLibraryAuditRow.job_id==job_id,
                ReviewLibraryAuditRow.review_id==review_id).with_for_update().execution_options(populate_existing=True))
            if not row or not isinstance(row.verification_progress,dict):return 'stale'
            if row.status=='applied':
                return 'already_applied' if row.verification_progress.get('applied_revision')==draft.revision and not issue(db,review,draft) else 'stale'
            proposal=triage.current_proposal(db,job_id,review_id)
            if not proposal or proposal['draft_id']!=draft.id or proposal['original_revision']!=draft.revision:return 'held'
            # Current proposal revalidates exact store/owner and all original
            # context under locks, including any intervening publish action.
            answer=proposal['text'];fresh_quality=deepcopy(proposal['quality']);changed=answer!=draft.text
            previous=draft.quality or {}
            if changed:
                source=row.verification_progress.get('proposal_source')
                from .model_router import ModelRouter
                model={'exact_template':'verified-template-editorial','owner_exact_example':'editorial-owner-example','scoped_owner_template':'verified-scoped-template-editorial',
                       'local_model_candidate':'editorial-local:'+ModelRouter().choose('OWNER_RULES')['model']}.get(source)
                if not model:return 'held'
                draft.edits=[*(draft.edits or []),{'old':draft.text,'new':answer,'at':now(),'by':'automation','reason':VERSION,
                    'previous_quality_digest':triage.digest(previous)}]
                draft.text,draft.revision=answer,draft.revision+1
                from .review_hybrid import clear_changed_provenance
                fresh_quality=clear_changed_provenance(draft,fresh_quality,model)
                draft.model=model
            else:
                # Preserve text, revision, generation model and timing for a
                # good original. A fresh exact check may improve its quality.
                fresh_quality={**previous,**fresh_quality}
            from .review_autonomy import completed_confirmed_repair
            completed_confirmed_repair(review,answer,fresh_quality,previous)
            proved=fresh_quality['owner_rules']
            fresh_quality['automatic_audit']={'checked_at':proved['checked_at'],'input_key':proved['input_key'],'origin':VERSION}
            draft.quality=fresh_quality
            review.status='draft_ready'
            key=receipt_key(db,review,draft,product,rules,facts)
            identifier=triage.digest([draft.id,draft.revision,key])
            existing=db.get(EditorialAuditReceipt,identifier)
            if existing:
                # Immutable existing receipts are never overwritten/backdated.
                if not _receipt_valid(db,review,draft,product,rules,facts,existing,key):db.rollback();return 'held'
            else:
                db.add(EditorialAuditReceipt(id=identifier,review_id=review.id,account_id=review.wb_account_id,
                    marketplace=review.marketplace,draft_id=draft.id,revision=draft.revision,input_key=key,audit_job_id=job_id,
                    proof={'owner_rules':deepcopy(fresh_quality['owner_rules']),'independent_review':deepcopy(fresh_quality.get('independent_review')),'article_scope':deepcopy(fresh_quality.get('editorial_scope_binding'))},created_at=now()))
            db.flush()
            if issue(db,review,draft):db.rollback();return 'held'
            # Reuse the normal verified-template learning path only AFTER proof
            # and same-context promotion. Its stricter eligibility still wins.
            from .learned_reply_templates import remember_template
            # Learning may create aliases. It must not silently invalidate
            # the just-sealed current scope or alter evidence. Preserve the
            # exact verified reply and discard only that optional learning.
            learning_savepoint=db.begin_nested()
            try:
                learned=remember_template(db,review,product,rules,facts,draft)
                db.flush()
                if receipt_key(db,review,draft,product,rules,facts)!=key:
                    learning_savepoint.rollback();learned=False
                else:learning_savepoint.commit()
            except Exception:
                learning_savepoint.rollback();learned=False
            row.status='applied';row.verification_progress={**row.verification_progress,'applied_revision':draft.revision,'receipt_id':identifier,'learned':bool(learned)}
            row.updated_at=now();db.commit()
            if handoff:
                # No effect on global settings, and ordinary eligibility plus
                # the new extra gate is rechecked by the existing queue.
                from .scheduled_publication import handoff_verified_draft
                handoff_verified_draft(db,review,draft)
            return 'applied'
    try:return await exclusive_generation(review_id,work,session_factory)
    except GenerationBusy:return 'busy'


def status(db,review,draft):
    state,_=scope(db,review)
    if state=='off':return None
    if state=='invalid':return {'state':'held','label':'Новый контроль не настроен','detail':CONFIG}
    reason=issue(db,review,draft)
    if not reason:return {'state':'verified','label':'Автоматическая проверка завершена','detail':'Отправка зависит от действующих правил выгрузки.'}
    audit=db.scalar(select(ReviewLibraryAuditRow).join(Job,Job.id==ReviewLibraryAuditRow.job_id)
        .where(Job.kind==triage.KIND,ReviewLibraryAuditRow.review_id==review.id).order_by(ReviewLibraryAuditRow.updated_at.desc()).limit(1))
    meta=audit.verification_progress if audit and isinstance(audit.verification_progress,dict) else {}
    if audit and audit.status=='held':return {'state':'held','label':'Отправка отложена','detail':'Недостаточно подтверждённых данных или проверка недоступна. Исходный ответ сохранён.'}
    if audit and audit.status in ('queued','pending'):
        return {'state':'pending','label':'Проверяем новый вариант' if meta.get('phase')=='replacement' else 'Проверяем исходный черновик','detail':reason}
    return {'state':'pending','label':'Ожидает автоматической проверки','detail':reason}
