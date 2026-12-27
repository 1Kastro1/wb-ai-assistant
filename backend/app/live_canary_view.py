"""Owner-only local preview, never generation, approval, or provider egress."""
from datetime import datetime, timezone
from sqlalchemy import select, cast, String
from . import live_canary as gate


def preview(db, actor_id, store_id, cfg):
    from .db import Action, Draft, Product, Publication, Review, StoreProfile, setting
    from .config import REAL_PUBLISH
    from .review_context import buyer_message
    from .safety import mask_vin
    from .scheduled_publication import eligibility_reason
    schedule = setting(db, 'automation_schedule', {}) or {}
    from . import pending_canary
    if not REAL_PUBLISH:
        return pending_canary.preview(db,actor_id,store_id,cfg)
    if (not gate.owner_ok(db, actor_id) or not REAL_PUBLISH or not cfg or cfg != gate.config()
            or setting(db, 'test_mode', True) is not True or setting(db, 'safe_mode', False)
            or setting(db, 'editorial_action_cards_enabled', False) or schedule.get('publication_enabled') is not False):
        return {'state': 'unavailable'}
    store = db.get(StoreProfile, store_id)
    if not store or store.provider != 'wb' or setting(db, 'active_store:'+actor_id, None) != store_id:
        return {'state': 'unavailable'}
    state = setting(db, gate.STATE_SETTING_NAME, {}) or {}
    if not isinstance(state, dict):
        return {'state': 'unavailable'}
    def display(review, answer):
        product = db.get(Product, review.product_id)
        return {'marketplace': store.provider, 'rating': review.rating, 'store': store.name,
                'product': product.name if product else '', 'buyer': mask_vin(buyer_message(review)), 'answer': answer}
    if state.get('status') in ('armed', 'consumed'):
        binding = state.get('binding') or {}
        if (state.get('ui_scope') != gate.UI_SCOPE or state.get('ui_store') != store_id
                or state.get('actor_id') != actor_id or binding.get('store_id') != store_id
                or binding.get('provider') != store.provider or binding.get('config') != gate.fingerprint(cfg)):
            return {'state': 'unavailable'}
        action = db.get(Action, state.get('action_id'))
        review = db.get(Review, binding.get('review_id'))
        items = (action.payload or {}).get('items') if action else None
        if (not action or action.kind != 'publish' or action.payload.get('live_canary') is not True or action.payload.get('ui_scope') != gate.UI_SCOPE
                or not review or review.wb_account_id != store_id or review.marketplace != store.provider
                or type(review.rating) is not int or not 1 <= review.rating <= 3
                or not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict)):
            return {'state': 'unavailable'}
        item = items[0]
        if (item.get('review_id') != review.id or item.get('draft_id') != binding.get('draft_id')
                or item.get('revision') != binding.get('revision') or not isinstance(item.get('text'), str)
                or gate.digest(item['text']) != binding.get('text_sha256')):
            return {'state': 'unavailable'}
        if state['status'] == 'armed':
            draft = db.get(Draft, binding.get('draft_id'))
            try:
                current = (action.status == 'pending' and review.status == 'pending_confirmation' and draft
                           and gate.utc(state['expires_at']) > datetime.now(timezone.utc)
                           and gate.exact_proof(db, review, draft, cfg) == binding)
            except (ValueError, KeyError, TypeError, AttributeError):
                current = False
            if not current:
                return {'state': 'unavailable'}
            return {'state': 'armed', 'action_id': action.id, **display(review, item['text'])}
        pub = db.get(Publication, state.get('publication_id'))
        if not pub or pub.action_id != action.id or pub.review_id != review.id:
            return {'state': 'unavailable'}
        allowed = ('in_flight', 'answer_pending', 'published', 'uncertain', 'mismatch', 'rejected')
        return {'state': 'readback' if pub.status == 'published' and pub.confirmed_at and state.get('egress_used') is True else 'awaiting',
                'publication_status': pub.status if pub.status in allowed else 'unknown',
                'action_id': action.id, **display(review, item['text'])}
    if state.get('status') not in (None, 'closed'):
        return {'state': 'unavailable'}
    selection=pending_canary.selected(db,cfg)
    if selection is not None:
        claim=selection.get('claim') or {}
        if claim.get('actor_id')!=actor_id or claim.get('store_id')!=store_id or not selection.get('draft_id'):
            return {'state':'unavailable'}
    # A current explicit preparation fences the scan to that exact draft.
    query = select(Review, Draft).join(Draft, Draft.review_id == Review.id).where(
        Review.wb_account_id == store_id, Review.marketplace == store.provider, Review.rating.between(1, 3),
        Review.received_at >= cfg['cutoff'], Review.status == 'draft_ready', Review.is_answered == False,
        Draft.revision == 1, Draft.quality_passed == True, Draft.quality_pending == False,
        Draft.quality_technical == False, Draft.quality_attention == False,
        ((cast(Draft.quality[gate.SOURCE]['version'].as_string(), String) == '1') |
         (cast(Draft.quality[pending_canary.MARKER]['version'].as_string(), String) == '1')),
        ~select(Publication.id).where(Publication.review_id == Review.id).exists()
    )
    if selection is not None:
        query=query.where(Draft.id==selection['draft_id'],Review.id==claim.get('review_id'))
    candidates=db.execute(query.order_by(Review.received_at.desc(), Review.id.desc()).limit(10))
    for review, draft in candidates:
        try:
            if selection is not None or not gate.source_current(draft, review, cfg):
                receipt=pending_canary.final_origin(db,draft,review,cfg)
                if not receipt or receipt['claim']['actor_id']!=actor_id:
                    continue
            gate.exact_proof(db, review, draft, cfg)
            if eligibility_reason(db, review, draft, schedule):
                continue
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        # Local authenticated API IDs are used solely for the existing arm
        # request. They are never rendered, logged or exported by the UI.
        return {'state': 'candidate', 'arm': {'review_id': review.id, 'draft_id': draft.id,
                'revision': draft.revision, 'text_sha256': gate.digest(draft.text), 'ui_scope': gate.UI_SCOPE}, **display(review, draft.text)}
    return {'state': 'no_candidate'}
