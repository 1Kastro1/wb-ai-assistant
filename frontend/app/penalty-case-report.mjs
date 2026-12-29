import {journalLabel,sourceFinancial} from './penalty-journal-view.mjs';
const UNKNOWN='Не подтверждено';
const RESPONSE={accepted:'Принято',rejected:'Отклонено',clarification:'Запрошено уточнение',other:'Другой ответ'};
const shown=v=>v===null||v===undefined||v===''?UNKNOWN:String(v);
const rubric=(label,value)=>({label,value:shown(value)});
const section=(title,rows)=>({title,rows});
const amount=v=>/^\d+(?:\.\d{1,2})?$/.test(String(v??''))?String(v).replace('.',',')+' ₽':UNKNOWN;
const size=x=>x&&['width','length','height'].every(k=>x[k]!=null)?[x.width,x.length,x.height].join(' × ')+' см (Ш×Д×В)':UNKNOWN;
const elapsed=s=>Number.isSafeInteger(s)&&s>=0?Math.floor(s/3600)+' ч '+Math.floor(s%3600/60)+' мин '+s%60+' сек':UNKNOWN;
export const REPORT_TITLE='Сформированный отчёт по данным Ассистента';
export const REPORT_NOTE='Это не оригинал финансового или первичного отчёта WB. Исходные XLSX и фотографии не сохраняются; запросите или приложите их отдельно из кабинета WB.';
export function caseReportSections(row){
 const d=row.case_details||{};
 const isDimension=row.kind==='dimensions';
 const sections=[section('Обращение',[
  rubric('Вид штрафа',isDimension?'Габариты упаковки':'Нарушение срока передачи товара FBS'),
  rubric('Статус',journalLabel(row)),rubric('Подготовлено',row.created_at),
  ...(isDimension?[rubric('Артикул WB',row.nm_id),rubric('ID замера',row.measurement_id)]:[rubric('Номер отчёта WB',row.report),rubric('Строка отчёта',row.line),rubric('Задание',row.order),rubric('Поставка',row.supply)]),
  rubric('Номер обращения WB',row.ticket_id),rubric('Дата ручной отправки',row.sent_at)
 ])];
 const sourceRows=Array.isArray(d.source_rows)&&d.source_rows.length?d.source_rows.join(', ')+(d.source_row_count>d.source_rows.length?' (показано '+d.source_rows.length+' из '+d.source_row_count+')':''):null;
 sections.push(section('Проверенные материалы при подготовке',[
  rubric('Источник материалов',row.evidence_source),
  ...(isDimension?[
   rubric('Период исходного XLSX, указанный владельцем',d.source_date_from&&d.source_date_to?d.source_date_from+' — '+d.source_date_to:null),
   rubric('Предмет из XLSX',d.subject),rubric('Строки замера в выбранном отчёте',sourceRows),
   rubric('Размеры карточки',size(d.card)),rubric('Контрольный замер WB',size(d.warehouse)),
   rubric('Объём карточки, л',d.card?.volume),rubric('Объём замера, л',d.warehouse?.volume),
   rubric('Основание, выбранное владельцем',d.ground),rubric('Результат сверки владельцем',d.operator_evidence),rubric('Дата новой поставки для переобмера',d.supply_date),
   rubric('SHA-256 проверенного XLSX',row.report_sha256)
  ]:[rubric('Начисление по исходной строке',amount(d.source_charge)),rubric('Сторно по исходной ручной сверке',d.source_reversal_note),
   rubric('Создание задания',d.order_created_at),rubric('Первый скан WB',d.first_scan_at),rubric('Между созданием и сканом',elapsed(d.elapsed_seconds)),
   rubric('Модель отгрузки',d.model),rubric('Категория груза',d.cargo),rubric('Пункт приёмки',d.point),rubric('Тип скана WB',d.scan_kind),rubric('Источник записи',d.scan_source),rubric('Приёмка единицы',d.acceptance),rubric('SHA-256 выбранных материалов',row.evidence_sha256)]),
  rubric('Исходные файлы','Не сохранены. Скачайте отдельно из WB.')
 ]));
 const f=sourceFinancial(row)?row.financial:null;
 const obs=f?.observation;
 if(isDimension&&obs)sections.push(section('Контрольный замер из отчёта WB',[
  rubric('Размеры карточки',size(obs.card)),rubric('Размеры склада',size(obs.warehouse)),
  rubric('Объём карточки, л',obs.card?.volume),rubric('Объём замера, л',obs.warehouse?.volume),
  rubric('Объём замера от объёма карточки, %',obs.excess_pct),
  rubric('Решение по замеру',({active:'Действует',canceled:'Отменён',unknown:UNKNOWN})[obs.measurement_status]),
  rubric('Дата решения',obs.decision_at),rubric('Период коэффициента',obs.multiplier_from&&obs.multiplier_to?obs.multiplier_from+' — '+obs.multiplier_to:null),
  rubric('Сопоставление отчётов',({exact:'Точный ID и размеры',missing:'Замер вне отчёта или отсутствует',unknown_dimensions:'ID совпал, размеров недостаточно',different_snapshot:'ID совпал, размеры отличаются',ambiguous:'Неоднозначно'})[obs.warehouse_match]),
  rubric('Фото указано в WB (количество)',obs.photo_count),rubric('Источник наблюдения',f.source)
 ]));
 sections.push(section('Финансы по отчёту WB',[
  rubric('Начислено',amount(f?.amount)),rubric('Отражено сторно',amount(f?.reversal)),rubric('Остаток',amount(f?.remaining)),
  rubric('Дата начисления',f?.charged_at),rubric('Период отчёта',f?.period?.dateFrom&&f?.period?.dateTo?f.period.dateFrom+' — '+f.period.dateTo:null),
  rubric('Источник',f?.source),rubric('Дата снимка',f?.checked_at),
  rubric('Достоверность',row.archived?'Архив прошлого подключения: текущие финансы не связываются.':f?(f.snapshot_status==='ok'?'Данные отчёта WB; сторно не подтверждает выплату.':'Последний доступный снимок; не считать актуальным подтверждением нового сторно.'):'Текущая финансовая строка не подтверждена; неизвестное значение не равно нулю.')
 ]));
 const history=Array.isArray(row.response_history)&&row.response_history.length?row.response_history:row.response_at?[{response_at:row.response_at,result:row.result}]:[];
 sections.push(section('История поддержки (отметки владельца)',history.length?history.map((event,i)=>rubric('Ответ '+(i+1),shown(event.response_at)+' — '+(RESPONSE[event.result]||UNKNOWN))):[rubric('Ответ поддержки',null)]));
 if(row.draft_text)sections.push(section('Подготовленный текст обращения',[rubric('Текст',row.draft_text)]));
 return sections;
}
// CSV opened in spreadsheet applications must treat untrusted text as text,
// including signs, formula triggers after whitespace, control chars and BOM.
export function csvCell(value,forceText=false){
 let text=String(value??'');
 if(forceText||/^[\s\u0000-\u001F\u007F\uFEFF\u200B-\u200D]*[=+\-@＝＋－＠]/u.test(text)||/^[\t\r\n]/u.test(text))text="'"+text;
 return '"'+text.replaceAll('"','""')+'"';
}
export function caseReportCsv(row){
 const rows=[[REPORT_TITLE,'',REPORT_NOTE],['Раздел','Поле','Значение']];
 for(const group of caseReportSections(row))for(const item of group.rows)rows.push([group.title,item.label,item.value]);
 const identifiers=new Set(['Артикул WB','ID замера','Номер отчёта WB','Строка отчёта','Задание','Поставка','Номер обращения WB']);
 return '\uFEFF'+rows.map(line=>line.map((value,i)=>csvCell(value,i===2&&identifiers.has(line[1])&&value!==UNKNOWN)).join(';')).join('\r\n')+'\r\n';
}
export function caseFilename(row){
 const part=String(row.nm_id&&row.measurement_id?row.nm_id+'-'+row.measurement_id:row.order||row.id||'case').replace(/[^a-zA-Z0-9_-]/g,'-').slice(0,80);
 return 'assistant-appeal-'+(part||'case')+'.csv';
}
