'use client';
import {useState} from 'react';
import ActionButton from './ActionButton';
type Row=Record<string,any>;
const SOURCE='Тип товара подтверждён владельцем';
export const PRODUCT_TYPES=[
 'Автозапчасть','Ремень ГРМ','Ремень приводной','Ролик ГРМ','Натяжитель ремня',
 'Фильтр масляный','Фильтр воздушный','Фильтр салонный','Фильтр топливный',
 'Тормозные колодки','Тормозной диск','Свеча зажигания','Амортизатор',
 'Подшипник ступицы','Шаровая опора','Рулевой наконечник',
] as const;
const identityFields=['id','marketplace','brand','part_number','name'] as const;
type Identity = Record<typeof identityFields[number],string>;
export function productTypeIdentity(product:Row):Identity|null{
 if(!product||product.identity_warning||!['wb','ozon'].includes(product.marketplace))return null;
 const server=product.owner_type_state?.identity;
 if(!server||typeof server!=='object'||!identityFields.every(key=>server[key]===product[key]))return null;
 if(!identityFields.every(key=>typeof product[key]==='string'&&product[key].trim()))return null;
 return Object.fromEntries(identityFields.map(key=>[key,product[key]])) as Identity;
}
export function productTypeRequest(product:Row,storeId:string,owner:boolean,canManage:boolean,type:string,confirmed:boolean){
 const identity=productTypeIdentity(product),state=product.owner_type_state;
 if(!owner||!canManage||!identity||typeof storeId!=='string'||!storeId.trim()||state?.store_id!==storeId||!confirmed||!(PRODUCT_TYPES as readonly string[]).includes(type))return null;
 if(!['unconfirmed','confirmed','needs_reconfirmation'].includes(state.state)||typeof state.revision!=='string'||!(/^[0-9a-f]{64}$/).test(state.revision))return null;
 const previous=state.state==='confirmed'?currentProductType(product,storeId):null;
 if(state.state==='confirmed'&&!previous)return null;
 return {path:'/products/'+encodeURIComponent(identity.id)+'/facts',body:{text:type,source:SOURCE,kind:'product_type',expected_identity:identity,expected_store_id:storeId,expected_previous_receipt:previous?state.receipt:null,expected_owner_type_revision:state.revision}};
}
export function currentProductType(product:Row,storeId:string){
 const identity=productTypeIdentity(product),state=product.owner_type_state;
 if(!identity||state?.store_id!==storeId||state.state!=='confirmed'||typeof state.label!=='string'||!PRODUCT_TYPES.some(type=>type.toLowerCase()===state.label)||typeof state.receipt!=='string'||!(/^[0-9a-f]{32}$/).test(state.receipt))return null;
 return {label:state.label,path:'/products/'+encodeURIComponent(identity.id)+'/owner-type/'+encodeURIComponent(state.receipt)};
}
export default function OwnerProductType({product,storeId,owner,canManage,busy,onSave,onRemove}:{product:Row;storeId:string;owner:boolean;canManage:boolean;busy:boolean;onSave:(path:string,body:unknown)=>Promise<boolean>;onRemove:(path:string)=>Promise<boolean>}){
 const identity=productTypeIdentity(product);
 if(!owner||!canManage||!storeId||product.owner_type_state?.store_id!==storeId)return null;
 if(!identity)return product.owner_type_state?.state==='identity_conflict'?<p className="muted" role="status">Для подтверждения типа сначала сверьте бренд и единственный артикул товара.</p>:null;
 // A new exact identity or store requires a new deliberate confirmation.
 return <TypeEditor key={JSON.stringify([storeId,identity,product.owner_type_state.revision])} product={product} identity={identity} storeId={storeId} owner={owner} canManage={canManage} busy={busy} onSave={onSave} onRemove={onRemove}/>;
}
function TypeEditor({product,identity,storeId,owner,canManage,busy,onSave,onRemove}:{product:Row;identity:Identity;storeId:string;owner:boolean;canManage:boolean;busy:boolean;onSave:(path:string,body:unknown)=>Promise<boolean>;onRemove:(path:string)=>Promise<boolean>}){
 const [type,setType]=useState(''),[confirmed,setConfirmed]=useState(false),[message,setMessage]=useState('');
 const request=productTypeRequest(product,storeId,owner,canManage,type,confirmed);
 const current=currentProductType(product,storeId);
 async function remove(){
  if(!current||busy)return false;
  setMessage('');setConfirmed(false);
  const removed=await onRemove(current.path);
  setMessage(removed?'Подтверждение типа удалено.':'Подтверждение изменилось. Обновите карточку товара.');
  return removed;
 }
 async function save(){
  if(busy||!request)return false;
  setMessage('');setConfirmed(false);
  const saved=await onSave(request.path,request.body);
  setMessage(saved?'Тип товара сохранён. Ответы по-прежнему проверяются по правилам магазина.':'Не удалось подтвердить сохранение. Обновите карточку перед повтором.');
  if(saved)setType('');
  return saved;
 }
 return <details className="product-source-settings"><summary>Тип автозапчасти для ответов на отзывы</summary><div className="fact-editor">
  <p className="muted">Подтвердите только тип этой точной карточки. Это не подтверждает совместимость с конкретным автомобилем и не отправляет ответы покупателям.</p>
  <p><strong>{identity.brand} · {identity.part_number}</strong><br/>{identity.name}<br/><small>{identity.marketplace==='wb'?'Wildberries':'Ozon'}</small></p>
  {current?<div><span className="pill green">Тип подтверждён владельцем</span><p>{current.label}</p><ActionButton label="Удалить подтверждение типа" pendingLabel="Удаляем…" disabled={busy} onAction={remove}/></div>:product.owner_type_state?.state==='needs_reconfirmation'?<p className="muted" role="status">Прежнее подтверждение больше не действует. Подтвердите тип заново.</p>:<p className="muted">Тип пока не подтверждён.</p>}
  <label>Подтверждённый тип товара<select value={type} disabled={busy} onChange={event=>{setType(event.target.value);setConfirmed(false);setMessage('')}}><option value="">Выберите тип</option>{PRODUCT_TYPES.map(value=><option key={value} value={value}>{value}</option>)}</select></label>
  <label><input type="checkbox" checked={confirmed} disabled={busy||!type} onChange={event=>setConfirmed(event.target.checked)}/> Подтверждаю тип именно этой запчасти</label>
  <ActionButton className="primary" label="Подтвердить тип" pendingLabel="Сохраняем…" disabled={busy||!request} onAction={save}/>
  {message&&<p role="status">{message}</p>}
 </div></details>;
}
