from types import SimpleNamespace as S
import pytest
from app.owner_positive_observation import BODY,ISSUE,relevance,expected_binding,PUBLIC_SKU,PUBLIC_TITLE
from app.services import assess_reply
from app.learned_reply_templates import context_key
from app.bulk_publication import owner_content_issues


def fixtures(text):
    p=S(id='ozon:synthetic:'+PUBLIC_SKU,marketplace='ozon',brand='EIKOSHA',part_number='',name=PUBLIC_TITLE,category='Ароматизаторы',facts=[])
    r=S(id='synthetic',wb_account_id='synthetic',product_id=p.id,rating=5,marketplace='ozon',risk='NORMAL',manual=False,safety_critical=False,sections={},text=text,topics=[])
    return p,r


ANSWER='Здравствуйте. '+BODY+'\nС уважением ГК Юником.'


@pytest.mark.parametrize('message',[
    'Приятный. Открыл примерно наполовину. Шлейф в самый раз, не приторный.',
    'Пахнет приятно. Вскрыл половину, шлейф идеальный. Не приторно.',
    'Открыла половину. Запах приятный, шлейф комфортный. Не приторная.',
])
def test_exact_reviewed_observation_only(message):
    p,r=fixtures(message)
    assert relevance(r,p,ANSWER,[expected_binding(r,p)])
    q=assess_reply(r,p,ANSWER,[expected_binding(r,p)] if expected_binding(r,p) else [])
    assert q['passed'] and q['score']==97 and q['breakdown']['relevance']['score']==12
    assert not owner_content_issues(r,p,ANSWER)


@pytest.mark.parametrize('message',[
    'Запах приятный, открыла наполовину, но быстро выветрился.',
    'Приятный аромат, пока не открывал, позже попробую.',
    'Приятный. Открыл половину. Шлейф идеальный. Не приторный. Края царапают руки.',
    'Приятный. Открыл половину. Шлейф идеальный. Не приторный. Крышка слетает.',
    'Приятный. Открою половину. Шлейф в самый раз, не приторный.',
    'Приятный. Открыл половину. Шлейф не в самый раз, не приторный.',
    'Приятный. Открыл половину. Шлейф в самый раз, приторный.',
    'Приятный. Открыл половину. Шлейф в самый раз, не приторный?',
    'Приятный. Открыл половину. Шлейф в самый раз, не приторный. Не приторный.',
])
def test_adverse_or_unknown_never_inherits_reviewed_body(message):
    p,r=fixtures(message)
    assert not relevance(r,p,ANSWER,[expected_binding(r,p)])
    q=assess_reply(r,p,ANSWER,[expected_binding(r,p)] if expected_binding(r,p) else [])
    assert not q['passed'] and ISSUE in q['issues']
    assert ISSUE in owner_content_issues(r,p,ANSWER)


def test_identity_sections_and_proof_key_not_generalized():
    p,r=fixtures('Приятный. Открыл примерно наполовину. Шлейф идеальный. Не приторный.')
    key=context_key(r,p,['rule'],[])
    assert key and relevance(r,p,ANSWER,[expected_binding(r,p)])
    r.sections={'supplement':'шлейф идеальный'} # even swallowed by buyer_message: not a duplicate whole message
    assert not relevance(r,p,ANSWER,[expected_binding(r,p)])
    r.sections={};r.wb_account_id='other';assert not relevance(r,p,ANSWER,[expected_binding(r,p)])
    r.wb_account_id='synthetic';p.part_number='R91';assert not relevance(r,p,ANSWER,[expected_binding(r,p)])
    p.part_number='';p.marketplace='wb';assert not relevance(r,p,ANSWER,[expected_binding(r,p)])
    p.marketplace='ozon';r.text='Приятный запах. Открыл половину. Шлейф идеальный. Не приторно.'
    assert relevance(r,p,ANSWER,[expected_binding(r,p)]) and context_key(r,p,['rule'],[])!=key
    assert not context_key(r,p,['rule'],[],candidate_group=True)
    assert not context_key(r,p,['rule'],[],praise_group=True)
    assert not context_key(r,p,['rule'],[],equivalent_group=True)
    assert ISSUE in owner_content_issues(r,p,ANSWER.replace('Желаем приятных поездок!','Желаем приятных поездок! Состав гарантированно безопасен.'))


@pytest.mark.parametrize('market,brand,sku,name,category,text,reply,other',[
    ('ozon','EIKOSHA','',PUBLIC_TITLE,'Ароматизаторы',
     'Приятный. Открыл примерно наполовину. Шлейф идеальный. Не приторный.',ANSWER,
     'Приятный запах. Открыл половину. Шлейф идеальный. Не приторно.'),
    ('wb','KANGAROO','320454','Очиститель Profoam 3000','Автохимия и очистители',
     'Отлично очищает, средство пригодилось дома для уборки.',
     'Здравствуйте. Благодарим за отзыв! Рады, что средство оказалось полезным при уборке дома и вы довольны результатом. Пользуйтесь с удовольствием!\nС уважением ГК Юником.',
     'Отмыла мебель и ковры дома. Чистит замечательно.'),
])
def test_owner_edit_exact_learning_only(client,monkeypatch,market,brand,sku,name,category,text,reply,other):
    import asyncio
    from unittest.mock import AsyncMock
    from app.db import Product,Review,Draft,Memory,Session,Job,set_setting
    from app.integrations import ollama
    from app.services import edit_draft,review_verified_facts
    from app.owner_reply_rules import matching_owner_rules
    from app.rule_retry import enqueue
    from app.draft_audit import recheck_step
    from app.learned_reply_templates import load_template,similar_candidate
    from app.rule_execution import complete_verdict
    from app.review_context import context_current
    from sqlalchemy import select
    monkeypatch.setattr(ollama,'structured',AsyncMock(return_value={'compliant':True,'violations':[],'revised_answer':''}))
    monkeypatch.setattr(ollama,'reply_variants',AsyncMock(side_effect=AssertionError('no model writer')))
    with Session() as db:
        pid=f'{market}:owner:'+ (PUBLIC_SKU if market=='ozon' else 'synthetic')
        p=Product(id=pid,marketplace=market,brand=brand,part_number=sku,name=name,category=category,facts=[])
        db.add(p);db.flush();r=Review(id='synthetic-r',wb_review_id='synthetic-r',product_id=p.id,wb_account_id='owner',marketplace=market,rating=5,text=text,risk='NORMAL',manual=False,safety_critical=False,sections={});db.add(r);db.flush()
        db.add(Memory(id='rule',kind='REVIEW_RULE',text='Отвечай по существу.',enabled=True))
        d=Draft(id='synthetic-d',review_id=r.id,text='Здравствуйте! Спасибо за Ваш отзыв!',original='Здравствуйте! Спасибо за Ваш отзыв!',quality={'passed':False});db.add(d)
        set_setting(db,'test_mode',True);set_setting(db,'safe_mode',True)
        if market=='ozon':set_setting(db,'ozon-product:owner:'+PUBLIC_SKU,p.id)
        db.commit()
        result=edit_draft(db,d.id,reply,1,'owner')
        assert result['quality']['owner_edit_candidate']['status']=='pending'
        assert not result['quality']['passed']
        assert not db.get(Review,r.id).is_answered
        jid=enqueue(db,db.get(Draft,d.id),r,actor_id='owner',manual=True).id;db.commit()
    for _ in range(10):
        asyncio.run(recheck_step(jid))
        with Session() as db:
            if db.get(Job,jid).status=='completed':break
    with Session() as db:
        p=db.get(Product,pid);r=db.get(Review,'synthetic-r');d=db.get(Draft,'synthetic-d')
        assert d.quality['passed'],d.quality
        assert complete_verdict(d.quality['owner_rules']) and context_current(r,d.text,d.quality['owner_rules'])
        assert d.quality['owner_edit_candidate']['status']=='verified'
        rules=matching_owner_rules(db,p);facts=review_verified_facts(db,r,p,rules)
        assess=lambda answer:assess_reply(r,p,answer,facts)
        from app.safety import validate_reply
        assert d.text==validate_reply(reply)
        assert load_template(db,r,p,rules,facts,assess)[0]==d.text
        if market=='ozon':
            from app.owner_positive_observation import publication_issue
            from app.services import propose_publish,confirm_action
            assert not publication_issue(r,p,d,rules,facts)
            # Prepare in synthetic test mode, then change current typed alias.
            set_setting(db,'safe_mode',False);db.commit()
            proposal=propose_publish(db,[r.id])
            key='ozon-product:owner:'+PUBLIC_SKU
            set_setting(db,key,'ozon:owner:changed');db.commit()
            with pytest.raises(ValueError,match='комфортной интенсивности'):
                asyncio.run(confirm_action(db,proposal['id']))
            db.rollback()
            with pytest.raises(ValueError,match='комфортной интенсивности'):
                propose_publish(db,[r.id])
            db.rollback()
            assert not db.get(Review,r.id).is_answered
            set_setting(db,key,p.id);db.commit()
        r.text=other
        assert load_template(db,r,p,rules,facts,assess) is None
        assert similar_candidate(db,r,p,rules,facts,assess) is None
        assert not r.is_answered


@pytest.mark.parametrize('bad_title,bad_article,bad_id',[
    (PUBLIC_TITLE,'R91',None),
    (PUBLIC_TITLE,'R90',None),
    (PUBLIC_TITLE.replace('R90','R90/R91'),'',None),
    (PUBLIC_TITLE.replace('ароматизатор','аналогичный ароматизатор'),'',None),
    (PUBLIC_TITLE.replace('для машины и дома','для дома').replace('автомобильный парфюм','освежитель комнаты'),'',None),
    (PUBLIC_TITLE.replace('A-213','A-214'),'',None),
    (PUBLIC_TITLE+' другой вариант','',None),
    (PUBLIC_TITLE,'','ozon:synthetic:1323269223'),
])
def test_exact_public_title_article_and_sku_reject_lookalikes(bad_title,bad_article,bad_id):
    p,r=fixtures('Приятный. Открыл примерно наполовину. Шлейф идеальный. Не приторный.')
    p.name=bad_title;p.part_number=bad_article
    if bad_id:p.id=bad_id;r.product_id=bad_id
    assert expected_binding(r,p) is None
    assert not assess_reply(r,p,ANSWER,[])['passed']
    assert ISSUE in owner_content_issues(r,p,ANSWER)


def test_current_alias_required_and_forged_import_ignored(client):
    from app.db import Product,Review,Session,set_setting,Setting
    from app.services import review_verified_facts
    from app.owner_positive_observation import current_binding,MARKER
    p,r=fixtures('Приятный. Открыл примерно наполовину. Шлейф идеальный. Не приторный.')
    forged=expected_binding(r,p)
    with Session() as db:
        product=Product(id=p.id,marketplace=p.marketplace,brand=p.brand,part_number=p.part_number,name=p.name,category=p.category,
                        facts=[{**forged,'source':'Карточка товара'}]);db.add(product);db.flush()
        review=Review(id='synthetic-r',wb_review_id='synthetic-r',product_id=p.id,wb_account_id=r.wb_account_id,marketplace='ozon',rating=5,text=r.text,risk='NORMAL',manual=False,safety_critical=False,sections={});db.add(review);db.flush()
        key='ozon-product:'+r.wb_account_id+':'+PUBLIC_SKU
        assert current_binding(db,review,product) is None
        facts=review_verified_facts(db,review,product,[])
        assert not any(MARKER in fact for fact in facts) and not assess_reply(review,product,ANSWER,facts)['passed']
        set_setting(db,key,product.id);db.flush()
        facts=review_verified_facts(db,review,product,[])
        assert relevance(review,product,ANSWER,facts)
        assert assess_reply(review,product,ANSWER,facts)['passed']
        assert product.facts==[{**forged,'source':'Карточка товара'}]  # no attestation write-through
        set_setting(db,key,'ozon:synthetic:other');db.flush()
        assert current_binding(db,review,product) is None
        assert not assess_reply(review,product,ANSWER,review_verified_facts(db,review,product,[]))['passed']
        db.delete(db.get(Setting,key));db.flush()
        assert current_binding(db,review,product) is None
