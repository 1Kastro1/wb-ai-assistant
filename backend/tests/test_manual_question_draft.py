import asyncio
import time
import unittest
from uuid import uuid4
from unittest.mock import patch,AsyncMock
from sqlalchemy import select
from test_review_workbench import WorkbenchTests
from app.db import Review,Product,Draft,Job,Publication,Action,GenerationClaim,StoreListing,set_setting
from app.services import propose_publish
from app.manual_question_draft import step,publication_issue
from app.scheduled_publication import eligibility_reason,candidate_query

ANSWER='Здравствуйте! Свет лампы H4 белый, цветовая температура составляет 5000 К.'
# Clearly synthetic test input; no real vehicle identifier is stored.
VIN='TEST'+'0'*13

class ManualQuestionTests(unittest.TestCase):
    setUp=WorkbenchTests.setUp
    tearDown=WorkbenchTests.tearDown

    def seed(self):
        with self.factory() as db:
            p=Product(id='304346061',name='Лампа H4 5000 К',brand='TEST')
            db.add(p);db.flush()
            db.add(Review(id='manual-q',wb_review_id='question:synthetic',wb_account_id='owner',marketplace='wb_question',product_id=p.id,rating=0,text='Здравствуйте какой свет будет белый или жёлтый'))
            set_setting(db,'automation_schedule',{'enabled':True,'question_drafts_enabled':False,'publication_questions':False})
            db.commit()

    def save(self,text=ANSWER,revision=None,qid='manual-q'):
        return self.client.post('/questions/'+qid+'/manual-draft',json={'text':text,'revision':revision})

    def test_exact_manual_save_and_verification_is_not_publication(self):
        self.seed()
        with patch('app.services.ollama.reply_variants',new=AsyncMock(side_effect=AssertionError('no generation'))):
            response=self.save();self.assertEqual(response.status_code,200,response.text)
            result=response.json();d=result['draft'];jid=result['verification_job']['id']
            self.assertEqual(d['text'],ANSWER);self.assertEqual(d['revision'],1);self.assertFalse(d['quality']['passed'])
            with self.factory() as db:
                q=db.get(Review,'manual-q');draft=db.get(Draft,d['id']);self.assertTrue(draft.quality_pending)
                self.assertEqual(q.status,'manual_review');self.assertFalse(q.is_answered)
                self.assertIsNone(db.scalar(select(Publication).where(Publication.review_id==q.id)))
                self.assertIsNone(db.scalar(select(Action)))
                with self.assertRaises(ValueError):propose_publish(db,[q.id])
            with patch('app.reply_supervisor.check_reply',new=AsyncMock(return_value={'status':'clear','issues':[]})):
                asyncio.run(step(jid,self.factory))
        with self.factory() as db:
            q=db.get(Review,'manual-q');draft=db.get(Draft,d['id']);p=db.get(Product,q.product_id)
            self.assertEqual(draft.text,ANSWER);self.assertTrue(draft.quality['passed']);self.assertEqual(q.status,'draft_ready')
            self.assertFalse(publication_issue(db,q,p,draft));self.assertTrue(eligibility_reason(db,q,draft,{'publication_questions':True}))
            self.assertIsNone(db.scalar(candidate_query('owner',{'publication_questions':True}).where(Review.id==q.id)))
            self.assertIsNone(db.scalar(select(Action)))
            proposed=propose_publish(db,[q.id]);self.assertEqual(proposed['payload']['items'][0]['text'],ANSWER)
            self.assertFalse(q.is_answered);self.assertIsNone(db.scalar(select(Publication)))

    def test_owner_store_revision_and_active_generation(self):
        self.seed();self.auth['role']='manager';self.assertEqual(self.save().status_code,403);self.auth['role']='owner'
        self.assertEqual(self.save(qid='foreign').status_code,404)
        with self.factory() as db:
            db.add(Review(id='foreign-question',wb_review_id='foreign-question',wb_account_id='other',marketplace='wb_question',product_id='304346061',rating=0,text='Какой свет?'));db.commit()
        self.assertEqual(self.save(qid='foreign-question').status_code,404)
        with self.factory() as db:
            db.add(GenerationClaim(review_id='manual-q',token=uuid4().hex,expires_at=time.time()+60));db.commit()
        self.assertEqual(self.save().status_code,409)
        with self.factory() as db:
            db.delete(db.get(GenerationClaim,'manual-q'));db.commit()
        response=self.save();self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.save().status_code,409)
        self.assertEqual(self.save(revision=2).status_code,409)
        changed=self.save(text=ANSWER+' Описание соответствует карточке.',revision=1);self.assertEqual(changed.status_code,200,changed.text)
        with self.factory() as db:
            d=db.scalar(select(Draft).where(Draft.review_id=='manual-q'));self.assertEqual(d.revision,2)
            self.assertEqual(len(list(db.scalars(select(Draft).where(Draft.review_id=='manual-q')))),1)
            self.assertEqual(d.text,changed.json()['draft']['text'])
            from app.services import generate_question_draft
            with self.assertRaisesRegex(ValueError,'Собственный ответ'):asyncio.run(generate_question_draft(db,db.get(Review,'manual-q')))

    def test_supervisor_unavailable_keeps_exact_text_unpublishable(self):
        self.seed();r=self.save().json();jid=r['verification_job']['id']
        with patch('app.reply_supervisor.check_reply',new=AsyncMock(return_value={'status':'unavailable'})):
            asyncio.run(step(jid,self.factory))
        with self.factory() as db:
            q=db.get(Review,'manual-q');d=db.get(Draft,r['draft']['id'])
            self.assertEqual(d.text,ANSWER);self.assertFalse(d.quality['passed']);self.assertTrue(publication_issue(db,q,db.get(Product,q.product_id),d))

    def test_exact_fitment_editor_cannot_invent_brand_or_inventory(self):
        self.seed()
        with self.factory() as db:
            q=db.get(Review,'manual-q');q.text='Подойдёт ли фильтр на автомобиль '+VIN
            p=db.get(Product,q.product_id);p.name='Фильтр масляный';p.brand='NITTO';p.part_number='4HM-113';p.category='Масляные фильтры'
            db.add(StoreListing(store_id='owner',product_id=p.id));db.commit()
        data={'brand':'NITTO','part_number':'4HM-113','wb_nm_id':'304346061','source':'https://uniqom.ru/original-catalogs','fit':True}
        r=self.client.post('/fitment/questions/manual-q/evidence',json=data);self.assertEqual(r.status_code,200,r.text)
        draft=r.json()['draft'];jobid=r.json()['verification_job']['id']
        # The immediate canonical job owns the first revision. Simulate its
        # completed state to exercise subsequent owner text entry.
        with self.factory() as db:
            j=db.get(Job,jobid);j.status='completed';db.commit()
        self.assertEqual(self.save(text=draft['text'].replace('NITTO','OTHER'),revision=draft['revision']).status_code,400)
        good=self.save(text=draft['text'],revision=draft['revision']);self.assertEqual(good.status_code,200,good.text)
        r=good.json();self.assertEqual(r['draft']['text'],draft['text']);self.assertFalse(r['draft']['quality']['passed'])
        with patch('app.reply_supervisor.check_reply',new=AsyncMock(return_value={'status':'clear','issues':[]})):
            asyncio.run(step(r['verification_job']['id'],self.factory))
        with self.factory() as db:
            q=db.get(Review,'manual-q');d=db.get(Draft,r['draft']['id']);p=db.get(Product,q.product_id)
            self.assertFalse(publication_issue(db,q,p,d));p.part_number='DIFFERENT';self.assertTrue(publication_issue(db,q,p,d))

    def test_existing_owner_evidence_from_legacy_digest_is_recognized(self):
        import hashlib,json
        from app.db import FitmentImport
        from app.fitment_catalog import fitment_answer
        self.seed()
        with self.factory() as db:
            q=db.get(Review,'manual-q');q.text='Подойдёт ли фильтр '+VIN
            p=db.get(Product,q.product_id);p.name='Фильтр масляный';p.brand='NITTO';p.part_number='4HM-113';p.category='Масляные фильтры'
            db.add(StoreListing(store_id='owner',product_id=p.id));db.commit()
        data={'brand':'NITTO','part_number':'4HM-113','wb_nm_id':'304346061','source':'https://uniqom.ru/original-catalogs','fit':True}
        r=self.client.post('/fitment/questions/manual-q/evidence',json=data);self.assertEqual(r.status_code,200,r.text)
        with self.factory() as db:
            c=db.scalar(select(FitmentImport));c.rows=[{k:v for k,v in row.items() if k!='owner_confirmed'} for row in c.rows]
            c.digest=hashlib.sha256(json.dumps([c.store_id,c.source,c.rows],sort_keys=True).encode()).hexdigest();db.commit()
            q=db.get(Review,'manual-q');p=db.get(Product,q.product_id)
            self.assertTrue(fitment_answer(db,q,p)['owner_exact'])
            c.digest='different';db.commit();self.assertFalse(fitment_answer(db,q,p).get('owner_exact',False))
