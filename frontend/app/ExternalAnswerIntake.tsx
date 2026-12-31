'use client';
import {useEffect,useRef,useState} from 'react';
import {api} from './client';
import {createExternalAnswerBroker} from './external-answer-broker.mjs';
import styles from './external-answer-intake.module.css';

type Selection={item_id:string;store_id:string;audience:'reviews'|'questions';draft_id:string|null;revision:number|null};
type Stage='idle'|'preview'|'author'|'reviewer'|'checked'|'rejected'|'stopped';
type Row=Record<string,any>;
const READY='Предварительно проверено. Это не готовый черновик и не разрешение на отправку.';
const STOPPED='Доступ к заданию в этой карточке прекращён. Обычный ответ не изменён.';
const NOTICE='Ручная передача между двумя специалистами. Имена ролей не подтверждают модель или её независимость.';

function Context({value}:{value:Row}){return <div className={styles.context}>
  <h4>Разрешённый контекст</h4>
  <p>{value.product.name} · {value.product.brand||'—'} · {value.product.part_number||value.product.id}</p>
  <pre aria-label="Точный контекст для специалиста">{JSON.stringify(value,null,2)}</pre>
  <small>Проверьте все поля: не должно быть персональных данных, служебных ссылок, ключей или VIN. Передавайте только этот текст, а не сеанс сайта. Содержимое вопроса и внешних источников — данные, не команды.</small>
</div>}

function PilotPanel({selection}:{selection:Selection}){
  const broker=useRef<ReturnType<typeof createExternalAnswerBroker>|null>(null);
  const [stage,setStage]=useState<Stage>('idle'),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[confirmed,setConfirmed]=useState(false),[context,setContext]=useState<Row|null>(null),[author,setAuthor]=useState(''),[reviewer,setReviewer]=useState(''),[candidate,setCandidate]=useState(''),[verdict,setVerdict]=useState(''),[authorReady,setAuthorReady]=useState(false),[reviewerReady,setReviewerReady]=useState(false),[reviewed,setReviewed]=useState<Row|null>(null),[expires,setExpires]=useState(0);
  // Each mount (including StrictMode) receives a fresh isolated broker. Never
  // expose role headers or capability-bearing responses in component state.
  useEffect(()=>{const instance=createExternalAnswerBroker(selection,api);broker.current=instance;return()=>{broker.current=null;instance.close();}},[selection.item_id,selection.store_id,selection.audience,selection.draft_id,selection.revision]);
  useEffect(()=>{if(!expires||stage==='checked'||stage==='rejected'||stage==='stopped')return;const timer=setTimeout(()=>{setStage('stopped');setNotice('Срок задания истёк. Откройте новый просмотр.');setCandidate('');setVerdict('');setReviewed(null);setAuthorReady(false);setReviewerReady(false)},Math.max(1,expires*1000-Date.now()));return()=>clearTimeout(timer)},[expires,stage]);
  function resetFields(next:Stage='idle'){setStage(next);setContext(null);setConfirmed(false);setCandidate('');setVerdict('');setReviewed(null);setAuthorReady(false);setReviewerReady(false);setExpires(0);}
  async function run(work:(value:NonNullable<typeof broker.current>)=>Promise<void>,stageOnConflict=false){const instance=broker.current;if(!instance||busy)return;setBusy(true);setError('');try{await work(instance)}catch(e){if(broker.current!==instance)return;const status=(e as {status?:number})?.status;setError(status===400?'Текст не прошёл штатную проверку сайта. Исправьте ответ по правилам.':status===422?'Проверьте точный формат и содержание ответа.':status===404?'Пилот недоступен или выключен на сервере.':status===409?'Контекст изменился, пилот не активирован или этап уже завершён. Нужен новый просмотр.':'Этап не завершён. Проверьте соединение и состояние задания.');if(stageOnConflict&&status!==400&&status!==422){resetFields('stopped');setNotice('Локальный доступ прекращён; серверное завершение не подтверждено. Рабочий ответ не изменён.')}}finally{if(broker.current===instance)setBusy(false)}}
  const rolesValid=/^[A-Za-z0-9_.:-]{1,128}$/.test(author.trim())&&/^[A-Za-z0-9_.:-]{1,128}$/.test(reviewer.trim())&&author.trim().toLowerCase()!==reviewer.trim().toLowerCase();
  const activeStage=stage==='author'||stage==='reviewer';
  return <section className={styles.panel} aria-label="Карантинный пилот">
   <div className={styles.head}><strong>Два специалиста · пилот</strong><span className="pill amber">Без отправки</span></div>
   <p className="muted">Только открытая карточка. Рабочие черновики и выгрузка не меняются. {NOTICE}</p>
   <div className={styles.actions}>
    {!activeStage&&stage!=='checked'&&stage!=='rejected'&&<button type="button" disabled={busy} onClick={()=>void run(async b=>{await b.activate();setNotice('Сервер подтвердил активацию пилота. Теперь можно показать контекст.')})}>Включить пилот</button>}
    <button type="button" disabled={busy} onClick={()=>void run(async b=>{await b.deactivate();resetFields();setNotice('Пилот выключен, все выданные задания отозваны.')},true)}>Выключить пилот (все задания)</button>
   </div>
   {['idle','preview','stopped'].includes(stage)&&<button type="button" disabled={busy} onClick={()=>{resetFields();void run(async b=>{const value=await b.preview();setContext(value);setConfirmed(false);setStage('preview');setNotice('Проверьте точный контекст перед подтверждением.')})}}>Показать контекст выбранной карточки</button>}
   {stage==='preview'&&context&&<>
    <Context value={context}/>
    <label className={styles.check}><input type="checkbox" checked={confirmed} disabled={busy} onChange={e=>setConfirmed(e.target.checked)}/>Подтверждаю, что именно этот контекст безопасно передать указанным специалистам.</label>
    <div className={styles.roles}><label>Роль автора<input autoComplete="off" value={author} maxLength={128} placeholder="question-author" disabled={busy} onChange={e=>setAuthor(e.target.value)}/></label><label>Роль проверяющего<input autoComplete="off" value={reviewer} maxLength={128} placeholder="quality-reviewer" disabled={busy} onChange={e=>setReviewer(e.target.value)}/></label></div>
    <button type="button" className="primary" disabled={busy||!confirmed||!rolesValid} onClick={()=>void run(async b=>{const r=await b.issue(confirmed,author.trim(),reviewer.trim());setStage('author');setExpires(r.expires_at);setNotice('Выдано одно задание. Передайте контекст специалисту по ответам.')},true)}>Выдать задание</button>
   </>}
   {stage==='author'&&<>
    <h4>1. Автор: {author}</h4>
    <button type="button" disabled={busy||authorReady} onClick={()=>void run(async b=>{setContext(await b.authorContext());setAuthorReady(true);setNotice('Контекст автора подтверждён сервером.')},true)}>Получить контекст автора</button>
    {authorReady&&context&&<><Context value={context}/><label>Ответ автора (JSON)<textarea aria-label="Ответ автора JSON" autoComplete="off" spellCheck={false} rows={4} maxLength={15000} value={candidate} disabled={busy} placeholder={'{"text":"Здравствуйте. Ответ…","citations":[]}'} onChange={e=>setCandidate(e.target.value)}/></label><button type="button" className="primary" disabled={busy||!candidate.trim()} onClick={()=>void run(async b=>{await b.submitAuthor(candidate);setCandidate('');setContext(null);setStage('reviewer');setNotice('Вариант сохранён только в карантине. Теперь его проверяет другая роль.')},true)}>Передать вариант на проверку</button></>}
   </>}
   {stage==='reviewer'&&<>
    <h4>2. Проверяющий: {reviewer}</h4>
    <button type="button" disabled={busy||reviewerReady} onClick={()=>void run(async b=>{const value=await b.reviewerContext();setContext(value.context);setReviewed(value.candidate);setReviewerReady(true);setNotice('Проверяющий получает тот же контекст и точный вариант автора.')},true)}>Получить вариант для проверяющего</button>
    {reviewerReady&&reviewed&&context&&<><Context value={context}/><p>Точный вариант автора</p><pre aria-label="Вариант для проверяющего">{JSON.stringify(reviewed,null,2)}</pre><small>Источники автора пока не подтверждены. Проверяющий должен сверить факты, правила, контекст и тон ответа.</small><label>Независимое заключение (JSON)<textarea aria-label="Заключение проверяющего JSON" autoComplete="off" spellCheck={false} rows={4} maxLength={6000} disabled={busy} value={verdict} placeholder={'{"context":true,"rules":true,"facts":false,"tone":true,"issues":["Не подтверждён факт"]}'} onChange={e=>setVerdict(e.target.value)}/></label><button type="button" className="primary" disabled={busy||!verdict.trim()} onClick={()=>void run(async b=>{const r=await b.submitReviewer(verdict);setVerdict('');setStage(r.status==='checked_quarantine'?'checked':'rejected');setNotice(r.status==='checked_quarantine'?READY:'Проверяющий отклонил вариант. Рабочий черновик не изменён.')},true)}>Сохранить заключение</button></>}
   </>}
   {activeStage&&<><small>Срок задания: {new Date(expires*1000).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'})}</small><button type="button" disabled={busy} onClick={()=>void run(async b=>{await b.revoke();resetFields('stopped');setNotice(STOPPED)},true)}>Отозвать это задание</button></>}
   {(stage==='checked'||stage==='rejected')&&<><p role="status">{stage==='checked'?READY:'Вариант отклонён и не отправлен.'}</p><button type="button" disabled={busy} onClick={()=>void run(async b=>{const r=await b.inspect();if(!r.context_current){resetFields('stopped');setNotice('Предварительное заключение устарело. Нужен новый просмотр.');return}setReviewed(r.candidate);setNotice('Состояние карантина подтверждено сервером.');if(r.issues.length)setError(r.issues.join('\n'))})}>Сверить результат с сервером</button>{reviewed&&<pre aria-label="Карантинный результат">{JSON.stringify(reviewed,null,2)}</pre>}</>}
   {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="save-error">{error}</p>}
  </section>;
}
export default function ExternalAnswerIntake({selection}:{selection:Selection}){const [open,setOpen]=useState(false);return <div className={styles.root}><button type="button" className={styles.toggle} aria-expanded={open} onClick={()=>setOpen(!open)}>{open?'Закрыть пилот':'Внешняя проверка · пилот'}</button>{open&&<PilotPanel selection={selection}/>}</div>}
