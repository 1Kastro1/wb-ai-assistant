"""Actual Ozon catalog writer with synthetic responses and independent sessions."""
from app.db import Product, StoreProfile, Session, Setting
from app.fitment_review_template import owner_type_status, persist_owner_type, receipt_key, _ledger_key
from app.ozon_content import store_card
from sqlalchemy import select


def test_catalog_stale_writer_preserves_separate_owner_type_without_copy():
    p_id='ozon:qa-store:123';s_id='qa-store'
    with Session() as db:
        db.add_all([StoreProfile(id=s_id,name='QA',provider='ozon'),Product(id=p_id,name='Synthetic timing belt',brand='SUN',part_number='SYNTH-01',marketplace='ozon',facts=[])])
        db.commit()
    stale_before=Session(); stale_after=Session()
    try:
        old=stale_before.get(Product,p_id); old_store=stale_before.get(StoreProfile,s_id)
        assert old.facts==[]
        with Session() as owner:
            p=owner.scalar(select(Product).where(Product.id==p_id).with_for_update());s=owner.get(StoreProfile,s_id)
            receipt=persist_owner_type(owner,p,s,'Ремень ГРМ','synthetic-owner');owner.commit()
            assert owner_type_status(owner,p,s)['state']=='confirmed'
        loaded=stale_after.get(Product,p_id);loaded_store=stale_after.get(StoreProfile,s_id)
        # New authority is not mirrored in Product.facts.
        assert loaded.facts==[]
        item={'id':1,'sku':123,'name':'Synthetic timing belt','offer_id':'SYNTH-SELLER'}
        attrs={'sku':123,'name':'Synthetic timing belt','attributes':[
          {'id':1,'values':[{'value':'SUN'}]},{'id':2,'values':[{'value':'SYNTH-01'}]}]}
        defs={1:'Бренд',2:'Артикул производителя'}
        store_card(stale_before,old_store,item,attrs,defs);stale_before.commit()
        with Session() as check:
            p=check.get(Product,p_id);s=check.get(StoreProfile,s_id)
            assert owner_type_status(check,p,s)['receipt']==receipt['receipt']
            assert check.get(Setting,receipt_key(receipt)).value==receipt
        store_card(stale_after,loaded_store,item,attrs,defs);stale_after.commit()
        with Session() as check:
            p=check.get(Product,p_id);s=check.get(StoreProfile,s_id)
            assert owner_type_status(check,p,s)['receipt']==receipt['receipt']
            assert all(f.get('receipt') is None for f in p.facts)
    finally:
        stale_before.close();stale_after.close()


def test_committed_ozon_identity_change_then_stale_reversion_never_rearms():
    p_id='ozon:qa-store:123';s_id='qa-store'
    with Session() as db:
        db.add_all([StoreProfile(id=s_id,name='QA',provider='ozon'),Product(id=p_id,name='Synthetic timing belt',brand='SUN',part_number='SYNTH-01',marketplace='ozon',facts=[])])
        db.commit()
    item={'id':1,'sku':123,'name':'Synthetic timing belt','offer_id':'SYNTH-SELLER'}
    def attrs(part):
        return {'sku':123,'name':'Synthetic timing belt','attributes':[
          {'id':1,'values':[{'value':'SUN'}]},{'id':2,'values':[{'value':part}]}]}
    defs={1:'Бренд',2:'Артикул производителя'}
    with Session() as owner:
        p=owner.scalar(select(Product).where(Product.id==p_id).with_for_update());s=owner.get(StoreProfile,s_id)
        receipt=persist_owner_type(owner,p,s,'Ремень ГРМ','synthetic-owner');owner.commit()
    with Session() as stale:
        p_stale=stale.get(Product,p_id);s_stale=stale.get(StoreProfile,s_id)
        with Session() as changed:
            store_card(changed,changed.get(StoreProfile,s_id),item,attrs('SYNTH-02'),defs)
            changed.commit()
            assert owner_type_status(changed,changed.get(Product,p_id),changed.get(StoreProfile,s_id))['state']=='needs_reconfirmation'
        # Actual stale update may write only facts, not part_number; either
        # way actual durable state is inspected and receipt stays invalid.
        store_card(stale,s_stale,item,attrs('SYNTH-01'),defs);stale.commit()
    with Session() as check:
        # Force full explicit reversion to the exact original identity.
        store_card(check,check.get(StoreProfile,s_id),item,attrs('SYNTH-01'),defs);check.commit()
        p=check.get(Product,p_id);s=check.get(StoreProfile,s_id)
        assert p.part_number=='SYNTH-01'
        assert owner_type_status(check,p,s)['state']=='needs_reconfirmation'
        assert check.get(Setting,_ledger_key(p_id,s_id)).value==receipt
