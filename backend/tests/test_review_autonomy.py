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
        db.add(User(id='autonomy-staff',username='autonomy-staff',password_hash='unused',role='member',enabled=True))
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
