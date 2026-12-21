from types import SimpleNamespace
import pytest
from app import review_autonomy
from app.db import Product, Review, Draft, User, Session, setting, set_setting
from app.services import learn_from_edit

SCHEDULE = {'enabled': True, 'drafts_enabled': True, 'autonomous_reviews': True}
PROOF = {'passed': True, 'checked': True, 'issues': []}


def test_mode_is_opt_in_and_respects_disabled_market():
    assert not review_autonomy.enabled({})
    assert review_autonomy.enabled(SCHEDULE, 'wb')
    assert not review_autonomy.enabled({**SCHEDULE, 'drafts_enabled': False})
    assert not review_autonomy.enabled({**SCHEDULE, 'publication_markets': {'wb': False}}, 'wb')
    assert not review_autonomy.enabled(SCHEDULE, 'wb_question')


def test_evidence_binds_exact_reply_and_current_product_facts(monkeypatch):
    monkeypatch.setattr(review_autonomy, 'simple_certified', lambda *args: False)
    review = SimpleNamespace(id='r', text='Не подошло', rating=2, marketplace='wb', risk='NORMAL', sections={})
    product = SimpleNamespace(id='p', name='Деталь', brand='B', category='Детали', facts=[])
    draft = SimpleNamespace(text='Здравствуйте! Спасибо за отзыв. Извините, что деталь Вам не подошла.', quality={'passed': True, 'owner_rules': PROOF})
    assert review_autonomy.delivery_issue(review, product, draft, [], [], SCHEDULE) == review_autonomy.EVIDENCE_STALE
    review_autonomy.record_evidence(draft.quality, review, product, [], [], draft.text)
    assert not review_autonomy.delivery_issue(review, product, draft, [], [], SCHEDULE)
    changed = [{'text':'Изменились сведения о применяемости', 'verification_status':'VERIFIED'}]
    assert review_autonomy.delivery_issue(review, product, draft, [], changed, SCHEDULE) == review_autonomy.EVIDENCE_STALE
    assert review_autonomy.delivery_issue(review, product, draft, ['Новое правило'], [], SCHEDULE) == review_autonomy.EVIDENCE_STALE
    draft.text += ' Новая версия.'
    assert review_autonomy.delivery_issue(review, product, draft, [], [], SCHEDULE) == review_autonomy.EVIDENCE_STALE
    assert not review_autonomy.delivery_issue(review, product, draft, [], [], {})


def test_temporary_outage_backoff_is_bounded():
    assert [review_autonomy.retry_delay(i) for i in range(1,6)] == [3600,7200,14400,21600,21600]


def test_learning_only_from_identified_humans_and_separate_roles(client):
    with Session() as db:
        db.add(Product(id='autonomy-p',name='Товар',brand='B'))
        db.flush()
        db.add(Review(id='autonomy-r',wb_review_id='autonomy-r',product_id='autonomy-p',wb_account_id='owner',text='Отзыв',rating=2))
        db.add(User(id='autonomy-staff',username='autonomy-staff',display_name='Тестовый сотрудник',password_hash='unused',role='member',enabled=True))
        db.flush()
        draft=Draft(id='autonomy-d',review_id='autonomy-r',text='Старый',original='Старый')
        db.add(draft);db.flush()
        old,new='Старый','Здравствуйте! Извините за проблему.'
        learn_from_edit(db,draft,old,new)
        learn_from_edit(db,draft,old,new,'automation')
        assert not setting(db,'learned_owner_edit_preferences_v2:owner',{})
        learn_from_edit(db,draft,old,new,'autonomy-staff')
        assert setting(db,'learned_staff_edit_preferences_v2:owner')['edit_count']==1
        assert not setting(db,'learned_owner_edit_preferences_v2:owner',{})
        learn_from_edit(db,draft,old,new,'owner')
        assert setting(db,'learned_owner_edit_preferences_v2:owner')['edit_count']==1
        assert setting(db,'learned_staff_edit_preferences_v2:owner')['edit_count']==1
        db.rollback()


def test_optional_independent_model_is_required_for_exact_complex_reply(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from app import model_router, reply_supervisor
    monkeypatch.setattr(model_router, 'SUPERVISOR_MODEL', 'gemma3:4b')
    monkeypatch.setattr(reply_supervisor, 'SUPERVISOR_MODEL', 'gemma3:4b')
    monkeypatch.setattr(review_autonomy, 'simple_certified', lambda *args: False)
    review = SimpleNamespace(id='r', text='Прислали другой товар', rating=2, marketplace='wb', risk='NORMAL', sections={})
    product = SimpleNamespace(id='p', name='Деталь', brand='B', category='Детали', facts=[])
    draft = SimpleNamespace(text='Здравствуйте! Извините за пересорт.', quality={'passed': True, 'owner_rules': PROOF})
    review_autonomy.record_evidence(draft.quality, review, product, [], [], draft.text)
    assert review_autonomy.delivery_issue(review, product, draft, [], [], SCHEDULE) == review_autonomy.INDEPENDENT_REQUIRED
    paused={**SCHEDULE,'drafts_enabled':False}
    assert review_autonomy.delivery_issue(review, product, draft, [], [], paused) == review_autonomy.INDEPENDENT_REQUIRED
    check = AsyncMock(return_value={'issues':['missed_question']})
    monkeypatch.setattr(reply_supervisor.ollama, 'structured', check)
    proof = asyncio.run(review_autonomy.certify(review, product, [], [], draft.text))
    draft.quality['independent_review'] = proof
    assert proof['status'] == 'attention'
    assert review_autonomy.delivery_issue(review, product, draft, [], [], SCHEDULE) == review_autonomy.INDEPENDENT_REQUIRED
    assert 240 <= check.await_args.kwargs['timeout_seconds'] <= 480
    check.side_effect = TimeoutError()
    proof = asyncio.run(review_autonomy.certify(review, product, [], [], draft.text, proof))
    draft.quality['independent_review'] = proof
    assert proof['status'] == 'unavailable' and proof['failure_code'] == 'timeout'
    assert review_autonomy.delivery_issue(review, product, draft, [], [], SCHEDULE) == review_autonomy.INDEPENDENT_REQUIRED
    check.side_effect = None
    check.return_value = {'issues':[]}
    proof = asyncio.run(review_autonomy.certify(review, product, [], [], draft.text, proof))
    draft.quality['independent_review'] = proof
    assert not review_autonomy.delivery_issue(review, product, draft, [], [], SCHEDULE)
    assert not review_autonomy.delivery_issue(review, product, draft, [], [], paused)
    assert asyncio.run(review_autonomy.certify(review, product, [], [], draft.text, proof)) == proof
    assert check.await_count == 3
    draft.text += ' Другой ответ.'
    review_autonomy.record_evidence(draft.quality, review, product, [], [], draft.text)
    assert review_autonomy.delivery_issue(review, product, draft, [], [], SCHEDULE) == review_autonomy.INDEPENDENT_REQUIRED


def test_public_text_recovery_does_not_inherit_approval_or_normalize_approved_text():
    review=SimpleNamespace(marketplace='wb',rating=2,text='Не подошло',sections={})
    quality={'passed':True,'issues':[],'text_issues':[]}
    invalid=[
        'Здравствуйте! Спасибо за отзыв. Мы вернём Вам деньги.',
        'Здравствуйте! Спасибо за высокую оценку!',
        'Здравствуйте! {"text":"Спасибо"}',
        'Здравствуйте! Спасибо, что вы написали.',
    ]
    for answer in invalid:
        result=review_autonomy.assess_public_text(review,answer,quality)
        assert not result['passed'] and result['text_issues'], answer
    assert quality['passed'] is True and not quality['issues']
    answer='Здравствуйте! Спасибо за отзыв. Извините, что деталь не подошла.'
    assert review_autonomy.assess_public_text(review,answer,quality)==quality
    previous={'confirmed_repair':{'issue':'old defect','status':'pending'}}
    assert 'confirmed_repair' not in review_autonomy.completed_confirmed_repair(review,answer,dict(quality),previous)
    verified={**quality,'delivery_evidence_key':'new-key','owner_rules':{'checked':True,'passed':True}}
    assert review_autonomy.completed_confirmed_repair(review,answer,verified,previous)['confirmed_repair']=={
        'issue':'old defect','status':'rechecked'}
    assert previous['confirmed_repair']['status']=='pending'
