"""Read-only Uniqom API v2.1: confirmed OEM -> exact manufacturer article -> own listing.

Uniqom's documented goods API does not establish a VIN's original equipment.
A VIN/FRAME must first resolve to an unambiguous original OEM in an authoritative
vehicle catalog. Never send a VIN, FRAME, buyer question, or WB token here.
"""
import asyncio
import hashlib
import json
import re
import time
from uuid import uuid4

from sqlalchemy import and_, or_, select
from .db import Account, FitmentImport, Product, StoreListing, StoreProfile, setting
from .catalog_lookup_sql import brand_lookup_key, article_lookup_key
from .fitment_catalog import contains, norm, oe_numbers, vin_key, vehicle_match
from .shared_marketplaces import article_key, listing_owned, product_identity, product_reference, row_product_id
from .security import decrypt_secret, guard
from .vehicle_identifiers import vehicle_identifiers, valid_vehicle_identifier

ACCOUNT_ID = 'catalog:uniqom'
API_SOURCE = 'https://uniqom.ru/api/v2.1/info/'
TTL = 7 * 86400
FAILURE_TTL = 300
MAX_GOODS = 200
MAX_CHECKS = 12
TIMEOUT = 12
POLICY = 'uniqom-oem-v1'
LIMIT = asyncio.Semaphore(2)
PART_CODE = re.compile(r'[A-Za-z0-9][A-Za-z0-9 ./_-]{3,48}')
BRAND = re.compile(r'[A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9 .&_-]{0,59}')


def configured(db):
    return db.get(Account, ACCOUNT_ID) is not None


def key_revision(db):
    row = db.get(Account, ACCOUNT_ID)
    return hashlib.sha256(row.encrypted_token.encode()).hexdigest() if row else ''


def api_key(db):
    row = db.get(Account, ACCOUNT_ID)
    if not row:
        raise ValueError('UNIQOM_KEY_REQUIRED')
    try:
        key = decrypt_secret(row.encrypted_token)
    except Exception:
        raise ValueError('UNIQOM_KEY_REQUIRED') from None
    if not key:
        raise ValueError('UNIQOM_KEY_REQUIRED')
    return key


def safe_code(value):
    return (isinstance(value, str) and bool(PART_CODE.fullmatch(value))
            and any(c.isdigit() for c in value) and not valid_vehicle_identifier(value)
            and not vehicle_identifiers(value))


def safe_brand(value):
    return isinstance(value, str) and bool(BRAND.fullmatch(value)) and not vehicle_identifiers(value)


class UniqomCatalog:
    async def request(self, operation, key, **params):
        # The egress allowlist binds both operations to exact GET endpoints.
        # API keys are query parameters as documented, never part of stored URLs.
        try:
            result = await guard.request('uniqom', operation, params={**params, 'api_key': key},
                                         timeout_seconds=6)
        except ValueError as error:
            status = re.search(r'HTTP (401|403|429)', str(error))
            raise ValueError('UNIQOM_ACCESS_REQUIRED' if status and status[1] in ('401', '403')
                             else 'UNIQOM_UNAVAILABLE') from None
        if not isinstance(result, dict):
            raise ValueError('UNIQOM_UNAVAILABLE')
        if result.get('error'):
            code = result['error'].get('code') if isinstance(result['error'], dict) else None
            raise ValueError('UNIQOM_ACCESS_REQUIRED' if str(code) in ('401', '403')
                             else 'UNIQOM_UNAVAILABLE')
        return result

    async def search(self, key, number):
        if not safe_code(number):
            raise ValueError('UNIQOM_INVALID_OEM')
        data = await self.request('searchall', key, term=number)
        goods = data.get('goods')
        if not isinstance(goods, list):
            raise ValueError('UNIQOM_UNAVAILABLE')
        if len(goods) > MAX_GOODS:
            raise ValueError('UNIQOM_TOO_MANY')
        result = []
        for item in goods:
            if not isinstance(item, dict):
                continue
            item_id, brand, article = item.get('id'), item.get('brand'), item.get('article_code')
            if type(item_id) is not int or item_id <= 0 or not safe_brand(brand) or not safe_code(article):
                continue
            # A supplier variation/clone is not established by brand/article
            # alone. Do not select one if there is another variant.
            result.append({'id': item_id, 'brand': brand, 'article': article,
                           'variant': str(item.get('clone_key') or '') + '|' + str(item.get('variation_code') or '')})
        return result

    async def oems(self, key, good_id):
        if type(good_id) is not int or good_id <= 0:
            raise ValueError('UNIQOM_UNAVAILABLE')
        data = await self.request('goodoems', key, good_id=good_id)
        values = data.get('data')
        if not isinstance(values, list) or len(values) > 2000:
            raise ValueError('UNIQOM_UNAVAILABLE')
        return [v for v in values if isinstance(v, str) and len(v) <= 120]


catalog = UniqomCatalog()


BRAND_NAMES = {
    'toyota': ('тойота',), 'nissan': ('ниссан',), 'suzuki': ('сузуки',),
    'mazda': ('мазда',), 'mitsubishi': ('митсубиси', 'мицубиси'),
    'honda': ('хонда',), 'subaru': ('субару',), 'lexus': ('лексус',),
    'hyundai': ('хендай', 'хёндай', 'хундай'), 'kia': ('киа',),
    'ford': ('форд',), 'bmw': ('бмв',), 'renault': ('рено',),
    'peugeot': ('пежо',), 'citroen': ('ситроен',),
    'volkswagen': ('vw', 'фольксваген'), 'vw': ('volkswagen', 'фольксваген'),
}


def brand_in_question(text, brand):
    return any(contains(text, value) for value in (brand, *BRAND_NAMES.get(norm(brand), ())))


def matched_oem_brands(values, number, expected_brand, question_text):
    """The documented OEM strings contain number + manufacturer, not WB IDs."""
    target = norm(number)
    brands = {}
    for value in values:
        # Match the entire number including leading zeroes, followed by
        # a nonempty manufacturer. Do not accept substrings or similar codes.
        pattern = r'^\s*' + r'[ ._/-]*'.join(map(re.escape, target)) + r'\s+(.+?)\s*$'
        match = re.fullmatch(pattern, value, re.I)
        if not match:
            continue
        brand = match[1]
        if not safe_brand(brand):
            continue
        if expected_brand:
            if norm(brand) != norm(expected_brand):
                continue
        elif not brand_in_question(question_text, brand):
            # A bare number may exist under several makes. A supplier search
            # is not an authoritative vehicle decode or disambiguation.
            continue
        brands[norm(brand)] = brand
    return brands


def part_scope(product):
    """Distinguish same-category parts, axes and sides without model guesses."""
    from .internet_fitment import target_part
    text = (product.name or '') + ' ' + (product.category or '')
    value = text.casefold().replace('ё', 'е')
    positions = [key for key, pattern in (
        ('front', r'\bпередн\w*|\bfront\b'), ('rear', r'\bзадн\w*|\brear\b'),
        ('left', r'\bлев\w*|\bleft\b|\blh\b'), ('right', r'\bправ\w*|\bright\b|\brh\b'),
        ('upper', r'\bверхн\w*|\bupper\b'), ('lower', r'\bнижн\w*|\blower\b'),
    ) if re.search(pattern, value)]
    return [norm(product.category), target_part(product) or '', positions]


def same_part(product, item):
    return part_scope(product) == part_scope(item)


def anchor_matches_part(db, store, row, product):
    if row.get('part_scope') is not None:
        return row['part_scope'] == part_scope(product)
    pid = row_product_id(row)
    if pid:
        item = db.get(Product, pid)
        return bool(item and listing_owned(db, store, item) and same_part(product, item))
    # Legacy automatic OEM records were keyed by category only. Reuse them
    # only if the category itself specifies the exact part/position.
    from types import SimpleNamespace
    category_only = SimpleNamespace(name='', category=row.get('category') or '')
    return bool(part_scope(product)[1] and part_scope(category_only) == part_scope(product))


def scoped_products(db, question, product, goods):
    """Only exact identities in the active store and the requested category."""
    category = norm(product.category)
    if not category:
        return {}
    store = db.get(StoreProfile, question.wb_account_id)
    provider = store.provider if store else 'wb'
    base = select(Product).where(Product.marketplace == provider)
    if provider == 'wb':
        base = base.join(StoreListing, StoreListing.product_id == Product.id).where(
            StoreListing.store_id == question.wb_account_id)
    else:
        base = base.where(Product.id.startswith(provider + ':' + question.wb_account_id + ':', autoescape=True))
    identities = {(g['brand'].strip().casefold(), article_key(g['article'])) for g in goods}
    if not identities:
        return {}
    query = base.where(or_(*(and_(brand_lookup_key(Product.brand) == brand,
                                article_lookup_key(Product.part_number) == article)
                              for brand, article in sorted(identities))))
    direct = list(db.scalars(query))
    # Older WB cards often have the verified manufacturer number only in
    # characteristics, not Product.part_number. Use the same exact identity
    # parser as the rest of the catalog, never seller SKU or title guessing.
    legacy = list(db.scalars(base.where(
        brand_lookup_key(Product.brand).in_({key[0] for key in identities}),
        Product.part_number == '').limit(5000)))
    matches = {}
    for item in [*direct, *legacy]:
        identity = product_identity(item)
        if identity not in identities or norm(item.category) != category or not listing_owned(db, question.wb_account_id, item):
            continue
        if not same_part(product, item):
            continue
        if provider == 'wb' and not re.fullmatch(r'[1-9][0-9]{0,11}', item.id):
            continue
        matches.setdefault(identity, []).append(item)
    return matches


def vehicle_oem(db, question, product):
    """Reuse only positively identified original OEM anchors, not any cross."""
    vins = set(vehicle_identifiers(question.text))
    if len(vins) != 1:
        return None
    hashed = vin_key(db, question.wb_account_id, next(iter(vins)))
    found = {}
    for item in db.scalars(select(FitmentImport).where(FitmentImport.store_id == question.wb_account_id,
                                                       FitmentImport.active == True, FitmentImport.verified == True)):
        for row in item.rows:
            if (not row.get('fit') or row.get('vin_hash') != hashed
                    or norm(row.get('category')) != norm(product.category)
                    or not vehicle_match(question.text, row, hashed)):
                continue
            if row.get('uniqom_auto') or not anchor_matches_part(db, question.wb_account_id, row, product):
                continue
            # Explicitly recorded OEM anchors, including legacy PartSouq
            # structured results, or a seller-confirmed OEM in a VIN row.
            if row.get('oe_brand') and len(oe_numbers(row)) == 1:
                raw = row['oe_number']
                brand = row['oe_brand']
            elif (not row_product_id(row) and (row.get('role') == 'vin_oem_anchor'
                    or item.source.startswith('https://partsouq.com/en/partcatalog/diagram/'))):
                raw, brand = row.get('part_number'), row.get('brand')
            else:
                continue
            if safe_code(raw) and safe_brand(brand):
                found[(norm(brand), norm(raw))] = (brand, raw, item.source)
    return next(iter(found.values())) if len(found) == 1 else None


def current_row(db, store, row):
    """Revalidate auto evidence at answer time; no expired/cross-store mapping."""
    if not row.get('uniqom_auto'):
        return True
    if (row.get('uniqom_policy') != POLICY or not configured(db)
            or row.get('uniqom_key_revision') != key_revision(db)
            or not isinstance(row.get('expires_at'), (int, float))
            or row['expires_at'] <= time.time()):
        return False
    item = db.get(Product, row_product_id(row))
    return bool(item and listing_owned(db, store, item)
                and product_identity(item) == (str(row.get('brand', '')).strip().casefold(),
                                               article_key(row.get('part_number')))
                and norm(item.category) == norm(row.get('category'))
                and row.get('part_scope') == part_scope(item))


def retry_key(db, question, product):
    # No plaintext VIN/FRAME or API key is retained in cache keys.
    identity = [question.wb_account_id, question.id, question.text, product.id, product.category,
                product.name, product_identity(product), key_revision(db), POLICY]
    return 'uniqom-lookup:' + question.wb_account_id + ':' + hashlib.sha256(
        json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


async def resolve(db, question, product, number, brand='', *, original_source=''):
    """Only persist direct original or explicit branded OEM relations."""
    if not safe_code(number) or (brand and not safe_brand(brand)):
        return {'status': 'UNIQOM_INVALID_OEM', 'our_candidates': []}
    vins = set(vehicle_identifiers(question.text))
    if vins:
        anchor = vehicle_oem(db, question, product)
        if not anchor or (norm(anchor[0]), norm(anchor[1])) != (norm(brand), norm(number)):
            return {'status': 'UNIQOM_NEEDS_OEM', 'our_candidates': []}
    revision = key_revision(db)
    if not revision:
        return {'status': 'UNIQOM_KEY_REQUIRED', 'our_candidates': []}
    snapshot = (question.text, question.product_id, question.wb_account_id,
                product.name, product.category, product_identity(product))
    try:
        key = api_key(db)
        async with asyncio.timeout(TIMEOUT):
            async with LIMIT:
                goods = await catalog.search(key, number)
                local = scoped_products(db, question, product, goods)
                # Same branded article under multiple supplier IDs may have
                # different applications. Require a single supplier identity.
                buckets = {}
                for good in goods:
                    identity = (good['brand'].strip().casefold(), article_key(good['article']))
                    if identity in local:
                        buckets.setdefault(identity, {})[good['id']] = good
                pairs = [(next(iter(values.values())), local[identity]) for identity, values in buckets.items()
                         if len(values) == 1]
                pairs.sort(key=lambda pair: (not any(p.id == product.id for p in pair[1]), pair[0]['id']))
                proven = []
                errors = []
                for good, listings in pairs[:MAX_CHECKS]:
                    if norm(good['article']) == norm(number) and (
                            (brand and norm(good['brand']) == norm(brand))
                            or (not brand and brand_in_question(question.text, good['brand']))):
                        brands = {norm(good['brand']): good['brand']}
                    else:
                        try:
                            values = await catalog.oems(key, good['id'])
                        except ValueError as error:
                            errors.append(str(error))
                            continue
                        brands = matched_oem_brands(values, number, brand, question.text)
                    if len(brands) == 1:
                        proven.append((good, [p.id for p in listings], next(iter(brands.values()))))
    except TimeoutError:
        return {'status': 'UNIQOM_UNAVAILABLE', 'our_candidates': []}
    except ValueError as error:
        code = str(error)
        return {'status': code if code in ('UNIQOM_ACCESS_REQUIRED', 'UNIQOM_KEY_REQUIRED',
                'UNIQOM_UNAVAILABLE', 'UNIQOM_TOO_MANY', 'UNIQOM_INVALID_OEM') else 'UNIQOM_UNAVAILABLE',
                'our_candidates': []}
    db.refresh(question)
    db.refresh(product)
    db.expire_all()
    if (snapshot != (question.text, question.product_id, question.wb_account_id,
                     product.name, product.category, product_identity(product))
            or question.is_answered or key_revision(db) != revision):
        return {'status': 'UNIQOM_CONTEXT_CHANGED', 'our_candidates': []}
    if vins:
        anchor = vehicle_oem(db, question, product)
        if not anchor or (norm(anchor[0]), norm(anchor[1])) != (norm(brand), norm(number)):
            return {'status': 'UNIQOM_CONTEXT_CHANGED', 'our_candidates': []}
    if len({norm(oe_brand) for _, _, oe_brand in proven}) > 1:
        return {'status': 'UNIQOM_AMBIGUOUS_OEM', 'our_candidates': []}
    rows, candidates = [], []
    vins = set(vehicle_identifiers(question.text))
    hashed = vin_key(db, question.wb_account_id, next(iter(vins))) if len(vins) == 1 else ''
    for good, ids, oe_brand in proven:
        for pid in ids:
            item = db.get(Product, pid)
            if (not item or not listing_owned(db, question.wb_account_id, item)
                    or product_identity(item) != (good['brand'].strip().casefold(), article_key(good['article']))
                    or not same_part(product, item)):
                continue
            row = {'brand': good['brand'], 'part_number': good['article'], 'product_id': pid,
                   'category': product.category, 'part_scope': part_scope(product), 'fit': True, 'oe_number': number, 'oe_brand': oe_brand,
                   'uniqom_auto': True, 'uniqom_policy': POLICY, 'uniqom_key_revision': revision,
                   'uniqom_good_id': good['id'], 'expires_at': time.time() + TTL}
            if hashed:
                row['vin_hash'] = hashed
            rows.append(row)
            label, url = product_reference(item)
            candidates.append({'product_id': pid, 'wb_nm_id': pid if item.marketplace == 'wb' else '',
                               'brand': good['brand'], 'part_number': good['article'], 'name': item.name,
                               'article_label': label, 'url': url, 'source': API_SOURCE,
                               'requires_review': False, 'image_url': item.image_url})
    if not rows:
        status = ('UNIQOM_ACCESS_REQUIRED' if 'UNIQOM_ACCESS_REQUIRED' in errors else
                  'UNIQOM_UNAVAILABLE' if errors else 'UNIQOM_NO_VERIFIED_MATCH')
        return {'status': status, 'our_candidates': []}
    # Each result is bound to the exact OEM, store and vehicle (if supplied).
    # Never mark an entire supplier assortment complete or infer stock at WB.
    stable = [{k: v for k, v in row.items() if k != 'expires_at'} for row in rows]
    digest = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
    existing = db.scalar(select(FitmentImport).where(FitmentImport.store_id == question.wb_account_id,
                                                     FitmentImport.digest == digest))
    if existing:
        if not existing.active:
            return {'status': 'UNIQOM_NO_VERIFIED_MATCH', 'our_candidates': []}
        existing.rows = rows
    else:
        db.add(FitmentImport(id=str(uuid4()), store_id=question.wb_account_id, source=API_SOURCE,
                             digest=digest, verified=True, complete=False, rows=rows))
    db.flush()
    return {'status': 'UNIQOM_MATCHED', 'our_candidates': candidates,
            'sources': [{'source': API_SOURCE, 'text': f'Uniqom: подтверждённый OEM {rows[0]["oe_brand"]} {number}; точные артикулы товаров магазина.',
                         'verification_status': 'VERIFIED'}]}
