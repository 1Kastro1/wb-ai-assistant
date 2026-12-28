"""One real application path, local disposable PostgreSQL and stubbed transports."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from test_scoped_proof_fence_postgres import native, pytestmark

def test_actual_scoped_provider_await_blocks_changed_source(native,monkeypatch):
    from app import db,services,config
    from app.integrations import ollama
    from app.security import guard
    from app.learned_reply_templates import remember_template
    from app.verified_reply_library import create_template,COMPLAINT_CATEGORY
    from app.owner_reply_policy import enforce_owner_rules
    from app.rule_execution import clear_verdicts
    from app.scheduled_publication import eligibility_reason
    monkeypatch.setitem(db.Session.kw,'bind',native)
    monkeypatch.setattr(services,'REAL_PUBLISH',True)
    monkeypatch.setattr(config,'REAL_PUBLISH',True)
    forbidden=AsyncMock(side_effect=AssertionError('real transport forbidden'))
    monkeypatch.setattr(guard,'request',forbidden)
    checker=AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''})
    monkeypatch.setattr(ollama,'structured',checker)
    msg='Не очень чистит поверхность'
    fact='Нанесите средство на поверхность. Выдержите 30 секунд. Протрите салфеткой и смойте водой.'
    answer='Здравствуйте! Спасибо за отзыв. Нам жаль, что товар не оправдал Ваших ожиданий. '+fact
    rule='Пиши по существу жалобы и не выдумывай причину.'
    rid='scoped-target'
    clear_verdicts()
    with Session(native) as s:
        p=db.Product(id='172177650',name='Очиститель PREC-500',brand='POLLY ROLLY',category='Очистители универсальные',part_number='PREC-500',marketplace='wb',
            facts=[dict(kind='instruction',text=fact,source='https://example.test/prec',verification_status='VERIFIED',source_type='manufacturer',manufacturer_article='PREC-500')])
        s.add_all([p,db.StoreProfile(id='synthetic-store',provider='wb',name='Synthetic'),
            db.Account(id='synthetic-store',encrypted_token='NOT-A-REAL-KEY'),
            db.User(id='owner',username='owner',display_name='Synthetic',password_hash='unused',role='owner',enabled=True)])
        db.set_setting(s,'official_domain:'+p.id,'example.test');db.set_setting(s,'test_mode',False)
        s.flush()
        create_template(s,answer,p.brand,COMPLAINT_CATEGORY,msg,p.id,'wb')
        s.add(db.Memory(id='synthetic-rule',text=rule,kind='REVIEW_RULE'));s.flush()
        for id_ in ('scoped-source',rid):
            s.add(db.Review(id=id_,wb_review_id=id_,wb_account_id='synthetic-store',product_id=p.id,text=msg,rating=1,marketplace='wb',sections={},risk='NORMAL',manual=False,safety_critical=False))
        s.flush()
        source=s.get(db.Review,'scoped-source')
        facts=services.review_verified_facts(s,source,p,[rule])
        assess=lambda value:services.assess_reply(source,p,value,facts)
        assert assess(answer)['passed'],assess(answer)
        result,proof=asyncio.run(enforce_owner_rules(answer,source,p,[rule],facts,assess,check_only=True,force_full_rule_model=True,group_limit=1))
        assert result==answer and proof['verification_method']=='model'
        assert remember_template(s,source,p,[rule],facts,SimpleNamespace(text=answer,quality={'passed':True,'owner_rules':proof,'scoped_owner_template':True}))
        s.commit()
        generated=asyncio.run(services.generate_draft(s,rid,fast_only=True))
        saved=s.get(db.Draft,generated['id']); target=s.get(db.Review,rid)
        assert saved.quality['owner_rules']['verification_method']=='learned_scoped_exact_context'
        assert not eligibility_reason(s,target,saved,{'publication_low_ratings':True,'publication_all_low_ratings':True})
        assert checker.await_count==1
        calls=[]
        def attempt(sql):
            with Session(native) as w:
                w.execute(text("SET LOCAL lock_timeout='180ms'"))
                try:w.execute(text(sql));w.commit();return 'committed'
                except DBAPIError as e:w.rollback();return e.orig.sqlstate
        class Provider:
            async def publish(self,session,review,body):
                assert review.id==rid and body==answer
                for sql,expected in [
                    ("UPDATE app_settings SET value=value WHERE key='review-template-edits'",'40001'),
                    ("UPDATE products SET facts=facts WHERE id='172177650'",'40001'),
                    ("UPDATE memories SET enabled=false WHERE id='synthetic-rule'",'40001'),
                    ("UPDATE reviews SET text=text WHERE id='scoped-source'",'55P03'),
                    ("UPDATE products SET name=name WHERE id='unrelated'",'committed')]:
                    actual=await asyncio.to_thread(attempt,sql)
                    assert actual in ({'40001','55P03'} if expected=='40001' else {expected}),(sql,actual,expected)
                calls.append(rid)
                return {'state':'published','text':answer}
        monkeypatch.setattr(services,'provider_for',lambda *_:Provider())
        aid=services.propose_publish(s,[rid])['id']
        out=asyncio.run(services.confirm_action(s,aid,manual_ack=True,actor_id='owner'))
        assert calls==[rid] and out['status']=='completed',out
    forbidden.assert_not_awaited()
