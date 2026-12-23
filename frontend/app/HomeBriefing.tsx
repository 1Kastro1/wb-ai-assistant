'use client';
import {Fragment,useEffect,useState} from 'react';
import {api} from './client';
import {createBackgroundPoller} from './background-work.mjs';
import {recentWork} from './home-briefing.mjs';
import GlassSculpture from './GlassSculpture';
export type GlassDashboardTheme='pearl'|'ice'|'glass-graphite';
import StudioDialogueMark from './StudioDialogueMark';

const number=new Intl.NumberFormat('ru-RU');
const moscowTime=new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow',hour:'2-digit',minute:'2-digit'});
const moscowDate=new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow',day:'numeric',month:'short'});
const validTime=(value:string|undefined)=>Boolean(value&&Number.isFinite(Date.parse(value)));
function CardIcon({kind}:{kind:'incoming'|'decision'|'time'|'review'|'question'}){
 return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
 {kind==='review'?<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.3l-5.6 2.9 1.1-6.2L3 9.6l6.2-.9z"/>:kind==='question'?<><path d="M20 12a8 8 0 0 1-8 8H5l-3 2 1.5-6A8.5 8.5 0 1 1 20 12z"/><path d="M9 9a2 2 0 1 1 3 1.8c-1 .6-1 1-1 1.8M11 15h.01"/></>:kind==='incoming'?<><path d="M4 13l3-7h10l3 7v6H4z"/><path d="M4 13h5l1 3h4l1-3h5"/></>:kind==='decision'?<><path d="M9 5H5v15h14v-7"/><path d="m9 12 3 3 7-8"/></>:<><circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/></>}
 </svg>;
}
export type HomeDecision={count:number|null;scope:string;owner:boolean;limited:boolean;stale:boolean};
export function HomeBriefing({today,todayState,decision,updatedAt,updateState,onApproval,layout='all',glassTheme,onAssistant}:{
 today:{reviews:number;questions:number}|null;todayState:'loading'|'unavailable'|'stale'|'ready';decision:HomeDecision;updatedAt?:string;updateState:string;onApproval:()=>void;layout?:'all'|'hero'|'support';glassTheme?:GlassDashboardTheme;onAssistant?:()=>void;
}){
 const canOpen=decision.count!==null&&decision.count>0&&!decision.stale;
 const incoming=<article className={'home-briefing-card'+(layout==='hero'?' studio-hero-card':'')}>
   {layout==='hero'&&<StudioDialogueMark/>}
   <h2><CardIcon kind="incoming"/>Новые отзывы и вопросы</h2>
   <div className="home-briefing-value">{layout==='hero'&&<span>Всего </span>}{today?number.format(today.reviews+today.questions):'—'}</div>
   {layout!=='hero'&&<p>{today?`Отзывы: ${number.format(today.reviews)} · Вопросы: ${number.format(today.questions)}`:todayState==='loading'?'Загружаем обращения':'Нет свежих данных'}</p>}
   <small>{todayState==='stale'?'Последняя доступная сводка · ':''}{layout==='hero'?'Сегодня · МСК':'Созданы сегодня, МСК · все магазины'}</small>
  </article>;
 const waiting=<article className="home-briefing-card">
   <h2><CardIcon kind="decision"/>Ждут решения</h2>
   <div className="home-briefing-value">{decision.count===null?'—':number.format(decision.count)+(decision.limited?'+':'')}</div>
   <p>{decision.count===null?'Очередь ещё не загружена':decision.stale?'Последняя доступная очередь':'На подтверждении в доступной очереди'}</p>
   <small>{decision.scope}{decision.owner?'':' · публикации'}{decision.limited?' · выборка ограничена':''}</small>
   {canOpen&&<button type="button" className="home-briefing-link" onClick={onApproval}>Открыть подтверждения <span aria-hidden="true">›</span></button>}
  </article>;
 const updated=<article className="home-briefing-card">
   <h2><CardIcon kind="time"/>Последнее обновление</h2>
   <div className="home-briefing-value">{validTime(updatedAt)?<time dateTime={updatedAt}>{moscowTime.format(new Date(updatedAt!))}<span> МСК</span></time>:'—'}</div>
   <p>{validTime(updatedAt)?`${moscowDate.format(new Date(updatedAt!))} · ${updateState}`:updateState}</p>
   <small>Расчёт графика из локальной базы</small>
  </article>;
 if(glassTheme&&layout==='hero')return <article className="glass-hero">
   <h2>Работа ассистента</h2>
   <GlassSculpture theme={glassTheme}/>
   <div className="glass-hero-foot">{onAssistant&&<button type="button" onClick={onAssistant}>К ассистенту <span aria-hidden="true">↗</span></button>}
    <div className="glass-hero-pill"><span>{todayState==='stale'?'Последняя сводка':todayState==='loading'?'Загружаем':today?'Сегодня · МСК':'Нет свежих данных'}</span><strong aria-label="Обращений сегодня">{today?number.format(today.reviews+today.questions):'—'}</strong></div>
   </div>
  </article>;
 if(layout==='hero')return incoming;
 return <section className={'home-briefing'+(layout==='support'?' studio-briefing-support':'')} aria-label="Что важно сейчас">
  {layout==='all'&&incoming}{!glassTheme&&waiting}
  {layout==='support'&&(['reviews','questions'] as const).map(kind=><Fragment key={kind}>{glassTheme&&kind==='questions'&&waiting}<article className="home-briefing-card">
   <h2><CardIcon kind={kind==='reviews'?'review':'question'}/>{kind==='reviews'?'Новые отзывы':'Новые вопросы'}</h2>
   <div className="home-briefing-value">{today?number.format(today[kind]):'—'}</div>
   <small>{todayState==='stale'?'Последняя сводка':todayState==='loading'?'Загружаем':!today?'Нет свежих данных':'Сегодня, МСК'} · все магазины</small>
  </article></Fragment>)}{updated}
 </section>;
}
export function HomeWorkFeed({refreshToken,owner,onHistory}:{refreshToken:number;owner:boolean;onHistory:()=>void}){
 const [rows,setRows]=useState<ReturnType<typeof recentWork>>(null),[failed,setFailed]=useState(false),[revision,setRevision]=useState(0);
 useEffect(()=>{
  const poller=createBackgroundPoller({
   load:async()=>{const result=await api('/activity/page?limit=16&category=all','GET',undefined,12000);const items=recentWork(result.items);if(!items)throw Error('Missing activity');return items},
   onValue:(items:ReturnType<typeof recentWork>)=>{setRows(items);setFailed(false)},
   onError:()=>setFailed(true),isVisible:()=>!document.hidden,idleDelay:90000,errorDelay:120000,
  });
  const wake=()=>poller.wake();
  poller.start();poller.wake();document.addEventListener('visibilitychange',wake);
  return()=>{poller.stop();document.removeEventListener('visibilitychange',wake)};
 },[refreshToken,revision]);
 return <aside className="home-work-feed" aria-labelledby="home-work-heading" aria-busy={rows===null&&!failed}>
  <h3 id="home-work-heading">Недавняя работа</h3>
  <p>{owner?'По журналу команды':'По вашим действиям'} · МСК</p>
  {failed&&<div className="home-feed-message" role="status">{rows?'Не удалось обновить журнал.':'Журнал временно недоступен.'} <button type="button" className="home-briefing-link" onClick={()=>{setFailed(false);setRevision(n=>n+1)}}>Повторить</button></div>}
  {rows===null&&!failed&&<p className="home-feed-message" role="status">Загружаем события…</p>}
  {rows?.length===0&&!failed&&<p className="home-feed-message">В последних записях нет событий обработки.</p>}
  {!!rows?.length&&<ol>{rows.map(row=><li key={row.id} data-tone={row.tone}><span>{row.label}</span><time dateTime={row.timestamp}>{moscowDate.format(new Date(row.timestamp))} · {moscowTime.format(new Date(row.timestamp))}</time></li>)}</ol>}
  <button type="button" className="home-briefing-link" onClick={onHistory}>Открыть историю действий <span aria-hidden="true">›</span></button>
 </aside>;
}