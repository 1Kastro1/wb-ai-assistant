"""Shared reply experience and marketplace-neutral product identity."""
import re
from sqlalchemy import select, func, or_, and_, String
from .db import Product, StoreProfile, StoreListing, Setting, setting
from .verified_instructions import manufacturer_articles

POLICY_VERSION = 'all-marketplaces-1'


def article_key(value):
    return re.sub(r'[^A-ZА-ЯЁ0-9]', '', str(value or '').upper())


def product_identity(product):
    if not product or not str(product.brand or '').strip():
        return None
    if re.search(r'набор|комплект|ассорти', getattr(product, 'name', '') or '', re.I):
        return None
    articles = {article_key(value) for value in manufacturer_articles(product)} - {''}
    if len(articles) != 1:
        return None
    return str(product.brand).strip().casefold(), next(iter(articles))


def equivalent_products(db, product, *, fresh=False):
    identity = product_identity(product)
    if not identity:
        return [product] if product else []
    raw_articles = manufacturer_articles(product)
    from .catalog_lookup_sql import brand_lookup_key,article_lookup_key
    brand=brand_lookup_key(Product.brand)==identity[0]
    # Keep the indexed manufacturer-article path separate from legacy JSON
    # lookup. A single OR forced a full catalog scan for every review card.
    direct_query=select(Product).where(brand,article_lookup_key(Product.part_number)==identity[1])
    legacy_query=select(Product).where(brand,Product.part_number=='',or_(
        *(Product.facts.cast(String).contains(article) for article in {*raw_articles,identity[1]})))
    if fresh:
        direct_query=direct_query.execution_options(populate_existing=True)
        legacy_query=legacy_query.execution_options(populate_existing=True)
    direct=list(db.scalars(direct_query));legacy=list(db.scalars(legacy_query))
    candidates=[*direct,*legacy]
    matches = [candidate for candidate in candidates if product_identity(candidate) == identity]
    return [product, *(candidate for candidate in matches if candidate.id != product.id)]


def equivalent_product_groups(db, products):
    """Resolve a page in two queries, preserving each source's legacy predicate."""
    from .catalog_lookup_sql import brand_lookup_key, article_lookup_key
    products = list(products)
    result = {product.id: [product] for product in products}
    sources = []
    for product in products:
        identity = product_identity(product)
        if identity:
            articles = tuple(sorted({*manufacturer_articles(product), identity[1]}))
            sources.append((product, identity, articles))
    if not sources:
        return result
    identities = {identity for _, identity, _ in sources}
    brand = brand_lookup_key(Product.brand)
    article = article_lookup_key(Product.part_number)
    direct = list(db.scalars(select(Product).where(or_(
        *(and_(brand == key[0], article == key[1]) for key in sorted(identities))))))
    by_identity = {key: [] for key in identities}
    for candidate in direct:
        key = product_identity(candidate)
        if key in by_identity:
            by_identity[key].append(candidate)
    # The same canonical article can have different source spellings. Keep
    # their original LIKE alternatives separate, rather than widening matches.
    signatures = list(dict.fromkeys((identity, articles) for _, identity, articles in sources))
    flags = [and_(brand == key[0], or_(
        *(Product.facts.cast(String).contains(raw) for raw in articles)))
        for key, articles in signatures]
    legacy = {signature: [] for signature in signatures}
    for row in db.execute(select(Product, *flags).where(Product.part_number == '', or_(*flags))):
        candidate = row[0]
        key = product_identity(candidate)
        for signature, matched in zip(signatures, row[1:]):
            if matched and key == signature[0]:
                legacy[signature].append(candidate)
    for product, identity, articles in sources:
        candidates = by_identity[identity] + legacy[(identity, articles)]
        result[product.id] = [product, *(candidate for candidate in candidates if candidate.id != product.id)]
    return result


def shared_counters(db, prefix):
    result = {}
    def add(target, source):
        for key, value in source.items():
            if isinstance(value, dict):
                add(target.setdefault(key, {}), value)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                target[key] = target.get(key, 0) + value
    for row in db.scalars(select(Setting).where(Setting.key.startswith(prefix))):
        if isinstance(row.value, dict):
            add(result, row.value)
    return result


def internet_fitment_enabled(db, store_id):
    shared = setting(db, 'internet-fitment-enabled:shared', None)
    if shared is not None:
        return bool(shared)
    # Existing WB preference becomes the default for all connected marketplaces.
    wb_ids = list(db.scalars(select(StoreProfile.id).where(StoreProfile.provider == 'wb')))
    return any(bool(setting(db, 'internet-fitment-enabled:' + sid, False)) for sid in set([store_id, 'owner', *wb_ids]))


def listing_owned(db, store_id, product):
    if not product:
        return False
    store = db.get(StoreProfile, store_id)
    provider = store.provider if store else 'wb'
    if product.marketplace != provider:
        return False
    if provider == 'wb':
        return bool(db.get(StoreListing, (store_id, product.id)))
    return product.id.startswith(provider + ':' + store_id + ':')


def resolve_listing(db, store_id, reference, current_product_id=''):
    reference = str(reference or '').strip()
    if not reference:
        return None
    store = db.get(StoreProfile, store_id)
    provider = store.provider if store else 'wb'
    ids = [reference] if provider == 'wb' or reference.startswith(provider + ':' + store_id + ':') else [provider + ':' + store_id + ':' + reference]
    if provider == 'ozon':
        ids += [setting(db, 'ozon-product:' + store_id + ':' + reference, '')]
    for pid in ids:
        product = db.get(Product, pid) if pid else None
        if product and (listing_owned(db, store_id, product) or product.id == current_product_id):
            return product
    return None


def row_product_id(row):
    return row.get('product_id') or row.get('wb_nm_id') or ''


def product_reference(product):
    from .assortment_questions import catalog_reference
    label, url = catalog_reference(product) or ('артикул нашего каталога ' + product.id.rsplit(':', 1)[-1], '')
    return label, url if url.startswith('https://') else ''

