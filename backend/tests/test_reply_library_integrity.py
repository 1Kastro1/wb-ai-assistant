import pytest
from sqlalchemy import select
from app.db import Product, Review, Session, VerifiedReplyContext, VerifiedReplyText
from app.reply_text_integrity import fact_issues, text_issues
from app.safety import validate_reply
from app.template_integrity import audit, archived, courtesy_family, report
from app.verified_reply_library import remember, variants, saved_review_templates

WRONG = 'Здравствуйте! Спасибо, что поделились опытом. Нам жаль, что запах этого ароматизатора совершенно Вам не подошёл. Ароматы воспринимаются очень индивидуально.'
JSON_REPLY = 'Здравствуйте! {"text":"Спасибо за отзыв","verified_at":"2026-10-13T10:17:55Z"}'
GOOD = 'Здравствуйте! Спасибо за отзыв. Приносим извинения за неполную комплектацию и состояние упаковки. При получении в ПВЗ можно отказаться от товара.'
VERDICT = {'checked': True, 'passed': True, 'issues': []}


@pytest.mark.parametrize('bad', [
    JSON_REPLY, 'Здравствуйте! Ваша нежная текстура и приятный аромат радуют Вас.',
    'Спасибо за добрые слова о вкусе ароматизатора!',
    'Попробуйте проверить совместимость с другим составом перед применением.',
    'Рады, что результат очистки Вас порадовал.',
])
def test_bad_public_text_is_never_validated(bad):
    assert text_issues(bad)
    with pytest.raises(ValueError):
        validate_reply(bad)


def test_quarantine_keeps_original_proofs_and_only_excludes_invalid_contexts():
    with Session() as db:
        db.add(Product(id='p', name='Набор ароматизаторов GIGA GX Gucini', brand='EIKOSHA', category='Ароматизаторы'))
        db.flush()
        db.add_all([
            Review(id='bad', wb_review_id='bad', product_id='p', rating=2, marketplace='wb',
                   text='Вместо заявленных 4-ёх ароматических стиков в коробке было всего 2. Упаковка видимо вскрывалась.',
                   is_answered=True, existing_answer=WRONG),
            Review(id='odor', wb_review_id='odor', product_id='p', rating=2, marketplace='wb',
                   text='Запах не понравился.'),
        ])
        db.flush()
        tid = remember(db, 'bad', 'exact', WRONG, VERDICT, source='bad', marketplace='wb')
        remember(db, 'good', 'exact', GOOD, VERDICT, source='bad', marketplace='wb')
        remember(db, 'json', 'exact', JSON_REPLY, VERDICT, source='odor', marketplace='wb')
        # The same wrong-context text can be valid for a real scent complaint.
        remember(db, 'odor', 'exact', WRONG, VERDICT, source='odor', marketplace='wb')
        db.commit()
        plan = audit(db)
        assert plan['quarantined_contexts'] >= 2 and not report(db)
        assert not any(archived(x.verdict) for x in db.scalars(select(VerifiedReplyContext)))
        result = audit(db, apply=True); db.commit()
        assert result['quarantined_contexts'] >= 2
        assert not variants(db, 'bad', 'exact') and not variants(db, 'json', 'exact')
        assert variants(db, 'good', 'exact')
        assert variants(db, 'odor', 'exact')
        assert db.get(VerifiedReplyText, tid).text == WRONG
        assert db.get(Review, 'bad').existing_answer == WRONG
        assert len(list(db.scalars(select(VerifiedReplyContext)))) == 4
        assert all('verified_at' not in x['text'] for x in saved_review_templates(db, limit=None)['items'])
        assert audit(db, apply=True)['quarantined_contexts'] == result['quarantined_contexts']


def test_technical_claims_are_bound_to_actual_facts():
    answer = 'В карточке указано 5000 K. Оставьте средство на 30–60 секунд. Подходящий артикул Wildberries 58434122.'
    assert len(fact_issues(answer, [])) == 3
    facts = [{'text':'Цветовая температура 5000 К. Время выдержки 30-60 секунд. Артикул Wildberries 58434122.',
              'verification_status':'VERIFIED'}]
    assert not fact_issues(answer, facts)
    facts[0]['verification_status'] = 'UNVERIFIED'
    assert len(fact_issues(answer, facts)) == 3
    assert not fact_issues('Жаль, что спустя 30 секунд средство перестало работать.', [])


def test_grouping_is_limited_to_known_courtesy_variants():
    first = 'Добрый день! Спасибо, что оценили покупку! Желаем приятного использования!\nС уважением ГК Юником.'
    second = 'Добрый день! Спасибо, что оценили покупку! Желаем Вам приятных впечатлений от её использования!\nС уважением ГК Юником.'
    assert courtesy_family(first) and courtesy_family(first) == courtesy_family(second)
    assert not courtesy_family(first.replace('приятного использования', 'использования 30 секунд'))
    assert courtesy_family(first) != courtesy_family('Здравствуйте! Спасибо за отзыв! Рады, что аромат Вам понравился. Пусть он и дальше радует Вас!')


def test_exact_lamp_title_and_general_comparison_are_not_wrong_article_claims():
    from types import SimpleNamespace
    product = SimpleNamespace(name='Лампа H27/2 галогенная 12В 27Вт 4000K')
    answer = 'В карточке указана цветовая температура 4000 K: такой свет теплее, чем у ламп 5000–6000 K.'
    assert not fact_issues(answer, [], product)
    assert fact_issues(answer.replace('4000 K', '4500 K'), [], product)
    assert fact_issues(answer, [{'text':'Цветовая температура 4500 К','verification_status':'VERIFIED'}], product)


def test_apology_only_generic_reply_is_not_a_reusable_solution():
    from types import SimpleNamespace
    from app.reply_text_integrity import reusable_context_issues
    from app.reply_policy import analyze_customer_message, contextual_complaint_reply
    review = SimpleNamespace(text='Средство протекло, не помогло.', rating=1, sections={})
    generic = contextual_complaint_reply(analyze_customer_message(review.text, review.rating))
    assert reusable_context_issues(review, generic)
    assert not reusable_context_issues(review, generic+' Если заказ уже получен, обратитесь в поддержку маркетплейса.')
