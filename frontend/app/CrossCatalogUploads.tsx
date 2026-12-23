'use client';
import {useEffect,useState} from 'react';
import {api} from './client';
import CatalogUpload from './CatalogUpload';

type Catalog={id:string;source:string;rows:number;verified:boolean;active:boolean};
export default function CrossCatalogUploads({storeId,owner}:{storeId:string;owner:boolean}){
 const [open,setOpen]=useState(false),[items,setItems]=useState<Catalog[]>([]),[loading,setLoading]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
 async function load(){const value=await api('/fitment/catalogs');setItems(value)}
 useEffect(()=>{
  let stopped=false;setItems([]);setError('');setLoading(open);
  if(open)api('/fitment/catalogs').then(value=>{if(!stopped)setItems(value)}).catch(e=>{if(!stopped)setError(e instanceof Error?e.message:'Не удалось загрузить каталоги')}).finally(()=>{if(!stopped)setLoading(false)});
  return()=>{stopped=true};
 },[storeId,open]);
 async function toggle(item:Catalog){setBusy(true);setError('');try{await api('/fitment/catalogs/'+item.id+'/enabled','POST',{active:!item.active});await load()}catch(e){setError(e instanceof Error?e.message:'Не удалось изменить состояние каталога')}finally{setBusy(false)}}
 return <details className="product-tools" open={open} onToggle={event=>setOpen(event.currentTarget.open)}>
  <summary>Кросс-каталоги для подбора по VIN / FRAME</summary>
  {open&&<div className="cross-catalog">
   {owner&&<CatalogUpload onDone={load}/>}
   {error&&<p className="save-error" role="alert">{error}</p>}
   <h3>Загруженные каталоги</h3>
   {loading?<p role="status" className="muted">Загружаем каталоги…</p>:items.length?items.map(item=><div className="context-stat" key={item.id}><span><b>{item.source}</b><small>{item.rows} строк · {item.verified?'Проверен':'Не проверен'} · {item.active?'Включён':'Отключён'}</small></span>{owner&&<button disabled={busy} onClick={()=>void toggle(item)}>{item.active?'Отключить':'Включить'}</button>}</div>):<p className="muted">Каталогов пока нет.</p>}
  </div>}
 </details>;
}
