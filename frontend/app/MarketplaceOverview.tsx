'use client';
import {useState} from 'react';
import {AnimatedNumber} from './WorkspaceMotion';
import AppIcon from './AppIcon';
import './analytics-workspace.css';

type Counts={reviews:number;reviews_unanswered:number;reviews_negative:number;reviews_answered:number;reviews_drafts:number;questions:number;questions_unanswered:number;questions_answered:number;questions_drafts:number};
type Store=Counts&{id:string;name:string;provider:string;connected:boolean;can_operate?:boolean};
type Overview={days:number;totals:Counts;stores:Store[]};
const names:Record<string,string>={wb:'Wildberries',ozon:'Ozon',yandex:'Яндекс Маркет'};
const marks:Record<string,string>={wb:'W',ozon:'O',yandex:'Я'};
const number=(n:number|undefined)=>typeof n==='number'&&Number.isFinite(n)?n.toLocaleString('ru-RU'):'—';
const periods=[[7,'7 дней'],[30,'30 дней'],[90,'90 дней'],[0,'Всё время']] as const;
export function analyticsRate(count:number|undefined,total:number|undefined){
 return typeof count==='number'&&typeof total==='number'&&Number.isFinite(count)&&Number.isFinite(total)&&total>0?Math.round(Math.max(0,Math.min(1,count/total))*1000)/10:null;
}
export function RateBar({label,count,total,tone='positive'}:{label:string;count:number|undefined;total:number|undefined;tone?:'positive'|'negative'}){
 const rate=analyticsRate(count,total);
 return <div className={'analytics-rate '+tone}><div><span>{label}</span><b>{rate===null?'—':number(rate)+'%'}</b></div><div className="analytics-rate-track" role="img" aria-label={label+': '+(rate===null?'нет данных':number(rate)+'%')}><i style={{width:(rate??0)+'%'}}/></div></div>;
}
export function AnalyticsRing({value,tone='mint'}:{value:number|null;tone?:'mint'|'violet'}){
 const rate=typeof value==='number'&&Number.isFinite(value)?Math.max(0,Math.min(100,value)):0;
 return <svg className={'analytics-ring '+tone} viewBox="0 0 100 100" aria-hidden="true" focusable="false"><circle className="analytics-ring-track" cx="50" cy="50" r="41" pathLength="100"/><circle className="analytics-ring-value" cx="50" cy="50" r="41" pathLength="100" strokeDasharray={rate+' 100'} transform="rotate(-90 50 50)"/><circle className="analytics-ring-center" cx="50" cy="50" r="3"/></svg>;
}
function totalAnswered(c:Counts|undefined|null){
 return c&&Number.isFinite(c.reviews_answered)&&Number.isFinite(c.questions_answered)?c.reviews_answered+c.questions_answered:undefined;
}
function totalVolume(c:Counts|undefined|null){
 return c&&Number.isFinite(c.reviews)&&Number.isFinite(c.questions)?c.reviews+c.questions:undefined;
}
function workload(c:Counts){
 return Number.isFinite(c.reviews_unanswered)&&Number.isFinite(c.questions_unanswered)?c.reviews_unanswered+c.questions_unanswered:null;
}
type Sort='original'|'workload'|'coverage'|'negative';
export function sortAnalyticsStores(stores:Store[],sort:Sort){
 if(sort==='original')return stores;
 const metric=(s:Store)=>sort==='workload'?workload(s):sort==='coverage'?analyticsRate(totalAnswered(s),totalVolume(s)):analyticsRate(s.reviews_negative,s.reviews);
 return [...stores].sort((a,b)=>{
  const left=metric(a),right=metric(b);
  if(left===null)return right===null?0:1;
  if(right===null)return -1;
  return sort==='coverage'?left-right:right-left;
 });
}
function Meter({rate,label}:{rate:number|null;label:string}){
 return <div className="analytics-kpi-meter"><div className="analytics-rate-track" role="img" aria-label={label+': '+(rate===null?'нет данных':number(rate)+'%')}><i style={{width:(rate??0)+'%'}}/></div><small>{rate===null?'—':number(rate)+'%'}</small></div>;
}
export default function MarketplaceOverview({overview,busy,onPeriod,onSelect,activeId='',days}:{overview:Overview|null;busy:boolean;onPeriod:(days:number)=>void;onSelect:(id:string)=>void;activeId?:string;days?:number}){
 const [sort,setSort]=useState<Sort>('original');
 const selectedDays=days??overview?.days??30;
 const loaded=Array.isArray(overview?.stores)&&overview?.days===selectedDays&&Boolean(overview?.totals);
 const totals=loaded?overview!.totals:null,stores=loaded?overview!.stores:[];
 const negativeRate=analyticsRate(totals?.reviews_negative,totals?.reviews);
 const answered=totalAnswered(totals),volume=totalVolume(totals),answerRate=analyticsRate(answered,volume);
 const ranked=sortAnalyticsStores(stores,sort);
 return <section className="market-overview analytics-overview" aria-busy={!loaded}>
  <header className="analytics-heading"><div><p className="eyebrow">ЦЕНТР АНАЛИТИКИ</p><h1>Аналитика</h1><p className="muted">Обратная связь · нагрузка · качество работы магазинов</p></div><div className="analytics-period" role="group" aria-label="Период аналитики">{periods.map(([value,label])=><button type="button" key={value} aria-pressed={selectedDays===value} disabled={busy} onClick={()=>onPeriod(value)}>{label}</button>)}</div></header>
  <div className="analytics-kpis">
   <article className="analytics-kpi" data-tone="violet"><div className="analytics-kpi-top"><span>Отзывы без ответа</span><i className="analytics-kpi-icon"><AppIcon name="Отзывы"/></i></div><strong><AnimatedNumber value={totals?.reviews_unanswered}/></strong><small>{totals?'из '+number(totals.reviews)+' отзывов':'Загружаем данные'}</small><Meter rate={analyticsRate(totals?.reviews_unanswered,totals?.reviews)} label="Отзывы без ответа"/></article>
   <article className="analytics-kpi" data-tone="blue"><div className="analytics-kpi-top"><span>Вопросы без ответа</span><i className="analytics-kpi-icon blue"><AppIcon name="Вопросы"/></i></div><strong><AnimatedNumber value={totals?.questions_unanswered}/></strong><small>{totals?'из '+number(totals.questions)+' вопросов':'Загружаем данные'}</small><Meter rate={analyticsRate(totals?.questions_unanswered,totals?.questions)} label="Вопросы без ответа"/></article>
   <article className="analytics-kpi analytics-coverage-kpi" data-tone="mint"><div className="analytics-kpi-top"><span>Доля ответов</span><i className="analytics-kpi-icon green"><AppIcon name="check"/></i></div><div className="analytics-coverage-value"><div><strong><AnimatedNumber value={answerRate} digits={1}/>{answerRate!==null&&<em>%</em>}</strong><small>{answered===undefined?'Отзывы и вопросы':number(answered)+' с ответом'}</small></div><AnalyticsRing value={answerRate}/></div><small>{volume===undefined?'Синхронизированные обращения':'из '+number(volume)+' обращений'}</small></article>
   <article className="analytics-kpi" data-tone="amber"><div className="analytics-kpi-top"><span>Негативные отзывы</span><i className="analytics-kpi-icon amber"><AppIcon name="Отзывы"/></i></div><strong><AnimatedNumber value={totals?.reviews_negative}/></strong><small>{negativeRate===null?'Оценки 1–3★':number(negativeRate)+'% всех отзывов · 1–3★'}</small><Meter rate={negativeRate} label="Доля оценок 1–3 звезды"/></article>
  </div>
  <section className="analytics-panel analytics-comparison">
   <div className="analytics-panel-heading"><div><p className="analytics-section-kicker">01 / МАРКЕТПЛЕЙСЫ</p><h2>Сравнение магазинов</h2><p>Выберите магазин для подробного анализа ниже.</p></div><div className="analytics-tools"><span className="analytics-meta">{loaded?stores.length+' магаз.':'Загрузка…'}</span><label>Сортировка<select aria-label="Сортировка магазинов" value={sort} onChange={event=>setSort(event.target.value as Sort)} disabled={!loaded}><option value="original">Порядок магазинов</option><option value="workload">Больше без ответа</option><option value="coverage">Меньше доля ответов</option><option value="negative">Выше доля негатива</option></select></label></div></div>
   {ranked.length?<div className="analytics-market-list">{ranked.map(store=>{
    const rate=analyticsRate(totalAnswered(store),totalVolume(store));
    return <article key={store.id} data-provider={store.provider} className={'analytics-market-row'+(store.id===activeId?' is-selected':'')}>
    <div className="analytics-market-identity"><span className={'analytics-market-mark '+store.provider} aria-hidden="true">{marks[store.provider]||'М'}</span><div><small>{names[store.provider]||store.provider}</small><strong>{store.name}</strong>{!store.connected&&<span className="analytics-disconnected">API не подключён</span>}</div><span className="analytics-store-rate" title="Общая доля отзывов и вопросов с ответом">{rate===null?'—':number(rate)+'%'}<small>с ответом</small></span></div>
    <div className="analytics-market-workload"><div className="analytics-market-count"><small>Отзывы без ответа</small><b>{number(store.reviews_unanswered)}</b><span>из {number(store.reviews)}</span></div><div className="analytics-market-count"><small>Вопросы без ответа</small><b>{number(store.questions_unanswered)}</b><span>из {number(store.questions)}</span></div></div>
    <div className="analytics-market-backlog"><span>Без ответа и черновика</span><b>{typeof store.reviews_drafts==='number'&&typeof store.reviews_unanswered==='number'?number(Math.max(0,store.reviews_unanswered-store.reviews_drafts)):'—'}</b></div>
    <div className="analytics-market-rates"><RateBar label="Ответы на отзывы" count={store.reviews_answered} total={store.reviews}/><RateBar label="Ответы на вопросы" count={store.questions_answered} total={store.questions}/></div>
    <div className="analytics-market-negative"><RateBar label="Негатив · 1–3★" count={store.reviews_negative} total={store.reviews} tone="negative"/><small>{number(store.reviews_negative)} отзывов</small></div>
    <button type="button" className="analytics-market-select" aria-pressed={store.id===activeId} disabled={busy||store.id===activeId} onClick={()=>onSelect(store.id)}>{store.id===activeId?'Выбранный магазин':store.can_operate===false?'Просмотр':'Подробнее'}{store.id!==activeId&&<span aria-hidden="true"> →</span>}</button>
   </article>})}</div>:<p className="analytics-empty" role="status">{loaded?'Магазинов для сравнения пока нет.':'Загружаем сравнение магазинов…'}</p>}
   <p className="analytics-footnote">Доля ответов рассчитана по синхронизированным обращениям с ответом, независимо от способа публикации. Период — дата создания обращения. Наличие черновика не означает готовность к публикации.</p>
  </section>
 </section>;
}
