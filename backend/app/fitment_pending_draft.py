"""Persist an exact owner-catalog WB reply immediately; never authorize delivery."""
import time
from uuid import uuid4
from sqlalchemy import select
from .db import Draft, Review, Product, Publication, Job, GenerationClaim, setting, public, now
from .fitment_catalog import fitment_answer, exact_fitment_proof
from .safety import validate_reply
MODEL = 'catalog-fitment-owner-pending-1.0'

def prepare(db, question_id, actor_id, expected):
    q=db.get(Review,question_id,with_for_update=True,populate_existing=True)
    if (not q or q.marketplace!='wb_question' or q.is_answered or q.existing_answer
            or q.status in ('publishing','published','pending_confirmation')
            or (q.wb_account_id,q.product_id,q.text)!=expected
            or db.scalar(select(Publication.id).where(Publication.review_id==q.id))):
        return {}
    p=db.get(Product,q.product_id)
    if not p:return {}
    f=fitment_answer(db,q,p)
    if f.get('status')=='ALTERNATIVE' and f.get('stock_unconfirmed'):
        return {'stock_unconfirmed':True}
    if f.get('status')!='FIT' or not f.get('owner_exact'):return {}
    claim=db.get(GenerationClaim,q.id)
    if claim and claim.expires_at>=time.time():return {}
    jobs=list(db.scalars(select(Job).where(Job.kind=='single_question_draft',
        Job.status.in_(('queued','running')),Job.cancel_requested==False,
        Job.result['account_id'].as_string()==q.wb_account_id,
        Job.result['selected_ids'][0].as_string()==q.id).with_for_update()))
    if any(j.status=='running' for j in jobs):return {}
    d=db.scalar(select(Draft).where(Draft.review_id==q.id).with_for_update().execution_options(populate_existing=True))
    from .draft_audit import manually_edited
    if d and (manually_edited(d) or not str(d.model or '').startswith('catalog-fitment-')):
        return {'draft_preserved':True}
    answer=validate_reply(f['text']);proof=exact_fitment_proof(q,f,answer)
    if d and (d.quality or {}).get('fitment_owner_proof')==exact_fitment_proof(q,f,d.text):
        return {'draft':public(d),'verification_job':None}
    quality={'passed':False,'score':0,'fitment':f,'sources':f['sources'],'intent_label':'совместимость',
             'owner_rules':{'checked':False,'passed':False,'status':'pending','issues':['Ожидает проверки правил магазина.']},
             'issues':['Подбор подтверждён. Ответ ожидает проверки правил и независимой проверки.'],
             'fitment_pending_proof':proof}
    if not d:
        d=Draft(id=str(uuid4()),review_id=q.id,text=answer,original=answer,model=MODEL,quality=quality)
        db.add(d)
    elif d.text!=answer or (d.quality or {}).get('fitment_pending_proof')!=proof:
        d.edits=[*(d.edits or []),{'old':d.text,'new':answer,'by':'automation','at':now(),'reason':'confirmed_catalog_pending'}]
        d.text,d.revision,d.model,d.quality=answer,d.revision+1,MODEL,quality
    q.status='manual_review'
    job=next(iter(jobs),None)
    if not job and setting(db,'assistant_enabled',True):
        job=Job(id=str(uuid4()),kind='single_question_draft',priority=40,max_attempts=1,
                result={'account_id':q.wb_account_id,'selected_ids':[q.id], 'requested_by':actor_id,
                        'message':'Подбор сохранён. Полная проверка ответа в очереди.'})
        db.add(job)
    db.commit()
    return {'draft':public(d),'verification_job':public(job) if job else None}
