import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from app.integrations import ollama
from app.model_context import request_tokens
from app.owner_reply_policy import attach_rule_quality, enforce_owner_rules
from app.review_context import context_current
from app.rule_check_plan import prepare, request_json, step_deadline
from app.rule_retry import technical_check

PASS = {'compliant': True, 'violations': [], 'revised_answer': ''}


def inputs(rating=5):
    review = SimpleNamespace(id='synthetic-'+str(rating),
        text='В целом стало удобнее, но хотелось бы другой цвет.' if rating==5 else
             'Товар пришёл в помятой коробке, пользоваться пока неудобно.',
        sections={}, rating=rating, risk='NORMAL', safety_critical=False, manual=False, marketplace='wb')
    product=SimpleNamespace(id='synthetic-product',name='Органайзер',brand='Test')
    answer = ('Добрый день! Спасибо за обратную связь. Учтём Ваше пожелание по цвету.' if rating==5 else
              'Добрый день! Спасибо за отзыв. Сожалеем, что коробка пришла помятой и товаром пока неудобно пользоваться.')
    rule='При обоснованном замечании покупателя сохраняй доброжелательный тон.'
    facts=[{'text':'Органайзер предназначен для хранения принадлежностей.', 'source':'synthetic'}]
    return dict(reply=answer,review=review,product=product,rules=[rule],facts=facts,assess=lambda answer:{'passed':True})


@pytest.mark.parametrize('rating',[2,5])
def test_ordinary_one_group_can_need_longer_than_its_120_second_budget(rating, monkeypatch):
    args=inputs(rating)
    messages,payload,schema,groups=prepare(args['review'],args['product'],args['rules'],args['facts'],args['reply'],verify_context=True)
    messages[-1]['content']=request_json(payload,groups[0]); assert len(groups)==1
    assert request_tokens(messages,schema)<4096
    assert step_deadline(messages,schema,120)>=250
    calls=[]
    async def modeled_cpu(messages,schema,**kwargs):
        calls.append(kwargs.get('timeout_seconds',120))
        if calls[-1]<step_deadline(messages,schema,120): raise TimeoutError('synthetic slow CPU')
        return PASS
    monkeypatch.setattr(ollama,'structured',modeled_cpu)
    # Explicitly opted-in automatic context producer saves a pending draft
    # before the guaranteed-to-exceed simulated request; no approval yet.
    pending_answer,pending=asyncio.run(enforce_owner_rules(**args,background_heavy=True,require_review_context=True,defer_cpu_context=True))
    assert pending_answer==args['reply'] and calls == []
    assert pending['continuation'] is True and pending['deferred_cpu_context'] is True
    assert pending['checked'] is False and pending['passed'] is False and not pending.get('technical_error')
    assert pending['verified_groups']==0 and 'review_context_proof' not in pending
    assert technical_check(attach_rule_quality({'passed':True},pending))
    # Durable worker verifies same text/full facts, never inherits pending result.
    answer,verified=asyncio.run(enforce_owner_rules(**args,check_only=True,group_limit=1,previous_check=pending))
    assert answer==pending_answer and len(calls)==1 and calls[0]>120
    assert verified['checked'] and verified['passed'] and context_current(args['review'],answer,verified)


def test_existing_manual_call_is_not_newly_deferred(monkeypatch):
    args=inputs(2)
    mock=AsyncMock(return_value=PASS); monkeypatch.setattr(ollama,'structured',mock)
    _,result=asyncio.run(enforce_owner_rules(**args,background_heavy=True,require_review_context=True))
    mock.assert_awaited_once(); assert result['passed'] and not result.get('deferred_cpu_context')


def test_explicit_cpu_deferral_does_not_bypass_known_outage_or_local_only(monkeypatch):
    args=inputs(2)
    mock=AsyncMock(return_value=PASS); monkeypatch.setattr(ollama,'structured',mock)
    _,result=asyncio.run(enforce_owner_rules(**args,background_heavy=True,require_review_context=True,defer_cpu_context=True,defer_semantic=True))
    assert result['technical_error'] and not result['passed'] and not result.get('deferred_cpu_context')
    mock.assert_not_awaited()
    from app.generation_control import FastPathUnavailable
    with pytest.raises(FastPathUnavailable):
        asyncio.run(enforce_owner_rules(**args,background_heavy=True,require_review_context=True,defer_cpu_context=True,local_only=True))
    mock.assert_not_awaited()


def test_cpu_deferral_does_not_change_durable_verifier_rejection(monkeypatch):
    args=inputs(2)
    mock=AsyncMock(return_value={'compliant':False,'violations':['Не учтено замечание'],'revised_answer':''})
    monkeypatch.setattr(ollama,'structured',mock)
    _,pending=asyncio.run(enforce_owner_rules(**args,background_heavy=True,require_review_context=True,defer_cpu_context=True))
    answer,rejected=asyncio.run(enforce_owner_rules(**args,check_only=True,group_limit=1,previous_check=pending,defer_cpu_context=True))
    mock.assert_awaited_once()
    assert not rejected['passed'] and not context_current(args['review'],answer,rejected)
    assert 'Не учтено замечание' in rejected['issues']

@pytest.mark.parametrize('rating,text,answer', [
    (5,'Удобно держать в руке и легко очищать',
      'Здравствуйте! Спасибо за отзыв. Рады, что товар удобно держать в руке и легко очищать.'),
    (2,'Цвет оказался темнее, чем ожидала',
      'Здравствуйте! Спасибо за отзыв. Нам жаль, что цвет товара оказался темнее, чем Вы ожидали. Понимаем, что при выборе товара цвет был важен для Вас.'),
])
def test_auto_producer_routes_cpu_sized_review_once_to_store_minion(monkeypatch,rating,text,answer):
    from app import services
    from app.db import Session, Draft, Product, ReviewLibraryAuditRow, Job, Publication
    from app.review_autonomy import evidence_key
    from app.review_library_audit import inspect_review
    from app.scheduled_publication import eligibility_reason
    from sqlalchemy import select
    from test_auto_text_context_before_handoff import setup_reply
    rule='При обоснованном замечании покупателя сохраняй доброжелательный тон, обязательно учитывай каждое замечание и не выдумывай причину недостатка; не обещай действий, не подтверждённых магазином.'
    rules=[rule]
    with Session() as db:
        review,schedule,checker,send=setup_reply(monkeypatch,db,rating,text,answer)
        monkeypatch.setattr(services,'matching_owner_rules',lambda *_,**_kw:rules)
        monkeypatch.setattr('app.owner_reply_rules.matching_owner_rules',lambda *_,**_kw:rules)
        product=db.get(Product,'p')
        facts=services.review_verified_facts(db,review,product,rules)
        m,p,s,g=prepare(review,product,rules,facts,answer,verify_context=True)
        m[-1]['content']=request_json(p,g[0])
        assert len(g)==1 and request_tokens(m,s)<4096 and step_deadline(m,s,120)>=250
        from app.generation_control import batch_context
        db.add(Job(id='scheduled-fixture',kind='drafts',status='running',
                   result={'account_id':'demo','scheduled':True,'review_auto_event':True,'fresh_reviews':True}))
        db.commit()
        token=batch_context.set({'job_id':'scheduled-fixture','interactive':False})
        try:
            asyncio.run(services.generate_draft(db,'r',skip_existing=True))
        finally:
            batch_context.reset(token)
        draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        rev=draft.revision;proof=draft.quality['owner_rules']
        checker.assert_not_awaited()
        assert proof.get('deferred_cpu_context') and not context_current(review,draft.text,proof)
        assert not draft.quality['passed']
        minion=db.get(Job,'review_minion:demo')
        audit=db.get(ReviewLibraryAuditRow,(minion.id,'r'))
        assert audit.status=='handoff' and audit.verification_progress['_minion_revision']==rev
        assert audit.verification_progress['_context_handoff']==evidence_key(review,product,rules,facts,draft.text)
        assert not list(db.scalars(select(Job).where(Job.kind=='draft_recheck')))
        assert not list(db.scalars(select(Job).where(Job.kind=='scheduled_publication')))
        assert eligibility_reason(db,review,draft,schedule)
        from app.review_minions import handoff_context
        audit.status='retry'; audit.attempts=2; audit.retry_at=12345
        assert handoff_context(db,draft,review).id==minion.id
        assert (audit.status,audit.attempts,audit.retry_at)==('retry',2,12345)
        db.commit()
        # Execute the real durable verifier, not the minion publication step.
        outcome=asyncio.run(inspect_review(minion.id,'r',Session,live_minion=True))
        db.expire_all(); draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        checker.assert_awaited_once()
        assert outcome['status']=='verified'
        assert draft.revision==rev and draft.text==answer
        assert context_current(review,draft.text,draft.quality['owner_rules'])
        assert not eligibility_reason(db,review,draft,schedule)
        from app.scheduled_publication import queue_minion_reply
        assert not queue_minion_reply(db,review.id,rev)
        deliveries=list(db.scalars(select(Job).where(Job.kind=='scheduled_publication')))
        assert len(deliveries)==1 and deliveries[0].result['priority_reviews']=={'r':rev}
        assert not list(db.scalars(select(Publication)))
        send.assert_not_awaited()

def test_cpu_pending_uses_existing_targeted_retry_if_store_handoff_unavailable(monkeypatch):
    from app import services
    from app.db import Session, Draft, Job, Publication
    from sqlalchemy import select
    from test_auto_text_context_before_handoff import setup_reply, CASES
    rules=['При обоснованном замечании покупателя сохраняй доброжелательный тон, обязательно учитывай каждое замечание и не выдумывай причину недостатка; не обещай действий, не подтверждённых магазином.']
    with Session() as db:
        review,schedule,checker,send=setup_reply(monkeypatch,db,*CASES[1].values)
        monkeypatch.setattr(services,'matching_owner_rules',lambda *_,**_kw:rules)
        monkeypatch.setattr('app.owner_reply_rules.matching_owner_rules',lambda *_,**_kw:rules)
        mock=Mock(return_value=None)
        monkeypatch.setattr('app.review_minions.handoff_context',mock)
        asyncio.run(services.generate_draft(db,'r',skip_existing=True))
        draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        assert draft.quality['owner_rules'].get('deferred_cpu_context')
        assert not draft.quality['passed']
        mock.assert_called()
        checker.assert_not_awaited()
        jobs=list(db.scalars(select(Job).where(Job.kind=='draft_recheck')))
        assert len(jobs)==1
        assert jobs[0].result.get('target_revision')==draft.revision
        assert not list(db.scalars(select(Publication)))
        send.assert_not_awaited()

@pytest.mark.parametrize('rating,text,answer',[
    (5,'Удобно держать в руке и легко очищать',
      'Здравствуйте! Спасибо за отзыв. Рады, что товар удобно держать в руке и легко очищать.'),
    (2,'Цвет оказался темнее, чем ожидала',
      'Здравствуйте! Спасибо за отзыв. Нам жаль, что цвет товара оказался темнее, чем Вы ожидали. Понимаем, что при выборе товара цвет был важен для Вас.'),
])
def test_small_single_context_group_retains_inline_automatic_check(monkeypatch,rating,text,answer):
    from app import services
    from app.db import Session, Draft, Product, Publication
    from sqlalchemy import select
    from test_auto_text_context_before_handoff import setup_reply
    with Session() as db:
        review,schedule,checker,send=setup_reply(monkeypatch,db,rating,text,answer)
        product=db.get(Product,'p')
        facts=services.review_verified_facts(db,review,product,[])
        m,p,s,g=prepare(review,product,[],facts,answer,verify_context=True)
        m[-1]['content']=request_json(p,g[0])
        assert len(g)==1 and step_deadline(m,s,120)<250
        asyncio.run(services.generate_draft(db,'r',skip_existing=True))
        draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        checker.assert_awaited_once()
        assert context_current(review,draft.text,draft.quality['owner_rules'])
        assert not list(db.scalars(select(Publication)))
        send.assert_not_awaited()

@pytest.mark.parametrize('metadata,kind,status,interactive,expected',[
    ({'manual_requested':True},'drafts','running',False,False),
    ({'manual_requested':True,'manual_batch':True,'requested_by':'demo-owner'},'drafts','running',False,False),
    ({'manual_batch':True,'selected_ids':['r'],'requested_by':'demo-owner'},'drafts','running',False,False),
    ({'scheduled':True,'manual_requested':True},'drafts','running',False,False),
    ({'scheduled':True,'manual_batch':True},'drafts','running',False,False),
    ({'scheduled':True},'drafts','running',True,False),
    ({'scheduled':True},'drafts','queued',False,False),
    ({'scheduled':True},'review_library_audit','running',False,False),
    ({'scheduled':True,'account_id':'other'},'drafts','running',False,False),
    (None,None,None,False,False),
    ({'scheduled':True,'review_auto_event':True,'fresh_reviews':True},'drafts','running',False,True),
], ids=['manual-all','manual-batch-all','manual-selected','manual-vs-scheduled','selected-vs-scheduled',
        'interactive','queued','wrong-kind','wrong-store','missing-job','scheduled-auto'])
def test_context_producer_requires_actual_scheduled_batch(monkeypatch,metadata,kind,status,interactive,expected):
    from app import services
    from app.db import Session, Draft, Job, Publication
    from app.generation_control import batch_context
    from sqlalchemy import select
    from test_auto_text_context_before_handoff import setup_reply, CASES
    with Session() as db:
        review,schedule,checker,send=setup_reply(monkeypatch,db,*CASES[1].values)
        if metadata is not None:
            db.add(Job(id='fixture-job',kind=kind,status=status,result={'account_id':'demo',**metadata}))
            db.commit()
        token=batch_context.set({'job_id':'fixture-job','interactive':interactive})
        try:
            asyncio.run(services.generate_draft(db,'r',skip_existing=True))
        finally:
            batch_context.reset(token)
        draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        proof=draft.quality['owner_rules']
        assert context_current(review,draft.text,proof) is expected
        assert checker.await_count==int(expected)
        assert not proof.get('deferred_cpu_context')
        assert not list(db.scalars(select(Publication)))
        send.assert_not_awaited()
