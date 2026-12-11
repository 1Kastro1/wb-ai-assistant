'use client';
import {useEffect,useRef,useState} from 'react';
const reducedMotion=()=>window.matchMedia('(prefers-reduced-motion: reduce)');
// Animations follow the operating system's accessibility preference.
function motionAllowed(){return !reducedMotion().matches}

export function WorkspaceBackdrop(){
  useEffect(()=>{
    const preference=reducedMotion();
    const update=()=>{document.documentElement.dataset.motion=motionAllowed()?'on':'off'};
    update();preference.addEventListener('change',update);
    return()=>{preference.removeEventListener('change',update);delete document.documentElement.dataset.motion};
  },[]);
  return <div className="workspace-atmosphere" aria-hidden="true"><i className="ambient ambient-violet"/><i className="ambient ambient-mint"/><div className="ambient-grid"/></div>;
}

// Animate the existing surface without remounting editors or resetting their state.
export function WorkspaceTransition({section,store,loading}:{section:string;store:string;loading:boolean}){
  useEffect(()=>{
    const preference=reducedMotion(),surface=document.querySelector<HTMLElement>('.main>.body');
    if(loading||!motionAllowed()||!surface?.animate)return;
    // Fade only: no translation, scaling or movement of content/inputs.
    const animation=surface.animate([{opacity:.86},{opacity:1}],{duration:180,easing:'ease-out'});
    const stop=()=>{if(!motionAllowed())animation.cancel()};
    preference.addEventListener('change',stop);
    return()=>{animation.cancel();preference.removeEventListener('change',stop)};
  },[section,store,loading]);
  return null;
}

// Accessible text always contains the actual value, never interpolated frames.
export function AnimatedNumber({value,digits=0}:{value:number|null|undefined;digits?:number}){
  const known=typeof value==='number'&&Number.isFinite(value),next=known?value:null;
  const [display,setDisplay]=useState<number|null>(next),displayed=useRef<number|null>(next);
  useEffect(()=>{
    const preference=reducedMotion();let frame=0;const from=displayed.current;
    const finish=()=>{cancelAnimationFrame(frame);displayed.current=next;setDisplay(next)};
    if(next===null||from===null||from===next||!motionAllowed()){finish();return;}
    const started=performance.now();
    const tick=(time:number)=>{
      const progress=Math.min(1,Math.max(0,(time-started)/420));
      displayed.current=from+(next-from)*(1-Math.pow(1-progress,3));setDisplay(displayed.current);
      if(progress<1)frame=requestAnimationFrame(tick);
    };
    frame=requestAnimationFrame(tick);
    const changed=()=>{if(!motionAllowed())finish()};preference.addEventListener('change',changed);
    return()=>{cancelAnimationFrame(frame);preference.removeEventListener('change',changed)};
  },[next]);
  const format=(number:number|null)=>number===null?'—':number.toLocaleString('ru-RU',{minimumFractionDigits:0,maximumFractionDigits:digits});
  return <span className="animated-number"><span aria-hidden="true">{format(known?display:null)}</span><span className="sr-only">{format(next)}</span></span>;
}
