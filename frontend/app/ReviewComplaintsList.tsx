'use client';

import {useEffect,useState} from 'react';
import {api} from './client';
import {complaintStatuses,type ComplaintStatus} from './ReviewComplaint';
import './review-complaint.css';

type Complaint = {id:string; product:string; rating:number; date:string; reason:string; text:string; status:ComplaintStatus};
const pageSize=20;
const views = {all:'Все', pending:'Ждут ответа', resolved:'Есть ответ', draft:'Черновики'};

export default function ReviewComplaintsList() {
  const [status,setStatus]=useState('all');
  const [offset,setOffset]=useState(0);
  const [refresh,setRefresh]=useState(0);
  const [rows,setRows]=useState<Complaint[]>([]);
  const [hasMore,setHasMore]=useState(false);
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState('');

  useEffect(()=>{
    let active=true;
    setLoading(true);
    setError('');
    void api('/review-complaints?'+new URLSearchParams({status,offset:String(offset),limit:String(pageSize)}))
      .then(data=>{if(active){setRows(data.items);setHasMore(data.has_more)}})
      .catch(error=>{if(active)setError(error.message)})
      .finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[status,offset,refresh]);

  return <section className="review-complaints-list" aria-label="Жалобы на отзывы Wildberries">
    <div className="review-complaints-toolbar">
      <div className="review-complaints-filters" role="group" aria-label="Статус жалобы">
        {Object.entries(views).map(([id,label])=><button type="button" key={id} aria-pressed={status===id}
          onClick={()=>{setStatus(id);setOffset(0)}}>{label}</button>)}
      </div>
      <a href="https://seller.wildberries.ru/" target="_blank" rel="noopener noreferrer">Кабинет Wildberries</a>
    </div>
    {loading?<p role="status">Загружаем жалобы…</p>:error?<div className="save-error" role="alert">
      {error} <button type="button" onClick={()=>setRefresh(value=>value+1)}>Повторить</button>
    </div>:rows.length?<div className="card review-complaints-scroll"><table className="review-complaints-table">
      <thead><tr><th>Товар</th><th>Причина</th><th>Описание</th><th>Статус</th><th>Отзыв</th></tr></thead>
      <tbody>{rows.map(item=><tr key={item.id}>
        <td><strong>{item.product}</strong></td>
        <td>{item.reason}</td><td>{item.text||'—'}</td>
        <td><span className={'complaint-status '+item.status}>{complaintStatuses[item.status]}</span></td>
        <td><span className="complaint-rating">{item.rating} ★</span><br/><small>{new Date(item.date).toLocaleDateString('ru-RU',{timeZone:'Europe/Moscow'})}</small></td>
      </tr>)}</tbody>
    </table></div>:<p className="muted">По выбранному статусу жалоб нет. Черновик можно сохранить в карточке отзыва Wildberries.</p>}
    {(offset>0||hasMore)&&<div className="button-row">
      <button type="button" disabled={loading||offset===0} onClick={()=>setOffset(value=>value-pageSize)}>Назад</button>
      <button type="button" disabled={loading||!hasMore} onClick={()=>setOffset(value=>value+pageSize)}>Далее</button>
    </div>}
  </section>;
}
