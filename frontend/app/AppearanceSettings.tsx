'use client';
import {useEffect,useRef,useState} from 'react';

const presets=[
 {id:'current',title:'Текущий',description:'Вернуться к привычному интерфейсу.'},
 {id:'lavender',title:'Лаванда',description:'Светлая боковая панель и акцент на сводке.'},
 {id:'mint',title:'Мята',description:'Горизонтальная навигация и больше места для работы.'},
 {id:'graphite',title:'Графит',description:'Тёмный интерфейс. В отзывах редактор слева, очередь справа.'},
 {id:'studio',title:'Студия',description:'Спокойное рабочее пространство, панель показателей и быстрый переход между разделами.'},
] as const;
type Appearance=typeof presets[number]['id'];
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
 return {appearance,changeAppearance};
}

export default function AppearanceSettings({value,onChange,onClose}:{value:Appearance;onChange:(value:Appearance)=>void;onClose:()=>void}){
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
   <footer><span>Изменения вступают в силу сразу.</span><button type="button" onClick={onClose}>Готово</button></footer>
  </section>
 </dialog>;
}
