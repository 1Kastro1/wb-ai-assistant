"""Test-mode application integration; never calls an external model/provider."""
import asyncio,hashlib,json,time
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import select
from app import services,editorial_trial as trial
from app.db import Session,Product,Review,Draft,Action,Publication,Job,VerifiedReplyContext,set_setting,setting
from app.safety import classify
from app.review_context import context_proof
from app.owner_reply_policy import fingerprint,semantic_rules
from app.rule_execution import select_rules,verification_key
from app.model_router import ModelRouter
from app.rule_check_plan import prepare

RULES=['Допустимые приветствия: «Здравствуйте!» или «Добрый день!». Подпись: «С уважением, Магазин ТЕСТ.». Обращайся на Вы.',
       'На продуктовую жалобу отвечай по конкретному товару, не придумывай причину или обещание.',
       'Если подтверждённой рекомендации нет, предложи написать продавцу в чате и уточнить конкретный недостающий факт.']
FACT={'kind':'instruction','source_type':'manufacturer','verification_status':'VERIFIED','source':'https://example.invalid/instruction','manufacturer_article':'T-1','text':'Для закрытия крышки совместите выступы с пазами. Затем равномерно нажмите на оба края. Не применяйте силу.'}
LID='Крышка закрывается только с третьей попытки.'
PRAISE='Вещи в ящике теперь лежат отдельно, удобно находить мелочи.'

def proof(r,p,rules,facts,text,partial=False):
    messages,payload,schema,groups=prepare(r,p,semantic_rules(select_rules(rules,r,p)[0]),facts,text,
        check_only=True,style_rules=rules,verify_context=True)
    n=len(groups);completed=[] if partial else list(range(n))
    return {'checked':not partial,'passed':not partial,'issues':['Проверка продолжается.'] if partial else [],
         'violations':[],'semantic_groups':n,'verified_groups':len(completed),'continuation':partial,
         'retryable':partial,'verification_method':'model','review_context_proof':context_proof(r,text),
         'fingerprint':fingerprint(rules),'group_progress':{'version':1,'completed':completed,'expires_at':time.time()+86400,
         'partition':hashlib.sha256(json.dumps([groups,messages[0],schema,payload],ensure_ascii=False).encode()).hexdigest(),
         'input':verification_key(text,r,p,rules,facts,'',ModelRouter().choose('OWNER_RULES'))}}

def populate(db,text=LID,rating=1,market='wb',test=True,flag=True):
    set_setting(db,'test_mode',test);set_setting(db,'editorial_action_cards_enabled',flag)
    p=Product(id='p',name='Синтетический органайзер',category='Тест',brand='TEST',part_number='T-1')
    db.add(p);db.flush()
    r=Review(id='r',wb_review_id='r',product_id='p',text=text,rating=rating,marketplace=market,**classify(text))
    db.add(r);db.commit();return p,r

def mock_generation(monkeypatch, facts, *, partial=False):
    choices=[]
    async def chat(*args,**kwargs):
        choices.append(True)
        raise AssertionError('owner-reviewed B is deterministic; no choice model call')
    monkeypatch.setattr(services.ollama,'chat',chat)
    monkeypatch.setattr(services.ollama,'reply_variants',AsyncMock(side_effect=AssertionError('unexpected free-form generation')))
    monkeypatch.setattr(services,'matching_owner_rules',lambda *a,**kw:RULES)
    monkeypatch.setattr('app.owner_reply_rules.matching_owner_rules',lambda *a,**kw:RULES)
    monkeypatch.setattr(services,'review_verified_facts',lambda *a,**kw:facts)
    async def checker(value,review,product,rules,actual_facts,*a,**kw):
        assert rules==RULES and actual_facts==facts
        assert kw['check_only'] is True and kw['require_review_context'] is True and kw['force_full_rule_model'] is True
        assert kw['group_limit']==1
        return value,proof(review,product,rules,facts,value,partial=partial)
    monkeypatch.setattr(services,'enforce_owner_rules',checker)
    monkeypatch.setattr('app.reply_supervisor.observe',AsyncMock())
    return choices

@pytest.mark.parametrize('text,rating,market,facts,action',[(LID,1,'wb',[],'seller_clarification'),
    (PRAISE,5,'ozon',[],'praise')])
def test_app_generation_exact_card_full_proof_is_preview_only(monkeypatch,text,rating,market,facts,action):
    choices=mock_generation(monkeypatch,facts)
    with Session() as db:
        p,r=populate(db,text,rating,market)
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        assert not choices and trial.draft_trial(d)
        marker=d.quality[trial.MARKER]
        assert marker['kind']=='card' and marker['action_type']==action and marker['choice']=='B'
        assert marker['status']=='machine_checked' and d.quality['passed']
        assert trial.full_card_proof(d.quality,r,p,RULES,facts,d.text)
        assert not d.quality.get('delivery_evidence_key') and r.status=='manual_review' and not r.is_answered
        assert d.model=='editorial-test-owner-reviewed-card-v1'
        assert d.quality['timing']['route']=='rules'
        source=marker['owner_reviewed_preview']
        assert source['kind']=='owner_reviewed_card_preview_v1' and source['text_sha256']==hashlib.sha256(d.text.encode()).hexdigest()
        assert source['catalog_id'] in {'closure-difficult-seller-chat-b','organizer-storage-praise-b'}
        with trial.scope(db,r):
            assert trial.exact_card(db,d,r,p,RULES,facts)
        assert not db.scalar(select(VerifiedReplyContext)) and not db.scalar(select(Publication))
        from app.bulk_publication import exclusion_reason,owner_review_reason
        from app.review_autonomy import delivery_issue
        from app.learned_reply_templates import remember_template
        assert exclusion_reason(db,r,d,RULES)=='not_ready' and owner_review_reason(db,r,d,RULES)=='not_ready'
        assert delivery_issue(r,p,d,RULES,facts,{})==trial.BLOCKED
        assert not remember_template(db,r,p,RULES,facts,d)
        with pytest.raises(ValueError,match='Экспериментальный'):
            services.propose_publish(db,[r.id])

def test_partial_is_durable_and_recheck_can_only_prove_exact_saved_card(monkeypatch):
    mock_generation(monkeypatch,[],partial=True)
    async def completed(value,r,p,rules,facts,*a,**kw):
        assert kw['check_only'] and kw['force_full_rule_model'] and kw['group_limit']==1
        return value,proof(r,p,rules,facts,value)
    with Session() as db:
        p,r=populate(db)
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        assert not d.quality['passed'] and d.quality[trial.MARKER]['status']=='review_required'
        assert d.quality['owner_rules']['continuation'] and not d.quality.get('delivery_evidence_key')
        job=db.scalar(select(Job).where(Job.kind=='draft_recheck'))
        assert job and job.result['target_revision']==d.revision
        monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',completed)
        assert asyncio.run(trial.recheck(db,r,d))
        assert d.quality['passed'] and d.quality[trial.MARKER]['status']=='machine_checked'
        assert not d.quality.get('delivery_evidence_key') and r.status=='manual_review'
        # A later policy/identity change cannot inherit the proof or reselect.
        p.part_number='T-2';db.commit()
        assert not asyncio.run(trial.recheck(db,r,d))
        assert not d.quality['passed'] and d.quality[trial.MARKER]['status']=='stale_or_disabled'

def test_mode_switch_edit_and_corrupt_marker_never_allow_publication(monkeypatch):
    mock_generation(monkeypatch,[])
    with Session() as db:
        p,r=populate(db)
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        services.edit_draft(db,d.id,d.text,d.revision,learn_preferences=False)
        db.refresh(d)
        assert trial.draft_trial(d) and not d.quality.get('delivery_evidence_key')
        services.edit_draft(db,d.id,d.text+' Хорошего дня.',d.revision,learn_preferences=False)
        db.refresh(d)
        assert trial.draft_trial(d)
        # Simulate corruption/loss of the marker while model/timing provenance survives.
        q=dict(d.quality);q.pop(trial.MARKER,None);d.quality=q;db.commit()
        assert trial.draft_trial(d)
        from app.bulk_publication import owner_review_reason
        assert owner_review_reason(db,r,d,RULES)=='not_ready'
        set_setting(db,'test_mode',False)
        set_setting(db,'editorial_action_cards_enabled',False)
        monkeypatch.setattr(services,'REAL_PUBLISH',True)
        monkeypatch.setattr('app.bulk_publication.owner_approved_item',lambda *a,**kw:True)
        async def forbidden(*args,**kwargs):pytest.fail('no egress')
        monkeypatch.setattr('app.integrations.guard.request',forbidden)
        db.add(Action(id='old',kind='publish',payload={'test_mode':False,'bulk_parent':'synthetic',
            'items':[{'review_id':r.id,'draft_id':d.id,'revision':d.revision,'text':d.text,'kind':'review','manual':False,'rating':r.rating}]}));db.commit()
        with pytest.raises(ValueError,match='Экспериментальный'):
            asyncio.run(services.confirm_action(db,'old',bulk_approval='synthetic'))
        db.rollback()
        assert db.get(Action,'old').status=='pending' and not db.scalar(select(Publication))

def test_default_and_live_mode_never_enable_trial():
    from app.review_editorial import enabled
    with Session() as db:
        p,r=populate(db,test=True,flag=False)
        assert not trial.enabled_for(db)
        with trial.scope(db,r):assert not enabled()
        set_setting(db,'test_mode',False);set_setting(db,'editorial_action_cards_enabled',True);db.commit()
        assert not trial.enabled_for(db)
        with trial.scope(db,r):assert not enabled()

def test_seller_route_wrong_scent_validator_preserves_ordinary_default():
    from app.reply_policy import semantic_reply_issues
    from app.review_context import review_details,buyer_message
    text='Заказывала один запах, пришел другой. Дома вскрыла и поняла.'
    with Session() as db:
        p,r=populate(db,text)
        assert 'wrong_scent' in review_details(buyer_message(r))
        answer='Здравствуйте! Спасибо за отзыв. Извините, что пришёл другой аромат. Если заказ уже получен, напишите нам в чат продавца, чтобы сверить полученный товар с заказом.'
        assert any('поддержку' in issue for issue in semantic_reply_issues(r,p,answer))
        with trial.scope(db,r):
            assert not any('поддержку' in issue for issue in semantic_reply_issues(r,p,answer))


def test_exact_proof_rejects_tampered_groups_input_and_metadata():
    from copy import deepcopy
    with Session() as db:
        p,r=populate(db)
        text='Здравствуйте! Спасибо за отзыв. Нам жаль, что закрывание крышки вызывает затруднения. Пожалуйста, напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. Так мы сможем разобраться в ситуации.\nС уважением, Магазин ТЕСТ.'
        rules=RULES+[('Проверяйте отдельно согласованность рекомендации с подтверждёнными характеристиками товара. '+str(i)+' ') * 24 for i in range(6)]
        actual=proof(r,p,rules,[],text)
        assert actual['semantic_groups']>1
        assert trial.full_card_proof({'owner_rules':actual},r,p,rules,[],text)
        for mutate in (
                lambda x:x.update(semantic_groups=1,verified_groups=1,group_progress={**x['group_progress'],'completed':[0]}),
                lambda x:x['group_progress'].update(partition='forged'),
                lambda x:x['group_progress'].update(input='stale'),
                lambda x:x['group_progress'].update(completed=[False]+x['group_progress']['completed'][1:]),
                lambda x:x.update(verification_method='local'),
                lambda x:x.update(continuation=True),
                lambda x:x.update(technical_error=True)):
            bad=deepcopy(actual);mutate(bad)
            assert not trial.full_card_proof({'owner_rules':bad},r,p,rules,[],text)
        assert not trial.full_card_proof({'owner_rules':actual},r,p,rules+[RULES[-1]],[],text)
        assert not trial.full_card_proof({'owner_rules':actual},r,p,rules,[FACT],text)
        assert not trial.full_card_proof({'owner_rules':actual},r,p,rules,[],text+' Удачи!')


def test_owner_setting_can_only_enable_explicit_test_mode(client,monkeypatch):
    assert client.get('/settings/editorial-action-cards').json()=={'enabled':False,'test_only':True,'publication_allowed':False}
    with Session() as db:
        set_setting(db,'test_mode',False);db.commit()
    assert client.patch('/settings/editorial-action-cards',json={'enabled':True}).status_code>=400
    with Session() as db:
        set_setting(db,'test_mode',True);db.commit()
    result=client.patch('/settings/editorial-action-cards',json={'enabled':True})
    assert result.status_code==200 and result.json()['enabled'] is True
    monkeypatch.setattr('app.main.REAL_PUBLISH',True)
    assert client.patch('/settings/modes',json={'safe_mode':False,'test_mode':False}).status_code==200
    assert client.get('/settings/editorial-action-cards').json()['enabled'] is False
    with Session() as db:
        assert setting(db,'editorial_action_cards_enabled',False) is False

def test_owner_reviewed_b_rejects_generic_praise_and_marker_tamper(monkeypatch):
    from app.review_action_cards import owner_reviewed_b_plan
    from app import editorial_trial as trial
    mock_generation(monkeypatch,[])
    with Session() as db:
        p,r=populate(db,PRAISE,5,'ozon')
        with trial.scope(db,r):
            assert owner_reviewed_b_plan(r,p,RULES,[])
            p.name='Синтетический ящик'
            assert owner_reviewed_b_plan(r,p,RULES,[]) is None
            p.name='Синтетический органайзер'
        db.commit()
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        with trial.scope(db,r):
            assert trial.exact_card(db,d,r,p,RULES,[])
            q=dict(d.quality);m=dict(q[trial.MARKER]);m['choice']='A';q[trial.MARKER]=m;d.quality=q
            assert not trial.exact_card(db,d,r,p,RULES,[])
            m['choice']='B';m.pop('owner_reviewed_preview');q[trial.MARKER]=m;d.quality=q
            assert not trial.exact_card(db,d,r,p,RULES,[])
            assert trial.draft_trial(d)
    # No production source metadata can be granted by this preview route.
    assert 'live_canary_source_v1' not in d.quality


def test_instruction_candidate_is_never_designated_owner_reviewed(monkeypatch):
    from app.review_action_cards import owner_reviewed_b_plan, prepare as prepare_card
    mock_generation(monkeypatch,[FACT])
    async def checker(value,r,p,rules,facts,*a,**kw):
        return value,proof(r,p,rules,facts,value)
    monkeypatch.setattr(services,'enforce_owner_rules',checker)
    with Session() as db:
        p,r=populate(db)
        with trial.scope(db,r):
            assert owner_reviewed_b_plan(r,p,RULES,[FACT]) is None
            assert prepare_card(r,p,RULES,[FACT])['action_type']=='verified_instruction'
        # The existing generator may use its verified product guidance or
        # ordinary model; neither establishes owner editorial approval.
        reply= ('Здравствуйте! Спасибо за отзыв. Нам жаль, что закрывание крышки вызывает затруднения. '
                'При закрывании совместите выступы с пазами, затем равномерно нажмите на оба края. '
                'Не прилагайте силу.\nС уважением, Магазин ТЕСТ.')
        monkeypatch.setattr(services.ollama,'reply_variants',AsyncMock(return_value=[reply]))
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        assert trial.draft_trial(d) and d.quality[trial.MARKER]['kind']=='preview'
        assert 'owner_reviewed_preview' not in d.quality[trial.MARKER]
        assert not d.quality['passed'] and not d.quality.get('delivery_evidence_key')
        assert r.status=='manual_review' and not r.is_answered
        assert not db.scalar(select(VerifiedReplyContext)) and not db.scalar(select(Publication))


@pytest.mark.parametrize('legacy',['pre331_chat','331_long_chat','pre331_instruction','prior_praise'])
def test_historical_owner_card_provenance_never_requalifies(monkeypatch,legacy):
    """The genuine prior catalog/scaffold markers cannot become current proof."""
    from app.review_action_cards import approved_variants
    from app.owner_reply_policy import context_constraints
    from app.learned_reply_templates import remember_template
    facts=[FACT] if legacy=='pre331_instruction' else []
    mock_generation(monkeypatch,facts)
    prefix='Спасибо за отзыв. Нам жаль, что закрывание крышки вызывает затруднения. '
    if legacy=='331_long_chat':
        prefix='Спасибо, что сообщили. Приносим извинения за неудобство при закрывании крышки. '
    if facts:
        entry={'id':'closure-difficult-instruction-b','title':'Трудно закрыть крышку — подтверждённая инструкция',
            'scope':'Только при совпадении всей жалобы и полной проверенной инструкции производителя для точного артикула товара. Если подтверждения нет, этот текст не используется.',
            'body':prefix+'При закрывании совместите выступы с пазами, затем равномерно нажмите на оба края. Не прилагайте силу.'}
    elif legacy=='prior_praise':
        entry={'id':'organizer-storage-praise-b','title':'Положительный отзыв — удобное хранение',
            'scope':'Только при совпадении обеих конкретных похвал об организации хранения и лёгком поиске вещей; товар подтверждён как органайзер.',
            'body':'Благодарим за отзыв! Здорово, когда нужные вещи легко находить. Рады, что органайзер пригодился!'}
    else:
        entry={'id':'closure-difficult-seller-chat-b','title':'Трудно закрыть крышку — уточнение у продавца',
            'scope':'Только когда подтверждённой рекомендации нет, и покупатель ещё не сообщил, остаётся ли крышка закрытой после успешной попытки.',
            'body':prefix+'Пожалуйста, напишите нам в чат продавца и уточните, остаётся ли крышка закрытой после удачной попытки. Так мы сможем разобраться в ситуации.'}
    def digest(value):
        return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
    with Session() as db:
        p,r=populate(db,PRAISE,5,'ozon') if legacy=='prior_praise' else populate(db)
        with trial.scope(db,r):
            old=approved_variants(r,p,RULES,facts)
            assert old
            if legacy=='331_long_chat':
                a,b=old['candidates']['A'],old['candidates']['B']
                old['candidates']={'A':b,'B':a}
            style=context_constraints(RULES,r)
            assert old['candidates']['B']==style['greeting']+' '+entry['body']+'\n'+style['signature']
            old['scaffold']['input_sha256']=digest([
                {k:verification_key(answer,r,p,RULES,facts) for k,answer in old['candidates'].items()},
                r.sections or {},style,old['candidates']])
            answer=old['candidates']['B']
            old['owner_reviewed_preview']={'kind':'owner_reviewed_card_preview_v1','catalog_id':entry['id'],
                'catalog_sha256':digest(entry),'scaffold_sha256':digest(old['scaffold']),
                'text_sha256':hashlib.sha256(answer.encode()).hexdigest()}
            marker=trial.marker(r,p,RULES,facts,answer,old,'B')
            marker['status']='machine_checked'
            d=Draft(id='legacy',review_id=r.id,text=answer,original=answer,model='editorial-test-owner-reviewed-card-v1',
                quality={'passed':True,trial.MARKER:marker,'owner_rules':proof(r,p,RULES,facts,answer)})
            db.add(d);db.commit()
            assert trial.draft_trial(d)
            assert not trial.exact_card(db,d,r,p,RULES,facts)
            assert not remember_template(db,r,p,RULES,facts,d)
        assert not asyncio.run(trial.recheck(db,r,d))
        db.refresh(d)
        assert d.quality[trial.MARKER]['status']=='stale_or_disabled' and not d.quality['passed']
        assert d.text==answer and trial.draft_trial(d)
        assert not db.scalar(select(VerifiedReplyContext)) and not db.scalar(select(Action)) and not db.scalar(select(Publication))
        with pytest.raises(ValueError):
            services.propose_publish(db,[r.id])
