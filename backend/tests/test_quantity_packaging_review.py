from types import SimpleNamespace

import pytest

from app.reply_policy import (
    analyze_customer_message, opened_packaging, quantity_shortage,
    semantic_reply_issues, verified_stick_count,
)
from app.review_cases import specific_review_case
from app.safety import review_intent, rule_reply

# Synthetic reproduction of the reported failure, without customer identifiers.
MESSAGE = (
    'Вместо заявленных 4-ёх ароматических стиков в коробке было всего 2 (два). '
    'Упаковка видимо вскрывалась, обклеена обычным скотчем. '
    'Хорошо, что брал для себя, не в подарок, неприятно дарить в таком состоянии.'
)
BAD = (
    'Здравствуйте! Благодарим за отзыв. Искренне сожалеем, что аромат показался '
    'Вам резким и оставил неприятное впечатление. Восприятие запахов индивидуально.'
)


def objects(message=MESSAGE, marketplace='wb', facts=None, sections=None):
    return (
        SimpleNamespace(text=message, sections=sections or {}, rating=2, risk='NORMAL', marketplace=marketplace),
        SimpleNamespace(name='Набор ароматизаторов GIGA GX Gucini 2 шт 056027',
                        brand='EIKOSHA', category='Ароматизаторы', facts=facts or []),
    )


@pytest.mark.parametrize('message', [
    'Вместо заявленных 4-ёх стиков было всего 2.',
    'Вместо четырёх ароматических стиков пришли два.',
    'Вместо двух отправили один.',
    'Получил 2 стика вместо 4.',
    'Прислали одну вместо двух.',
    'Вместо 10 штук положили 7.',
])
def test_quantity_shortage_compares_actual_counts(message):
    assert quantity_shortage(message)


@pytest.mark.parametrize('message', [
    'Вместо 2 стиков пришли 4.',
    'Вместо двух пришли два.',
    'Вместо 4 мм пришло 2 мм.',
    'Вместо 4 литров пришло 2 литра.',
    'В комплекте два держателя и четыре стика.',
])
def test_not_a_shortage(message):
    assert not quantity_shortage(message)


@pytest.mark.parametrize('message', ['Упаковка видимо вскрывалась.', 'Коробка уже вскрыта.'])
def test_suspected_opened_packaging(message):
    assert opened_packaging(message)


@pytest.mark.parametrize('message', ['Коробка не вскрыта.', 'Упаковка не вскрывалась.', 'Коробку вскрыл сам.'])
def test_opening_negation_or_customer_action(message):
    assert not opened_packaging(message)


def test_combined_review_is_not_an_odor_complaint():
    review, product = objects()
    analysis = analyze_customer_message(MESSAGE, 2)
    assert set(analysis['complaints']) == {'MISSING_PARTS', 'PACKAGING_ISSUE'}
    assert review_intent(MESSAGE) == 'MISSING_PARTS'
    assert review_intent('Ароматические стики, неприятно дарить в такой коробке.') != 'ODOR_COMPLAINT'
    assert review_intent('Запах оказался очень неприятным.') == 'ODOR_COMPLAINT'
    assert review_intent('Аромат очень резкий.') == 'ODOR_COMPLAINT'
    assert semantic_reply_issues(review, product, BAD)
    assert any('комплектац' in issue for issue in semantic_reply_issues(review, product, BAD))


def test_combined_reply_acknowledges_both_and_advises_refusal_without_inventing_count():
    review, product = objects()
    case = specific_review_case(review, product)
    assert case['key'] == 'quantity_and_packaging'
    reply = rule_reply(review, product)
    assert reply == case['answer']
    assert all(word in reply.lower() for word in ('извин', 'комплектаци', 'упаковк', 'отказаться', 'пункте выдачи'))
    assert '4 ароматических стика' not in reply
    assert not semantic_reply_issues(review, product, reply)
    invented = reply + ' В комплекте должно быть 4 ароматических стика.'
    assert any('количество стиков' in issue for issue in semantic_reply_issues(review, product, invented))


def test_complete_review_sections_and_already_received_order():
    review, product = objects('Вместо четырёх стиков пришли два.', sections={
        'disadvantages': 'Упаковка видимо вскрывалась. Уже получил заказ.',
    })
    reply = rule_reply(review, product)
    assert 'упаковк' in reply and 'поддержку' in reply
    assert 'отказаться' not in reply
    assert not semantic_reply_issues(review, product, reply)


def test_verified_card_count_is_used_and_conflicts_are_not():
    fact = {'text': 'Комплектация: 2 держателя, 4 ароматических стика.',
            'source': 'Карточка товара', 'verification_status': 'VERIFIED'}
    review, product = objects(facts=[fact])
    assert verified_stick_count(product) == 4
    reply = rule_reply(review, product)
    assert 'В карточке товара указано 4 ароматических стика.' in reply
    assert not semantic_reply_issues(review, product, reply)
    wrong = reply.replace('4 ароматических', '3 ароматических')
    assert semantic_reply_issues(review, product, wrong)
    for facts in (
        [{**fact, 'verification_status': 'UNVERIFIED'}],
        [{**fact, 'source': 'Непроверенный поисковый результат'}],
        [{**fact, 'text': 'Комплектация: 2 держателя, в каждом по 2 стика.'}],
        [fact, {**fact, 'text': 'В комплекте 2 ароматических стика.'}],
    ):
        product.facts = facts
        assert verified_stick_count(product) is None
        assert 'В карточке товара указано' not in rule_reply(review, product)


@pytest.mark.parametrize('marketplace', ['ozon', 'yandex'])
def test_other_marketplaces_keep_platform_neutral_advice(marketplace):
    review, product = objects(marketplace=marketplace)
    answer = rule_reply(review, product)
    assert 'поддержку маркетплейса' in answer
    assert 'пункте выдачи' not in answer
