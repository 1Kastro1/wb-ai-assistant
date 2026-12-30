"""Owner's exact WB question text. Save locally; verification never sends it."""
import hashlib
import json
import time
from uuid import uuid4
from sqlalchemy import select, text
from .db import (Draft, Review, Product, Publication, Job, GenerationClaim, Session, now, public)
from .safety import validate_reply

MODEL='manual-question-1.0'
FIT_MODEL='catalog-fitment-owner-manual-1.0'
BLOCKED='Сначала завершите проверку сохранённого ответа на вопрос.'


def is_manual(draft):
    return bool(draft and draft.model in (MODEL,FIT_MODEL))


def _context(db,q,p,value):
    from .services import (matching_owner_rules,trusted_product_facts,owner_business_facts,
                           assess_question_answer,question_intent)
    from .fitment_catalog import fitment_answer,vehicle_identifiers,oem_numbers,exact_fitment_proof
    from .owner_reply_policy import apply_local_preferences,apply_signature
    rules=matching_owner_rules(db,p,for_questions=True)
    facts=trusted_product_facts(db,p)+owner_business_facts(p,rules)
    sources=[{'text':f.get('text',''),'source':f.get('source','Карточка товара'),'verification_status':'VERIFIED'} for f in facts]
    fit=None
    if question_intent(q.text)=='совместимость' and (vehicle_identifiers(q.text) or oem_numbers(q.text)):
        match=fitment_answer(db,q,p)
        # Only the existing owner-confirmed exact same-store fitment route
        # admits a positive custom catalog answer. No arbitrary style claim,
        # unverified vehicle description or inventory claim can become proof.
        canonical=validate_reply(match['text'])
        adjusted=validate_reply(apply_signature(apply_local_preferences(canonical,q,rules,style_only=True)[0],rules))
        if match.get('owner_exact'):
            if value not in (canonical,adjusted):
                raise ValueError('Используйте точный подтверждённый ответ по каталогу: '+canonical)
            fit=match
            facts=[*facts,{'text':'Владелец подтвердил по каталогу для указанного VIN: '+canonical,'source':'Подтверждённый каталог'}]
            sources=[*sources,*fit['sources']]
        else:
            # Unconfirmed VIN/OEM alternatives never acquire availability or
            # fitment proof through a manual text box. Preserve the verified
            # catalog clarification/explicit stock uncertainty only.
            if match.get('status') in ('FIT','ALTERNATIVE','UNAVAILABLE') or value not in (canonical,adjusted):
                raise ValueError('Сначала подтвердите точный подбор и наличие альтернативы по каталогу.')
    assessment=({'score':100,'passed':True,'issues':[],'sources':sources,'fitment':fit,'intent_label':'совместимость'}
                if fit else assess_question_answer(q,p,value,sources,owner_rules=rules))
    binding=[q.id,q.wb_account_id,q.product_id,q.text,value,rules,facts,
             exact_fitment_proof(q,fit,value) if fit else None]
    proof=hashlib.sha256(json.dumps(binding,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
    return rules,facts,assessment,fit,proof


def enqueue(db,d,q,actor):
    # The caller locks the review/draft. A deterministic job per revision
    # prevents double-click duplicates; an explicit recheck can retry it.
    jid='manual-question-check:'+d.id+':'+str(d.revision)
    job=db.get(Job,jid,with_for_update=True)
    if not job:
        job=Job(id=jid,kind='draft_recheck',priority=40,max_attempts=1,
                result={'account_id':q.wb_account_id,'draft_ids':[d.id],'retry_draft_id':d.id,
                        'target_revision':d.revision,'manual_question_check':True,'manual_check':True,
                        'check_only':True,'requested_by':actor,'requested_check_at':now()})
        db.add(job)
    elif job.status not in ('running','queued'):
        job.status,job.progress,job.cancel_requested='queued',0,False
        job.result={**job.result,'requested_check_at':now(),'retry_at':0}
    db.flush()
    return job


def save(db,qid,store_id,actor,value,revision):
    db.rollback()
    if db.get_bind().dialect.name=='sqlite': db.execute(text('BEGIN IMMEDIATE'))
    q=db.get(Review,qid,with_for_update=True,populate_existing=True)
    if not q or q.marketplace!='wb_question' or q.wb_account_id!=store_id:
        raise LookupError('Вопрос не найден')
    if q.is_answered or q.existing_answer or q.status in ('publishing','published','pending_confirmation') or db.scalar(select(Publication.id).where(Publication.review_id==q.id)):
        raise ValueError('Ответ уже отправляется, опубликован или ожидает подтверждения')
    d=db.scalar(select(Draft).where(Draft.review_id==q.id).with_for_update().execution_options(populate_existing=True))
    if (d.revision if d else None)!=revision:
        raise RuntimeError('Черновик изменён. Сверьте версии перед сохранением.')
    claim=db.get(GenerationClaim,q.id)
    if claim and claim.expires_at>=time.time():raise RuntimeError('Ответ уже проверяется. Дождитесь завершения.')
    running=db.scalar(select(Job.id).where(Job.kind=='single_question_draft',Job.status.in_(('queued','running')),
        Job.cancel_requested==False,Job.result['account_id'].as_string()==q.wb_account_id,
        Job.result['selected_ids'][0].as_string()==q.id).limit(1))
    if running:raise RuntimeError('Ответ уже поставлен в очередь. Дождитесь завершения.')
    # Do not let the generic editor silently remove an existing exact
    # catalog marker. Normalize only through the ordinary safety validator.
    value=validate_reply(value);p=db.get(Product,q.product_id)
    if not p:raise ValueError('Карточка товара не найдена')
    rules,facts,assessment,fit,proof=_context(db,q,p,value)
    model=FIT_MODEL if fit else MODEL
    quality={**assessment,'passed':False,'manual_question_pending':True,'manual_question_input':proof,
             'owner_rules':{'checked':False,'passed':False,'status':'pending','issues':['Ожидает проверки правил магазина.']}}
    if d and is_manual(d) and d.text==value and (d.quality or {}).get('manual_question_input')==proof:
        job=enqueue(db,d,q,actor) if not d.quality.get('passed') else None
        db.commit();return public(d),public(job) if job else None
    if not d:
        d=Draft(id=str(uuid4()),review_id=q.id,text=value,original=value,model=model,quality=quality,created_by=actor,updated_by=actor)
        db.add(d)
    else:
        d.edits=[*(d.edits or []),{'old':d.text,'new':value,'at':now(),'by':actor,'reason':'manual_question'}]
        d.text,d.revision,d.model,d.quality,d.updated_by=value,d.revision+1,model,quality,actor
    q.status='manual_review';db.flush()
    job=enqueue(db,d,q,actor);db.commit()
    return public(d),public(job)


def publication_issue(db,q,p,d):
    if not is_manual(d):return ''
    quality=d.quality or {};verdict=quality.get('owner_rules') or {}
    if (not quality.get('passed') or not verdict.get('checked_at') or verdict.get('checked') is not True
            or verdict.get('passed') is not True or (quality.get('reply_supervisor') or {}).get('status')!='clear'):
        return BLOCKED
    try: current=_context(db,q,p,d.text)[-1]
    except (ValueError,TypeError,AttributeError):return BLOCKED
    return '' if quality.get('manual_question_proof')==current else BLOCKED


async def step(job_id,session_factory=Session):
    from .generation_control import exclusive_generation
    from .owner_reply_policy import enforce_owner_rules,attach_rule_quality
    from .reply_supervisor import check_reply
    from .fitment_catalog import exact_fitment_proof
    with session_factory() as db:
        job=db.get(Job,job_id);state=dict(job.result or {})
        d=db.get(Draft,state.get('retry_draft_id'));rid=d.review_id if d else None
    async def verify():
        with session_factory() as db:
            d=db.get(Draft,state['retry_draft_id']);q=db.get(Review,rid);job=db.get(Job,job_id)
            if (not is_manual(d) or not q or q.is_answered or q.status in ('publishing','pending_confirmation')
                    or job.cancel_requested or q.wb_account_id!=state.get('account_id') or d.revision!=state.get('target_revision')):return False
            p=db.get(Product,q.product_id);value=d.text
            rules,facts,assessment,fit,proof=_context(db,q,p,value)
            # The exact saved text is checked only, never regenerated.
            answer,verdict=await enforce_owner_rules(value,q,p,rules,facts,lambda _:assessment,protected=bool(fit),check_only=True)
            quality=attach_rule_quality(dict(assessment),verdict)
            if answer==value and quality.get('passed') is True:
                quality['reply_supervisor']=await check_reply(q,value,facts,enforce=True)
                if quality['reply_supervisor'].get('status')=='clear':
                    quality['manual_question_proof']=proof
                    if fit:quality['fitment_owner_proof']=exact_fitment_proof(q,fit,value)
            if not quality.get('manual_question_proof'):
                quality['passed']=False;quality['manual_question_pending']=True
                quality.setdefault('issues',[]).append('Требуется полная проверка сохранённого текста.')
            quality['manual_question_input']=proof
            db.rollback()
            q=db.get(Review,rid,with_for_update=True,populate_existing=True)
            d=db.get(Draft,state['retry_draft_id'],with_for_update=True,populate_existing=True)
            job=db.get(Job,job_id,populate_existing=True)
            if (not q or not is_manual(d) or q.is_answered or q.status in ('publishing','pending_confirmation')
                    or job.cancel_requested or q.wb_account_id!=state.get('account_id') or d.revision!=state.get('target_revision') or d.text!=value):return False
            if _context(db,q,db.get(Product,q.product_id),value)[-1]!=proof:return False
            d.quality=quality;q.status='draft_ready' if quality['passed'] else 'manual_review';db.commit()
            return quality['passed']
    try: passed=await exclusive_generation(rid,verify,session_factory) if rid else False
    except (ValueError,LookupError): passed=False
    with session_factory() as db:
        job=db.get(Job,job_id)
        if job.cancel_requested:job.status='cancelled'
        else:
            job.status,job.progress='completed',100
            job.result={**job.result,'checked':1,'passed':int(passed),'message':'Ответ проверен' if passed else 'Ответ сохранён. Полная проверка не завершена.'}
        db.commit()
