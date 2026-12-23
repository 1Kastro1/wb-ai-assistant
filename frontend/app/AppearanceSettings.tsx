'use client';
import {useEffect,useRef,useState} from 'react';

const presets=[
 {id:'current',title:'Текущий',description:'Вернуться к привычному интерфейсу.'},
 {id:'lavender',title:'Лаванда',description:'Светлая боковая панель и акцент на сводке.'},
 {id:'mint',title:'Мята',description:'Горизонтальная навигация и больше места для работы.'},
 {id:'graphite',title:'Графит',description:'Тёмный интерфейс. В отзывах редактор слева, очередь справа.'},
 {id:'studio',title:'Студия',description:'Спокойное рабочее пространство, панель показателей и быстрый переход между разделами.'},
 {id:'pearl',title:'Жемчуг',description:'Молочное стекло, золотистые огоньки, спокойный фон.'},
 {id:'ice',title:'Лёд',description:'Холодное голубое стекло и сиреневые акценты.'},
 {id:'glass-graphite',title:'Графит · стекло',description:'Дымчатая тёмная панель с янтарными бликами.'},
] as const;
export type Appearance=typeof presets[number]['id'];
export type GlassTheme='pearl'|'ice'|'glass-graphite';
export const glassThemes=[{id:'pearl',title:'Жемчуг'},{id:'ice',title:'Лёд'},{id:'glass-graphite',title:'Графит'}] as const;
export function isGlassTheme(value:unknown):value is GlassTheme{return glassThemes.some(theme=>theme.id===value)}
export type GlassPreferences={transparency:number;blur:number;speed:number;lights:boolean;motion:boolean};
const defaults:GlassPreferences={transparency:60,blur:5,speed:100,lights:true,motion:true};
export function normalizeGlass(value:unknown):GlassPreferences{
 const raw=value&&typeof value==='object'?value as Partial<GlassPreferences>:{};
 const number=(field:unknown,fallback:number,min:number,max:number)=>typeof field==='number'&&Number.isFinite(field)?Math.min(max,Math.max(min,field)):fallback;
 return {transparency:number(raw.transparency,60,25,80),blur:number(raw.blur,5,0,14),speed:number(raw.speed,100,50,175),lights:typeof raw.lights==='boolean'?raw.lights:true,motion:typeof raw.motion==='boolean'?raw.motion:true};
}
const glassKey=(id:string)=>'workspace-glass-preferences:'+encodeURIComponent(id);
const valid=(value:unknown):Appearance=>presets.find(p=>p.id===value)?.id??'current';
const key=(id:string)=>'workspace-appearance:'+encodeURIComponent(id);

export function useWorkspaceAppearance(accountId?:string){
 const [saved,setSaved]=useState<{accountId?:string;value:Appearance}>({value:'current'});
 useEffect(()=>{
  let value:Appearance='current';
  if(accountId)try{value=valid(localStorage.getItem(key(accountId)))}catch{}
  setSaved({accountId,value});
 },[accountId]);
 const appearance=saved.accountId===accountId?saved.value:'current';
 function changeAppearance(value:Appearance){
  if(!accountId)return;
  const next=valid(value);
  setSaved({accountId,value:next});
  try{localStorage.setItem(key(accountId),next)}catch{}
 }
 const [savedGlass,setSavedGlass]=useState<{accountId?:string;value:GlassPreferences}>({value:defaults});
 useEffect(()=>{let value=defaults;if(accountId)try{value=normalizeGlass(JSON.parse(localStorage.getItem(glassKey(accountId))||'null'))}catch{}setSavedGlass({accountId,value});},[accountId]);
 const glassPreferences=savedGlass.accountId===accountId?savedGlass.value:defaults;
 function changeGlass(next:GlassPreferences){if(!accountId)return;const value=normalizeGlass(next);setSavedGlass({accountId,value});try{localStorage.setItem(glassKey(accountId),JSON.stringify(value))}catch{}}
 return {appearance,changeAppearance,glassPreferences,changeGlass};
}

export default function AppearanceSettings({value,onChange,onClose,glassPreferences,changeGlass}:{value:Appearance;onChange:(value:Appearance)=>void;onClose:()=>void;glassPreferences?:GlassPreferences;changeGlass?:(value:GlassPreferences)=>void}){
 const ref=useRef<HTMLDialogElement>(null);
 useEffect(()=>{
  const dialog=ref.current;
  dialog?.showModal();
  return()=>dialog?.close();
 },[]);
 return <dialog ref={ref} className="appearance-dialog" aria-labelledby="appearance-heading" onCancel={e=>{e.preventDefault();onClose()}} onClick={e=>{if(e.target===e.currentTarget)onClose()}}>
  <section className="appearance-dialog-content">
   <header><div><h2 id="appearance-heading">Оформление</h2><p>Только для вашего аккаунта в этом браузере.</p></div><button type="button" className="appearance-close" aria-label="Закрыть оформление" onClick={onClose}>×</button></header>
   <fieldset className="appearance-options"><legend className="sr-only">Вариант оформления</legend>
    {presets.map(p=><label key={p.id} className="appearance-choice" data-preview={p.id} data-selected={value===p.id}>
     <input type="radio" name="workspace-appearance" value={p.id} checked={value===p.id} onChange={()=>onChange(p.id)}/>
     <span className="appearance-miniature" aria-hidden="true"><i/><span><i/><i/><i/></span></span>
     <span className="appearance-choice-copy"><strong>{p.title}</strong><small>{p.description}</small></span>
    </label>)}
   </fieldset>
   {isGlassTheme(value)&&glassPreferences&&changeGlass&&<fieldset className="glass-adjustments"><legend>Стекло и анимация</legend>
    <label className="glass-slider"><span>Прозрачность стекла <output>{glassPreferences.transparency}%</output></span><input aria-label="Прозрачность стекла" type="range" min={25} max={80} step={5} value={glassPreferences.transparency} onChange={event=>changeGlass({...glassPreferences,transparency:Number(event.target.value)})}/></label>
    <label className="glass-slider"><span>Размытие <output>{glassPreferences.blur} px</output></span><input aria-label="Размытие стекла" type="range" min={0} max={14} step={1} value={glassPreferences.blur} onChange={event=>changeGlass({...glassPreferences,blur:Number(event.target.value)})}/></label>
    <label className="glass-slider"><span>Скорость мерцания <output>{(glassPreferences.speed/100).toLocaleString('ru-RU')}×</output></span><input aria-label="Скорость мерцания" type="range" min={50} max={175} step={25} value={glassPreferences.speed} onChange={event=>changeGlass({...glassPreferences,speed:Number(event.target.value)})}/></label>
    <div className="glass-adjustment-toggles"><label><input type="checkbox" checked={glassPreferences.lights} onChange={event=>changeGlass({...glassPreferences,lights:event.target.checked})}/>Огоньки</label><label><input type="checkbox" checked={glassPreferences.motion} onChange={event=>changeGlass({...glassPreferences,motion:event.target.checked})}/>Анимация оформления</label><button type="button" onClick={()=>changeGlass(defaults)}>Сбросить</button></div><small>Настройки не меняют работу ассистента. Системное уменьшение движения учитывается автоматически.</small>
   </fieldset>}
   <footer><span>Изменения вступают в силу сразу.</span><button type="button" onClick={onClose}>Готово</button></footer>
  </section>
 </dialog>;
}
