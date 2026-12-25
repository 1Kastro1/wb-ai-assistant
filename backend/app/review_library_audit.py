"""Checkpointed archive audit with bounded, fair slices across stores."""
import asyncio
import time
from types import SimpleNamespace
from uuid import uuid4
from sqlalchemy import select, func
from .db import Session, Job, Review, Draft, Product, Publication, StoreProfile, ReviewLibraryAuditRow, setting, set_setting, now

KIND='review_library_audit'
MAINTENANCE='review_library_maintenance'
ORDER=('yandex','wb','ozon')


def published(review):
    return bool(review.is_answered or review.status=='published')


def publication_protected(db,review):
    if review.status in ('publishing','answer_pending','pending_confirmation'):return True
    states=('in_flight','uncertain','answer_pending','mismatch')
    if not published(review):states=(*states,'published')
    return bool(db.scalar(select(Publication.id).where(Publication.review_id==review.id,
        Publication.status.in_(states)).limit(1)))


def completed_rule_proof(proof):
    from .rule_execution import complete_verdict
    return complete_verdict(proof)


def supervisor_candidate_key(text, review, product, rules, facts):
    # Bind the saved primary verdict to the current exact context and the
    # primary verifier's model profile, not just the visible reply text.
    from .rule_execution import verification_key
    from .model_router import ModelRouter
    return verification_key(text, review, product, rules, facts,
                            model_profile=ModelRouter().choose('OWNER_RULES'))


def start(db):
    """Called with the queue consumer stopped. Caller commits activation."""
    from .automation_schedule import normalize_schedule
    from .rule_change_recheck import policy_version
    from .verified_reply_library import migrate_legacy
    from .auto_review_repair import VERSION as REPAIR_VERSION
    active=db.scalar(select(Job).where(Job.kind==KIND,Job.status.in_(('queued','running')),Job.cancel_requested==False))
    if active:return active
    schedule=normalize_schedule(setting(db,'automation_schedule',{}))
    before=dict(schedule)
    # Starting an archive scan must not revoke the owner's independent schedule
    # or discard running imports/checks/publications. Each reply keeps its gates.
    stages=[]
    archive_received_before=now()
    for market in ORDER:
        stores=list(db.scalars(select(StoreProfile).where(StoreProfile.provider==market).order_by(StoreProfile.id)))
        for store in stores:
            total,last=db.execute(select(func.count(),func.max(Review.id)).where(
                Review.wb_account_id==store.id,Review.marketplace==market,
                Review.received_at<=archive_received_before)).one()
            stages.append({'account_id':store.id,'marketplace':market,'total':total,'last_id':last or '',
                'cursor':'','checked':0,'verified':0,'attention':0})
    library=migrate_legacy(db)
    job=Job(id=str(uuid4()),kind=KIND,priority=1,max_attempts=1000000,result={
        'stages':stages,'stage':0,'checked':0,'verified':0,'attention':0,'fair_markets':True,
        'total':sum(s['total'] for s in stages),'account_id':stages[0]['account_id'] if stages else '',
        'policy_version':policy_version(db),'schedule_before':before,'library':library,
        'archive_received_before':archive_received_before,
        'automated_repair':True,'repair_version':REPAIR_VERSION,
        'message':'Проверка архива порциями: Яндекс Маркет, Wildberries и Ozon'})
    db.add(job)
    set_setting(db,MAINTENANCE,True)
    return job


def report(db):
    from .verified_reply_library import statistics
    job=db.scalar(select(Job).where(Job.kind==KIND).order_by(Job.created_at.desc()).limit(1))
    from .library_workspace import counts
    return {'maintenance':setting(db,MAINTENANCE,False),'safe_mode':setting(db,'safe_mode',False),
        'auto_case_rules_enabled':setting(db,'auto_case_rules_enabled',False),
        'library':statistics(db),'counts':counts(db,job.id) if job else {},
        'job':{'id':job.id,'status':job.status,**(job.result or {})} if job else None}


def enable_automatic_repair(db,job_id):
    """One-time upgrade with worker stopped; retain verified rows and counters."""
    from .auto_review_repair import VERSION
    job=db.get(Job,job_id)
    if not job or job.cancel_requested or job.status not in ('queued','running'):
        raise ValueError('Нет активной проверки для продолжения')
    state=dict(job.result or {})
    if state.get('repair_version')==VERSION:return
    stages=[dict(stage) for stage in state['stages']]
    for stage in stages:
        rows=list(db.scalars(select(ReviewLibraryAuditRow).join(Review,Review.id==ReviewLibraryAuditRow.review_id)
            .where(ReviewLibraryAuditRow.job_id==job_id,ReviewLibraryAuditRow.status=='attention',
                Review.wb_account_id==stage['account_id'],Review.marketplace==stage['marketplace'])))
        for row in rows:row.status='retry';row.retry_at=0
        for target in (stage,state):
            target['checked']=target.get('checked',0)-len(rows)
            target['attention']=target.get('attention',0)-len(rows)
    state.update(stages=stages,automated_repair=True,repair_version=VERSION,retry_at=0,
        message='Исправление замечаний и повторная проверка по действующим правилам')
    job.result=state;job.status='queued'


async def inspect_review(job_id,rid,session_factory,*,templates_only=False, live_minion=False):
    from .services import assess_reply,review_verified_facts,generate_draft
    from .owner_reply_rules import matching_owner_rules
    from .owner_reply_policy import enforce_owner_rules,attach_rule_quality,local_issues,fingerprint
    from .generation_control import exclusive_generation,ReviewSkipped,batch_context
    from .rule_execution import verification_key
    from .learned_reply_templates import load_template,remember_template
    from .rule_retry import technical_check
    # The protected lane has fixed wording and never rewrites safety advice with a model.
    if live_minion:
        from .protected_review_delivery import protected, inspect
        from .review_autonomy import active
        with session_factory() as db:
            review=db.get(Review,rid)
            safe_lane=bool(review and protected(review) and active(db,review.marketplace))
        if safe_lane:
            return await inspect(job_id,rid,session_factory)
    # Generate only missing drafts, through the ordinary rules-aware pipeline.
    with session_factory() as db:
        review=db.get(Review,rid)
        draft=db.scalar(select(Draft).where(Draft.review_id==rid))
        if not review:return {'status':'removed'}
        if publication_protected(db,review):return {'status':'attention','issues':['Сохранён статус публикации; требуется личная сверка']}
        if live_minion and (not draft or published(review) or review.manual or review.safety_critical or review.risk != 'NORMAL'):
            return {'status': 'attention', 'issues': ['Случай требует личной проверки']}
        missing=not published(review) and not draft
        if missing and templates_only:return {'status':'unmatched'}
        if missing:
            from .automation_schedule import review_preparation_enabled
            if not review_preparation_enabled(db):
                # The archive may still verify saved answers. A missing
                # answer is resumable work, not permission to draft on pause.
                return {'status':'retry','failure_code':'review_preparation_paused',
                        'deferred_seconds':300,'issues':['Автоподготовка отзывов выключена']}
            token=batch_context.set({'job_id':job_id,'suppress_rule_retry':True})
            try:await generate_draft(db,rid,skip_existing=True)
            except ReviewSkipped:pass
            finally:batch_context.reset(token)
    async def verify():
        with session_factory() as db:
            review=db.get(Review,rid)
            if not review:return {'status':'removed'}
            product=db.get(Product,review.product_id)
            draft=db.scalar(select(Draft).where(Draft.review_id==rid))
            was_published=published(review)
            if live_minion and (not draft or was_published or review.manual or review.safety_critical or review.risk != 'NORMAL'):
                return {'status': 'attention', 'issues': ['Случай требует личной проверки']}
            audit_previous=db.get(ReviewLibraryAuditRow,(job_id,rid))
            answer=review.existing_answer if was_published else draft.text if draft else ''
            if publication_protected(db,review):return {'status':'attention','issues':['Сохранён статус публикации; требуется личная сверка']} 
            automatic=bool((db.get(Job,job_id).result or {}).get('automated_repair'))
            if not product or (not answer.strip() and not (automatic and was_published)):
                return {'status':'attention','issues':['Нет доступного текста ответа или товара']}
            rules=matching_owner_rules(db,product)
            facts=review_verified_facts(db,review,product,rules)
            key=verification_key(answer,review,product,rules,facts)
            from .review_autonomy import active, assess_public_text
            autonomous=bool(live_minion and active(db,review.marketplace))
            def assess(text):
                quality=assess_reply(review,product,text,facts)
                return assess_public_text(review,text,quality) if autonomous else quality
            expected=(was_published,review.status,review.existing_answer,draft.id if draft else '',draft.revision if draft else 0,answer)
            local_quality=assess(answer)
            defects=list(dict.fromkeys([*((local_quality.get('issues') or []) if not local_quality.get('passed') else []),*local_issues(answer,rules,review)]))
            saved_proof=((draft.quality or {}).get('owner_rules') or {}) if draft and not was_published else {}
            from .review_context import context_current
            cached=bool(not defects and saved_proof.get('input_key')==key
                and saved_proof.get('fingerprint')==fingerprint(rules)
                and completed_rule_proof(saved_proof) and context_current(review,answer,saved_proof))
            # The exact, current saved proof wins before any library lookup.
            # A different valid variant is not a reason to rewrite this draft.
            learned=(answer,saved_proof) if cached else (
                None if defects else load_template(db,review,product,rules,facts,assess,exact_answer=answer))
            replacement=None
            from .draft_audit import manually_edited
            can_repair=automatic and (was_published or (draft and not manually_edited(draft)))
            resume = (audit_previous.verification_progress or {}).get('_minion_pending_repair') if live_minion and audit_previous else None
            if not can_repair or (resume and resume['original_key'] != key):
                resume = None
            # A timeout before any rule group passed can go straight to a
            # replacement. Keep real partial proof when the saved reply is
            # already close to a final verdict.
            direct_repair = (live_minion and can_repair and saved_proof.get('technical_error')
                and not (saved_proof.get('group_progress') or {}).get('completed'))
            pending_repair = None
            progress = (audit_previous.verification_progress or {}) if audit_previous else {}
            supervisor_resume = progress.get('_minion_pending_supervisor') if autonomous and not templates_only else None
            # This checkpoint is not delivery evidence. Reuse it only for the
            # exact original draft and exact approved primary candidate.
            resumed_supervisor = False
            if (isinstance(supervisor_resume, dict) and draft
                    and progress.get('_minion_revision') == draft.revision
                    and supervisor_resume.get('draft_id') == draft.id
                    and supervisor_resume.get('original_key') == key):
                saved_text = supervisor_resume.get('text')
                saved_verdict = supervisor_resume.get('proof')
                repair_meta = supervisor_resume.get('automatic_repair')
                if (isinstance(saved_text, str) and saved_text.strip()
                        and completed_rule_proof(saved_verdict)
                        and ((repair_meta is None and saved_text == answer)
                             or (isinstance(repair_meta, dict) and can_repair))
                        and supervisor_resume.get('candidate_key') == supervisor_candidate_key(
                            saved_text, review, product, rules, facts)
                        and assess(saved_text).get('passed') is True
                        and not local_issues(saved_text, rules, review)):
                    checked, verdict = saved_text, saved_verdict
                    if repair_meta is not None:
                        replacement = (saved_text, {**attach_rule_quality(assess(saved_text), saved_verdict),
                            'automatic_repair': repair_meta})
                    resumed_supervisor = True
            if not learned and not resumed_supervisor and not resume:
                from .praise_feedback import template as praise_template
                from .verified_reply_library import deleted_answer
                candidate = praise_template(review, product, rules, facts)
                if (candidate and (candidate == answer or can_repair) and not deleted_answer(db, candidate)
                        and assess(candidate).get('passed') is True):
                    checked, proof = await enforce_owner_rules(candidate, review, product, rules, facts, assess,
                        check_only=True, local_only=True, require_review_context=True)
                    if (checked == candidate and completed_rule_proof(proof)
                            and proof.get('verification_method') == 'local_praise_feedback'
                            and assess(candidate).get('passed') is True):
                        learned = (candidate, proof)
                        if candidate != answer:
                            replacement = (candidate, {**attach_rule_quality(assess(candidate), proof),
                                'automatic_repair': {'version': 'local-praise-1', 'case': 'reviewed_praise'}})
            if can_repair and not learned and not resumed_supervisor:
                matched=load_template(db,review,product,rules,facts,assess)
                if matched:
                    learned=matched
                    if matched[0]!=answer:
                        replacement=(matched[0],{**attach_rule_quality(assess(matched[0]),matched[1]),
                            'automatic_repair':{'version':'verified-template-reuse-1','case':'matched_template'}})
            if templates_only and not learned:return {'status':'unmatched'}
            template_reused=bool(learned) and not cached and learned[1].get('verification_method') != 'local_praise_feedback'
            if resumed_supervisor:
                template_reused = bool(supervisor_resume.get('template_reused'))
            elif learned:checked,verdict=learned
            elif resume or direct_repair:checked,verdict=answer,{'checked':True,'passed':False,'issues':defects}
            elif defects:
                # A known local failure is sufficient to reject a saved reply.
                # Never spend a model timeout proving a reply already ineligible.
                checked=answer
                verdict={'checked':True,'passed':False,'technical_error':False,
                    'fingerprint':fingerprint(rules),'matched':len(rules),'issues':defects,
                    'verification_method':'local_rejection','verification_seconds':0}
            else:
                from .generation_budget import AUTO_RULE_CHECK_SECONDS, MINION_RULE_CHECK_SECONDS
                from .generation_control import FastPathUnavailable
                options={'protected':review.risk!='NORMAL','check_only':True,'allow_fast_positive':True,
                    'check_seconds':MINION_RULE_CHECK_SECONDS if live_minion else AUTO_RULE_CHECK_SECONDS,
                    'previous_check':(draft.quality or {}).get('owner_rules') if draft and not was_published else audit_previous.verification_progress if audit_previous else None, 'group_limit':1}
                try:
                    checked,verdict=await enforce_owner_rules(answer,review,product,rules,facts,assess,
                        **options,local_only=bool(can_repair))
                except FastPathUnavailable:
                    # A separately proven no-claims template can replace an
                    # unchecked historic variant without waiting for a model.
                    # This never certifies the old text or an unknown policy.
                    from .auto_review_repair import repair
                    fast=await repair(review,product,rules,facts,assess,local_only=True)
                    proof=(fast[1].get('owner_rules') or {}) if fast else {}
                    if (fast and fast[1].get('passed') and proof.get('checked') is True
                        and proof.get('passed') is True and not proof.get('technical_error') and not proof.get('issues')):
                        replacement=fast;checked=answer;verdict=proof
                    else:
                        checked,verdict=await enforce_owner_rules(answer,review,product,rules,facts,assess,**options)
            if (can_repair and replacement is None and not verdict.get('technical_error') and not verdict.get('continuation')
                and (not answer.strip() or not verdict.get('passed') or not local_quality.get('passed'))
                ):
                from .auto_review_repair import repair
                options = {'generation_seconds': 150, 'resume': resume} if live_minion else {}
                repaired=await repair(review,product,rules,facts,assess,**options)
                corrected = bool(resume and resume.get('corrected'))
                if live_minion and repaired and not corrected and not technical_check(repaired[1]):
                    value, repaired_quality = repaired
                    proof = repaired_quality.get('owner_rules') or {}
                    if (repaired_quality.get('passed') is not True or proof.get('passed') is not True
                        or proof.get('issues')):
                        corrected = True
                        repaired = await repair(review, product, rules, facts, assess, generation_seconds=150,
                            rejected={'text': value, 'issues': repaired_quality.get('issues') or proof.get('issues') or defects})
                if repaired:
                    value,repaired_quality=repaired
                    proof=repaired_quality.get('owner_rules') or {}
                    if (repaired_quality.get('passed') and proof.get('checked') is True
                        and proof.get('passed') is True and not proof.get('technical_error')
                        and not proof.get('issues')):
                        replacement=(value,repaired_quality)
                    elif technical_check(repaired_quality):
                        if not live_minion:
                            return {'status':'retry','issues':repaired_quality.get('issues',[])}
                        pending_repair = {'text':value, 'proof':proof, 'original_key':key,
                            'generated':repaired_quality['automatic_repair']['contextual_generation'], 'corrected':corrected}
                    elif live_minion:
                        # Explain the failed replacement while keeping the original draft.
                        verdict = {**verdict, 'passed': False, 'issues': repaired_quality.get('issues') or
                            proof.get('issues') or verdict.get('issues') or ['Исправленный ответ не прошёл проверку правил']}
            # The optional second local model is a real gate in autonomous mode,
            # including exact learned templates. No extra call for reviewed
            # fact-free praise; no pretend independent proof if unconfigured.
            independent = None
            independent_issues = []
            from .review_autonomy import active, certify
            if live_minion and active(db, review.marketplace) and not pending_repair:
                candidate = replacement[0] if replacement else checked
                candidate_proof = replacement[1]['owner_rules'] if replacement else verdict
                if ((candidate == answer or replacement) and assess(candidate).get('passed') is True
                        and completed_rule_proof(candidate_proof)):
                    previous = (draft.quality or {}).get('independent_review') if draft else None
                    independent = await certify(review, product, rules, facts, candidate, previous)
                    if independent and independent.get('status') == 'attention' and can_repair:
                        from .auto_review_repair import repair
                        issues = independent.get('issues') or ['Независимая проверка отклонила ответ']
                        repaired = await repair(review, product, rules, facts, assess, generation_seconds=150,
                            rejected={'text':candidate, 'issues':issues})
                        if repaired:
                            value, repaired_quality = repaired
                            proof = repaired_quality.get('owner_rules') or {}
                            if (repaired_quality.get('passed') is True and completed_rule_proof(proof)
                                    and assess(value).get('passed') is True):
                                # Keep the exact corrected candidate even when
                                # its independent check times out. It is not
                                # committed to the draft until certification.
                                replacement = (value, repaired_quality)
                                checked, verdict = value, proof
                                template_reused = False
                                independent = await certify(review, product, rules, facts, value)
                            elif technical_check(repaired_quality):
                                pending_repair = {'text': value, 'proof': proof, 'original_key': key,
                                    'generated': repaired_quality['automatic_repair']['contextual_generation'], 'corrected': True}
                    if independent and independent.get('status') == 'attention' and not pending_repair:
                        independent_issues = independent.get('issues') or ['Независимая проверка отклонила ответ']
                        # Keep original text and no approval for the rejected replacement.
                        replacement = None
                        checked = answer
                        verdict = {**verdict, 'passed':False, 'checked':True,
                                   'issues':list(dict.fromkeys([*(verdict.get('issues') or []), *independent_issues]))}
            db.rollback()
            review=db.scalar(select(Review).where(Review.id==rid).with_for_update())
            product=db.get(Product,review.product_id) if review else None
            draft=db.scalar(select(Draft).where(Draft.review_id==rid).with_for_update())
            if (not review or not product or db.get(Job,job_id).cancel_requested):return {'status':'retry','issues':['Проверка прервана']}
            current_answer=review.existing_answer if published(review) else draft.text if draft else ''
            current=(published(review),review.status,review.existing_answer,draft.id if draft else '',draft.revision if draft else 0,current_answer)
            fresh_rules=matching_owner_rules(db,product)
            fresh_facts=review_verified_facts(db,review,product,fresh_rules)
            if (publication_protected(db,review) or current!=expected or verification_key(current_answer,review,product,fresh_rules,fresh_facts)!=key):
                return {'status':'retry','issues':['Контекст изменился во время проверки']}
            if live_minion and (published(review) or review.manual or review.safety_critical or review.risk != 'NORMAL'):
                return {'status': 'attention', 'issues': ['Случай требует личной проверки']}
            if independent and independent.get('status') == 'unavailable' and not pending_repair:
                # The primary check succeeded. Retain its exact proof only
                # after the ordinary locked revision/context checks above.
                # Never change draft text, quality, library or send state.
                candidate = replacement[0] if replacement else checked
                candidate_proof = replacement[1]['owner_rules'] if replacement else verdict
                message = 'Независимая модель временно недоступна; отправка отложена.'
                if ((candidate == current_answer or replacement) and completed_rule_proof(candidate_proof)
                        and (not replacement or not manually_edited(draft))):
                    row = db.get(ReviewLibraryAuditRow, (job_id, rid))
                    if row is None:
                        row = ReviewLibraryAuditRow(job_id=job_id, review_id=rid)
                        db.add(row)
                    row.status = 'retry'
                    row.input_key = key
                    row.template_id = ''
                    row.issues = [message]
                    row.updated_at = now()
                    row.verification_progress = {'_minion_revision': draft.revision,
                        '_minion_pending_supervisor': {
                            'draft_id': draft.id, 'original_key': key, 'text': candidate,
                            'candidate_key': supervisor_candidate_key(candidate, review, product, fresh_rules, fresh_facts),
                            'proof': candidate_proof,
                            'automatic_repair': replacement[1]['automatic_repair'] if replacement else None,
                            'template_reused': template_reused}}
                    db.commit()
                return {'status':'retry', 'failure_code':'supervisor_unavailable',
                        'input_key':key, 'issues':[message]}
            if pending_repair:
                row = db.get(ReviewLibraryAuditRow, (job_id, rid))
                if row is None:
                    row = ReviewLibraryAuditRow(job_id=job_id, review_id=rid, status='retry')
                    db.add(row)
                row.verification_progress = {'_minion_pending_repair': pending_repair,
                    '_minion_revision': draft.revision}
                db.commit()
                return {'status':'retry', 'continuation':bool(proof.get('continuation')),
                    'issues':repaired_quality.get('issues', [])}
            if replacement:
                candidate,repaired_quality=replacement
                if not was_published:
                    if manually_edited(draft):return {'status':'retry','issues':['Правка сотрудника сохранена']}
                    # Revision history remains recoverable; commit only a fully
                    # checked replacement after the original input lock check.
                    draft.edits=[*(draft.edits or []),{'old':answer,'new':candidate,'at':now(),
                        'by':'automation','reason':'automatic_rules_repair'}]
                    draft.text=candidate;draft.revision+=1
                    draft.model='verified-template-1.0' if template_reused else 'automatic-rules-repair-1.0'
                answer=candidate
                verdict=repaired_quality['owner_rules']
                key=verification_key(answer,review,product,fresh_rules,fresh_facts)
            if checked!=answer and not replacement:
                verdict={**verdict,'passed':False,'checked':False,'issues':['Проверка предложила изменение; исходный текст сохранён']}
            from .rule_retry import checkpoint_verdict
            # The minion has its own retry budget. It inherits completed rule
            # groups from the draft, but not failures from the earlier worker.
            previous=(audit_previous.verification_progress or {}) if audit_previous else ({} if live_minion else saved_proof)
            verdict=checkpoint_verdict(verdict,previous,key,now())
            quality=attach_rule_quality(assess(answer),verdict)
            if independent:
                quality['independent_review'] = independent
            if independent_issues:
                quality['passed'] = False
                quality['text_issues'] = list(dict.fromkeys([*quality.get('text_issues', []), *independent_issues]))
                quality['issues'] = list(dict.fromkeys([*quality.get('issues', []), *independent_issues]))
            if template_reused:
                quality['template_reuse']={'source':verdict.get('template_source',''),
                    'context_key':verdict.get('template_key',''),'at':now()}
                # A library recheck is not a new generation taking zero seconds.
                # Preserve actual previous measurements; leave unmeasured ones unknown.
            if automatic and quality.get('passed') and verdict.get('checked') and not verdict.get('technical_error'):
                quality['automatic_audit']={'checked_at':now(),'input_key':key}
            from .review_autonomy import record_evidence, completed_confirmed_repair
            record_evidence(quality, review, product, fresh_rules, fresh_facts, answer)
            if autonomous and draft:
                completed_confirmed_repair(review, answer, quality, draft.quality or {})
            if replacement:
                quality['automatic_repair']={**replacement[1]['automatic_repair'],
                    'previous_issues':defects,'historical_reference':was_published}
            if not was_published and draft:
                draft.quality={**(draft.quality or {}),**quality}
                review.status='manual_review' if review.manual or not quality['passed'] else 'draft_ready'
            tid=''
            if (quality['passed'] and not quality.get('text_issues') and verdict.get('checked') is True
                    and verdict.get('passed') is True and not verdict.get('technical_error') and not verdict.get('issues')):
                proof=SimpleNamespace(text=answer,quality=quality,id=rid)
                if draft and not was_published and draft.text == answer:
                    # The normal draft object carries the current owner-edit
                    # candidate revision; confirmation is saved transactionally.
                    proof=draft
                approved=remember_template(db,review,product,rules,facts,proof)
                from .verified_reply_library import remember,text_id
                if not approved:
                    # Risk/manual replies can be retained as verified references;
                    # never confer approval on another customer automatically.
                    remember(db,key,'reference',answer,verdict,source=rid,marketplace=review.marketplace)
                tid=text_id(answer)
            audit_record=db.get(ReviewLibraryAuditRow,(job_id,rid))
            if tid and live_minion:
                if audit_record is None:
                    audit_record = ReviewLibraryAuditRow(job_id=job_id, review_id=rid)
                    db.add(audit_record)
                audit_record.status = 'ready_to_deliver'
                audit_record.input_key, audit_record.template_id = key, tid
                audit_record.verification_progress = {'_minion_revision': draft.revision}
                audit_record.issues = []
                audit_record.updated_at = now()
            elif (verdict.get('group_progress') or verdict.get('technical_error')) and not verdict.get('passed'):
                if audit_record is None:
                    audit_record=ReviewLibraryAuditRow(job_id=job_id,review_id=rid,status='retry')
                    db.add(audit_record)
                audit_record.verification_progress=verdict
                if live_minion:
                    audit_record.verification_progress={**verdict, '_minion_revision':draft.revision}
            elif audit_record is not None:
                audit_record.verification_progress=None
            db.commit()
            if tid and not was_published and draft and not live_minion:
                from .scheduled_publication import handoff_verified_draft
                handoff_verified_draft(db, review, draft)
            return {'status':('verified_reference' if was_published and replacement else 'verified') if tid else 'retry' if technical_check(quality) else
                'technical_attention' if verdict.get('technical_error') and verdict.get('failure_code')=='retry_exhausted' else
                'blocked' if verdict.get('technical_error') else 'attention',
                'input_key':key,'template_id':tid,'issues':quality.get('issues',[]),'continuation':bool(verdict.get('continuation')),
                'failure_code':verdict.get('failure_code'),
                'auto_repaired':bool(replacement and not was_published),'template_reused':template_reused}
    return await exclusive_generation(rid,verify,session_factory)


def selfcheck(db,job_id,stages):
    """Exercise the real read path in each audited market without sending replies."""
    from .verified_reply_library import statistics,text_id
    from .template_integrity import not_deleted
    from .db import VerifiedReplyText
    from .learned_reply_templates import load_template,context_key
    from .owner_reply_rules import matching_owner_rules
    from .services import assess_reply,review_verified_facts
    from .rule_execution import verification_key
    if any(row.id!=text_id(row.text) for row in db.scalars(select(VerifiedReplyText))):
        raise ValueError('Нарушена целостность библиотеки шаблонов')
    results=[]
    for stage in stages:
        audit_row=db.scalar(select(ReviewLibraryAuditRow).join(Review,Review.id==ReviewLibraryAuditRow.review_id)
            .where(ReviewLibraryAuditRow.job_id==job_id,ReviewLibraryAuditRow.status.in_(('verified','verified_reference')),
                not_deleted(ReviewLibraryAuditRow.template_id),
                Review.wb_account_id==stage['account_id'],Review.marketplace==stage['marketplace'])
            .order_by(ReviewLibraryAuditRow.review_id).limit(1))
        if not audit_row:
            results.append({'marketplace':stage['marketplace'],'store':stage['account_id'],'status':'no_approved_replies'})
            continue
        rid=audit_row.review_id
        review=db.get(Review,rid);product=db.get(Product,review.product_id)
        draft=db.scalar(select(Draft).where(Draft.review_id==rid))
        answer=review.existing_answer if published(review) else draft.text if draft else ''
        if audit_row.status=='verified_reference':
            from .db import VerifiedReplyContext
            from .verified_reply_library import render
            context=db.scalar(select(VerifiedReplyContext).where(VerifiedReplyContext.template_id==audit_row.template_id,
                VerifiedReplyContext.source_review_id==rid).order_by(VerifiedReplyContext.verified_at.desc()).limit(1))
            if not context:raise ValueError('Нет доказательства проверки исправленного образца')
            answer=render(db.get(VerifiedReplyText,audit_row.template_id).text,context.presentation)
        rules=matching_owner_rules(db,product);facts=review_verified_facts(db,review,product,rules)
        if context_key(review,product,rules,facts):
            loaded=load_template(db,review,product,rules,facts,
                lambda value:assess_reply(review,product,value,facts),exact_answer=answer)
            if not loaded:
                if audit_row.input_key != verification_key(answer, review, product, rules, facts):
                    results.append({'marketplace': stage['marketplace'], 'store': stage['account_id'],
                                    'status': 'context_changed', 'sample': rid})
                    continue
                raise ValueError('Проверенный ответ больше не доступен в актуальном контексте: '+stage['marketplace'])
            # A changed policy must never reuse an old approval.
            if load_template(db,review,product,[*rules,'Контроль: другое правило'],facts,
                    lambda value:{'passed':True},exact_answer=answer):
                raise ValueError('Нарушена изоляция правил шаблона')
        results.append({'marketplace':stage['marketplace'],'store':stage['account_id'],'status':'passed' if context_key(review,product,rules,facts) else 'reference_only','sample':rid})
    schedule=setting(db,'automation_schedule',{})
    # An audit validates the library; it never pauses or authorizes sending.
    # Report the actual owner schedule and independent publication gates.
    from .scheduled_publication import blocked_reason
    publication_disabled = not (schedule.get('enabled') and schedule.get('publication_enabled')
                                and not blocked_reason(db, schedule))
    return {'markets':results,'library':statistics(db),'checked_at':now(),'publication_disabled':publication_disabled}


async def step(job_id,session_factory=Session,limit=40,seconds=25):
    from .rule_change_recheck import policy_version
    from .rule_retry import retry_delay,verification_failure
    from .generation_control import GenerationBusy
    from .queue_policy import ready_fresh_reviews
    started=time.monotonic();retried=False
    with session_factory() as db:
        fresh_waiting=ready_fresh_reviews(db)
    if not fresh_waiting:
        await sweep_templates(job_id,session_factory)
    for iteration in range(limit):
        with session_factory() as db:
            job=db.get(Job,job_id)
            if job.cancel_requested:job.status='cancelled';db.commit();return
            state=dict(job.result or {})
            if 'policy_rewind_stage' in state:
                state['stage']=min(state.get('stage',0),state.pop('policy_rewind_stage'))
                job.result=state;db.commit()
            if state['policy_version']!=policy_version(db):
                job.status='failed';job.result={**state,'message':'Правила изменены. Нужен новый полный проход; старые шаблоны не одобряют новые правила.'};db.commit();return
            stages=[dict(s) for s in state['stages']];index=state['stage']
            if index>=len(stages):
                unfinished=next((i for i,s in enumerate(stages) if not s.get('scan_finished') and not s.get('completed_at')),None)
                if state.get('fair_markets') and unfinished is not None:
                    state.update(stage=unfinished,account_id=stages[unfinished]['account_id'],retry_at=0)
                    job.status,job.result='queued',state;db.commit();return
                waiting=db.execute(select(Review.wb_account_id,func.min(ReviewLibraryAuditRow.retry_at),func.count())
                    .join(ReviewLibraryAuditRow,ReviewLibraryAuditRow.review_id==Review.id).where(
                        ReviewLibraryAuditRow.job_id==job_id,ReviewLibraryAuditRow.status.in_(('retry','blocked')))
                    .group_by(Review.wb_account_id)).all()
                if waiting:
                    account,earliest,_=min(waiting,key=lambda row:row[1])
                    resume=next(i for i,s in enumerate(stages) if s['account_id']==account)
                    state.update(stage=resume,account_id=account,deferred=sum(row[2] for row in waiting),retry_at=max(time.time()+1,earliest),
                        message='Ожидаем повторной проверки сохранённых текстов; новые отзывы и выгрузка продолжаются независимо.')
                    job.status,job.result='queued',state;db.commit();return
                from .verified_reply_library import statistics
                checks=selfcheck(db,job_id,stages)
                state.update(selfcheck=checks,library=statistics(db),completed_at=now(),message='Все площадки проверены. Действуют текущие настройки автоматизации владельца.')
                job.status,job.progress,job.result='completed',100,state
                set_setting(db,MAINTENANCE,False)
                db.commit();return
            stage=stages[index]
            pending=select(ReviewLibraryAuditRow).join(Review,Review.id==ReviewLibraryAuditRow.review_id).where(
                ReviewLibraryAuditRow.job_id==job_id,ReviewLibraryAuditRow.status.in_(('retry','blocked')),
                Review.wb_account_id==stage['account_id'],Review.marketplace==stage['marketplace'])
            # Persist lane fairness across slices: a long retry must not use
            # every slice while new reviews in the same market remain.
            recorded=select(ReviewLibraryAuditRow.review_id).where(ReviewLibraryAuditRow.job_id==job_id,
                ReviewLibraryAuditRow.review_id==Review.id).exists()
            new_rid=db.scalar(select(Review.id).where(
                Review.wb_account_id==stage['account_id'],Review.marketplace==stage['marketplace'],
                Review.id>stage['cursor'],Review.id<=stage['last_id'],
                Review.received_at<=state.get('archive_received_before',job.created_at),
                ~recorded).order_by(Review.id).limit(1))
            due=db.scalar(pending.where(ReviewLibraryAuditRow.retry_at<=time.time())
                .order_by(ReviewLibraryAuditRow.retry_at,ReviewLibraryAuditRow.review_id).limit(1)) if (
                    not retried and (state.get('last_lane')!='retry' or not new_rid)) else None
            from_retry=due is not None
            rid=due.review_id if due else new_rid
            if not rid:
                stage['scan_finished']=True
                remaining=db.scalar(select(func.count()).select_from(pending.subquery())) or 0
                if remaining:
                    state.update(stages=stages,stage=index+1,retry_at=0,
                        account_id=stages[index+1]['account_id'] if index+1<len(stages) else stage['account_id'],
                        message=f"{stage['marketplace']}: ожидают повтора {remaining}. Продолжаем следующую площадку.")
                    job.result=state;db.commit();continue
                stage['completed_at']=now();state.update(stages=stages,stage=index+1,retry_at=0,
                    account_id=stages[index+1]['account_id'] if index+1<len(stages) else stage['account_id'])
                job.result=state;db.commit();continue
        if from_retry:retried=True
        try:outcome=await inspect_review(job_id,rid,session_factory)
        except asyncio.CancelledError:raise
        except GenerationBusy:
            outcome={'status':'retry','failure_code':'generation_busy',
                'issues':['Ответ ещё готовится; проверка повторится после освобождения записи']}
        except Exception as exc:
            failure=verification_failure(exc)
            outcome={'status':'retry' if failure['retryable'] else 'blocked','issues':[failure['reason']],
                'failure_code':failure['failure_code']}
        with session_factory() as db:
            job=db.get(Job,job_id)
            if job.cancel_requested:job.status='cancelled';db.commit();return
            state=dict(job.result or {});stages=[dict(s) for s in state['stages']];stage=stages[state['stage']]
            row=db.get(ReviewLibraryAuditRow,(job_id,rid))
            if row is None:row=ReviewLibraryAuditRow(job_id=job_id,review_id=rid);db.add(row)
            final_before=row.status not in (None,'retry','blocked')
            row.status=outcome['status'];row.attempts=(row.attempts or 0)+1
            row.input_key=outcome.get('input_key','');row.template_id=outcome.get('template_id','')
            row.issues=outcome.get('issues',[]);row.updated_at=now()
            learn_case = row.status=='attention'
            if not from_retry:stage['cursor']=rid
            if outcome['status'] in ('retry','blocked'):
                delay=(outcome.get('deferred_seconds') or
                       (0 if outcome.get('continuation') else retry_delay(row.attempts)
                        if outcome['status']=='retry' else 3600))
                row.retry_at=time.time()+delay
                state.update(current_review=rid,detail='; '.join(row.issues)[:500])
            else:
                row.retry_at=0
                if not final_before:
                    for target in (stage,state):
                        target['checked']=target.get('checked',0)+1
                        field='verified' if outcome['status'] in ('verified','verified_reference') else 'technical' if outcome['status']=='technical_attention' else 'attention'
                        target[field]=target.get(field,0)+1
                        if outcome['status']=='verified_reference':target['corrected_references']=target.get('corrected_references',0)+1
                        if outcome.get('auto_repaired'):target['auto_repaired']=target.get('auto_repaired',0)+1
                        if outcome.get('template_reused'):target['template_reused']=target.get('template_reused',0)+1
                state.update(current_review='',detail='')
            db.flush()
            deferred=db.scalar(select(func.count()).select_from(ReviewLibraryAuditRow).where(
                ReviewLibraryAuditRow.job_id==job_id,ReviewLibraryAuditRow.status.in_(('retry','blocked')))) or 0
            state.update(stages=stages,retry_at=0,deferred=deferred,last_lane='retry' if from_retry else 'new',last_progress_at=now(),
                message=f"{stage['marketplace']}: проверено {stage['checked']} из {stage['total']}, подтверждено {stage['verified']}, требуют внимания {stage['attention']}, ожидают повтора {deferred}")
            job.progress=min(99,round(state['checked']*100/max(1,state['total'])))
            # A current check cannot be interrupted safely. Finish one durable
            # row, then hand the same single model lane back to ready live work.
            yielding=ready_fresh_reviews(db) or time.monotonic()-started>=seconds or iteration==limit-1
            if yielding and state.get('fair_markets') and stages:
                next_index=(state['stage']+1)%len(stages)
                state.update(stage=next_index,account_id=stages[next_index]['account_id'])
            job.result=state;job.status='queued' if yielding else 'running';db.commit()
        if learn_case:
            # Keep policy learning after the result commit: its scoped audit
            # invalidation must not be overwritten by the older in-memory state.
            with session_factory() as db:
                from .library_workspace import suggest_case_rule
                row=db.get(ReviewLibraryAuditRow,(job_id,rid))
                suggest_case_rule(db,row,db.get(Review,rid))
                db.commit()
        if yielding:return
    with session_factory() as db:
        job=db.get(Job,job_id)
        if job.status=='running':job.status='queued';db.commit()


async def sweep_templates(job_id,session_factory=Session,limit=24,seconds=4):
    """Independent local lane: slow model reviews never hide proven matches.

    Never advances the model cursor or records unmatched rows. A separate cursor
    and row key ensure that resuming a scan cannot lose or count a review twice.
    """
    from .rule_change_recheck import policy_version
    from .generation_control import GenerationBusy
    started=time.monotonic()
    with session_factory() as db:
        job=db.get(Job,job_id)
        if not job or job.cancel_requested or job.status not in ('queued','running'):return
        state=job.result or {}
        if state.get('policy_version')!=policy_version(db) or state['stage']>=len(state['stages']):return
        index=state['stage'];stage=state['stages'][index]
        saved=(state.get('template_scans') or {}).get(str(index)) or (state if state.get('template_stage')==index else {})
        cursor=saved.get('template_cursor','')
        from .db import VerifiedReplyContext
        size=db.scalar(select(func.count()).select_from(VerifiedReplyContext)) or 0
        if saved.get('template_done'):
            if saved.get('template_library_size')==size:return
            cursor=''
        recorded=select(ReviewLibraryAuditRow.review_id).where(
            ReviewLibraryAuditRow.job_id==job_id,ReviewLibraryAuditRow.review_id==Review.id).exists()
        ids=list(db.scalars(select(Review.id).where(Review.wb_account_id==stage['account_id'],
            Review.marketplace==stage['marketplace'],Review.id>cursor,Review.id<=stage['last_id'],
            Review.received_at<=state.get('archive_received_before',job.created_at),
            ~recorded).order_by(Review.id).limit(limit)))
    last=cursor
    for rid in ids:
        try:outcome=await inspect_review(job_id,rid,session_factory,templates_only=True)
        except GenerationBusy:break
        # A local probe is best-effort; the durable normal lane owns errors.
        except Exception:break
        with session_factory() as db:
            job=db.scalar(select(Job).where(Job.id==job_id).with_for_update())
            if job.cancel_requested or (job.result or {}).get('stage')!=index:return
            if outcome.get('template_reused') and outcome['status'] in ('verified','verified_reference'):
                row=db.get(ReviewLibraryAuditRow,(job_id,rid))
                if row is None:
                    db.add(ReviewLibraryAuditRow(job_id=job_id,review_id=rid,status=outcome['status'],
                        attempts=1,retry_at=0,issues=[],input_key=outcome['input_key'],
                        template_id=outcome['template_id']))
                    fresh=dict(job.result);stages=[dict(s) for s in fresh['stages']]
                    for target in (fresh,stages[index]):
                        for key in ('checked','verified','template_reused'):target[key]=target.get(key,0)+1
                        if outcome['status']=='verified_reference':target['corrected_references']=target.get('corrected_references',0)+1
                        if outcome.get('auto_repaired'):target['auto_repaired']=target.get('auto_repaired',0)+1
                    job.result={**fresh,'stages':stages,'last_progress_at':now()}
            last=rid
            job.result={**job.result,'template_stage':index,'template_cursor':last,
                'template_done':False,'template_library_size':size,
                'template_scans':{**(job.result.get('template_scans') or {}),str(index):{
                    'template_cursor':last,'template_done':False,'template_library_size':size}}}
            db.commit()
        if time.monotonic()-started>=seconds:return
    if len(ids)<limit and (not ids or last==ids[-1]):
        with session_factory() as db:
            job=db.get(Job,job_id)
            if (job.result or {}).get('stage')==index:
                job.result={**job.result,'template_stage':index,'template_done':True,
                    'template_library_size':size,'template_cursor':last,
                    'template_scans':{**(job.result.get('template_scans') or {}),str(index):{
                        'template_cursor':last,'template_done':True,'template_library_size':size}}}
                db.commit()


async def reuse_pending_templates(job_id,session_factory=Session):
    """Bounded upgrade pass with worker stopped; never starts a model check."""
    from .generation_control import GenerationBusy
    with session_factory() as db:
        job=db.get(Job,job_id)
        if not job or job.cancel_requested or job.status not in ('queued','running'):return {'reused':0}
        state=job.result or {}
        if state['stage']>=len(state['stages']):return {'reused':0}
        stage=state['stages'][state['stage']]
        ids=list(db.scalars(select(ReviewLibraryAuditRow.review_id).join(Review,Review.id==ReviewLibraryAuditRow.review_id)
            .where(ReviewLibraryAuditRow.job_id==job_id,ReviewLibraryAuditRow.status.in_(('retry','blocked')),
                Review.wb_account_id==stage['account_id'],Review.marketplace==stage['marketplace'])
            .order_by(ReviewLibraryAuditRow.review_id).limit(500)))
    reused=0
    for rid in ids:
        try:outcome=await inspect_review(job_id,rid,session_factory,templates_only=True)
        except GenerationBusy:continue
        if not outcome.get('template_reused') or outcome['status'] not in ('verified','verified_reference'):continue
        with session_factory() as db:
            job=db.get(Job,job_id);row=db.get(ReviewLibraryAuditRow,(job_id,rid))
            if job.cancel_requested:return {'reused':reused}
            if row.status not in ('retry','blocked'):continue
            state=dict(job.result or {});stages=[dict(s) for s in state['stages']];stage=stages[state['stage']]
            row.status=outcome['status'];row.attempts+=1;row.retry_at=0;row.issues=[]
            row.input_key=outcome['input_key'];row.template_id=outcome['template_id'];row.updated_at=now()
            for target in (stage,state):
                for field in ('checked','verified','template_reused'):target[field]=target.get(field,0)+1
                if outcome['status']=='verified_reference':target['corrected_references']=target.get('corrected_references',0)+1
                if outcome.get('auto_repaired'):target['auto_repaired']=target.get('auto_repaired',0)+1
            db.flush()
            deferred=db.scalar(select(func.count()).select_from(ReviewLibraryAuditRow).where(
                ReviewLibraryAuditRow.job_id==job_id,ReviewLibraryAuditRow.status.in_(('retry','blocked')))) or 0
            state.update(stages=stages,deferred=deferred,retry_at=0,last_progress_at=now(),
                message=f"Применены проверенные шаблоны без повторной проверки: {state.get('template_reused',0)}")
            job.result=state;db.commit();reused+=1
    return {'reused':reused}


if __name__=='__main__':
    import json,sys
    with Session() as db:
        if '--start' in sys.argv:
            job=start(db);db.commit();print(job.id)
        if '--reuse-templates' in sys.argv:
            current=report(db)['job']
            db.rollback()
            if current:print(json.dumps(asyncio.run(reuse_pending_templates(current['id']))))
        print(json.dumps(report(db),ensure_ascii=False,default=str))
