"""Exact VIN/profile matching and uploaded catalogs use disposable databases."""
import asyncio
import csv
import io
import unittest
from uuid import uuid4
from unittest.mock import patch,AsyncMock
from sqlalchemy import select
from test_review_workbench import WorkbenchTests
from app.db import Product,Review,StoreListing,FitmentImport,Draft
from app.fitment_catalog import import_cross_catalog,fitment_answer,parse_rows,oem_numbers
from app.services import generate_question_draft,propose_publish

# Deliberately fictitious identifiers, constructed only for disposable tests.
VIN = 'TEST' + '0' * 13
OTHER_VIN = 'TEST' + '1' * 13
FRAME_PREFIX = 'TST' + str(30)
FRAME_SERIAL = f'{123:07d}'
FRAME = f'{FRAME_PREFIX}-{FRAME_SERIAL}'
OTHER_FRAME = f'{FRAME_PREFIX}-{124:07d}'
COMPACT_PREFIX = 'TST' + str(12)
COMPACT_SERIAL = f'{123:06d}'
COMPACT_FRAME = COMPACT_PREFIX + COMPACT_SERIAL
NORMAL_FRAME = f'{COMPACT_PREFIX}-{COMPACT_SERIAL}'

class FitmentTests(unittest.TestCase):
    setUp=WorkbenchTests.setUp
    tearDown=WorkbenchTests.tearDown

    def seed(self,text=None):
        with self.factory() as db:
            db.add_all([Product(id='100001',name='Фильтр масляный',brand='NITTO',category='Масляные фильтры'),Product(id='100002',name='Фильтр масляный другой',brand='NITTO',category='Масляные фильтры'),Product(id='100003',name='Чужой фильтр',brand='NITTO',category='Масляные фильтры')]);db.flush()
            db.add_all([Review(id='fit-q',wb_review_id='fit-q',product_id='100001',rating=0,text=text or 'Подойдет на Suzuki? '+VIN,marketplace='wb_question',wb_account_id='owner'),StoreListing(store_id='owner',product_id='100001'),StoreListing(store_id='owner',product_id='100002'),StoreListing(store_id='other',product_id='100003')]);db.commit()

    def row(self,**extra):
        return dict(brand='NITTO',part_number='00123',wb_nm_id='100001',category='Масляные фильтры',vin=VIN,fit='да',**extra)

    def upload(self,rows,store='owner',verified=True,complete=False):
        output=io.StringIO();headers=list(dict.fromkeys(k for row in rows for k in row));writer=csv.DictWriter(output,fieldnames=headers,delimiter=';');writer.writeheader();writer.writerows(rows)
        with self.factory() as db:return import_cross_catalog(db,output.getvalue().encode(),'cross.csv',store,'https://uniqom.ru/original-catalogs',verified,complete)

    def answer(self):
        with self.factory() as db:return fitment_answer(db,db.get(Review,'fit-q'),db.get(Product,'100001'))

    def test_confirmed_fit_is_short_and_has_no_public_vin(self):
        self.seed();self.upload([self.row()]);r=self.answer();self.assertEqual(r['text'],'Добрый день! По данному VIN Вам подойдет данный товар.');self.assertNotIn(VIN,str(r))
        with self.factory() as db:
            with patch('app.services.ollama.reply_variants',new=AsyncMock()) as model:
                result=asyncio.run(generate_question_draft(db,db.get(Review,'fit-q')))
                model.assert_not_called();self.assertEqual(result['text'],r['text']);self.assertTrue(result['quality']['passed'])

    def test_negative_selects_only_our_listed_wb_alternative(self):
        self.seed();r=self.row();r['fit']='нет';alt=self.row();alt.update(part_number='00456',wb_nm_id='100002');foreign=self.row();foreign.update(part_number='00789',wb_nm_id='100003')
        self.upload([r,alt,foreign]);result=self.answer();self.assertEqual(result['status'],'ALTERNATIVE');self.assertIn('100002',result['text']);self.assertNotIn('100003',result['text'])

    def test_minion_resolves_compact_frame_through_oem_and_store_article(self):
        from app.db import Account, Job, StoreProfile, set_setting
        from app.fitment_minion import enqueue, run_step
        from app.safety import mask_vin
        from app.vehicle_identifiers import vehicle_identifiers

        question_text = f'Подойдёт ли фильтр для Nissan, кузов {COMPACT_FRAME}?'
        self.seed(question_text)
        self.assertEqual(vehicle_identifiers(question_text), [NORMAL_FRAME])
        self.assertEqual(vehicle_identifiers('Артикул '+COMPACT_FRAME), [])
        self.assertNotIn(COMPACT_FRAME, mask_vin(question_text))
        anchor = self.row()
        anchor.update(vin=NORMAL_FRAME, brand='NISSAN', part_number='AY100NS005', wb_nm_id='')
        cross = self.row()
        cross.pop('vin')
        cross.update(wb_nm_id='100002', cross_brand='NISSAN', cross_number='AY100NS005')
        self.upload([anchor, cross])
        schedule = {'enabled': True, 'question_drafts_enabled': True}
        with self.factory() as db:
            db.add(Account(id='owner', encrypted_token=uuid4().hex))
            set_setting(db, 'automation_schedule', schedule)
            enqueue(db, db.get(StoreProfile, 'owner'), schedule)
            db.commit()
        with patch('app.services.ollama.reply_variants', new=AsyncMock()) as model:
            asyncio.run(run_step('fitment_minion:owner', self.factory))
            model.assert_not_called()
        with self.factory() as db:
            draft = db.scalar(select(Draft).where(Draft.review_id == 'fit-q'))
            self.assertEqual(draft.quality['fitment']['status'], 'ALTERNATIVE')
            self.assertIn('100002', draft.text)
            self.assertNotIn(COMPACT_SERIAL, draft.text)
            self.assertEqual(db.get(Job, 'fitment_minion:owner').result['confirmed'], 1)

    def test_missing_catalog_never_means_no_stock_or_fit(self):
        self.seed();r=self.answer();self.assertEqual(r['status'],'NEEDS_CATALOG');self.assertNotIn('нет товара',r['text'])

    def test_vehicle_and_vin_without_question_words_routes_to_catalog(self):
        from app.services import question_intent
        for text in ('Субару форестер vin: '+OTHER_VIN, VIN, 'VIN: '+VIN.lower()):
            with self.subTest(text=text):self.assertEqual(question_intent(text),'совместимость')
        self.seed(VIN);self.upload([self.row()])
        with self.factory() as db, patch('app.services.ollama.reply_variants',new=AsyncMock()) as model:
            draft=asyncio.run(generate_question_draft(db,db.get(Review,'fit-q')))
            self.assertEqual(draft['text'],'Добрый день! По данному VIN Вам подойдет данный товар.')
            self.assertEqual(draft['quality']['intent_label'],'совместимость');model.assert_not_called()

    def test_bare_vin_without_catalog_stays_manual_without_general_model_reply(self):
        self.seed(VIN)
        with self.factory() as db, patch('app.services.ollama.reply_variants',new=AsyncMock()) as model:
            draft=asyncio.run(generate_question_draft(db,db.get(Review,'fit-q')))
            self.assertEqual(draft['quality']['fitment']['status'],'NEEDS_CATALOG')
            self.assertFalse(draft['quality']['passed']);model.assert_not_called()

    def test_vin_oem_finds_another_brand_only_from_our_wb_store(self):
        self.seed(VIN)
        with self.factory() as db:
            db.get(Product,'100002').brand='AVANTECH'
            db.get(Product,'100003').brand='AVANTECH';db.commit()
        anchor=self.row();anchor.update(brand='SUZUKI',part_number='16510-82703',wb_nm_id='')
        ours=self.oem_row(brand='AVANTECH',part_number='AF123',wb_nm_id='100002')
        foreign=self.oem_row(brand='AVANTECH',part_number='AF456',wb_nm_id='100003')
        self.upload([anchor,ours,foreign])
        result=self.answer();self.assertEqual(result['status'],'ALTERNATIVE')
        self.assertIn('AVANTECH AF123',result['text']);self.assertIn('100002',result['text']);self.assertNotIn('100003',result['text'])

    def test_incomplete_vehicle_requests_vin(self):
        self.seed('Подойдет на Suzuki SX4?');self.assertEqual(self.answer()['status'],'NEEDS_VIN')

    def test_complete_vehicle_profile_matches_exact_model_and_body(self):
        self.seed('Подойдет на Suzuki SX4 2018 кузов JY?');row=self.row();row.pop('vin');row.update(make='Suzuki',model='SX4',body='JY',year_from='2013',year_to='2021');self.upload([row]);self.assertEqual(self.answer()['status'],'FIT')
        with self.factory() as db:db.get(Review,'fit-q').text='Подойдет на Suzuki SX40 2018 кузов JY?';db.commit()
        self.assertEqual(self.answer()['status'],'NEEDS_VIN')

    def test_vin_cannot_be_replaced_by_a_similar_model_profile(self):
        self.seed('Подойдет Suzuki SX4 2018 кузов JY '+VIN);row=self.row();row.pop('vin');row.update(make='Suzuki',model='SX4',body='JY',year_from='2013',year_to='2021');self.upload([row]);self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')

    def test_unverified_and_foreign_store_imports_are_not_used(self):
        self.seed();self.upload([self.row()],verified=False);self.upload([self.row()],store='other');self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')

    def test_conflicting_catalogs_require_review(self):
        self.seed();r=self.row();r['fit']='нет';self.upload([self.row(),r]);self.assertEqual(self.answer()['status'],'CONFLICT')

    def test_no_stock_requires_confirmed_complete_assortment(self):
        self.seed();r=self.row();r['fit']='нет';self.upload([r]);self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')
        self.upload([r],complete=True);self.assertEqual(self.answer()['status'],'UNAVAILABLE')

    def test_plain_cross_without_vehicle_evidence_does_not_establish_fit(self):
        self.seed();r=self.row();r.pop('vin');r.update(cross_brand='SUZUKI',cross_number='16510-61A31');self.upload([r]);self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')

    def test_branded_cross_resolves_from_exact_vin_catalog_anchor(self):
        self.seed();anchor=self.row();anchor.update(brand='SUZUKI',part_number='16510-61A31',wb_nm_id='')
        cross=self.row();cross.pop('vin');cross.update(cross_brand='SUZUKI',cross_number='1651061A31');self.upload([anchor,cross]);self.assertEqual(self.answer()['status'],'FIT')

    def test_upload_is_idempotent_and_preserves_leading_zeroes(self):
        self.seed();a=self.upload([self.row()]);b=self.upload([self.row()]);self.assertEqual(a['id'],b['id']);self.assertTrue(b['duplicate'])
        with self.factory() as db:self.assertEqual(db.get(FitmentImport,a['id']).rows[0]['part_number'],'00123');self.assertNotIn(VIN,str(db.get(FitmentImport,a['id']).rows))

    def test_wrong_wb_brand_and_nonexistent_id_are_rejected(self):
        self.seed()
        for updates in ({'brand':'OTHER'},{'wb_nm_id':'999999'}):
            row=self.row();row.update(updates)
            with self.assertRaises(ValueError):self.upload([row])

    def test_xlsx_formulas_and_numeric_part_numbers_are_rejected(self):
        from openpyxl import Workbook
        for value in (123,'=1+1'):
            book=Workbook();book.active.append(['brand','part_number']);book.active.append(['NITTO',value]);data=io.BytesIO();book.save(data)
            with self.assertRaises(ValueError):parse_rows(data.getvalue(),'cross.xlsx')

    def test_upload_endpoint_requires_owner_and_catalogs_are_store_scoped(self):
        self.seed();self.upload([self.row()]);self.assertEqual(len(self.client.get('/fitment/catalogs').json()),1)
        self.auth['role']='manager';r=self.client.post('/fitment/catalogs/import',data={'source':'catalog'},files={'file':('cross.csv',b'brand;part_number\nNITTO;ABC\n','text/csv')});self.assertEqual(r.status_code,403)

    def test_unresolved_catalog_answer_cannot_be_published(self):
        self.seed()
        with self.factory() as db:
            result=asyncio.run(generate_question_draft(db,db.get(Review,'fit-q')));self.assertFalse(result['quality']['passed'])
            with self.assertRaisesRegex(ValueError,'подбор'):propose_publish(db,['fit-q'])

    def test_review_history_alone_is_not_evidence_of_a_current_seller_listing(self):
        self.seed()
        with self.factory() as db:
            db.add(Review(id='old',wb_review_id='old',product_id='100003',rating=5,text='',wb_account_id='owner'));db.commit()
        row=self.row();row.update(wb_nm_id='100003');self.upload([row]);self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')

    def test_owner_exact_fit_immediately_saves_pending_and_single_check(self):
        from app.db import Job,Publication,set_setting
        from app.fitment_catalog import uniqom_publication_issue
        self.seed(VIN)
        with self.factory() as db:
            set_setting(db,'automation_schedule',{'enabled':True,'question_drafts_enabled':False,'publication_questions':False})
            db.commit()
        body={'brand':'NITTO','part_number':'4HM-113','wb_nm_id':'100001','source':'https://uniqom.ru/original-catalogs','fit':True}
        with patch('app.services.ollama.reply_variants',new=AsyncMock()) as model:
            r=self.client.post('/fitment/questions/fit-q/evidence',json=body)
            self.assertEqual(r.status_code,200,r.text);model.assert_not_called()
        result=r.json();self.assertIn('NITTO 4HM-113',result['draft']['text']);self.assertIn('100001',result['draft']['text']);self.assertNotIn(VIN,result['draft']['text'])
        self.assertFalse(result['draft']['quality']['passed']);self.assertEqual(result['verification_job']['kind'],'single_question_draft')
        second=self.client.post('/fitment/questions/fit-q/evidence',json=body).json()
        self.assertEqual(second['draft']['revision'],result['draft']['revision']);self.assertEqual(second['verification_job']['id'],result['verification_job']['id'])
        with self.factory() as db:
            q=db.get(Review,'fit-q');d=db.scalar(select(Draft).where(Draft.review_id==q.id))
            self.assertTrue(d.quality_pending);self.assertEqual(q.status,'manual_review');self.assertFalse(q.is_answered)
            self.assertTrue(uniqom_publication_issue(db,q,db.get(Product,q.product_id),d))
            with self.assertRaises(ValueError):propose_publish(db,[q.id])
            self.assertIsNone(db.scalar(select(Publication)))
            self.assertEqual(len(list(db.scalars(select(Job)))),1)

    def test_owner_exact_fit_needs_full_supervisor_result(self):
        from app.fitment_catalog import uniqom_publication_issue
        self.seed(VIN)
        body={'brand':'NITTO','part_number':'4HM-113','wb_nm_id':'100001','source':'https://uniqom.ru/original-catalogs','fit':True}
        self.assertEqual(self.client.post('/fitment/questions/fit-q/evidence',json=body).status_code,200)
        with self.factory() as db,patch('app.reply_supervisor.check_reply',new=AsyncMock(return_value={'status':'unavailable'})):
            result=asyncio.run(generate_question_draft(db,db.get(Review,'fit-q')))
            self.assertFalse(result['quality']['passed'])
        with self.factory() as db,patch('app.reply_supervisor.check_reply',new=AsyncMock(return_value={'status':'clear','issues':[]})) as supervisor:
            q=db.get(Review,'fit-q');result=asyncio.run(generate_question_draft(db,q));supervisor.assert_awaited_once()
            self.assertTrue(result['quality']['passed']);d=db.get(Draft,result['id'])
            self.assertFalse(uniqom_publication_issue(db,q,db.get(Product,q.product_id),d))
            d.text+=' Другой артикул.';self.assertTrue(uniqom_publication_issue(db,q,db.get(Product,q.product_id),d))

    def test_owner_alternative_without_marketplace_stock_not_immediately_drafted(self):
        self.seed(VIN);body={'brand':'NITTO','part_number':'4HM-113','wb_nm_id':'100002','source':'https://uniqom.ru/original-catalogs','fit':True}
        r=self.client.post('/fitment/questions/fit-q/evidence',json=body)
        self.assertEqual(r.status_code,200,r.text);self.assertNotIn('draft',r.json());self.assertTrue(r.json()['stock_unconfirmed'])
        with self.factory() as db:self.assertIsNone(db.scalar(select(Draft).where(Draft.review_id=='fit-q')))

    def test_owner_can_save_a_reviewed_uniqom_result_but_not_an_arbitrary_domain(self):
        self.seed();body={'brand':'NITTO','part_number':'00123','wb_nm_id':'100001','source':'https://uniqom.ru/original-catalogs','fit':True}
        r=self.client.post('/fitment/questions/fit-q/evidence',json=body);self.assertEqual(r.status_code,200,r.text);self.assertEqual(self.answer()['status'],'FIT')
        body['source']='https://uniqom.ru.evil.example/catalog';self.assertEqual(self.client.post('/fitment/questions/fit-q/evidence',json=body).status_code,400)

    def test_unknown_catalog_restrictions_require_manual_review(self):
        self.seed();row=self.row();row['notes']='Только для конкретной комплектации';self.upload([row]);self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')

    def test_template_is_a_downloadable_excel_compatible_file(self):
        response=self.client.get('/fitment/template');self.assertEqual(response.status_code,200);self.assertIn('attachment',response.headers['content-disposition']);self.assertIn('wb_nm_id',response.text)

    def test_real_xlsx_upload_with_russian_headers_is_used_in_an_answer(self):
        from openpyxl import Workbook
        self.seed();book=Workbook();book.active.append(['Бренд','Артикул производителя','Артикул WB','Категория','vin','Подходит']);book.active.append(['NITTO','00123',100001,'Масляные фильтры',VIN,'да']);data=io.BytesIO();book.save(data)
        result=self.client.post('/fitment/catalogs/import',data={'source':'Наш проверенный каталог','verified':'true','complete':'false'},files={'file':('catalog.xlsx',data.getvalue(),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')})
        self.assertEqual(result.status_code,200,result.text);self.assertEqual(result.json()['rows'],1);self.assertEqual(self.answer()['status'],'FIT')

    def test_disabled_catalog_stops_influencing_answers_and_can_be_reenabled(self):
        self.seed();item=self.upload([self.row()]);r=self.client.post('/fitment/catalogs/'+item['id']+'/enabled',json={'active':False});self.assertEqual(r.status_code,200);self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')
        self.client.post('/fitment/catalogs/'+item['id']+'/enabled',json={'active':True});self.assertEqual(self.answer()['status'],'FIT')

    def test_upgrade_adds_catalog_tables_without_changing_existing_products(self):
        import importlib.util
        from pathlib import Path
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from sqlalchemy import inspect
        path=Path(__file__).parents[1]/'migrations/versions/0011_fitment_catalogs.py'
        spec=importlib.util.spec_from_file_location('fitment_upgrade_test',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        FitmentImport.__table__.drop(self.engine);StoreListing.__table__.drop(self.engine)
        with self.engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                module.upgrade();module.upgrade()
            self.assertIn('fitment_imports',inspect(connection).get_table_names());self.assertIn('store_listings',inspect(connection).get_table_names())
        with self.factory() as db:self.assertIsNotNone(db.get(Product,'p'))

    def oem_row(self,**extra):
        row=self.row();row.pop('vin');row.update(oe_number='16510-82703',oe_brand='SUZUKI');row.update(extra);return row

    def test_explicit_oem_matches_normalized_number_and_short_reply_without_model(self):
        self.seed('Оригинальный номер: 1651082703');self.upload([self.oem_row()])
        with self.factory() as db:
            with patch('app.services.ollama.reply_variants',new=AsyncMock()) as model:
                draft=asyncio.run(generate_question_draft(db,db.get(Review,'fit-q')))
                self.assertEqual(draft['text'],'Добрый день! По указанному OEM Вам подойдет данный товар.');model.assert_not_called()

    def test_oem_alternative_uses_our_wb_code_and_skips_zero_stock_and_foreign_store(self):
        self.seed('Есть аналог OEM 16510-82703?')
        self.upload([self.oem_row(wb_nm_id='100002',part_number='4SF-102',stock='0'),self.oem_row(wb_nm_id='100003',part_number='FOREIGN')])
        self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')
        self.upload([self.oem_row(wb_nm_id='100002',part_number='4SF-102',stock='2')])
        answer=self.answer();self.assertEqual(answer['status'],'ALTERNATIVE');self.assertIn('100002',answer['text']);self.assertNotIn('не подходит',answer['text'])

    def test_oem_never_matches_a_prefix_or_arbitrary_wb_id_or_vin(self):
        self.seed('Подойдет вместо 16510-8270?');self.upload([self.oem_row()]);self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')
        self.assertFalse(oem_numbers('Артикул WB 1651082703, 2018 год '+VIN));self.assertFalse(oem_numbers('VIN '+VIN))

    def test_oem_without_verified_evidence_stays_manual_and_publish_is_blocked(self):
        self.seed('OEM 16510-82703');self.upload([self.oem_row()],verified=False)
        with self.factory() as db:
            draft=asyncio.run(generate_question_draft(db,db.get(Review,'fit-q')));self.assertFalse(draft['quality']['passed'])
            with self.assertRaises(ValueError):propose_publish(db,['fit-q'])

    def test_oem_brand_collision_or_multiple_requested_numbers_requires_clarification(self):
        self.seed('OEM 16510-82703');self.upload([self.oem_row(),self.oem_row(oe_brand='TOYOTA',wb_nm_id='100002')]);self.assertEqual(self.answer()['status'],'CONFLICT')
        with self.factory() as db:db.get(Review,'fit-q').text='SUZUKI OEM 16510-82703';db.commit()
        self.assertEqual(self.answer()['status'],'FIT')
        with self.factory() as db:db.get(Review,'fit-q').text='OEM 16510-82703 или OEM 90915-10001';db.commit()
        self.assertEqual(self.answer()['status'],'CONFLICT')

    def test_oem_brand_capitalization_is_not_a_catalog_conflict(self):
        self.seed('OEM 16510-82703');self.upload([self.oem_row(oe_brand='SUZUKI'),self.oem_row(oe_brand='Suzuki')])
        self.assertEqual(self.answer()['status'],'FIT')

    def test_oem_cannot_override_vin_or_catalog_restrictions(self):
        self.seed('OEM 16510-82703 '+VIN);self.upload([self.oem_row()]);self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')
        with self.factory() as db:db.get(Review,'fit-q').text='OEM 16510-82703';db.commit()
        self.upload([self.oem_row(notes='Только при специальной комплектации')])
        with self.factory() as db:
            first=db.scalar(select(FitmentImport).order_by(FitmentImport.created_at));first.active=False;db.commit()
        self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')

    def test_vin_original_oem_anchor_finds_branded_oe_analog(self):
        self.seed();anchor=self.row();anchor.update(brand='SUZUKI',part_number='16510-82703',wb_nm_id='')
        self.upload([anchor,self.oem_row()]);self.assertEqual(self.answer()['status'],'FIT')

    def test_owner_can_confirm_an_oem_question_without_vin(self):
        self.seed('OEM 16510-82703');body={'brand':'NITTO','part_number':'4SF-102','wb_nm_id':'100002','source':'https://uniqom.ru/search?term=16510-82703','fit':True}
        pending=self.client.get('/fitment/questions').json();self.assertEqual(next(q for q in pending if q['id']=='fit-q')['oe_number'],'1651082703')
        response=self.client.post('/fitment/questions/fit-q/evidence',json=body);self.assertEqual(response.status_code,200,response.text);self.assertEqual(self.answer()['status'],'ALTERNATIVE')

    def test_owner_can_save_vin_oem_and_reuse_cross_for_another_vin(self):
        from app.fitment_catalog import vin_key
        self.seed(VIN)
        body={'brand':'NITTO','part_number':'00123','wb_nm_id':'100001','source':'https://uniqom.ru/original-catalogs?identString='+VIN,'fit':True,'oe_brand':'SUZUKI','oe_number':'16510-82703','remember_cross':True}
        first=self.client.post('/fitment/questions/fit-q/evidence',json=body)
        self.assertEqual(first.status_code,200,first.text);self.assertTrue(first.json()['reusable_cross']);self.assertEqual(self.answer()['status'],'FIT')
        self.assertTrue(self.client.post('/fitment/questions/fit-q/evidence',json=body).json()['duplicate'])
        with self.factory() as db:
            self.assertEqual(db.get(Product,'100001').part_number,'00123')
            imports=list(db.scalars(select(FitmentImport)));self.assertEqual(len(imports),1);self.assertEqual(len(imports[0].rows),3);self.assertNotIn(VIN,str(imports[0].rows)+imports[0].source)
            # A new VIN is never assumed to share the same original OEM.
            db.get(Review,'fit-q').text=OTHER_VIN;db.commit()
        self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')
        anchor=self.row();anchor.update(vin=OTHER_VIN,brand='SUZUKI',part_number='16510-82703',wb_nm_id='')
        self.upload([anchor]);self.assertEqual(self.answer()['status'],'FIT')

    def test_reusable_cross_requires_paired_oem_and_cannot_reuse_a_negative(self):
        self.seed(VIN)
        body={'brand':'NITTO','part_number':'00123','wb_nm_id':'100001','source':'https://uniqom.ru/original-catalogs','fit':True,'remember_cross':True}
        self.assertEqual(self.client.post('/fitment/questions/fit-q/evidence',json=body).status_code,400)
        body.update(oe_brand='SUZUKI',oe_number='16510-82703',fit=False)
        self.assertEqual(self.client.post('/fitment/questions/fit-q/evidence',json=body).status_code,400)
        body.update(fit=True,oe_number=VIN)
        self.assertEqual(self.client.post('/fitment/questions/fit-q/evidence',json=body).status_code,400)

    def test_reusable_evidence_cannot_change_brand_article_or_foreign_store(self):
        self.seed(VIN)
        with self.factory() as db:db.get(Product,'100001').part_number='00123';db.commit()
        body={'brand':'NITTO','part_number':'00123','wb_nm_id':'100001','source':'https://uniqom.ru/original-catalogs','fit':True,'oe_brand':'SUZUKI','oe_number':'1651082703','remember_cross':True}
        for updates in ({'brand':'OTHER'},{'part_number':'WRONG'},{'wb_nm_id':'100003'}):
            self.assertEqual(self.client.post('/fitment/questions/fit-q/evidence',json={**body,**updates}).status_code,400)
        self.auth['role']='manager'
        self.assertEqual(self.client.post('/fitment/questions/fit-q/evidence',json=body).status_code,403)

    def test_research_shows_saved_fitment_even_when_last_internet_attempt_failed(self):
        from app.db import set_setting
        from app.internet_fitment import cache_key
        self.seed(VIN);self.upload([self.row()])
        with self.factory() as db:
            set_setting(db,cache_key(db,db.get(Review,'fit-q'),db.get(Product,'100001')),{'result':{'status':'ACCESS_REQUIRED'}});db.commit()
        response=self.client.get('/fitment/questions/fit-q/research');self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['status'],'ACCESS_REQUIRED');self.assertEqual(response.json()['saved_fitment']['status'],'FIT');self.assertTrue(response.json()['can_confirm'])

    def test_frame_routes_to_catalog_without_reasking_for_vin(self):
        from app.services import question_intent
        from app.vehicle_identifiers import vehicle_identifiers
        text=f'Здравствуйте. На Toyota vellfire {FRAME} подойдут?'
        self.assertEqual(vehicle_identifiers(text),[FRAME])
        self.assertEqual(question_intent(FRAME),'совместимость')
        self.assertFalse(oem_numbers(FRAME))
        self.seed(text);self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')
        self.assertNotIn('Пришлите',self.answer()['text'])
        pending=self.client.get('/fitment/questions').json()
        self.assertEqual(next(q for q in pending if q['id']=='fit-q')['vin'],FRAME)

    def test_confirmed_frame_is_exact_private_and_reusable(self):
        from app.safety import mask_vin
        self.seed('Toyota '+FRAME)
        body={'brand':'NITTO','part_number':'00123','wb_nm_id':'100001','source':'https://uniqom.ru/original-catalogs?identString='+FRAME,'fit':True,'oe_brand':'TOYOTA','oe_number':'04465-28520','remember_cross':True}
        response=self.client.post('/fitment/questions/fit-q/evidence',json=body)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.answer()['text'],'Добрый день! По данному Frame Вам подойдет деталь NITTO 00123, артикул Wildberries 100001.')
        with self.factory() as db:
            imports=list(db.scalars(select(FitmentImport)))
            self.assertNotIn(FRAME_SERIAL,str([x.rows for x in imports])+str([x.source for x in imports]))
            db.get(Review,'fit-q').text=f'Toyota {FRAME_PREFIX.lower()} – {FRAME_SERIAL}';db.commit()
        self.assertEqual(self.answer()['status'],'FIT')
        with self.factory() as db:db.get(Review,'fit-q').text='Toyota '+OTHER_FRAME;db.commit()
        self.assertEqual(self.answer()['status'],'NEEDS_CATALOG')
        self.assertNotIn(FRAME_SERIAL,mask_vin('Кузов '+FRAME))

    def test_frame_excel_alias_and_multiple_vehicles(self):
        self.seed(FRAME)
        row=self.row();row.pop('vin');row['frame']=FRAME;self.upload([row])
        self.assertEqual(self.answer()['status'],'FIT')
        with self.factory() as db:db.get(Review,'fit-q').text=FRAME+' или '+VIN;db.commit()
        self.assertEqual(self.answer()['status'],'NEEDS_VIN')

    def test_frame_does_not_replace_oem_or_wb_ids(self):
        from app.vehicle_identifiers import vehicle_identifiers
        for text in ('OEM 04465-28520','15208-65F0A','WB 143760622',FRAME_PREFIX,'2022 год','OEM '+FRAME,FRAME+'XYZ'):
            with self.subTest(text=text):self.assertFalse(vehicle_identifiers(text))

if __name__=='__main__':unittest.main()
