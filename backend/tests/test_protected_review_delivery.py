from types import SimpleNamespace
from app import protected_review_delivery as lane
from app import review_autonomy
from app.review_context import context_proof

SCHEDULE={'enabled':True,'drafts_enabled':True,'autonomous_reviews':True}
PRODUCT=SimpleNamespace(id='p',name='Тормозные колодки',category='Тормозные колодки и диски',brand='B',facts=[])


def review(text,rating=1,risk='HIGH',manual=True):
    return SimpleNamespace(id='r',wb_review_id='1',text=text,sections={},rating=rating,
        risk=risk,manual=manual,safety_critical=True,marketplace='wb')


def test_protected_lane_exact_praise_and_safety_advice():
    positive=review('Отлично',5,'NORMAL',False)
    assert 'Спасибо' in lane.canonical(positive,PRODUCT,[])
    negative=review('Тормоза плохо тормозят')
    answer=lane.canonical(negative,PRODUCT,[])
    assert answer and 'не эксплуатируйте автомобиль' in answer
    assert 'причину' in answer and 'сервисе' in answer
    assert negative.risk=='HIGH' and negative.manual and negative.safety_critical
    assert lane.canonical(review('Тормоза плохо тормозят, попал в ДТП'),PRODUCT,[]) is None
    assert lane.canonical(review('Тормоза плохо тормозят. Верните деньги'),PRODUCT,[]) is None
    assert lane.canonical(review('Отлично, но плохо тормозят',5),PRODUCT,[]) is None
    positive.sections={'supplement':'Тормоза не работают'}
    assert lane.canonical(positive,PRODUCT,[]) is None


def test_admission_bound_to_verified_exact_text_current_context_and_mode():
    item=review('Тормоза плохо тормозят')
    answer=lane.canonical(item,PRODUCT,[])
    draft=SimpleNamespace(text=answer,quality={'passed':True,'owner_rules':{'passed':True,'checked':True,
        'review_context_proof':context_proof(item,answer),'issues':[]}})
    assert not lane.admitted(item,PRODUCT,draft,[],[],SCHEDULE)
    key=review_autonomy.evidence_key(item,PRODUCT,[],[],answer)
    review_autonomy.record_evidence(draft.quality,item,PRODUCT,[],[],answer)
    draft.quality['protected_delivery']={'version':lane.VERSION,'input_key':key,'passed':True}
    assert lane.admitted(item,PRODUCT,draft,[],[],SCHEDULE)
    paused={**SCHEDULE,'drafts_enabled':False}
    assert lane.admitted(item,PRODUCT,draft,[],[],paused)
    assert not lane.admitted(item,PRODUCT,draft,['Изменилось правило'],[],paused)
    assert not lane.admitted(item,PRODUCT,draft,[],[],{**paused,'publication_markets':{'wb':False}})
    assert not lane.admitted(item,PRODUCT,draft,[],[],{})
    assert not lane.admitted(item,PRODUCT,draft,['Изменилось правило'],[],SCHEDULE)
    draft.text+=' Продолжайте ездить.'
    assert not lane.admitted(item,PRODUCT,draft,[],[],SCHEDULE)
