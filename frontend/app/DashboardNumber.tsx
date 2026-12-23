'use client';
import {useLayoutEffect,useRef,useState} from 'react';
import {dashboardCountAt,dashboardCountStart,dashboardCountDuration} from './dashboard-counter.mjs';

// The accessible value and reserved width are always the actual result;
// only the visual layer interpolates. No live region announces each frame.
export default function DashboardNumber({value,scope,digits=0,suffix=''}:{value:number|null|undefined;scope:string;digits?:number;suffix?:string}){
 const next=typeof value==='number'&&Number.isFinite(value)&&value>=0?value:null;
 const ref=useRef<HTMLSpanElement>(null),last=useRef<{scope:string,value:number|null}>({scope,value:null});
 const [visible,setVisible]=useState<number|null>(next);
 useLayoutEffect(()=>{
  let frame=0,stopped=false;
  const preference=window.matchMedia('(prefers-reduced-motion: reduce)');
  const shell=ref.current?.closest<HTMLElement>('[data-glass-theme]');
  const allowed=()=>!document.hidden&&!preference.matches&&shell?.dataset.glassMotion!=='off'&&document.documentElement.dataset.motion!=='off';
  const publish=(n:number|null)=>{last.current={scope,value:n};setVisible(n)};
  const finish=()=>{stopped=true;if(frame)cancelAnimationFrame(frame);publish(next)};
  const from=dashboardCountStart(last.current.value,next,last.current.scope===scope);
  if(next===null||from===null||from===next||!allowed()){finish();return}
  publish(from);
  const started=performance.now();
  function tick(time:number){
   if(stopped)return;
   if(!allowed()||time-started>=dashboardCountDuration){finish();return}
   publish(dashboardCountAt(from,next,time-started));
   frame=requestAnimationFrame(tick);
  }
  const motionChanged=()=>{if(!allowed())finish()};
  const observer=shell&&typeof MutationObserver!=='undefined'?new MutationObserver(motionChanged):null;
  observer?.observe(shell!,{attributes:true,attributeFilter:['data-glass-motion']});
  preference.addEventListener('change',motionChanged);
  document.addEventListener('visibilitychange',motionChanged);
  frame=requestAnimationFrame(tick);
  return()=>{stopped=true;cancelAnimationFrame(frame);observer?.disconnect();preference.removeEventListener('change',motionChanged);document.removeEventListener('visibilitychange',motionChanged)};
 },[next,scope]);
 const format=(n:number|null)=>n===null?'—':n.toLocaleString('ru-RU',{maximumFractionDigits:digits})+suffix;
 return <span ref={ref} className="dashboard-number">
  <span className="dashboard-number-reserve" aria-hidden="true">{format(next)}</span>
  <span className="dashboard-number-visual" aria-hidden="true">{format(next===null?null:visible??next)}</span>
  <span className="sr-only">{format(next)}</span>
 </span>;
}
