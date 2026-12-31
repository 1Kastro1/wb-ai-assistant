import time
from contextlib import contextmanager
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
import pytest
from app.main import app
from app.db import Account,Activity,Draft,Memory,Product,Publication,Review,Session,Setting,StoreProfile,User
from app.external_answer_intake import PREFIX

TEXT='Здравствуйте. Корпус изготовлен из полипропилена.'
SCOPE='/external-answer-intake'
OWNER_HEADERS={'Origin':'http://127.0.0.1:3000'}
# Fictitious data constructed in process, never copied from customer records.
PRIVATE_FIXTURE=uuid4().hex
OTHER_FIXTURE=uuid4().hex
TEST_VIN='TEST'+'0'*13
TEST_PHONE='8'+'0'*10
SPACED_TEST_PHONE=' '.join(('8','0'*3,'0'*3,'0'*2,'0'*2))


@contextmanager
def anonymous_client():
    # No extra app lifespan/scheduler; only exercise the HTTP entry point.
    worker=TestClient(app)
    try: yield worker
    finally: worker.close()


def seed(db):
    db.add(Account(id='owner',encrypted_token=PRIVATE_FIXTURE))
    db.add(StoreProfile(id='elsewhere',name='Different',provider='wb'))
    db.add(Account(id='elsewhere',encrypted_token=OTHER_FIXTURE))
    db.add(Product(id='p',name='Контейнер',part_number='T1',brand='Example',facts=[
        {'text':'Материал корпуса: полипропилен','source':'Карточка товара','verification_status':'VERIFIED'}]))
    db.flush()
    db.add_all([
        Review(id='q',wb_review_id='remote-q',wb_account_id='owner',product_id='p',marketplace='wb_question',
               text='Из какого материала корпус?',rating=0),
        Review(id='not-selected',wb_review_id='remote-u',wb_account_id='owner',product_id='p',marketplace='wb_question',
               text='Что в комплекте?',rating=0),
        Review(id='wrong-shop',wb_review_id='remote-c',wb_account_id='elsewhere',product_id='p',marketplace='wb_question',
               text='Что в комплекте?',rating=0),
        Review(id='r',wb_review_id='remote-review',wb_account_id='owner',product_id='p',marketplace='wb',
               text='Корпус удобный.',rating=4),
    ])
    db.add(Memory(id='question-rule',kind='QUESTION_RULE',text='Отвечайте по существу.',scope='global'))
    db.commit()


@pytest.fixture
def prepared(client,monkeypatch):
    monkeypatch.setenv('WB_EXTERNAL_REPLY_INTAKE','1')
    with Session() as db: seed(db)
    assert client.post(SCOPE+'/activate',json={'confirm':True}).status_code==200
    return client


def selection_args(**kw):
    return {'item_id':'q','store_id':'owner','audience':'questions','draft_id':None,'revision':None,**kw}


def selected(client,**kw):
    args=selection_args(**{k:v for k,v in kw.items() if k not in ('author_principal','reviewer_principal',
                        'approved_input_key','public_safe')})
    preview=client.post(SCOPE+'/preview',json=args)
    if preview.status_code!=200:return preview
    return client.post(SCOPE+'/selected',json={**args,
        'author_principal':'author-A','reviewer_principal':'checker-B','public_safe':True,
        'approved_input_key':preview.json()['input_key'],**kw})


def capability(state,role):
    # No owner cookie / csrf token; existing Origin boundary remains in force.
    return {**OWNER_HEADERS,'X-Reply-Lease':state[role+'_capability']}


def candidate(worker,state,**kw):
    return worker.post(f"{SCOPE}/{state['lease_id']}/candidate",headers=capability(state,'author'),
        json={'input_key':state['input_key'],'text':TEXT,'citations':['https://example.com/instructions'],**kw})


def verdict(worker,state,k,**kw):
    return worker.post(f"{SCOPE}/{state['lease_id']}/verdict",headers=capability(state,'reviewer'),
        json={'input_key':state['input_key'],'candidate_key':k,'context':True,'rules':True,'facts':True,'tone':True,**kw})


def test_default_disabled(client,monkeypatch):
    monkeypatch.delenv('WB_EXTERNAL_REPLY_INTAKE',raising=False)
    with Session() as db: seed(db)
    assert selected(client).status_code==404


def test_two_roles_exact_question_quarantined_never_draft_or_publication(prepared):
    issued=selected(prepared);assert issued.status_code==200, issued.text
    state=issued.json(); lid=state['lease_id']
    assert state['publication_allowed'] is False
    assert state['author_capability']!=state['reviewer_capability']
    with anonymous_client() as worker:
        path=f'{SCOPE}/{lid}'
        assert worker.get(path+'/owner').status_code==401
        assert worker.get(path+'/context/author').status_code==404
        assert worker.get(path+'/context/author',headers=capability(state,'reviewer')).status_code==404
        assert worker.get(path+'/context/reviewer',headers=capability(state,'reviewer')).status_code==409
        source=worker.get(path+'/context/author',headers=capability(state,'author'))
        assert source.status_code==200,source.text
        c=source.json()['context']
        assert c['item_id']=='q' and c['audience']=='questions'
        assert c['owner_rules']==['Отвечайте по существу.']
        assert c['evidence'][0]['text']=='Материал корпуса: полипропилен'
        assert PRIVATE_FIXTURE not in source.text and 'not-selected' not in source.text and 'wrong-shop' not in source.text
        assert worker.post(path+'/candidate',headers=capability(state,'reviewer'),
            json={'input_key':state['input_key'],'text':TEXT}).status_code==404
        response=candidate(worker,state)
        assert response.status_code==200,response.text
        key=response.json()['candidate_key']
        assert candidate(worker,state).status_code==409
        source=worker.get(path+'/context/reviewer',headers=capability(state,'reviewer')).json()
        assert source['candidate']['text']==TEXT and source['candidate_key']==key
        assert source['candidate']['citations_verified'] is False
        assert worker.post(path+'/verdict',headers=capability(state,'author'),
            json={'input_key':state['input_key'],'candidate_key':key,'context':True,'rules':True,'facts':True,'tone':True}).status_code==404
        assert verdict(worker,state,'0'*64).status_code==409
        assert verdict(worker,state,key,rules=1).status_code==422
        assert verdict(worker,state,key).status_code==200
        assert verdict(worker,state,key).status_code==409
        assert worker.get(path+'/context/reviewer',headers=capability(state,'reviewer')).status_code==409
        owner=prepared.get(path+'/owner').json()
        assert owner['status']=='checked_quarantine' and owner['context_current'] is True
        assert owner['publication_allowed'] is False and owner['local_verification_required'] is True
        assert owner['external_verdict']['provider_model_verified'] is False
        assert 'author_capability' not in owner and 'reviewer_hash' not in owner
        # The ordinary endpoint remains unusable even with an approved stage.
        assert prepared.post('/actions/publish',json={'review_ids':['q']}).status_code>=400
    with Session() as db:
        assert not db.scalar(select(Draft)) and not db.scalar(select(Publication))
        assert not db.get(Review,'q').is_answered
        rows=list(db.scalars(select(Activity).where(Activity.entity_type=='external_answer')))
        assert [r.details['event'] for r in rows]==['selected','candidate','external_verdict']
        settings=list(db.scalars(select(Setting).where(Setting.key.like(PREFIX+'%'))))
        assert all(state['author_capability'] not in str(s.value) and state['reviewer_capability'] not in str(s.value)
                   for s in settings)
        assert all(state['author_capability'] not in str(r.details) for r in rows)


@pytest.mark.parametrize('bad',[{'item_id':'all'},{'item_id':'wrong-shop'},
    {'item_id':'r','audience':'questions'},{'reviewer_principal':'AUTHOR-A'},
    {'revision':1},{'item_id':'q','store_id':'elsewhere'},{'selected_ids':['q','not-selected']}])
def test_owner_exact_selection_only(prepared,bad):
    assert selected(prepared,**bad).status_code in (400,404,409,422)


@pytest.mark.parametrize('change',['message','section','rules','facts','revision','identity','sent','owner','expired','revoked','candidate'])
def test_stale_selection_cannot_submit_or_check(prepared,change):
    response=selected(prepared);assert response.status_code==200,response.text
    state=response.json()
    with anonymous_client() as worker:
        out=candidate(worker,state);assert out.status_code==200,out.text
        key=out.json()['candidate_key']
        if change=='revoked':
            assert prepared.post(f"{SCOPE}/{state['lease_id']}/revoke").status_code==200
        else:
            with Session() as db:
                r=db.get(Review,'q')
                if change=='message':r.text='Новый вопрос'
                if change=='section':r.sections={'supplement':'Уточнение'}
                if change=='rules':db.get(Memory,'question-rule').text='Новые правила'
                if change=='facts':db.get(Product,'p').facts=[]
                if change=='revision':db.add(Draft(id='late',review_id='q',text='Правка',original='Правка'))
                if change=='identity':db.get(Account,'owner').encrypted_token=uuid4().hex
                if change=='sent':r.is_answered=True
                if change=='owner':db.get(User,'owner').enabled=False
                if change=='candidate':
                    row=db.get(Setting,PREFIX+'lease:'+state['lease_id'])
                    row.value={**row.value,'candidate':{'text':'Изменённый текст'}}
                if change=='expired':
                    row=db.get(Setting,PREFIX+'lease:'+state['lease_id'])
                    row.value={**row.value,'expires_at':time.time()-1}
                db.commit()
        assert verdict(worker,state,key).status_code==409
        assert worker.get(f"{SCOPE}/{state['lease_id']}/context/reviewer",headers=capability(state,'reviewer')).status_code==409


def test_rerun_revoke_and_no_duplicate_active_lease(prepared):
    first=selected(prepared)
    assert first.status_code==200
    assert selected(prepared).status_code==409
    state=first.json()
    assert prepared.post(f"{SCOPE}/{state['lease_id']}/revoke").status_code==200
    second=selected(prepared)
    assert second.status_code==200 and second.json()['lease_id']!=state['lease_id']
    with anonymous_client() as worker:
        assert candidate(worker,state).status_code==409


def test_review_role_rejects_candidate_without_changing_original_draft(prepared):
    with Session() as db:
        db.add(Draft(id='saved',review_id='r',original='Исходный ответ',text='Исходный ответ',revision=3))
        db.commit()
    issued=selected(prepared,item_id='r',audience='reviews',draft_id='saved',revision=3)
    assert issued.status_code==200,issued.text
    state=issued.json()
    with anonymous_client() as worker:
        reply=candidate(worker,state)
        assert reply.status_code==200,reply.text
        key=reply.json()['candidate_key']
        assert verdict(worker,state,key,facts=False).status_code==422
        assert verdict(worker,state,key,facts=False,issues=['Не хватает подтверждения материала']).status_code==200
    owner=prepared.get(f"{SCOPE}/{state['lease_id']}/owner").json()
    assert owner['status']=='rejected_quarantine'
    with Session() as db:
        assert db.get(Draft,'saved').text=='Исходный ответ' and db.get(Draft,'saved').revision==3
        assert not db.scalar(select(Publication))


def test_exclude_raw_vin_and_reject_secret_citation(prepared):
    state=selected(prepared).json()
    with anonymous_client() as worker:
        assert candidate(worker,state,citations=['https://example.com?token='+uuid4().hex]).status_code==422
        assert candidate(worker,state,text='Напишите на buyer@example.com').status_code==409
    with Session() as db:
        db.get(Review,'q').text='Подойдет по VIN '+TEST_VIN+'?';db.commit()
    assert prepared.post(f"{SCOPE}/{state['lease_id']}/revoke").status_code==200
    assert selected(prepared).status_code==409


def test_feature_kill_switch_revokes_access_without_changing_draft(prepared,monkeypatch):
    state=selected(prepared).json()
    monkeypatch.delenv('WB_EXTERNAL_REPLY_INTAKE')
    with anonymous_client() as worker:
        assert candidate(worker,state).status_code==404
    assert prepared.get(f"{SCOPE}/{state['lease_id']}/owner").status_code==404
    with Session() as db: assert not db.scalar(select(Draft)) and not db.scalar(select(Publication))


@pytest.mark.parametrize('message',['Позвоните '+TEST_PHONE,'Телефон '+SPACED_TEST_PHONE,
    'Заказ 123456789','Мой адрес: улица Примерная 10','OEM 12345ABCDE'])
def test_private_or_catalog_data_in_sections_does_not_leave_app(prepared,message):
    with Session() as db:
        db.get(Review,'q').sections={'supplement':message}
        db.commit()
    assert prepared.post(SCOPE+'/preview',json=selection_args()).status_code==409
    with Session() as db:
        assert not db.scalar(select(Setting.key).where(Setting.key.like(PREFIX+'lease:%')))


def test_owner_must_confirm_exact_preview_before_role_capability(prepared):
    args=selection_args()
    response=prepared.post(SCOPE+'/preview',json=args)
    assert response.status_code==200,response.text
    data=response.json()
    assert data['public_safe_confirmation_required'] is True and not data.get('author_capability')
    body={**args,'author_principal':'author-A','reviewer_principal':'checker-B',
          'public_safe':False,'approved_input_key':data['input_key']}
    assert prepared.post(SCOPE+'/selected',json=body).status_code==409
    body['public_safe']=True
    with Session() as db:
        db.get(Review,'q').text='Вопрос изменился после просмотра';db.commit()
    assert prepared.post(SCOPE+'/selected',json=body).status_code==409
    assert selected(prepared).status_code==200


def test_reenable_requires_new_owner_activation_and_old_token_remains_denied(prepared,monkeypatch):
    state=selected(prepared).json()
    monkeypatch.delenv('WB_EXTERNAL_REPLY_INTAKE')
    with anonymous_client() as worker:
        assert candidate(worker,state).status_code==404
        monkeypatch.setenv('WB_EXTERNAL_REPLY_INTAKE','1')
        assert candidate(worker,state).status_code==409
        assert selected(prepared).status_code==409
        assert prepared.post(SCOPE+'/activate',json={'confirm':True}).status_code==200
        assert candidate(worker,state).status_code==409
        assert selected(prepared).status_code==200


def test_owner_deactivate_revokes_all_grants_and_prior_preview(prepared):
    state=selected(prepared).json()
    preview=prepared.post(SCOPE+'/preview',json=selection_args(item_id='not-selected')).json()
    assert prepared.post(SCOPE+'/deactivate',json={'confirm':True}).status_code==200
    assert prepared.post(SCOPE+'/activate',json={'confirm':True}).status_code==200
    with anonymous_client() as worker:
        assert candidate(worker,state).status_code==409
    args=selection_args(item_id='not-selected')
    assert prepared.post(SCOPE+'/selected',json={**args,'author_principal':'author-A',
        'reviewer_principal':'checker-B','public_safe':True,'approved_input_key':preview['input_key']}).status_code==409


def test_process_restart_epoch_invalidates_legacy_grant(prepared):
    from app import external_answer_intake as module
    state=selected(prepared).json()
    with Session() as db:
        module.invalidate_startup(db);db.commit()
    with anonymous_client() as worker:
        assert candidate(worker,state).status_code==409
    assert selected(prepared).status_code==409
    assert prepared.post(SCOPE+'/activate',json={'confirm':True}).status_code==200
    assert selected(prepared).status_code==200


def test_enabled_environment_is_not_owner_activation(client,monkeypatch):
    monkeypatch.setenv('WB_EXTERNAL_REPLY_INTAKE','1')
    with Session() as db:seed(db)
    assert selected(client).status_code==409
    with anonymous_client() as worker:
        assert worker.post(SCOPE+'/activate',headers=OWNER_HEADERS,json={'confirm':True}).status_code==401
    assert client.post(SCOPE+'/activate',json={'confirm':False}).status_code==422
    assert client.post(SCOPE+'/activate',json={'confirm':True}).status_code==200
    assert selected(client).status_code==200


def test_portable_scrub_removes_activation_not_audit_history():
    import sqlite3
    from app.maintenance import _strip_authentication
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE app_settings(key TEXT PRIMARY KEY,value TEXT)')
        db.executemany('INSERT INTO app_settings VALUES(?,?)',[
            (PREFIX+'activation','old authority'),(PREFIX+'lease:history','quarantine')])
        _strip_authentication(db)
        assert db.execute('SELECT key FROM app_settings').fetchall()==[(PREFIX+'lease:history',)]
