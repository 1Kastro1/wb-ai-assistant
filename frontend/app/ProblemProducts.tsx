'use client';
import {useState} from 'react';

type Product={id:string;name:string;brand?:string;negative:number;average:number;total?:number;overall_average?:number};
type Sort='count'|'share'|'rating';
const PAGE_SIZE=5;
const share=(p:Product)=>typeof p.total==='number'&&Number.isFinite(p.total)&&p.total>0&&Number.isFinite(p.negative)?Math.max(0,Math.min(100,p.negative/p.total*100)):null;
const number=(value:number|undefined)=>typeof value==='number'&&Number.isFinite(value)?value.toLocaleString('ru-RU',{maximumFractionDigits:1}):'—';
export function rankProducts(products:Product[],query:string,sort:Sort){
 const q=query.trim().toLocaleLowerCase('ru-RU');
 const filtered=products.filter(p=>!q||[p.name,p.brand,p.id].some(value=>String(value||'').toLocaleLowerCase('ru-RU').includes(q)));
 const metric=(p:Product)=>sort==='share'?share(p):sort==='rating'?(Number.isFinite(p.average)?p.average:null):Number.isFinite(p.negative)?p.negative:null;
 return filtered.sort((a,b)=>{
  const left=metric(a),right=metric(b);
  if(left===null)return right===null?0:1;
  if(right===null)return -1;
  return sort==='rating'?left-right:right-left;
 });
}
export default function ProblemProducts({products,loading,onSelect,onAttention,selectedId=''}:{products:Product[];loading:boolean;onSelect:(product:Product)=>void;onAttention:()=>void;selectedId?:string}){
 const [query,setQuery]=useState(''),[sort,setSort]=useState<Sort>('count'),[page,setPage]=useState(0);
 const ranked=rankProducts(products,query,sort),lastPage=Math.max(0,Math.ceil(ranked.length/PAGE_SIZE)-1),current=Math.min(page,lastPage);
 const visible=ranked.slice(current*PAGE_SIZE,(current+1)*PAGE_SIZE);
 return <section className="card problem-products">
  <div className="section-title"><div><h3>Товары с наибольшим негативом</h3><p className="muted">Подборка из сводки магазина. Нажмите на строку для подробностей.</p></div><button type="button" onClick={onAttention}>Все отзывы 1–3★ →</button></div>
  {products.length>0&&<div className="analytics-product-tools"><label className="analytics-product-search"><span>Поиск в подборке</span><input type="search" value={query} placeholder="Название, бренд или артикул" onChange={event=>{setQuery(event.target.value);setPage(0)}}/></label><label>Сортировка<select aria-label="Сортировка проблемных товаров" value={sort} onChange={event=>{setSort(event.target.value as Sort);setPage(0)}}><option value="count">По числу негативных</option><option value="share">По доле негатива</option><option value="rating">По низкой оценке 1–3★</option></select></label><span className="analytics-meta">{ranked.length} из {products.length} в подборке</span></div>}
  {visible.length?<><div className="analytics-product-columns" aria-hidden="true"><span>Товар / бренд</span><span>Отзывы 1–3★</span><span>Доля негатива</span><span/></div><div className="problem-products-list">{visible.map((p,index)=>{
   const rate=share(p);
   return <button type="button" className={"problem-product"+(selectedId===p.id?" is-selected":"")} key={p.id} aria-pressed={selectedId===p.id} aria-controls="product-feedback-panel" aria-label={'Показать статистику обратной связи о товаре '+p.name} onClick={()=>onSelect(p)}>
    <span className="analytics-product-identity"><span className="problem-product-rank" aria-hidden="true">{current*PAGE_SIZE+index+1}</span><span className="problem-product-copy"><strong title={p.name}>{p.name}</strong><span title={p.brand||'Без бренда'}>{p.brand||'Без бренда'}<i aria-hidden="true">·</i><span title="Средняя оценка в отзывах 1–3 звезды" aria-label={'Средняя оценка '+p.average+' в отзывах 1–3 звезды'}>★ {number(p.average)}</span></span></span></span>
    <span className="problem-product-count"><b>{number(p.negative)}</b><small>отзывов 1–3★</small></span>
    <span className="analytics-product-rate"><small className="analytics-product-share">{rate===null?'Нет общего числа отзывов':number(rate)+'% из '+number(p.total)}</small><span className="analytics-rate-track" aria-hidden="true"><i style={{width:(rate??0)+'%'}}/></span></span>
    <span className="problem-product-arrow" aria-hidden="true">↗</span>
   </button>})}</div>
   <div className="analytics-product-pagination"><span>{current*PAGE_SIZE+1}–{Math.min((current+1)*PAGE_SIZE,ranked.length)} из {ranked.length} товаров в подборке</span><div><button type="button" disabled={current===0} onClick={()=>setPage(current-1)} aria-label="Предыдущие товары">←</button><button type="button" disabled={current>=lastPage} onClick={()=>setPage(current+1)} aria-label="Следующие товары">→</button></div></div>
  </>:<p className="analytics-empty" role="status">{loading?'Загружаем сводку магазина…':products.length?'По запросу ничего не найдено.':'Отзывов 1–3★ в списке пока нет.'}</p>}
 </section>;
}
