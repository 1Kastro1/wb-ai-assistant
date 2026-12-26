"""Closed local-rule candidate recovery, with no transfer of factual claims."""
from copy import deepcopy
import pytest
from app import services
from app.db import Session
from app.learned_reply_templates import context_key,similar_candidate
from app.product_guidance import product_usage_reply
from app.template_candidate_safety import current_lotion_rule_candidate
from app.verified_reply_library import remember
from test_template_matching_independent import product,review,no_egress

SOURCE='Не чистит кожу. После обработки кожа стала скользкой.'
TARGET='Не очищает кожу. После обработки кожа стала скользкой.'


def lotion(id='lotion',**kw):
    return product(id,name='Синтетический лосьон очиститель кожи',**kw)


@pytest.mark.parametrize('market',['wb','ozon','yandex'])
def test_exact_current_fact_free_local_variant_stays_eligible(market):
    with Session() as db:
        p=lotion();db.add(p);db.flush()
        s=review(p,SOURCE,2,market,'source');t=review(p,TARGET,2,market,'target')
        db.add_all([s,t]);db.flush()
        answer=product_usage_reply(t,p,[],0)
        assert current_lotion_rule_candidate(answer,s,t,p,[],[])
        key=context_key(s,p,[],[],candidate_group=True)
        assert key==context_key(t,p,[],[],candidate_group=True)
        remember(db,key,'candidate',answer,{'checked':True,'passed':True,'issues':[]},source=s.id,marketplace=market);db.commit()
        assess=lambda value:services.assess_reply(t,p,value,[])
        assert similar_candidate(db,t,p,[],[],assess)==answer
        assert similar_candidate(db,t,p,[],[],assess,previous=answer) is None
        assert similar_candidate(db,t,p,['Другое правило'],[],assess) is None
        # Any extra fact, sentence or different requested response cannot be
        # smuggled through even if a permissive external assessor says pass.
        malicious=answer+' Нанесите 5 мл средства.'
        assert not current_lotion_rule_candidate(malicious,s,t,p,[],[])
        assert not current_lotion_rule_candidate(answer,s,t,p,[{'verification_status':'VERIFIED','text':'Иная инструкция.'}],[])


@pytest.mark.parametrize('wrong',[
    TARGET+' Но упаковка отличная.',TARGET+' Флакон протёк.',TARGET+' Крышка сломана.',
    TARGET+' Потом очистил и всё работает.',TARGET+' Через три дня скользкость исчезла.',
    TARGET+' Что делать?',TARGET+' Нанёс на другой материал.',
    'Не могу сказать, что не очищает кожу. После обработки кожа стала скользкой.',
    'Очищает кожу. После обработки кожа не стала скользкой.',
    'Не очищает ткань. После обработки кожа стала скользкой.',
    'Раньше не очищало кожу. После обработки кожа стала скользкой.',
    'Не очищает кожу. После обработки кожа стала скользкой?'
])
@pytest.mark.parametrize('side',['source','target'])
def test_reject_incomplete_uncertain_mixed_resolved_or_other_material(wrong,side):
    p=lotion();s=review(p,SOURCE,2,'wb','source');t=review(p,TARGET,2,'wb','target')
    answer=product_usage_reply(t,p,[],0)
    setattr(s if side=='source' else t,'text',wrong)
    assert not current_lotion_rule_candidate(answer,s,t,p,[],[])


@pytest.mark.parametrize('difference',['other_sku','other_rating','other_store','other_market','source_missing','manual','unsafe','supplement','fact_conflict','wrong_product_title'])
def test_reject_source_target_scope_and_evidence_changes(difference):
    p=lotion();s=review(p,SOURCE,2,'wb','source');t=review(p,TARGET,2,'wb','target')
    answer=product_usage_reply(t,p,[],0)
    if difference=='other_sku':s.product_id='other'
    elif difference=='other_rating':s.rating=5
    elif difference=='other_store':s.wb_account_id='other-store'
    elif difference=='other_market':s.marketplace='ozon'
    elif difference=='source_missing':s=None
    elif difference=='manual':s.manual=True
    elif difference=='unsafe':t.safety_critical=True
    elif difference=='supplement':t.sections={'supplement':'Спустя час проблема решилась.'}
    elif difference=='fact_conflict':p.facts=[{'verification_status':'VERIFIED','text':'Иная инструкция.'}]
    elif difference=='wrong_product_title':p.name='Синтетический лосьон для ткани'
    assert not current_lotion_rule_candidate(answer,s,t,p,[],[])


@pytest.mark.parametrize('title',[
    'Синтетический лосьон очиститель кожуха',
    'Синтетический косметический лосьон для кожи, очиститель ткани',
    'Синтетический лосьон очиститель не для кожи',
    'Синтетический лосьон очиститель для кожуха',
    'Синтетический лосьон для кожи, очиститель для очков',
])
def test_reject_lexically_similar_but_wrong_product_title(title):
    p=lotion();s=review(p,SOURCE,2,'wb','source');t=review(p,TARGET,2,'wb','target')
    answer=product_usage_reply(t,p,[],0)
    p.name=title
    assert not current_lotion_rule_candidate(answer,s,t,p,[],[])
