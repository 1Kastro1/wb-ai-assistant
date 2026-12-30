"""Read seller comments, never infer a seller reply from the comment count."""
import argparse
import asyncio
import json
import time
from sqlalchemy import select, or_
from .db import Session, Review, Draft, Publication, StoreProfile, User, setting, set_setting, now
from .security import guard
from .safety import mask_vin
from .review_sections import review_sections
from .queue_policy import QueueYield


def _count(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or value < 0:
        raise ValueError('Не удалось проверить число комментариев Ozon')
    return value


async def seller_reply(headers, review_id, cancelled=None, *, expected_text=None, comment_id=None,
                       strict_absence=False, expected_count=None, include_receipt=False):
    def receipt(comment):
        if not include_receipt:
            return {}
        ids = [comment[k] for k in ('id', 'comment_id') if k in comment]
        if not comment_id or not ids or any(value != comment_id for value in ids):
            raise ValueError('Ozon не подтвердил идентификатор отправленного комментария')
        return {'comment_id': ids[0]}

    offset, seen, pending, rejected, mismatch = 0, set(), None, None, False
    for _ in range(100):
        if cancelled and cancelled():
            raise asyncio.CancelledError()
        data = await guard.request('ozon', 'review_comments', headers=headers,
            body={'review_id':str(review_id), 'sort_dir':'DESC', 'limit':100, 'offset':offset})
        if strict_absence and (not isinstance(data, dict) or data.get('error')
                               or not isinstance(data.get('result', data), dict)):
            raise ValueError('Ozon не подтвердил список комментариев')
        payload = data.get('result', data)
        comments = payload.get('comments')
        if not isinstance(comments, list):
            raise ValueError('Ozon не вернул список комментариев; статус ответа сохранён')
        if strict_absence:
            if (payload.get('error') or len(comments) > 100
                    or any(not isinstance(c, dict) or c.get('is_owner') is not False
                           or str(c.get('review_id', review_id)) != str(review_id) for c in comments)):
                raise ValueError('Отсутствие ответа продавца Ozon не подтверждено')
            # Some responses include only a total, others a pagination flag.
            # Never infer absence from a short or inconsistent page alone.
            if expected_count is not None:
                expected_count = _count(expected_count)
            if 'total' in payload:
                total = _count(payload['total'])
                if expected_count is not None and total != expected_count:
                    raise ValueError('Число комментариев Ozon изменилось')
                expected_count = total
            end = offset + len(comments)
            more = payload.get('has_next', end < expected_count if expected_count is not None else None)
            if (type(more) is not bool or (expected_count is not None
                    and (end > expected_count or more != (end < expected_count)))):
                raise ValueError('Список комментариев Ozon не подтверждён полностью')
            if not more:
                return {'state':'absent', 'text':''}
            if not comments or _count(payload.get('offset', end)) != end:
                raise ValueError('Ozon не подтвердил следующую страницу комментариев')
            offset = end
            continue
        published, unknown = [], False
        for comment in comments:
            if comment.get('is_owner') is not True or comment.get('parent_comment_id'):
                continue
            if comment.get('review_id') and str(comment['review_id']) != str(review_id):
                raise ValueError('Ozon вернул комментарий другого отзыва')
            text = str(comment.get('text') or '').strip()
            status = str(comment.get('status') or '').upper()
            if expected_text is not None:
                # The publication snapshot is immutable; a later unrelated
                # seller comment must never confirm this particular attempt.
                same_id = not comment_id or str(comment.get('id') or comment.get('comment_id') or '') == str(comment_id)
                if text != expected_text.strip() or not same_id:
                    mismatch = True
                    continue
            if comment.get('is_deleted') is True or status == 'DELETED':
                continue
            if 'is_published' in comment or 'is_rejected' in comment:
                live, refused = comment.get('is_published'), comment.get('is_rejected')
                if type(live) is not bool or type(refused) is not bool or (live and refused):
                    unknown = True; continue
                status = 'PUBLISHED' if live else 'REJECTED' if refused else 'ON_MODERATION'
            if not text:
                unknown = True; continue
            if status in ('', 'PUBLISHED', 'APPROVED'):
                if expected_text is not None and not status and not comment.get('published_at'):
                    unknown = True; continue
                published.append(comment)
            elif status in ('PENDING', 'MODERATION', 'ON_MODERATION', 'PROCESSING'):
                pending = pending or {'state':'answer_pending', 'text':text, **receipt(comment)}
            elif status in ('REJECTED', 'DECLINED'):
                rejected = rejected or {'state':'answer_rejected', 'text':text, **receipt(comment)}
            else:
                unknown = True
        if published:
            value = max(published, key=lambda c: str(c.get('published_at') or ''))
            return {'state':'published', 'text':str(value['text']).strip(), **receipt(value)}
        if unknown:
            raise ValueError('Статус комментария продавца Ozon не распознан; нужна сверка')
        if payload.get('has_next') is False or (len(comments) < 100 and not payload.get('has_next')):
            return pending or rejected or {'state':'mismatch' if mismatch else 'absent', 'text':''}
        next_offset = payload.get('offset', offset + len(comments))
        if not isinstance(next_offset, int) or next_offset <= offset or next_offset in seen:
            raise ValueError('Ozon повторил страницу комментариев; статус ответа сохранён')
        seen.add(offset); offset = next_offset
    raise ValueError('Список комментариев Ozon не завершён; статус ответа сохранён')


def snapshot(row):
    return row.is_answered, row.existing_answer, row.status


def apply_reply(db, rid, expected, result):
    db.expire_all()
    row = db.scalar(select(Review).where(Review.id == rid).with_for_update())
    if not row or snapshot(row) != expected or row.status == 'publishing':
        db.rollback(); return 'changed'
    reservation = db.scalar(select(Publication).where(Publication.review_id == rid))
    if reservation and reservation.status in ('in_flight', 'uncertain', 'mismatch', 'answer_pending'):
        db.rollback(); return 'reserved'
    state = result['state']
    if state == 'absent' and reservation and reservation.status == 'published':
        # A remote visibility delay must never enable duplicate publication.
        row.status = 'answer_unknown'
        row.is_answered = True
        db.commit(); return 'answer_unknown'
    row.is_answered = state in ('published', 'answer_pending')
    row.existing_answer = mask_vin(result['text'])
    row.status = state if state != 'absent' else ('manual_review' if row.manual else
        'draft_ready' if db.scalar(select(Draft.id).where(Draft.review_id == rid)) else 'unanswered')
    db.commit()
    from .read_cache import clear_reads
    clear_reads()
    return state


HEAD_PAGE_LIMIT = 100
HEAD_MAX_PAGES = 10000


class FreshHeadDeferred(QueueYield):
    """Preserve the historical job and apply a durable provider cooldown."""
    def __init__(self, retry_at):
        self.retry_at = retry_at


def head_interval(db, store):
    """The same owner's scheduled import authorization, never direct sync."""
    from .automation_schedule import normalize_schedule
    from .db import Account, Setting
    schedule = normalize_schedule(db.scalar(select(Setting.value).where(Setting.key == 'automation_schedule')))
    if (not db.scalar(select(StoreProfile.id).join(Account, Account.id == StoreProfile.id)
            .where(StoreProfile.id == store.id, StoreProfile.provider == 'ozon'))
            or not schedule['enabled'] or not schedule['reviews_sync_enabled']):
        return None
    return max(1, int(schedule['reviews_hours'])) * 3600


async def fresh_head_page(db, store, headers, state, persist, cancelled):
    """One bounded head page, separate from the durable historical cursor.

    Only previously unseen rows are imported here. Confirm any seller comment
    before exposing the new review; a crash before this commit is safely
    retryable and a crash after it cannot trigger a duplicate comment read.
    The older scan still reconciles existing reviews and remains authoritative
    for full traversal. An overlap page ends this bounded freshness scan, not
    a claim that the marketplace has no additional unseen reviews.
    """
    from .integrations import upsert_market_review
    from .read_cache import clear_reads
    cursor = state.get('last_id', '')
    body = {'limit': HEAD_PAGE_LIMIT, 'sort_dir': 'DESC'}
    if cursor:
        body['last_id'] = cursor
    if cancelled and cancelled():
        raise asyncio.CancelledError()
    db.commit()  # No local transaction is held while awaiting the head page.
    response = await guard.request('ozon', 'reviews', headers=headers, body=body)
    payload = response.get('result', response)
    items = payload.get('reviews')
    if not isinstance(items, list) or len(items) > HEAD_PAGE_LIMIT:
        raise ValueError('Ozon вернул некорректную страницу новых отзывов')
    next_cursor = str(payload.get('last_id') or (items[-1]['id'] if items else ''))
    has_next = bool(items and payload.get('has_next') is not False
                    and (len(items) == HEAD_PAGE_LIMIT or payload.get('has_next')))
    recent_cursors = list(state.get('recent_cursors', []))[-8:]
    if has_next and (not next_cursor or next_cursor == cursor or next_cursor in recent_cursors):
        raise ValueError('Ozon повторил страницу новых отзывов; прогресс сохранён')
    done = set(state.get('page_done_ids', []))
    for item in items:
        if cancelled and cancelled():
            raise asyncio.CancelledError()
        rid = str(item['id'])
        if rid in done:
            continue
        lookup = select(Review.id).where(Review.wb_account_id == store.id, Review.wb_review_id == rid)
        if db.scalar(lookup):
            done.add(rid)
            continue
        # Persist intent before network I/O; after a crash following commit
        # overlap detection still knows this page contained a new receipt.
        state.update(page_new=True, page_done_ids=sorted(done))
        persist()
        if head_interval(db, store) is None:
            return
        raw_count = item.get('comments_amount')
        zero = (type(raw_count) is int and raw_count == 0) or raw_count == '0'
        db.commit()
        evidence = {'state': 'absent', 'text': ''} if zero else await seller_reply(headers, rid, cancelled)
        if cancelled and cancelled():
            raise asyncio.CancelledError()
        if head_interval(db, store) is None:
            return
        if not db.scalar(lookup):
            content = '\n'.join(str(item.get(k) or '') for k in ('text', 'positive', 'negative')).strip()
            answered = evidence['state'] in ('published', 'answer_pending')
            row = upsert_market_review(db, store, rid, item.get('sku') or item.get('product_id') or 'unknown',
                item.get('product_name') or item.get('sku_name'), '', item.get('rating'), content,
                item.get('published_at') or item.get('created_at'), answered, evidence['text'],
                sections=review_sections(item, 'ozon'), provenance_absent=zero and evidence['state'] == 'absent')
            if evidence['state'] != 'absent':
                row.status = evidence['state']
            db.commit()
            clear_reads()
            state['inserted'] = int(state.get('inserted', 0)) + 1
        done.add(rid)
        state['page_done_ids'] = sorted(done)
        persist()
    pages = int(state.get('pages', 0)) + 1
    capped = bool(has_next and state.get('page_new') and pages >= HEAD_MAX_PAGES)
    complete = not has_next or not state.get('page_new') or capped
    # Always return to at least one durable historical checkpoint before
    # taking another head page. A separate queued job could starve history.
    state.update(active=not complete, archive_turn=not complete,
        pages=pages, last_id=next_cursor if not complete or capped else '', page_done_ids=[], page_new=False,
        recent_cursors=(recent_cursors + [cursor])[-8:] if not complete or capped else [],
        failure_attempts=0, retry_at=0)
    state.pop('last_error_type', None)
    if complete:
        state['finished_at'] = time.time()
        state['capped'] = capped
    persist()


async def sync_reviews(provider, db, store_id, progress=None, cancelled=None, resume=None, checkpoint=None, between_pages=None, *, allow_fresh_head=False):
    from .integrations import store_credentials, upsert_market_review
    store, token = store_credentials(db, store_id)
    headers = provider.headers(store, token)
    total, last_id = int((resume or {}).get('processed',0)), str((resume or {}).get('last_id',''))
    # The API page cursor may be opaque. Keep that cursor until the whole page
    # is done, and record completed review IDs so a cooperative yield after one
    # comment lookup resumes the same page without skipping or repeating work.
    page_done = set(str(value) for value in (resume or {}).get('page_done_ids', []))
    seen = {last_id} if last_id else set()
    head = dict((resume or {}).get('fresh_head') or {})
    if allow_fresh_head and checkpoint and not last_id and not head:
        # A normal new full import is already reading the head. Do not add a
        # second copy of its first page just because the next cursor exists.
        head = {'active': False, 'finished_at': time.time()}
    def save(state):
        if checkpoint:
            checkpoint({**state, **({'fresh_head': dict(head)} if head else {})})
    def save_head():
        state = {'last_id': last_id, 'processed': total}
        if page_done:
            state['page_done_ids'] = sorted(page_done)
        save(state)
    def archive_served():
        if head.get('archive_turn'):
            head['archive_turn'] = False
    for _ in range(10000):
        if cancelled and cancelled(): raise asyncio.CancelledError()
        if allow_fresh_head and checkpoint and last_id:
            interval = head_interval(db, store)
            if interval is not None:
                current = time.time()
                if not head.get('active') and current - float(head.get('finished_at', 0)) >= interval:
                    # Even a cap cannot discard a known unfinished head cursor.
                    # Its continuation is eligible next interval, while archive
                    # work and all other queue lanes keep their ordinary turn.
                    capped_cursor = head.get('last_id', '') if head.get('capped') else ''
                    recent = head.get('recent_cursors', []) if capped_cursor else []
                    head = {'active': True, 'archive_turn': False, 'last_id': capped_cursor, 'pages': 0,
                            'inserted': 0, 'page_done_ids': [], 'page_new': False, 'recent_cursors': recent}
                    save_head()
                if (head.get('active') and not head.get('archive_turn')
                        and float(head.get('retry_at', 0)) <= current):
                    try:
                        await fresh_head_page(db, store, headers, head, save_head, cancelled)
                    except (QueueYield, asyncio.CancelledError):
                        raise
                    except Exception as error:
                        # A head-only failure must not consume the historical
                        # job's terminal retry budget or discard its cursor.
                        # Delay the entire job before any other provider call,
                        # then give history a durable turn before retrying head.
                        db.rollback()
                        failures = min(5, int(head.get('failure_attempts', 0)) + 1)
                        retry_at = time.time() + min(300, 30 * 2 ** (failures - 1))
                        head.update(archive_turn=True, failure_attempts=failures, retry_at=retry_at,
                                    last_error_type=type(error).__name__)
                        try:
                            save_head()
                        except QueueYield:
                            # save_checkpoint commits before an ordinary yield.
                            pass
                        raise FreshHeadDeferred(retry_at) from None
        body = {'limit':100, 'sort_dir':'DESC'}
        if last_id: body['last_id'] = last_id
        response = await guard.request('ozon','reviews',headers=headers,body=body)
        payload = response.get('result',response)
        items = payload.get('reviews')
        if not isinstance(items,list): raise ValueError('Ozon не вернул список отзывов')
        if payload.get('has_next') and str(payload.get('last_id') or '') in seen:
            raise ValueError('Ozon повторил страницу отзывов; прогресс сохранён')
        for item in items:
            if cancelled and cancelled(): raise asyncio.CancelledError()
            if str(item['id']) in page_done:
                continue
            previous = db.scalar(select(Review).where(Review.wb_account_id==store_id, Review.wb_review_id==str(item['id'])))
            saved = snapshot(previous) if previous else (False,'','unanswered')
            content = '\n'.join(str(item.get(k) or '') for k in ('text','positive','negative')).strip()
            raw_count = item.get('comments_amount')
            zero = (type(raw_count) is int and raw_count == 0) or raw_count == '0'
            row = upsert_market_review(db, store, item['id'],item.get('sku') or item.get('product_id') or 'unknown',
                item.get('product_name') or item.get('sku_name'),'',item.get('rating'),content,
                item.get('published_at') or item.get('created_at'),saved[0],saved[1],
                sections=review_sections(item, 'ozon'), provenance_absent=zero and not saved[0] and not saved[1])
            if saved[2] in ('publishing','answer_pending','answer_unknown'):
                row.status = saved[2]
            expected, rid = snapshot(row), row.id
            db.commit()  # Do not hold row locks while awaiting Ozon.
            evidence = {'state':'absent','text':''} if zero and not saved[0] and not saved[1] else await seller_reply(headers,item['id'],cancelled)
            apply_reply(db,rid,expected,evidence)
            total += 1
            page_done.add(str(item['id']))
            archive_served()
            if checkpoint: save({'last_id': last_id, 'processed': total,
                                 'page_done_ids': sorted(page_done)})
        if between_pages: await between_pages()
        if progress: progress(min(95,5+total//100))
        if not items or payload.get('has_next') is False or (len(items)<100 and not payload.get('has_next')):
            return total
        last_id = str(payload.get('last_id') or items[-1]['id'])
        if not last_id or last_id in seen: raise ValueError('Ozon повторил страницу отзывов; прогресс сохранён')
        seen.add(last_id)
        page_done.clear()
        archive_served()
        if checkpoint: save({'last_id':last_id, 'processed':total})
    raise ValueError('Достигнут лимит страниц отзывов Ozon; прогресс сохранён')


async def backfill(store_id, actor_id, limit=50):
    """Restartable local repair. Reads Ozon only; never regenerates or sends."""
    from .integrations import store_credentials, ozon
    from .process_lock import ProcessLock
    async with ProcessLock('ozon-replies-' + store_id):
        with Session() as db:
            actor, store = db.get(User,actor_id), db.get(StoreProfile,store_id)
            if not actor or not actor.enabled or actor.role!='owner' or not store or store.provider!='ozon':
                raise ValueError('Нужен владелец и магазин Ozon')
            store, token = store_credentials(db,store_id)
            headers = ozon.headers(store,token)
            key = 'ozon-reply-backfill:' + store_id
            state = dict(setting(db,key,{}) or {})
            ids = list(db.scalars(select(Review.id).where(Review.wb_account_id==store_id, Review.marketplace=='ozon',
                Review.id > state.get('cursor',''), or_((Review.is_answered==True) & (Review.existing_answer==''),
                Review.status.in_(('answer_pending','answer_unknown')))).order_by(Review.id).limit(limit)))
            for rid in ids:
                row = db.get(Review,rid); expected, remote_id = snapshot(row), row.wb_review_id
                db.commit()
                evidence = await seller_reply(headers,remote_id)
                outcome = apply_reply(db,rid,expected,evidence)
                state.update(cursor=rid,checked=state.get('checked',0)+1,updated_at=now())
                state[outcome] = state.get(outcome,0)+1
                set_setting(db,key,state); db.commit()
                await asyncio.sleep(.2)
            state['complete'] = len(ids)<limit
            set_setting(db,key,state);db.commit()
            return state


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--store',required=True);parser.add_argument('--actor',required=True)
    parser.add_argument('--limit',type=int,default=50);args=parser.parse_args()
    print(json.dumps(asyncio.run(backfill(args.store,args.actor,max(1,min(500,args.limit))))),flush=True)
