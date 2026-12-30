import {sourceFinancial} from './penalty-journal-view.mjs';
import {csvCell} from './penalty-case-report.mjs';
const id=v=>typeof v==='string'&&/^[1-9]\d{0,18}$/.test(v);
const amount=v=>typeof v==='string'&&/^\d+(?:\.\d{1,2})?$/.test(v)?v.replace('.',',')+' ₽':null;
const date=v=>{
 if(typeof v!=='string'||!/^\d{4}-\d\d-\d\d(?:T|$)/.test(v)||!Number.isFinite(Date.parse(v)))return null;
 const day=v.slice(0,10);
 return new Date(day+'T00:00:00Z').toISOString().slice(0,10)===day?day:null;
};
export function supportPacket(row, unavailable=false){
 if(unavailable||row.archived)return null;
 const dim=row.kind==='dimensions';
 const source=dim&&sourceFinancial(row)?row.financial:null;
 const charge=amount(source?.amount), day=date(source?.charged_at);
 const checked=date(source?.checked_at), from=date(source?.period?.dateFrom), to=date(source?.period?.dateTo);
 const inPeriod=day&&from&&to&&Date.parse(source.charged_at)>=Date.parse(source.period.dateFrom)&&Date.parse(source.charged_at)<=Date.parse(source.period.dateTo);
 const numbers=dim&&id(row.nm_id)&&id(row.measurement_id);
 const stored=typeof row.draft_text==='string'&&row.draft_text.trim().length>0;
 const candidate=['needs_evidence','needs_accounting_check'].includes(row.status);
 if(!stored&&!(candidate&&numbers&&charge&&!/^0(?:,00?)? ₽$/.test(charge)&&checked&&inPeriod))return null;
 const text=stored?row.draft_text:
  'Здравствуйте! По отчёту WB от '+checked+' просим проверить начисление за габариты упаковки: артикул WB '+row.nm_id+', ID замера '+row.measurement_id+', дата начисления '+day+', сумма '+charge+'. '+(row.status==='needs_accounting_check'?'Просим сверить начисление и сторно по этому замеру. ':'')+'Если начисление ошибочно, просим его скорректировать и сообщить результат проверки.';
 // This outbound extract is an allowlist, not the internal journal report.
 const rows=dim?[['Артикул WB',row.nm_id],['ID замера',row.measurement_id],['Дата начисления',day],['Начислено',charge],['Сторно по снимку WB',amount(source?.reversal)],['Дата снимка WB',checked]]:
  [['Номер отчёта WB',row.report],['Строка отчёта',row.line],['Задание',row.order],['Поставка',row.supply],['Начислено по строке',amount(row.case_details?.source_charge)]];
 return {text,stored,snapshotNote:!stored&&source?.snapshot_status!=='ok'?'Данные из последнего сохранённого отчёта WB'+(date(source?.checked_at)?' от '+date(source.checked_at):'')+'. Актуальность начисления не проверена.':null,rows:rows.filter(([,v])=>v!==undefined&&v!==null&&v!=='')};
}
export function supportCsv(packet){
 return '\uFEFF'+[['Выписка Ассистента (не первичный отчёт WB)','Значение'],...packet.rows].map(([k,v])=>csvCell(k)+';'+csvCell(v,['Артикул WB','ID замера','Задание','Поставка','Номер отчёта WB','Строка отчёта'].includes(k))).join('\r\n')+'\r\n';
}
