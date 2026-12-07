'use client';

import {useState} from 'react';
import {api} from './client';
import './review-complaint.css';

type Draft = {reason:string; evidence:string; text:string; revision:number};
const emptyDraft:Draft = {reason:'',evidence:'',text:'',revision:0};

export default function ReviewComplaint({reviewId, assistantEnabled}:{reviewId:string; assistantEnabled:boolean}) {
  const [reasons,setReasons]=useState<Record<string,string>|null>(null);
  const [draft,setDraft]=useState<Draft>(emptyDraft);
  const [busy,setBusy]=useState('');
  const [error,setError]=useState('');
  const [notice,setNotice]=useState('');
  const path='/reviews/'+encodeURIComponent(reviewId)+'/complaint';
  const valid=draft.text.trim().length>=50 && draft.text.trim().length<=1000;

  async function run(label:string, operation:()=>Promise<void>) {
    setBusy(label);
    setError('');
    setNotice('');
    try { await operation(); }
    catch(error) { setError(error instanceof Error ? error.message : 'Операцию не удалось выполнить.'); }
    finally { setBusy(''); }
  }

  function load() {
    return run('Загружаем…',async()=>{
      const data=await api(path);
      setReasons(data.reasons);
      setDraft(data.draft||emptyDraft);
    });
  }

  function change(field:'reason'|'evidence'|'text', value:string) {
    setNotice('');
    setDraft(current=>({...current,[field]:value}));
  }

  return <details className="review-complaint" onToggle={event=>{
    if(event.currentTarget.open&&!reasons&&!busy) void load();
  }}>
    <summary>Жалоба на отзыв в Wildberries</summary>
    {reasons ? <div className="review-complaint-form">
      <label>Причина жалобы
        <select value={draft.reason} disabled={Boolean(busy)} onChange={event=>change('reason',event.target.value)}>
          <option value="">Выберите причину</option>
          {Object.entries(reasons).map(([id,label])=><option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      <label>Подтверждённые обстоятельства
        <textarea rows={2} maxLength={1500} value={draft.evidence} disabled={Boolean(busy)}
          placeholder="Например, что подтверждает применяемость детали по каталогу"
          onChange={event=>change('evidence',event.target.value)}/>
      </label>
      <button type="button" className="subtle" disabled={!draft.reason||!assistantEnabled||Boolean(busy)}
        onClick={()=>void run('Ollama проверяет основание…',async()=>{
          const result=await api(path+'/suggest','POST',{reason:draft.reason,evidence:draft.evidence},35000);
          if(result.text) setDraft(current=>({...current,text:result.text}));
          setNotice(result.reasoning||(result.text?'Проверьте факты и отредактируйте черновик перед подачей.':''));
        })}>Предложить текст с Ollama</button>
      <label>Описание для модератора
        <textarea rows={4} maxLength={1000} value={draft.text} disabled={Boolean(busy)}
          onChange={event=>change('text',event.target.value)}/>
        <small>{draft.text.trim().length} / 1000 · минимум 50 символов</small>
      </label>
      <div className="review-complaint-actions">
        <button type="button" disabled={!draft.reason||!valid||Boolean(busy)}
          onClick={()=>void run('Сохраняем…',async()=>{
            setDraft(await api(path,'PUT',draft));
            setNotice('Черновик сохранён.');
          })}>Сохранить черновик</button>
        <button type="button" disabled={!valid||Boolean(busy)} onClick={()=>void run('Копируем…',async()=>{
          await navigator.clipboard.writeText(draft.text.trim());
          setNotice('Текст скопирован.');
        })}>Скопировать текст</button>
        <a href="https://seller.wildberries.ru/" target="_blank" rel="noopener noreferrer">Открыть кабинет WB</a>
      </div>
      <small>В кабинете WB откройте нужный отзыв и выберите «Пожаловаться на отзыв». Там же можно приложить изображение и отправить жалобу.</small>
    </div> : !busy && <button type="button" onClick={()=>void load()}>Загрузить форму</button>}
    {error&&<p className="save-error" role="alert">{error}</p>}
    {(busy||notice)&&<p className="muted" role="status">{busy||notice}</p>}
  </details>;
}
