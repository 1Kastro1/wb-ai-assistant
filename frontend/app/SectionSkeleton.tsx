'use client';
import {createContext,useCallback,useContext,useEffect,useState,type ReactNode} from 'react';

const Register=createContext<((title:string)=>()=>void)|null>(null);
const Pending=createContext('');
export function SectionRefreshProvider({children}:{children:ReactNode}){
 const [entries,setEntries]=useState<Map<symbol,string>>(()=>new Map());
 const register=useCallback((title:string)=>{
   const key=Symbol();
   setEntries(prev=>new Map(prev).set(key,title));
   return ()=>setEntries(prev=>{const next=new Map(prev);next.delete(key);return next});
 },[]);
 return <Register.Provider value={register}><Pending.Provider value={entries.values().next().value||''}>{children}</Pending.Provider></Register.Provider>;
}
export function SectionRefreshSlot({active,title,busy=false}:{active:boolean;title:string;busy?:boolean}){
 const fallback=useContext(Pending);
 const name=active?title:fallback;
 return <div className="section-refresh-slot" role="status" aria-live="polite" aria-atomic="true">
   {(busy||name)&&<span className="section-refresh-pill" data-kind={busy?'action':'section'}><i aria-hidden="true"/><span>{busy?'Выполняем действие…':'Обновляем раздел «'+name+'»…'}</span></span>}
 </div>;
}
export default function SectionSkeleton({title}:{title:string}){
 const register=useContext(Register);
 useEffect(()=>register?.(title),[register,title]);
 return register?null:<SectionRefreshSlot active title={title}/>;
}
