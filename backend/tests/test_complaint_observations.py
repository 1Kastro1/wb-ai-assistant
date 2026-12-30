import asyncio
from app import integrations, complaint_automation as auto
from app.complaint_observations import is_reported, observe_report, valid_reason
from app.db import Review, Session, setting, set_setting
from app.integrations import wb


def test_rejects_non_keys():
    for reason in (None, '', '1', 0, False, True, -1, 1.0, {}, [], 2**63):
        assert not valid_reason(reason)
    assert valid_reason(1)


def test_scoped_read_only_ingest_sticky_status_and_no_phantom_cases(client, monkeypatch):
    payload = {'id': 'case-test', 'productDetails': {'nmId': 123},
               'productValuation': 1, 'text': 'Посылка не пришла', 'answer': None}
    source = {'feedbacks': [payload]}
    monkeypatch.setattr(integrations, 'wb_token', lambda *_: 'synthetic-only')
    async def request(provider, route, **kwargs):
        assert (provider, route) == ('wb', 'reviews')
        return {'data': source if kwargs['params']['isAnswered'] == 'false' else {'feedbacks': []}}
    monkeypatch.setattr(integrations.guard, 'request', request)
    with Session() as db:
        def sync(store):
            asyncio.run(wb.sync_reviews(db, store))
            return db.get(Review, store + ':case-test')
        a, b = sync('s1'), sync('s2')
        draft = {'reason': 'unrelated', 'evidence': 'test', 'text': 'test draft', 'revision': 7,
                 'source': 'automatic', 'status': 'draft', 'submitted': False}
        set_setting(db, 'review-complaint:' + a.id, draft); db.commit()
        assert not observe_report(db, a, 's2', 'case-test', 1)
        assert not observe_report(db, a, 's1', 'different', 1)
        for ambiguous in ({'answer':{'text':'Ответ продавца'}}, {'state':'wbRu'},
                          {'isAbleSupplierFeedbackValuation':False}, {'supplierProductValuation':1}):
            payload.update(ambiguous);sync('s1')
            assert not is_reported(db, a)
        payload['supplierFeedbackValuation'] = 1
        sync('s1')
        saved = setting(db, 'review-complaint:' + a.id)
        assert {k:saved[k] for k in ('text','evidence','reason','source','submitted')} == {
            k:draft[k] for k in ('text','evidence','reason','source','submitted')}
        assert saved['status'] == 'wb_reported' and saved['revision'] == 8
        assert is_reported(db, a) and not is_reported(db, b)
        assert a.existing_answer == 'Ответ продавца' and a.is_answered
        for reason in (1, 0, None):
            payload['supplierFeedbackValuation'] = reason;sync('s1')
        del payload['supplierFeedbackValuation'];sync('s1')
        assert setting(db, 'review-complaint:' + a.id) == saved
        payload['supplierFeedbackValuation'] = 2;sync('s2')
        assert is_reported(db,b) and setting(db,'review-complaint:'+b.id) is None


def test_synced_marker_never_replaces_existing_decisions(client, seeded):
    with Session() as db:
        row = db.get(Review, 'r1')
        for status in ('pending','approved','rejected','owner_hidden'):
            old = {'status': status, 'text': 'kept', 'source': 'manual', 'revision': 3}
            set_setting(db, 'review-complaint:r1', old);db.flush()
            assert observe_report(db, row, 'owner', 'r1', 1)
            assert setting(db, 'review-complaint:r1') == old


def test_observation_arriving_while_model_works_wins(client, seeded, monkeypatch):
    from test_complaint_agent import seed_scan
    from app import complaint_agent
    monkeypatch.setattr(complaint_agent, 'MODEL', 'qwen3:4b')
    with Session() as db:
        seed_scan(db, 'Доставку перенесли. Жду заказ уже три дня.')
    async def verify(work):
        assert work['id'] == 'r1'
        with Session() as db:
            row = db.get(Review,'r1')
            observe_report(db, row, 'owner', 'r1', 1)
            db.commit()
        return {'state':'accepted', 'models':auto.model_signature()}
    monkeypatch.setattr(complaint_agent,'verify',verify)
    asyncio.run(auto.run_step_with_models('agent-scan',current=100))
    with Session() as db:
        assert setting(db,'review-complaint:r1') is None
        assert is_reported(db,db.get(Review,'r1'))
