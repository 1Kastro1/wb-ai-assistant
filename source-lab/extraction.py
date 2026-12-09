"""Offline manufacturer-document extraction experiment.

Only caller-supplied HTML and an exact reviewed page identity are accepted.
No network, application imports, database access, verification or publication.
"""
import re
import hashlib
from dataclasses import dataclass
from urllib.parse import urlsplit
from lxml import html, etree
from trafilatura import extract

MAX_BYTES=512*1024
MAX_TEXT=16000
DROP_TAGS=('script','style','noscript','iframe','nav','footer','header','aside','form','svg','template')
DROP_MARKERS=re.compile(r'(?:^|[\s_-])(?:related|recommendations?|reviews?|comments?|advert(?:isement)?|cookie|promo|social)(?:$|[\s_-])',re.I)
ARTICLE=re.compile(r'(?:^|\s)(?:артикул\s+производителя|manufacturer\s+part\s+number|manufacturer\s+article)\s*:\s*([A-Z0-9][A-Z0-9._/-]{2,40})(?![A-Z0-9._/-])',re.I)
WARNING=re.compile(r'\d|\b(?:не|нет|без|нельзя|запрещено|опасно|осторожно|обязательно|never|not|warning|caution|must)\b',re.I)


@dataclass(frozen=True)
class PageIdentity:
    url: str
    brand: str
    article: str


def normalized(text):
    return ' '.join((text or '').casefold().replace('ё','е').split())


def token_present(text, token):
    return bool(token and re.search(r'(?<![\w.-])'+re.escape(normalized(token))+r'(?![\w.-])',normalized(text)))


def page_url_matches(url, expected):
    try:
        if url != expected or len(url)>2048:
            return False
        p=urlsplit(url)
        return bool(p.scheme=='https' and p.hostname and not p.username and not p.password
                    and p.port in (None,443) and not p.fragment)
    except ValueError:
        return False


def prune(root):
    # Navigation and other-product widgets may contain valid-looking
    # instructions. Do not mix their contents with the primary product.
    for element in list(root.iterdescendants()):
        if not isinstance(element.tag,str):
            if element.getparent() is not None:
                element.getparent().remove(element)
            continue
        attributes=' '.join((element.get('id',''),element.get('class',''),element.get('role','')))
        hidden=(element.get('hidden') is not None or element.get('aria-hidden')=='true'
                or bool(re.search(r'display\s*:\s*none|visibility\s*:\s*hidden',element.get('style',''),re.I)))
        if element.tag.lower() in DROP_TAGS or hidden or DROP_MARKERS.search(attributes):
            if element.getparent() is not None:
                element.drop_tree()


def rejected(reason):
    return {'status':'REJECTED','reason':reason,'candidate_text':'','verification_status':'WEB_UNVERIFIED'}


def analyze(raw, url, identity, *, extractor=extract):
    if not isinstance(raw,bytes) or not raw or len(raw)>MAX_BYTES:
        return rejected('document_size')
    if not page_url_matches(url,identity.url):
        return rejected('source_identity')
    if not identity.brand.strip() or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{2,40}',identity.article):
        return rejected('missing_exact_product')
    try:
        root=html.fromstring(raw,parser=html.HTMLParser(encoding='utf-8',no_network=True,huge_tree=False))
    except (etree.ParserError,ValueError):
        return rejected('html_parse')
    prune(root)
    regions=root.xpath('//main')
    if not regions:
        regions=root.xpath('//article')
    if len(regions)!=1:
        return rejected('ambiguous_primary_region')
    main=regions[0]
    headings=main.xpath('.//h1')
    if len(headings)!=1:
        return rejected('ambiguous_heading')
    title=headings[0].text_content()
    visible=' '.join(main.itertext())
    articles={match.group(1).casefold() for match in ARTICLE.finditer(visible)}
    if not token_present(title,identity.brand) or not token_present(title,identity.article):
        return rejected('wrong_heading')
    if articles!={identity.article.casefold()}:
        return rejected('wrong_or_multiple_articles')
    # Preserve complete warning paragraphs/list items and numeric table cells.
    # This conservative comparison rejects extraction loss rather than
    # attempting to reconstruct incomplete instructions.
    important=[]
    for node in main.xpath('.//p|.//li|.//td|.//th'):
        value=' '.join(node.itertext()).strip()
        if value and WARNING.search(value):
            important.append(normalized(value))
    try:
        source=html.tostring(main,encoding='unicode')
        content=extractor(source,output_format='txt',fast=True,favor_precision=True,
            include_comments=False,include_tables=True,include_links=False,include_images=False)
    except (ValueError,TypeError,etree.LxmlError):
        return rejected('extraction_error')
    if not isinstance(content,str) or len(content.strip())<80 or len(content)>MAX_TEXT:
        return rejected('empty_or_oversize_extraction')
    normalized_content=normalized(content)
    if any(value not in normalized_content for value in important):
        return rejected('missing_numeric_or_warning_text')
    return {'status':'CANDIDATE','verification_status':'WEB_UNVERIFIED',
        'candidate_text':content.strip(),'source':url,'brand':identity.brand,
        'article':identity.article,'document_sha256':hashlib.sha256(raw).hexdigest(),
        'extractor':'trafilatura-2.4.0','preserved_critical_segments':len(important)}
