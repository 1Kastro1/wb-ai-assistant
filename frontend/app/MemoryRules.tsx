'use client';
import {useState,useRef,useMemo,useEffect} from 'react';
import {api} from './client';
import SimilarityAudit from './SimilarityAudit';
import {ruleTitle} from './presentation.mjs';
import {duplicateRule} from './rule-duplicates.mjs';
import {matchesKind,filterRules,rulePage,locateRulePage} from './rule-pages.mjs';

type Row=Record<string,any>;
type RuleKind='REVIEW_RULE'|'QUESTION_RULE';
const scopes:Record<string,string>={global:'Все товары',brand:'Бренд',product:'Товар',category:'Категория'};
const kindLabels:Record<string,string>={REVIEW_RULE:'Для отзывов',QUESTION_RULE:'Для вопросов',GLOBAL_RULE:'Отзывы и вопросы (старое правило)'};

export default function MemoryRules({items,products,owner,onRefresh,onPropose,onDelete,initialKind='REVIEW_RULE',initialSearch='',initialText='',onConsumeInitial}:{items:Row[];products:Row[];owner:boolean;onRefresh:()=>Promise<void>;onPropose:(text:string,scope:string,kind:RuleKind)=>Promise<void>;onDelete:(id:string)=>void;initialKind?:RuleKind;initialSearch?:string;initialText?:string;onConsumeInitial?:()=>void}){
 const [audience,setAudience]=useState<RuleKind>(initialKind);
 const [ruleState,setRuleState]=useState(initialSearch?'all':'active'),[filter,setFilter]=useState('all'),[search,setSearch]=useState(initialSearch),[rule,setRule]=useState(initialText),[scopeKind,setScopeKind]=useState('global'),[target,setTarget]=useState('');
 const [example,setExample]=useState(''),[rating,setRating]=useState(3),[product,setProduct]=useState(''),[result,setResult]=useState<Row|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const initialConsumed=useRef(false);
 useEffect(()=>{if(initialText&&!initialConsumed.current){initialConsumed.current=true;onConsumeInitial?.()}},[initialText,onConsumeInitial]);
 const questions=audience==='QUESTION_RULE';
 const duplicate=useMemo(()=>duplicateRule(items,rule,audience,scopeKind==='global'?'global':scopeKind+':'+target.trim()),[items,rule,audience,scopeKind,target]);
 const [success,setSuccess]=useState('');
 const operation=useRef(''),submitting=useRef(false);
 const [page,setPage]=useState(0);
 const sectionItems=useMemo(()=>items.filter(m=>!m.duplicate_of&&matchesKind(m,audience)),[items,audience]);
 const visible=useMemo(()=>filterRules(items,audience,ruleState,filter,search),[items,audience,ruleState,filter,search]);
 const window=rulePage(visible,page);
 useEffect(()=>{if(page!==window.page)setPage(window.page)},[page,window.page]);
 const counts=useMemo(()=>Object.fromEntries((['REVIEW_RULE','QUESTION_RULE'] as RuleKind[]).map(kind=>[kind,items.filter(m=>!m.duplicate_of&&matchesKind(m,kind)&&m.enabled).length])),[items]);
 async function run(fn:()=>Promise<void>){setBusy(true);setError('');try{await fn()}catch(e){setError(e instanceof Error?e.message:'Не удалось выполнить действие')}finally{setBusy(false)}}
 function changeAudience(value:RuleKind){setPage(0);operation.current='';setSuccess('');setAudience(value);setRule('');setScopeKind('global');setTarget('');setExample('');setProduct('');setResult(null);setError('')}
 async function createRule(){
  if(submitting.current||duplicate)return;
  submitting.current=true;setSuccess('');
  try{await run(async()=>{
   const scope=scopeKind==='global'?'global':scopeKind+':'+target.trim();
   if(owner){
    if(!operation.current)operation.current=crypto.randomUUID();
    await api('/memory','POST',{text:rule.trim(),scope,kind:audience,operation_id:operation.current});
    operation.current='';setRule('');setResult(null);setSearch('');setFilter('all');setPage(0);
    setSuccess('Правило создано и включено для '+(questions?'вопросов':'отзывов')+' на всех маркетплейсах.');
    try{await onRefresh()}catch{setError('Правило сохранено. Обновите список, чтобы увидеть его.');}
   }else{await onPropose(rule.trim(),scope,audience);setRule('');setResult(null);setSuccess('Правило отправлено владельцу на подтверждение.');}
  })}finally{submitting.current=false}
 }
 return <section className="rules-workspace">
  <div className="section-title"><div><p className="eyebrow">ПРАВИЛА ВАШЕГО МАГАЗИНА</p><h1>Правила ответов</h1><p className="muted">Создавайте правила отдельно для отзывов и вопросов. Каждый раздел действует на Wildberries, Ozon и Яндекс Маркете. Область товара, бренда или категории выбирается независимо от типа ответа.</p></div><span className="pill">{sectionItems.filter(m=>m.enabled).length} действуют</span></div>
  <div className="segmented rule-kind-tabs" role="tablist" aria-label="Тип правил">
   {(['REVIEW_RULE','QUESTION_RULE'] as RuleKind[]).map(value=><button key={value} id={'rules-'+value} role="tab" aria-selected={audience===value} aria-pressed={audience===value} aria-controls="rule-kind-panel" disabled={busy} onClick={()=>changeAudience(value)}>{kindLabels[value]} <span className="pill">{counts[value]}</span></button>)}
  </div>
  {owner&&<SimilarityAudit kind="rules"/>}
  {error&&<div className="error" role="alert">{error}</div>}
  {success&&<p className="pill green" style={{whiteSpace:'normal'}} role="status">{success}</p>}
  <div id="rule-kind-panel" role="tabpanel" aria-labelledby={'rules-'+audience} className="rules-layout" style={{marginTop:20}}>
   <div>
    <div className="toolbar"><select aria-label="Состояние правил" value={ruleState} onChange={e=>{setRuleState(e.target.value);setPage(0)}}><option value="active">Действующие</option><option value="archived">Отключённые</option><option value="all">Все, включая историю</option></select><input aria-label="Поиск правила" type="search" placeholder="Слово или текст правила" value={search} onChange={e=>{setSearch(e.target.value);setPage(0)}}/></div>
    <div className="segmented" role="group" aria-label="Область правил">{[['all','Все'],['global','Общие'],['brand','Бренды'],['product','Товары'],['category','Категории']].map(([id,label])=><button key={id} aria-pressed={filter===id} onClick={()=>{setFilter(id);setPage(0)}}>{label}</button>)}</div>
    {visible.length>0&&<div className="button-row" role="navigation" aria-label="Страницы правил" style={{marginTop:12}}><button type="button" disabled={busy||window.page===0} onClick={()=>setPage(window.page-1)}>Предыдущая</button><small role="status">Показано {window.start}–{window.end} из {window.total}</small><button type="button" disabled={busy||window.page+1>=window.pages} onClick={()=>setPage(window.page+1)}>Следующая</button></div>}
    <div style={{marginTop:16}}>{window.items.map((m:Row)=><article key={m.id} className={'card rule-card '+(!m.enabled?'disabled':'')}>
     <div className="card-heading"><span className="pill">{scopes[(m.scope||'global').split(':')[0]]||m.scope}{m.scope?.includes(':')?' · '+m.scope.split(':').slice(1).join(':'):''}</span><label className="rule-switch"><input type="checkbox" role="switch" aria-label={'Включить правило '+m.text.slice(0,60)} checked={Boolean(m.enabled)} disabled={busy||!owner} onChange={e=>{const enabled=e.target.checked;void run(async()=>{await api('/memory/'+encodeURIComponent(m.id)+'/enabled','PATCH',{enabled});await onRefresh()})}}/>{m.enabled?'Включено':'Отключено'}</label></div>
     <h3 className="rule-title">{ruleTitle(m.text)}</h3><details className="rule-full-text"><summary>Текст и настройки правила</summary><p className="rule-short">{m.text}</p><label>Применять правило<select aria-label={'Тип правила: '+m.text.slice(0,60)} value={['REVIEW_RULE','QUESTION_RULE'].includes(m.kind)?m.kind:'GLOBAL_RULE'} disabled={busy||!owner} onChange={e=>{const kind=e.target.value;void run(async()=>{await api('/memory/'+encodeURIComponent(m.id)+'/kind','PATCH',{kind});setResult(null);await onRefresh()})}}>{!['REVIEW_RULE','QUESTION_RULE'].includes(m.kind)&&<option value="GLOBAL_RULE" disabled>{kindLabels.GLOBAL_RULE}</option>}<option value="REVIEW_RULE">Только для отзывов</option><option value="QUESTION_RULE">Только для вопросов</option></select></label>
     <p className="rule-meta">{m.created_by_name?'Добавил: '+m.created_by_name:'Автор старого правила не записан'}{m.created_at?' · '+new Date(m.created_at).toLocaleDateString('ru-RU'):''}{m.updated_by_name?' · Изменил: '+m.updated_by_name:''}</p></details>
     <div className="button-row"><button disabled={busy} onClick={()=>{setRule(m.text);setScopeKind((m.scope||'global').split(':')[0]);setTarget((m.scope||'').split(':').slice(1).join(':'));setResult(null);document.getElementById('rule-example')?.focus()}}>Проверить на примере</button>{owner&&<button disabled={busy} onClick={()=>onDelete(m.id)}>Удалить</button>}</div>
    </article>)}</div>
    {!visible.length&&<div className="empty"><h3>{sectionItems.length?'Совпадений нет':questions?'Правил для вопросов пока нет':'Правил для отзывов пока нет'}</h3><p>Измените поиск или предложите новое правило в этом разделе.</p></div>}
   </div>
   <aside className="card rule-preview">
    <h3>Новое правило {questions?'для вопросов':'для отзывов'}</h3><p className="muted">Будет применяться только к {questions?'вопросам':'отзывам'} на всех маркетплейсах.</p>
    <label>Что учитывать в ответах<textarea disabled={busy} value={rule} maxLength={2000} onChange={e=>{operation.current='';setRule(e.target.value);setResult(null)}} placeholder={questions?'Например: проверяй нужную деталь по тексту вопроса.':'Например: добавляй подпись в конце ответа на отзыв.'}/></label>
    <div className="rule-scope"><label>Область<select disabled={busy} value={scopeKind} onChange={e=>{operation.current='';setScopeKind(e.target.value);setTarget('');setResult(null)}}>{Object.entries(scopes).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>{scopeKind!=='global'&&<label>{scopes[scopeKind]}<input disabled={busy} value={target} onChange={e=>{operation.current='';setTarget(e.target.value)}} placeholder={scopeKind==='product'?'Артикул товара':'Название'}/></label>}</div>
    {duplicate&&<p role="status" className="orange">Такое правило уже есть в этом разделе и области. {duplicate.enabled?'Оно включено.':'Оно отключено: включите существующее правило вместо создания копии.'}<br/><button type="button" onClick={()=>{const text=duplicate.text,state=duplicate.enabled?'active':'archived';setSearch(text);setFilter('all');setRuleState(state);setPage(locateRulePage(filterRules(items,audience,state,'all',text),duplicate.id))}}>Показать существующее правило</button></p>}
    <button className="primary full" disabled={busy||Boolean(duplicate)||rule.trim().length<2||scopeKind!=='global'&&!target.trim()} onClick={()=>void createRule()}>{busy?'Сохраняем…':owner?'Создать правило':'Предложить сохранение'}</button>
    <small>{owner?'После создания правило сразу действует в выбранном разделе.':'Владелец проверит и подтвердит предложенное правило.'} Одинаковые правила в одном разделе и области повторно не сохраняются.</small>
    <hr/><h3>Проверить на примере {questions?'вопроса':'отзыва'}</h3>
    <label>Товар<select disabled={busy} value={product} onChange={e=>{setProduct(e.target.value);setResult(null)}}><option value="">Без привязки к товару</option>{products.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
    <label>{questions?'Вопрос покупателя':'Отзыв'}<textarea disabled={busy} id="rule-example" value={example} maxLength={5000} onChange={e=>{setExample(e.target.value);setResult(null)}} placeholder={questions?'Вставьте пример вопроса покупателя':'Вставьте пример отзыва покупателя'}/></label>
    {!questions&&<label>Оценка<select disabled={busy} value={rating} onChange={e=>{setRating(Number(e.target.value));setResult(null)}}>{[1,2,3,4,5].map(n=><option key={n} value={n}>{n} ★</option>)}</select></label>}
    <button disabled={busy||rule.trim().length<2||!example.trim()} onClick={()=>void run(async()=>setResult(await api('/memory/preview','POST',{text:rule,example,...(!questions?{rating}:{}),product_id:product,kind:audience},20000)))}>{busy?'Проверяем…':'Посмотреть пример ответа'}</button>
    {result&&<div className="fitment-result"><b>Предварительный ответ {questions?'на вопрос':'на отзыв'}</b><p style={{whiteSpace:'pre-wrap'}}>{result.text}</p><small>{result.note}</small>{result.quality?.owner_rules&&<p role="status" className={result.quality.owner_rules.passed?'muted':'orange'}>{result.quality.owner_rules.passed?'Правила магазина выполнены':'Правила магазина требуют проверки'}</p>}{result.quality?.issues?.length>0&&<p className="orange">{result.quality.issues.join('; ')}</p>}</div>}
    <p className="muted">Проверка не сохраняет правило и не отправляет ответ покупателю.{questions?' Для VIN / Frame новый поиск в Uniqom в этом примере не запускается.':''}</p>
   </aside>
  </div>
 </section>;
}
