"""Regression with the synthetic Ozon review and actual Qwen candidate."""
from types import SimpleNamespace
import pytest

from app.reply_policy import semantic_reply_issues
from app.reply_text_integrity import (fact_issues, text_issues, technical_claims,
    INTERNAL_FIELD_ISSUE, CONFIRMED_INSTRUCTION_ISSUE)
from app.safety import validate_reply
from app.services import assess_reply

REVIEW = SimpleNamespace(text='Понравился удобный корпус. Коробка помята, не хватает одной детали.',
                         rating=4, marketplace='ozon', risk='NORMAL', manual=False, safety_critical=False)
PRODUCT = SimpleNamespace(name='Синтетический органайзер', category='Органайзеры', facts=[], brand='TEST')
FALSE_PASS = ('Здравствуйте! Приношу свои извинения за недостачу в комплекте и состояние упаковки, '
              'которые могли привести к повреждению товара при доставке. Благодарю Вас за понимание. '
              'Буду рад помочь с применением органайзера по подтверждённой инструкции из verified_usage_instruction. '
              'Также обратите внимание на состояние упаковки для предотвращения таких проблем в будущем, '
              'используйте проверенные средства по уходу для сохранности товара. С уважением, Магазин ТЕСТ.')
PRAISE = 'учесть отмеченное покупателем удобство корпуса'
DAMAGE = 'не предполагать повреждение товара из-за упаковки без сообщения покупателя'
CARE = 'не добавлять советы по уходу при жалобе только на получение товара'


def test_actual_v11_false_pass_is_now_locally_rejected_all_five_reasons():
    quality = assess_reply(REVIEW, PRODUCT, FALSE_PASS, [])
    assert not quality['passed']
    assert {INTERNAL_FIELD_ISSUE, CONFIRMED_INSTRUCTION_ISSUE, PRAISE, DAMAGE, CARE} <= set(quality['issues'])
    with pytest.raises(ValueError, match=INTERNAL_FIELD_ISSUE):
        validate_reply(FALSE_PASS)


@pytest.mark.parametrize('label', ['verified_usage_instruction', 'VERIFIED_FACTS', 'owner_rules', 'required_style',
    'buyer_message', 'required_response_facets', 'acknowledge_each_reported_issue', 'conditional_procedure',
    'previous_answer', 'internal_analysis', 'review_context_proof'])
def test_exact_schema_marker_not_public_text(label):
    assert INTERNAL_FIELD_ISSUE in text_issues(f'Ответ: {label}.')
    with pytest.raises(ValueError, match=INTERNAL_FIELD_ISSUE):
        validate_reply(f'Ответ: {label}.')


@pytest.mark.parametrize('answer', ['Артикул A_69/TEST-2026.', 'Серия verified_usage_instruction_v2-SKU.',
                                   'Соблюдайте инструкцию на упаковке конкретного товара.',
                                   'Нет подтверждённой инструкции по применению.'])
def test_normal_sku_and_neutral_instruction_language_not_blocked(answer):
    assert INTERNAL_FIELD_ISSUE not in text_issues(answer)
    assert CONFIRMED_INSTRUCTION_ISSUE not in fact_issues(answer, [])


def test_claim_checked_instruction_requires_actual_verified_usage_evidence():
    answer = 'Для применения пользуйтесь средством по подтверждённой инструкции.'
    assert technical_claims(answer)  # fixed-text publication must also recheck
    assert CONFIRMED_INSTRUCTION_ISSUE in fact_issues(answer, [])
    instruction = {'kind':'instruction','text':'Распылите средство и протрите тканью.',
                   'verification_status':'VERIFIED'}
    assert CONFIRMED_INSTRUCTION_ISSUE not in fact_issues(answer, [instruction])
    assert CONFIRMED_INSTRUCTION_ISSUE in fact_issues(answer, [{**instruction,'verification_status':'UNVERIFIED'}])
    assert CONFIRMED_INSTRUCTION_ISSUE in fact_issues(answer, [{'kind':'card','text':'Объём: 500 мл.',
                                                                 'verification_status':'VERIFIED'}])


@pytest.mark.parametrize('praise', ['Спасибо, что отметили удобство корпуса.',
                                  'Рады, что Вам удобно пользоваться корпусом.',
                                  'Благодарим, что Вы оценили удобный корпус.'])
def test_good_acknowledgment_and_receipt_support_not_rejected(praise):
    if praise.startswith('Рады'):
        praise = 'Спасибо за отзыв! ' + praise
    answer = (praise + ' Нам жаль, что коробка помята и в комплекте не хватает детали. '
              'Для проверки ситуации обратитесь в официальную поддержку маркетплейса.')
    assert not ({PRAISE,DAMAGE,CARE} & set(semantic_reply_issues(REVIEW, PRODUCT, answer)))
    assert assess_reply(REVIEW, PRODUCT, answer, [])['passed']


@pytest.mark.parametrize('bad_praise', ['Спасибо за отзыв о корпусе.', 'Рады, что корпус удобным не назовёте.',
                                       'Благодарим, что корпус неудобный.', 'Спасибо за отзыв.'])
def test_generic_or_negative_acknowledgment_is_not_praise(bad_praise):
    answer = bad_praise + ' Нам жаль, что коробка помята и не хватает детали.'
    assert PRAISE in semantic_reply_issues(REVIEW, PRODUCT, answer)


@pytest.mark.parametrize('text', ['Не понравился корпус. Коробка помята.',
                                 'Корпус удобным не назову. Коробка помята.',
                                 'Понравился удобный корпус. Цвет понравился. Коробка помята.'])
def test_absent_or_multiple_praise_does_not_require_one_specific_feature(text):
    review = SimpleNamespace(**{**vars(REVIEW), 'text':text})
    assert PRAISE not in semantic_reply_issues(review, PRODUCT, 'Спасибо за отзыв.')


def test_explicit_report_of_item_damage_does_not_trigger_speculation_guard():
    review = SimpleNamespace(**{**vars(REVIEW), 'text':'Коробка помята, товар сломан, не хватает одной детали.'})
    assert DAMAGE not in semantic_reply_issues(review, PRODUCT,
        'Нам жаль, что товар сломан, коробка помята и не хватает детали.')
    assert DAMAGE not in semantic_reply_issues(REVIEW, PRODUCT,
        'По отзыву невозможно установить причину. Для проверки ситуации обратитесь в официальную поддержку.')


def test_usage_question_not_classified_as_receipt_only_care():
    review = SimpleNamespace(**{**vars(REVIEW), 'text':'Коробка помята. Чем лучше чистить органайзер?'})
    # Explicit question has different rules. Other product-fact guards still apply.
    assert CARE not in semantic_reply_issues(review, PRODUCT,
        'Используйте проверенные средства по уходу.')
