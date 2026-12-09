from datetime import datetime,timezone
from sqlalchemy import select
from app.db import Session,Product,Review,Draft,Publication,Job,ReviewLibraryAuditRow,StoreProfile
from app.autonomy_diagnostics import snapshot,exposition,STATES

def test_diagnostics_counts_each_review_once_and_distinguish_retries(client):
    with Session() as db:
        db.add(Product(id='diag-p',name='Private product name'))
        db.add(StoreProfile(id='diag-other',name='Other private store',provider='wb'))
        db.flush()
        cases = [('confirmed',True,5,'published'),('external',True,4,None),
                 ('conflict',False,1,'uncertain'),('moderation',False,2,'answer_pending'),
                 ('publication-retry',False,3,'retryable'),('deferred',False,2,None),
                 ('new',False,5,None),('stale-retry',False,1,None)]
        for rid,answered,rating,pub in cases:
            db.add(Review(id=rid,wb_review_id=rid,wb_account_id='owner',marketplace='wb',
                product_id='diag-p',rating=rating,text='Private review text',is_answered=answered,
                status='published' if answered else 'unanswered'))
        db.add(Review(id='question',wb_review_id='question',product_id='diag-p',
            marketplace='wb_question',rating=0,text='Private question'))
        db.add(Review(id='other',wb_review_id='other',wb_account_id='diag-other',product_id='diag-p',
            marketplace='wb',rating=1,text='Other private review'))
        db.flush()
        for rid,_,_,pub in cases:
            if pub:
                db.add(Publication(id='pub-'+rid,review_id=rid,action_id='test',status=pub,
                    confirmed_at='2026-01-01T10:00:00+00:00' if pub=='published' else ''))
        db.add(Job(id='review_minion:owner',kind='review_minion',result={'account_id':'owner'}))
        for rid in ('deferred','stale-retry'):
            db.add(Draft(id='draft-'+rid,review_id=rid,text='Private answer',original='Private answer',
                revision=2,quality={'passed':False,'owner_rules':{'status':'error','technical_error':True}}))
        db.flush()
        for rid,rev in [('deferred',2),('stale-retry',1)]:
            db.add(ReviewLibraryAuditRow(job_id='review_minion:owner',review_id=rid,
                status='technical_attention',retry_at=9999999999,
                verification_progress={'_minion_revision':rev,'_autonomy_deferred':True}))
        db.commit()
    with Session() as db:
        before=list(db.scalars(select(Review.id).order_by(Review.id)))
        data=snapshot(db,'owner')
        assert data['total']==8 and data['answered']==2 and data['unanswered']==6
        expected={'sent_confirmed':1,'answered_other':1,'publication_conflict':1,'moderation':1,
            'publication_retry':1,'verification_retry':1,'no_draft':1,'technical':1}
        assert data['counts']=={key:expected.get(key,0) for key in STATES}
        assert sum(data['by_rating']['1'].values())==2
        assert snapshot(db,'diag-other')['total']==1
        text,_=exposition(data)
        assert b'wb_assistant_reviews{state="verification_retry"} 1.0' in text
        for private in (b'Private',b'diag-other',b'pub-confirmed',b'Private answer'):
            assert private not in text
        assert before==list(db.scalars(select(Review.id).order_by(Review.id)))
    assert client.get('/generation/diagnostics').status_code==200
    response=client.get('/generation/diagnostics/prometheus')
    assert response.status_code==200 and response.headers['content-type'].startswith('text/plain')
    client.cookies.clear()
    assert client.get('/generation/diagnostics').status_code==401
    assert client.get('/generation/diagnostics/prometheus').status_code==401
