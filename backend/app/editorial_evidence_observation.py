"""Staged-only evidence observation, not an egress/activation fence.

Use existing data and native PostgreSQL row versions, without modifying any
writer or table. A new proof must bind this revision, and a later read must
match. This does not serialize writes with a remote API operation. See the
rollout preconditions in docs/unpublished-draft-triage.md.
"""
import hashlib,json
from sqlalchemy import select,literal_column
from .db import Product, Setting, Memory, StoreListing

VERSION='staged-evidence-revision-v1'


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()


def _read(db,model,query,fields):
    # xmin observes actual native committed row replacement, including an
    # update restoring an earlier value. It is not a permanent receipt across
    # DB restore/wraparound. SQLite synthetic tests observe content only.
    pg=db.bind.dialect.name=='postgresql'
    if pg:query=query.add_columns(literal_column(model.__tablename__+'.xmin::text'))
    query=query.execution_options(populate_existing=True)
    rows=db.execute(query).all()
    return sorted(([getattr(row[0],name) for name in fields]+([row[1]] if pg else []) for row in rows),key=lambda value:_digest(value))


def dependencies(db,review,product):
    from .shared_marketplaces import equivalent_products,product_identity
    from .fitment_review_template import receipt_key,RECEIPT_PREFIX
    from .verified_reply_library import EDITS_KEY,SHARED_ALIASES_KEY
    from .assortment_questions import store_products
    from .safety import review_intent
    # Enumerate current dynamic dependencies, including a new counterpart or
    # removal. Do not copy raw data to audit records; only its final digest.
    # Current product is always present, irrespective of article quality.
    candidates=equivalent_products(db,product,fresh=True)
    assortment=(store_products(db,review.wb_account_id,fresh=True)
        if product.brand.strip().casefold()=='eikosha' and review_intent(review.text) in ('WEAK_SCENT','SCENT_IMPRESSION','AUTHENTICITY') else [])
    ids=sorted({item.id for item in [*candidates,*assortment,product]})
    keys={EDITS_KEY,*('official_domain:'+pid for pid in ids)}
    for item in candidates:
        for fact in item.facts or []:
            if isinstance(fact,dict) and fact.get('source_type')=='owner_verified_product_type':
                key=receipt_key(fact)
                if key.startswith(RECEIPT_PREFIX):keys.add(key)
    return candidates,assortment,ids,keys


def revision(db,review,product,rules,facts):
    from .shared_marketplaces import product_identity
    from .verified_reply_library import SHARED_ALIASES_KEY
    candidates,assortment,ids,keys=dependencies(db,review,product)
    products=_read(db,Product,select(Product).where(Product.id.in_(ids)),
        ('id','marketplace','name','brand','part_number','category','facts'))
    if len(products)!=len(ids):raise ValueError('evidence dependency changed while reading')
    settings=_read(db,Setting,select(Setting).where(Setting.key.in_(keys)),('key','value'))
    alias=db.scalar(select(Setting).where(Setting.key==SHARED_ALIASES_KEY).execution_options(populate_existing=True))
    # The ordinary verified learning path initializes an empty alias row.
    # Absent and empty have identical meaning; actual mapping edits are bound.
    aliases=alias.value if alias else {}
    if not isinstance(aliases,dict):raise ValueError('invalid template aliases')
    memories=_read(db,Memory,select(Memory).where(Memory.enabled==True),('id','text','scope','kind','enabled'))
    listings=_read(db,StoreListing,select(StoreListing).where(StoreListing.store_id==review.wb_account_id,
        StoreListing.product_id.in_([item.id for item in assortment])),('store_id','product_id','seen_at')) if assortment else []
    return _digest([VERSION,review.marketplace,review.wb_account_id,product.id,product_identity(product),
        ids,sorted(keys),products,settings,aliases,memories,listings,rules,facts])
