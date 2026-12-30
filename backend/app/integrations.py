import asyncio
import html
import json
import re
import time
from datetime import datetime, timezone
from xml.etree import ElementTree
from urllib.parse import parse_qs, unquote, urlsplit
from sqlalchemy import select, func
from .config import MODEL
from .db import StoreListing, Account, Draft, Product, Review, StoreProfile, Session, now, setting, set_setting
from .safety import classify, mask_vin
from .verified_instructions import attach_verified_instructions
from .product_images import card_image_url
from .security import guard, decrypt_secret


class OllamaProvider:
    async def health_check(self):
        return await guard.request('ollama', 'health')

    async def list_models(self):
        return (await self.health_check()).get('models', [])

    async def complaint_choice(self, messages, choices):
        schema = {'type': 'object', 'properties': {'choice': {'type': 'integer', 'enum': choices}},
                  'required': ['choice'], 'additionalProperties': False}
        from .model_context import request_tokens
        if request_tokens(messages, schema, predict=20) > 4096:
            raise ValueError('Уточните и сократите подтверждённые обстоятельства.')
        result = await guard.request('ollama', 'complaint_chat', timeout_seconds=45, body={
            'model': 'qwen3:1.7b', 'messages': messages, 'format': schema, 'stream': False,
            'think': False, 'options': {'num_ctx': 4096, 'num_predict': 20, 'num_thread': 1, 'temperature': 0},
        })
        if result.get('done_reason') == 'length':
            raise ValueError('Модель не завершила выбор основания.')
        choice = json.loads(result['message']['content'])['choice']
        if type(choice) is not int or choice not in choices:
            raise ValueError('Модель вернула неизвестное основание.')
        return choice

    async def chat(self, messages, schema=None, *, task=None, timeout_seconds=None):
        from .model_router import ModelRouter
        messages = [dict(message) for message in messages]
        if messages and messages[-1].get('role') == 'user':
            # Qwen 3 understands this template command even when an older Ollama build
            # ignores the API-level `think: false` flag.
            messages[-1]['content'] = messages[-1].get('content', '') + '\n/no_think'
        phase = task or ('FAST' if schema else 'STANDARD')
        body = {**ModelRouter().choose(phase), 'messages': messages, 'stream': False, 'think': False}
        # Cyrillic policy lists need substantially more tokens than English text.
        # Never silently truncate the beginning (system instructions / conditions).
        from .model_context import request_tokens, MAX_CONTEXT, context_window
        needed = request_tokens(messages, schema, body['options']['num_predict'])
        if needed > MAX_CONTEXT:
            raise ValueError('Правила слишком длинные для контекста модели; сократите повторы или область применения')
        body['options']['num_ctx'] = context_window(needed, body['options']['num_ctx'])
        if schema:
            body['format'] = schema
        from .generation_budget import OWNER_RULE_CHECK_SECONDS
        request_options = {'timeout_seconds': timeout_seconds or OWNER_RULE_CHECK_SECONDS} if task == 'OWNER_RULES' or timeout_seconds else {}
        from .generation_budget import GenerationBudget
        budget = GenerationBudget(request_options['timeout_seconds']) if task == 'OWNER_RULES' else None
        from .model_request_metrics import log_request
        # The FAST route also handles other structured tasks. Identify the
        # reply-variant schema without changing model routing or its budget.
        properties = schema.get('properties') if isinstance(schema, dict) else None
        metric_phase = ('REPLY_CANDIDATE' if phase == 'FAST' and isinstance(properties, dict)
                        and set(properties) == {'variants'} else phase)
        while True:
            operation = lambda: guard.request('ollama', 'chat', body=body, **request_options)
            context = body['options']['num_ctx']
            http_timeout = min(600, request_options.get('timeout_seconds') or 120)
            from .ozon_candidate_provenance import note_model_request
            note_model_request(metric_phase, body)
            started = time.monotonic()
            try:
                result = await budget.run(operation) if budget else await operation()
            except asyncio.CancelledError:
                log_request(metric_phase, context, time.monotonic()-started, http_timeout, 'cancelled', estimated_tokens=needed)
                raise
            except TimeoutError:
                log_request(metric_phase, context, time.monotonic()-started, http_timeout, 'timeout', estimated_tokens=needed)
                raise
            except Exception:
                log_request(metric_phase, context, time.monotonic()-started, http_timeout, 'request_error', estimated_tokens=needed)
                raise
            elapsed = time.monotonic()-started
            # Non-streaming /api/chat must finish normally. A length-stopped
            # response can contain syntactically valid JSON while still being
            # incomplete; neither a draft nor a policy verdict is trustworthy.
            if (not isinstance(result, dict) or result.get('done') is not True
                    or result.get('done_reason') != 'stop'):
                log_request(metric_phase, context, elapsed, http_timeout,
                            'invalid_model_response', result, estimated_tokens=needed)
                raise ValueError('Некорректный ответ модели: генерация не завершена')
            complete = result.get('prompt_eval_count', 0) < context - 8
            log_request(metric_phase, context, elapsed, http_timeout,
                        'response' if complete else 'context_limit', result, estimated_tokens=needed)
            if complete:
                break
            if task != 'OWNER_RULES' or body['options']['num_ctx'] >= MAX_CONTEXT:
                raise ValueError('Контекст модели переполнен; сократите повторяющиеся правила или их область применения')
            # Discard the possibly truncated verdict. Resend the complete input
            # in a larger window under the same deadline, at most up to 16K.
            body = {**body, 'options': {**body['options'],
                'num_ctx': min(MAX_CONTEXT, body['options']['num_ctx'] * 2)}}
        content = result['message']['content']
        # Some installed Qwen templates include reasoning in content despite think=false.
        if '</think>' in content:
            content = content.rsplit('</think>', 1)[-1]
        elif '<think>' in content:
            raise ValueError('Локальная модель не завершила ответ. Повторите запрос.')
        from .ozon_candidate_provenance import note_model_response
        note_model_response(metric_phase, body, content.strip(), result.get('model'))
        from .ozon_one_shot_proof import note_checker_response
        note_checker_response(metric_phase, body, content.strip(), result.get('model'))
        return content.strip()

    async def structured(self, messages, schema, *, task=None, timeout_seconds=None):
        options = {'task': task} if task else {}
        if timeout_seconds is not None:
            options['timeout_seconds'] = timeout_seconds
        return json.loads(await self.chat(messages, schema, **options))

    async def reply_variants(self, messages, count=3, *, timeout_seconds=None):
        """Request several customer-facing variants in one model call."""
        request = [dict(message) for message in messages] + [{
            'role': 'user',
            'content': (
                f'Создай {count} разных безопасных вариантов ответа. Верни только JSON без Markdown: '
                '{"variants":["ответ 1","ответ 2","ответ 3"]}. '
                'Внутри variants должны быть только готовые ответы покупателю, без анализа, правил, пояснений и служебного текста.'
            ),
        }]
        if count == 1:
            request[-1]['content'] = ('Подготовь один краткий ответ покупателю до 450 символов. '
                'Верни только JSON {"variants":["готовый ответ"]}, без рассуждений. '
                'Отвечай по существу только по подтверждённым сведениям.')
            schema = {'type': 'object', 'properties': {'variants': {'type': 'array', 'items': {'type': 'string', 'maxLength': 450},
                       'minItems': 1, 'maxItems': 1}}, 'required': ['variants'], 'additionalProperties': False}
            options = {'timeout_seconds': timeout_seconds} if timeout_seconds else {}
            raw = await self.chat(request, schema=schema, **options)
        else:
            options = {'timeout_seconds': timeout_seconds} if timeout_seconds else {}
            raw = await self.chat(request, **options)
        try:
            match = re.search(r'\{.*\}', raw, re.S)
            payload = json.loads(match.group(0) if match else raw)
            if not isinstance(payload, dict) or not isinstance(payload.get('variants'), list):
                raise ValueError('invalid variants')
            variants = payload['variants']
            if not variants or any(not isinstance(value, str) or not value.strip() for value in variants):
                raise ValueError('invalid variant text')
            return [value.strip() for value in variants[:count]]
        except (ValueError, TypeError, json.JSONDecodeError):
            if not raw.strip() or raw.lstrip().startswith(('{', '[', '```')):
                raise ValueError('Некорректный ответ модели; подготовка будет повторена') from None
            # Older local templates may return plain customer text despite the
            # requested JSON format. It still goes through the quality gate.
            return [raw]


ollama = OllamaProvider()


class WebResearchProvider:
    @staticmethod
    def clean(value):
        return html.unescape(re.sub(r'<[^>]+>', ' ', value)).replace('\xa0', ' ').strip()

    async def search_instructions(self, product, db=None, topic='инструкция применения'):
        article = str(getattr(product, 'part_number', '') or '').strip()
        identity = article if article else product.name
        query = f'"{product.brand}" "{identity}" {topic}'
        owned = db is None
        if owned:
            db = Session()
        try:
            provider = setting(db, 'search_provider', 'duckduckgo')
            key_row = db.get(Account, 'search:tavily')
            if provider == 'tavily' and key_row:
                response = await guard.request('tavily', 'search', token='Bearer ' + decrypt_secret(key_row.encrypted_token), body={
                    'query': query, 'search_depth': 'advanced', 'max_results': 5, 'include_answer': False,
                })
                return self._normalized_results(product, [
                    {'title': item.get('title', ''), 'snippet': item.get('content', ''), 'url': item.get('url', '')}
                    for item in response.get('results', [])
                ])
        finally:
            if owned:
                db.close()
        try:
            page = await guard.request('web', 'search', params={'q': query, 'kl': 'ru-ru'}, return_text=True)
            lowered = page.lower()
            if 'please complete the following challenge' in lowered or 'bots use duckduckgo too' in lowered:
                raise ValueError('Поисковый сервис запросил проверку браузера')
            links = re.findall(r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page, re.I | re.S)
            snippets = re.findall(r'<(?:a|div)[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>', page, re.I | re.S)
        except ValueError:
            links, snippets = [], []
        wanted = {x.lower() for x in re.findall(r'[а-яёa-z0-9]{4,}', product.name + ' ' + product.brand, re.I)}
        raw = []
        for index, (href, title) in enumerate(links[:10]):
            parsed = urlsplit(html.unescape(href))
            if parsed.netloc.endswith('duckduckgo.com'):
                href = unquote(parse_qs(parsed.query).get('uddg', [''])[0])
            snippet = self.clean(snippets[index]) if index < len(snippets) else ''
            title = self.clean(title)
            raw.append({'title': title, 'snippet': snippet, 'url': href})
        results = self._normalized_results(product, raw)
        if results:
            return results
        try:
            brave = await guard.request('web', 'brave_search', params={'q': query}, return_text=True)
            blocks = re.split(r'<div class="snippet [^"]*" data-pos="\d+" data-type="web"', brave, flags=re.I)
            brave_items = []
            for block in blocks[1:11]:
                link = re.search(r'<a href="(https?://[^"<>]+)"', block, re.I)
                title = re.search(r'<div class="[^"]*search-snippet-title[^"]*"[^>]*title="([^"]+)"', block, re.I)
                snippet = re.search(r'<div class="content [^"]*"[^>]*>(.*?)</div>', block, re.I | re.S)
                if link and title:
                    brave_items.append({'url': html.unescape(link.group(1)), 'title': html.unescape(title.group(1)), 'snippet': self.clean(snippet.group(1)) if snippet else ''})
            results = self._normalized_results(product, brave_items)
            if results:
                return results
        except ValueError:
            pass
        rss = await guard.request('web', 'bing_rss', params={'format': 'rss', 'q': query}, return_text=True)
        try:
            root = ElementTree.fromstring(rss)
        except ElementTree.ParseError:
            raise ValueError('Поиск товаров сейчас недоступен; повторите позже') from None
        entries = [{'title': node.findtext('title', ''), 'snippet': node.findtext('description', ''), 'url': node.findtext('link', '')}
                   for node in root.findall('./channel/item')]
        return self._normalized_results(product, entries)

    def _normalized_results(self, product, items):
        wanted = {x.lower() for x in re.findall(r'[а-яёa-z0-9]{4,}', product.name + ' ' + product.brand, re.I)}
        article = re.sub(r'[^a-z0-9]', '', str(getattr(product, 'part_number', '') or '').lower())
        article_pattern = r'(?<![a-z0-9])' + r'[\s._/-]*'.join(re.escape(c) for c in article) + r'(?![a-z0-9])' if len(article) >= 3 else ''
        brand = re.sub(r'[^а-яёa-z0-9]', '', str(product.brand or '').lower())
        results = []
        for item in items:
            source = urlsplit(item.get('url', ''))
            if source.scheme not in ('http', 'https') or not source.netloc:
                continue
            title, snippet = self.clean(item.get('title', '')), self.clean(item.get('snippet', ''))
            found = {x.lower() for x in re.findall(r'[а-яёa-z0-9]{4,}', title + ' ' + snippet, re.I)}
            score = len(wanted & found)
            evidence = title + ' ' + snippet + ' ' + unquote(item['url'])
            exact = bool(article_pattern and brand and re.search(article_pattern, evidence, re.I)
                         and brand in re.sub(r'[^а-яёa-z0-9]', '', evidence.lower()))
            if exact or (not article_pattern and score >= min(3, max(1, len(wanted)))):
                results.append({'title': title[:300], 'snippet': snippet[:1200], 'url': item['url'], 'host': source.netloc.lower(), 'match_score': score})
        return results[:5]


web_research = WebResearchProvider()


def wb_token(db, account_id=None):
    account_id = account_id or setting(db, 'active_store', 'owner')
    if account_id.startswith('penalty:wildberries:'):
        raise ValueError('Этот токен предназначен только для контроля штрафов')
    row = db.get(Account, account_id)
    if not row:
        raise ValueError('Сначала сохраните WB API Token в настройках')
    return decrypt_secret(row.encrypted_token)


async def wb_question_pages(token, answered, cancelled=None, page_size=5000, window_size=10000, start=None, with_checkpoint=False):
    """Read all questions without exceeding WB's take + skip <= 10000 limit."""
    date_to = (start or {}).get('date_to')
    start_skip = int((start or {}).get('skip', 0))
    seen = set()
    while True:
        last_item = None
        for skip in range(start_skip, window_size, page_size):
            if cancelled and cancelled():
                raise asyncio.CancelledError()
            params = {'isAnswered': str(answered).lower(), 'take': page_size,
                      'skip': skip, 'order': 'dateDesc'}
            if date_to is not None:
                params['dateTo'] = date_to
            result = await guard.request('wb', 'questions', token=token, params=params)
            if result.get('error'):
                raise ValueError('WB сообщил об ошибке получения вопросов')
            items = result.get('data', {}).get('questions', [])
            fresh = [item for item in items if item.get('id') not in seen]
            seen.update(item.get('id') for item in fresh)
            next_cursor = {'date_to': date_to, 'skip': skip + page_size}
            if len(items) >= page_size and next_cursor['skip'] >= window_size and items[-1].get('createdDate'):
                timestamp = datetime.fromisoformat(str(items[-1]['createdDate']).replace('Z', '+00:00'))
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                next_cursor = {'date_to': int(timestamp.timestamp()), 'skip': 0}
            if fresh:
                yield (fresh, next_cursor) if with_checkpoint else fresh
            if len(items) < page_size:
                return
            last_item = items[-1]
        if not last_item or not last_item.get('createdDate'):
            raise ValueError('WB не указал дату для продолжения списка вопросов')
        timestamp = datetime.fromisoformat(str(last_item['createdDate']).replace('Z', '+00:00'))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        next_date_to = int(timestamp.timestamp())
        if date_to is not None and next_date_to >= date_to:
            raise ValueError('WB вернул повторный временной курсор списка вопросов')
        date_to = next_date_to
        start_skip = 0


class WildberriesProvider:
    async def sync_products(self, db, account_id=None, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None):
        token = wb_token(db, account_id)
        cursor, total = (resume or {}).get('cursor') or {'limit': 100}, int((resume or {}).get('processed', 0))
        seen = set()
        for _ in range(1000):
            if cancelled and cancelled():
                raise asyncio.CancelledError()
            result = await guard.request('wb', 'products', token=token, body={'settings': {'sort': {'ascending': True}, 'filter': {'withPhoto': -1}, 'cursor': cursor}})
            for item in result.get('cards', []):
                pid = str(item['nmID'])
                db.merge(StoreListing(store_id=account_id or 'owner',product_id=pid,seen_at=now()))
                product = db.get(Product, pid) or Product(id=pid)
                product.name, product.brand, product.category = item.get('title', ''), item.get('brand', ''), item.get('subjectName', '')
                product.image_url = card_image_url(item)
                facts = [f for f in (product.facts or []) if not str(f.get('source', '')).startswith('Карточка WB')]
                description = str(item.get('description') or '').strip()
                if description:
                    facts.append({'text': description[:8000], 'source': 'Карточка WB: описание', 'verified_at': item.get('updatedAt') or now(), 'verification_status': 'VERIFIED'})
                characteristics = []
                for characteristic in item.get('characteristics') or []:
                    name, value = str(characteristic.get('name') or '').strip(), characteristic.get('value')
                    if isinstance(value, list):
                        value = ', '.join(str(x) for x in value)
                    if name and value not in (None, '', []):
                        characteristics.append(f'{name}: {value}')
                if characteristics:
                    facts.append({'text': '\n'.join(characteristics)[:8000], 'source': 'Карточка WB: характеристики', 'verified_at': item.get('updatedAt') or now(), 'verification_status': 'VERIFIED'})
                product.facts = facts
                attach_verified_instructions(db, product)
                # vendorCode is seller SKU, not verified manufacturer part number.
                db.add(product)
                total += 1
                if total % 100 == 0 and between_pages:
                    db.commit()
                    await between_pages()
            db.commit()
            if progress:
                progress(min(95, total // 150 + 5))
            next_cursor = result.get('cursor', {})
            if next_cursor.get('total', 0) < 100:
                return total
            key = (next_cursor.get('updatedAt'), next_cursor.get('nmID'))
            if key in seen:
                raise ValueError('WB вернул повторный курсор; синхронизация остановлена')
            seen.add(key)
            cursor = {'limit': 100, 'updatedAt': key[0], 'nmID': key[1]}
            if checkpoint: checkpoint({'cursor': cursor, 'processed': total})
            await asyncio.sleep(0.65)
        raise ValueError('Достигнут лимит страниц синхронизации')

    async def sync_reviews(self, db, account_id=None, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None):
        from .complaint_observations import observe_report
        from .review_sections import wb_review_context
        from .external_reply_edits import observe, published_baselines
        from .publication_reconciliation import account_identity
        from types import SimpleNamespace
        account_id = account_id or setting(db, 'active_store', 'owner')
        token, total = wb_token(db, account_id), int((resume or {}).get('processed', 0))
        store = db.get(StoreProfile, account_id)
        identity = account_identity(db, store) if store and store.provider == 'wb' else None
        for answered in (False, True):
            if (resume or {}).get('answered') is True and not answered:
                continue
            start_skip = int((resume or {}).get('skip', 0)) if (resume or {}).get('answered') == answered else 0
            for skip in range(start_skip, 200000, 5000):
                if cancelled and cancelled():
                    raise asyncio.CancelledError()
                result = await guard.request('wb', 'reviews', token=token, params={'isAnswered': str(answered).lower(), 'take': 5000, 'skip': skip, 'order': 'dateDesc'})
                if result.get('error'):
                    raise ValueError('WB сообщил об ошибке получения отзывов')
                items = result.get('data', {}).get('feedbacks', [])
                page_items = {str(item['id']): item for item in items}
                baselines = published_baselines(db, account_id, page_items) if answered and identity else {}

                async def linked_feedback(external_id):
                    if external_id not in page_items:
                        page_items[external_id] = await self.linked_feedback(token, external_id)
                    return page_items[external_id]

                for item in items:
                    details = item.get('productDetails', {})
                    pid = str(details['nmId'])
                    product = db.get(Product, pid)
                    if not product:
                        product = Product(id=pid, name=details.get('productName', ''), brand=details.get('brandName', ''), category='')
                        db.add(product)
                        db.flush()
                    rid = str(item['id'])
                    row = db.scalar(select(Review).where(Review.wb_account_id == account_id, Review.wb_review_id == rid))
                    existing = row is not None
                    if not row:
                        row = Review(id=account_id + ':' + rid, wb_account_id=account_id, wb_review_id=rid, product_id=pid, status='unanswered')
                    text, sections = await wb_review_context(item, linked_feedback, allow_incomplete=True)
                    incoming = mask_vin((item.get('answer') or {}).get('text', ''))
                    # An empty or stale unanswered list must not reopen an already
                    # answered review and make it eligible for another publication.
                    if existing and row.is_answered and (not answered or not incoming.strip()):
                        incoming = row.existing_answer or incoming
                    elif existing and answered and rid in baselines:
                        context = SimpleNamespace(text=text, sections=sections, rating=item['productValuation'],
                            marketplace='wb', risk=row.risk, manual=row.manual, safety_critical=row.safety_critical)
                        incoming = await observe(db, row, product, context, item, baselines[rid], identity,
                            lambda external_id: self.linked_feedback(token, external_id))
                    row.text, row.rating, row.sections = text, item['productValuation'], sections
                    row.created_at = item.get('createdDate', '')
                    row.is_answered = bool(item.get('answer') or incoming or (existing and row.is_answered))
                    row.existing_answer = incoming
                    for key, value in classify(text, product.category).items():
                        setattr(row, key, value)
                    if row.is_answered:
                        row.status = 'published'
                    elif row.manual:
                        row.status = 'manual_review'
                    db.add(row)
                    observe_report(db, row, account_id, item.get('id'), item.get('supplierFeedbackValuation'))
                    total += 1
                    if total % 100 == 0 and between_pages:
                        db.commit()
                        await between_pages()
                db.commit()
                if checkpoint: checkpoint({'answered': answered if len(items) >= 5000 else True, 'skip': skip + 5000 if len(items) >= 5000 else 0, 'processed': total})
                if progress:
                    progress(min(95, 5 + total // 2500))
                if len(items) < 5000:
                    break
                await asyncio.sleep(0.4)
        return total

    @staticmethod
    async def linked_feedback(token, external_id):
        response = await guard.request('wb', 'review', token=token, params={'id': external_id})
        data = response.get('data') or {}
        if response.get('error') or str(data.get('id')) != external_id:
            raise ValueError('Wildberries не вернул связанный текст отзыва')
        return data

    async def sync_questions(self, db, account_id=None, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None):
        account_id = account_id or setting(db, 'active_store', 'owner')
        token, total = wb_token(db, account_id), int((resume or {}).get('processed', 0))
        for answered in (False, True):
            if (resume or {}).get('answered') is True and not answered:
                continue
            start = (resume or {}).get('cursor') if (resume or {}).get('answered') == answered else None
            async for items, next_cursor in wb_question_pages(token, answered, cancelled, start=start, with_checkpoint=True):
                for item in items:
                    details = item.get('productDetails') or {}
                    pid = str(details.get('nmId') or item.get('nmId') or '')
                    if not pid:
                        continue
                    product = db.get(Product, pid)
                    if not product:
                        product = Product(id=pid, name=details.get('productName', ''), brand=details.get('brandName', ''), category='')
                        db.add(product)
                        db.flush()
                    external_id = str(item.get('id') or '')
                    if not external_id:
                        continue
                    stored_id = 'question:' + external_id
                    row = db.scalar(select(Review).where(Review.wb_account_id == account_id, Review.wb_review_id == stored_id))
                    if not row:
                        row = Review(id=account_id + ':' + stored_id, wb_account_id=account_id, wb_review_id=stored_id, product_id=pid, rating=0, text='', status='unanswered', marketplace='wb_question')
                    answer = item.get('answer') or {}
                    # Preserve the buyer's VIN for the authenticated questions view.
                    row.text = str(item.get('text') or '').strip()
                    row.created_at = str(item.get('createdDate') or now())
                    row.is_answered = bool(answer and answer.get('text'))
                    row.existing_answer = mask_vin(str(answer.get('text') or ''))
                    row.status = 'published' if row.is_answered else ('draft_ready' if db.scalar(select(Draft).where(Draft.review_id == row.id)) else 'unanswered')
                    row.marketplace = 'wb_question'
                    db.add(row)
                    total += 1
                    if total % 100 == 0 and between_pages:
                        db.commit()
                        await between_pages()
                db.commit()
                if checkpoint: checkpoint({'answered': answered, 'cursor': next_cursor, 'processed': total})
                if progress:
                    progress(min(95, 5 + total // 2500))
                await asyncio.sleep(0.4)
            if checkpoint: checkpoint({'answered': True, 'cursor': {'date_to': None, 'skip': 0}, 'processed': total})
        return total

    async def publish(self, db, review, text):
        from .publication_errors import PublicationError, before_send
        try:
            token = wb_token(db, review.wb_account_id)
        except ValueError as error:
            raise before_send(error) from None
        if review.marketplace == 'wb_question':
            question_id = review.wb_review_id.removeprefix('question:')
            current = await guard.request('wb', 'question', token=token, params={'id': question_id})
            if current.get('error') or str(current.get('data', {}).get('id')) != question_id:
                raise ValueError('WB не подтвердил существование выбранного вопроса')
            if (current.get('data', {}).get('answer') or {}).get('text'):
                raise ValueError('На вопрос уже есть ответ в WB')
            await guard.request('wb', 'question_publish', token=token, body={'id': question_id, 'text': text, 'state': 'wbRu'})
            return
        try:
            current = await guard.request('wb', 'review', token=token, params={'id': review.wb_review_id})
        except ValueError as error:
            raise before_send(error) from None
        from .live_canary import permit as canary_permit,validate_wb_response
        canary_scope=canary_permit.get() is not None
        if canary_scope and (not isinstance(current,dict) or not isinstance(current.get('data'),dict)):
            raise PublicationError('Проверка выбранного отзыва перед пробной отправкой не пройдена.',outcome='not_sent')
        if current.get('error') or current.get('data', {}).get('id') != review.wb_review_id:
            raise PublicationError('WB не подтвердил существование выбранного отзыва', outcome='not_sent')
        if current.get('data', {}).get('answer'):
            from .publication_reconciliation import wb_evidence
            return wb_evidence(current, review.wb_review_id, text)
        data = current['data']
        from .pending_canary import RETIREMENT
        if setting(db, RETIREMENT) is not None and ('answer' not in data or data['answer'] not in (None, {})):
            raise PublicationError('WB не подтвердил отсутствие ответа.', outcome='not_sent')
        if canary_scope:
            try:
                await validate_wb_response(review,current,lambda rid:self.linked_feedback(token,rid))
            except ValueError:
                raise PublicationError('Проверка выбранного отзыва перед пробной отправкой не пройдена.',outcome='not_sent') from None
        elif any(key in data for key in ('text', 'pros', 'cons', 'parentFeedbackId', 'childFeedbackId')):
            from .review_context import buyer_message
            from .review_sections import wb_review_context
            try:
                message, sections = await wb_review_context(data, lambda rid: self.linked_feedback(token, rid))
            except ValueError as error:
                raise before_send(error) from None
            rating = data.get('productValuation', review.rating)
            if ' '.join(message.split()) != ' '.join(buyer_message(review).split()) or rating != review.rating:
                review.text, review.sections, review.rating = message, sections, rating
                product = db.get(Product, review.product_id)
                for key, value in classify(message, product.category if product else '').items():
                    setattr(review, key, value)
                raise PublicationError('Wildberries обновил отзыв. Нужна проверка полного текста.',
                                       outcome='not_sent', retryable=True)
        result = await guard.request('wb', 'publish', token=token, body={'id': review.wb_review_id, 'text': text})
        if not isinstance(result, dict) or result.get('error'):
            raise PublicationError('WB не подтвердил результат отправки. Выполняется сверка.')
        return {'state': 'accepted'}


wb = WildberriesProvider()


def store_credentials(db, store_id):
    store = db.get(StoreProfile, store_id)
    account = db.get(Account, store_id)
    if not store or not account:
        raise ValueError('Сначала подключите API выбранного магазина')
    return store, decrypt_secret(account.encrypted_token)


def upsert_market_review(db, store, external_id, product_external_id, product_name, brand, rating, text, created_at, answered=False, answer='', *, sections=None, provenance_absent=False):
    product_id = f'{store.provider}:{store.id}:{product_external_id}'
    if store.provider == 'ozon' and not db.get(Product, product_id):
        product_id = setting(db, f'ozon-product:{store.id}:{product_external_id}', product_id)
    product = db.get(Product, product_id) or Product(id=product_id, name=product_name or str(product_external_id), brand=brand or '', category='', marketplace=store.provider)
    db.add(product)
    db.flush()
    lookup = select(Review).where(Review.wb_account_id == store.id, Review.wb_review_id == str(external_id))
    row = db.scalar(lookup.with_for_update() if answer is None else lookup)
    new_receipt = row is None
    if not row:
        row = Review(id=f'{store.id}:{external_id}', wb_account_id=store.id, wb_review_id=str(external_id), product_id=product_id, status='unanswered', marketplace=store.provider)
    row.text, row.rating, row.created_at = mask_vin(text or ''), int(rating or 0), str(created_at or now())
    if sections is not None and sections:
        row.sections = sections
    if answer is None:
        # A list response can indicate that comments exist, but cannot replace
        # seller reply text previously confirmed by the comments endpoint.
        from .db import Publication
        from .publication_reconciliation import account_identity, key
        publication = db.scalar(select(Publication).where(Publication.review_id == row.id))
        confirmed = bool(publication and publication.status == 'published' and publication.confirmed_at)
        if confirmed and not row.existing_answer:
            attempt = setting(db, key(publication), {})
            if (attempt.get('review_id') == row.id and attempt.get('external_id') == row.wb_review_id
                    and attempt.get('action_id') == publication.action_id and attempt.get('identity') == account_identity(db, store)):
                row.existing_answer = mask_vin(attempt.get('text') or '')
        row.is_answered = bool(answered or row.existing_answer or confirmed)
    else:
        row.is_answered, row.existing_answer = bool(answered), mask_vin(answer)
    for key, value in classify(row.text, product.category).items():
        setattr(row, key, value)
    row.status = 'published' if row.is_answered else ('manual_review' if row.manual else ('draft_ready' if db.scalar(select(Draft).where(Draft.review_id == row.id)) else 'unanswered'))
    db.add(row)
    if new_receipt and store.provider == 'ozon':
        from .ozon_candidate_provenance import enroll
        enroll(db, row, explicit_provider_date=created_at, confirmed_absent=provenance_absent)
    return row


def upsert_market_question(db, store, external_id, product_external_id, product_name, text, created_at, answered=False):
    if not external_id:
        return None
    product_id = f'{store.provider}:{store.id}:{product_external_id or "unknown"}'
    if store.provider == 'ozon' and not db.get(Product, product_id):
        product_id = setting(db, f'ozon-product:{store.id}:{product_external_id}', product_id)
    product = db.get(Product, product_id) or Product(id=product_id, name=product_name or str(product_external_id or 'Товар'), brand='', category='', marketplace=store.provider)
    db.add(product)
    db.flush()
    stored_id = f'question:{external_id}'
    row = db.scalar(select(Review).where(Review.wb_account_id == store.id, Review.wb_review_id == stored_id))
    if not row:
        row = Review(id=f'{store.id}:{stored_id}', wb_account_id=store.id, wb_review_id=stored_id, product_id=product_id, rating=0, status='unanswered', marketplace=f'{store.provider}_question')
    # Preserve the buyer's VIN for the authenticated questions view.
    row.text = str(text or '').strip()
    row.created_at = str(created_at or now())
    row.is_answered = bool(answered)
    row.status = 'published' if answered else ('draft_ready' if db.scalar(select(Draft).where(Draft.review_id == row.id)) else 'unanswered')
    db.add(row)
    return row


class OzonProvider:
    async def sync_products(self, db, store_id, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None):
        from .ozon_content import sync_catalog
        store, token = store_credentials(db, store_id)
        return await sync_catalog(db, store, self.headers(store, token), progress, cancelled, resume, checkpoint, between_pages)

    def headers(self, store, token):
        client_id = str((store.config or {}).get('client_id', '')).strip()
        if not client_id:
            raise ValueError('Для Ozon укажите Client-Id')
        return {'Client-Id': client_id, 'Api-Key': token}

    async def test(self, db, store_id):
        store, token = store_credentials(db, store_id)
        await guard.request('ozon', 'reviews', headers=self.headers(store, token), body={'limit': 20, 'sort_dir': 'DESC'})
        return True

    async def sync_reviews(self, db, store_id, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None, *, allow_fresh_head=False):
        from .ozon_reviews import sync_reviews
        return await sync_reviews(self, db, store_id, progress, cancelled, resume, checkpoint, between_pages,
                                  allow_fresh_head=allow_fresh_head)

    async def publish(self, db, review, text):
        from .publication_errors import PublicationError, before_send
        try:
            store, token = store_credentials(db, review.wb_account_id)
        except ValueError as error:
            raise before_send(error) from None
        if review.marketplace == 'ozon_question':
            question_id = review.wb_review_id.removeprefix('question:')
            current = await guard.request('ozon', 'question_info', headers=self.headers(store, token), body={'question_id': question_id})
            question = current.get('question') or current.get('result', {}).get('question') or current.get('result') or {}
            if str(question.get('id') or question.get('question_id') or '') != question_id:
                raise ValueError('Ozon не подтвердил существование выбранного вопроса')
            if str(question.get('status') or '').upper() not in ('NEW', 'UNPROCESSED'):
                raise ValueError('Ozon не подтвердил, что вопрос ещё ждёт ответа')
            sku = str(question.get('sku') or '')
            if not sku.isdigit():
                raise ValueError('Ozon не вернул SKU вопроса; публикация остановлена')
            await guard.request('ozon', 'question_publish', headers=self.headers(store, token), body={'question_id': question_id, 'sku': int(sku), 'text': text})
            return
        from .publication_constraints import publication_restriction
        restriction = publication_restriction(review)
        if restriction:
            raise PublicationError(restriction, outcome='not_sent')
        result = await guard.request('ozon', 'publish', headers=self.headers(store, token), body={'review_id': review.wb_review_id, 'text': text})
        if not isinstance(result, dict) or not isinstance(result.get('comment_id'), str) or not result['comment_id'].strip():
            raise PublicationError('Ozon не подтвердил создание комментария. Выполняется сверка.')
        return {'state': 'accepted', 'comment_id': result['comment_id'].strip()}

    async def sync_questions(self, db, store_id, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None):
        store, token = store_credentials(db, store_id)
        total, last_id, seen = int((resume or {}).get('processed', 0)), str((resume or {}).get('last_id', '')), set()
        for _ in range(1000):
            if cancelled and cancelled(): raise asyncio.CancelledError()
            body = {'filter': {'status': 'ALL'}, 'limit': 100, 'last_id': last_id, 'sort_dir': 'DESC'}
            result = await guard.request('ozon', 'questions', headers=self.headers(store, token), body=body)
            items = result.get('questions') or (result.get('result') or {}).get('questions') or []
            for item in items:
                status = str(item.get('status') or '').upper()
                if upsert_market_question(db, store, item.get('id') or item.get('question_id'), item.get('sku'), item.get('product_name'), item.get('text'), item.get('published_at') or item.get('created_at'), status in ('PROCESSED', 'ANSWERED')):
                    total += 1
            db.commit()
            if between_pages: await between_pages()
            if progress: progress(min(95, 5 + total // 100))
            if len(items) < 100: break
            next_id = str(result.get('last_id') or (result.get('result') or {}).get('last_id') or '')
            if not next_id or next_id in seen: break
            seen.add(next_id)
            last_id = next_id
            if checkpoint: checkpoint({'last_id': last_id, 'processed': total})
        return total


class YandexProvider:
    def target(self, store, operation):
        business_id = str((store.config or {}).get('business_id', '')).strip()
        if not business_id.isdigit(): raise ValueError('Для Яндекс Маркета укажите числовой Business ID')
        if operation == 'products':
            return f'https://api.partner.market.yandex.ru/v2/businesses/{business_id}/offer-mappings'
        if operation in ('questions', 'question_publish'):
            suffix = '/update' if operation == 'question_publish' else ''
            return f'https://api.partner.market.yandex.ru/v1/businesses/{business_id}/goods-questions{suffix}'
        suffix = '/comments/update' if operation == 'publish' else '/comments' if operation == 'review_comments' else ''
        return f'https://api.partner.market.yandex.ru/v2/businesses/{business_id}/goods-feedback{suffix}'

    async def test(self, db, store_id):
        store, token = store_credentials(db, store_id)
        await guard.request('yandex', 'reviews', headers={'Api-Key': token}, url=self.target(store, 'reviews'), params={'limit': 1}, body={'reactionStatus':'ALL'})
        return True

    async def sync_products(self, db, store_id, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None, _offer_ids=None, _archived=False, _detail_warnings=None):
        from .yandex_content import card_characteristics
        store, token = store_credentials(db, store_id)
        category_cache = {}
        detail_warnings = _detail_warnings if _detail_warnings is not None else []
        total, page = int((resume or {}).get('processed', 0)), str((resume or {}).get('page', ''))
        _archived = _archived or (resume or {}).get('phase') == 'archived'

        async def resolve_missing(count):
            prefix = f'yandex:{store.id}:'
            missing = list(db.scalars(select(Product.id).where(
                Product.id.startswith(prefix),
                Product.name == func.substr(Product.id, len(prefix) + 1),
                Product.brand == '',
            ).order_by(Product.id)))
            if checkpoint: checkpoint({'page': '', 'processed': count, 'phase': 'missing'})
            for offset in range(0, len(missing), 100):
                if cancelled and cancelled(): raise asyncio.CancelledError()
                count += await self.sync_products(db, store_id, cancelled=cancelled,
                    _offer_ids=[pid[len(prefix):] for pid in missing[offset:offset + 100]],
                    _detail_warnings=detail_warnings, between_pages=between_pages)
                if checkpoint: checkpoint({'page': '', 'processed': count, 'phase': 'missing'})
                if between_pages: await between_pages()
                await asyncio.sleep(0)
            return count

        if (resume or {}).get('phase') == 'missing' and _offer_ids is None:
            return await resolve_missing(total)
        seen = {page} if page else set()
        for _ in range(1000):
            if cancelled and cancelled():
                raise asyncio.CancelledError()
            params = {} if _offer_ids is not None else {'limit': 100}
            if page and _offer_ids is None: params['pageToken'] = page
            try:
                options = {'body': {'offerIds': _offer_ids}} if _offer_ids is not None else ({'body': {'archived': True}} if _archived else {})
                result = await guard.request('yandex', 'products', headers={'Api-Key': token}, url=self.target(store, 'products'), params=params, **options)
            except ValueError as error:
                if 'HTTP 403' in str(error):
                    raise ValueError('Яндекс Маркет запретил загрузку каталога. Проверьте Business ID и доступ API-ключа «Просмотр товаров и карточек».') from None
                raise
            payload = result.get('result')
            if result.get('status') == 'ERROR' or not isinstance(payload, dict) or not isinstance(payload.get('offerMappings'), list):
                raise ValueError('Яндекс Маркет не вернул каталог товаров. Повторите синхронизацию позже.')
            if _offer_ids is not None and any(str((item.get('offer') or {}).get('offerId') or '') not in _offer_ids for item in payload['offerMappings']):
                raise ValueError('Яндекс Маркет вернул другой артикул при точном поиске товара')
            details = await card_characteristics(store, token, payload['offerMappings'], category_cache, cancelled, detail_warnings)
            set_setting(db, 'yandex-catalog-warning:' + store.id, ('Не удалось получить справочники дополнительных характеристик для категорий: ' + ', '.join(detail_warnings) + '. Основные карточки загружены; прежние проверенные характеристики сохранены.') if detail_warnings else '')
            for item in payload['offerMappings']:
                offer, mapping = item.get('offer') or {}, item.get('mapping') or {}
                sku = str(offer.get('offerId') or '').strip()
                if not sku:
                    raise ValueError('В каталоге Яндекс Маркета получен товар без SKU')
                pid = f'yandex:{store.id}:{sku}'
                product = db.get(Product, pid) or Product(id=pid, marketplace='yandex')
                product.name = str(offer.get('name') or mapping.get('marketSkuName') or sku)
                product.brand = str(offer.get('vendor') or product.brand or '')
                product.category = str(mapping.get('marketCategoryName') or product.category or '')
                product.part_number = str(offer.get('vendorCode') or product.part_number or '')
                pictures = [url for url in offer.get('pictures') or [] if isinstance(url, str) and url.startswith('https://')]
                product.image_url = pictures[0] if pictures else product.image_url or ''
                facts = [fact for fact in product.facts or [] if fact.get('imported_from') != 'yandex-catalog']
                if sku in details:
                    facts = [fact for fact in facts if fact.get('imported_from') != 'yandex-parameters'] + details[sku]
                description = html.unescape(str(offer.get('description') or '')).strip()
                features = []
                if product.part_number: features.append('Артикул производителя: ' + product.part_number)
                countries = offer.get('manufacturerCountries') or []
                if countries: features.append('Страна производства: ' + ', '.join(str(value) for value in countries))
                barcodes = offer.get('barcodes') or []
                if barcodes: features.append('Штрихкоды: ' + ', '.join(str(value) for value in barcodes))
                dimensions = offer.get('weightDimensions') or {}
                if dimensions.get('weight') is not None: features.append('Масса с упаковкой, кг: ' + str(dimensions['weight']))
                if all(dimensions.get(key) is not None for key in ('length', 'width', 'height')):
                    features.append('Габариты упаковки, см: ' + ' × '.join(str(dimensions[key]) for key in ('length', 'width', 'height')))
                for field, content in (('description', description), ('features', '\n'.join(features))):
                    if content:
                        facts.append({'text': content[:8000], 'source': 'Карточка товара', 'source_label': 'Карточка Яндекс Маркета',
                                      'kind': 'feature', 'verification_status': 'VERIFIED', 'source_type': 'marketplace',
                                      'imported_from': 'yandex-catalog', 'catalog_field': field, 'verified_at': now()})
                product.facts = facts
                attach_verified_instructions(db, product)
                db.add(product)
                total += 1
                if total % 20 == 0:
                    await asyncio.sleep(0)
            db.commit()
            if progress: progress(min(95, 5 + total // 100))
            page = str((payload.get('paging') or {}).get('nextPageToken') or '')
            if _offer_ids is not None: return total
            if not page:
                if _archived:
                    return await resolve_missing(total)
                if checkpoint: checkpoint({'page': '', 'processed': total, 'phase': 'archived'})
                return await self.sync_products(db, store_id, progress=progress, cancelled=cancelled,
                    resume={'processed': total, 'phase': 'archived'}, checkpoint=checkpoint,
                    between_pages=between_pages, _archived=True, _detail_warnings=detail_warnings)
            if page in seen:
                raise ValueError('Яндекс Маркет вернул повторную страницу каталога; прогресс сохранён')
            seen.add(page)
            if checkpoint: checkpoint({'page': page, 'processed': total, 'phase': 'archived' if _archived else 'active'})
            if between_pages: await between_pages()
            await asyncio.sleep(0.65)  # Keep below the catalog API's 100 requests/minute.
        raise ValueError('Каталог слишком большой для одного запуска; продолжите синхронизацию с сохранённого прогресса')

    async def sync_reviews(self, db, store_id, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None):
        store, token = store_credentials(db, store_id)
        total, page = int((resume or {}).get('processed', 0)), str((resume or {}).get('page', ''))
        for _ in range(1000):
            if cancelled and cancelled(): raise asyncio.CancelledError()
            params = {'limit': 50}
            if page: params['pageToken'] = page
            result = await guard.request('yandex', 'reviews', headers={'Api-Key': token}, url=self.target(store, 'reviews'), params=params, body={'reactionStatus':'ALL'})
            payload = result.get('result', {})
            items = payload.get('feedbacks') or []
            for item in items:
                description = item.get('description') or {}
                identifiers = item.get('identifiers') or {}
                content = '\n'.join(str(description.get(k) or '') for k in ('advantages','disadvantages','comment')).strip()
                statistics = item.get('statistics') or {}
                from .review_sections import review_sections
                upsert_market_review(db, store, item.get('feedbackId'), identifiers.get('offerId') or 'unknown', identifiers.get('offerId'), '', statistics.get('rating'), content, item.get('createdAt'), bool(statistics.get('commentsCount')), answer=None, sections=review_sections(description, 'yandex'))
                total += 1
            db.commit()
            if progress: progress(min(95, 5 + total // 50))
            page = str((payload.get('paging') or {}).get('nextPageToken') or '')
            if not page: break
            if checkpoint: checkpoint({'page': page, 'processed': total})
            # The page and its resume token are committed before another job
            # uses its own session. Keep question imports responsive while a
            # large review history is loading, without bypassing worker locks.
            if between_pages:
                await between_pages()
        return total

    async def publish(self, db, review, text):
        from .publication_errors import PublicationError, before_send
        try:
            store, token = store_credentials(db, review.wb_account_id)
        except ValueError as error:
            raise before_send(error) from None
        if review.marketplace == 'yandex_question':
            question_id = review.wb_review_id.removeprefix('question:')
            if not question_id.isdigit(): raise ValueError('Некорректный идентификатор вопроса Яндекс Маркета')
            current = await guard.request('yandex', 'questions', headers={'Api-Key': token}, url=self.target(store, 'questions'), params={'limit': 1}, body={'questionIds': [int(question_id)], 'needAnswer': True})
            questions = (current.get('result') or {}).get('questions') or []
            if not questions or str((questions[0].get('questionIdentifiers') or {}).get('id')) != question_id:
                raise ValueError('Яндекс Маркет не подтвердил существование вопроса')
            await guard.request('yandex', 'question_publish', headers={'Api-Key': token}, url=self.target(store, 'question_publish'), body={'operationType': 'CREATE', 'parentEntityId': {'id': int(question_id), 'type': 'QUESTION'}, 'text': text})
            return
        if not review.wb_review_id.isdigit() or not 1 <= len(text) <= 4096:
            raise PublicationError('Некорректный идентификатор отзыва или длина ответа Яндекс Маркета', outcome='not_sent')
        result = await guard.request('yandex', 'publish', headers={'Api-Key': token}, url=self.target(store, 'publish'), body={'feedbackId': int(review.wb_review_id), 'comment': {'text': text}})
        from .publication_reconciliation import yandex_comment_evidence
        if not isinstance(result, dict) or result.get('status') != 'OK':
            raise PublicationError('Яндекс Маркет не подтвердил результат отправки. Выполняется сверка.')
        evidence = yandex_comment_evidence(result.get('result') or {}, review.wb_review_id, text)
        return evidence or {'state': 'accepted'}

    async def sync_questions(self, db, store_id, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None):
        store, token = store_credentials(db, store_id)
        total = int((resume or {}).get('processed', 0))
        # The API exposes needAnswer as a filter, not a property of each question.
        # Read both views so answered status is never guessed from a missing field.
        for need_answer in (False, True):
            if (resume or {}).get('need_answer') is True and not need_answer:
                continue
            page, seen = (str((resume or {}).get('page', '')) if (resume or {}).get('need_answer') == need_answer else ''), set()
            for _ in range(1000):
                if cancelled and cancelled(): raise asyncio.CancelledError()
                params = {'limit': 50}
                if page: params['pageToken'] = page
                result = await guard.request('yandex', 'questions', headers={'Api-Key': token}, url=self.target(store, 'questions'), params=params, body={'needAnswer': need_answer, 'sort': 'CREATED_AT_DESC'})
                payload = result.get('result') or {}
                items = payload.get('questions') or []
                for item in items:
                    ids = item.get('questionIdentifiers') or {}
                    if upsert_market_question(db, store, ids.get('id'), ids.get('offerId'), ids.get('offerId'), item.get('text'), item.get('createdAt'), not need_answer):
                        total += 1 if not need_answer else 0
                db.commit()
                if between_pages: await between_pages()
                if progress: progress(min(95, 5 + total // 50))
                page = str((payload.get('paging') or {}).get('nextPageToken') or '')
                if not page or page in seen: break
                seen.add(page)
                if checkpoint: checkpoint({'need_answer': need_answer, 'page': page, 'processed': total})
            if checkpoint: checkpoint({'need_answer': True, 'page': '', 'processed': total})
        return total


ozon, yandex = OzonProvider(), YandexProvider()


def provider_for(store):
    return {'wb': wb, 'ozon': ozon, 'yandex': yandex}.get(store.provider)

