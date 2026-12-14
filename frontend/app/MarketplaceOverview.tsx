'use client';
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
export default function MarketplaceOverview({overview,busy,onPeriod,onSelect,activeId='',days}:{overview:Overview|null;busy:boolean;onPeriod:(days:number)=>void;onSelect:(id:string)=>void;activeId?:string;days?:number}){
 const selectedDays=days??overview?.days??30;
 const loaded=Array.isArray(overview?.stores)&&overview?.days===selectedDays&&Boolean(overview?.totals);
 const totals=loaded?overview!.totals:null,stores=loaded?overview!.stores:[];
 const negativeRate=analyticsRate(totals?.reviews_negative,totals?.reviews);
 const answered=totals&&typeof totals.reviews_answered==='number'&&typeof totals.questions_answered==='number'?totals.reviews_answered+totals.questions_answered:undefined;
 const volume=totals?totals.reviews+totals.questions:undefined;
 const answerRate=analyticsRate(answered,volume);
 return <section className="market-overview analytics-overview" aria-busy={!loaded}>
  <header className="analytics-heading"><div><p className="eyebrow">ОБРАТНАЯ СВЯЗЬ ПОКУПАТЕЛЕЙ</p><h1>Аналитика</h1><p className="muted">Все магазины · сравнение маркетплейсов</p></div><div className="analytics-period" role="group" aria-label="Период аналитики">{periods.map(([value,label])=><button type="button" key={value} aria-pressed={selectedDays===value} disabled={busy} onClick={()=>onPeriod(value)}>{label}</button>)}</div></header>
  <div className="analytics-kpis">
   <article className="analytics-kpi"><div className="analytics-kpi-top"><span>Отзывы без ответа</span><i className="analytics-kpi-icon"><AppIcon name="Отзывы"/></i></div><strong><AnimatedNumber value={totals?.reviews_unanswered}/></strong><small>{totals?'из '+number(totals.reviews)+' отзывов':'Загружаем данные'}</small></article>
   <article className="analytics-kpi"><div className="analytics-kpi-top"><span>Вопросы без ответа</span><i className="analytics-kpi-icon blue"><AppIcon name="Вопросы"/></i></div><strong><AnimatedNumber value={totals?.questions_unanswered}/></strong><small>{totals?'из '+number(totals.questions)+' вопросов':'Загружаем данные'}</small></article>
   <article className="analytics-kpi"><div className="analytics-kpi-top"><span>Доля ответов</span><i className="analytics-kpi-icon green"><AppIcon name="check"/></i></div><strong><AnimatedNumber value={answerRate} digits={1}/>{answerRate!==null&&<em>%</em>}</strong><small>{answered===undefined?'Отзывы и вопросы':number(answered)+' с ответом'}</small></article>
   <article className="analytics-kpi"><div className="analytics-kpi-top"><span>Негативные отзывы</span><i className="analytics-kpi-icon amber"><AppIcon name="Отзывы"/></i></div><strong><AnimatedNumber value={totals?.reviews_negative}/></strong><small>{negativeRate===null?'Оценки 1–3★':number(negativeRate)+'% всех отзывов · 1–3★'}</small></article>
  </div>
  <section className="analytics-panel">
   <div className="analytics-panel-heading"><div><h2>Сравнение магазинов</h2><p>Выберите магазин для подробного анализа ниже.</p></div><span className="analytics-meta">{loaded?stores.length+' магаз.':'Загрузка…'}</span></div>
   {stores.length?<div className="analytics-market-list">{stores.map(store=><article key={store.id} className={'analytics-market-row'+(store.id===activeId?' is-selected':'')}>
    <div className="analytics-market-identity"><span className={'analytics-market-mark '+store.provider} aria-hidden="true">{marks[store.provider]||'М'}</span><div><small>{names[store.provider]||store.provider}</small><strong>{store.name}</strong>{!store.connected&&<span className="analytics-disconnected">API не подключён</span>}</div></div>
    <div className="analytics-market-workload"><div className="analytics-market-count"><small>Отзывы без ответа</small><b>{number(store.reviews_unanswered)}</b><span>из {number(store.reviews)}</span></div><div className="analytics-market-count"><small>Вопросы без ответа</small><b>{number(store.questions_unanswered)}</b><span>из {number(store.questions)}</span></div></div>
    <div className="analytics-market-backlog"><span>Без ответа и черновика</span><b>{typeof store.reviews_drafts==='number'&&typeof store.reviews_unanswered==='number'?number(Math.max(0,store.reviews_unanswered-store.reviews_drafts)):'—'}</b></div>
    <div className="analytics-market-rates"><RateBar label="Ответы на отзывы" count={store.reviews_answered} total={store.reviews}/><RateBar label="Ответы на вопросы" count={store.questions_answered} total={store.questions}/></div>
    <div className="analytics-market-negative"><RateBar label="Негатив · 1–3★" count={store.reviews_negative} total={store.reviews} tone="negative"/><small>{number(store.reviews_negative)} отзывов</small></div>
    <button type="button" className="analytics-market-select" aria-pressed={store.id===activeId} disabled={busy||store.id===activeId} onClick={()=>onSelect(store.id)}>{store.id===activeId?'Выбранный магазин':store.can_operate===false?'Просмотр':'Подробнее'}{store.id!==activeId&&<span aria-hidden="true"> →</span>}</button>
   </article>)}</div>:<p className="analytics-empty" role="status">{loaded?'Магазинов для сравнения пока нет.':'Загружаем сравнение магазинов…'}</p>}
   <p className="analytics-footnote">Доля ответов рассчитана по синхронизированным обращениям с ответом, независимо от способа публикации. Период — дата создания обращения. Наличие черновика не означает готовность к публикации.</p>
  </section>
 </section>;
}
