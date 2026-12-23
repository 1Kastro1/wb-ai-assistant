'use client';

import {useEffect,useId,useRef,useState} from 'react';
import type {KeyboardEvent,PointerEvent,ReactNode} from 'react';
import {api} from './client';
import {AnimatedNumber} from './WorkspaceMotion';
import {createBackgroundPoller} from './background-work.mjs';
import {HomeBriefing,HomeWorkFeed} from './HomeBriefing';
import type {HomeDecision} from './HomeBriefing';
import GlassStoreOverview from './GlassStoreOverview';
import type {DashboardListTarget} from './GlassStoreOverview';
import {todayIncoming} from './home-briefing.mjs';

const periods = {today:'Сегодня',week:'Неделя',month:'Месяц'} as const;
type Period = keyof typeof periods;
const modes = {incoming:'Входящие',answered:'Отвеченные'} as const;
type Mode = keyof typeof modes;
type Bucket = {start:string;reviews:number;questions:number};
type StoreActivity={id:string;name:string;provider:string;reviews:number;questions:number};
type Incoming = {period:Period;buckets:Bucket[];totals:{reviews:number;questions:number};stores:StoreActivity[];updated_at:string};
const providerNames:Record<string,string>={wb:'Wildberries',ozon:'Ozon',yandex:'Яндекс Маркет'};
const providerMarks:Record<string,string>={wb:'WB',ozon:'O',yandex:'Я'};
const number = new Intl.NumberFormat('ru-RU');
const hour = new Intl.DateTimeFormat('ru-RU',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Moscow'});
const day = new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'short',timeZone:'Europe/Moscow'});
const fullDay = new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',timeZone:'Europe/Moscow'});
const syncTime = new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',hour:'2-digit',minute:'2-digit',timeZone:'Europe/Moscow'});
const series = [{key:'reviews',label:'Отзывы'},{key:'questions',label:'Вопросы'}] as const;

function tickStep(max:number){
 const magnitude=10**Math.floor(Math.log10(Math.max(1,max/4)));
 return ([1,2,5,10].find(value=>value*magnitude>=max/4)??10)*magnitude;
}

export function TrafficPlot({buckets,period,mode,compact=false,glass=false}:{buckets:Bucket[];period:Period;mode:Mode;compact?:boolean;glass?:boolean}){
 const gradientId=useId();
 const container=useRef<HTMLDivElement>(null);
 const [width,setWidth]=useState(640),[active,setActive]=useState<number|null>(null);
 useEffect(()=>{
  const element=container.current;
  if(!element)return;
  const observer=new ResizeObserver(([entry])=>setWidth(Math.max(220,Math.round(entry.contentRect.width))));
  observer.observe(element);
  return()=>observer.disconnect();
 },[]);
 const height=compact?132:208;
 const top=12,bottom=height-30,right=width-12;
 const step=tickStep(Math.max(1,...buckets.flatMap(bucket=>[bucket.reviews,bucket.questions])));
 const axisMaximum=step*4;
 const left=Math.max(36,number.format(axisMaximum).length*7+12);
 const x=(index:number)=>buckets.length<2?(left+right)/2:left+(right-left)*index/(buckets.length-1);
 const y=(value:number)=>bottom-(bottom-top)*value/axisMaximum;
 const lines=series.map(item=>buckets.map((bucket,index)=>[x(index),y(bucket[item.key])].join(',')).join(' '));
 // A monotone interpolation connects measured points without overshooting counts.
 const curves=series.map(item=>buckets.map((bucket,index)=>{const a=x(index),b=y(bucket[item.key]);if(!index)return `M${a} ${b}`;const prevX=x(index-1),prevY=y(buckets[index-1][item.key]),mid=(prevX+a)/2;return `C${mid} ${prevY} ${mid} ${b} ${a} ${b}`;}).join(' '));
 const label=(index:number)=> (period==='today'?hour:day).format(new Date(buckets[index].start));
 const maxLabels=Math.max(2,Math.floor((right-left)/72));
 const interval=Math.max(1,Math.ceil((buckets.length-1)/(maxLabels-1)));
 const focused=active===null?null:buckets[active];
 const focusedX=active===null?left:x(active);
 function selectPoint(event:PointerEvent<SVGSVGElement>){
  if(!buckets.length)return;
  const bounds=event.currentTarget.getBoundingClientRect();
  const position=(event.clientX-bounds.left)*width/bounds.width;
  setActive(Math.min(buckets.length-1,Math.max(0,Math.round((position-left)/(right-left)*(buckets.length-1)))));
 }
 function moveSelection(event:KeyboardEvent<SVGSVGElement>){
  if(event.key==='Escape'){setActive(null);return}
  if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)||!buckets.length)return;
  event.preventDefault();
  setActive(current=>event.key==='Home'?0:event.key==='End'?buckets.length-1:
   Math.min(buckets.length-1,Math.max(0,(current??(event.key==='ArrowRight'?-1:buckets.length))+(event.key==='ArrowRight'?1:-1))));
 }
 return <div className="incoming-plot" ref={container}>
  <svg width="100%" height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`График ${mode==='answered'?'отвеченных':'входящих'} отзывов и вопросов. Для просмотра точек используйте стрелки.`}
   tabIndex={0} onPointerMove={selectPoint} onPointerDown={selectPoint} onPointerLeave={event=>{if(event.pointerType==='mouse')setActive(null)}} onKeyDown={moveSelection} onBlur={()=>setActive(null)}>
   {[0,1,2,3,4].map(tick=><g key={tick}>
    <line className="incoming-grid" x1={left} x2={right} y1={y(tick*step)} y2={y(tick*step)}/>
    <text className="incoming-tick" x={left-8} y={y(tick*step)} textAnchor="end" dominantBaseline="middle">{number.format(tick*step)}</text>
   </g>)}
   {buckets.map((point,index)=>{
    const last=buckets.length-1;
    const show=index===0||index===last||(index%interval===0&&last-index>=interval/2);
    return show&&<text key={point.start} className="incoming-tick" x={x(index)} y={height-9} textAnchor={index===0&&last?'start':index===last&&last?'end':'middle'}>{label(index)}</text>;
   })}
   {glass&&<defs><linearGradient id={gradientId} x1="0" x2="0" y1="0" y2="1"><stop stopColor="var(--home-review)" stopOpacity=".18"/><stop offset="1" stopColor="var(--home-review)" stopOpacity=".015"/></linearGradient></defs>}
   {buckets.length>1&&(glass?<path className="glass-incoming-area" d={`${curves[0]} L${x(buckets.length-1)} ${bottom} L${x(0)} ${bottom}Z`} fill={`url(#${gradientId})`}/>:<polygon className="incoming-area" points={`${x(0)},${bottom} ${lines[0]} ${x(buckets.length-1)},${bottom}`}/>)}
   {series.map((item,index)=><g key={item.key} className={`incoming-series ${item.key}`}>
    {glass?<path d={curves[index]} fill="none" strokeWidth="1.9" strokeLinecap="round" strokeDasharray={item.key==='questions'?'5 4':undefined} vectorEffect="non-scaling-stroke"/>:<polyline points={lines[index]} fill="none" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke"/>}
    {buckets.length===1&&<circle cx={x(0)} cy={y(buckets[0][item.key])} r="4"/>}
   </g>)}
   {focused&&<g>
    <line className="incoming-guide" x1={focusedX} x2={focusedX} y1={top} y2={bottom}/>
    {series.map(item=><circle key={item.key} className={`incoming-marker ${item.key}`} cx={focusedX} cy={y(focused[item.key])} r="4.5"/>)}
   </g>}
  </svg>
  {focused&&active!==null&&<div className="incoming-tooltip" style={{left:Math.max(0,Math.min(focusedX>width/2?focusedX-180:focusedX+10,width-170))}} role="status">
   <b>{period==='today'?label(active):fullDay.format(new Date(focused.start))}</b>
   {series.map(item=><span key={item.key}><i className={`incoming-dot ${item.key}`}/>{item.label}<strong>{number.format(focused[item.key])}</strong></span>)}
  </div>}
 </div>;
}

function StoreArrow(){return <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 8h9m-3.5-3.5L12 8l-3.5 3.5"/></svg>}

import type {GlassDashboardTheme} from './HomeBriefing';
type HomeIncomingProps={
 refreshToken:number;busy:boolean;onOpenStore:(storeId:string,kind:'reviews'|'questions',answered:boolean)=>void;
 decision:HomeDecision;onApproval:()=>void;owner:boolean;feedScope:string;onHistory:()=>void;studio?:boolean;glassTheme?:GlassDashboardTheme;onAssistant?:()=>void;
 storeId?:string;storeName?:string;onDashboardList?:(target:DashboardListTarget)=>void;
};
export default function HomeIncoming(props:HomeIncomingProps){
 if(props.glassTheme)return <GlassStoreOverview Plot={TrafficPlot} theme={props.glassTheme} storeId={props.storeId||''} storeName={props.storeName||''} busy={props.busy} refreshToken={props.refreshToken} onAssistant={props.onAssistant} onList={props.onDashboardList} feed={<HomeWorkFeed key={props.feedScope} refreshToken={props.refreshToken} owner={props.owner} onHistory={props.onHistory}/>} />;
 return <LegacyHomeIncoming {...props}/>;
}
function LegacyHomeIncoming({refreshToken,busy,onOpenStore,decision,onApproval,owner,feedScope,onHistory,studio=false,glassTheme,onAssistant}:HomeIncomingProps){
 const [period,setPeriod]=useState<Period>('today');
 const [mode,setMode]=useState<Mode>('incoming');
 const [revision,setRevision]=useState(0);
 const [results,setResults]=useState<Record<string,Incoming>>({});
 const [lastStores,setLastStores]=useState<StoreActivity[]>([]);
 const [failed,setFailed]=useState('');
 const [dayFailed,setDayFailed]=useState(false);
 const requests=useRef(new Map<string,Promise<Incoming>>());
 const key='all:'+period+':'+mode;
 const dayKey='all:today:incoming';
 const data=results[key]??null;
 const today=todayIncoming(results[dayKey]??null);
 const displayStores=data?.stores??lastStores;
 useEffect(()=>{
  let stopped=false;
  const fetchActivity=(selectedPeriod:Period,selectedMode:Mode)=>{
   const requestKey='all:'+selectedPeriod+':'+selectedMode;
   const existing=requests.current.get(requestKey);
   if(existing)return existing;
   const params=new URLSearchParams({period:selectedPeriod,mode:selectedMode});
   const pending:Promise<Incoming>=api('/dashboard/activity?'+params,'GET',undefined,30000);
   requests.current.set(requestKey,pending);
   const clear=()=>{if(requests.current.get(requestKey)===pending)requests.current.delete(requestKey)};
   void pending.then(clear,clear);
   return pending;
  };
  const load=()=>{
   if(key!==dayKey)void fetchActivity('today','incoming').then(
    incoming=>{if(!stopped){setResults(current=>({...current,[dayKey]:incoming}));setDayFailed(false)}},
    ()=>{if(!stopped)setDayFailed(true)},
   );
   return fetchActivity(period,mode);
  };
  const poller=createBackgroundPoller({load,onValue:(incoming:Incoming)=>{setResults(current=>({...current,[key]:incoming}));setLastStores(incoming.stores||[]);setFailed('');if(key===dayKey)setDayFailed(false)},onError:()=>{setFailed(key);if(key===dayKey)setDayFailed(true)},isVisible:()=>!document.hidden,idleDelay:60000,errorDelay:90000});
  const wake=()=>poller.wake();
  poller.start();poller.wake();
  document.addEventListener('visibilitychange',wake);
  return()=>{stopped=true;poller.stop();document.removeEventListener('visibilitychange',wake)};
 },[period,mode,key,revision,refreshToken]);
 const error=failed===key;
 const chartPeriod=({today:'сегодня',week:'7 дней',month:'30 дней'})[period];
 const updateState=data?(error?'Последний доступный расчёт':'График: '+chartPeriod+(mode==='answered'?' · отвеченные':' · входящие')):error?'График временно недоступен':'Загружаем график';
 const todayState=today?(dayFailed?'stale':'ready'):(dayFailed||results[dayKey]?'unavailable':'loading');
 const briefing={today,todayState,decision,updatedAt:data?.updated_at,updateState,onApproval} as const;
 return <>
  {!studio&&!glassTheme&&<HomeBriefing {...briefing}/>}
  <IncomingActivityView glassTheme={glassTheme} period={period} mode={mode} data={data} displayStores={displayStores} busy={busy} error={error}
   studioHero={studio||glassTheme?<HomeBriefing {...briefing} layout="hero" glassTheme={glassTheme} onAssistant={onAssistant}/>:undefined}
   studioSummary={studio||glassTheme?<HomeBriefing {...briefing} layout="support" glassTheme={glassTheme}/>:undefined}
   feed={<HomeWorkFeed key={feedScope} refreshToken={refreshToken} owner={owner} onHistory={onHistory}/>}
   onPeriod={value=>{setPeriod(value);setFailed('')}} onMode={value=>{setMode(value);setFailed('')}} onRetry={()=>{setFailed('');setRevision(value=>value+1)}} onOpenStore={onOpenStore}/>
 </>;
}
// The same presentation renders live data and isolated browser regression fixtures.
// Loading/error states never borrow counts from another time period or mode.
export function IncomingActivityView({glassTheme,period,mode,data,displayStores,busy,error,feed,studioHero,studioSummary,onPeriod,onMode,onRetry,onOpenStore}:{
 glassTheme?:GlassDashboardTheme;period:Period;mode:Mode;data:Incoming|null;displayStores:StoreActivity[];busy:boolean;error:boolean;feed?:ReactNode;studioHero?:ReactNode;studioSummary?:ReactNode;
 onPeriod:(value:Period)=>void;onMode:(value:Mode)=>void;onRetry:()=>void;
 onOpenStore:(storeId:string,kind:'reviews'|'questions',answered:boolean)=>void;
}){
 const answered=mode==='answered';
 const key=period+':'+mode;
 const empty=data&&data.totals.reviews===0&&data.totals.questions===0;
 const total=data?data.totals.reviews+data.totals.questions:0;
 return <section className={'home-incoming'+(studioHero?' studio-board':'')} data-mode={mode} aria-labelledby="incoming-heading" aria-busy={!data&&!error}>
  <div className="incoming-workspace">
  {studioHero}
  <div className="incoming-main">
  <div className="incoming-header">
   <div className="incoming-heading-copy"><h2 id="incoming-heading">{answered?'Отвеченные обращения':'Входящие обращения'}</h2><p>{period==='today'?'По часам · время Москвы':'По дням · время Москвы'}{' · все маркетплейсы'}{answered?' · по подтверждению публикации':''}</p></div>
   {glassTheme?<div className="glass-chart-pickers"><select aria-label="Вид обращений" value={mode} onChange={event=>onMode(event.target.value as Mode)}>{(Object.keys(modes) as Mode[]).map(value=><option key={value} value={value}>{modes[value]}</option>)}</select><select aria-label="Период графика" value={period} onChange={event=>onPeriod(event.target.value as Period)}>{(Object.keys(periods) as Period[]).map(value=><option key={value} value={value}>{periods[value]}</option>)}</select></div>:<div className="incoming-controls">
    <div className="incoming-modes" role="group" aria-label="Вид обращений">
     {(Object.keys(modes) as Mode[]).map(value=><button type="button" key={value} aria-pressed={mode===value}
      onClick={()=>onMode(value)}>
       <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {value==='incoming'?<><path d="M4 13l3-7h10l3 7v6H4z"/><path d="M4 13h5l1 3h4l1-3h5"/></>:<><path d="M20 11v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h10"/><path d="m9 11 3 3 8-8"/></>}
       </svg>{modes[value]}
     </button>)}
    </div>
    <div className="incoming-periods" role="group" aria-label="Период графика">
     {(Object.keys(periods) as Period[]).map(value=><button type="button" key={value} aria-pressed={period===value}
      onClick={()=>onPeriod(value)}>{periods[value]}</button>)}
    </div>
   </div>}
  </div>
  {glassTheme&&<div className="glass-chart-total"><strong>{data?number.format(total):'—'}</strong> обращений за период</div>}
  <div className="incoming-counts">
   {series.map(item=><div key={item.key} className="incoming-count">
    <span><i className={`incoming-dot ${item.key}`}/>{answered?(item.key==='reviews'?'Отвеченные отзывы':'Отвеченные вопросы'):item.label}</span>
    <strong><AnimatedNumber key={key+':'+item.key} value={data?.totals[item.key]}/></strong>

   </div>)}
  </div>
  {error&&data&&<p className="incoming-error" role="status">Не удалось обновить график. Показаны последние данные.
   <button type="button" onClick={onRetry}>Повторить</button></p>}
  {data?<TrafficPlot key={key} buckets={data.buckets} period={period} mode={mode} compact={Boolean(studioHero)} glass={Boolean(glassTheme)}/>:<div className="incoming-loading" role="status">{error?<span className="incoming-error">График временно недоступен. <button type="button" onClick={onRetry}>Повторить</button></span>:answered?'Загружаем публикации…':'Загружаем обращения…'}</div>}
  </div>
  {studioSummary}
  {!studioHero&&feed}
  </div>
  <div className={studioHero?'studio-board-lower':undefined} style={studioHero?undefined:{display:'contents'}}>
  {studioHero&&!glassTheme&&feed}
  {(displayStores.length>0||glassTheme)&&<section className="incoming-stores" aria-labelledby="incoming-stores-heading" aria-busy={!data&&!error}>
   <h3 id="incoming-stores-heading">По магазинам</h3>
   {!displayStores.length&&<p role="status">{data?'Нет магазинов за выбранный период':error?'Нет данных':'Загружаем магазины…'}</p>}
   <div className="incoming-market-grid">
   {displayStores.map(store=><article className="incoming-market" key={store.id}>
    <div className="incoming-market-title"><span className={'incoming-market-mark '+store.provider} aria-hidden="true">{providerMarks[store.provider]||'•'}</span><div><b>{providerNames[store.provider]||store.provider}</b><small>{store.name}</small></div></div>
    <div className="incoming-market-values">
     <button type="button" disabled={busy||!data} onClick={()=>onOpenStore(store.id,'reviews',answered)} aria-label={`Открыть ${answered?'отвеченные ':''}отзывы магазина ${store.name} за все время`}><i className="incoming-dot reviews"/><span>Отзывы</span><strong><AnimatedNumber key={key+':reviews'} value={data?store.reviews:null}/></strong><StoreArrow/></button>
     <button type="button" disabled={busy||!data} onClick={()=>onOpenStore(store.id,'questions',answered)} aria-label={`Открыть ${answered?'отвеченные ':''}вопросы магазина ${store.name} за все время`}><i className="incoming-dot questions"/><span>Вопросы</span><strong><AnimatedNumber key={key+':questions'} value={data?store.questions:null}/></strong><StoreArrow/></button>
    </div>
   </article>)}
   </div>
  </section>}
  {studioHero&&<section className="studio-distribution" aria-label="Доли отзывов и вопросов">
   <h3>Состав обращений</h3><p>{modes[mode]} · {periods[period]}</p>
   <div className="studio-distribution-body"><div className="studio-distribution-ring" aria-hidden="true" style={{background:total&&data?`conic-gradient(var(--home-review) 0 ${data.totals.reviews/total*100}%,var(--home-question) 0 100%)`:undefined}}/>
    <div>{series.map(item=><div key={item.key}><i className={'incoming-dot '+item.key}/>{item.label}<strong>{data?number.format(data.totals[item.key]):'—'}</strong></div>)}</div></div>
   {!total&&<small>{data?'Нет обращений за период':error?'Нет данных':'Загружаем…'}</small>}
  </section>}
  {glassTheme&&<section className="glass-trend" aria-label="Динамика общего количества обращений">
    <h3>Динамика обращений</h3><p>{modes[mode]} · {periods[period]}</p>
    {data?.buckets.length?<div className="glass-trend-bars">{(()=>{
     // Consecutive groups sum actual bucket counts; zeros have no bar.
     const size=Math.ceil(data.buckets.length/7),groups=Array.from({length:Math.ceil(data.buckets.length/size)},(_,i)=>{
      const part=data.buckets.slice(i*size,(i+1)*size),fmt=period==='today'?hour:day;
      const from=fmt.format(new Date(part[0].start)),to=fmt.format(new Date(part[part.length-1].start));
      return {from,range:from===to?from:from+' – '+to,value:part.reduce((sum,b)=>sum+b.reviews+b.questions,0)};
     });
     const maximum=Math.max(1,...groups.map(g=>g.value));return groups.map(g=><div key={g.from} title={g.range+': '+number.format(g.value)} aria-label={g.range+': '+number.format(g.value)}><strong>{number.format(g.value)}</strong><i aria-hidden="true" style={{height:(g.value/maximum*68)+'px'}}/><small aria-hidden="true">{g.from}</small></div>);
    })()}</div>:<p role="status">{data?'Нет данных за период':error?'График недоступен':'Загружаем…'}</p>}
   </section>}
  </div>
  {glassTheme&&feed}
  {data&&<footer className="incoming-footer">
   {data&&<details><summary>Данные по {period==='today'?'часам':'дням'}</summary>
    <div className="incoming-table"><table><thead><tr><th scope="col">{period==='today'?'Время':'Дата'}</th><th scope="col">Отзывы</th><th scope="col">Вопросы</th></tr></thead>
     <tbody>{data.buckets.map(bucket=><tr key={bucket.start}><th scope="row">{(period==='today'?hour:day).format(new Date(bucket.start))}</th><td>{number.format(bucket.reviews)}</td><td>{number.format(bucket.questions)}</td></tr>)}</tbody>
    </table></div>
   </details>}
   <div className="incoming-sync">
    {answered&&<span>Только подтверждённые публикации через ассистент. Ответы без даты доступны в списках.</span>}
    <span>Сводка из локальной базы · <time dateTime={data.updated_at}>{syncTime.format(new Date(data.updated_at))}</time> МСК</span>
    {empty&&<small>{answered?'За период нет подтверждённых публикаций':'За период в базе нет новых обращений'}</small>}
   </div>
  </footer>}
 </section>;
}
