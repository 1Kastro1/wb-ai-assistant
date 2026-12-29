'use client';
import {useEffect,useRef,useState} from 'react';
import {api} from './client';
type Connection={store_id:string;source:'dedicated'|'none';configured:boolean;dedicated:boolean;verification:'unverified'|'none'};
const PATH='/analytics/dimensions/connection';
export default function PenaltyConnection({storeId,onChanged,onStatus}:{storeId:string;onChanged:()=>void;onStatus:(configured:boolean)=>void}){
 const path=PATH+'?store_id='+encodeURIComponent(storeId);
 const [state,setState]=useState<Connection|null>(null),[busy,setBusy]=useState(false),[token,setToken]=useState(''),[notice,setNotice]=useState(''),[error,setError]=useState(''),[confirmDisconnect,setConfirmDisconnect]=useState(false);
 const live=useRef(true);
 useEffect(()=>{live.current=true;setToken('');setState(null);onStatus(false);void api(path).then(value=>{if(live.current&&value.store_id===storeId){setState(value);onStatus(value.source==='dedicated'&&value.configured===true)}}).catch(()=>{if(live.current)setError('Не удалось получить состояние подключения.')});return()=>{live.current=false}},[storeId]);
 async function save(disconnect=false){
  if(busy||(!disconnect&&!token.trim()))return;
  setBusy(true);setError('');setNotice('');
  try{
    await api(path,'PATCH',disconnect?{disconnect:true}:{token:token.trim()});
    // An accepted change invalidates both monitor views and previous connection history.
    if(live.current){onStatus(false);onChanged();setState(null);setConfirmDisconnect(false)}
    const result=await api(path);
    if(live.current&&result.store_id===storeId){setState(result);onStatus(result.source==='dedicated'&&result.configured===true);setNotice(disconnect?'Отдельный токен отключён. Мониторинг остановлен.':'Токен сохранён. Включите нужные проверки отдельно; доступ подтвердится только при чтении данных.')}
  }catch{if(live.current)setError('Не удалось сохранить подключение. Проверьте формат токена и выбранный магазин.')}
  finally{if(live.current){setToken('');setBusy(false)}}
 }
 return <section className="penalty-card" aria-label="Подключение данных WB">
  <h2>Подключение данных WB</h2>
  <p>{!state?'Проверяем настройки подключения…':state.configured&&state.source==='dedicated'?'Отдельный токен сохранён, доступ не проверен.':state.source==='dedicated'?'Сохранённый токен не подходит или истёк. Замените его.':'Отдельный токен не подключён. Мониторинг выключен.'}</p>
  <details className="penalty-source-fold"><summary>{state?.dedicated?'Заменить отдельный токен':'Установить отдельный токен'}</summary>
   <p>Создайте персональный токен WB только на чтение с категориями «Маркетплейс» и «Аналитика». Он используется только для контроля FBS и замеров; токен отзывов и вопросов не меняется.</p>
   <label>Новый токен WB<input type="password" autoComplete="new-password" value={token} onChange={event=>setToken(event.target.value)} disabled={busy}/></label>
   <div className="penalty-copy"><button type="button" className="primary" disabled={busy||!state||!token.trim()} onClick={()=>void save()}>Сохранить отдельный токен</button></div>
  </details>
  {state?.dedicated&&!confirmDisconnect&&<button type="button" disabled={busy} onClick={()=>setConfirmDisconnect(true)}>Отключить токен</button>}
  {confirmDisconnect&&<div className="penalty-banner"><b>Отключить отдельный токен?</b><p>Остановятся обе проверки WB. Токен отзывов и вопросов не изменится.</p><div className="penalty-copy"><button type="button" disabled={busy} onClick={()=>setConfirmDisconnect(false)}>Отмена</button><button type="button" disabled={busy} onClick={()=>void save(true)}>Подтвердить отключение</button></div></div>}
  {notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
 </section>;
}
