from types import SimpleNamespace
import pytest
from app import review_editorial as ed, review_fact_modality as modality, review_autonomy
from app import services
from app.owner_reply_policy import local_issues
from test_review_editorial import review, PRODUCT, RULES, FACT, IRRELEVANT, experiment_scope

@pytest.mark.parametrize('reply',[
    'Внешний вид проверен при получении.',
    'Внешний вид был проверен при получении товара.',
    'При получении товара внешний вид был осмотрен.',
    'Внешний вид при получении проверен.',
    'Проверка внешнего вида была проведена при получении.',
])
def test_unobserved_receipt_event(reply):
    r=review('Вещи в ящике теперь лежат отдельно, удобно находить мелочи.',5)
    assert modality.issues(r,reply)==[modality.ISSUE]
    assert modality.ISSUE in local_issues(reply,[],r)
    assert not services.assess_reply(r,PRODUCT,'Здравствуйте! Спасибо за отзыв. '+reply,[IRRELEVANT])['passed']
    quality={'passed':True,'owner_rules':{'passed':True,'checked':True},'delivery_evidence_key':'old'}
    assert 'delivery_evidence_key' not in review_autonomy.record_evidence(quality,r,PRODUCT,RULES,[IRRELEVANT],reply)
    draft=SimpleNamespace(text=reply,quality=quality,model='test',generation_timing={})
    assert review_autonomy.delivery_issue(r,PRODUCT,draft,RULES,[IRRELEVANT],{})==review_autonomy.CONTENT_STALE

@pytest.mark.parametrize('reply',[
    'Внешний вид проверяется при получении.',
    'Проверьте внешний вид при получении.',
    'Внешний вид будет проверен при получении.',
    'Внешний вид не был проверен при получении.',
    'Если внешний вид проверен при получении, уточните результат.',
    'Внешний вид проверен при получении?',
    'Нельзя утверждать, что «внешний вид проверен при получении».',
])
def test_valid_nonassertions(reply):
    assert not modality.issues(review('Товар понравился.',5),reply)

@pytest.mark.parametrize('buyer',[
    'Проверил внешний вид при получении.',
    'При получении внешний вид проверила.',
    'Я проверил внешний вид товара при получении.',
])
def test_explicit_buyer_observation(buyer):
    assert not modality.issues(review(buyer),'Внешний вид проверен при получении.')

@pytest.mark.parametrize('buyer',[
    'Проверил упаковку при получении.',
    'Внешний вид проверяется при получении.',
    'Внешний вид не проверен при получении.',
    'В карточке написано: «Внешний вид проверен при получении».',
])
def test_buyer_cites_instruction_not_observation(buyer):
    assert modality.issues(review(buyer),'Внешний вид проверен при получении.')

OPEN={**FACT,'text':'Для открытия крышки нажмите на выступ и поверните его. Не применяйте силу.'}
CLOSE=FACT
BOTH={**FACT,'text':CLOSE['text']+' '+OPEN['text']}

@pytest.mark.parametrize('text,facts,selected',[
    ('Крышка закрывается только с третьей попытки.',[OPEN],[]),
    ('Крышка открывается с трудом.',[CLOSE],[]),
    ('Крышка закрывается туго.',[OPEN,CLOSE],[CLOSE]),
    ('Крышка открывается туго.',[CLOSE,OPEN],[OPEN]),
    ('Крышка закрывается туго и открывается с трудом.',[OPEN],[]),
    ('Крышка закрывается туго и открывается с трудом.',[OPEN,CLOSE],[OPEN,CLOSE]),
    ('Крышка закрывается туго и открывается с трудом.',[BOTH],[BOTH]),
    ('Крышка закрывается туго.',[BOTH],[]),
    ('Крышка открывается легко, но закрывается туго.',[OPEN,CLOSE],[CLOSE]),
    ('Крышка не закрывается.',[CLOSE],[CLOSE]),
    ('Крышка закрывается не сразу.',[CLOSE],[CLOSE]),
    ('Крышка закрывается не туго.',[CLOSE],[]),
    ('Крышка плохо закрывается и открывается.',[CLOSE,OPEN],[]),
    ('Если крышка закрывается туго, что делать?',[CLOSE],[]),
    ('Крышка заедает.',[CLOSE,OPEN],[]),
    ('Защёлка заедает.',[CLOSE,OPEN],[]),
])
def test_direction_record_selection(text,facts,selected):
    assert ed.relevant_instruction_records(review(text),PRODUCT,facts)==selected

def test_direction_grounded_answer_and_seller_clarification():
    closing=review('Крышка закрывается туго.')
    opening=review('Крышка открывается туго.')
    assert not ed.has_grounded_step(closing,OPEN['text'],[OPEN])
    assert not ed.has_grounded_step(opening,CLOSE['text'],[CLOSE])
    assert ed.has_grounded_step(closing,CLOSE['text'],[CLOSE])
    assert ed.has_grounded_step(opening,OPEN['text'],[OPEN])
    assert ed.seller_contact_step(closing)
    assert ed.seller_contact_step(opening) is None
    assert ed.seller_contact_step(review('Крышка не открывается и не закрывается.')) is None

def test_scaffold_closed_selection_and_binding():
    from app.review_action_cards import prepare, render_choice
    r=review('Крышка закрывается только с третьей попытки.')
    plan=prepare(r,PRODUCT,RULES,[FACT])
    assert plan['scaffold']['slots']==['greeting','gratitude','empathy','verified_instruction','signature']
    assert len(plan['scaffold']['instruction_records'])==1
    assert render_choice({'choice':'B'},plan,r,PRODUCT,RULES,[FACT])==plan['candidates']['B']
    with pytest.raises(ValueError):
        render_choice({'choice':'B'},{**plan,'scaffold':{}},r,PRODUCT,RULES,[FACT])
    with pytest.raises(ValueError):
        render_choice({'choice':'B'},plan,r,PRODUCT,RULES,[FACT,IRRELEVANT])
    chat=prepare(r,PRODUCT,RULES,[IRRELEVANT])
    assert 'seller_clarification' in chat['scaffold']['slots']
    praise=prepare(review('Вещи в ящике теперь лежат отдельно, удобно находить мелочи.',5),PRODUCT,RULES,[])
    assert praise['scaffold']['slots']==['greeting','gratitude','observed_benefit','signature']

@pytest.mark.parametrize('buyer',[
    'Продавец сказал, что внешний вид проверен при получении.',
    'По словам сотрудника внешний вид был осмотрен при получении.',
    'Другой покупатель проверил внешний вид при получении.',
    'Внешний вид был проверен при получении. Но нет, я его не проверял.',
    'Проверила внешний вид при получении, но не этого товара.',
    'Внешний вид был проверен при получении.',
    'Проверил внешний вид при получении. Но на самом деле не проверял.',
])
def test_attributed_disputed_or_wrong_item_never_proves_receipt(buyer):
    from app.bulk_publication import owner_content_issues
    from app.owner_reply_policy import saved_rule_quality, fingerprint
    r=review(buyer,5)
    reply='Здравствуйте! Спасибо за отзыв. Внешний вид проверен при получении.'
    assert modality.issues(r,reply)==[modality.ISSUE]
    assert modality.ISSUE in owner_content_issues(r,PRODUCT,reply)
    assert modality.ISSUE in saved_rule_quality(reply,[],{'passed':True,'checked':True,'fingerprint':fingerprint([])},review=r)['issues']
    assert not services.assess_reply(r,PRODUCT,reply,[IRRELEVANT])['passed']
    quality={'passed':True,'owner_rules':{'passed':True,'checked':True},'delivery_evidence_key':'old'}
    assert 'delivery_evidence_key' not in review_autonomy.record_evidence(quality,r,PRODUCT,RULES,[IRRELEVANT],reply)
    assert review_autonomy.delivery_issue(r,PRODUCT,SimpleNamespace(text=reply,quality=quality,model='test',generation_timing={}),RULES,[IRRELEVANT],{})==review_autonomy.CONTENT_STALE

def test_unquoted_instruction_nonassertion():
    assert not modality.issues(review('Товар понравился.',5),'Нельзя утверждать, что внешний вид проверен при получении.')

@pytest.mark.parametrize('text',[
    'В инструкции написано: “Крышка закрывается туго”',
    'Крышка закрывается туго, но это не про мой товар.',
    'Крышка закрывается туго, хотя сейчас нормально.',
    'Крышка закрывалась туго, но теперь закрывается легко.',
    'Крышка закрывается туго, но закрывается легко.',
    'Крышка закрывается туго и её открываю.',
    'Крышка закрывается туго, направьте сообщение.',
    'Крышка закрывается туго, ручка шатается.',
])
def test_unparsed_buyer_never_uses_card_or_specific_instruction(text):
    r=review(text)
    assert not ed.relevant_instruction_records(r,PRODUCT,[CLOSE,OPEN])
    assert not ed.has_grounded_step(r,CLOSE['text'],[CLOSE])
    assert ed.seller_contact_step(r) is None

@pytest.mark.parametrize('text',[
    'Для закрытия крышки нажмите. Откройте ее и поверните.',
    'Для закрытия крышки нажмите и откройте ее.',
    'В рекламе: «Для закрытия крышки нажмите».',
    'Для закрытия крышки другого изделия нажмите на выступ.',
    'Для закрытия крышки нажмите. Не применимо к этому товару.',
    'Для закрытия крышки нажмите. Открывать ее следует после поворота.',
])
def test_unparsed_source_never_grounds_card(text):
    fact={**CLOSE,'text':text}
    r=review('Крышка закрывается туго.')
    assert not ed.relevant_instruction_records(r,PRODUCT,[fact])
    assert not ed.has_grounded_step(r,text,[fact])

def test_scaffold_digest_binds_review_identity_sections_and_product_identity_brand():
    from app.review_action_cards import prepare, render_choice
    r=review('Крышка закрывается только с третьей попытки.')
    r.id=1
    product=SimpleNamespace(**vars(PRODUCT),id=7)
    plan=prepare(r,product,RULES,[FACT])
    assert plan
    for changed_review,changed_product in (
        (SimpleNamespace(**{**vars(r),'id':2}),product),
        (SimpleNamespace(**{**vars(r),'sections':{'comment':r.text}}),product),
        (r,SimpleNamespace(**{**vars(product),'id':8})),
        (r,SimpleNamespace(**{**vars(product),'brand':'OTHER'})),
    ):
        with pytest.raises(ValueError):
            render_choice({'choice':'B'},plan,changed_review,changed_product,RULES,[FACT])

@pytest.mark.parametrize('reply',[
    'Нельзя утверждать, что внешний вид проверен при получении, однако в данном случае внешний вид проверен при получении.',
    'Если Вы сообщите номер заказа, мы уточним детали, а внешний вид проверен при получении.',
    'Внешний вид уже проверен при получении, поэтому как могло возникнуть замечание?',
    'При получении провели осмотр внешнего вида.',
    'При получении внешний вид уже осматривали.',
    'Внешний вид при получении уже проверяли.',
    'При получении Вы осматривали внешний вид товара.',
])
def test_clause_local_scope_cannot_hide_actual_claim(reply):
    from app.bulk_publication import owner_content_issues
    from app.owner_reply_policy import saved_rule_quality, fingerprint
    r=review('Товар понравился.',5)
    assert modality.issues(r,reply)==[modality.ISSUE]
    assert modality.ISSUE in owner_content_issues(r,PRODUCT,reply)
    assert modality.ISSUE in saved_rule_quality(reply,[],{'passed':True,'checked':True,'fingerprint':fingerprint([])},review=r)['issues']
    quality={'passed':True,'owner_rules':{'passed':True,'checked':True},'delivery_evidence_key':'old'}
    assert 'delivery_evidence_key' not in review_autonomy.record_evidence(quality,r,PRODUCT,RULES,[IRRELEVANT],reply)
    assert review_autonomy.delivery_issue(r,PRODUCT,SimpleNamespace(text=reply,quality=quality,model='test',generation_timing={}),RULES,[IRRELEVANT],{})==review_autonomy.CONTENT_STALE

@pytest.mark.parametrize('reply',[
    'Внешний вид проверен при получении?',
    'Внешний вид проверен при получении, верно?',
    'Если внешний вид проверен при получении, уточните результат.',
    'Нельзя утверждать, что внешний вид проверен при получении.',
    'При получении внешний вид не осматривали.',
    'Не можем подтвердить, что внешний вид был проверен при получении.',
    'Неизвестно, был ли внешний вид проверен при получении.',
])
def test_actual_question_or_nonassertion_still_valid(reply):
    assert not modality.issues(review('Товар понравился.',5),reply)

@pytest.mark.parametrize('extra',['Затем распахните её.','Затем поднимите крышку.'])
def test_unbound_opening_synonyms_cannot_pass_closure_scope(extra):
    r=review('Крышка закрывается туго.')
    fact={**CLOSE,'text':CLOSE['text']+' '+extra}
    assert not ed.relevant_instruction_records(r,PRODUCT,[fact])
    assert not ed.has_grounded_step(r,fact['text'],[fact])

@pytest.mark.parametrize('bad', [
    'Внешний вид при получении уже проверяли.',
    'При получении Вы осматривали внешний вид товара.',
    'Внешний вид был проверен при получении.',
])
def test_unsupported_receipt_observation_invalidates_exact_saved_context(bad):
    from app.review_context import context_current, context_proof
    from app.owner_reply_policy import fingerprint, saved_rule_quality
    r=review('Крышка закрывается с трудом.',2)
    a='Здравствуйте! Нам жаль, что закрывание крышки вызывает затруднения. '+bad
    old={'checked':True,'passed':True,'issues':[],'violations':[],'fingerprint':fingerprint([]),'review_context_proof':context_proof(r,a)}
    assert not context_current(r,a,old)
    assert not saved_rule_quality(a,[],old,review=r)['passed']
    assert modality.ISSUE in local_issues(a,[],r)
    assert modality.ISSUE in services.assess_reply(r,PRODUCT,a,[])['issues']
    good='Здравствуйте! Нам жаль, что закрывание крышки вызывает затруднения. Не можем подтвердить, что внешний вид был проверен при получении.'
    same={**old,'review_context_proof':context_proof(r,good)}
    assert context_current(r,good,same)
    assert modality.ISSUE not in local_issues(good,[],r)
