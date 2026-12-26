"""Fixed synthetic editorial preference evidence; not a new runtime gate."""
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from app import services
from app.db import Session,set_setting
from app.editorial_trial import scope
from app.owner_reply_policy import local_issues
from app.review_editorial import editorial_issues
from app.safety import classify

CASES=json.loads((Path(__file__).resolve().parents[2]/'quality-eval'/'editorial-preference-cases.json').read_text(encoding='utf-8'))

@pytest.mark.parametrize('case',CASES,ids=[c['id'] for c in CASES])
def test_preference_record_separates_machine_gates_from_human_verdict(case):
    product=SimpleNamespace(id='synthetic-'+case['id'],**case['product'],facts=case['facts'])
    review=SimpleNamespace(id='synthetic-review-'+case['id'],text=case['review'],rating=case['rating'],marketplace=case['marketplace'],sections={},**classify(case['review'],product.category))
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',True);db.commit()
        with scope(db,review):
            quality=services.assess_reply(review,product,case['candidate'],case['facts'])
            anchors=editorial_issues(review,product,case['candidate'],case['facts'])
            rules=local_issues(case['candidate'],case['rules'],review)
            assert bool(quality['passed']) is case['expected_local_pass'],quality
            assert (not anchors) is case['expected_editorial_anchor_pass'],anchors
            assert not rules,rules

def test_praise_human_rejection_does_not_become_machine_failure_or_approval_by_machine():
    cases={case['id']:case for case in CASES}
    old=cases['PREF-praise-rejected-old-two-clause'];new=cases['PREF-praise-r7b-approved'];generic=cases['PREF-praise-generic-control']
    assert old['review']==new['review']==generic['review']
    assert old['expected_editorial_anchor_pass'] and new['expected_editorial_anchor_pass']
    assert old['human_verdict']=='REJECTED'
    assert new['human_verdict']=='APPROVED_EXACT_SYNTHETIC' and new['historical_full_machine_proof']=='COMPLETE_1_OF_1'
    assert new['historical_model_timing_seconds']=={'selection':31.06,'verification':69.08,'total':100.16}
    assert 'Not re-executed by PREF local tests' in new['historical_machine_observation']
    assert generic['human_verdict']=='UNREVIEWED_CONTROL' and not generic['expected_editorial_anchor_pass']
    assert all(c['actual_model_role'].endswith('selection_B') for c in (old,new))
    assert {c['human_verdict'] for c in CASES if c['rating']<=3}=={'APPROVED_EXACT_SYNTHETIC'}
    assert sum(bool(c['facts']) for c in CASES if c['rating']<=3)==1

def test_current_rule_composed_r7b_exact_choice_matches_owner_approved_text():
    from app.review_action_cards import prepare,render_choice
    case=next(c for c in CASES if c['id']=='PREF-praise-r7b-approved')
    product=SimpleNamespace(id='synthetic-'+case['id'],**case['product'],facts=case['facts'])
    review=SimpleNamespace(id='synthetic-review-'+case['id'],text=case['review'],rating=case['rating'],marketplace=case['marketplace'],sections={},**classify(case['review'],product.category))
    with Session() as db:
        set_setting(db,'test_mode',True);set_setting(db,'editorial_action_cards_enabled',True);db.commit()
        with scope(db,review):
            plan=prepare(review,product,case['rules'],case['facts'])
            assert plan and plan['candidates']['B']==case['candidate']
            assert render_choice({'choice':'B'},plan,review,product,case['rules'],case['facts'])==case['candidate']
            assert 'поддержк' not in case['candidate'].casefold() and 'чат продавца' not in case['candidate'].casefold()
