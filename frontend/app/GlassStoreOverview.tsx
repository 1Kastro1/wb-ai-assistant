'use client';
import {useEffect,useState} from 'react';
import type {CSSProperties,ReactNode,ComponentType} from 'react';
import {createBackgroundPoller} from './background-work.mjs';
import {api} from './client';
import GlassSculpture from './GlassSculpture';
import DashboardNumber from './DashboardNumber';
import type {GlassDashboardTheme} from './HomeBriefing';
import {storePeriodBars} from './store-period-bars.mjs';


const periods={today:'Сегодня',week:'За неделю',month:'За месяц'} as const;
type Period=keyof typeof periods;
type Bucket={start:string;reviews:number;questions:number};
type Product={id:string;name:string;count:number};
type Summary={unanswered:number;answered:number;average_rating:number|null;products:Product[];ratings:{positive:number;neutral:number;negative:number}};
type Volume={period:Period;buckets:Bucket[];totals:{reviews:number;questions:number};updated_at:string;summary?:Summary};
type Mode='incoming'|'answered';
type Cell={key:string;value:Volume|null;failed:boolean};
export type DashboardListTarget={storeId:string;period:Period;kind:'reviews'|'questions';unanswered?:boolean;product?:{id:string;name:string};ratings?:number[]};
type Props={Plot:ComponentType<{buckets:Bucket[];period:Period;mode:Mode;compact?:boolean;glass?:boolean}>;storeId:string;storeName:string;theme:GlassDashboardTheme;busy:boolean;refreshToken:number;feed?:ReactNode;onAssistant?:()=>void;onList?:(target:DashboardListTarget)=>void};
const count=(n:unknown):n is number=>typeof n==='number'&&Number.isSafeInteger(n)&&n>=0;
const validCount=(n:unknown)=>count(n)?n:null;
const hour=new Intl.DateTimeFormat('ru-RU',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Moscow'});
const day=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'numeric',timeZone:'Europe/Moscow'});
const parts=[{key:'positive',label:'Положительные',range:'4–5',ratings:[4,5],color:'var(--glass-review)'},{key:'neutral',label:'Нейтральные',range:'3',ratings:[3],color:'var(--glass-question)'},{key:'negative',label:'Негативные',range:'1–2',ratings:[1,2],color:'var(--store-third)'}] as const;
function useVolume(storeId:string,period:Period,mode:Mode,revision:number){
 const key=JSON.stringify([storeId,period,mode]);const [cell,setCell]=useState<Cell|null>(null);
 useEffect(()=>{
  if(!storeId)return;
  const poller=createBackgroundPoller({load:async()=>{
   const p=new URLSearchParams({store_id:storeId,period,mode});if(mode==='incoming')p.set('include_summary','true');
   return await api('/dashboard/incoming?'+p,'GET',undefined,30000) as Volume;
  },onValue:(value:Volume)=>setCell({key,value,failed:false}),onError:()=>setCell(prev=>({key,value:prev?.key===key?prev.value:null,failed:true})),
  isVisible:()=>!document.hidden,idleDelay:60000,errorDelay:90000});
  const wake=()=>poller.wake();poller.start();poller.wake();document.addEventListener('visibilitychange',wake);
  return()=>{poller.stop();document.removeEventListener('visibilitychange',wake)};
 },[key,storeId,period,mode,revision]);
 return cell?.key===key?cell:{key,value:null,failed:false};
}
export default function GlassStoreOverview({Plot,storeId,storeName,theme,busy,refreshToken,feed,onAssistant,onList}:Props){
 const [period,setPeriod]=useState<Period>('week'),[retry,setRetry]=useState(0);
 const numberScope=JSON.stringify([storeId,period]);
 const incoming=useVolume(storeId,period,'incoming',refreshToken+retry),replies=useVolume(storeId,period,'answered',refreshToken+retry);
 const data=incoming.value,summary=data?.summary,response=replies.value;
 const open=(target:Omit<DashboardListTarget,'storeId'|'period'>)=>onList?.({...target,storeId,period});
 const reviews=data?.totals.reviews,questions=data?.totals.questions;
 const resolved=count(summary?.answered)&&count(reviews)&&reviews>0&&summary.answered<=reviews?Math.round(summary.answered/reviews*100):null;
 const missing= !storeId?'Выберите магазин':incoming.failed?'Не удалось загрузить данные':!data?'Загружаем данные…':'Нет данных за период';
 const productRows=summary?.products;
 const ratings=summary?.ratings,classified=ratings&&parts.every(p=>count(ratings[p.key]))?parts.reduce((n,p)=>n+ratings[p.key],0):0;
 let acc=0;const stops=parts.map(p=>{const before=acc;acc+=classified&&ratings?ratings[p.key]/classified*100:0;return p.color+' '+before+'% '+acc+'%'});
 const bars=storePeriodBars(data?.buckets??[],period);
 const peak=Math.max(1,...bars.map(b=>b.value));
 const tiles:{label:string;value:number|null;digits?:number;note:string;target?:Omit<DashboardListTarget,'period'|'storeId'>}[]=[
  {label:'Новые отзывы',value:validCount(reviews),note:'Поступили за период',target:{kind:'reviews'}},
  {label:'Отзывы без ответа',value:validCount(summary?.unanswered),note:'Из поступивших за период',target:{kind:'reviews',unanswered:true}},
  {label:'Вопросы',value:validCount(questions),note:'Поступили за период',target:{kind:'questions'}},
  {label:'Средняя оценка',value:typeof summary?.average_rating==='number'&&summary.average_rating>=1&&summary.average_rating<=5?summary.average_rating:null,digits:2,note:summary?.average_rating==null?'Нет оценки за период':'Из 5 · оценки покупателей',target:{kind:'reviews'}},
 ];
 return <div className="store-overview" data-period={period}>
  <div className="store-period"><label>Период <select value={period} onChange={e=>setPeriod(e.target.value as Period)}>{Object.entries(periods).map(([v,s])=><option key={v} value={v}>{s}</option>)}</select></label></div>
  {(incoming.failed||replies.failed)&&<p role="status">Не удалось обновить часть сводки. {incoming.value||replies.value?'Сохранённые данные показаны для выбранного магазина и периода. ':''}<button type="button" onClick={()=>setRetry(x=>x+1)}>Повторить</button></p>}
  <div className="store-grid">
   <article className="glass-hero store-card"><GlassSculpture theme={theme}/><div className="glass-hero-foot">{onAssistant&&<button type="button" onClick={onAssistant}>К ассистенту <span aria-hidden="true">↗</span></button>}<div className="glass-hero-pill" title="Доля поступивших за выбранный период отзывов, у которых есть ответ"><i aria-hidden="true" style={{'--progress':(resolved??0)+'%'} as CSSProperties}/><span>Обработано отзывов<strong><DashboardNumber value={resolved} suffix="%" scope={numberScope}/></strong></span></div></div></article>
   <section className="store-card store-chart"><h2>Ответы покупателям</h2><p className="glass-chart-total"><strong><DashboardNumber value={response?validCount(response.totals.reviews+response.totals.questions):null} scope={numberScope}/></strong> подтверждено за период</p><p className="store-legend"><i/>Отзывы <i/>Вопросы · МСК</p>{response?<Plot buckets={response.buckets} mode="answered" period={period} glass compact/>:<p role="status">{!storeId?'Выберите магазин':replies.failed?'График недоступен':'Загружаем график…'}</p>}</section>
   {tiles.map(({label,value,note,target,digits})=><article className="store-card store-metric" key={label}><h2>{label}</h2><strong><DashboardNumber value={value} digits={digits} scope={numberScope}/></strong><small>{value===null&&!data?missing:note}</small>{onList&&storeId&&target&&value!==null&&<button disabled={busy} type="button" aria-label={'Открыть: '+label} onClick={()=>open(target)}/>}</article>)}
   <section className="store-card store-ranking"><h2>Отзывы по товарам</h2>{productRows?.length?<ol>{productRows.map(p=><li key={p.id}><button type="button" disabled={busy||!onList} onClick={()=>open({kind:'reviews',product:{id:p.id,name:p.name}})}><span>{p.name}</span><i aria-hidden="true" style={{'--fill':(p.count/Math.max(1,...productRows.map(row=>row.count))*100)+'%'} as CSSProperties}/><b><DashboardNumber value={validCount(p.count)} scope={numberScope}/></b></button></li>)}</ol>:<p>{data&&summary?'Нет отзывов с привязкой к товару':missing}</p>}</section>
   <section className="store-card store-share"><h2>Тональность отзывов</h2><p>По оценкам: 4–5 · 3 · 1–2</p>{classified&&ratings?<div className="store-distribution"><div className="store-donut" style={{'--ring':'conic-gradient('+stops.join(',')+')'} as CSSProperties}><b><DashboardNumber value={classified} scope={numberScope}/></b></div><div>{parts.map(p=><button key={p.key} type="button" disabled={busy||!onList} onClick={()=>open({kind:'reviews',ratings:[...p.ratings]})}><i style={{background:p.color}}/>{p.label} ({p.range}) <b><DashboardNumber value={validCount(ratings[p.key])} scope={numberScope}/></b></button>)}</div></div>:<p>{data&&summary?'Нет оценок за период':missing}</p>}</section>
   <section className="store-card store-trend"><h2>Новые отзывы</h2><p>Поступления · время Москвы</p>{bars.length?<div className="glass-trend-bars">{bars.map(b=><div key={b.from} title={b.range+': '+b.value}><strong><DashboardNumber value={validCount(b.value)} scope={numberScope}/></strong><i style={{height:(b.value/peak*67)+'px'}}/><small>{b.from}</small></div>)}</div>:<p>{missing}</p>}</section>
  </div>
  <details className="store-extras"><summary>Журнал и данные графика</summary>{feed}{response&&<table><caption>Подтверждённые публикации · МСК</caption><thead><tr><th>Время</th><th>Отзывы</th><th>Вопросы</th></tr></thead><tbody>{response.buckets.map(b=><tr key={b.start}><th>{(period==='today'?hour:day).format(new Date(b.start))}</th><td>{b.reviews}</td><td>{b.questions}</td></tr>)}</tbody></table>}</details>
 </div>;
}
