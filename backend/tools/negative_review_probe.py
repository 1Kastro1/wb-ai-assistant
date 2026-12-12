"""Read-only VPS incident report for missing negative-review drafts.

Can be piped into the existing API container before deploying a fix.
Outputs aggregate counts only, never raw buyer text, answers, IDs, tokens
or exception messages. PostgreSQL required; no network calls to marketplaces.
"""
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

if not os.environ.get('DATABASE_URL','').startswith('postgresql'):
    raise SystemExit('PostgreSQL application environment required')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]) if '__file__' in globals() and __file__!='<stdin>' else os.getcwd())

from sqlalchemy import select, func, and_, or_, case, text
from app.db import Session, Review, Draft, Publication, StoreProfile, Account, Job, setting
from app.background_health import background_health
from app.automation_schedule import normalize_schedule


def nonblank(value):
    value=func.coalesce(value,'')
    for ch in ('\n','\r','\t'):
        value=func.replace(value,ch,' ')
    return func.trim(value)!=''


def report(db):
    schedule=normalize_schedule(setting(db,'automation_schedule',{}))
    state=case(
        (Review.is_answered==True,'answered'),
        (Publication.id.is_not(None),'publication_reserved'),
        (Review.status=='publishing','publishing'),
        (Draft.id.is_(None),'no_draft'),
        (Draft.quality_technical==True,'technical_check'),
        (Draft.quality_pending==True,'pending_check'),
        (and_(Draft.quality_passed==True,Draft.quality_attention==False),'saved_pass'),
        else_='attention').label('state')
    textual=or_(nonblank(Review.text),*(nonblank(Review.sections[field].as_string())
                  for field in ('advantages','disadvantages','comment','supplement')))
    result={'health':background_health(db),'assistant_enabled':bool(setting(db,'assistant_enabled',True)),
            'schedule':{key:bool(schedule.get(key)) for key in ('enabled','drafts_enabled','autonomous_reviews',
                'drafts_all_history','publication_enabled','publication_low_ratings','publication_all_low_ratings')},
            'test_mode':bool(setting(db,'test_mode',True)), 'safe_mode':bool(setting(db,'safe_mode',False)),
            'stores':[]}
    stores=list(db.scalars(select(StoreProfile).order_by(StoreProfile.created_at,StoreProfile.id)))
    for i,store in enumerate(stores,1):
        if store.provider not in ('wb','ozon','yandex'):
            continue
        rows=db.execute(select(state,func.count()).select_from(Review)
            .outerjoin(Draft,Draft.review_id==Review.id)
            .outerjoin(Publication,Publication.review_id==Review.id)
            .where(Review.wb_account_id==store.id,Review.marketplace==store.provider,
                   Review.rating.between(1,3),textual).group_by(state)).all()
        counts=dict(rows)
        jobs=list(db.scalars(select(Job).where(Job.result['account_id'].as_string()==store.id,
            Job.kind.in_(('drafts','draft_recheck','review_minion','scheduled_publication')),
            Job.status.in_(('queued','running')),Job.cancel_requested==False).limit(100)))
        active=Counter()
        for job in jobs:
            value=job.result or {}
            key=job.kind+(':history_refresh' if value.get('policy_regeneration') else '')
            active[key+':'+job.status+(':backoff' if (value.get('retry_at') or 0)>time.time() else '')]+=1
        errors=Counter()
        for job in db.scalars(select(Job).where(Job.kind=='drafts',
            Job.result['account_id'].as_string()==store.id).order_by(Job.created_at.desc()).limit(30)):
            for failure in (job.result or {}).get('failures',[]) or []:
                reason=str(failure.get('reason','')).lower()
                category=('timeout' if any(x in reason for x in ('timeout','timed out','таймаут','время','секунд'))
                          else 'model_or_connection' if any(x in reason for x in ('ollama','модел','соедин','недоступ'))
                          else 'other')
                errors[category]+=1
        result['stores'].append({'store_number':i,'provider':store.provider,
            'connected':db.get(Account,store.id) is not None,
            'market_enabled':bool(schedule['publication_markets'].get(store.provider,True)),
            'textual_negative_total':sum(counts.values()),'states':counts,'active_jobs':dict(active),
            'active_job_sample_limit':100,'recent_draft_failure_entries':dict(errors),
            'failure_sample': 'last 30 draft jobs, all ratings, up to 20 retained entries per job'})
    return result


if __name__=='__main__':
    with Session() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        db.execute(text('SET LOCAL statement_timeout = 15000'))
        print(json.dumps(report(db),ensure_ascii=True,indent=2))
        db.rollback()
