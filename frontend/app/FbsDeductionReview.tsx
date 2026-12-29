'use client';
import {useState} from 'react';
import {api} from './client';
import {assess,FIN,SCAN,RULE} from './fbs-deduction.mjs';
type Item={report:string;line:string;order:string;supply:string;financeRows:number[];scanRows:number[];source:string;why:string;status:string;draft:string};
export default function FbsDeductionReview({storeId,onQueued}:{storeId:string;onQueued?:()=>void}){
 const [fees,setFees]=useState(FIN.join('\t')+'\n'),[scans,setScans]=useState(SCAN.join('\t')+'\n'),[rows,setRows]=useState<Item[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 function clear(){setRows([]);setError('')}
 function check(){clear();try{setRows(assess(storeId,fees,scans))}catch(e){setError(e instanceof Error?e.message:'Проверьте данные.')}}
 async function enqueue(row:Item){setBusy(true);setError('');try{await api('/penalty-journal/'+encodeURIComponent(storeId)+'/fbs','POST',{finance:fees,scans,report:row.report,line:row.line});onQueued?.()}catch(e){setError(e instanceof Error?e.message:'Не удалось сохранить обращение')}finally{setBusy(false)}}
 return <section className="penalty-card"><h2>Проверить удержания за срок передачи FBS</h2>
  <p>Скопируйте нужные столбцы из двух таблиц в указанном порядке под готовыми заголовками (разделитель — табуляция). Укажите ID выбранного магазина: <code>{storeId}</code>. Это локальная сверка: ничего не загружается в WB и не сохраняется.</p>
  <label>Начисления: по одной исходной финансовой строке на задание<textarea rows={3} value={fees} onChange={e=>{clear();setFees(e.target.value)}}/></label>
  <label>Подтверждения передачи: запись WB по заданию и поставке<textarea rows={3} value={scans} onChange={e=>{clear();setScans(e.target.value)}}/></label>
  <details><summary>Как заполнить и где взять подтверждения</summary>
   <p>Из детализации еженедельного отчёта возьмите номер отчёта, идентификатор строки, вид удержания и сумму штрафа. Используйте подтверждённую связь строки с заданием и поставкой; одного артикула или даты недостаточно. В поле «Сторно сверено» укажите «Не сторнирован» только после проверки оригинальной детализации за соответствующие периоды; иначе оставьте пустым. Не объединяйте вручную суммы ежедневного и недельного отчётов.</p>
   <p>Для обычного FBS укажите «МГТ» или «КГТ+». Для «Склад» или «СЦ» используйте «Скан поставки WB»; для «ПВЗ» — «Скан товара WB» из отчёта по заданиям. Статус доставки и время, когда продавец закрыл поставку, не заменяют первый скан. Источник — имя и строка документа или номер акта. Ранний скан QR партии не доказывает принятие каждой единицы. В поле «Приёмка единицы» укажите «Подтверждена» только после сверки принятия задания/стикера и отсутствия недовоза. Даты: 2026-12-20T14:30:00+03:00. Не вставляйте персональные данные.</p>
   <a href={RULE} target="_blank" rel="noopener noreferrer">Правила WB для FBS ↗</a></details>
  <button type="button" onClick={check}>Сверить сроки FBS</button>
  {error&&<p role="alert">{error}</p>}
  {rows.length>0&&<div aria-live="polite"><p>Уникальных финансовых строк: {rows.length}. Кандидатов: {rows.filter(r=>r.draft).length}. Суммы не складываются автоматически.</p>
   {rows.map((r,i)=><details key={i}><summary>{r.report} / {r.line}: {r.status}</summary><p>{r.why}</p><small>Строки ввода: начисления {r.financeRows.join(', ')}; сканы {r.scanRows.join(', ')||'—'}. Источник: {r.source||'не подтверждён'}.</small>
   {r.draft&&<><label>Черновик, не отправлен<textarea rows={5} readOnly value={r.draft}/></label><button type="button" disabled={busy} onClick={()=>void enqueue(r)}>Добавить в очередь</button></>}</details>)}</div>}
 </section>;
}
