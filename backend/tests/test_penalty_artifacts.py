from datetime import date
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile
import json

import pytest
from openpyxl import Workbook

from app.db import Session, StoreProfile
from app.penalty_artifacts import AppealInput, bundle, parse_report, prepare_appeal

HEADERS = ['Номенклатура', 'Номер замера', 'Предмет', 'Разница в габаритах, %',
           *[f'{label}, см (габариты карточки товара)' for label in ('Ширина','Длина','Высота')],
           'Объём, л (габариты карточки товара)',
           *[f'{label}, см (фактические габариты по замеру на складе)' for label in ('Ширина','Длина','Высота')],
           'Объём, л (фактические габариты по замеру на складе)']
ROW = [100001, 900001, 'Детали', '100', 10, 10, 10, 1, 10, 20, 10, 2]


def xlsx(rows=None, headers=HEADERS):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows if rows is not None else [ROW, ROW]:
        ws.append(row)
    data = BytesIO()
    wb.save(data)
    wb.close()
    return data.getvalue()


def metadata(raw, **overrides):
    return {'store_id':'owner', 'report_sha256':sha256(raw).hexdigest(), 'nm_id':'100001',
            'measurement_id':'900001', 'date_from':'2026-01-01', 'date_to':'2026-01-07',
            'ground':'additional_packaging', 'evidence':'Сверены фото; на замере виден дополнительный пакет.',
            'reviewed':True, **overrides}


def test_grouped_measurement_and_original_report_artifact():
    raw = xlsx()
    report = parse_report(raw)
    assert report['rows'] == 2 and report['measurements'] == 1
    assert report['groups'][0]['rows'] == [2, 3]
    assert report['groups'][0]['card']['volume'] == '1'
    payload = AppealInput(**metadata(raw, supply_date=date(2026,1,20)))
    result = prepare_appeal(raw, payload)
    assert result['status'] == 'draft' and result['submitted'] is False
    assert '100001' in result['message'] and '900001' in result['message']
    assert '10 × 20 × 10' in result['message']
    assert 'если ошибка подтвердится' in result['message']
    assert '20.01.2026' in result['message']
    assert len(result['message'].encode('utf-16-le'))//2 <= 1000
    with ZipFile(BytesIO(bundle(raw, payload))) as z:
        assert z.read('report.xlsx') == raw
        assert z.read('appeal.txt').decode('utf-8-sig') == result['message']
        manifest = json.loads(z.read('manifest.json'))
        assert manifest['status'] == 'draft' and not manifest['submitted']
        assert manifest['report_sha256'] == sha256(raw).hexdigest()


def test_conflicting_measurements_are_not_appealable_without_correction():
    raw = xlsx([ROW, [*ROW[:8], 12, *ROW[9:]]])
    assert parse_report(raw)['conflicts'] == 1
    with pytest.raises(ValueError, match='противоречивые'):
        prepare_appeal(raw, AppealInput(**metadata(raw)))


@pytest.mark.parametrize('bad', [
    ['=1+1', *ROW[1:]], [100001, '1e9', *ROW[2:]],
    [*ROW[:4], '=1+1', *ROW[5:]], [*ROW[:4], 0, *ROW[5:]],
])
def test_malformed_measurements_fail_closed(bad):
    with pytest.raises(ValueError):
        parse_report(xlsx([bad]))


@pytest.mark.parametrize('overrides', [
    {'report_sha256':'0'*64}, {'measurement_id':'999999'}, {'date_from':'2026-02-01'},
    {'date_to':'2099-01-01'}, {'evidence':' '*20}
])
def test_stale_selection_and_unverified_evidence_rejected(overrides):
    raw = xlsx()
    with pytest.raises(ValueError):
        prepare_appeal(raw, AppealInput(**metadata(raw, **overrides)))


def test_report_requires_measurement_columns_and_plain_xlsx():
    with pytest.raises(ValueError):
        parse_report(xlsx([ROW[:2]], HEADERS[:2]))
    with pytest.raises(ValueError):
        parse_report(b'not excel')
    raw = xlsx()
    with pytest.raises(ValueError):
        bundle(raw, AppealInput(**metadata(raw)), [b'not a photo'])


def test_http_preview_prepare_download_are_authenticated_and_store_scoped(client):
    raw = xlsx()
    files = {'file':('report.xlsx', raw, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}
    root = '/artifacts/wb-penalties'
    preview = client.post(root+'/preview', data={'store_id':'owner'}, files=files)
    assert preview.status_code == 200, preview.text
    data = {'metadata':json.dumps(metadata(raw))}
    prepared = client.post(root+'/prepare', data=data, files=files)
    assert prepared.status_code == 200 and not prepared.json()['submitted']
    archive = client.post(root+'/package', data=data, files=files)
    assert archive.status_code == 200
    assert archive.headers['content-type'] == 'application/zip'
    with ZipFile(BytesIO(archive.content)) as z:
        assert z.read('report.xlsx') == raw
    assert client.post(root+'/prepare', data={'metadata':json.dumps(metadata(raw,reviewed=False))},files=files).status_code == 400
    assert client.post(root+'/preview',data={'store_id':'another-store'},files=files).status_code == 409
    with Session() as db:
        db.add(StoreProfile(id='ozon-test',provider='ozon',name='Other'))
        db.commit()
    assert client.post('/stores/ozon-test/activate').status_code == 200
    assert client.post(root+'/preview',data={'store_id':'ozon-test'},files=files).status_code == 400
    csrf = client.headers.pop('X-CSRF-Token')
    try:
        assert client.post(root+'/preview',data={'store_id':'ozon-test'},files=files).status_code == 403
    finally:
        client.headers['X-CSRF-Token'] = csrf


def test_false_sheet_dimension_does_not_hide_report_rows():
    raw = xlsx()
    edited = BytesIO()
    with ZipFile(BytesIO(raw)) as source, ZipFile(edited, 'w') as dest:
        for member in source.infolist():
            content = source.read(member.filename)
            if member.filename == 'xl/worksheets/sheet1.xml':
                content = content.replace(b'<dimension ref="A1:L3"/>', b'<dimension ref="A1:A1"/>')
            dest.writestr(member.filename, content)
    assert parse_report(edited.getvalue())['rows'] == 2


def test_employee_cannot_preview_or_prepare_financial_artifacts(client):
    from app.main import app, authorize
    raw = xlsx()
    files = {'file':('report.xlsx', raw)}
    app.dependency_overrides[authorize] = lambda: {
        'role':'member', 'user_id':'employee', 'permissions':['wb:operate'],
        'store_ids':['owner']}
    try:
        assert client.post('/artifacts/wb-penalties/preview', data={'store_id':'owner'}, files=files).status_code == 403
        assert client.post('/artifacts/wb-penalties/prepare', data={'metadata':json.dumps(metadata(raw))}, files=files).status_code == 403
        assert client.post('/artifacts/wb-penalties/package', data={'metadata':json.dumps(metadata(raw))}, files=files).status_code == 403
    finally:
        app.dependency_overrides.pop(authorize, None)
