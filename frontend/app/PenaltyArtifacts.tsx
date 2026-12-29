'use client';
import {useEffect,useRef,useState} from 'react';
import {api,apiArtifactDownload} from './client';
import FbsMonitor from './FbsMonitor';
import DimensionMonitor from './DimensionMonitor';
import PenaltyJournal from './PenaltyJournal';
import PenaltyConnection,{type Checks} from './PenaltyConnection';

type Dimensions={width:string;length:string;height:string;volume:string|null};
type Measurement={nm_id:string;measurement_id:string;subject:string;card:Dimensions;warehouse:Dimensions;difference:string;rows:number[];conflict:boolean};
type Report={report_sha256:string;rows:number;measurements:number;conflicts:number;groups:Measurement[]};
type Draft={message:string;category:string;topic:string;status:'draft';submitted:false};
const MAX=10*1024*1024, PATH='/artifacts/wb-penalties';
const grounds=[['additional_packaging','Дополнительная упаковка при контрольном замере'],['wrong_item','Возможное несоответствие товара на фото'],['measurement_error','Иное конкретное расхождение при замере']];
const keyOf=(r:Measurement)=>r.nm_id+':'+r.measurement_id;
const dims=(d:Dimensions)=>[d.width,d.length,d.height].map(v=>v.replace('.',',')).join(' × ')+' см';
function save(blob:Blob,name:string){const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000)}
export default function PenaltyArtifacts({storeId,storeName}:{storeId:string;storeName:string}){
 const [tab,setTab]=useState<'journal'|'manual'|'automation'>('journal');
 useEffect(()=>{if(tab==='automation'){const frame=requestAnimationFrame(()=>document.getElementById('penalty-automation')?.scrollIntoView({block:'start'}));return()=>cancelAnimationFrame(frame)}},[tab]);
 const [journalRevision,setJournalRevision]=useState(0);
 const [connectionRevision,setConnectionRevision]=useState(0);
 const [connectionConfigured,setConnectionConfigured]=useState(false);
 const [connectionChecks,setConnectionChecks]=useState<Checks>();
 const [evidenceFocus,setEvidenceFocus]=useState<{nm_id:string;measurement_id?:string}>();
 const [financeFocus,setFinanceFocus]=useState<{nm_id:string;measurement_id?:string}|undefined>();
 const [file,setFile]=useState<File|null>(null),[report,setReport]=useState<Report|null>(null),[photos,setPhotos]=useState<File[]>([]);
 const [selected,setSelected]=useState(''),[query,setQuery]=useState(''),[offset,setOffset]=useState(0);
 const [dateFrom,setDateFrom]=useState(''),[dateTo,setDateTo]=useState(''),[supply,setSupply]=useState('');
 const [ground,setGround]=useState(''),[evidence,setEvidence]=useState(''),[reviewed,setReviewed]=useState(false);
 const [draft,setDraft]=useState<Draft|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const live=useRef(true);
 useEffect(()=>{live.current=true;return()=>{live.current=false}},[]);
 const row=report?.groups.find(r=>keyOf(r)===selected);
 const filtered=report?.groups.filter(r=>[r.nm_id,r.measurement_id,r.subject].some(v=>v.toLowerCase().includes(query.trim().toLowerCase())))||[];
 const valid=!!file&&!!row&&!row.conflict&&!!ground&&evidence.trim().length>=15&&reviewed&&!!dateFrom&&!!dateTo&&dateFrom<=dateTo;
 function addEvidence(focus?:{nm_id:string;measurement_id?:string}){setEvidenceFocus(focus);if(focus){setQuery(focus.nm_id);setSelected('');invalidate()}setTab('manual');requestAnimationFrame(()=>document.getElementById('penalty-manual')?.scrollIntoView({block:'start'}))}
 function invalidate(){setReviewed(false);setDraft(null);setNotice('')}
 function choose(next:File|null){
  setReport(null);setSelected('');setQuery('');setOffset(0);setPhotos([]);setGround('');setEvidence('');invalidate();setError('');
  if(next&&(!next.name.toLowerCase().endsWith('.xlsx')||next.size>MAX)){setFile(null);setError('Выберите исходный XLSX размером до 10 МБ.');return}setFile(next);
 }
 function chooseRow(r:Measurement){setSelected(keyOf(r));setPhotos([]);setGround('');setEvidence('');invalidate()}
 function form(withMetadata:boolean,withPhotos=false){
  if(!file)throw new Error('Выберите отчёт XLSX.');
  const f=new FormData();f.append('file',file);
  if(!withMetadata)f.append('store_id',storeId);
  else {
   if(!valid||!report||!row)throw new Error('Заполните обязательные поля и подтвердите материалы.');
   f.append('metadata',JSON.stringify({store_id:storeId,report_sha256:report.report_sha256,nm_id:row.nm_id,measurement_id:row.measurement_id,date_from:dateFrom,date_to:dateTo,ground,evidence:evidence.trim(),supply_date:supply||null,reviewed}));
  }
  if(withPhotos)photos.forEach(p=>f.append('photos',p));
  return f;
 }
 async function run(action:()=>Promise<void>){setBusy(true);setError('');setNotice('');try{await action()}catch(e){if(live.current)setError(e instanceof Error?e.message:'Не удалось выполнить действие')}finally{if(live.current)setBusy(false)}}
 function inspect(){void run(async()=>{const result=await api(PATH+'/preview','POST',form(false),60000);if(live.current){setReport(result);setSelected('');setOffset(0);if(evidenceFocus){setQuery(evidenceFocus.nm_id);const found=result.groups?.find((r:Measurement)=>r.nm_id===evidenceFocus.nm_id&&r.measurement_id===evidenceFocus.measurement_id&&!r.conflict);if(found)setSelected(keyOf(found))}invalidate()}})}
 function prepare(){void run(async()=>{const result=await api(PATH+'/prepare','POST',form(true),60000);if(live.current)setDraft(result)})}
 function enqueue(){void run(async()=>{await api('/penalty-journal/'+encodeURIComponent(storeId)+'/dimensions','POST',form(true),60000);if(live.current){setNotice('Обращение сохранено в очереди. В WB ничего не отправлено.');setJournalRevision(n=>n+1);setTab('journal')}})}
 function download(){void run(async()=>{if(!row||!draft)throw new Error('Сначала подготовьте и проверьте текст обращения.');const blob=await apiArtifactDownload(PATH+'/package',form(true,true));if(live.current){save(blob,'wb-appeal-'+row.nm_id+'-'+row.measurement_id+'.zip');setNotice('Пакет документов скачан. Обращение ещё не отправлено.')}})}
 function attach(next:File[]){setError('');if(next.length>3||next.some(p=>!/\.(jpe?g|png)$/i.test(p.name))||(file?.size||0)+next.reduce((n,p)=>n+p.size,0)>MAX){setError('До трёх фото JPG/PNG; отчёт и фото вместе до 10 МБ.');setPhotos([]);invalidate();return}setPhotos(next);invalidate()}
 async function copy(value:string){try{await navigator.clipboard.writeText(value);setNotice('Скопировано.')}catch{setNotice('Не удалось скопировать. Выделите текст вручную.')}}
 return <section className="penalty-workspace">
  <header className="penalty-heading"><div><p className="eyebrow">ФИНАНСЫ · WILDBERRIES</p><h1>Сторнирование штрафов</h1><p>Обращения, удержания и контроль отгрузок</p><small>Магазин: <b>{storeName}</b></small></div><div className="penalty-dashboard-actions"><a href="https://seller.wildberries.ru/" target="_blank" rel="noopener noreferrer">Кабинет WB ↗</a><button type="button" aria-expanded={tab==='automation'} aria-controls="penalty-automation" onClick={()=>{setFinanceFocus(undefined);setTab(tab==='automation'?'journal':'automation')}}>Источники и настройки</button></div></header>
  {tab==='journal'&&notice&&<p role="status" className="penalty-banner">{notice}</p>}
  <div id="penalty-journal" className="penalty-panel"><PenaltyJournal key={storeId} storeId={storeId} refreshVersion={journalRevision} onPrepare={addEvidence} onFinance={focus=>{setFinanceFocus(focus);setTab('automation');requestAnimationFrame(()=>document.getElementById('penalty-automation')?.scrollIntoView({block:'start'}))}}/></div>
  <div id="penalty-manual" className="penalty-panel" hidden={tab!=='manual'}>
   <div className="penalty-journal-head"><h2>Недостающие материалы {evidenceFocus?'· '+evidenceFocus.nm_id:''}</h2><button type="button" onClick={()=>setTab('journal')}>Закрыть материалы</button></div>
  <div className="penalty-banner"><b>Подготовка документов</b><p>Сверьте материалы и сохраните обращение в очередь. Отправка выполняется вручную в кабинете WB.</p><a href="https://seller.wildberries.ru/instructions/ru/ru/material/item-dimensions-measuring" target="_blank" rel="noopener noreferrer">Как оспорить контрольный обмер ↗</a></div>
  {error&&<div className="error" role="alert">{error}</div>}{notice&&<p role="status" className="penalty-banner">{notice}</p>}
  <section className="penalty-card"><h2>1. Отчёт по удержаниям</h2><p>В WB: Аналитика → Отчёт по удержаниям → Габариты упаковки → Занижение габаритов → Скачать Excel.</p>
   <div className="penalty-fields"><label>Начало периода<input type="date" disabled={busy} value={dateFrom} onChange={e=>{setDateFrom(e.target.value);invalidate()}}/></label><label>Конец периода<input type="date" disabled={busy} value={dateTo} onChange={e=>{setDateTo(e.target.value);invalidate()}}/></label></div>
   <label className="penalty-file">Исходный Excel (до 10 МБ)<input type="file" accept=".xlsx" disabled={busy} onChange={e=>choose(e.target.files?.[0]||null)}/></label>
   <button type="button" className="primary" disabled={!file||busy} onClick={inspect}>{busy?'Выполняется…':'Разобрать отчёт'}</button>
   {report&&<div className="penalty-counts"><span>Строк: <b>{report.rows}</b></span><span>Уникальных замеров: <b>{report.measurements}</b></span><span>Противоречий: <b>{report.conflicts}</b></span></div>}
  </section>
  {report&&<section className="penalty-card"><h2>2. Выберите артикул и замер</h2><p>Повторные строки одного замера сгруппированы, но исходный отчёт не изменяется. Суммы удержаний и сторно не складываются автоматически.</p>
   <label>Поиск по артикулу, ID замера или предмету<input value={query} disabled={busy} onChange={e=>{setQuery(e.target.value);setOffset(0)}}/></label>
   <div className="penalty-table" tabIndex={0} aria-label="Замеры"><table><thead><tr><th>Артикул / ID замера</th><th>Предмет</th><th>Карточка (Ш×Д×В)</th><th>Склад (Ш×Д×В)</th><th>Строк</th><th>Действие</th></tr></thead><tbody>{filtered.slice(offset,offset+30).map(r=><tr key={keyOf(r)} className={selected===keyOf(r)?'selected':''}><td><b>{r.nm_id}</b><br/>{r.measurement_id}</td><td>{r.subject||'—'}</td><td>{dims(r.card)}</td><td>{dims(r.warehouse)}{r.difference&&<small>Разница: {r.difference}</small>}</td><td>{r.rows.length}</td><td><button disabled={busy||r.conflict} onClick={()=>chooseRow(r)}>{r.conflict?'Сверить XLSX':selected===keyOf(r)?'Выбран':'Выбрать'}</button></td></tr>)}</tbody></table></div>
   {!filtered.length&&<p>Замеров не найдено.</p>}<div className="penalty-pagination"><button disabled={busy||offset===0} onClick={()=>setOffset(n=>Math.max(0,n-30))}>Назад</button><span>{filtered.length?offset+1:0}–{Math.min(offset+30,filtered.length)} из {filtered.length}</span><button disabled={busy||offset+30>=filtered.length} onClick={()=>setOffset(n=>n+30)}>Далее</button></div>
  </section>}
  {row&&<section className="penalty-card"><h2>3. Подтвердите основание</h2><div className="penalty-fields"><label>Артикул товара WB<input readOnly value={row.nm_id}/></label><label>ID замера<input readOnly value={row.measurement_id}/></label></div>
   <p>Откройте фотографии контрольного замера в отчёте WB и сравните с фактической индивидуальной упаковкой. Отсутствие стикера на фото само по себе не является доказательством.</p>
   <label>Причина обращения<select disabled={busy} value={ground} onChange={e=>{setGround(e.target.value);invalidate()}}><option value="">Выберите после сверки</option>{grounds.map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
   <label>Что именно подтверждают материалы (15–350 символов)<textarea disabled={busy} rows={4} maxLength={350} value={evidence} onChange={e=>{setEvidence(e.target.value);invalidate()}} placeholder="Опишите наблюдаемое расхождение, не предполагая вину без доказательств."/><small>{evidence.length}/350</small></label>
   <label>Дата новой поставки для переобмера, если известна<input type="date" disabled={busy} value={supply} onChange={e=>{setSupply(e.target.value);invalidate()}}/></label>
   {!supply&&<p className="muted">Уточните условия переобмера и необходимость новой поставки перед отправкой.</p>}
   <label className="penalty-file">Проверенные фотографии замеров (необязательно)<input disabled={busy} type="file" multiple accept=".jpg,.jpeg,.png" onChange={e=>attach(Array.from(e.target.files||[]))}/><small>{photos.length} из 3 · вместе с Excel до 10 МБ</small></label>
   <label className="penalty-confirm"><input type="checkbox" disabled={busy} checked={reviewed} onChange={e=>{setReviewed(e.target.checked);setDraft(null);setNotice('')}}/><span>Подтверждаю, что отчёт относится к выбранному магазину и периоду, а описание соответствует проверенным фотографиям, истории габаритов и обстоятельствам замера.</span></label>
   <button className="primary" disabled={busy||!valid} onClick={prepare}>Подготовить текст обращения</button>
  </section>}
  {draft&&row&&<section className="penalty-card"><div className="penalty-heading"><h2>4. Готовый пакет документов</h2><span className="penalty-badge">Черновик · не отправлен</span></div>
   <p><b>Категория:</b> {draft.category}<br/><b>Тема:</b> {draft.topic}</p>
   <div className="penalty-copy"><button onClick={()=>void copy(row.nm_id)}>Копировать артикул</button><button onClick={()=>void copy(row.measurement_id)}>Копировать ID замера</button></div>
   <textarea readOnly value={draft.message} rows={12} aria-label="Текст обращения"/><div className="penalty-copy"><button onClick={()=>void copy(draft.message)}>Копировать текст</button><button disabled={busy} onClick={download}>Скачать ZIP-пакет</button><button className="primary" disabled={busy} onClick={enqueue}>Добавить в очередь</button></div>
   <p>В архиве — исходный Excel без изменений, текст, инструкция, сведения о замере и выбранные фотографии. Распакуйте архив и прикрепите Excel и фото к диалогу WB отдельно. Сторно подтверждается только ответом WB и финансовым отчётом.</p>
  </section>}
  <p className="penalty-footnote">Файлы не сохраняются в базе ассистента: скачайте пакет документов перед уходом со страницы или сменой магазина. Номер диалога и статус обращения проверяются в кабинете WB.</p>
  </div>
  <div id="penalty-automation" className="penalty-panel" hidden={tab!=='automation'}>
   <div className="penalty-journal-head"><h2>Источники и настройки</h2><button type="button" onClick={()=>setTab('journal')}>Свернуть источники</button></div>
   {tab==='automation'&&<><PenaltyConnection key={storeId} storeId={storeId} onStatus={setConnectionConfigured} onChecks={setConnectionChecks} onChanged={()=>{setConnectionRevision(n=>n+1);setJournalRevision(n=>n+1);setFinanceFocus(undefined);setEvidenceFocus(undefined);choose(null)}}/><FbsMonitor key={storeId+':'+connectionRevision} storeId={storeId} connected={connectionConfigured} check={connectionChecks?.fbs}/></>}

   {tab==='automation'&&<DimensionMonitor key={storeId+':'+connectionRevision} storeId={storeId} connected={connectionConfigured} onPrepare={()=>addEvidence(financeFocus)} focusCase={financeFocus} check={connectionChecks?.dimensions} onClearFocus={()=>setFinanceFocus(undefined)}/>}
  </div>
 </section>;
}
