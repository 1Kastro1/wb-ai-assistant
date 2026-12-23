'use client';
import {useEffect,useState} from 'react';
import {api} from './client';
import './catalog-control.css';

type Row=Record<string,any>;
export type ControlList='reviews'|'questions';
const fmt=(n:number|undefined)=>typeof n==='number'&&Number.isFinite(n)?n.toLocaleString('ru-RU'):'—';

export function ProductMetrics({id,days,onOpen}:{id:string;days:number;onOpen?:(kind:ControlList,id:string)=>void}){
 const [state,setState]=useState<{data?:Row,error?:boolean}>({});
 useEffect(()=>{let active=true;setState({});api('/analytics?days='+days+'&product_id='+encodeURIComponent(id)).then((data:Row)=>{if(active)setState({data})}).catch(()=>{if(active)setState({error:true})});return()=>{active=false}},[id,days]);
 const data=state.data;
 return <section className="catalog-metrics" aria-label="Обращения по товару" aria-busy={!data&&!state.error}>
  <h3>Работа с отзывами</h3><small>{days?'Последние '+days+' дней':'За всё время'}</small>
  {state.error?<p role="status">Не удалось загрузить статистику товара.</p>:<div className="catalog-metric-row"><span><strong>{fmt(data?.total)}</strong> Всего</span><span><strong>{fmt(data?.published)}</strong> С ответом</span><span><strong>{fmt(data?.unanswered)}</strong> Без ответа</span></div>}
  {onOpen&&<div className="segmented"><button type="button" onClick={()=>onOpen('reviews',id)}>Отзывы товара →</button><button type="button" onClick={()=>onOpen('questions',id)}>Вопросы по товару →</button></div>}
 </section>;
}

export function StoreControl({storeId,name,days,onOpen}:{storeId:string;name:string;days:number;onOpen:(kind:ControlList,id?:string)=>void}){
 const [state,setState]=useState<{data?:Row,error?:boolean}>({});
 useEffect(()=>{let active=true;setState({});if(!storeId)return;api('/analytics/control?days='+days).then((data:Row)=>{if(active&&data.store_id===storeId&&data.period_days===days)setState({data})}).catch(()=>{if(active)setState({error:true})});return()=>{active=false}},[storeId,days]);
 const current=state.data?.store_id===storeId&&state.data?.period_days===days?state.data:undefined;
 return <><ControlOverview store={current?{...current,name}:undefined} name={name} days={days} onOpen={onOpen} queue={current?.queue}/>{state.error&&<p role="status">Не удалось загрузить очередь выбранного магазина.</p>}</>;
}

export default function ControlOverview({store,name,days,onOpen,queue=[]}:{store?:Row;name?:string;days:number;onOpen:(kind:ControlList,id?:string)=>void;queue?:Row[]}){
 const total=store?store.reviews+store.questions:undefined;
 const answered=store?store.reviews_answered+store.questions_answered:undefined;
 const percent=total&&answered!==undefined?Math.round(answered/total*100):null;
 return <section className="catalog-control" aria-label="Контроль обращений">
  <header><p className="eyebrow">РАБОТА С ОБРАЩЕНИЯМИ</p><h1>Контроль</h1><p>{name||store?.name||'Выбранный магазин'} · {days?'Последние '+days+' дней':'Всё время'}</p></header>
  <div className="catalog-control-grid">
   <article className="catalog-control-complete"><span className="catalog-control-ring" style={{'--progress':(percent??0)+'%'} as React.CSSProperties}><strong>{percent===null?'—':percent+'%'}</strong></span><div><h2>С ответом</h2><p>{total===undefined?'Загрузка статистики…':total===0?'Нет обращений':fmt(answered)+' из '+fmt(total)+' обращений'}</p></div></article>
   {(['reviews','questions'] as const).map((kind,i)=><button type="button" key={kind} onClick={()=>onOpen(kind)} disabled={!store}><span>{i===0?'Отзывы':'Вопросы'} ↗</span><strong>{fmt(store?.[kind+'_unanswered'])}</strong><small>Без ответа</small></button>)}
  </div>
  {queue.length>0&&<section className="catalog-control-queue"><h2>Ожидают ответа</h2><p>До 30 товаров с наибольшей очередью</p><div className="catalog-control-queue-row"><b>Товар</b><b>Отзывы</b><b>Вопросы</b></div>{queue.map(row=><div key={row.id} className="catalog-control-queue-row"><b>{row.name}</b>{(['reviews','questions'] as const).map(kind=><button type="button" key={kind} aria-label={row.name+': '+(kind==='reviews'?'отзывы':'вопросы')+' без ответа'} disabled={!row[kind]} onClick={()=>onOpen(kind,row.id)}>{fmt(row[kind])}{row[kind]?' ↗':''}</button>)}</div>)}</section>}{store&&queue.length===0&&<p>В выбранном периоде нет товаров в очереди.</p>}
 </section>;
}
