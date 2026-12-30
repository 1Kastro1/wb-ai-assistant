"""No arbitrary destinations or credentials are exposed to the assistant."""
import base64
import asyncio
import ctypes
import hashlib
import os
import re
import time
from urllib.parse import urlsplit
import httpx
from .db import Session, Audit, setting
from .publication_errors import PublicationError


class DimensionRateLimit(ValueError):
    """Only numeric cooldown metadata escapes the credentialed transport."""
    def __init__(self,headers):
        from datetime import datetime, timezone
        from email.utils import parsedate_to_datetime
        import math
        seconds=21600
        for key in ('Retry-After','X-Ratelimit-Retry','X-Ratelimit-Reset'):
            raw=headers.get(key,'').strip()
            if raw.isascii() and raw.isdigit():
                seconds=max(seconds,int(raw) if len(raw)<12 else 10**12)
            elif key=='Retry-After' and raw:
                try:seconds=max(seconds,math.ceil((parsedate_to_datetime(raw)-datetime.now(timezone.utc)).total_seconds()))
                except (TypeError,ValueError,OverflowError):pass
        self.retry_seconds=seconds
        super().__init__('wb: HTTP 429. Превышен лимит запросов.')


def redact(text):
    text = re.sub(r'(?i)(authorization|bearer|token|api_key|password|cookie|session|secret)\s*[:= ]\s*[^\s,;]+', r'\1=[REDACTED]', str(text))
    return re.sub(r'\b[A-HJ-NPR-Z0-9]{17}\b', '[VIN скрыт]', text, flags=re.I)


class Blob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(raw: bytes, encrypt=True) -> bytes:
    if os.name != 'nt':
        raise ValueError('Хранение токена поддерживается в Windows через DPAPI')
    buf = ctypes.create_string_buffer(raw)
    src = Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    dst = Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if encrypt else ctypes.windll.crypt32.CryptUnprotectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(Blob)]
    fn.restype = ctypes.c_int
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise ValueError('Ошибка Windows DPAPI')
    try:
        return ctypes.string_at(dst.data, dst.size)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(dst.data)


def encrypt_secret(value):
    if os.name != 'nt':
        return 'fernet:' + container_cipher().encrypt(value.encode()).decode()
    return base64.b64encode(dpapi(value.encode())).decode()


def decrypt_secret(value):
    if os.name != 'nt':
        if not value.startswith('fernet:'):
            raise ValueError('Токен DPAPI необходимо подключить заново на Windows')
        return container_cipher().decrypt(value[7:].encode()).decode()
    return dpapi(base64.b64decode(value), False).decode()


def container_cipher():
    from pathlib import Path
    from cryptography.fernet import Fernet
    # Linux/Docker requires a separately mounted key; no plaintext fallback.
    path = os.environ.get('WB_SECRET_KEY_FILE')
    if not path or not Path(path).is_file():
        raise ValueError('Для контейнера нужен отдельный смонтированный ключ шифрования')
    return Fernet(Path(path).read_bytes().strip())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class EgressGuard:
    # Exact operation-to-method-to-URL binding; POST is not necessarily a write.
    ENDPOINTS = {
        ('ollama', 'health'): ('GET', 'http://127.0.0.1:11434/api/tags'),
        ('ollama', 'chat'): ('POST', 'http://127.0.0.1:11434/api/chat'),
        ('ollama', 'complaint_chat'): ('POST', 'http://127.0.0.1:11434/api/chat'),
        ('uniqom', 'searchall'): ('GET', 'https://uniqom.ru/api/v2.1/searchall.json'),
        ('uniqom', 'goodoems'): ('GET', 'https://uniqom.ru/api/v2.1/goodoems.json'),
        ('wb', 'dimension_measurements'): ('GET', 'https://seller-analytics-api.wildberries.ru/api/analytics/v1/warehouse-measurements'),
        ('wb', 'dimension_penalties'): ('GET', 'https://seller-analytics-api.wildberries.ru/api/analytics/v1/measurement-penalties'),
        ('wb', 'fbs_supply'): ('GET', 'https://marketplace-api.wildberries.ru/api/v3/supplies/{supply_id}'),
        ('wb', 'fbs_members'): ('GET', 'https://marketplace-api.wildberries.ru/api/marketplace/v3/supplies/{supply_id}/order-ids'),
        ('wb', 'fbs_offices'): ('GET', 'https://marketplace-api.wildberries.ru/api/v3/offices'),
        ('wb', 'fbs_new'): ('GET', 'https://marketplace-api.wildberries.ru/api/v3/orders/new'),
        ('wb', 'fbs_orders'): ('GET', 'https://marketplace-api.wildberries.ru/api/v3/orders'),
        ('wb', 'fbs_status'): ('POST', 'https://marketplace-api.wildberries.ru/api/v3/orders/status'),
        ('wb', 'fbs_reshipment'): ('GET', 'https://marketplace-api.wildberries.ru/api/v3/supplies/orders/reshipment'),
        ('wb', 'reviews'): ('GET', 'https://feedbacks-api.wildberries.ru/api/v1/feedbacks'),
        ('wb', 'ping'): ('GET', 'https://feedbacks-api.wildberries.ru/ping'),
        ('wb', 'review'): ('GET', 'https://feedbacks-api.wildberries.ru/api/v1/feedback'),
        ('wb', 'questions'): ('GET', 'https://feedbacks-api.wildberries.ru/api/v1/questions'),
        ('wb', 'question'): ('GET', 'https://feedbacks-api.wildberries.ru/api/v1/question'),
        ('wb', 'products'): ('POST', 'https://content-api.wildberries.ru/content/v2/get/cards/list'),
        ('wb', 'publish'): ('POST', 'https://feedbacks-api.wildberries.ru/api/v1/feedbacks/answer'),
        ('wb', 'question_publish'): ('PATCH', 'https://feedbacks-api.wildberries.ru/api/v1/questions'),
        ('ozon', 'reviews'): ('POST', 'https://api-seller.ozon.ru/v1/review/list'),
        ('ozon', 'products'): ('POST', 'https://api-seller.ozon.ru/v3/product/list'),
        ('ozon', 'product_info'): ('POST', 'https://api-seller.ozon.ru/v3/product/info/list'),
        ('ozon', 'product_attributes'): ('POST', 'https://api-seller.ozon.ru/v4/product/info/attributes'),
        ('ozon', 'category_attributes'): ('POST', 'https://api-seller.ozon.ru/v1/description-category/attribute'),
        ('ozon', 'review'): ('POST', 'https://api-seller.ozon.ru/v1/review/info'),
        ('ozon', 'review_comments'): ('POST', 'https://api-seller.ozon.ru/v1/review/comment/list'),
        ('ozon', 'publish'): ('POST', 'https://api-seller.ozon.ru/v1/review/comment/create'),
        ('ozon', 'questions'): ('POST', 'https://api-seller.ozon.ru/v1/question/list'),
        ('ozon', 'question_info'): ('POST', 'https://api-seller.ozon.ru/v1/question/info'),
        ('ozon', 'question_publish'): ('POST', 'https://api-seller.ozon.ru/v1/question/answer/create'),
        ('yandex', 'products'): ('POST', 'https://api.partner.market.yandex.ru/v2/businesses/{business_id}/offer-mappings'),
        ('yandex', 'product_cards'): ('POST', 'https://api.partner.market.yandex.ru/v2/businesses/{business_id}/offer-cards'),
        ('yandex', 'category_parameters'): ('POST', 'https://api.partner.market.yandex.ru/v2/category/{category_id}/parameters'),
        ('yandex', 'reviews'): ('POST', 'https://api.partner.market.yandex.ru/v2/businesses/{business_id}/goods-feedback'),
        ('yandex', 'review_comments'): ('POST', 'https://api.partner.market.yandex.ru/v2/businesses/{business_id}/goods-feedback/comments'),
        ('yandex', 'publish'): ('POST', 'https://api.partner.market.yandex.ru/v2/businesses/{business_id}/goods-feedback/comments/update'),
        ('yandex', 'questions'): ('POST', 'https://api.partner.market.yandex.ru/v1/businesses/{business_id}/goods-questions'),
        ('yandex', 'question_publish'): ('POST', 'https://api.partner.market.yandex.ru/v1/businesses/{business_id}/goods-questions/update'),
        ('telegram', 'send'): ('POST', 'https://api.telegram.org/bot{token}/sendMessage'),
        ('web', 'search'): ('GET', 'https://html.duckduckgo.com/html/'),
        ('web', 'bing_rss'): ('GET', 'https://www.bing.com/search'),
        ('web', 'brave_search'): ('GET', 'https://search.brave.com/search'),
        ('tavily', 'search'): ('POST', 'https://api.tavily.com/search'),
    }
    if os.environ.get('WB_CONTAINER') == '1':
        ENDPOINTS[('ollama','health')] = ('GET','http://ollama:11434/api/tags')
        ENDPOINTS[('ollama','chat')] = ('POST','http://ollama:11434/api/chat')
        ENDPOINTS[('ollama','complaint_chat')] = ('POST','http://ollama-complaints:11434/api/chat')

    def __init__(self, transport=None):
        self.transport = transport

    def validate(self, provider, operation, url=None, *, body=None, token=None, headers=None, params=None):
        endpoint = self.ENDPOINTS.get((provider, operation))
        if not endpoint:
            raise ValueError('Соединение заблокировано: неизвестный провайдер или операция')
        if url is not None:
            allowed = re.escape(endpoint[1]).replace(r'\{business_id\}', r'[0-9]+').replace(r'\{category_id\}', r'[0-9]+').replace(r'\{token\}', r'[^/]+')
            allowed = allowed.replace(r'\{supply_id\}', r'WB-[A-Za-z0-9][A-Za-z0-9_-]{0,95}')
            if not re.fullmatch(allowed, url):
                raise ValueError('Соединение заблокировано: адрес не разрешён')
        if operation in ('publish', 'question_publish'):
            from .config import REAL_PUBLISH
            with Session() as db:
                from . import live_canary
                if live_canary.enabled():
                    # Only the exact committed one-shot canary may pass; this
                    # never authorizes other operations or changes global mode.
                    live_canary.authorize_egress(db,provider,operation,body,token=token,headers=headers,params=params)
                elif (not REAL_PUBLISH or setting(db, 'safe_mode', False) or setting(db, 'test_mode', True)
                      or self._preparation_fence(db, provider, operation, body)):
                    raise ValueError('WB WRITE заблокирован режимом безопасности')
        return endpoint

    @staticmethod
    def _preparation_fence(db, provider, operation, body):
        from .pending_canary import publication_fenced
        if publication_fenced(db, provider, operation, body):
            return True
        from .pending_canary import RETIREMENT
        if setting(db, RETIREMENT) is not None:
            from .canary_retirement import scheduled_write
            return not scheduled_write(db, provider, body)
        return False

    async def request(self, provider, operation, *, token=None, params=None, body=None, headers=None, url=None, return_text=False, timeout_seconds=None):
        from .ozon_one_shot_proof import local_egress_check
        local_egress_check(provider,operation,body=body,token=token,headers=headers,params=params,url=url,return_text=return_text)
        start = time.monotonic()
        status, host = 'BLOCKED', 'blocked'
        if provider == 'uniqom':
            from .uniqom_api import safe_code
            field = 'term' if operation == 'searchall' else 'good_id'
            if (operation not in ('searchall', 'goodoems') or token or body is not None or headers or url
                    or return_text or not isinstance(params, dict) or set(params) != {field, 'api_key'}
                    or not isinstance(params.get('api_key'), str) or not params['api_key']
                    or (field == 'term' and not safe_code(params.get(field)))
                    or (field == 'good_id' and (type(params.get(field)) is not int or params[field] <= 0))):
                raise ValueError('Uniqom допускает только документированные GET-запросы по OEM или ID детали.')
        writing = operation in ('publish', 'question_publish')
        try:
            method, template = self.validate(provider, operation, body=body, token=token, headers=headers, params=params)
            url = url or template
            if '{' not in template and url != template:
                raise ValueError('Соединение заблокировано: адрес не разрешён')
            if operation in ('fbs_supply','fbs_members'):
                self.validate(provider, operation, url=url)
            if provider == 'yandex':
                self.validate(provider, operation, url=url)
            if provider == 'telegram' and not re.fullmatch(r'https://api\.telegram\.org/bot[^/]+/sendMessage', url):
                raise ValueError('Соединение заблокировано: неверный адрес Telegram')
            host = urlsplit(url).hostname
            # Ignore environment proxies; never follow redirects with a secret.
            timeout = (min(600, timeout_seconds or 120) if provider == 'ollama' else
                       httpx.Timeout(min(6, timeout_seconds or 6), connect=4) if provider == 'uniqom' else
                       httpx.Timeout(60, connect=10, write=30, pool=10))
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False, transport=self.transport) as client:
                attempts = 1 if provider in ('ollama', 'uniqom') or operation in ('publish', 'question_publish', 'fbs_orders', 'fbs_new', 'fbs_status', 'fbs_reshipment', 'fbs_supply', 'fbs_members', 'fbs_offices', 'dimension_measurements', 'dimension_penalties') else 3
                for attempt in range(attempts):
                    safe_headers = dict(headers or {})
                    if token:
                        safe_headers['Authorization'] = token
                    try:
                        if provider == 'uniqom':
                            async with client.stream(method, url, params=params, headers=safe_headers) as incoming:
                                raw = bytearray()
                                async for chunk in incoming.aiter_bytes():
                                    raw.extend(chunk)
                                    if len(raw) > 2 * 1024 * 1024:
                                        raise ValueError('Ответ Uniqom превышает допустимый размер.')
                                response = httpx.Response(incoming.status_code, headers={'Retry-After': incoming.headers.get('Retry-After', '')}, content=bytes(raw))
                        else:
                            response = await client.request(method, url, params=params, json=body, headers=safe_headers)
                    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout) as error:
                        if attempt + 1 >= attempts:
                            raise
                        await asyncio.sleep(min(8, 2 ** (attempt + 1)))
                        continue
                    status = str(response.status_code)
                    if response.status_code in (429, 500, 502, 503, 504) and attempt + 1 < attempts:
                        retry_after = response.headers.get('Retry-After', '')
                        await asyncio.sleep(min(60, max(1, int(retry_after))) if retry_after.isdigit() else min(8, 2 ** (attempt + 1)))
                        continue
                    break
                if not response.is_success:
                    advice = 'Сервис временно недоступен; повторите позже.' if response.status_code >= 500 else 'Превышен лимит запросов; повтор будет выполнен позже.' if response.status_code == 429 else 'Проверьте ключ и права доступа.' if response.status_code in (401, 403) else 'Проверьте параметры запроса.'
                    if writing:
                        # A timeout/gateway failure may arrive after the upstream
                        # committed the comment. Only explicit refusals permit retry.
                        refused = response.status_code in (400, 401, 403, 404, 405, 413, 415, 422, 429, 420)
                        delay = response.headers.get('Retry-After', '')
                        raise PublicationError(f'{provider}: HTTP {response.status_code}. {advice}',
                            outcome='rejected' if refused else 'uncertain',
                            retryable=response.status_code in (420, 429),
                            retry_after=int(delay) if delay.isdigit() else 60)
                    if provider=='wb' and operation in ('dimension_measurements','dimension_penalties') and response.status_code==429:
                        raise DimensionRateLimit(response.headers)
                    raise ValueError(f'{provider}: HTTP {response.status_code}. {advice}')
                if return_text:
                    return response.text
                try:
                    return response.json() if response.content else {}
                except ValueError:
                    if writing:
                        raise PublicationError('Ответ маркетплейса не распознан. Выполняется сверка отправки.') from None
                    raise ValueError('Ответ внешнего сервиса не распознан.') from None
        except asyncio.CancelledError:
            # A caller's deadline is not an egress-policy rejection. Preserve
            # cancellation and the ordinary uncertain-publication safeguards.
            status = 'CANCELLED'
            raise
        except httpx.HTTPError as error:
            status = 'NETWORK_ERROR'
            service = 'сервер Wildberries' if provider == 'wb' else 'внешний сервис'
            if writing:
                not_sent = isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
                raise PublicationError(f'Ошибка соединения с {service} ({type(error).__name__}).',
                    outcome='not_sent' if not_sent else 'uncertain', retryable=not_sent) from None
            raise ValueError(f'Не удалось установить соединение с {service} ({type(error).__name__}). Повторите позже.') from None
        except ValueError as error:
            if writing and status == 'BLOCKED' and not isinstance(error, PublicationError):
                raise PublicationError(str(error), outcome='not_sent') from None
            raise
        finally:
            with Session() as db:
                db.add(Audit(provider=provider if provider in ('wb', 'ozon', 'yandex', 'telegram', 'ollama', 'web', 'tavily', 'uniqom') else 'unknown', host=host, operation=operation if (provider, operation) in self.ENDPOINTS else 'blocked', status=status, duration_ms=int((time.monotonic() - start) * 1000)))
                db.commit()


guard = EgressGuard()

