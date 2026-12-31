import pytest
from app.template_candidate_safety import complete_trigger_matches, owner_observed_trigger
from test_owner_observed_cases import CASES, setup

@pytest.mark.parametrize('row,alias',[
    (CASES[0],'Резко пахнет как кислотой!'),
    (CASES[1],'Плохо очищает'),
    (CASES[2],'Удаляет только свежий жир'),
    (CASES[3],'Привезли 1 вместо 2, курьер открыл пакет и ушел'),
    (CASES[4],'Запах держится неделю, слишком дорого'),
])
def test_reviewed_whole_observation_matches(row,alias):
    r,p=setup(row)
    assert complete_trigger_matches(r,row[3],product=p)
    assert complete_trigger_matches(r,alias,product=p)
    r.text=alias
    assert complete_trigger_matches(r,row[3],product=p)

@pytest.mark.parametrize('row',CASES)
@pytest.mark.parametrize('prefix,suffix',[('Не могу сказать, что ',''),
   ('Раньше было так: ',''),
   ('',' Потом все нашлось'),
   ('','?'),
   ('',' Но сейчас все нормально'),('',' и пришел не тот товар')])
def test_mixed_history_question_addition_not_matched(row,prefix,suffix):
    r,p=setup(row);r.text=prefix+r.text+suffix
    assert not owner_observed_trigger(r,row[3],p)
    assert not complete_trigger_matches(r,row[3],product=p)

def test_product_scope_required_and_negation_not_equivalent():
    r,p=setup(CASES[0])
    assert not owner_observed_trigger(r,r.text,None)
    p.id='other'
    assert not owner_observed_trigger(r,r.text,p)
    p.id=r.product_id;p.name='Ароматизатор'
    assert not owner_observed_trigger(r,r.text,p)
    r,p=setup(CASES[2]);r.text='Не только свежий жир отмывает хорошо'
    assert not owner_observed_trigger(r,CASES[2][3],p)
    r,p=setup(CASES[3]);r.text='Пришли две вместо одной, принес курьер открыл пакет и ушел'
    assert not owner_observed_trigger(r,CASES[3][3],p)

def test_scoped_library_api_full_trigger_and_current_product(client):
    from app.db import Session, Product
    from app.services import review_verified_facts
    from app.learned_reply_templates import edited_candidate
    from test_scoped_review_templates import product,add,review,ANSWER,URL,COMPLAINT_CATEGORY
    with Session() as db:
        add(db,product('172177650'));add(db,product('synthetic-b','PREC-600'));db.commit()
    response=client.post(URL,json={'text':ANSWER,'brand':'POLLY ROLLY','category':COMPLAINT_CATEGORY,
        'complaint':'Средство мне не понравилось, плохо чистит','product_id':'172177650','product_marketplace':'wb'})
    assert response.status_code==201,response.text
    with Session() as db:
        p=db.get(Product,'172177650'); r=review(p,'Плохо очищает')
        facts=review_verified_facts(db,r,p,[])
        assert edited_candidate(db,r,p,[],facts,lambda text:{'passed':True})==ANSWER
        other=db.get(Product,'synthetic-b')
        assert not edited_candidate(db,review(other,'Плохо очищает'),other,[],review_verified_facts(db,review(other),other,[]),lambda text:{'passed':True})
        r.text='Плохо очищает?'
        assert not edited_candidate(db,r,p,[],facts,lambda text:{'passed':True})

def test_exact_scope_beats_newer_generic_and_does_not_cross_articles(client):
    from app.db import Session, Product, set_setting, setting
    from app.services import review_verified_facts
    from app.learned_reply_templates import edited_candidate
    from app.verified_reply_library import EDITS_KEY
    from test_scoped_review_templates import product,add,review,ANSWER,URL,COMPLAINT_CATEGORY
    with Session() as db:
        add(db,product('172177650'));add(db,product('other','PREC-600'));db.commit()
    scoped=client.post(URL,json={'text':ANSWER,'brand':'POLLY ROLLY','category':COMPLAINT_CATEGORY,
        'complaint':'Не очень чистит','product_id':'172177650','product_marketplace':'wb'})
    assert scoped.status_code==201,scoped.text
    generic='Здравствуйте! Спасибо за обратную связь.'
    unscoped=client.post(URL,json={'text':generic,'brand':'POLLY ROLLY','category':COMPLAINT_CATEGORY,'complaint':'Не очень чистит'})
    assert unscoped.status_code==201,unscoped.text
    with Session() as db:
        edits=setting(db,EDITS_KEY,{})
        assert edits[unscoped.json()['id']]['created_at']>=edits[scoped.json()['id']]['created_at']
        # Make timestamp ordering unambiguous irrespective of clock granularity.
        edits[unscoped.json()['id']]['created_at']=edits[scoped.json()['id']]['created_at']+100
        set_setting(db,EDITS_KEY,edits);db.commit()
        p=db.get(Product,'172177650');r=review(p)
        facts=review_verified_facts(db,r,p,[])
        assess=lambda text:{'passed':True}
        assert edited_candidate(db,r,p,[],facts,assess)==ANSWER
        other=db.get(Product,'other');r2=review(other)
        assert edited_candidate(db,r2,other,[],review_verified_facts(db,r2,other,[]),assess)==generic
        # Ranking never waives QA; reject the variant whose exact facts changed.
        assert edited_candidate(db,r,p,[],facts,lambda text:{'passed':False}) is None
        p.facts=[];p.part_number='PREC-600'
        assert edited_candidate(db,r,p,[],[],assess)==generic

def test_global_shortage_template_saved_and_selected_for_courier(client):
    from app.db import Product,Session
    from app.learned_reply_templates import edited_candidate
    from app.owner_observed_cases import SHORTAGE_BODY
    from app.services import assess_reply
    from test_scoped_review_templates import review,URL
    answer=SHORTAGE_BODY+' С уважением, ГК Юником.'
    payload={'text':answer,'brand':'','category':'Недостача или комплектация',
        'complaint':'пришла одна вместо двух\nне хватает одного товара в наборе\nполучен неполный комплект\nне все товары в наборе'}
    result=client.post(URL,json=payload);assert result.status_code==201,result.text
    with Session() as db:
        p=Product(id='synthetic-short',name='Ароматизатор тестовый 2 шт',brand='TEST',category='Ароматизаторы',marketplace='wb',part_number='',facts=[])
        db.add(p);db.flush()
        r=review(p,'Пришла одна вместо двух, курьер открыл пакет и ушел')
        assess=lambda text:assess_reply(r,p,text,[])
        actual=edited_candidate(db,r,p,[],[],assess)
        assert actual==answer,(actual,assess(answer))
        for value in ('Пришла одна вместо двух, но потом все нашлось','Пришла одна вместо двух, товар поврежден','Пришла одна вместо двух?','Пришли две вместо одной'):
            r.text=value;assert not edited_candidate(db,r,p,[],[],assess),value
