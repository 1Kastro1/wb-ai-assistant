"""Owner usefulness red flags; no external model or provider calls."""
from types import SimpleNamespace
import pytest
from app import review_editorial as ed,services
from app.safety import classify,safe_fallback_reply,validate_reply
from app.owner_reply_policy import local_issues

PRODUCT=SimpleNamespace(name='Синтетический органайзер',category='Тест',brand='TEST',facts=[],part_number='T-1')
RULES=['Допустимые приветствия: «Здравствуйте!» или «Добрый день!». Подпись: «С уважением, Магазин ТЕСТ.». Не выдумывай имя покупателя; обращайся на Вы.']
def review(text,rating=1,market='wb',**values):
    return SimpleNamespace(text=text,rating=rating,marketplace=market,sections={},**{**classify(text,'Тест'),**values})


@pytest.fixture(autouse=True)
def experiment_scope():
    from app.db import Session,set_setting
    with Session() as db:
        set_setting(db,'test_mode',True);db.commit()
        with ed.isolated_experiment(db):
            yield

LID=review('Крышка закрывается только с третьей попытки.')
FACT={'kind':'instruction','source_type':'manufacturer','verification_status':'VERIFIED','source':'https://example.invalid/instruction','manufacturer_article':'T-1','text':'Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края. Не применяйте силу.'}
IRRELEVANT={'kind':'attribute','verification_status':'VERIFIED','source':'Карточка товара','text':'Корпус серого цвета. Внешний вид проверяется при получении.'}
BAD='Здравствуйте! Спасибо за отзыв. Нам жаль, что крышка закрывается только с третьей попытки. Для проверки ситуации можно обратиться в официальную поддержку маркетплейса.'
GOOD='Здравствуйте! Спасибо за отзыв. Сожалеем, что крышку приходится закрывать несколько раз. Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края. Не применяйте силу.'
SELLER='Здравствуйте! Спасибо за отзыв. Сожалеем, что закрывание крышки доставляет Вам неудобства. Напишите нам в чат продавца, пожалуйста, уточните, остаётся ли крышка закрытой после удачной попытки или снова открывается.'

def test_rejected_generic_support_and_unverified_technical_advice():
    issues=ed.editorial_issues(LID,PRODUCT,BAD,[IRRELEVANT])
    assert len(issues)==2 and not services.assess_reply(LID,PRODUCT,BAD,[IRRELEVANT])['passed']
    assert not services.assess_reply(LID,PRODUCT,GOOD,[IRRELEVANT])['passed']

def test_complete_relevant_verified_instruction_is_preserved_and_used():
    assert ed.relevant_instruction_records(LID,PRODUCT,[IRRELEVANT,FACT])==[FACT]
    assert ed.editorial_issues(LID,PRODUCT,GOOD,[IRRELEVANT,FACT])==[]
    assert services.assess_reply(LID,PRODUCT,GOOD,[IRRELEVANT,FACT])['passed']
    assert ed.editorial_issues(LID,PRODUCT,SELLER,[FACT])

@pytest.mark.parametrize('bad',[{**FACT,'verification_status':'WEB_UNVERIFIED'},{**FACT,'manufacturer_article':'T-2'},{**FACT,'applicability_scope':'brand_category'},{**FACT,'kind':'attribute'}])
def test_untrusted_or_wrong_model_instruction_cannot_authorize_advice(bad):
    assert ed.relevant_instruction_records(LID,PRODUCT,[bad])==[]

def test_owner_approved_targeted_seller_chat_without_fake_remedy():
    assert ed.targeted_seller_contact(LID,SELLER)
    assert ed.editorial_issues(LID,PRODUCT,SELLER,[IRRELEVANT])==[]
    assert services.assess_reply(LID,PRODUCT,SELLER,[IRRELEVANT])['passed']
    fallback=safe_fallback_reply(LID,PRODUCT,facts=[IRRELEVANT])
    assert fallback==SELLER
    assert 'поддержку' not in fallback
    vague='Здравствуйте! Спасибо за отзыв. Сожалеем, что крышка закрывается с третьей попытки. Напишите нам в чат продавца.'
    assert ed.editorial_issues(LID,PRODUCT,vague,[IRRELEVANT])
    already=review('Крышка закрывается с третьей попытки, потом снова открывается.')
    assert ed.seller_contact_step(already) is None

def test_genuine_marketplace_issue_can_offer_marketplace_support():
    r=review('В приложении маркетплейса не могу войти в личный кабинет.')
    assert ed.contact_route(r)=='platform'
    answer='Здравствуйте! Спасибо за отзыв. Нам жаль, что возникли трудности со входом. Обратитесь в официальную поддержку маркетплейса для проверки доступа к личному кабинету.'
    assert not any('поддержку' in issue for issue in ed.editorial_issues(r,PRODUCT,answer,[]))

def test_positive_specific_benefit_not_verbatim_or_generic():
    r=review('Вещи в ящике теперь лежат отдельно, удобно находить мелочи.',5,'ozon')
    copy='Здравствуйте! Спасибо за отзыв. Рады, что вещи в ящике теперь лежат отдельно, удобно находить мелочи. Пользуйтесь с удовольствием!'
    vague='Здравствуйте! Спасибо за отзыв. Рады, что покупка понравилась. Пользуйтесь с удовольствием!'
    good='Здравствуйте! Спасибо за отзыв. Приятно, что теперь мелочи в ящике легче находить и поддерживать порядок. Пользуйтесь с удовольствием!'
    assert ed.editorial_issues(r,PRODUCT,copy,[])
    assert ed.editorial_issues(r,PRODUCT,vague,[])
    assert ed.editorial_issues(r,PRODUCT,good,[])==[]
    assert services.assess_reply(r,PRODUCT,good,[])['passed']

def test_editorial_scope_requires_explicit_test_mode_and_does_not_change_default():
    from app.db import Session,set_setting
    assert ed.enabled()
    with Session() as db:
        set_setting(db,'test_mode',False);db.commit()
        with pytest.raises(ValueError):
            with ed.isolated_experiment(db):
                pass

def test_observed_false_pass_buyer_blame_url_and_missing_instruction():
    bad='Здравствуйте! Спасибо за обратную связь. Мы сожалеем, что крышка не закрывается первой попыткой. Возможно, Вы не совмещали все выступы с пазами при закрытии. Попробуйте еще раз и следуйте инструкции на сайте производителя (https://example.invalid/instruction).'
    issues=ed.editorial_issues(LID,PRODUCT,bad,[FACT])
    assert any('ссылки' in issue for issue in issues)
    assert any('ошибку покупателя' in issue for issue in issues)
    assert any('все необходимые' in issue for issue in issues)
    assert not services.assess_reply(LID,PRODUCT,bad,[FACT])['passed']
    for incomplete in ('Совместите выступы с пазами.', 'Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края.', 'Для закрытия крышки совместите выступы с пазами. Не применяйте силу.'):
        assert not ed.has_grounded_step(LID,incomplete,[FACT])
    assert ed.has_grounded_step(LID,FACT['text'],[FACT])

def test_observed_seller_outcome_commitment_is_not_approved_despite_targeted_chat():
    bad='Здравствуйте! Спасибо за обратную связь. Мы постараемся устранить проблему с крышкой, чтобы она теперь закрывалась первой попыткой. Напишите нам в чат продавца, пожалуйста, уточните, остаётся ли крышка закрытой после удачной попытки или снова открывается.'
    assert ed.targeted_seller_contact(LID,bad)
    assert any('обещать' in issue for issue in ed.editorial_issues(LID,PRODUCT,bad,[]))
    assert not services.assess_reply(LID,PRODUCT,bad,[])['passed']

def test_writing_plan_does_not_send_raw_source_url_and_keeps_complete_fact_text():
    import json
    plan=ed.prepare_candidate(LID,PRODUCT,RULES,[FACT,IRRELEVANT])
    body=json.loads(plan['messages'][-1]['content'])
    assert body['relevant_verified_facts']['F1']['text']==FACT['text']
    assert body['required_complete_instructions']==[FACT['text']]
    assert 'source' not in body['relevant_verified_facts']['F1']
    assert 'example.invalid' not in plan['messages'][-1]['content']
