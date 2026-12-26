"""Independent exact integration safety/contact tests, synthetic no egress."""
import asyncio
from types import SimpleNamespace
import pytest
from sqlalchemy import select
from app import services,editorial_trial as trial
from app.db import Session,Product,Review,Draft,Action,Publication,VerifiedReplyContext,set_setting,setting
from app.review_editorial import editorial_issues,contact_route
from app.safety import classify
from test_editorial_trial_integration import RULES,FACT,LID,PRAISE,populate,mock_generation,proof

def test_opt_out_during_initial_checker_never_retains_machine_checked(monkeypatch):
    mock_generation(monkeypatch,[])
    with Session() as db:
        p,r=populate(db)
        async def checker(value,review,product,rules,facts,*a,**kw):
            # Simulate settings changing at the exact model awaited boundary.
            set_setting(db,'test_mode',False)
            set_setting(db,'editorial_action_cards_enabled',False)
            db.commit()
            return value,proof(review,product,rules,facts,value)
        monkeypatch.setattr(services,'enforce_owner_rules',checker)
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        assert not trial.enabled_for(db) and trial.draft_trial(d)
        assert not d.quality.get('delivery_evidence_key') and r.status=='manual_review' and not r.is_answered
        assert d.quality['passed'] is False
        assert d.quality[trial.MARKER]['status']=='stale_or_disabled'

@pytest.mark.parametrize('case',['legacy_declined_generic','unmatched_compound'])
def test_declined_legacy_choice_and_unapproved_preview_are_quarantined_even_if_checker_passes(monkeypatch,case):
    from unittest.mock import AsyncMock
    from app import review_action_cards as cards
    choices=mock_generation(monkeypatch,[])
    async def checker(value,r,p,rules,facts,*a,**kw):return value,proof(r,p,rules,facts,value)
    monkeypatch.setattr(services,'enforce_owner_rules',checker)
    with Session() as db:
        if case=='legacy_declined_generic':
            # This generic storage container can match the old editorial choice
            # card, but not the exact owner-reviewed organizer B wording.
            p,r=populate(db,PRAISE,5,'ozon')
            p.name='Синтетический ящик';db.commit()
            with trial.scope(db,r):
                plan=cards.prepare(r,p,RULES,[])
                assert plan and cards.owner_reviewed_b_plan(r,p,RULES,[]) is None
                decline=AsyncMock(return_value='{"choice":"REVIEW"}')
                assert asyncio.run(cards.choose(plan,decline,r,p,RULES,[]))==(None,'REVIEW')
                decline.assert_awaited_once()
            # The legacy helper actually declined; the runtime uses ordinary
            # local preparation here, never a choice or owner-approved card.
            writer=services.ollama.reply_variants
            expected=None
        else:
            # A compound complaint does not match an exact B or legacy card.
            # The ordinary writer is still allowed to prepare a test preview.
            text='После раскрытия внутренний край цепляется за пальцы. Перегородки переставлять неудобно.'
            expected='Здравствуйте! Сожалеем, что при использовании органайзера внутренний край цепляется за пальцы, а переставлять перегородки неудобно. Спасибо, что сообщили об этих замечаниях.\nС уважением, Магазин ТЕСТ.'
            p,r=populate(db,text,2,'wb')
            with trial.scope(db,r):
                assert cards.prepare(r,p,RULES,[]) is None and cards.owner_reviewed_b_plan(r,p,RULES,[]) is None
            writer=AsyncMock(return_value=[expected])
            repair=AsyncMock(return_value=expected)
            monkeypatch.setattr(services.ollama,'reply_variants',writer)
            monkeypatch.setattr(services.ollama,'chat',repair)
            assert services.assess_reply(r,p,expected,[])['passed'], services.assess_reply(r,p,expected,[])['issues']
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        if expected is None:
            writer.assert_not_awaited()
        else:
            writer.assert_awaited_once()
            assert d.text==expected
            for call in repair.call_args_list:
                schema=call.kwargs.get('schema') if 'schema' in call.kwargs else call.args[1] if len(call.args)>1 else None
                assert not (isinstance(schema,dict) and 'choice' in schema.get('properties',{}))
        assert not choices and trial.draft_trial(d) and d.quality[trial.MARKER]['kind']=='preview'
        assert d.model.startswith('editorial-test-preview')
        assert 'owner_reviewed_preview' not in d.quality[trial.MARKER]
        assert d.quality['owner_rules']['passed'] is True
        assert d.quality['passed'] is False and not d.quality.get('delivery_evidence_key')
        assert r.status=='manual_review' and not r.is_answered
        assert not db.scalar(select(VerifiedReplyContext)) and not db.scalar(select(Publication))
        set_setting(db,'test_mode',False);set_setting(db,'editorial_action_cards_enabled',False);db.commit()
        services.edit_draft(db,d.id,d.text+' Хорошего дня.',d.revision,actor_id='owner',learn_preferences=False)
        db.refresh(d)
        assert trial.draft_trial(d) and not d.quality.get('delivery_evidence_key')
        with pytest.raises(ValueError,match='Экспериментальный'):services.propose_publish(db,[r.id])
        assert not db.scalar(select(Publication))

@pytest.mark.parametrize('which',['marker-only','timing-only','model-only','corrupt-marker'])
def test_all_provenance_forms_block_publication_and_library(which,monkeypatch):
    mock_generation(monkeypatch,[])
    with Session() as db:
        p,r=populate(db)
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        q=dict(d.quality)
        if which in ('timing-only','model-only'):q.pop(trial.MARKER,None)
        if which in ('model-only','marker-only','corrupt-marker'):q.pop('timing',None)
        if which in ('marker-only','timing-only','corrupt-marker'):d.model='ordinary-model'
        if which=='corrupt-marker':q[trial.MARKER]='bad'
        d.quality=q;db.commit()
        set_setting(db,'test_mode',False);set_setting(db,'editorial_action_cards_enabled',False);db.commit()
        assert trial.draft_trial(d)
        from app.bulk_publication import exclusion_reason,owner_review_reason
        from app.review_autonomy import delivery_issue
        from app.learned_reply_templates import remember_template
        from app.scheduled_publication import eligibility_reason
        assert exclusion_reason(db,r,d,RULES)=='not_ready' and owner_review_reason(db,r,d,RULES)=='not_ready'
        assert delivery_issue(r,p,d,RULES,[],{})==trial.BLOCKED and eligibility_reason(db,r,d,{})==trial.BLOCKED
        assert not remember_template(db,r,p,RULES,[],d)
        with pytest.raises(ValueError,match='Экспериментальный'):services.propose_publish(db,[r.id])
        async def forbidden(*args,**kwargs):pytest.fail('no egress')
        monkeypatch.setattr('app.integrations.guard.request',forbidden)
        monkeypatch.setattr(services,'REAL_PUBLISH',True)
        db.add(Action(id='old',kind='publish',payload={'test_mode':False,'items':[{'review_id':r.id,'draft_id':d.id,'revision':d.revision,'text':d.text,'kind':'review','manual':False,'rating':r.rating}]}));db.commit()
        with pytest.raises(ValueError,match='Экспериментальный'):asyncio.run(services.confirm_action(db,'old'))
        db.rollback()
        assert not db.scalar(select(Publication))

def test_product_receipt_generic_support_does_not_override_seller_preference():
    text='Заказывала один запах, пришел другой. Дома вскрыла и поняла.'
    with Session() as db:
        p,r=populate(db,text)
        with trial.scope(db,r):
            assert contact_route(r)=='seller'
            answer='Здравствуйте! Спасибо за отзыв. Извините, что пришёл другой аромат. Обратитесь в официальную поддержку маркетплейса.'
            assert any('поддержку' in issue for issue in editorial_issues(r,p,answer,[]))

def test_genuine_account_platform_route_not_blocked_by_editorial_support_filter():
    text='В приложении маркетплейса не могу войти в личный кабинет.'
    with Session() as db:
        p,r=populate(db,text)
        with trial.scope(db,r):
            assert contact_route(r)=='platform'
            answer='Здравствуйте! Спасибо за отзыв. Нам жаль, что возникли трудности со входом. Обратитесь в официальную поддержку маркетплейса для проверки доступа к личному кабинету.'
            assert not any('поддержку' in issue for issue in editorial_issues(r,p,answer,[]))

def test_wrong_scent_seller_contact_requires_specific_purpose():
    from app.review_editorial import seller_chat_for_receipt
    from app.reply_policy import analyze_customer_message
    text='Заказывала один запах, пришел другой. Дома вскрыла и поняла.'
    analysis=analyze_customer_message(text,1)
    generic='Напишите продавцу в чат.'
    targeted='Напишите нам в чат продавца, чтобы сверить полученный товар с заказом.'
    assert not seller_chat_for_receipt(generic,analysis)
    assert seller_chat_for_receipt(targeted,analysis)

def test_regenerate_after_opt_out_never_erases_trial_marker(monkeypatch):
    from unittest.mock import AsyncMock
    mock_generation(monkeypatch,[])
    with Session() as db:
        p,r=populate(db)
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        old=d.text
        set_setting(db,'test_mode',False);set_setting(db,'editorial_action_cards_enabled',False);db.commit()
        alternate='Здравствуйте! Благодарим за обратную связь. Извините за трудности при закрывании крышки. Напишите продавцу в чат и уточните её состояние после удачной попытки.\nС уважением, Магазин ТЕСТ.'
        monkeypatch.setattr(services.ollama,'reply_variants',AsyncMock(return_value=[alternate]))
        monkeypatch.setattr(services.ollama,'chat',AsyncMock(return_value=alternate))
        async def checker(value,review,product,rules,facts,*a,**kw):return value,proof(review,product,rules,facts,value)
        monkeypatch.setattr(services,'enforce_owner_rules',checker)
        asyncio.run(services.generate_draft(db,r.id,instruction='Ответьте по-другому.'))
        db.refresh(d)
        assert d.text!=old and trial.draft_trial(d) and d.quality[trial.MARKER]['kind']=='preview'
        assert d.quality['passed'] is False and not d.quality.get('delivery_evidence_key')
        assert r.status=='manual_review' and not db.scalar(select(VerifiedReplyContext))
        with pytest.raises(ValueError,match='Экспериментальный'):services.propose_publish(db,[r.id])


def test_recheck_opt_out_and_edit_never_overwrite_recent_owner_edit(monkeypatch):
    mock_generation(monkeypatch,[],partial=True)
    with Session() as db:
        p,r=populate(db)
        asyncio.run(services.generate_draft(db,r.id,skip_existing=True))
        d=db.scalar(select(Draft))
        edited=d.text+' Хорошего дня.'
        async def checker(value,review,product,rules,facts,*a,**kw):
            decision=proof(review,product,rules,facts,value)
            services.edit_draft(db,d.id,edited,d.revision,learn_preferences=False)
            set_setting(db,'test_mode',False);set_setting(db,'editorial_action_cards_enabled',False);db.commit()
            return value,decision
        monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',checker)
        assert not asyncio.run(trial.recheck(db,r,d))
        db.refresh(d)
        assert d.text==edited and d.quality['passed'] is False
        assert trial.draft_trial(d) and not d.quality.get('delivery_evidence_key')


@pytest.mark.parametrize('first',['enable','off'])
def test_concurrent_mode_and_opt_in_are_serialized(first,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event,current_thread
    from app import main
    monkeypatch.setattr(main,'REAL_PUBLISH',True)
    with Session() as db:
        set_setting(db,'test_mode',True);db.commit()  # flag deliberately absent
    locked=Event();release=Event();second_started=Event()
    actual=trial.locked_mode_values
    def synchronized(db):
        value=actual(db)
        if current_thread().name.startswith('first'):
            locked.set();assert release.wait(5)
        return value
    monkeypatch.setattr(trial,'locked_mode_values',synchronized)
    def run(which,second=False):
        with Session() as db:
            if second:second_started.set()
            try:
                if which=='enable':main.editorial_cards_toggle(main.AssistantEnabled(enabled=True),{'role':'owner'},db)
                else:main.modes(main.Modes(safe_mode=False,test_mode=False),{'role':'owner'},db)
                return True
            except ValueError:
                return False
    with ThreadPoolExecutor(max_workers=1,thread_name_prefix='first') as a, ThreadPoolExecutor(max_workers=1,thread_name_prefix='second') as b:
        f1=a.submit(run,first); assert locked.wait(5)
        f2=b.submit(run,'off' if first=='enable' else 'enable',True);assert second_started.wait(5)
        try:assert not f2.done()
        finally:release.set()
        assert f1.result(timeout=10) is True
        assert f2.result(timeout=10) is (first=='enable')
    with Session() as db:
        assert setting(db,'test_mode',False) is False and setting(db,'editorial_action_cards_enabled',False) is False
        # Explicit test mode alone still never latches an earlier opt-in.
        main.modes(main.Modes(safe_mode=False,test_mode=True),{'role':'owner'},db)
        assert not trial.enabled_for(db)


def test_legacy_stale_flag_does_not_activate_when_turning_test_mode_on(monkeypatch):
    from app import main
    with Session() as db:
        set_setting(db,'test_mode',False);set_setting(db,'editorial_action_cards_enabled',True);db.commit()
        main.modes(main.Modes(safe_mode=False,test_mode=True),{'role':'owner'},db)
        assert setting(db,'editorial_action_cards_enabled',True) is False
        assert not trial.enabled_for(db)


@pytest.mark.parametrize('text',[ 'В приложении маркетплейса заказала органайзер, крышка закрывается только с третьей попытки.', 'Оплатила товар и получила органайзер, крышка закрывается только с третьей попытки.' ])
def test_purchase_history_is_not_platform_failure(text):
    with Session() as db:
        p,r=populate(db,text)
        with trial.scope(db,r):
            assert contact_route(r)=='seller'
            assert any('поддержку' in x for x in editorial_issues(r,p,'Здравствуйте! Обратитесь в официальную поддержку маркетплейса.',[]))
