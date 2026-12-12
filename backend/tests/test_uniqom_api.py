"""Documented Uniqom API fixtures; no real supplier account or customer data."""
import asyncio
import unittest
from unittest.mock import patch, AsyncMock

import httpx
from sqlalchemy import select
import test_fitment_catalog as fixtures
from app import uniqom_api as uniqom, internet_fitment as internet
from app.db import Account, Draft, FitmentImport, Job, Product, Review, Setting, StoreListing, StoreProfile, set_setting
from app.fitment_catalog import fitment_answer, vin_key, uniqom_publication_issue
from app.security import EgressGuard

VIN = 'JS2YA4150B6100001'
OEM = '16510-82703'


class UniqomTests(unittest.TestCase):
    seed = fixtures.FitmentTests.seed
    setUp = fixtures.FitmentTests.setUp
    tearDown = fixtures.FitmentTests.tearDown

    def setup_catalog(self, text=VIN, anchor=True):
        self.seed(text)
        with self.factory() as db:
            db.add(Account(id=uniqom.ACCOUNT_ID, encrypted_token='encrypted-fixture'))
            db.get(Product, '100001').part_number = '00123'
            # The manufacturer's part number may be in verified WB
            # characteristics rather than the indexed part_number column.
            db.get(Product, '100002').facts = [{
                'source': 'Карточка WB: характеристики', 'verification_status': 'VERIFIED',
                'text': 'Артикул производителя: AF-456'}]
            db.get(Product, '100003').part_number = 'AF-789'
            if anchor:
                row = {'brand': 'SUZUKI', 'part_number': OEM, 'category': 'Масляные фильтры',
                       'fit': True, 'role': 'vin_oem_anchor', 'part_scope': uniqom.part_scope(db.get(Product,'100001')),
                       'vin_hash': vin_key(db, 'owner', VIN)}
                db.add(FitmentImport(id='oem-anchor', store_id='owner', source='https://partsouq.com/en/partcatalog/diagram/?schemaId=fixture',
                                     digest='fixture-anchor', verified=True, rows=[row]))
            set_setting(db, 'internet-fitment-enabled:shared', True)
            db.commit()

    def goods(self):
        return [{'id': 11, 'brand': 'NITTO', 'article': '00123', 'variant': '|'},
                {'id': 12, 'brand': 'NITTO', 'article': 'AF456', 'variant': '|'},
                {'id': 13, 'brand': 'NITTO', 'article': 'AF789', 'variant': '|'}]

    async def oems(self, key, good_id):
        return ['16510-82704 SUZUKI'] if good_id == 11 else [OEM + ' SUZUKI']

    def research(self):
        with self.factory() as db:
            return asyncio.run(internet.research_question(db, db.get(Review,'fit-q'), db.get(Product,'100001')))

    def test_exact_oem_to_verified_manufacturer_article_and_own_wb_listing(self):
        self.setup_catalog()
        with patch.object(uniqom,'api_key',return_value='fixture-secret'), \
                patch.object(uniqom.catalog,'search',new=AsyncMock(return_value=self.goods())) as search, \
                patch.object(uniqom.catalog,'oems',new=AsyncMock(side_effect=self.oems)) as oems, \
                patch.object(internet.catalog,'lookup',new=AsyncMock()) as vehicle_lookup:
            result = self.research()
            self.assertEqual(result['status'], 'FOUND', result)
            self.assertEqual(result['uniqom_status'], 'UNIQOM_MATCHED')
            self.assertEqual(result['answer']['status'], 'ALTERNATIVE')
            self.assertIn('артикул Wildberries 100002', result['answer']['text'])
            self.assertNotIn('100003', str(result))
            self.assertEqual(result['answer']['url'], 'https://www.wildberries.ru/catalog/100002/detail.aspx')
            self.assertTrue(result['answer']['uniqom_api'])
            self.assertEqual([x['product_id'] for x in result['our_candidates']], ['100002'])
            search.assert_awaited_once_with('fixture-secret', OEM)
            self.assertEqual({call.args[1] for call in oems.await_args_list}, {11,12})
            vehicle_lookup.assert_not_awaited()
        self.assertNotIn(VIN, str(result))
        self.assertNotIn('fixture-secret', str(result))
        from app.services import generate_question_draft
        with self.factory() as db, patch('app.services.ollama.reply_variants', new=AsyncMock()) as model:
            draft = asyncio.run(generate_question_draft(db, db.get(Review,'fit-q')))
            self.assertIn('100002', draft['text'])
            self.assertTrue(draft['quality']['passed'])
            model.assert_not_awaited()
            stored = db.scalar(select(Draft).where(Draft.review_id=='fit-q'))
            q, p = db.get(Review,'fit-q'), db.get(Product,'100001')
            self.assertEqual(uniqom_publication_issue(db,q,p,stored), '')
            db.delete(db.get(StoreListing, ('owner','100002')))
            db.commit()
            self.assertTrue(uniqom_publication_issue(db,q,p,stored))
            self.assertEqual(fitment_answer(db,q,p)['status'], 'NEEDS_CATALOG')
            self.assertNotIn('fixture-secret', str([x.value for x in db.scalars(select(Setting))]))

    def test_oem_and_explicit_russian_vehicle_brand_without_vin(self):
        self.setup_catalog('OEM 16510-82703 Сузуки, есть аналог?', anchor=False)
        with patch.object(uniqom,'api_key',return_value='fixture-secret'), \
                patch.object(uniqom.catalog,'search',new=AsyncMock(return_value=self.goods())), \
                patch.object(uniqom.catalog,'oems',new=AsyncMock(side_effect=self.oems)):
            result = self.research()
        self.assertEqual(result['status'], 'FOUND', result)
        self.assertIn('100002', result['answer']['text'])
        self.assertNotIn('VIN', result['answer']['text'])

    def test_wrong_oem_brand_number_and_ambiguous_supplier_identity_do_not_confirm(self):
        self.setup_catalog()
        goods = self.goods()
        goods.append({**goods[1], 'id': 99, 'variant': 'another variant'})
        with patch.object(uniqom,'api_key',return_value='fixture-secret'), \
                patch.object(uniqom.catalog,'search',new=AsyncMock(return_value=goods)), \
                patch.object(uniqom.catalog,'oems',new=AsyncMock(return_value=[OEM+' TOYOTA', OEM+'0 SUZUKI'])):
            result = self.research()
        self.assertEqual(result['status'],'UNIQOM_NO_VERIFIED_MATCH')
        self.assertEqual(result['answer']['status'],'NEEDS_CATALOG')
        self.assertNotIn('нет товара в наличии',result['answer']['text'])
        with self.factory() as db:
            self.assertEqual(len(list(db.scalars(select(FitmentImport)))), 1)

    def test_bare_oem_without_brand_cannot_establish_compatible_analogue(self):
        self.setup_catalog('OEM 16510-82703', anchor=False)
        with patch.object(uniqom,'api_key',return_value='fixture-secret'), \
                patch.object(uniqom.catalog,'search',new=AsyncMock(return_value=self.goods())), \
                patch.object(uniqom.catalog,'oems',new=AsyncMock(side_effect=self.oems)):
            result = self.research()
        self.assertEqual(result['status'], 'UNIQOM_NO_VERIFIED_MATCH')
        self.assertEqual(result['answer']['status'], 'NEEDS_CATALOG')

    def test_front_and_rear_cannot_reuse_same_category_oem(self):
        self.setup_catalog()
        with self.factory() as db:
            p = db.get(Product,'100001')
            p.name, p.category = 'Колодки тормозные передние', 'Колодки'
            anchor = db.get(FitmentImport,'oem-anchor')
            anchor.rows = [{**anchor.rows[0], 'category':'Колодки', 'part_scope':uniqom.part_scope(p)}]
            p.name = 'Колодки тормозные задние'
            db.commit()
            q = db.get(Review,'fit-q')
            self.assertIsNone(uniqom.vehicle_oem(db,q,p))
            self.assertEqual(fitment_answer(db,q,p)['status'],'NEEDS_CATALOG')

    def test_failed_or_changed_access_does_not_confirm_or_expose_key(self):
        self.setup_catalog()
        with patch.object(uniqom,'api_key',return_value='fixture-secret'), \
                patch.object(uniqom.catalog,'search',new=AsyncMock(side_effect=ValueError('fixture-secret'))):
            result = self.research()
        self.assertEqual(result['status'],'UNIQOM_UNAVAILABLE')
        self.assertNotIn('fixture-secret',str(result))

    def test_api_read_only_documented_paths_and_no_vehicle_identifier(self):
        requests = []
        async def handler(request):
            requests.append((request.method, request.url.path, dict(request.url.params)))
            if request.url.path.endswith('searchall.json'):
                return httpx.Response(200,json={'goods':[{'id':12,'brand':'NITTO','article_code':'AF456'}], 'count':1})
            return httpx.Response(200,json={'data':[OEM+' SUZUKI']})
        client = EgressGuard(httpx.MockTransport(handler))
        with patch('app.security.Session',self.factory), patch.object(uniqom,'guard',client):
            self.assertEqual(asyncio.run(uniqom.catalog.search('key-fixture',OEM))[0]['id'],12)
            self.assertEqual(asyncio.run(uniqom.catalog.oems('key-fixture',12)),[OEM+' SUZUKI'])
            with self.assertRaises(ValueError):
                asyncio.run(uniqom.catalog.search('key-fixture',VIN))
            with self.assertRaises(ValueError):
                asyncio.run(client.request('uniqom','sendorder',params={'api_key':'key-fixture'}))
        self.assertEqual(requests,[('GET','/api/v2.1/searchall.json',{'term':OEM,'api_key':'key-fixture'}),
                                   ('GET','/api/v2.1/goodoems.json',{'good_id':'12','api_key':'key-fixture'})])

    def test_owner_connects_encrypted_key_without_echo_and_can_disconnect(self):
        self.auth['role'] = 'manager'
        self.assertEqual(self.client.post('/fitment/uniqom/settings',json={'api_key':'fixture-secret'}).status_code,403)
        self.auth['role'] = 'owner'
        with patch.object(uniqom.catalog,'search',new=AsyncMock(return_value=[])) as search, \
                patch('app.main.encrypt_secret',return_value='encrypted-fixture') as encrypt:
            response = self.client.post('/fitment/uniqom/settings',json={'api_key':'fixture-secret'})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json(),{'configured':True})
            search.assert_awaited_once_with('fixture-secret','S-15')
            encrypt.assert_called_once_with('fixture-secret')
        with self.factory() as db:
            self.assertEqual(db.get(Account,uniqom.ACCOUNT_ID).encrypted_token,'encrypted-fixture')
        response = self.client.get('/fitment/internet/settings')
        self.assertTrue(response.json()['uniqom_configured'])
        self.assertNotIn('fixture-secret',response.text)
        self.assertEqual(self.client.post('/fitment/uniqom/settings',json={'disconnect':True}).json(),{'configured':False})

    def test_old_unresolved_draft_is_retried_without_rewriting_manual_edits(self):
        self.setup_catalog()
        from app.fitment_minion import enqueue, run_step, retryable_draft
        with self.factory() as db:
            db.add(Account(id='owner',encrypted_token='market-token-fixture'))
            q = db.get(Review,'fit-q')
            q.status='manual_review'
            old = Draft(id='old-fit',review_id=q.id,text='Требуется проверка каталога.',original='Требуется проверка каталога.',
                        model='catalog-fitment-1.1',quality={'passed':False,'fitment':{'status':'NEEDS_CATALOG','checked_at':'2020-01-01T00:00:00+00:00'}})
            db.add(old);db.flush()
            self.assertTrue(retryable_draft(db,q,old))
            old.edits=[{'by':'actor','old':'old','new':'new'}]
            self.assertFalse(retryable_draft(db,q,old))
            old.edits=[]
            schedule={'enabled':True,'question_drafts_enabled':True,'min_quality':96}
            set_setting(db,'automation_schedule',schedule)
            enqueue(db,db.get(StoreProfile,'owner'),schedule)
            db.commit()
        with patch.object(uniqom,'api_key',return_value='fixture-secret'), \
                patch.object(uniqom.catalog,'search',new=AsyncMock(return_value=self.goods())), \
                patch.object(uniqom.catalog,'oems',new=AsyncMock(side_effect=self.oems)), \
                patch('app.services.ollama.reply_variants',new=AsyncMock()):
            asyncio.run(run_step('fitment_minion:owner',self.factory))
        with self.factory() as db:
            draft=db.get(Draft,'old-fit')
            self.assertEqual(draft.quality['fitment']['status'],'ALTERNATIVE')
            self.assertIn('100002',draft.text)
            self.assertGreater(draft.revision,1)
