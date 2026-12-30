"""Reviewed product instructions, matched by exact manufacturer article."""
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit


@lru_cache(maxsize=1)
def instruction_catalog():
    return json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))


def manufacturer_articles(product):
    result = {str(getattr(product, 'part_number', '') or '').strip().upper()}
    for fact in getattr(product, 'facts', None) or []:
        if fact.get('verification_status') == 'VERIFIED' and (str(fact.get('source', '')).startswith('Карточка WB:') or (fact.get('source') == 'Карточка товара' and fact.get('source_type') == 'marketplace')):
            for match in re.finditer(r'(?:^|\n)Артикул производителя\s*:\s*([^\n]+)', str(fact.get('text', '')), re.I):
                result.add(match.group(1).strip().upper())
    return result - {''}


def normalized_article(product, value):
    article=str(value or '').strip().upper()
    return re.sub(r'^A-', 'A', article) if str(getattr(product,'brand','')).strip().upper()=='EIKOSHA' else article


def _articles(product):
    return {normalized_article(product,value) for value in manufacturer_articles(product)}


def _exact_records(product):
    brand=str(getattr(product,'brand','')).strip().upper()
    return [row for row in instruction_catalog() if row.get('identity_source') and row['brand']==brand and row['part_number'] in _articles(product)]


def matching_instructions(product):
    articles=_articles(product)
    name=getattr(product,'name','') or ''
    # Verified WB refill identity only; vendorCode alone is never sufficient.
    if getattr(product, 'marketplace', '') == 'wb' and str(getattr(product, 'id', '')) == '195989315':
        if (str(getattr(product, 'brand', '')).strip().upper() != 'KANGAROO'
                or not re.fullmatch(r'очиститель универсальный profoam 2000,? сменный блок', ' '.join(name.casefold().split()))
                or articles - {'320409-X'}):
            return []
        articles = {'320409-X'}
    if len(articles)!=1 or 'набор' in name.lower():return []
    brand=str(getattr(product,'brand','')).strip().upper()
    def applicable(row):
        if row['brand'] != brand or row['part_number'].upper() not in articles:
            return False
        if row.get('required_model'):
            models = re.findall(r'\bprofoam\s*[- ]?\s*(\d+)\b', name, re.I)
            if models != [row['required_model']] or re.search(r'комплект|ассорти', name, re.I):
                return False
        if row.get('identity_source') and re.search(r'комплект|ассорти', name, re.I):
            return False
        return row['source_type'] == 'manufacturer' or (
            row['source_type'] == 'supplier' and row.get('supplier_role') == 'exclusive_distributor'
            and getattr(product, 'marketplace', None) == row.get('retailer_marketplace')
            and str(getattr(product, 'id', '')) == row.get('retailer_article'))
    return [row for row in instruction_catalog() if applicable(row)]


def _fact_matches(row,fact):
    return (fact.get('catalog_instruction') is True and fact.get('kind')=='instruction' and fact.get('verification_status')=='VERIFIED' and fact.get('source')==row['url'] and fact.get('source_type')==row['source_type'] and fact.get('manufacturer_article')==row['part_number'] and fact.get('text')==row['text'] and fact.get('source_checked_at')==row['checked_at'] and (row['source_type']!='supplier' or fact.get('supplier_role')==row['supplier_role'] and fact.get('identity_source')==row['identity_source']))


def reviewed_supplier_fact_current(product,fact):
    return bool(fact.get('source_type')=='supplier' and fact.get('catalog_instruction') is True and any(row['source_type']=='supplier' and _fact_matches(row,fact) for row in matching_instructions(product)))


def exact_catalog_fact_current(product,fact):
    # A cached recipe for another item is not evidence for the refill (or vice versa).
    if fact.get('catalog_instruction') and (fact.get('manufacturer_article') == '320409-X'
            or getattr(product, 'marketplace', '') == 'wb' and str(getattr(product,'id','')) == '195989315'):
        return any(_fact_matches(row, fact) for row in matching_instructions(product))
    records=[row for row in instruction_catalog() if row.get('identity_source')]
    source=str(fact.get('source') or '')
    try:host=urlsplit(source).hostname or ''
    except ValueError:return False
    supplier_hosts={urlsplit(row['url']).hostname for row in records if row['source_type']=='supplier'}
    if any(host==h or host.endswith('.'+h) for h in supplier_hosts if h):return reviewed_supplier_fact_current(product,fact)
    if fact.get('kind')=='instruction' and not fact.get('catalog_instruction'):
        known=[row for row in records if source==row['url']];article=normalized_article(product,fact.get('manufacturer_article'))
        if known:return fact.get('source_type')=='manufacturer' and any(row in matching_instructions(product) and row['part_number']==article and row['source_type']=='manufacturer' for row in known)
        if article and fact.get('source_type')=='manufacturer':
            target=_exact_records(product)
            if target:return any(row in matching_instructions(product) and row['part_number']==article for row in target)
    if not fact.get('catalog_instruction') and fact.get('source_type')!='supplier':return True
    target=_exact_records(product)
    if target and fact.get('source_type')=='supplier' and fact.get('kind')=='instruction':return reviewed_supplier_fact_current(product,fact)
    if not fact.get('catalog_instruction'):return True
    bound=target or [row for row in records if source==row['url'] or source in row.get('replaces_urls',()) and normalized_article(product,fact.get('manufacturer_article'))==row['part_number']]
    return not bound or any(_fact_matches(row,fact) for row in matching_instructions(product) if row in records)


def attach_verified_instructions(db, product, known_domains=None):
    from .db import now, setting, set_setting
    items = matching_instructions(product)
    from .reviewed_knowledge import attach_reviewed_knowledge
    added = attach_reviewed_knowledge(db,product,known_domains)
    from .steam_deo_guidance import reviewed_steam_facts
    facts = list(product.facts or [])
    for fact in reviewed_steam_facts(product):
        if fact not in facts:
            facts.append(fact)
            added += 1
    if added:
        product.facts = facts
    for item in items:
        if item['source_type']=='manufacturer':
            host = urlsplit(item['url']).hostname
            key = 'official_domain:' + product.id
            existing_domain = known_domains.get(product.id,'') if known_domains is not None else str(setting(db, key, '') or '').lower()
            if existing_domain and existing_domain != host and not host.endswith('.' + existing_domain):continue
            if not existing_domain:
                set_setting(db, key, host)
                if known_domains is not None:known_domains[product.id]=host
        facts = list(product.facts or [])
        if any(_fact_matches(item,f) for f in facts):
            continue
        # Preserve user facts and descriptions; update only this reviewed instruction.
        facts = [f for f in facts if not (f.get('catalog_instruction') and (f.get('source')==item['url'] or f.get('source') in item.get('replaces_urls',()) and normalized_article(product,f.get('manufacturer_article'))==item['part_number']))]
        facts.append({'text': item['text'], 'source': item['url'], 'kind': 'instruction',
                      'verification_status': 'VERIFIED', 'source_type': item['source_type'],
                      'catalog_instruction': True, 'manufacturer_article': item['part_number'],
                      'source_checked_at': item['checked_at'], 'verified_at': now(),
                      'video_url': item.get('video_url', ''),**{key:item[key] for key in ('identity_source','supplier_role','additional_source') if key in item}})
        product.facts = facts
        added += 1
    return added


def prefer_manufacturer_instructions(facts):
    """Prevent seller usage text from overriding a reviewed manufacturer recipe."""
    official = [f for f in facts if f.get('kind') == 'instruction' and f.get('source_type') == 'manufacturer']
    specific=[f for f in official if f.get('applicability_scope')!='brand_category']
    if specific:official=specific
    if not official:
        return facts
    result = []
    for fact in facts:
        if fact in official:
            continue
        copy = dict(fact)
        copy['text'] = re.split(r'(?:способ применения|инструкция по применению|как применять)\s*:', str(copy.get('text', '')), maxsplit=1, flags=re.I)[0].strip()
        if copy['text'] and copy.get('kind') != 'instruction':
            result.append(copy)
    return official + result
