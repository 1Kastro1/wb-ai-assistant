'use client';
import {useEffect,useState} from 'react';
import {api} from './client';
import AppIcon from './AppIcon';
import {AnimatedNumber} from './WorkspaceMotion';
import './reply-library.css';
import ReviewPolicyCampaign from './ReviewPolicyCampaign';
import ReplyTemplates from './ReplyTemplates';
type Row=Record<string,any>;
type Tab='overview'|'templates'|'attention'|'retry'|'verified'|'history'|'reconciling';
type Cases={key:string;items:Row[];total:number;error?:string};
const markets:Record<string,string>={yandex:'Яндекс Маркет',wb:'Wildberries',ozon:'Ozon'};
const marks:Record<string,string>={yandex:'Я',wb:'W',ozon:'O'};
const statuses:Record<string,string>={reconciling:'Ждём подтверждения площадки',verified:'Подтверждён',verified_reference:'Проверенный образец',attention:'Нужно решение',retry:'Запланирован повтор',blocked:'Нужна настройка сервиса',technical_attention:'Повторы остановлены · нужен сервис',removed:'Отзыв удалён'};
const tabs=[['overview','Обзор'],['templates','Шаблоны'],['attention','Требуют внимания'],['reconciling','Сверка отправок'],['retry','Повторы'],['history','История']] as const;
const number=(value:unknown)=>typeof value==='number'&&Number.isFinite(value)?value.toLocaleString('ru-RU'):'—';
const numeric=(value:unknown)=>typeof value==='number'&&Number.isFinite(value)?Math.max(0,value):0;
export function libraryProgress(checked:unknown,total:unknown){
 const denominator=numeric(total);
 return denominator?Math.min(100,numeric(checked)/denominator*100):null;
}
function status(job:Row|null|undefined){
 if(!job)return {label:'Нет активной проверки',tone:'neutral'};
 if(job.status==='completed')return {label:'Проверка завершена',tone:'success'};
 if(job.status==='failed'||job.status==='interrupted')return {label:'Требуется проверка',tone:'warning'};
 if(job.status==='cancelled')return {label:'Проверка остановлена',tone:'neutral'};
 if(job.status==='running')return {label:'Обработка продолжается',tone:'active'};
 if(job.status==='queued')return {label:job.retry_at>Date.now()/1000?'Ожидает повтора':'В очереди',tone:'active'};
 return {label:'Статус уточняется',tone:'neutral'};
}
function progressLabel(value:number|null){return value===null?'—':value.toLocaleString('ru-RU',{maximumFractionDigits:2})+'%'}
function Progress({checked,total,label}:{checked:unknown;total:unknown;label:string}){
 const value=libraryProgress(checked,total);
 return <div className="library-progress-line"><div className="library-progress-values"><span>{number(checked)} из {number(total)}</span><b>{progressLabel(value)}</b></div><div className="library-progress-track" role="img" aria-label={label+': '+progressLabel(value)}><i style={{width:(value??0)+'%'}}/></div></div>;
}
export function ReplyLibraryOverview({data,onTab}:{data:Row|null;onTab:(value:Tab)=>void}){
 const job=data?.job,stages:Row[]=job?.stages||[],counts=data?.counts||{};
 const tiles=[
  {label:'Уникальные образцы',value:data?.library?.unique_templates,tab:'templates',icon:'Библиотека ответов',tone:'purple'},
  {label:'Подтверждённые отзывы',value:data?numeric(counts.verified):undefined,tab:'verified',icon:'check',tone:'green'},
  {label:'Требуют внимания',value:data?numeric(counts.attention):undefined,tab:'attention',icon:'Отзывы',tone:'amber'},
  {label:'Повторы и сбои',value:data?numeric(counts.retry)+numeric(counts.blocked)+numeric(counts.technical_stopped):undefined,tab:'retry',icon:'История действий',tone:'blue'}
 ] as const;
 return <div className="library-overview" aria-busy={!data}>
  <div className="library-metrics">{tiles.map(tile=><button type="button" className={'library-metric '+tile.tone} key={tile.tab} onClick={()=>onTab(tile.tab)}><span className="library-metric-top"><span>{tile.label}</span><i><AppIcon name={tile.icon}/></i></span><strong><AnimatedNumber value={tile.value}/></strong><small>Открыть <span aria-hidden="true">→</span></small></button>)}</div>
  {job?<section className="library-scan">
   <header className="library-panel-heading"><div><h2>Проверка библиотеки</h2><p>Все магазины · последняя проверка архива</p></div><span className={'library-state '+status(job).tone}>{status(job).label}</span></header>
   <div className="library-total-progress"><Progress checked={job.checked} total={job.total} label="Общий прогресс проверки"/><div className="library-progress-stats"><span>Подтверждено <b>{number(counts.verified)}</b></span><span>Требуют внимания <b>{number(counts.attention)}</b></span></div></div>
   {stages.length>0&&<div className="library-market-grid">{stages.map((stage,index)=>{
    const state=stage.completed_at?{label:'Завершено',tone:'success'}:job.status==='failed'||job.status==='cancelled'||job.status==='interrupted'?{label:'Остановлено',tone:'warning'}:job.status==='completed'?{label:'Проверка завершена',tone:'neutral'}:stage.scan_finished?{label:'Ожидает повторов',tone:'warning'}:index===job.stage?{label:job.status==='running'?'Проверяется':'Следующий в очереди',tone:'active'}:{label:'В очереди',tone:'neutral'};
    return <article className="library-market" key={stage.account_id+':'+stage.marketplace}><div className="library-market-heading"><div className="library-market-identity"><i className={'library-market-mark '+stage.marketplace}>{marks[stage.marketplace]||'М'}</i><strong>{markets[stage.marketplace]||stage.marketplace}</strong></div><span className={'library-state '+state.tone}>{state.label}</span></div><Progress checked={stage.checked} total={stage.total} label={'Проверка '+(markets[stage.marketplace]||stage.marketplace)}/><small>Подтверждено: <b>{number(stage.verified)}</b></small></article>
   })}</div>}
   {['failed','interrupted'].includes(job.status)&&job.message&&<p className="library-feedback warning" role="status">{job.message}</p>}
   <p className="library-footnote">Подтверждённый образец прошёл проверку контекста и правил. Это не число опубликованных ответов.</p>
  </section>:<div className="library-placeholder" role="status">{data?'Проверка архива ещё не запускалась.':'Загружаем состояние библиотеки…'}</div>}
  {data&&(data.safe_mode||data.maintenance)&&<div className="library-feedback warning"><AppIcon name="shield"/><div>{data.safe_mode&&<strong>Отправка ответов заблокирована.</strong>}{data.maintenance&&<p>Ассистент проверяет архив ответов в фоне.</p>}</div></div>}
 </div>;
}
export function CaseCard({item,onRule,onOpen}:{item:Row;onRule?:(rule:Row)=>void;onOpen?:(item:Row)=>void}){
 const tone=['verified','verified_reference'].includes(item.status)?'success':['retry','reconciling'].includes(item.status)?'active':'warning';
 return <article className="card library-case"><header className="library-case-heading"><div><small>{markets[item.marketplace]||item.marketplace} · <span className="library-case-rating">{item.rating} ★</span></small><h3>{item.product}</h3></div><span className={'library-state '+tone}>{statuses[item.status]||item.status}</span></header>
  <blockquote>{item.review_text||'Оценка без текста'}</blockquote>
  {item.issues?.length>0&&<div className="library-case-issues"><strong>{item.status==='retry'?'Причина предыдущей попытки':'Результат проверки'}</strong><ul className="library-issues">{item.issues.map((issue:string,index:number)=><li key={index}>{issue}</li>)}</ul></div>}
  {item.category==='publication'&&<p className="library-footnote">{item.status==='reconciling'?'Повторная отправка заблокирована, чтобы избежать дубля.':'Требуется сверка с маркетплейсом, а не новое правило текста.'}</p>}
  {item.suggestion&&<div className="library-suggestion"><b>{item.suggestion.enabled?'Правило включено':'Создан проект правила'}</b><p>{item.suggestion.text}</p>{onRule&&<button type="button" onClick={()=>onRule(item.suggestion)}>Открыть в правилах</button>}</div>}
  <details className="library-case-extra"><summary>Ответ и история проверки <AppIcon name="chevron"/></summary><p className="library-answer">{item.answer||'Текст ответа отсутствует'}</p><small>Попыток: {item.attempts} · {new Date(item.updated_at).toLocaleString('ru-RU')}{item.retry_at>0?' · повтор не раньше '+new Date(item.retry_at*1000).toLocaleString('ru-RU'):''}</small></details>
  {onOpen&&<button type="button" className="library-open-review" onClick={()=>onOpen(item)}>Открыть отзыв →</button>}
 </article>;
}
export default function ReplyLibraryStatus({onRule,onOpen}:{onRule?:(rule:Row)=>void;onOpen?:(item:Row)=>void}){
 const [data,setData]=useState<Row|null>(null),[error,setError]=useState(''),[tab,setTab]=useState<Tab>('overview');
 const [result,setResult]=useState<Cases|null>(null),[offset,setOffset]=useState(0),[revision,setRevision]=useState(0),[loading,setLoading]=useState(false),[advanced,setAdvanced]=useState(false);
 const key=tab+':'+offset+':'+(data?.job?.id||'');
 const current=result?.key===key?result:null;
 const isCase=tab!=='overview'&&tab!=='templates';
 useEffect(()=>{let active=true;let timer:ReturnType<typeof setTimeout>;
  async function load(){try{const result=await api('/review-library/status','GET',undefined,15000);if(active){setData(result);setError('')}}catch{if(active)setError('Не удалось обновить библиотеку. Показаны последние доступные данные.')}finally{if(active)timer=setTimeout(load,document.hidden?30000:15000)}}
  void load();return()=>{active=false;clearTimeout(timer)};
 },[]);
 useEffect(()=>{if(!isCase)return;let active=true;setLoading(true);
  api('/review-library/cases?view='+tab+'&offset='+offset+'&limit=20','GET',undefined,15000).then(value=>{if(active){if(offset>0&&!value.items.length&&value.total<=offset)setOffset(Math.max(0,Math.floor(Math.max(0,value.total-1)/20)*20));else setResult({key,items:value.items,total:value.total})}}).catch(()=>{if(active)setResult({key,items:[],total:0,error:'Не удалось загрузить список.'})}).finally(()=>{if(active)setLoading(false)});
  return()=>{active=false};
 },[isCase,tab,offset,key,revision,data?.counts?.checked,data?.counts?.verified,data?.counts?.attention,data?.counts?.retry,data?.counts?.blocked,data?.counts?.technical_stopped,data?.counts?.reconciling]);
 function changeTab(next:Tab){setTab(next);setOffset(0);setAdvanced(false);setRevision(n=>n+1)}
 const nav=tab==='verified'?[...tabs,['verified','Подтверждённые'] as const]:tabs;
 return <section className="reply-library" aria-label="Библиотека ответов">
  <header className="library-heading"><div><p className="eyebrow">ПРОВЕРЕННЫЕ ОТВЕТЫ</p><h1>Библиотека ответов</h1></div><span className={'library-state '+(data?status(data.job).tone:'neutral')}>{data?status(data.job).label:'Загрузка…'}</span></header>
  {error&&<p role="status" className="library-feedback warning">{error}</p>}
  <div className="library-tabs" role="group" aria-label="Разделы библиотеки">{nav.map(([id,label])=><button key={id} type="button" aria-pressed={tab===id} onClick={()=>changeTab(id)}>{label}</button>)}</div>
  <div className="library-panel" aria-label={nav.find(([id])=>id===tab)?.[1]} aria-busy={isCase&&(loading||!current)}>
   {tab==='templates'?<ReplyTemplates/>:tab==='overview'?<ReplyLibraryOverview data={data} onTab={changeTab}/>:<>
    <div className="library-case-list-heading"><div><h2>{nav.find(([id])=>id===tab)?.[1]}</h2><p>{tab==='reconciling'?'Ассистент проверяет, появился ли ответ на площадке':tab==='attention'?'Неподтверждённые ответы и причины':tab==='retry'?'Технические сбои и запланированные повторы':tab==='verified'?'Ответы, прошедшие проверку':'Результаты последней проверки'}</p></div>{current&&!current.error&&<span className="library-meta">{number(current.total)} записей</span>}</div>
    {!current?<p className="library-placeholder" role="status">Загружаем список…</p>:current.error?<div className="library-placeholder" role="alert">{current.error}<button type="button" onClick={()=>setRevision(n=>n+1)}>Повторить</button></div>:current.items.length?<div className="library-cases">{current.items.map(item=><CaseCard key={item.review_id} item={item} onRule={onRule} onOpen={onOpen}/>)}</div>:<div className="library-placeholder">В этом разделе пока нет случаев.</div>}
    {current&&!current.error&&(current.total>20||offset>0)&&<div className="library-pagination"><button type="button" disabled={loading||offset===0} onClick={()=>setOffset(Math.max(0,offset-20))}>Назад</button><span>{offset+1}–{Math.min(offset+20,current.total)} из {number(current.total)}</span><button type="button" disabled={loading||offset+20>=current.total} onClick={()=>setOffset(offset+20)}>Далее</button></div>}
   </>}
  </div>
  {tab==='overview'&&<details className="library-advanced" onToggle={event=>setAdvanced(event.currentTarget.open)}><summary>Дополнительные сведения и обслуживание <AppIcon name="chevron"/></summary>
   <div className="library-advanced-content"><p>Один текст хранится один раз. Для каждого применения отдельно проверяются товар, отзыв, оценка, факты и правила магазина.</p><p>По готовому образцу обработано: {number(data?.job?.template_reused)}. Исправленные образцы для опубликованных ответов: {number(data?.job?.corrected_references)}.</p><p>{data?data.auto_case_rules_enabled?'Автодобавление правил включено.':'Автодобавление правил выключено.':'Настройки загружаются.'} Новое правило не подтверждает ответ; опубликованные тексты сохраняются.</p>{advanced&&<ReviewPolicyCampaign/>}</div>
  </details>}
 </section>;
}
