'use client';
import {useEffect,useRef,useState} from 'react';
import AppIcon from './AppIcon';
import {navLabel,visibleWorkspaceNav} from './AppSidebar';

export default function WorkspaceCommandPalette({nav,role,section,onSelect,onClose}:{nav:string[][];role:string;section:string;onSelect:(page:string)=>void;onClose:()=>void}){
 const ref=useRef<HTMLDialogElement>(null),input=useRef<HTMLInputElement>(null),list=useRef<HTMLDivElement>(null);
 const [search,setSearch]=useState(''),[cursor,setCursor]=useState(0);
 const normalized=search.trim().toLocaleLowerCase('ru-RU');
 const options=visibleWorkspaceNav(nav,role).filter(([,name])=>navLabel(name).toLocaleLowerCase('ru-RU').includes(normalized));
 const current=Math.min(cursor,Math.max(0,options.length-1));
 useEffect(()=>{list.current?.querySelector('[data-highlighted=true]')?.scrollIntoView({block:'nearest',behavior:'instant'})},[current]);
 useEffect(()=>{
  const dialog=ref.current;dialog?.showModal();input.current?.focus({preventScroll:true});
  return()=>dialog?.close();
 },[]);
 function choose(name:string){onClose();onSelect(name)}
 return <dialog ref={ref} className="workspace-command" aria-labelledby="workspace-command-title" onCancel={event=>{event.preventDefault();onClose()}} onClick={event=>{if(event.target===event.currentTarget)onClose()}}>
  <section className="workspace-command-content">
   <header><h2 id="workspace-command-title">Быстрый переход</h2><button type="button" aria-label="Закрыть быстрый переход" onClick={onClose}><AppIcon name="close"/></button></header>
   <div className="workspace-command-input"><AppIcon name="search"/><input ref={input} type="search" aria-label="Найти раздел" placeholder="Например, отзывы или аналитика" value={search} onChange={event=>{setSearch(event.target.value);setCursor(0)}} onKeyDown={event=>{
    if(event.key==='ArrowDown'||event.key==='ArrowUp'){event.preventDefault();setCursor(value=>options.length?((value+(event.key==='ArrowDown'?1:-1)+options.length)%options.length):0)}
    if(event.key==='Enter'&&options[current]){event.preventDefault();choose(options[current][1])}
   }}/>{search!==''&&<button type="button" className="workspace-command-clear" aria-label="Очистить поиск" title="Очистить поиск" onClick={()=>{setSearch('');setCursor(0);input.current?.focus({preventScroll:true})}}><AppIcon name="close"/></button>}<kbd>Esc</kbd></div>
   <div ref={list} className="workspace-command-options" role="group" aria-label="Доступные разделы">
    {options.map(([,name],index)=><button type="button" key={name} data-highlighted={index===current} onPointerEnter={()=>setCursor(index)} onClick={()=>choose(name)}><AppIcon name={name}/><span>{navLabel(name)}</span>{section===name?<span className="workspace-command-current">Открыт</span>:<AppIcon name="arrow-up-right"/>}</button>)}
    {!options.length&&<p role="status">Раздел не найден. Попробуйте другое название.</p>}
   </div>
   <footer><span><kbd>↑</kbd> <kbd>↓</kbd> Выбор</span><span><kbd>Enter</kbd> Открыть</span><span>Только доступные вам разделы</span></footer>
  </section>
 </dialog>;
}
