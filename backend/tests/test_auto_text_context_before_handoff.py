import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app import config, services
from app.db import Account, Product, Publication, Review, Draft, StoreProfile, Session, User, Job, set_setting
from app.model_router import ModelRouter
from app.review_autonomy import INDEPENDENT_REQUIRED
from app.review_context import STALE_CONTEXT, context_current, needs_context_check
from app.scheduled_publication import eligibility_reason


CASES = [
    pytest.param(5, 'Удобно держать в руке и легко очищать',
        'Здравствуйте! Спасибо за отзыв. Рады, что товар удобно держать в руке и легко очищать.', id='text-five'),
    pytest.param(2, 'Цвет оказался темнее, чем ожидала',
        'Здравствуйте! Спасибо за отзыв. Нам жаль, что цвет товара оказался темнее, чем Вы ожидали. '
        'Понимаем, что при выборе товара цвет был важен для Вас.', id='text-two'),
]


def setup_reply(monkeypatch, db, rating, text, answer, *, outcome='pass'):
    # Genuine context and delivery verification, deterministic synthetic text,
    # no external generation, web access or publication requests.
    if answer is not None:
        monkeypatch.setattr(services, 'rule_reply', lambda *_args, **_kw: answer)
    monkeypatch.setattr(services, 'matching_owner_rules', lambda *_args, **_kw: [])
    monkeypatch.setattr(ModelRouter, 'supervisor_available', staticmethod(lambda: outcome == 'supervisor'))
    monkeypatch.setattr('app.reply_supervisor.observe', AsyncMock())
    model_check = AsyncMock(return_value={'compliant': True, 'violations': [], 'revised_answer': ''})
    if outcome == 'timeout':
        model_check.side_effect = TimeoutError('synthetic verifier outage')
    monkeypatch.setattr(services.ollama, 'structured', model_check)
    monkeypatch.setattr(services.ollama, 'reply_variants', AsyncMock(side_effect=AssertionError('unexpected model generation')))
    monkeypatch.setattr(services.ollama, 'chat', AsyncMock(side_effect=AssertionError('unexpected model generation')))
    monkeypatch.setattr(services.web_research, 'search_instructions', AsyncMock(side_effect=AssertionError('unexpected web request')))
    send = AsyncMock(side_effect=AssertionError('test must never send a marketplace reply'))
    monkeypatch.setattr(services, 'confirm_action', send)
    monkeypatch.setattr(config, 'REAL_PUBLISH', True)
    schedule = {'enabled': True, 'drafts_enabled': True, 'autonomous_reviews': True,
                'publication_reviews': True, 'publication_low_ratings': True, 'publication_all_low_ratings': True,
                'publication_enabled': True, 'publication_authorized_by': 'demo-owner',
                'publication_authorization': 'synthetic-only'}
    db.add_all([StoreProfile(id='demo',name='Synthetic',provider='wb'),
        Account(id='demo',encrypted_token='unused'),
        User(id='demo-owner',username='synthetic',display_name='Synthetic',password_hash='unused',role='owner'),
        Product(id='p', name='Товар для дома', brand='Synthetic')])
    set_setting(db, 'automation_schedule', schedule)
    set_setting(db, 'test_mode', False)
    db.flush()
    review = Review(id='r',wb_review_id='r',wb_account_id='demo',marketplace='wb',product_id='p',
                    rating=rating,text=text,risk='NORMAL',manual=False,safety_critical=False)
    db.add(review); db.commit()
    return review,schedule,model_check,send


@pytest.mark.parametrize('rating,text,answer', CASES)
@pytest.mark.parametrize('outcome', ['pass','timeout','supervisor'])
def test_ordinary_autonomous_text_checks_full_context_before_handoff(monkeypatch, rating, text, answer, outcome):
    with Session() as db:
        review,schedule,model_check,send=setup_reply(monkeypatch,db,rating,text,answer,outcome=outcome)
        assert needs_context_check(review)
        assert services.assess_reply(review,db.get(Product,'p'),answer,[])['passed']
        asyncio.run(services.generate_draft(db,'r',skip_existing=True))
        draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        deliveries=list(db.scalars(select(Job).where(Job.kind=='scheduled_publication')))
        proof=draft.quality['owner_rules']
        assert model_check.await_count == 1
        if outcome == 'timeout':
            assert not draft.quality['passed'] and proof['technical_error']
            assert not context_current(review,draft.text,proof)
            assert eligibility_reason(db,review,draft,schedule)
            assert not deliveries
        else:
            assert draft.quality['passed'] and context_current(review,draft.text,proof)
            reason=eligibility_reason(db,review,draft,schedule)
            if outcome == 'supervisor':
                assert reason == INDEPENDENT_REQUIRED and not deliveries
                # The existing minion receives the independent-verification requirement.
                minion=db.get(Job,'review_minion:demo')
                assert minion and minion.result.get('handoff_at')
            else:
                assert reason == ''
                assert len(deliveries)==1
                assert deliveries[0].result['priority_reviews']=={'r':draft.revision}
                # A changed buyer message still invalidates proof, no bypass.
                review.sections={'supplement':'Появилось новое существенное замечание'}
                assert eligibility_reason(db,review,draft,schedule)==STALE_CONTEXT
        assert not list(db.scalars(select(Publication)))
        send.assert_not_awaited()


def test_rating_only_keeps_existing_deterministic_fast_path(monkeypatch):
    with Session() as db:
        review,schedule,model_check,send=setup_reply(monkeypatch,db,5,'',None)
        assert not needs_context_check(review)
        asyncio.run(services.generate_draft(db,'r',skip_existing=True))
        draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        assert draft.quality['passed'] and eligibility_reason(db,review,draft,schedule)==''
        model_check.assert_not_awaited()
        assert not list(db.scalars(select(Publication)))
        send.assert_not_awaited()


@pytest.mark.parametrize('manual,safety_critical', [(True,False),(False,True)],
                         ids=['manual-normal','safety-critical-normal'])
def test_protected_normal_rating_draft_does_not_add_context_model(monkeypatch, manual, safety_critical):
    with Session() as db:
        review,schedule,model_check,send=setup_reply(monkeypatch,db,*CASES[1].values)
        review.manual=manual
        review.safety_critical=safety_critical
        db.commit()
        assert needs_context_check(review)
        asyncio.run(services.generate_draft(db,'r',skip_existing=True))
        draft=db.scalar(select(Draft).where(Draft.review_id=='r'))
        model_check.assert_not_awaited()
        assert not context_current(review,draft.text,draft.quality['owner_rules'])
        assert eligibility_reason(db,review,draft,schedule)
        assert not list(db.scalars(select(Job).where(Job.kind=='scheduled_publication')))
        assert not list(db.scalars(select(Publication)))
        send.assert_not_awaited()
