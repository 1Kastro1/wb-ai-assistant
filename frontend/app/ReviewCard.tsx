'use client';
import {useEffect,useState,useRef} from 'react';
import ProductThumbnail from './ProductThumbnail';
import DraftEditor from './DraftEditor';
import RuleDetails from './RuleDetails';
import SkillTrace from './SkillTrace';
import CustomerReview,{hasCustomerText} from './CustomerReview';
import ReviewComplaint from './ReviewComplaint';
type Row=Record<string,any>;

export function OwnerRuleStatus({quality}:{quality:Row}){
 const rules=quality.owner_rules;
 if(!rules?.matched)return null;
 const technical=rules.technical_error||rules.status==='error';
 const blocked=rules.status==='blocked'||rules.retryable===false;
 const pending=!rules.passed&&!technical&&!blocked&&(rules.status==='pending'||rules.checked===false);
 const label=rules.passed&&rules.verification_method==='learned_scoped_exact_context'?'Использована сохранённая полная проверка шаблона':rules.continuation?('Проверено этапов: '+rules.verified_groups+' из '+rules.semantic_groups):rules.passed?'Правила магазина выполнены':blocked?'Нужна настройка проверки':technical?'Проверка продолжится в фоне':pending?'Ожидает проверки правил':'Найдены замечания по правилам';
 const defects=rules.violations||(technical||pending||blocked?[]:rules.issues||[]);
 return <div className={rules.passed?'muted':'orange'} role="status"><p>{label} · Правил: {rules.matched}</p>{blocked?<p>Ответ сохранён. Проверка остановлена из-за ошибки настройки или ограничений сервиса. Это не означает нарушение правил в тексте.</p>:technical?<p>Текст сохранён. Проверка правил продолжится автоматически; публикация начнётся после успешной проверки.</p>:pending?<p>Проверка всех этапов ещё не завершена. Пройденные этапы и текст ответа сохранены.</p>:null}{!rules.passed&&defects.length>0&&<div><b>Замечания к тексту</b><ul>{defects.map((issue:string,i:number)=><li key={i}>{issue}</li>)}</ul></div>}</div>;
}

export function GenerationProgress({phase='running'}:{phase?:string}={}){
  const [seconds,setSeconds]=useState(0);
  useEffect(()=>{const start=Date.now();const timer=setInterval(()=>setSeconds(Math.floor((Date.now()-start)/1000)),1000);return()=>clearInterval(timer)},[]);
  const queued=phase==='queued';
  return <div className="generation-progress" role="status" aria-live="polite"><div className="generation-spinner" aria-hidden="true">✦</div><div className="generation-copy"><b>{queued?'Ожидаем очередь':'Готовим и проверяем ответ'}<span aria-hidden="true"> · {seconds} сек.</span></b><p>{seconds<45?'Можно дождаться результата здесь.':'Подготовка и проверка правил продолжаются на сервере. Можно перейти в другой раздел — задание и предыдущий текст сохраняются.'}</p><ol className="generation-steps" aria-label="Этапы подготовки ответа"><li data-state={queued?'active':'done'} aria-current={queued?'step':undefined}>Очередь<span className="sr-only">{queued?' — текущий этап':' — пройдена'}</span></li><li data-state={queued?'pending':'active'} aria-current={!queued?'step':undefined}>Подготовка и проверка<span className="sr-only">{queued?' — ожидает':' — текущий этап'}</span></li><li data-state="pending">Готовый черновик<span className="sr-only"> — ожидает завершения</span></li></ol></div></div>;
}

export default function ReviewCard({review:r,checked,toggle,busy,assistantEnabled,canManage,generating,generationError,generate,save,feedback,onPending,onRegister,storageKey='',generationPhase='running',operationError='',publish,recheck,ruleCheckJob,automatic=false,detail=false}:{detail?:boolean;review:Row;checked:boolean;toggle:()=>void;busy:boolean;assistantEnabled:boolean;canManage:boolean;generating:boolean;generationError:string;generate:(instruction?:string)=>void;save:(text:string,revision:number)=>Promise<Row>;onPending?:(value:boolean)=>void;onRegister?:(id:string,flush:(()=>Promise<any>)|null)=>void|(()=>void);storageKey?:string;generationPhase?:string;operationError?:string;feedback:(rating:string,reasons:string[])=>void;publish?:()=>Promise<void>;recheck?:()=>Promise<void>;ruleCheckJob?:Row;automatic?:boolean}){
  const [dirty,setDirty]=useState(false),[expanded,setExpanded]=useState(false),[opened,setOpened]=useState(false),[feedbackOpen,setFeedbackOpen]=useState(false),[feedbackReason,setFeedbackReason]=useState('');
  const flusher=useRef<(()=>Promise<any>)|null>(null);
  function register(id:string,flush:(()=>Promise<any>)|null){flusher.current=flush;return onRegister?.(id,flush)}
  async function preparePublication(){try{await flusher.current?.();await publish?.()}catch{/* DraftEditor or the parent shows the saving/publication error. */}}
  const q=r.draft?.quality||{},hasText=hasCustomerText(r),editorial=r.draft?.editorial_gate;
  const editorialWaiting=Boolean(editorial&&editorial.state!=='verified');
  const remotePending=r.marketplace==='ozon'&&r.status==='answer_pending';
  const answerSource=r.marketplace==='ozon'?'Ozon':r.marketplace==='yandex'?'Яндекс Маркета':'Wildberries';
  const remoteUnknown=r.marketplace==='ozon'&&(r.status==='answer_unknown'||(r.is_answered&&!String(r.existing_answer||'').trim()));
  const automaticVerified=Boolean((q.automatic_repair||q.automatic_audit)&&q.passed&&q.owner_rules?.checked&&q.owner_rules?.passed&&!q.owner_rules?.technical_error&&!q.owner_rules?.issues?.length);
  const needsCheck=editorialWaiting||(!automaticVerified&&r.rating<=3)||r.manual||r.risk!=='NORMAL'||!q.passed||(String(r.draft?.model||'').startsWith('safety-fallback')&&!q.repair_audit?.rules_rechecked_at);
  const technical=Boolean(q.owner_rules?.technical_error||q.owner_rules?.status==='error')&&!q.owner_rules?.passed;
  const checking=Boolean(ruleCheckJob&&['queued','running'].includes(ruleCheckJob.status));
  const checkWaiting=checking&&Number(ruleCheckJob?.result?.retry_at||0)*1000>Date.now();
  const checkLabel=ruleCheckJob?.status==='running'?'Проверяем правила…':checkWaiting?'Повторить сейчас':'Проверка в очереди';
  const personal=r.rating<=3||r.manual||r.risk!=='NORMAL';
  const status=r.is_answered?(remotePending?'На модерации Ozon':remoteUnknown?'Статус ответа уточняется':'Отправлено'):generating?'Готовится':checking&&!checkWaiting?checkLabel:generationError?'Нужно повторить':r.status==='answer_rejected'?'Ответ отклонён Ozon':!r.draft?'Нужен ответ':editorialWaiting?editorial.label:technical&&!personal?'Проверка продолжится в фоне':needsCheck?'Нужна проверка':'Готов к отправке';
  const reason=r.is_answered?(remotePending?'Ozon ещё не подтвердил публикацию ответа':remoteUnknown?'Нужно получить комментарий продавца из Ozon; повторная отправка не запускается':'Ответ уже опубликован'):generating?'Текущий текст сохраняется до завершения':generationError||(editorialWaiting?editorial.detail:'')||(!r.draft?(automatic?'Ожидает автоматической подготовки':'Подготовьте черновик'):r.manual?'Опасный симптом: нужна личная проверка':q.issues?.join('; ')||(automatic?'Перед отправкой сервер проверяет действующие правила':'Перед отправкой проверьте текст'));
  const blocked=busy||generating||!canManage||!assistantEnabled||dirty;
  const retryLabel=/ещё готовится|ожидание|задание сохранено/.test(generationError)?'Продолжить ожидание':'Повторить попытку';
  const manualActions=<div className="draft-actions primary-actions"><button className={r.draft?'new-variant':'primary'} disabled={blocked} aria-busy={generating} title={dirty?'Сначала сохраните изменения':!assistantEnabled?'Ассистент выключен':!canManage?'Нет прав на подготовку ответов':''} onClick={()=>generate()}>{generating?'Готовим…':generationError?retryLabel:r.draft?'Новый вариант':'Подготовить ответ'}</button>{r.draft&&(technical||checking)&&recheck&&<button disabled={blocked||(checking&&!checkWaiting)} aria-busy={checking&&!checkWaiting} onClick={()=>void recheck()}>{checking?checkLabel:"Перепроверить правила"}</button>}{r.draft&&publish&&<button className="primary" disabled={busy||generating||!canManage||editorialWaiting} onClick={()=>void preparePublication()}>Подготовить публикацию</button>}{r.draft&&<div className="feedback-actions"><button className="subtle" disabled={busy||!canManage} onClick={()=>feedback('positive',[])}>👍 Хороший ответ</button><button className="subtle" disabled={busy||!canManage} onClick={()=>setFeedbackOpen(true)}>👎 Нужно исправить</button></div>}</div>;
 const ProductLabel=detail?'div':'label';
 return <article className={'card review compact-review '+(r.rating<=3?'negative':'positive')}>
    <div className="review-head"><ProductLabel className="check">{!detail&&<input type="checkbox" aria-label={'Выбрать отзыв о товаре '+r.product.name} checked={checked} disabled={!canManage||r.is_answered} onChange={toggle}/>}<span className="review-product"><ProductThumbnail product={r.product}/><span className="review-product-copy"><b>{r.product.name}</b><span className="review-meta"><span>{r.product.brand} · {r.marketplace==='ozon'?'Ozon':r.marketplace==='yandex'?'Яндекс Маркет':'Wildberries'} {r.product_id}</span><span>{new Date(r.created_at).toLocaleDateString('ru-RU')}</span>{!hasText&&<span>Оценка без текста</span>}</span></span></span></ProductLabel><div className="review-head-state"><span className="stars" aria-label={r.rating+' из 5'}>{'★'.repeat(r.rating)}<span>{'★'.repeat(5-r.rating)}</span></span><span role="status" title={reason} className={'pill '+(generating?'working':generationError||needsCheck?'amber':'green')}>{status}</span></div></div>
    <div className={detail?"review-open-detail":undefined}>
    <details className="review-expand" open={detail||expanded||generating||checking} onToggle={e=>{if(e.currentTarget.open)setOpened(true);if(!generating)setExpanded(e.currentTarget.open)}}><summary><span className="review-preview">{hasText?r.text:r.is_answered?status:'Покупатель поставил оценку без текста'}</span><span className="review-open-label">{expanded||generating?'Свернуть':'Открыть ответ'}</span></summary>
    {(detail||opened||expanded||generating||checking||Boolean(generationError))&&<div className={'review-content '+(hasText?'has-text':'rating-only')}>
      {hasText&&<CustomerReview review={r}/>}
      {r.is_answered?<div>{(remotePending||remoteUnknown)&&<p className="muted" role="status">{reason}</p>}{String(r.existing_answer||'').trim()?<blockquote className="published-reply">{r.existing_answer}</blockquote>:<p className="generation-notice" role="status">Текст ответа пока не загружен из {answerSource}. Сохранённый черновик остаётся в приложении. Повторная отправка не запускается.</p>}</div>:<div className="draft">
        {r.draft?<DraftEditor compact={detail} draft={r.draft} disabled={generating||!canManage} storageKey={storageKey||'draft-edit:'+r.draft.id} onSave={save} onDirty={value=>{setDirty(value);onPending?.(value)}} onRegister={register}/>:<p className="muted review-preparation-notice">{automatic?'Ответ будет подготовлен в фоновом режиме по расписанию магазина.':'Подготовьте ответ на этот отзыв.'}</p>}
        {checking&&<div className="generation-notice" role="status" aria-live="polite"><b>{checkLabel}</b><p>{checkWaiting?"Сервис не успел завершить проверку. Повтор запланирован на "+new Date(Number(ruleCheckJob?.result?.retry_at)*1000).toLocaleTimeString("ru-RU")+". Можно повторить сейчас.":ruleCheckJob?.status==="running"?"Проверяем сохранённый ответ по этапам. Время зависит от объёма правил и характеристик товара. Пройденные этапы сохраняются.":"Задание принято и ожидает свободного обработчика."} Текст ответа сохранён.</p></div>}
        {r.draft?.editorial_gate&&<div className={r.draft.editorial_gate.state==='verified'?'muted':'orange'} role="status"><b>{r.draft.editorial_gate.label}</b><p>{r.draft.editorial_gate.detail}</p></div>}
        <OwnerRuleStatus quality={q}/>{r.draft&&<RuleDetails draftId={r.draft.id} revision={r.draft.revision}/>}
        {operationError&&<div className="save-error" role="alert">{operationError}</div>}
        {generationError&&<div className="generation-notice" role="status"><b>{generationError}</b>{r.draft&&<small>Предыдущий ответ сохранён. Вы можете продолжить работу с ним.</small>}</div>}
        
        {automatic?<details className="review-manual-actions"><summary>Ручные действия с ответом</summary>{manualActions}</details>:manualActions}
        {!assistantEnabled&&<small>Ассистент выключен владельцем.</small>}
        {generating&&<GenerationProgress phase={generationPhase}/>}
        {feedbackOpen&&<div className="inline-editor"><input autoFocus value={feedbackReason} onChange={e=>setFeedbackReason(e.target.value)} placeholder="Что исправить в ответе?"/><button disabled={busy||!feedbackReason.trim()} onClick={()=>{feedback('negative',[feedbackReason.trim()]);setFeedbackReason('');setFeedbackOpen(false)}}>Сохранить замечание</button><button onClick={()=>setFeedbackOpen(false)}>Отмена</button></div>}
        {r.draft&&<details className="reply-details"><summary>Проверка и история ответа</summary><SkillTrace trace={q.skill_engine} supervisor={q.reply_supervisor} quality={q}/><p className="muted">{reason}</p>{q.issues?.length>0&&<p className="orange">{q.issues.join('; ')}</p>}<p className="muted">Оценка текста: {q.score??'—'}/100 · Подготовил: {r.draft.created_by_name||'Автоматизация'} · Последняя правка: {r.draft.updated_by_name||'Автоматизация'}</p>{q.analysis_summary&&<p>{q.analysis_summary}</p>}{q.selection_note&&<p>{q.selection_note}</p>}{q.sources?.length>0&&<details><summary>Источники ({q.sources.length})</summary>{q.sources.map((source:Row,i:number)=><p key={i}>{source.text}<small>Источник: {source.source}</small></p>)}</details>}{r.draft.edits?.length>0&&<details><summary>История правок ({r.draft.edits.length})</summary>{r.draft.edits.map((edit:Row,i:number)=><div key={i}><p className="muted">{edit.by_name||'Автоматизация'} · {edit.at?new Date(edit.at).toLocaleString('ru-RU'):''}</p>{edit.old&&<p><b>До:</b> {edit.old}</p>}{edit.new&&<p><b>После:</b> {edit.new}</p>}</div>)}</details>}{q.timing&&<p className="muted">Подготовка: {q.timing.total_seconds} сек. · {q.timing.route==='model'?'Модель':q.timing.route==='fallback'?'Резервный ответ':'Правила товара'}</p>}{q.owner_feedback&&<p>Ваша оценка: {q.owner_feedback.rating==='positive'?'ответ подходит':'нужно улучшить'}.</p>}</details>}
      </div>}
    </div>}
    {(detail||opened)&&canManage&&r.marketplace==='wb'&&r.rating>=1&&r.rating<=3&&hasText&&
      <ReviewComplaint reviewId={r.id} assistantEnabled={assistantEnabled}/>}
    </details>
    </div>
  </article>;
}


