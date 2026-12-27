"""Narrow semantic action-card experiment; no external model or provider."""
from types import SimpleNamespace
import pytest
from app import review_action_cards as cards,review_editorial as ed,services
from app.safety import classify
from app.db import Session,set_setting
from app.review_hybrid import decode

RULES=['Допустимые приветствия: «Здравствуйте!» или «Добрый день!». Подпись: «С уважением, Магазин ТЕСТ.». Обращайся на Вы.']
PRODUCT=SimpleNamespace(name='Синтетический органайзер',category='Тест',brand='TEST',facts=[],part_number='T-1')
FACT={'kind':'instruction','source_type':'manufacturer','verification_status':'VERIFIED','source':'https://example.invalid/instruction','manufacturer_article':'T-1','text':'Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края. Не применяйте силу.'}
def review(text,rating=1,market='wb',**values):
    return SimpleNamespace(text=text,rating=rating,marketplace=market,sections={},**{**classify(text,'Тест'),**values})

@pytest.fixture
def scope():
    with Session() as db:
        set_setting(db,'test_mode',True);db.commit()
        with ed.isolated_experiment(db):
            yield

def test_closure_chat_is_noncopy_concrete_and_does_not_invent_fix(scope):
    r=review('Крышка закрывается только с третьей попытки.')
    plan=cards.prepare(r,PRODUCT,RULES,[])
    assert plan and plan['issue']=='closure_difficult' and plan['action_type']=='seller_clarification'
    for key in ('A','B'):
        answer=cards.render_choice({'choice':key},plan,r,PRODUCT,RULES,[])
        assert 'чат продавца' in answer and 'остаётся ли крышка закрытой' in answer
        assert 'третьей попытки' not in answer and 'поддержку' not in answer
        assert services.assess_reply(r,PRODUCT,answer,[])['passed']
    assert cards.render_choice({'choice':'REVIEW'},plan,r,PRODUCT,RULES,[]) is None

def test_verified_instruction_has_direct_action_and_all_constraints_not_blame_or_chat(scope):
    r=review('Крышка закрывается с трудом.')
    plan=cards.prepare(r,PRODUCT,RULES,[FACT])
    assert plan and plan['action_type']=='verified_instruction'
    for key in ('A','B'):
        answer=cards.render_choice({'choice':key},plan,r,PRODUCT,RULES,[FACT])
        assert all(word in answer for word in ('совместите выступы с пазами','равномерно нажмите на оба края','Не прилагайте силу'))
        assert 'чат продавца' not in answer and 'возможно' not in answer.casefold() and 'http' not in answer
        assert services.assess_reply(r,PRODUCT,answer,[FACT])['passed']
        assert FACT['text'] not in answer # natural semantic card, not entire record echo

def test_praise_keeps_both_real_benefits_without_invented_cells_or_help(scope):
    r=review('Вещи в ящике теперь лежат отдельно, удобно находить мелочи.',5,'ozon')
    plan=cards.prepare(r,PRODUCT,RULES,[])
    assert plan and plan['action_type']=='praise'
    for key in ('A','B'):
        answer=cards.render_choice({'choice':key},plan,r,PRODUCT,RULES,[])
        assert 'органайзер' in answer and 'нужные вещи' in answer
        assert 'ящик' not in answer and 'мелоч' not in answer
        assert 'лежат отдельно' not in answer and 'проще находить' not in answer and 'хранить раздельно' not in answer
        assert 'ячейк' not in answer and 'обращ' not in answer
        assert r.text.rstrip('.') not in answer
        assert services.assess_reply(r,PRODUCT,answer,[])['passed']

@pytest.mark.parametrize('text,rating', [
    ('Крышка открывается только с третьей попытки.',1),
    ('Крышка закрывается с третьей попытки, ручка шатается.',1),
    ('Крышка закрывается с третьей попытки и снова открывается.',1),
    ('Крышка закрывается с третьей попытки, напишите мне.',1),
    ('Крышка не закрывается вообще.',1),
    ('Вещи лежат отдельно, удобно находить мелочи, но крышка туго закрывается.',5),
    ('Вещи лежат отдельно, удобно находить мелочи, коробка помята.',5),
    ('Вещи лежат отдельно, удобно находить мелочи, звоните Ивану.',5),
])
def test_ambiguous_or_extra_observations_decline_to_owner(text,rating,scope):
    assert cards.prepare(review(text,rating),PRODUCT,RULES,[]) is None

def test_different_or_extra_instruction_declines_known_action_card(scope):
    r=review('Крышка закрывается только с третьей попытки.')
    for fact in ({**FACT,'text':FACT['text']+' Не закрывайте горячую крышку.'},
                 {**FACT,'text':'Нажмите на крышку сильно. Не применяйте силу.'},
                 {**FACT,'text':'Совместите выступы с пазами. Не применяйте силу.'},
                 {**FACT,'text':'Затем равномерно нажмите на оба края. Для закрытия крышки совместите выступы с пазами. Не применяйте силу.'}):
        assert cards.prepare(r,PRODUCT,RULES,[fact]) is None

def test_strict_choice_and_current_exact_plan_reconstruction(scope):
    r=review('Крышка закрывается только с третьей попытки.')
    plan=cards.prepare(r,PRODUCT,RULES,[])
    assert plan
    for value in ({'choice':'C'},{'choice':'a'},{'choice':1},{'choice':'A','answer':'bad'}):
        with pytest.raises(ValueError):
            cards.render_choice(value,plan,r,PRODUCT,RULES,[])
    with pytest.raises(ValueError):
        cards.render_choice(decode('{"choice":"A","choice":"B"}'),plan,r,PRODUCT,RULES,[])
    with pytest.raises(ValueError):
        cards.render_choice({'choice':'A'},plan,r,PRODUCT,RULES,[FACT])
    plan['candidates']['B']='Испорченный вариант.'
    with pytest.raises(ValueError):
        cards.render_choice({'choice':'A'},plan,r,PRODUCT,RULES,[])

def test_scope_is_disabled_by_default():
    assert not ed.enabled()
    assert cards.prepare(review('Крышка закрывается только с третьей попытки.'),PRODUCT,RULES,[]) is None

@pytest.mark.parametrize('bad',[{k:v for k,v in FACT.items() if k!='manufacturer_article'},
                               {**FACT,'manufacturer_article':'T-2'},
                               {**FACT,'manufacturer_article':''},
                               {**FACT,'verification_status':'WEB_UNVERIFIED'}])
def test_direct_card_requires_verified_exact_article_and_does_not_replace_unknown_instruction_with_chat(bad,scope):
    r=review('Крышка закрывается только с третьей попытки.')
    if bad.get('verification_status')!='VERIFIED':
        # Unverified records cannot authorize advice. Seller chat remains
        # available because no verified instructions were established.
        p=cards.prepare(r,PRODUCT,RULES,[bad])
        assert p and p['action_type']=='seller_clarification'
    else:
        assert cards.prepare(r,PRODUCT,RULES,[bad]) is None

def test_missing_or_conflicting_product_article_declines_direct_instruction(scope):
    r=review('Крышка закрывается только с третьей попытки.')
    missing=SimpleNamespace(name=PRODUCT.name,category=PRODUCT.category,brand=PRODUCT.brand,facts=[],part_number='')
    conflicting=SimpleNamespace(name=PRODUCT.name,category=PRODUCT.category,brand=PRODUCT.brand,
        part_number='T-1',facts=[{'source':'Карточка товара','source_type':'marketplace','verification_status':'VERIFIED','text':'Артикул производителя: T-2'}])
    for product in (missing,conflicting):
        assert ed.relevant_instruction_records(r,product,[FACT])==[]
        assert cards.prepare(r,product,RULES,[FACT]) is None

@pytest.mark.parametrize('text,rating,facts,bad', [
    ('Крышка закрывается только с третьей попытки.',1,[],
     'Мы понимаем Ваше неудовлетворительное впечатление от крышки, которая открывается только после третьей попытки закрытия. Нам жаль, что Вы столкнулись с такой проблемой.'),
    ('Крышка закрывается только с третьей попытки.',1,[FACT],
     'Возможно, Вы не совмещали все выступы с пазами при закрытии. Попробуйте еще раз и следуйте инструкции на сайте производителя: Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края. Не применяйте силу.'),
    ('Вещи в ящике теперь лежат отдельно, удобно находить мелочи.',5,[],
     'Мы рады, что мелочи теперь удобно находятся в отдельных ячейках. Если у Вас возникнут еще вопросы или потребуется помощь в будущем, не стесняйтесь обращаться.'),
])
def test_actual_r5b_synthetic_free_form_failures_cannot_be_substituted_for_action_cards(text,rating,facts,bad,scope):
    # These are observed synthetic Qwen output failures, not real buyer data.
    # No previously machine-passed uncontrolled text enters the card route.
    r=review(text,rating)
    plan=cards.prepare(r,PRODUCT,RULES,facts)
    assert plan
    with pytest.raises(ValueError):
        cards.render_choice({'choice':bad},plan,r,PRODUCT,RULES,facts)
    plan['candidates']['A']=bad
    with pytest.raises(ValueError):
        cards.render_choice({'choice':'A'},plan,r,PRODUCT,RULES,facts)


def test_catalog_only_exposes_approved_b_wording_without_synthetic_data(scope):
    entries=cards.owner_approved_catalog()
    r=review('Крышка закрывается только с третьей попытки.')
    praise=review('Вещи в ящике теперь лежат отдельно, удобно находить мелочи.',5,'ozon')
    for item,context,facts in zip(entries,[r,praise],[[],[]],strict=True):
        plan=cards.prepare(context,PRODUCT,RULES,facts)
        assert plan['candidates']['B']=='Здравствуйте! '+item['body']+'\nС уважением, Магазин ТЕСТ.'
        assert 'ТЕСТ' not in str(item) and 'T-1' not in str(item) and 'example.invalid' not in str(item)
    assert len(entries)==2


def test_owner_catalog_is_read_only_and_not_manual_library(client):
    from sqlalchemy import select
    from app.db import VerifiedReplyText,VerifiedReplyContext
    path='/review-library/editorial-templates'
    with Session() as db:
        before_texts=set(db.scalars(select(VerifiedReplyText.id)))
        before_contexts=set(db.scalars(select(VerifiedReplyContext.id)))
    result=client.get(path)
    assert result.status_code==200
    data=result.json()
    assert len(data['contextual_examples'])==1 and data['contextual_examples'][0]['approval_kind']=='contextual_example'
    assert len(data['items'])==2 and all(x['approval_kind']=='exact_body' for x in data['items']) and data['test_only'] and not data['enabled'] and not data['publication_allowed']
    assert client.post(path,json={'items':[]}).status_code==405
    with Session() as db:
        assert set(db.scalars(select(VerifiedReplyText.id)))==before_texts
        assert set(db.scalars(select(VerifiedReplyContext.id)))==before_contexts
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',True);db.commit()
    assert client.get(path).json()['enabled'] is True
    # Even a stale stored opt-in must not display enabled in live mode.
    with Session() as db:
        set_setting(db,'test_mode',False);db.commit()
    live=client.get(path).json()
    assert live['enabled'] is False and live['test_only'] is True and live['publication_allowed'] is False
    assert len(live['items'])==2
    client.cookies.clear()
    assert client.get(path).status_code in (401,403)


def test_catalog_owner_route_sql_read_only_and_authenticated_manager_forbidden(client,monkeypatch):
    from app.db import engine,User,Setting,VerifiedReplyText,VerifiedReplyContext,Action,Publication
    from sqlalchemy import event,select,func
    from app import main
    path='/review-library/editorial-templates'
    async def forbidden(*args,**kwargs):pytest.fail('catalog must never contact provider')
    monkeypatch.setattr('app.integrations.guard.request',forbidden)
    tables=(Setting,VerifiedReplyText,VerifiedReplyContext,Action,Publication)
    def counts(db):
        return {model.__tablename__:db.scalar(select(func.count()).select_from(model)) for model in tables}
    with Session() as db:
        before=counts(db)
    sql=[]
    def capture(conn,cursor,statement,parameters,context,executemany):
        sql.append(statement.lstrip().split()[0].upper())
    event.listen(engine,'before_cursor_execute',capture)
    try:
        response=client.get(path)
    finally:
        event.remove(engine,'before_cursor_execute',capture)
    assert response.status_code==200 and response.headers['cache-control']=='no-store'
    assert sql and set(sql)<= {'SELECT','PRAGMA'},sql
    assert response.json()['publication_allowed'] is False
    for method in ('POST','PATCH','DELETE'):
        assert client.request(method,path,json={}).status_code==405
    with Session() as db:
        assert counts(db)==before
        user=db.scalar(select(User).where(User.role=='owner'))
        user.role='member';user.permissions=['wb:operate'];db.commit()
    assert client.get(path).status_code==403


def test_catalog_scope_does_not_make_approved_b_generic(scope):
    from types import SimpleNamespace
    entries={item['id']:item for item in cards.owner_approved_catalog()}
    denied=review('Крышка закрывается только с третьей попытки. Ручка тоже шатается.')
    assert cards.prepare(denied,PRODUCT,RULES,[]) is None
    r=review('Крышка закрывается только с третьей попытки.')
    wrong={**FACT,'manufacturer_article':'OTHER-ARTICLE'}
    assert cards.prepare(r,PRODUCT,RULES,[wrong]) is None
    known=review('Крышка закрывается только с третьей попытки и остаётся закрытой.')
    assert cards.prepare(known,PRODUCT,RULES,[]) is None
    plan=cards.prepare(r,PRODUCT,RULES,[])
    assert plan['candidates']['B']=='Здравствуйте! '+entries['closure-difficult-seller-chat-b']['body']+'\nС уважением, Магазин ТЕСТ.'
    pr=review('Вещи в ящике теперь лежат отдельно, удобно находить мелочи.',5,'ozon')
    nonorganizer=SimpleNamespace(name='Синтетический шкаф',brand='TEST',category='Тест',part_number='T-1')
    other=cards.prepare(pr,nonorganizer,RULES,[])
    assert not other or all(entries['organizer-storage-praise-b']['body'] not in x for x in other['candidates'].values())


def test_exact_owner_reviewed_full_strings_and_instruction_not_designated(scope):
    expected_chat=('Здравствуйте! Спасибо за отзыв. Нам жаль, что закрывание крышки вызывает затруднения. '
                   'Пожалуйста, напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. '
                   'Так мы сможем разобраться в ситуации.\nС уважением, Магазин ТЕСТ.')
    expected_praise=('Здравствуйте! Благодарим за отзыв! Здорово, когда нужные вещи легко находить. '
                     'Рады, что органайзер пригодился!\nС уважением, Магазин ТЕСТ.')
    lid=review('Крышка закрывается только с третьей попытки.')
    praise=review('Вещи в ящике теперь лежат отдельно, удобно находить мелочи.',5,'ozon')
    for r,expected,catalog_id in [(lid,expected_chat,'closure-difficult-seller-chat-b'),
                                 (praise,expected_praise,'organizer-storage-praise-b')]:
        plan=cards.owner_reviewed_b_plan(r,PRODUCT,RULES,[])
        assert plan['candidates']['B']==expected
        assert plan['owner_reviewed_preview']['catalog_id']==catalog_id
        assert plan['owner_reviewed_preview']['approval_kind']=='exact_body' and plan['owner_reviewed_preview']['approval_schema']==2
    assert {item['id'] for item in cards.owner_approved_catalog()}=={'closure-difficult-seller-chat-b','organizer-storage-praise-b'}
    assert cards.owner_reviewed_b_plan(lid,PRODUCT,RULES,[FACT]) is None
    assert cards.prepare(lid,PRODUCT,RULES,[FACT])['action_type']=='verified_instruction'
    assert 'Спасибо, что сообщили. Приносим извинения' in cards.prepare(lid,PRODUCT,RULES,[])['candidates']['A']
    no_terminal_signature=[rule.replace('ТЕСТ.','ТЕСТ') for rule in RULES]
    assert cards.owner_reviewed_b_plan(lid,PRODUCT,no_terminal_signature,[])['candidates']['B']==expected_chat.removesuffix('.')
    context=cards.contextual_instruction_examples()
    assert len(context)==1 and context[0]['approval_kind']=='contextual_example' and context[0]['approval_date']=='2026-12-26'
    assert 'T-1' in context[0]['scope'] and context[0]['body']==cards.OWNER_APPROVED_CLOSURE_PREFIX+cards.VERIFIED_CLOSURE_INSTRUCTION
    assert all(item['approval_kind']=='exact_body' and item['approval_date']=='2026-12-26' for item in cards.owner_approved_catalog())
