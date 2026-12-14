'use client';
import {useEffect,useRef,useState} from 'react';
import {api} from './client';

type Summary={active_count:number;current_expires_at:number;revoked_count?:number};
export default function AccountSessions(){
 const [data,setData]=useState<Summary|null>(null),[password,setPassword]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const mounted=useRef(false),pending=useRef(false);
 useEffect(()=>{mounted.current=true;void refresh();return()=>{mounted.current=false}},[]);
 async function refresh(){
  if(pending.current)return;
  pending.current=true;setBusy(true);setError('');
  try{const result=await api('/auth/sessions','GET',undefined,15000);if(mounted.current)setData(result)}
  catch(e){if(mounted.current){setError(e instanceof Error?e.message:'Не удалось получить сеансы');setData(null)}}
  finally{pending.current=false;if(mounted.current)setBusy(false)}
 }
 async function revoke(){
  if(pending.current||!password)return;
  const submitted=password;
  pending.current=true;setBusy(true);setError('');setNotice('');setPassword('');
  try{const result=await api('/auth/sessions/revoke-others','POST',{current_password:submitted},15000);if(mounted.current){setData(result);setNotice('Завершено других сеансов: '+result.revoked_count+'. Текущий сеанс сохранён.')}}
  catch(e){if(mounted.current){setError(e instanceof Error?e.message:'Не удалось завершить сеансы');setData(null)}}
  finally{pending.current=false;if(mounted.current)setBusy(false)}
 }
 return <section className="card settings-narrow account-sessions">
  <div className="card-heading"><div><h3>Личный аккаунт · сеансы</h3><p className="muted">Управление только Вашими сеансами. Остальные сотрудники сохраняют доступ.</p></div><button type="button" disabled={busy} onClick={()=>void refresh()}>Обновить</button></div>
  <div className="session-summary"><div><span>Активных сеансов</span><strong>{data?.active_count??'—'}</strong></div><div><span>Текущий сеанс до</span><strong>{data?new Date(data.current_expires_at*1000).toLocaleString('ru-RU'):'—'}</strong></div></div>
  <p className="muted">Для завершения сеансов на других устройствах подтвердите пароль. Текущий браузер останется авторизованным.</p>
  <form onSubmit={event=>{event.preventDefault();void revoke()}}><label>Текущий пароль<input type="password" autoComplete="current-password" value={password} onChange={event=>setPassword(event.target.value)} maxLength={1024} disabled={busy} required/></label><button className="primary" disabled={busy||!data||data.active_count<2||!password}>{busy?'Проверяем…':'Завершить другие сеансы'}</button></form>
  {error&&<p className="error" role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
 </section>
}
