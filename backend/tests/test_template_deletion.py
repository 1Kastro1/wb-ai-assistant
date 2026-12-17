from sqlalchemy import select

from app.db import (Draft, Product, Publication, Review, Session, User, VerifiedReplyContext,
                    set_setting)
from app.learned_reply_templates import edited_candidate, stored_variants
from app.verified_reply_library import (install_default_complaint_templates, remember, remember_shared,
                                        saved_review_templates, statistics, text_id, variants)

URL = '/review-library/templates'


def test_delete_grouped_template_blocks_relearning_but_keeps_history(client):
    first = 'Добрый день! Спасибо за отзыв! В комплекте есть инструкция.'
    sibling = 'Здравствуйте! В комплекте есть инструкция!'
    changed = 'Добрый день! Инструкция прилагается к набору.'
    other = 'Добрый день! В комплекте нет инструкции.'
    verdict = {'checked': True, 'passed': True}
    with Session() as db:
        # Built-in templates without a brand apply to all brands.
        defaults = saved_review_templates(db, brand='Марка')
        db.add(Product(id='p', name='Набор инструментов', brand='Марка'))
        db.flush()
        db.add(Review(id='r', product_id='p', wb_review_id='r', marketplace='ozon', rating=3,
                      text='Где инструкция?', status='published', existing_answer=first, is_answered=True))
        db.flush()
        db.add(Draft(id='d', review_id='r', original=first, text=first))
        db.add(Publication(id='sent', action_id='action', review_id='r', status='confirmed'))
        for market, answer in [('ozon', first), ('wb', sibling)]:
            remember(db, market, 'exact', answer, verdict, source='r' if market == 'ozon' else '', marketplace=market)
            remember_shared(db, 'shared', answer, verdict, source='', marketplace=market)
        remember(db, 'other', 'exact', other, verdict, marketplace='wb')
        db.commit()
        assert saved_review_templates(db, brand='Марка')['total'] == defaults['total'] + 1
    endpoint = URL + '/' + text_id(first)
    assert client.delete(URL + '/' + text_id(sibling), params={'revision': 0}).status_code == 404
    assert client.patch(endpoint, json={'text': changed, 'revision': 0}).status_code == 200
    assert client.delete(endpoint, params={'revision': 0}).status_code == 409
    assert client.delete(endpoint, params={'revision': 1}).json() == {'ok': True}
    assert client.delete(endpoint, params={'revision': 1}).status_code == 404
    assert client.patch(endpoint, json={'revision': 1, 'text': first}).status_code == 404
    with Session() as db:
        assert db.get(Review, 'r').existing_answer == db.get(Draft, 'd').text == first
        assert db.get(Publication, 'sent').status == 'confirmed'
        assert db.scalar(select(VerifiedReplyContext).where(VerifiedReplyContext.context_key == 'ozon'))
        for key in ('ozon', 'wb'):
            assert variants(db, key, 'exact') == []
        assert variants(db, 'shared', 'shared_candidate') == []
        for answer in (first.upper(), sibling, changed):
            remember(db, 'recheck', 'reference', answer, verdict, marketplace='ozon')
            remember(db, 'match', 'candidate', answer, verdict, marketplace='ozon')
            assert not remember_shared(db, 'shared', answer, verdict, source='', marketplace='ozon')
        set_setting(db, 'verified-replies:m', {'match': {'answer': first, 'verdict': verdict}})
        db.commit()
        assert not list(stored_variants(db, 'match', 'candidate'))
        assert statistics(db)['contexts'] == 1
        assert variants(db, 'other', 'exact')[0]['answer'] == other
        assert saved_review_templates(db, brand='Марка') == defaults
    assert client.get(URL, params={'q': 'инструкц'}).json()['items'][0]['text'] == other
    assert client.get(URL, params={'q': 'инструкц'}).json()['total'] == 1


def test_delete_manual_template_requires_owner_and_current_revision(client):
    answer = 'Здравствуйте! Спасибо за отзыв. Рады, что доставка была быстрой!'
    payload = {'text': answer, 'category': 'Положительный отзыв', 'complaint': 'быстрая доставка'}
    endpoint = URL + '/' + client.post(URL, json=payload).json()['id']
    assert client.delete(endpoint).status_code == 422
    assert client.delete(endpoint, params={'revision': -1}).status_code == 422
    assert client.delete(endpoint, params={'revision': 0}, headers={'X-CSRF-Token': 'bad'}).status_code == 403
    with Session() as db:
        db.get(User, 'owner').role = 'member'
        db.commit()
    assert client.delete(endpoint, params={'revision': 0}).status_code == 403
    product = Product(name='Ароматизатор')
    review = Review(marketplace='ozon', rating=5, risk='NORMAL', text='Доставка быстрая, всё отлично!')

    def candidate(db):
        return edited_candidate(db, review, product, [], [], lambda value: {'passed': value == answer})

    with Session() as db:
        db.get(User, 'owner').role = 'owner'
        db.commit()
        assert candidate(db) == answer
    assert client.delete(endpoint, params={'revision': 0}).status_code == 200
    with Session() as db:
        assert candidate(db) is None
    assert client.post(URL, json=payload).status_code == 201
    assert client.delete(endpoint, params={'revision': 0}).status_code == 409
    assert client.delete(endpoint, params={'revision': 1}).status_code == 200


def test_deleted_default_does_not_return_at_startup(client):
    params = {'q': 'гарантийный талон'}
    first, second = client.get(URL, params=params).json()['items']
    assert client.delete(URL + '/' + first['id'], params={'revision': first['revision']}).status_code == 200
    with Session() as db:
        install_default_complaint_templates(db)
        db.commit()
    assert client.get(URL, params=params).json()['items'] == [second]
