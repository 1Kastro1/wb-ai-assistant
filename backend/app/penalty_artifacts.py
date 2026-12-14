"""WB dimension-penalty appeal artifacts, based on the original seller XLSX.

A report is evidence of recorded measurements, not of an incorrect fine.
No marketplace writes, automatic submissions, image inference or model calls.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
import json
import re
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile
from xml.etree.ElementTree import ParseError

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

MAX_UPLOAD = 10 * 1024 * 1024
MAX_EXPANDED = 60 * 1024 * 1024
MAX_ROWS = 10000
MAX_GROUPS = 1000
CATEGORY = 'Вопросы о балансе и отчётах реализации'
TOPIC = 'Проверка штрафов за габариты упаковки товара'
GUIDE = 'https://seller.wildberries.ru/instructions/ru/ru/material/item-dimensions-measuring'
REPORT_GUIDE = 'https://seller.wildberries.ru/instructions/ru/ru/material/retentions-report'
GROUNDS = {
    'additional_packaging': 'Дополнительная упаковка при контрольном замере',
    'wrong_item': 'Возможное несоответствие товара на фото',
    'measurement_error': 'Иное конкретное расхождение при замере',
}
MEASURES = ('width', 'length', 'height', 'volume')


class AppealInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    store_id: str = Field(min_length=1, max_length=200)
    report_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    nm_id: str = Field(pattern=r'^[1-9][0-9]{0,14}$')
    measurement_id: str = Field(pattern=r'^[1-9][0-9]{0,14}$')
    date_from: date
    date_to: date
    ground: Literal['additional_packaging', 'wrong_item', 'measurement_error']
    evidence: str = Field(min_length=15, max_length=350)
    supply_date: date | None = None
    reviewed: Literal[True]


def normalized(value):
    return ' '.join(str(value or '').casefold().replace('ё', 'е').split())


def header_key(value):
    s = normalized(value)
    if s in ('номенклатура', 'артикул товара wb', 'артикул wb'):
        return 'nm_id'
    if s in ('номер замера', 'id замера'):
        return 'measurement_id'
    if s == 'предмет':
        return 'subject'
    if s.startswith('разница в габаритах'):
        return 'difference'
    side = ('card' if 'габариты карточки товара' in s else
            'warehouse' if 'фактические габариты' in s and 'замер' in s else '')
    if side:
        for label, key in [('ширина', 'width'), ('длина', 'length'),
                           ('высота', 'height'), ('объем', 'volume')]:
            if s.startswith(label):
                return side + '_' + key
    return ''


def check_archive(raw):
    if not raw or len(raw) > MAX_UPLOAD:
        raise ValueError('Выберите исходный XLSX до 10 МБ.')
    with ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        names = [item.filename for item in members]
        if (len(members) > 2000 or len(names) != len(set(names))
                or sum(item.file_size for item in members) > MAX_EXPANDED):
            raise ValueError('Слишком сложный или большой XLSX. Скачайте отчёт за меньший период.')
        if '[Content_Types].xml' not in names or 'xl/workbook.xml' not in names:
            raise ValueError('Это не отчёт XLSX.')
        for item in members:
            name = item.filename.lower()
            if (item.flag_bits & 1 or name.startswith('/') or '..' in name.split('/')
                    or '\\' in name or 'vbaproject' in name
                    or name.startswith(('xl/embeddings/', 'xl/externallinks/'))):
                raise ValueError('Защищённые, активные или вложенные документы не поддерживаются.')
            if name.endswith(('.xml', '.rels')):
                # No external entities / XML expansion. Bound decompression above.
                xml = archive.read(item).replace(b'\x00', b'').upper()
                if b'<!DOCTYPE' in xml or b'<!ENTITY' in xml:
                    raise ValueError('Небезопасный XML в отчёте.')


def identifier(value):
    # IDs must be exact; never round Excel floats or repair scientific notation.
    if isinstance(value, bool):
        raise ValueError('Неверный артикул или ID замера.')
    if isinstance(value, float):
        if not value.is_integer() or not 1 <= value < 10**15:
            raise ValueError('Неверный артикул или ID замера.')
        value = int(value)
    s = str(value or '').strip()
    if not re.fullmatch(r'[1-9][0-9]{0,14}', s):
        raise ValueError('Неверный артикул или ID замера.')
    return s


def number(value):
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        raise ValueError('Неверное значение габаритов.')
    try:
        n = Decimal(str(value).strip().replace('\u00a0', '').replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        raise ValueError('Неверное значение габаритов.') from None
    if not n.is_finite() or not 0 <= n <= Decimal('1000000000') or n.as_tuple().exponent < -12:
        raise ValueError('Неверное значение габаритов.')
    return format(n.normalize(), 'f')


def sheet_groups(ws):
    # Ignore unreliable dimension metadata and bound the streaming row/column scan.
    if ws.max_column and ws.max_column > 128:
        raise ValueError('В отчёте слишком много столбцов.')
    ws.reset_dimensions()  # A stale declared end row must not hide real records.
    columns = None
    groups = {}
    total = 0
    for row_index, cells in enumerate(ws.iter_rows(max_col=128), 1):
        if row_index > MAX_ROWS + 20:
            raise ValueError('До 10 000 строк за один импорт. Уменьшите период.')
        values = [cell.value for cell in cells]
        if columns is None:
            keys = [header_key(value) for value in values]
            if 'nm_id' in keys and 'measurement_id' in keys:
                if any(keys.count(key) != 1 for key in keys if key):
                    raise ValueError('Неоднозначные названия столбцов в отчёте.')
                columns = {key: i for i, key in enumerate(keys) if key}
                if not all(side+'_'+measure in columns for side in ('card','warehouse')
                           for measure in ('width','length','height')):
                    raise ValueError('Нужен отчёт «Занижение габаритов» с размерами карточки и склада.')
            elif row_index >= 20:
                return None
            continue
        if not any(value is not None and value != '' for value in values):
            continue
        if total >= MAX_ROWS:
            raise ValueError('До 10 000 строк за один импорт. Уменьшите период.')
        def cell(key):
            if key not in columns:
                return None
            item = cells[columns[key]]
            if item.data_type == 'f':
                raise ValueError(f'Строка {row_index}: формула вместо исходного значения.')
            return item.value
        try:
            nm, mid = identifier(cell('nm_id')), identifier(cell('measurement_id'))
            snapshot = {side: {measure: number(cell(side+'_'+measure)) for measure in MEASURES}
                        for side in ('card','warehouse')}
            if any(not snapshot[side][measure] or Decimal(snapshot[side][measure]) <= 0
                   for side in ('card','warehouse') for measure in ('width','length','height')):
                raise ValueError('Отсутствуют исходные размеры.')
            subject = str(cell('subject') or '').strip()[:160]
            diff = cell('difference')
            diff = str(diff).strip()[:64] if diff is not None else ''
        except ValueError as exc:
            raise ValueError(f'Строка {row_index}: {exc}') from None
        total += 1
        key = (nm, mid)
        if key not in groups:
            if len(groups) >= MAX_GROUPS:
                raise ValueError('Более 1000 уникальных замеров. Скачайте отчёт за меньший период.')
            groups[key] = {'nm_id': nm, 'measurement_id': mid, 'subject': subject, **snapshot,
                           'difference': diff, 'rows': [], 'conflict': False}
        group = groups[key]
        group['rows'].append(row_index)
        if group['card'] != snapshot['card'] or group['warehouse'] != snapshot['warehouse']:
            group['conflict'] = True
    return (total, list(groups.values())) if columns is not None else None


def parse_report(raw):
    book = None
    try:
        check_archive(raw)
        book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        if len(book.worksheets) > 10:
            raise ValueError('В отчёте слишком много листов.')
        found = []
        for ws in book.worksheets:
            result = sheet_groups(ws)
            if result is not None:
                found.append(result)
        if len(found) != 1 or not found[0][0]:
            raise ValueError('Не найден единственный заполненный лист отчёта WB «Занижение габаритов».')
        total, groups = found[0]
        return {'report_sha256': sha256(raw).hexdigest(), 'rows': total,
                'measurements': len(groups), 'groups': groups,
                'conflicts': sum(group['conflict'] for group in groups)}
    except (BadZipFile, InvalidFileException, ParseError, KeyError, TypeError, OSError, IndexError, EOFError):
        raise ValueError('Не удалось прочитать отчёт XLSX. Скачайте исходный Excel из кабинета WB.') from None
    finally:
        if book is not None:
            book.close()


def dimensions(group, side):
    data = group[side]
    return ' × '.join(data[k].replace('.', ',') for k in ('width', 'length', 'height')) + ' см (Ш×Д×В)'


def prepare_appeal(raw, payload):
    if payload.date_from > payload.date_to or payload.date_to > date.today():
        raise ValueError('Проверьте период выгруженного отчёта.')
    evidence = payload.evidence.strip()
    if len(evidence) < 15 or any(ord(char) < 32 and char not in '\n\r\t' for char in evidence):
        raise ValueError('Опишите, что именно подтверждают проверенные материалы.')
    report = parse_report(raw)
    if report['report_sha256'] != payload.report_sha256:
        raise ValueError('Файл изменился. Повторите проверку отчёта.')
    group = next((g for g in report['groups'] if g['nm_id'] == payload.nm_id
                  and g['measurement_id'] == payload.measurement_id), None)
    if not group or group['conflict']:
        raise ValueError('Замер не найден или содержит противоречивые размеры. Сверьте исходный отчёт.')
    period = f'{payload.date_from:%d.%m.%Y}–{payload.date_to:%d.%m.%Y}'
    message = (
        'Добрый день!\n\n'
        f'Просим проверить удержания за габариты упаковки по артикулу WB {payload.nm_id}, '
        f'ID замера {payload.measurement_id}, за период {period}.\n'
        f'В отчёте указаны размеры карточки: {dimensions(group, "card")}; '
        f'контрольный замер: {dimensions(group, "warehouse")}.\n\n'
        f'Причина обращения: {GROUNDS[payload.ground]}.\n'
        f'По нашей сверке: {evidence}\n'
        + (f'Дата новой поставки для переобмера: {payload.supply_date:%d.%m.%Y}.\n' if payload.supply_date else '')
        + '\nПрилагаем исходный отчёт XLSX. Просим проверить корректность замера, '
        'при необходимости выполнить переобмер и, если ошибка подтвердится, '
        'сторнировать неправомерные удержания.'
    )
    if len(message.encode('utf-16-le')) // 2 > 1000:
        raise ValueError('Текст превышает 1000 символов. Сократите описание подтверждённых обстоятельств.')
    return {'status': 'draft', 'submitted': False, 'category': CATEGORY, 'topic': TOPIC,
            'message': message, 'period': period, 'group': group,
            'report_sha256': report['report_sha256']}


def photo_suffix(raw):
    if raw.startswith(b'\xff\xd8\xff') and raw.endswith(b'\xff\xd9'):
        return 'jpg'
    if raw.startswith(b'\x89PNG\r\n\x1a\n') and raw.endswith(b'IEND\xaeB\x60\x82'):
        return 'png'
    raise ValueError('Поддерживаются только фотографии JPG и PNG.')


def bundle(raw, payload, photos=()):
    if len(photos) > 3 or len(raw) + sum(map(len, photos)) > MAX_UPLOAD:
        raise ValueError('Отчёт и до трёх фотографий вместе должны занимать не более 10 МБ.')
    draft = prepare_appeal(raw, payload)
    photo_names = [f'photo-{i+1}.{photo_suffix(photo)}' for i, photo in enumerate(photos)]
    manifest = {'schema': 'wb-dimension-appeal-v1', 'store_id': payload.store_id,
                'status': 'draft', 'submitted': False, 'report_sha256': draft['report_sha256'],
                'category': CATEGORY, 'topic': TOPIC, 'period': draft['period'],
                'measurement': draft['group'], 'ground': payload.ground,
                'operator_evidence': payload.evidence.strip(),
                'supply_date': payload.supply_date.isoformat() if payload.supply_date else None,
                'files': ['report.xlsx', 'appeal.txt', 'instructions.txt', *photo_names]}
    instructions = (
        'Локальный черновик: ничего не отправлено в Wildberries.\n\n'
        'Откройте кабинет WB нужного магазина → Поддержка → Новый диалог.\n'
        f'Категория: {CATEGORY}\nТема: {TOPIC}\n'
        f'Артикул товара WB: {payload.nm_id}\nID замера: {payload.measurement_id}\n'
        'Вставьте текст appeal.txt, приложите неизменённый report.xlsx и проверенные фото при наличии.\n'
        'Не прикладывайте ZIP вместо исходного Excel. Перед отправкой проверьте магазин, период, '
        'полный контекст замеров, историю габаритов, фотографии и условия переобмера.\n'
        'Номер обращения и результат сверяйте в кабинете WB. Созданный пакет не означает возврат денег.\n'
        f'Официальная инструкция: {GUIDE}\n'
        + ('Дата новой поставки не указана — уточните условия переобмера перед обращением.\n'
           if not payload.supply_date else '')
    )
    out = BytesIO()
    with ZipFile(out, 'w', compression=ZIP_DEFLATED) as z:
        z.writestr('report.xlsx', raw)
        z.writestr('appeal.txt', draft['message'].encode('utf-8-sig'))
        z.writestr('instructions.txt', instructions.encode('utf-8-sig'))
        z.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        for name, photo in zip(photo_names, photos):
            z.writestr(name, photo)
    return out.getvalue()
