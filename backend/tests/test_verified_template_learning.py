from app.db import VerifiedReplyText,VerifiedReplyContext
import asyncio
from unittest.mock import patch
from sqlalchemy import select
from app.db import Session,Product,Review,Draft,Memory,Setting
from app import services
from app.rule_execution import positive_template
from app.owner_reply_rules import matching_owner_rules
from app.owner_reply_policy import enforce_owner_rules,attach_rule_quality
from app.rule_retry import enqueue
from app.draft_audit import recheck_step
from app.learned_reply_templates import load_template
from app.review_rule_pack143 import PACK


def test_template_view_deduplicates_review_text_across_markets(client):
    from app.verified_reply_library import remember

    with Session() as db:
        for market in ('wb', 'ozon'):
            remember(db, 'review-' + market, 'exact', 'Спасибо за Ваш отзыв!', {}, marketplace=market)
        remember(db, 'question', 'exact', 'Да, подходит.', {}, marketplace='wb_question')
        db.commit()
    result = client.get('/review-library/templates', params={'marketplace': 'ozon', 'q': 'СПАСИБО ЗА ВАШ ОТЗЫВ'})
    assert result.status_code == 200
    data = result.json()
    assert data['total'] == 1
    assert data['items'][0]['marketplaces'] == ['wb', 'ozon']
    assert data['items'][0]['contexts'] == 2
    assert client.get('/review-library/templates', params={'q': 'Ваш отзыв'}).json()['total'] == 1


def test_template_filters_match_one_source_review_before_pagination(client):
    from app.verified_reply_library import remember

    with Session() as db:
        db.add_all([Product(id='a', name='Ароматизатор', brand='EIKOSHA'),
                    Product(id='b', name='Полироль', brand='Soft99')])
        db.flush()
        db.add_all([Review(id='a', wb_review_id='a', product_id='a', marketplace='wb', text='', rating=5),
                    Review(id='b', wb_review_id='b', product_id='b', marketplace='ozon', text='Спасибо, всё отлично!', rating=5)])
        db.flush()
        remember(db, 'a', 'exact', 'Спасибо за оценку!', {}, source='a', marketplace='wb', verified_at=1)
        remember(db, 'b', 'exact', 'Спасибо за оценку!', {}, source='b', marketplace='ozon', verified_at=2)
        remember(db, 'other', 'exact', 'Благодарим за отзыв!', {}, source='b', marketplace='ozon', verified_at=3)
        db.commit()

    url = '/review-library/templates'
    filters = {'brand': 'eikosha', 'category': 'Оценка без текста', 'limit': 1}
    first = client.get(url, params=filters).json()
    assert first['total'] == 1
    assert first['items'][0]['text'] == 'Спасибо за оценку!'
    assert first['filters']['brands'] == ['EIKOSHA', 'Soft99']
    assert client.get(url, params={**filters, 'offset': 1}).json()['items'] == []
    for other in ({'brand': 'Soft99'}, {'category': 'Положительный отзыв'}, {'marketplace': 'ozon'}, {'q': 'Благодарим'}):
        assert client.get(url, params={**filters, **other}).json()['total'] == 0


def test_stale_positive_template_excludes_negative_approvals_and_reuse(client):
    from app.learned_reply_templates import context_key
    from app.verified_reply_library import remember
    from app.review_context import context_proof
    from app.reply_policy import semantic_reply_issues
    from app.template_suitability import POSITIVE_MISMATCH

    answer = 'Добрый день! Спасибо, что оценили покупку! Желаем Вам приятных впечатлений от её использования!'
    with Session() as db:
        product = Product(id='scent', name='Ароматизатор')
        db.add(product)
        db.flush()
        examples = [
            Review(id='bad', wb_review_id='bad', product_id=product.id, rating=2, text='Неприятный запах', marketplace='ozon'),
            Review(id='mixed', wb_review_id='mixed', product_id=product.id, rating=5, text='Всё отлично, но банка протекла', marketplace='wb'),
            Review(id='good', wb_review_id='good', product_id=product.id, rating=4, text='', marketplace='wb'),
        ]
        db.add_all(examples)
        db.flush()
        for review in examples:
            verdict = {'checked': True, 'passed': True, 'issues': [], 'review_context_proof': context_proof(review, answer)}
            remember(db, context_key(review, product, [], []), 'exact', answer, verdict, source=review.id, marketplace=review.marketplace)
        db.commit()
        for review in examples[:2]:
            assert POSITIVE_MISMATCH in semantic_reply_issues(review, product, answer)
            assert load_template(db, review, product, [], [], lambda _: {'passed': True}) is None
        assert load_template(db, examples[-1], product, [], [], lambda _: {'passed': True})[0] == answer
    url = '/review-library/templates'
    assert client.get(url).json()['items'][0]['ratings'] == [4]
    assert client.get(url).json()['items'][0]['categories'] == ['Оценка без текста']
    assert client.get(url).json()['items'][0]['marketplaces'] == ['wb']
    assert client.get(url, params={'marketplace': 'ozon', 'q': 'приятных впечатлений'}).json()['total'] == 0
    assert client.get(url, params={'category': 'Неприятный запах'}).json()['total'] == 0
    assert client.post(url, json={'category': 'Негативный отзыв', 'text': answer}).status_code == 422


def seed(db,text='Все супер!'):
    db.add(Product(id='p',name='Ароматизатор GIGA',brand='EIKOSHA',category='Ароматизаторы',marketplace='wb'))
    db.add_all(Memory(id='m'+str(i),text=r['text'],scope=r['scope'],kind='REVIEW_RULE') for i,r in enumerate(PACK['rules']))
    db.flush()
    db.add(Review(id='first',wb_review_id='first',product_id='p',wb_account_id='owner',marketplace='wb',text=text,rating=5,risk='NORMAL',manual=False))
    db.flush()
    p,r=db.get(Product,'p'),db.get(Review,'first')
    rules=matching_owner_rules(db,p)
    answer=positive_template(r,rules,product=p)
    db.add(Draft(id='saved',review_id=r.id,text=answer,original=answer,quality={'passed':False,'owner_rules':{'technical_error':True,'passed':False,'checked':False}}))
    db.flush()
    job=enqueue(db,db.get(Draft,'saved'),r)
    db.commit()
    return job.id,answer


def test_owner_edit_shows_review_categories_and_needs_fresh_proof(client):
    from app.learned_reply_templates import edited_candidate
    from app.verified_reply_library import remember, text_id

    with Session() as db:
        jid, old = seed(db)
    asyncio.run(recheck_step(jid))
    item = client.get('/review-library/templates', params={'marketplace': 'wb', 'q': old.split('! ', 1)[1][:20]}).json()['items'][0]
    assert item['categories'] == ['Положительный отзыв']
    assert item['products'] == ['Ароматизаторы']
    assert item['brands'] == ['EIKOSHA']
    assert item['ratings'] == [5]
    endpoint = '/review-library/templates/' + item['id']
    opening, rest = old.split('! ', 1)
    signature = rest.rsplit('\n', 1)[-1]
    revised = opening + '! Благодарим за то, что поделились своим мнением.\n' + signature
    assert client.patch(endpoint, json={'text': revised, 'revision': 0}).json()['revision'] == 1
    assert client.patch(endpoint, json={'text': old, 'revision': 0}).status_code == 409
    data = client.get('/review-library/templates', params={'q': 'БЛАГОДАРИМ'}).json()
    assert [entry['text'] for entry in data['items']] == [revised]
    with Session() as db:
        r, p = db.get(Review, 'first'), db.get(Product, 'p')
        rules = matching_owner_rules(db, p)
        facts = services.review_verified_facts(db, r, p, rules)
        assert edited_candidate(db, r, p, rules, facts, lambda value: {'passed': True}) == revised
        assert load_template(db, r, p, rules, facts, lambda value: {'passed': True}, exact_answer=revised) is None
        assert edited_candidate(db, r, p, rules + ['Новое правило'], facts, lambda value: {'passed': True}) is None
        assert db.get(Draft, 'saved').text == old
        remember(db, 'independently-verified', 'exact', revised, {}, source=r.id, marketplace='wb')
        db.commit()
    result = client.get('/review-library/templates', params={'q': 'своим мнением'}).json()
    assert result['total'] == 1
    assert result['items'][0]['id'] == text_id(old)


def test_owner_creates_and_edits_a_scoped_unverified_template(client):
    from app.learned_reply_templates import edited_candidate

    with Session() as db:
        _, old = seed(db)
        db.add(Product(id='other', name='Ароматизатор', brand='Другой бренд', marketplace='wb'))
        db.commit()
    opening, rest = old.split('! ', 1)
    signature = rest.rsplit('\n', 1)[-1]
    text = opening + '! Благодарим за то, что поделились своим мнением.\n' + signature
    payload = {'text': text, 'brand': 'eikosha', 'category': 'Положительный отзыв'}
    url = '/review-library/templates'
    options = client.get('/review-library/template-options').json()
    assert 'EIKOSHA' in options['brands'] and 'Положительный отзыв' in options['categories']
    assert client.post(url, json={**payload, 'brand': 'Нет в каталоге'}).status_code == 422
    created = client.post(url, json=payload)
    assert created.status_code == 201
    assert client.post(url, json=payload).status_code == 409
    with Session() as db:
        r, p = db.get(Review, 'first'), db.get(Product, 'p')
        rules = matching_owner_rules(db, p)
        facts = services.review_verified_facts(db, r, p, rules)
        assess = lambda value: {'passed': True}
        assert edited_candidate(db, r, p, rules, facts, assess) == text
        assert load_template(db, r, p, rules, facts, assess, exact_answer=text) is None
        assert edited_candidate(db, r, db.get(Product, 'other'), rules, facts, assess) is None
        r.text = ''
        assert edited_candidate(db, r, p, rules, facts, assess) is None
    revised = text.replace('своим мнением', 'впечатлениями')
    assert client.patch(url+'/'+created.json()['id'], json={'text': revised, 'revision': 0}).status_code == 200
    items = client.get(url, params={'brand': 'EIKOSHA', 'category': 'Положительный отзыв', 'marketplace': 'yandex'}).json()['items']
    assert len(items) == 1
    assert items[0]['text'] == revised and items[0]['manual']
    assert items[0]['brands'] == ['EIKOSHA'] and items[0]['verified_at'] is None


def test_positive_template_can_match_what_buyer_liked(client):
    from app.learned_reply_templates import edited_candidate

    text = 'Здравствуйте! Спасибо за отзыв. Рады, что доставка была быстрой!'
    with Session() as db:
        seed(db)
    url = '/review-library/templates'
    assert client.post(url, json={'text': text, 'category': 'Положительный отзыв',
                                  'complaint': 'быстрая доставка'}).status_code == 201
    with Session() as db:
        product = db.get(Product, 'p')
        for market in ('wb', 'ozon', 'yandex'):
            review = Review(marketplace=market, rating=5, risk='NORMAL', text='Доставка быстрая, всё отлично!')
            assess = lambda value: {'passed': value == text}
            assert edited_candidate(db, review, product, [], [], assess) == text
            review.text = 'Доставка быстрая, но товар пришёл сломанным.'
            assert not edited_candidate(db, review, product, [], [], assess)
            review.text = 'Хорошо упаковано, всё отлично!'
            assert not edited_candidate(db, review, product, [], [], assess)


def test_complaint_template_uses_existing_body_across_marketplaces(client):
    from app.learned_reply_templates import edited_candidate
    from app.verified_reply_library import COMPLAINT_CATEGORY, remember

    text = 'Здравствуйте! Спасибо, что сообщили. Нам жаль, что крепления не оказалось в комплекте.'
    with Session() as db:
        _, _ = seed(db)
        tid = remember(db, 'historical-context', 'exact', text, {}, marketplace='wb')
        db.commit()
    url = '/review-library/templates'
    payload = {'text': text, 'category': COMPLAINT_CATEGORY, 'complaint': 'Нет крепления'}
    assert client.post(url, json=payload).json()['id'] == tid
    assert client.post(url, json={**payload, 'text': text.upper()}).status_code == 409
    trigger = 'Не хватает крепления\nКрепление не положили'
    assert client.patch(url+'/'+tid, json={'text': text, 'revision': 0, 'complaint': trigger}).status_code == 200
    with Session() as db:
        review, product = db.get(Review, 'first'), db.get(Product, 'p')
        assess = lambda value: {'passed': True}
        for market in ('wb', 'ozon', 'yandex'):
            data = client.get(url, params={'q': 'не хватает крепления', 'marketplace': market}).json()
            assert data['total'] == 1
            assert data['items'][0]['complaint'] == trigger
            assert data['items'][0]['marketplaces'] == ['wb', 'ozon', 'yandex']
            review.marketplace, review.text = market, 'Не хватает крепления.'
            assert edited_candidate(db, review, product, [], [], assess) == text
            assert load_template(db, review, product, [], [], assess, exact_answer=text) is None
        for issue in ('Крепления не хватает.', 'В коробку крепление не положили.'):
            review.text = issue
            assert edited_candidate(db, review, product, [], [], assess) == text
        for other in ('Крепления хватает.', 'Крепление надёжное, винтов не хватает.'):
            review.text = other
            assert not edited_candidate(db, review, product, [], [], assess)


def test_battery_warranty_templates_pick_the_reported_issue(client):
    from app.complaint_templates import BATTERY_WARRANTY, warranty_cases
    from app.learned_reply_templates import edited_candidate
    from app.verified_reply_library import install_default_complaint_templates

    url = '/review-library/templates'
    for market in ('wb', 'ozon', 'yandex'):
        items = client.get(url, params={'q': 'гарантийный талон', 'marketplace': market}).json()['items']
        assert len(items) == 2 and all(item['manual'] and item['verified_at'] is None for item in items)
    with Session() as db:
        install_default_complaint_templates(db)
        product = Product(name='Автомобильный аккумулятор 60 Ач', category='Аккумуляторы', brand='Test')
        for market in ('wb', 'ozon', 'yandex'):
            for kind, message in [('missing', 'Гарантийного талона в коробке нет.'),
                                  ('blank', 'Гарантийный талон не заполнен.')]:
                review = Review(marketplace=market, text=message, rating=2, risk='NORMAL', manual=False, safety_critical=False)
                facts = services.review_verified_facts(db, review, product, [])
                assert BATTERY_WARRANTY[kind][1] in [fact['text'] for fact in facts]
                found = edited_candidate(db, review, product, [], facts,
                                         lambda reply: services.assess_reply(review, product, reply, facts))
                assert found == BATTERY_WARRANTY[kind][2]
        assert warranty_cases('У аккумулятора нет мощности, а гарантийный талон заполнен.', product) == set()
        assert warranty_cases('Если гарантийный талон не заполнен, куда обратиться?', product) == set()
        assert warranty_cases('В коробке нет гарантийного талона.', Product(name='Клеммы для аккумулятора')) == set()


def test_verified_review_is_shared_as_candidate_for_matching_reviews(client):
    from app.learned_reply_templates import shared_candidate

    with Session() as db:
        jid, answer = seed(db, 'Приятный запах.')
    asyncio.run(recheck_step(jid))
    with Session() as db:
        product = db.get(Product, 'p')
        rules = matching_owner_rules(db, product)
        target = Product(name=product.name, brand=product.brand, category=product.category, id='other-product')
        for market in ('ozon', 'yandex'):
            review = Review(marketplace=market, product_id=target.id, text='Приятный запах.', rating=5,
                            risk='NORMAL', manual=False, safety_critical=False)
            assert shared_candidate(db, review, target, rules, lambda value: {'passed': value == answer}) == answer
            assert not load_template(db, review, target, rules, [], lambda value: {'passed': True})
            assert not shared_candidate(db, review, target, rules, lambda value: {'passed': False})
            review.text = 'Приятный запах. Но флакон протёк.'
            assert not shared_candidate(db, review, target, rules, lambda value: {'passed': True})
        item = client.get('/review-library/templates',
                          params={'marketplace': 'yandex', 'brand': 'EIKOSHA', 'q': answer[:40]}).json()['items'][0]
        assert item['shared'] and item['marketplaces'] == ['wb']
        assert len(list(db.scalars(select(VerifiedReplyText).where(VerifiedReplyText.text == answer)))) == 1
        review.id, review.wb_review_id, review.text = 'target', 'target', 'Приятный запах.'
        db.add_all([target, review])
        db.commit()
        generated = asyncio.run(services.generate_draft(db, review.id))
        assert generated['model'] == 'shared-review-template-1.0'
        assert generated['text'] == answer and generated['quality']['owner_rules']['passed']


def test_historical_review_proof_becomes_shared_without_owner_action(client):
    from sqlalchemy import delete
    from app.learned_reply_templates import backfill_shared_replies, shared_candidate

    with Session() as db:
        jid, answer = seed(db, 'Приятный запах.')
    asyncio.run(recheck_step(jid))
    with Session() as db:
        db.execute(delete(VerifiedReplyContext).where(VerifiedReplyContext.kind == 'shared_candidate'))
        db.commit()
        assert not backfill_shared_replies(db, limit=1)['done']
        db.commit()

    with Session() as db:
        progress = backfill_shared_replies(db, limit=1)
        assert progress['done'] and progress['indexed'] == 1
        assert backfill_shared_replies(db) == progress
        product = db.get(Product, 'p')
        rules = matching_owner_rules(db, product)
        review = Review(marketplace='ozon', text='Приятный запах.', rating=5, risk='NORMAL')
        assert shared_candidate(db, review, product, rules, lambda value: {'passed': value == answer}) == answer
        assert not load_template(db, review, product, rules, [], lambda value: {'passed': True})
        db.commit()

    template_url = '/review-library/templates'
    item = client.get(template_url, params={'marketplace': 'yandex', 'q': answer[:40]}).json()['items'][0]
    edited = 'Здравствуйте! Спасибо, что поделились впечатлением об аромате.'
    assert client.patch(template_url+'/'+item['id'], json={'text': edited, 'revision': 0}).status_code == 200
    with Session() as db:
        product = db.get(Product, 'p')
        review = Review(marketplace='yandex', text='Приятный запах.', rating=5, risk='NORMAL')
        assert shared_candidate(db, review, product, [], lambda value: {'passed': value == edited}) == edited


def test_similar_shared_wordings_keep_one_card_and_their_own_proofs(client):
    from app.learned_reply_templates import _index_shared_reply, shared_candidate
    from app.verified_reply_library import remember, saved_review_templates, text_id, variants

    first = 'Добрый день! Спасибо за отзыв! Талон находится в коробке.'
    second = 'Здравствуйте! Благодарим Вас за отзыв. Талон находится в коробке!'
    different = 'Добрый день! Талон не находится в коробке.'
    proof = {'checked': True, 'passed': True}
    with Session() as db:
        product = Product(id='battery', name='Аккумулятор 60 Ач', brand='Марка')
        db.add(product)
        db.flush()
        for index, (market, answer) in enumerate([('wb', first), ('ozon', second), ('wb', second),
                                                  ('yandex', different)]):
            rid = 'card-' + str(index)
            review = Review(id=rid, wb_review_id=rid, product_id=product.id, marketplace=market,
                            text='Где талон?', rating=3, risk='NORMAL')
            db.add(review)
            db.flush()
            remember(db, rid, 'exact', answer, {**proof, 'original': answer}, source=rid, marketplace=market)
            assert _index_shared_reply(db, review, product, [], answer, proof)
            original, = variants(db, rid, 'exact')
            assert original['answer'] == original['verdict']['original'] == answer
        db.commit()
        for market in ('wb', 'ozon', 'yandex'):
            data = saved_review_templates(db, market=market, search='находится в коробке')
            assert {item['text'] for item in data['items']} == {first, different}
            near = next(item for item in data['items'] if item['id'] == text_id(first))
            assert near['contexts'] == 3 and near['marketplaces'] == ['wb', 'ozon']
            review.marketplace = market
            # Library grouping/visibility is retained, but a same-name
            # product without an exact article or current facts cannot reuse
            # the ungrounded assertion about warranty documentation.
            assert shared_candidate(db, review, product, [], lambda text: {'passed': text in (first, second)}) is None
        sources = list(db.scalars(select(VerifiedReplyContext).where(VerifiedReplyContext.kind=='shared_candidate')))
        assert len(sources) == 3


def test_shared_wording_keeps_numbers_negation_and_new_information():
    from app.verified_reply_library import _shared_wording
    from app.rule_execution import SCENT_PRAISE_BODIES

    def wording(text):
        return _shared_wording(text, 'С уважением, магазин.')
    assert len({wording(text) for text in SCENT_PRAISE_BODIES}) == 1
    core = 'Гарантия на 12 месяцев.'
    assert wording(core) == wording('Здравствуйте! Благодарим за отзыв. ' + core + '\nС уважением, магазин.')
    for other in ['Гарантия на 24 месяца.', 'Гарантия не на 12 месяцев.',
                  'Гарантия на 12 месяцев. Сохраните чек.', 'Гарантия на 1.2 месяцев.']:
        assert wording(other) != wording(core)


def test_reindex_removes_only_redundant_shared_examples_and_preserves_owner_cards():
    from app.verified_reply_library import (EDITS_KEY, remember, remember_shared, saved_review_templates,
                                            text_id, variants)
    from app.db import set_setting

    canonical = 'Добрый день! Спасибо за отзыв! В комплекте есть инструкция.'
    duplicate = 'Здравствуйте! В комплекте есть инструкция!'
    owned = 'Благодарим за отзыв! В комплекте есть инструкция.'
    proof = {'checked': True, 'passed': True}
    with Session() as db:
        for index, text in enumerate([canonical, duplicate, owned]):
            remember(db, 'exact-' + str(index), 'exact', text, proof, marketplace='wb', verified_at=index)
            remember(db, 'same-context', 'shared_candidate', text, proof, marketplace='wb', verified_at=index)
        set_setting(db, EDITS_KEY, {text_id(owned): {'revision': 1, 'text': owned}})
        for index in (1, 0, 2, 1):
            text = (canonical, duplicate, owned)[index]
            remember_shared(db, 'same-context', text, proof, source='', marketplace='wb', verified_at=index)
        cards = saved_review_templates(db, search='в комплекте')
        assert {item['text'] for item in cards['items']} == {canonical, owned}
        assert {item['answer'] for item in variants(db, 'same-context', 'shared_candidate')} == {canonical, owned}
        assert variants(db, 'exact-1', 'exact')[0]['answer'] == duplicate


def test_successful_separate_recheck_is_learned_and_reused_after_new_session(client,monkeypatch):
    from app.integrations import ollama
    def no_model(*a,**k): raise AssertionError('Audited learned praise must not call model')
    monkeypatch.setattr(ollama,'structured',no_model)
    monkeypatch.setattr(ollama,'reply_variants',no_model)
    with Session() as db: jid,answer=seed(db)
    asyncio.run(recheck_step(jid))
    # A first preparation with an already proven library hit must not
    # generate three unused local alternatives.
    monkeypatch.setattr(services, 'rule_reply', no_model)
    with Session() as db:
        assert db.get(Draft,'saved').quality['passed']
        assert list(db.scalars(select(VerifiedReplyContext)))
        db.add(Review(id='next',wb_review_id='next',product_id='p',wb_account_id='owner',marketplace='wb',text='Все отлично!',rating=5,risk='NORMAL',manual=False));db.commit()
        result=asyncio.run(services.generate_draft(db,'next'))
        assert result['text']==answer
        assert result['model']=='verified-template-1.0'
        assert result['quality']['owner_rules']['verification_method']=='learned_positive_group'
        assert result['quality']['passed']


def test_group_learning_never_crosses_complaints_questions_empty_text_or_policy_changes(client):
    with Session() as db: jid,answer=seed(db,'Приятный запах.')
    asyncio.run(recheck_step(jid))
    with Session() as db:
        r,p=db.get(Review,'first'),db.get(Product,'p')
        rules=matching_owner_rules(db,p)
        facts=services.review_verified_facts(db,r,p,rules)
        r.text='Аромат приятный!'
        assert load_template(db,r,p,rules,facts,lambda value:{'passed':True})
        for text in ('Приятный запах, но быстро выветрился','Как открыть?',''):
            r.text=text
            assert load_template(db,r,p,rules,facts,lambda value:{'passed':True}) is None
        r.text='Аромат приятный!'
        assert load_template(db,r,p,[*rules,'Новое правило'],facts,lambda value:{'passed':True}) is None
        assert load_template(db,r,p,rules,[*facts,{'text':'changed'}],lambda value:{'passed':True}) is None


def test_failed_recheck_never_enters_library(client,monkeypatch):
    from app import owner_reply_policy
    with Session() as db: jid,answer=seed(db)
    async def timeout(text,*a,**k):
        return text,{'passed':False,'checked':False,'technical_error':True,'issues':['timeout']}
    monkeypatch.setattr(owner_reply_policy,'enforce_owner_rules',timeout)
    asyncio.run(recheck_step(jid))
    with Session() as db:
        assert not list(db.scalars(select(VerifiedReplyContext)))


def test_template_body_is_shared_across_contexts_and_legacy_duplicates_compact(client):
    import time
    from app.complaint_templates import BATTERY_WARRANTY
    from app.learned_reply_templates import remember_template,compact_library,_variants
    with Session() as db:jid,answer=seed(db)
    asyncio.run(recheck_step(jid))
    with Session() as db:
        r,p,d=db.get(Review,'first'),db.get(Product,'p'),db.get(Draft,'saved')
        rules=matching_owner_rules(db,p);facts=services.review_verified_facts(db,r,p,rules)
        for text in ('Все отлично!','Все супер!','Класс!'):
            r.text=text
            assert remember_template(db,r,p,rules,facts,d)
        db.add(Setting(key='verified-replies:legacy',value={'old':{'answer':answer,'at':time.time(),
            'verdict':d.quality['owner_rules'],'variants':[
                {'answer':answer,'at':time.time(),'verdict':d.quality['owner_rules']},
                {'answer':'  '+answer+'  ','at':time.time(),'verdict':d.quality['owner_rules']}]}}))
        db.flush();result=compact_library(db);db.commit()
        bodies=list(db.scalars(select(VerifiedReplyText.text)))
        from app.fitment_review_template import GENERIC
        defaults = [entry[2] for entry in BATTERY_WARRANTY.values()] + [GENERIC]
        assert sorted(bodies) == sorted([answer, *defaults])
        assert result['unique_templates'] == 1 + len(defaults)
        assert not list(db.scalars(select(Setting).where(Setting.key.startswith('verified-replies:'))))
        contexts=list(db.scalars(select(VerifiedReplyContext)))
        assert contexts and len({(c.context_key,c.kind,c.template_id) for c in contexts})==len(contexts)
        assert load_template(db,r,p,rules,facts,lambda value:{'passed':True})[0]==answer
        assert not load_template(db,r,p,rules+['Новое правило'],facts,lambda value:{'passed':True})
