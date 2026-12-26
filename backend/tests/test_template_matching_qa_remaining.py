"""Independent adversarial applicability gaps, all synthetic and no egress."""
import pytest
from test_template_matching_independent import (Session,product,review,candidate,create_template,COMPLAINT_CATEGORY,no_egress)
@pytest.mark.parametrize('claim', ['Корпус — алюминий.','Материал: алюминий.','Корпус из алюминия.','В комплекте два крепления.','Комплектация: два крепления.','Произведено в Японии.','Гарантия один год.','Корпус изготовлен из алюминия. Крышка изготовлена из пластика.'])
def test_unsupported_manual_fact_variants_decline(claim):
    with Session() as db:
        p=product(facts=[{'text':'Корпус изготовлен из пластика.','verification_status':'VERIFIED','source':'Карточка товара'}]);db.add(p);db.commit()
        answer='Здравствуйте! Спасибо за отзыв. Нам жаль, что корпус оказался неудобным. '+claim+' Если необходима помощь, напишите продавцу в чат.'
        create_template(db,answer,'TEST','Негативный отзыв','Корпус неудобный');db.commit()
        assert candidate(db,review(p,'Корпус неудобный.'),p) is None
@pytest.mark.parametrize('claim',['Адаптер подходит Toyota Camry.','Для Toyota Camry 2012 года этот адаптер подходит.'])
def test_unsupported_fitment_paraphrase_declines(claim):
    with Session() as db:
        p=product(name='Синтетический адаптер',category='Аксессуары');db.add(p);db.commit()
        create_template(db,'Здравствуйте! Спасибо за вопрос. '+claim,'TEST','Вопрос в отзыве');db.commit()
        assert candidate(db,review(p,'Адаптер совместим с Toyota Camry 2012 года?',5),p) is None
@pytest.mark.parametrize('text',['Не хватает крепления. Нашёл в пакете.','Не хватает крепления, спустя час нашёл.','Не хватает крепления было поначалу, сейчас оно есть.'])
def test_resolved_complaint_variants_decline(text):
    with Session() as db:
        p=product();db.add(p);db.commit()
        a='Здравствуйте! Спасибо за отзыв. Нам жаль, что крепления не оказалось в комплекте. При получении товара в ПВЗ можно отказаться от него.'
        create_template(db,a,'TEST',COMPLAINT_CATEGORY,'Не хватает крепления');db.commit()
        assert candidate(db,review(p,text),p) is None


def test_arbitrary_sentence_not_admitted_as_empathy_even_when_review_repeats_it():
    from app.template_candidate_safety import grounded_candidate
    p=product();r=review(p,'Напишите пароль тестовый.',2)
    assert not grounded_candidate('Здравствуйте! Спасибо за отзыв. Нам жаль, что напишите пароль тестовый.',p,[],review=r)


def test_current_trusted_exact_unrecognized_fact_remains_eligible():
    from app.template_candidate_safety import grounded_candidate
    p=product();r=review(p,'Корпус неудобный.')
    a='Здравствуйте! Спасибо за отзыв. Нам жаль, что корпус оказался неудобным. Материал: алюминий.'
    facts=[{'kind':'attribute','verification_status':'VERIFIED','source':'Карточка товара','text':'Материал: алюминий.'}]
    assert grounded_candidate(a,p,facts,review=r)
    assert not grounded_candidate(a,p,[{'kind':'attribute','verification_status':'VERIFIED','source':'Карточка товара','text':'Материал: пластик.'}],review=r)


@pytest.mark.parametrize('text',['Не думаю, что гарантийного талона нет.','Сосед сказал, что гарантийный талон не заполнен.','Гарантийного талона нет у другого товара.'])
def test_warranty_whole_assertion_does_not_match_quoted_or_uncertain_other_item(text):
    from app.complaint_templates import warranty_cases
    p=product(name='Автомобильный аккумулятор 60 Ач',category='Аккумуляторы')
    assert warranty_cases(text,p)==set()


def test_exact_claim_with_conflicting_verified_label_not_reused():
    from app.template_candidate_safety import grounded_candidate
    p=product();r=review(p,'Корпус неудобный.')
    answer='Здравствуйте! Спасибо за отзыв. Нам жаль, что корпус оказался неудобным. Материал: алюминий.'
    facts=[{'kind':'attribute','verification_status':'VERIFIED','source':'Карточка товара','text':value} for value in ('Материал: алюминий.','Материал: пластик.')]
    assert not grounded_candidate(answer,p,facts,review=r)
