'use client';
import {AnimatedNumber} from './WorkspaceMotion';
import {analyticsRate,RateBar,AnalyticsRing} from './MarketplaceOverview';
import './analytics-workspace.css';
type Row=Record<string,any>;
const fmt=(value:number|undefined)=>typeof value==='number'&&Number.isFinite(value)?value.toLocaleString('ru-RU'):'—';
export default function AnalyticsStoreSummary({name,stats,quality,days,storeId,onOpenQueue}:{name:string;stats:Row;quality:Row;days:number;storeId:string;onOpenQueue?:(negativeText:boolean)=>void}){
 const data=stats.period_days===days&&typeof stats.total==='number'&&!stats.product_id?stats:null;
 const checks=quality.period_days===days&&quality.store_id===storeId&&typeof quality.scored==='number'?quality:null;
 const total=data?.total,negative=data?.negative;
 const positive=data&&data.rating_distribution?Number(data.rating_distribution['4']||0)+Number(data.rating_distribution['5']||0):undefined;
 const distributionKnown=typeof total==='number'&&total>0&&typeof positive==='number'&&Number.isFinite(positive)&&positive>=0&&typeof negative==='number'&&Number.isFinite(negative)&&negative>=0&&positive+negative===total;
 const positiveShare=distributionKnown?analyticsRate(positive,total):null,negativeShare=distributionKnown?analyticsRate(negative,total):null;
 const share=analyticsRate(negative,total);
 const scored=checks?.scored;
 return <section className="analytics-store-summary" aria-busy={!data}>
  <header className="analytics-store-heading"><div><p className="eyebrow">02 / ВЫБРАННЫЙ МАГАЗИН</p><h2>{name||'Магазин'}</h2></div><span className="analytics-meta">{days?'Последние '+days+' дней':'Всё время'}</span></header>
  <div className="analytics-store-grid">
   <article className="analytics-panel analytics-rating-panel">
    <div className="analytics-panel-heading"><h3>Оценки покупателей</h3><span className="analytics-meta">{fmt(total)} отзывов</span></div>
    <div className="analytics-rating-content"><div className="analytics-average"><div className="analytics-average-ring"><AnalyticsRing tone="violet" value={total>0&&Number.isFinite(data?.average)?data!.average*20:null}/><div><strong><AnimatedNumber value={total>0?data?.average:null} digits={2}/></strong><small>из 5 ★</small></div></div><span>Средняя оценка</span><small>{total===undefined?'Загрузка…':total===0?'Нет отзывов':positive===undefined?'Распределение уточняется':fmt(positive)+' положительных · 4–5★'}</small></div><div className="analytics-rating-bars">{[5,4,3,2,1].map(star=>{const count=data?Number(data.rating_distribution?.[star]||0):undefined;const rate=analyticsRate(count,total);return <div key={star} className={'analytics-star-row'+(star<=3?' low':'')} aria-label={star+' звёзд: '+fmt(count)}><span>{star} ★</span><div className="analytics-rate-track" aria-hidden="true"><i style={{width:(rate??0)+'%'}}/></div><b>{fmt(count)}</b></div>})}</div></div>
    <div className="analytics-rating-split"><strong>Структура оценок</strong>
     {distributionKnown?<><div className="analytics-rating-split-track" role="img" aria-label={'Оценки 4–5: '+fmt(positiveShare??undefined)+'%; оценки 1–3: '+fmt(negativeShare??undefined)+'%'}><i className="positive" style={{width:Number(positive)/Number(total)*100+'%'}}/><i className="negative" style={{width:Number(negative)/Number(total)*100+'%'}}/></div><div className="analytics-rating-split-legend"><span><i aria-hidden="true"/>4–5★ · <b>{fmt(positiveShare??undefined)}%</b></span><span><i aria-hidden="true"/>1–3★ · <b>{fmt(negativeShare??undefined)}%</b></span></div></>:<small className="analytics-footnote">{total===0?'Нет отзывов за период.':'Нет полной статистики распределения оценок.'}</small>}
    </div>
   </article>
   <article className="analytics-panel analytics-review-health">
    <div className="analytics-panel-heading"><h3>Работа с отзывами</h3><span className="analytics-meta">Очередь</span></div>
    <RateBar label="Отзывы с ответом" count={data?.published} total={total}/>
    <RateBar label="Негативные оценки" count={negative} total={total} tone="negative"/>
    <div className="analytics-mini-kpis"><div><strong>{fmt(data?.unanswered)}</strong><small>Без ответа</small></div><div><strong>{fmt(negative)}</strong><small>Оценки 1–3★{share===null?'':' · '+fmt(share)+'%'}</small></div></div>
    {onOpenQueue&&<div className="analytics-queue-actions"><small>Перейти к очереди магазина · за всё время</small><button type="button" className="analytics-queue-primary" onClick={()=>onOpenQueue(true)}>Негатив с текстом без ответа →</button><button type="button" onClick={()=>onOpenQueue(false)}>Все отзывы без ответа →</button></div>}
   </article>
   <details className="analytics-panel analytics-check-panel">
    <summary className="analytics-check-heading"><span><b>Качество подготовленных ответов</b><small>Сохранённые оценки проверок</small></span><span className="analytics-check-score"><strong><AnimatedNumber value={scored>0?checks?.average_score:null} digits={1}/><em> / 100</em></strong><span aria-hidden="true">⌄</span></span></summary>
    <div className="analytics-mini-kpis"><div><strong>{fmt(checks?.passed)}</strong><small>Прошли проверку</small></div><div><strong>{fmt(scored)}</strong><small>Оценено</small></div></div>
    <p className="analytics-footnote">{checks?'Это сохранённые результаты проверки, а не число публикаций.':'Результаты проверки загружаются отдельно.'}</p>
   </details>
  </div>
 </section>;
}
