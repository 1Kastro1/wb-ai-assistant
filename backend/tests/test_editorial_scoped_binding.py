"""Current article scope, exact distributor fact and actual owner edit entrypoints."""
import asyncio
import pytest
from sqlalchemy import select
from app import unpublished_draft_triage as triage,editorial_audit_gate as gate,services
from app.db import Product,Review,Session,Draft,EditorialAuditReceipt,Publication
from app.verified_reply_library import COMPLAINT_CATEGORY
from app.verified_instructions import attach_verified_instructions,instruction_catalog
from test_unpublished_draft_triage import seed,batch,tick,draft_state,row
from test_editorial_audit_gate import fake_model_and_provider,pinned_synthetic_release,activate_synthetic,promote

ARTICLE='172177650'
FACT=next(item['text'] for item in instruction_catalog() if item['part_number']=='PREC-500' and item.get('retailer_article')==ARTICLE)
ANSWER='Здравствуйте! Спасибо за отзыв. Нам жаль, что товар не оправдал Ваших ожиданий. '+FACT
NEW='Здравствуйте! Благодарим за отзыв. Нам жаль, что товар не оправдал Ваших ожиданий. '+FACT
URL='/review-library/templates'


def setup_scope(client):
    actor,account=seed(client,message='Не очень чистит')
    with Session() as db:
        p=Product(id=ARTICLE,name='Очиститель POLLY ROLLY PREC-500',brand='POLLY ROLLY',category='Очистители универсальные',part_number='PREC-500',marketplace='wb')
        db.add(p);db.flush();db.get(Review,'r').product_id=p.id
        assert attach_verified_instructions(db,p)
        fact=next(f for f in p.facts if f.get('manufacturer_article')=='PREC-500')
        assert fact['source_type']=='supplier' and fact['supplier_role']=='exclusive_distributor';db.commit()
    payload={'text':ANSWER,'brand':'POLLY ROLLY','category':COMPLAINT_CATEGORY,'complaint':'Не очень чистит','product_id':ARTICLE,'product_marketplace':'wb'}
    created=client.post(URL,json=payload);assert created.status_code==201,created.text
    activate_synthetic(actor,account)
    return actor,account,created.json()['id']


def stage(client):
    actor,account,tid=setup_scope(client);jid=batch(actor,account)
    assert tick(jid)=='pending'
    assert row(jid)[1]['proposal_source']=='scoped_owner_template'
    assert tick(jid)=='verified_proposal'
    with Session() as db:
        preview=triage.current_proposal(db,jid,'r');assert preview and preview['quality']['editorial_scope_binding']['template_id']==tid
    return actor,account,tid,jid


def edit_scope(client,tid):
    result=client.patch(URL+'/'+tid,json={'text':NEW,'revision':0});assert result.status_code==200,result.text


def test_exact_scoped_template_is_selected_rechecked_and_bound_to_receipt(client,fake_model_and_provider):
    actor,account,tid,jid=stage(client);assert promote(jid)=='applied'
    with Session() as db:
        r,d=triage._get_pair(db,'r');receipt=db.scalar(select(EditorialAuditReceipt))
        assert d.quality['scoped_owner_template'] is True
        assert d.quality['editorial_scope_binding']==receipt.proof['article_scope']
        assert receipt.proof['article_scope']['template_id']==tid and gate.issue(db,r,d)==''
        assert d.model=='verified-scoped-template-editorial' and 'перчатки' in d.text
    assert fake_model_and_provider==[]


def test_actual_owner_template_edit_after_staged_proof_blocks_promotion(client,fake_model_and_provider):
    actor,account,tid,jid=stage(client);before=draft_state();edit_scope(client,tid)
    assert promote(jid)=='held' and draft_state()==before
    assert fake_model_and_provider==[]


def test_actual_owner_template_edit_after_reservation_invalidates_current_receipt(client,fake_model_and_provider):
    actor,account,tid,jid=stage(client);assert promote(jid)=='applied'
    with Session() as db:aid=services.propose_publish(db,['r'])['id']
    edit_scope(client,tid)
    with Session() as db:
        r,d=triage._get_pair(db,'r');assert gate.issue(db,r,d)
        with pytest.raises(ValueError):asyncio.run(services.confirm_action(db,aid,manual_ack=True,actor_id=actor))
        db.rollback();assert db.scalar(select(Publication.id)) is None
    assert fake_model_and_provider==[]


def test_historical_boolean_marker_and_body_without_current_matching_article_cannot_certify(client,fake_model_and_provider):
    actor,account,tid=setup_scope(client)
    with Session() as db:
        d=db.get(Draft,'dr');d.text=ANSWER;d.original=ANSWER;d.quality={'passed':True,'score':99,'scoped_owner_template':True}
        p=db.get(Product,ARTICLE);p.part_number='OTHER';p.facts=[];db.commit()
    before=draft_state();jid=batch(actor,account);assert tick(jid)=='held'
    with Session() as db:assert triage.current_proposal(db,jid,'r') is None
    assert draft_state()==before and fake_model_and_provider==[]
