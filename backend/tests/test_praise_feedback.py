import asyncio
import json
from pathlib import Path

import pytest

from app.brake_feedback import OLD_RULE, RULE
from app.db import Draft, Memory, Product, Review, Session, StoreProfile, VerifiedReplyText, set_setting
from app.owner_reply_rules import matching_owner_rules
from app.praise_feedback import case, template
from app.reply_policy import authenticity_concern
from app.review_library_audit import inspect_review, start
from app.review_rule_pack143 import PACK
from app.rule_execution import verification_key
from app.services import generate_draft, assess_reply, review_verified_facts


DISC = ('Артикул и остальное на самих дисках выбит ровно , качество изготовление отличное . '
        'Не кантрофакт , что уже радует . Брал за 3,5 каждый диск.')
PADS = 'отличные японские колодки\nнет\nпосмотрим в процессе взяты на RP-3'
WIPERS = 'Пришло всё во время, комплект ок, трут на'
APPROVED = ('Здравствуйте! Спасибо, что поделились впечатлениями! Рады, что покупка Вам понравилась. '
            'Пользуйтесь с удовольствием!\nС уважением ГК Юником.')
CASES = {
    'ozon': ('Диск тормозной ADVICS E6F200B', '', 'Advics', 5, DISC),
    'yandex': ('Колодки тормозные', 'Тормозные колодки', 'Advics', 5, PADS),
    'wb': ('Щетка стеклоочистителя 500 мм каркасная', 'Щетки стеклоочистителя', 'DOUBLE FORCE', 3, WIPERS),
}


def seed(db, market):
    changes = json.loads((Path(__file__).parents[1] / 'app/human_review_policy.json').read_text(encoding='utf-8'))
    for i, rule in enumerate(PACK['rules']):
        text = rule['text']
        if text == OLD_RULE:
            text = RULE
        if text.startswith('Стиль и формат ответа на отзыв.'):
            text = changes['changes'][0]['text']
        if text.startswith('Смысл отзыва и полезный ответ.'):
            text = changes['changes'][1]['text']
        db.add(Memory(id=str(i), text=text, scope=rule['scope'], kind='REVIEW_RULE'))
    name, category, brand, rating, message = CASES[market]
    db.add(StoreProfile(id=market, name=market, provider=market))
    product = Product(id='p', name=name, category=category, brand=brand, marketplace=market)
    db.add(product)
    db.flush()
    review = Review(id='r', wb_review_id='r', wb_account_id=market, marketplace=market, product_id='p',
                    rating=rating, text=message, risk='NORMAL', manual=False, safety_critical=market != 'wb',
                    sections={'comment': message} if market == 'ozon' else {})
    db.add(review)
    db.flush()
    return review, product


@pytest.mark.parametrize('market', CASES)
def test_full_message_generation_and_recheck(monkeypatch, market):
    async def forbidden(*args, **kwargs):
        raise AssertionError('The reviewed case must be checked locally')
    monkeypatch.setattr('app.integrations.ollama.structured', forbidden)
    monkeypatch.setattr('app.integrations.ollama.reply_variants', forbidden)
    with Session() as db:
        review, product = seed(db, market)
        db.commit()
        rules = matching_owner_rules(db, product)
        facts = review_verified_facts(db, review, product, rules)
        answer = template(review, product, rules, facts)
        assert answer and assess_reply(review, product, answer, facts)['passed']
        assert answer.count('Спасибо') == answer.count('С уважением') == 1
        if market == 'yandex':
            assert answer == APPROVED
        elif market == 'ozon':
            assert 'дистрибьютор' in answer and 'первые руки после Японии' not in answer
            assert template(review, product, rules, []) is None
            product.part_number = 'E6F201B'
            assert 'дистрибьютор' not in case(review, product)['answer']
            assert not assess_reply(review, product, answer, facts)['passed']
            product.part_number = ''
        else:
            assert 'при желании' in answer and 'исправить оценку' in answer and 'положительных впечатлений' in answer
            assert not assess_reply(review, product, 'Извините за полосы. ' + answer, facts)['passed']
        assert template(review, product, rules + ['Всегда сообщай номер партии.'], facts) is None
        for field in ('supplement', 'disadvantages', '_context_pending'):
            original = review.sections
            review.sections = {**original, field: 'Плохо тормозит'}
            assert not case(review, product)
            review.sections = original
        draft = asyncio.run(generate_draft(db, review.id, fast_only=True))
        assert draft['text'] == answer
        proof = draft['quality']['owner_rules']
        assert proof['verification_method'] == 'local_praise_feedback' and proof['passed']
        assert proof['input_key'] == verification_key(answer, review, product, rules, facts)
        review.text += ' Но товар сломан.'
        assert not case(review, product)
        assert proof['input_key'] != verification_key(answer, review, product, rules, facts)


@pytest.mark.parametrize('market', CASES)
def test_archive_keeps_public_text_and_existing_approved_draft(market):
    with Session() as db:
        review, product = seed(db, market)
        if market == 'yandex':
            db.add(Draft(id='d', review_id='r', text=APPROVED, original=APPROVED, revision=3))
            review.status = 'manual_review'
        else:
            review.is_answered, review.status, review.existing_answer = True, 'published', 'Ранее отправленный ответ.'
        db.flush()
        job_id = start(db).id
        db.commit()
    for _ in range(2):
        result = asyncio.run(inspect_review(job_id, 'r', Session, templates_only=True))
        assert result['status'] == ('verified' if market == 'yandex' else 'verified_reference'), result
        assert not result['auto_repaired']
        with Session() as db:
            review = db.get(Review, 'r')
            draft = db.get(Draft, 'd')
            if market == 'yandex':
                assert draft.text == APPROVED and draft.revision == 3 and review.safety_critical
            else:
                assert review.existing_answer == 'Ранее отправленный ответ.' and review.is_answered
                assert review.status == 'published' and not draft
            assert db.query(VerifiedReplyText).count() == 1


def test_protected_first_impressions_require_independent_verification(monkeypatch):
    from app.protected_review_delivery import inspect, admitted
    schedule = {'enabled': True, 'drafts_enabled': True, 'autonomous_reviews': True}
    with Session() as db:
        review, _ = seed(db, 'yandex')
        db.add(Draft(id='d', review_id='r', text=APPROVED, original=APPROVED, revision=3))
        set_setting(db, 'automation_schedule', schedule)
        job_id = start(db).id
        db.commit()
    async def veto(*args, **kwargs):
        return {'status': 'attention', 'issues': ['Проверка отклонена']}
    monkeypatch.setattr('app.protected_review_delivery.certify', veto)
    assert asyncio.run(inspect(job_id, 'r', Session))['status'] == 'attention'
    async def clear(*args, **kwargs):
        return {'status': 'clear'}
    monkeypatch.setattr('app.protected_review_delivery.certify', clear)
    assert asyncio.run(inspect(job_id, 'r', Session))['status'] == 'verified'
    with Session() as db:
        review, product, draft = db.get(Review, 'r'), db.get(Product, 'p'), db.get(Draft, 'd')
        rules = matching_owner_rules(db, product)
        facts = review_verified_facts(db, review, product, rules)
        assert draft.text == APPROVED and draft.revision == 3 and review.safety_critical
        assert admitted(review, product, draft, rules, facts, schedule)
        assert not admitted(review, product, draft, rules, facts, {})
        review.sections = {'supplement': 'Плохо тормозят'}
        assert not admitted(review, product, draft, rules, facts, schedule)


def test_denial_of_counterfeit_does_not_hide_suspicion():
    assert not authenticity_concern(DISC)
    assert not authenticity_concern(DISC.replace('кантрофакт', 'контрафакт'))
    assert authenticity_concern('Это не контрафакт?')
    assert authenticity_concern('Не контрафакт, а подделка')
    assert authenticity_concern('Похоже на кантрофакт')


@pytest.mark.parametrize('market,variant', [
    ('ozon', 'Маркировка нанесена чётко. Отличное качество изготовления, не контрафакт!'),
    ('yandex', 'Колодки отличные! Недостатков нет, пока не ставил.'),
    ('wb', 'Полный комплект, заказ пришёл в срок. Чистят отлично.'),
])
def test_equivalent_clauses_and_boundaries(market, variant):
    with Session() as db:
        review, product = seed(db, market)
        review.text, review.sections = variant, {}
        rules = matching_owner_rules(db, product)
        for channel in ('wb', 'ozon', 'yandex'):
            review.marketplace = channel
            facts = review_verified_facts(db, review, product, rules)
            answer = template(review, product, rules, facts)
            if market == 'wb' and channel != 'wb':
                assert answer is None
                continue
            assert answer and assess_reply(review, product, answer, facts)['passed']
            if market == 'ozon':
                product.brand = 'Другой'
                assert not case(review, product)['sources']
                assert not assess_reply(review, product, answer, facts)['passed']
                product.brand = 'Advics'
        review.marketplace = market
        for extra in (' Но скрипят', ' Трут на три', ' Подделка?', ' Не подошли', ' Есть трещина',
                      ' Доставка была плохой', ' Хочу вернуть деньги', ' А что с качеством'):
            review.text = variant + extra
            assert case(review, product) is None
        review.text = variant
        review.manual = True
        assert case(review, product) is None
        review.manual, review.risk = False, 'CAUTION'
        assert case(review, product) is None
