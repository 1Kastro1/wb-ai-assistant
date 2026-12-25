"""Fixed, non-diagnostic replies for a narrow set of protected reviews."""
import re
from types import SimpleNamespace
from sqlalchemy import select
from .db import Draft, Job, Product, Review, ReviewLibraryAuditRow, now
from .review_autonomy import active, delivery_checks_enabled, evidence_key, record_evidence, certify
from .review_context import buyer_message, context_current
from .owner_reply_policy import apply_local_preferences, apply_signature, local_issues
from .safety import validate_reply

VERSION = 'protected-review-v1'


def protected(review):
    return bool(review.manual or review.safety_critical or review.risk != 'NORMAL')


def canonical(review, product, rules):
    if not protected(review) or (review.sections or {}).get('_context_pending'):
        return None
    if review.marketplace not in ('wb','ozon','yandex'):
        return None
    message = buyer_message(review)
    text = ' '.join(message.casefold().replace('ё','е').split()).strip(' .!?')
    name = ' '.join((product.name or '', product.category or '')).casefold()
    if not re.search(r'тормоз|колодк|рулев|подвеск|наконечник', name):
        return None
    raw = None
    if review.risk == 'NORMAL' and not review.manual and review.safety_critical:
        # This lane permits only the fact-free thank-you for first impressions.
        # Supply-chain claims and technical advice cannot use this path.
        from .praise_feedback import template as praise_template
        praise = praise_template(review, product, rules, ())
        if praise:
            return praise
        from .rule_execution import simple_positive, low_rating_body
        shadow = SimpleNamespace(text=review.text, sections=review.sections, rating=review.rating,
            marketplace=review.marketplace, risk='NORMAL', manual=False, safety_critical=False,
            id=review.id, wb_review_id=review.wb_review_id)
        if simple_positive(shadow):
            raw = 'Добрый день! Спасибо за Вашу высокую оценку и отзыв! Желаем Вам хорошего дня!'
        elif not message.strip() and 1 <= review.rating <= 3:
            raw = 'Добрый день! ' + low_rating_body(shadow)
        elif message == review.text:
            from .brake_feedback import template
            exact = template(review,product,rules)
            if exact:
                return exact
    # Match the entire complaint. No inferred diagnosis or remedy, no general
    # exception for severe injuries, disputes, mixed complaints or unknown text.
    if not raw and 1 <= review.rating <= 3:
        if re.search(r'тормоз|колодк',name) and re.fullmatch(
                r'(?:(?:колодки|тормоза|диски) )?(?:(?:очень )?сильно )?скрип(?:ят|ит)',text):
            raw = ('Добрый день! Спасибо за отзыв. Извините, что Вы столкнулись со скрипом. '
                   'По отзыву нельзя установить причину. До проверки тормозной системы в сервисе '
                   'не эксплуатируйте автомобиль.')
        elif re.search(r'тормоз|колодк',name) and re.fullmatch(
                r'(?:(?:колодки|тормоза|диски) )?(?:не|плохо|хуже) тормоз(?:ят|ит)',text):
            raw = ('Добрый день! Спасибо за отзыв. Извините, что возникли проблемы с торможением. '
                   'До диагностики тормозной системы в сервисе не эксплуатируйте автомобиль. '
                   'По отзыву нельзя установить причину.')
        elif re.search(r'рулев|наконечник',name) and re.fullmatch(r'(?:рулевой )?наконечник люфтит',text):
            raw = ('Добрый день! Спасибо за отзыв. Извините, что Вы заметили люфт наконечника. '
                   'До проверки рулевого управления в сервисе не эксплуатируйте автомобиль. '
                   'По отзыву нельзя установить причину.')
    if not raw:
        return None
    try:
        styled,_ = apply_local_preferences(raw,review,rules,style_only=True)
        answer = validate_reply(apply_signature(styled,rules))
        return answer if not local_issues(answer,rules,review) else None
    except ValueError:
        return None


def admitted(review, product, draft, rules, facts, schedule):
    if not delivery_checks_enabled(schedule,review.marketplace) or not protected(review):
        return False
    expected = canonical(review,product,rules)
    if not expected or expected != draft.text:
        return False
    key = evidence_key(review,product,rules,facts,draft.text)
    quality = draft.quality or {}
    proof = quality.get('owner_rules') or {}
    return bool(quality.get('protected_delivery') == {'version':VERSION,'input_key':key,'passed':True}
        and quality.get('delivery_evidence_key') == key and quality.get('passed') is True
        and proof.get('passed') is True and proof.get('checked') is True
        and not proof.get('technical_error') and not proof.get('issues') and not proof.get('violations')
        and context_current(review,draft.text,proof))


async def inspect(job_id,rid,session_factory):
    from .generation_control import exclusive_generation
    from .review_library_audit import publication_protected, published
    from .draft_audit import manually_edited
    from .services import assess_reply, review_verified_facts, matching_owner_rules
    from .owner_reply_policy import enforce_owner_rules, attach_rule_quality
    from .generation_budget import MINION_RULE_CHECK_SECONDS
    from .rule_retry import checkpoint_verdict

    async def verify():
        with session_factory() as db:
            review=db.get(Review,rid)
            draft=db.scalar(select(Draft).where(Draft.review_id==rid))
            job=db.get(Job,job_id)
            if (not review or not draft or not job or job.cancel_requested or published(review)
                    or not active(db,review.marketplace) or publication_protected(db,review)):
                return {'status':'attention','issues':['Защищённый отзыв недоступен для автообработки']}
            product=db.get(Product,review.product_id)
            if not product:
                return {'status':'attention','issues':['Товар не найден']}
            rules=matching_owner_rules(db,product)
            facts=review_verified_facts(db,review,product,rules)
            answer=canonical(review,product,rules)
            if not answer or (manually_edited(draft) and draft.text!=answer):
                return {'status':'attention','issues':['Нет точного безопасного сценария; исходный ответ сохранён']}
            assess=lambda value:assess_reply(review,product,value,facts)
            quality=assess(answer)
            if not quality.get('passed'):
                return {'status':'attention','issues':quality.get('issues') or ['Безопасный текст не прошёл проверку содержания']}
            original=(draft.id,draft.revision,draft.text,review.status)
            before=evidence_key(review,product,rules,facts,draft.text)
            key=evidence_key(review,product,rules,facts,answer)
            row=db.get(ReviewLibraryAuditRow,(job_id,rid))
            prior=(row.verification_progress or {}) if row else {}
            checked,verdict=await enforce_owner_rules(answer,review,product,rules,facts,assess,
                check_only=True,protected=False,check_seconds=MINION_RULE_CHECK_SECONDS,
                group_limit=1,previous_check=prior,require_review_context=True)
            verdict=checkpoint_verdict(verdict,prior,key,now())
            independent=None
            complete=(checked==answer and verdict.get('checked') is True and verdict.get('passed') is True
                and not verdict.get('issues') and not verdict.get('violations') and not verdict.get('technical_error'))
            if complete:
                independent=await certify(review,product,rules,facts,answer,
                                          (draft.quality or {}).get('independent_review'))
                if independent and independent.get('status')=='unavailable':
                    return {'status':'retry','failure_code':'supervisor_unavailable',
                        'issues':['Независимая модель временно недоступна']}
                if independent and independent.get('status')!='clear':
                    return {'status':'attention','issues':independent.get('issues') or ['Независимая проверка отклонила текст']}
            db.rollback()
            review=db.scalar(select(Review).where(Review.id==rid).with_for_update())
            draft=db.scalar(select(Draft).where(Draft.review_id==rid).with_for_update())
            job=db.get(Job,job_id)
            if (not review or not draft or not job or job.cancel_requested or published(review)
                    or not active(db,review.marketplace) or publication_protected(db,review)
                    or (draft.id,draft.revision,draft.text,review.status)!=original):
                return {'status':'retry','issues':['Отзыв изменился во время проверки']}
            product=db.get(Product,review.product_id)
            if not product:
                return {'status':'attention','issues':['Товар не найден']}
            rules=matching_owner_rules(db,product)
            facts=review_verified_facts(db,review,product,rules)
            if evidence_key(review,product,rules,facts,draft.text)!=before or canonical(review,product,rules)!=answer:
                return {'status':'retry','issues':['Правила или сведения изменились во время проверки']}
            row=db.get(ReviewLibraryAuditRow,(job_id,rid))
            if not row:
                row=ReviewLibraryAuditRow(job_id=job_id,review_id=rid,status='retry')
                db.add(row)
            if not complete:
                row.verification_progress={**verdict,'_minion_revision':draft.revision}
                db.commit()
                retry=bool(verdict.get('continuation') or verdict.get('technical_error') and verdict.get('retryable',True))
                return {'status':'retry' if retry else 'technical_attention' if verdict.get('technical_error') else 'attention',
                    'continuation':bool(verdict.get('continuation')),
                    'failure_code':verdict.get('failure_code') or ('protected_check_unavailable' if verdict.get('technical_error') else ''),
                    'issues':verdict.get('issues') or ['Точный безопасный текст не подтверждён']}
            quality=attach_rule_quality(assess_reply(review,product,answer,facts),verdict)
            if not quality.get('passed') or not context_current(review,answer,verdict):
                return {'status':'attention','issues':['Контекст или содержание не подтверждены']}
            if independent:
                quality['independent_review']=independent
            record_evidence(quality,review,product,rules,facts,answer)
            quality['protected_delivery']={'version':VERSION,'input_key':key,'passed':True}
            changed=draft.text!=answer
            if changed:
                draft.edits=[*(draft.edits or []),{'old':draft.text,'new':answer,'at':now(),
                    'by':'automation','reason':'protected_review'}]
                draft.text=answer
                draft.revision+=1
                draft.model=VERSION
            draft.quality=quality
            review.status='draft_ready'
            row.status='ready_to_deliver'
            row.input_key=key
            row.template_id=''
            row.verification_progress={'_minion_revision':draft.revision}
            row.issues=[]
            row.updated_at=now()
            db.commit()
            return {'status':'verified','input_key':key,'auto_repaired':changed}

    return await exclusive_generation(rid,verify,session_factory)
