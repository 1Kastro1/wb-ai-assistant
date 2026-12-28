"""Current article-scoped template applicability in the opt-in editorial path."""
from .db import setting
from .scoped_review_templates import allowed,scoped_body,presentation_keys
from .verified_reply_library import EDITS_KEY,COMPLAINT_CATEGORY
from .template_candidate_safety import complete_trigger_matches,uncertain_complaint
from .owner_reply_policy import constraints


def current(db,review,product,answer,rules,*,marked=False):
    if not isinstance(answer,str) or not answer.strip():return 'invalid',None
    if not scoped_body(db,answer,rules=rules):return ('invalid',None) if marked else ('unscoped',None)
    edits=setting(db,EDITS_KEY,{})
    if not isinstance(edits,dict) or uncertain_complaint(review):return 'invalid',None
    matches=[]
    from .unpublished_draft_triage import digest
    for identifier,item in edits.items():
        if (not isinstance(item,dict) or not item.get('product_scope') or item.get('manual') is not True
                or item.get('deleted') or item.get('enabled',True) is not True or item.get('active',True) is not True
                or item.get('category')!=COMPLAINT_CATEGORY or not item.get('complaint') or not isinstance(item.get('text'),str)):
            continue
        # Historical body keys quarantine previous presentations, never grant
        # permission. Compare only the current stored body and current trigger.
        signatures=set(item.get('scope_signatures') or [])|{constraints(rules)['signature']}
        if not (presentation_keys(answer,signatures)&presentation_keys(item['text'],signatures)):continue
        if not complete_trigger_matches(review,item['complaint']):continue
        if not allowed(db,item['product_scope'],review,product,answer,rules):continue
        matches.append({'template_id':identifier,'revision_digest':digest([identifier,item,answer,product.id,review.marketplace])})
    return ('scoped',matches[0]) if len(matches)==1 else ('invalid',None)
