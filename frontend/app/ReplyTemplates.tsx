'use client';

import {useEffect,useState} from 'react';
import {api} from './client';
import ClearableSearch from './ClearableSearch';
import SimilarityAudit from './SimilarityAudit';

const markets: Record<string,string> = {wb:'Wildberries',ozon:'Ozon',yandex:'Яндекс Маркет'};
const pageSize = 20;
const complaintCategory = 'По описанию жалобы';
const positiveCategory = 'Положительный отзыв';
const topicHint = 'Варианты формулировки можно добавить с новой строки.';
type ProductScope = {product_id:string;marketplace:string;article:string;brand:string;category:string;name:string};
type Template = {
 id:string; text:string; marketplaces:string[]; verified_at:string|null;
 revision:number; categories:string[]; products:string[]; ratings:number[]; brands?:string[]; manual?:boolean; scope_warning?:string;
 complaint?:string; fixedComplaint?:boolean; topics?:string[]; product_scope?:ProductScope|null;
};
type Options = {brands:string[];categories:string[];topics?:string[]};
type TemplatePage = {items:Template[];total:number;filters?:Options};
type EditorialItem = {id:string;title:string;scope:string;body:string;approval_kind?:'exact_body'|'contextual_example';approval_date?:string};
type EditorialCatalog = {items:EditorialItem[];contextual_examples?:EditorialItem[];enabled:boolean;test_only:true;publication_allowed:false};
type IntegrityReport = {checked_at?:string;templates_checked:number;contexts_checked:number;quarantined_contexts:number;fully_quarantined_templates:number;items:{id:string;text:string;checked:number;quarantined:number;active:number;reasons:Record<string,number>}[];manual_issues:{id:string;text:string;reasons:string[]}[];similar_families:{name:string;variants:number}[];repaired_builtin_templates:{id:string;before:string;after:string}[]};

export function NewTemplate({onCancel,onSaved}:{onCancel:()=>void;onSaved:()=>void}){
 const [options,setOptions]=useState<Options|null>(null);
 const [brand,setBrand]=useState('');
 const [category,setCategory]=useState('');
 const [text,setText]=useState('');
 const [complaint,setComplaint]=useState('');
 const [saving,setSaving]=useState(false),[error,setError]=useState('');
 const [attempt,setAttempt]=useState(0);
 const [articleMode,setArticleMode]=useState(false),[article,setArticle]=useState(''),[articleMarket,setArticleMarket]=useState('wb'),[scope,setScope]=useState<ProductScope|null>(null),[checking,setChecking]=useState(false);
 async function verifyArticle(){
  setScope(null);setError('');setChecking(true);
  try{const item:ProductScope=await api('/review-library/template-product?'+new URLSearchParams({product_id:article.trim(),marketplace:articleMarket}));setScope(item);setBrand(item.brand);setCategory(complaintCategory)}
  catch(error){setError(error instanceof Error?error.message:'Точный товар не найден.')}finally{setChecking(false)}
 }
 useEffect(()=>{
  let active=true;
  api('/review-library/template-options')
   .then(value=>{if(active)setOptions(value)})
   .catch(()=>{if(active)setError('Не удалось загрузить бренды и категории.')});
  return()=>{active=false};
 },[attempt]);
 async function save(){
  if(!category||!text.trim()||(category===complaintCategory&&!complaint.trim())||saving||checking||(articleMode&&!scope))return;
  setSaving(true);setError('');
  try{await api('/review-library/templates','POST',{brand,category,text,complaint,product_id:articleMode?scope?.product_id:'',product_marketplace:articleMode?scope?.marketplace:''});onSaved()}
  catch(error){setError(error instanceof Error?error.message:'Не удалось добавить шаблон.')}
  finally{setSaving(false)}
 }
 return <form className="template-card template-create" onSubmit={event=>{event.preventDefault();void save()}}>
  <h3>Новый шаблон</h3>
  <div className="template-create-fields">
   <label>Бренд<select autoFocus disabled={saving||!options} value={brand} onChange={event=>setBrand(event.target.value)}>
    <option value="">{options?'Все бренды':'Загружаем бренды…'}</option>
    {options?.brands.map(value=><option key={value}>{value}</option>)}
   </select></label>
   <label>Категория отзыва<select required disabled={saving||!options} value={category} onChange={event=>setCategory(event.target.value)}>
    <option value="">Выберите категорию отзыва</option>
    {options?.categories.map(value=><option key={value}>{value}</option>)}
   </select></label>
  </div>
  <label><input type="checkbox" checked={articleMode} disabled={checking||saving} onChange={event=>{setArticleMode(event.target.checked);setScope(null);setArticle('')}}/> Только для конкретного артикула (необязательно)</label>
  {articleMode&&<div className="template-create-fields">
   <label>Площадка<select value={articleMarket} disabled={checking||saving} onChange={event=>{setArticleMarket(event.target.value);setScope(null)}}>{Object.entries(markets).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label>
   <label>Артикул на площадке<input value={article} disabled={checking||saving} onChange={event=>{setArticle(event.target.value);setScope(null)}} placeholder="Например, 172177650"/></label>
   <button type="button" disabled={checking||saving||!article.trim()} onClick={()=>void verifyArticle()}>{checking?'Проверяем…':'Проверить товар'}</button>
   {scope&&<p role="status">{scope.name} · Артикул производителя: {scope.article}</p>}
  </div>}
  <label>{category===positiveCategory?'Что понравилось покупателю':'На что жалуется покупатель'}
   <textarea rows={2} value={complaint} required={category===complaintCategory} maxLength={240} disabled={saving} aria-describedby="new-template-topic-hint"
    placeholder={category===positiveCategory?'Например, быстрая доставка':'Например, не хватает крепления'} onChange={event=>setComplaint(event.target.value)}/>
   <small className="muted" id="new-template-topic-hint">{topicHint}</small>
  </label>
  <label>Текст ответа<textarea rows={5} maxLength={5000} required value={text} disabled={saving} onChange={event=>setText(event.target.value)}/></label>
  <p className="muted">{articleMode?'Шаблон подходит только для подтверждённого артикула на выбранной площадке.':'Шаблон доступен на Wildberries, Ozon и Яндекс Маркете.'} Перед публикацией ответ проверяется по правилам магазина.</p>
  {error&&<p role="alert" className="save-error">{error} {!options&&<button type="button" onClick={()=>{setError('');setAttempt(value=>value+1)}}>Повторить</button>}</p>}
  <div className="template-footer">
   <small className="muted">{text.length.toLocaleString('ru-RU')} / 5 000</small>
   <div className="button-row">
    <button type="button" disabled={saving} onClick={onCancel}>Отмена</button>
    <button className="primary" type="submit" disabled={saving||checking||(articleMode&&!scope)||!category||!text.trim()||(category===complaintCategory&&!complaint.trim())}>{saving?'Добавляем…':'Добавить шаблон'}</button>
   </div>
  </div>
 </form>
}

export function TemplateTopics({topics,ownerTopic,positive=false}:{topics?:string[];ownerTopic?:string;positive?:boolean}){
 const labels=topics?.length?topics:['Причина не определена'];
 return <div className="template-topic-block" aria-label="Тема отзыва или причина жалобы">
  <strong>Тема отзыва</strong>
  <div className="template-categories template-topic-labels">{labels.map(topic=><span key={topic}>{topic}</span>)}</div>
  {ownerTopic&&<p className="template-complaint"><strong>{positive?'Что понравилось':'Описание владельца'}</strong> <span>{ownerTopic}</span></p>}
 </div>;
}

export default function ReplyTemplates(){
 const [input,setInput]=useState(''),[search,setSearch]=useState(''),[market,setMarket]=useState('');
 const [brand,setBrand]=useState(''),[category,setCategory]=useState(''),[sort,setSort]=useState('recent'),[topic,setTopic]=useState('');
 const [creating,setCreating]=useState(false);
 const [offset,setOffset]=useState(0),[result,setResult]=useState<TemplatePage|null>(null);
 const [error,setError]=useState(''),[loading,setLoading]=useState(true),[feedback,setFeedback]=useState('');
 const [reload,setReload]=useState(0);
 const [integrity,setIntegrity]=useState<IntegrityReport|null>(null);
 useEffect(()=>{let active=true;api('/review-library/template-integrity').then(data=>{if(active)setIntegrity(data)}).catch(()=>{});return()=>{active=false}},[reload]);
 const [editorial,setEditorial]=useState<EditorialCatalog|null>(null);
 useEffect(()=>{let active=true;api('/review-library/editorial-templates').then(data=>{if(active)setEditorial(data)}).catch(()=>{if(active)setEditorial(null)});return()=>{active=false}},[reload]);
 const [editor,setEditor]=useState<{id:string;text:string;revision:number;complaint?:string}|null>(null);
 const [saving,setSaving]=useState(false),[saveError,setSaveError]=useState('');
 useEffect(()=>{
  let active=true;
  setLoading(true);setError('');
  const params=new URLSearchParams({q:search,marketplace:market,brand,category,sort,topic,offset:String(offset),limit:String(pageSize)});
  api('/review-library/templates?'+params).then(data=>{if(active)setResult(data)})
   .catch(()=>{if(active)setError('Не удалось загрузить шаблоны.')})
   .finally(()=>{if(active)setLoading(false)});
  return()=>{active=false};
 },[market,brand,category,sort,topic,search,offset,reload]);
 const total=result?.total??0;
 const filtered=Boolean(input||search||market||brand||category||topic||sort!=='recent');
 function clearFilters(){setInput('');setSearch('');setMarket('');setBrand('');setCategory('');setTopic('');setSort('recent');setOffset(0)}
 async function saveTemplate(){
  if(!editor||!editor.text.trim()||saving)return;
  setSaving(true);setSaveError('');setFeedback('');
  try{
   await api('/review-library/templates/'+editor.id,'PATCH',{text:editor.text,revision:editor.revision,complaint:editor.complaint});
   setEditor(null);setFeedback('Шаблон сохранён. При использовании ответ пройдёт проверку по правилам.');
   setOffset(0);setReload(value=>value+1);
  }catch(error){
   setSaveError(error instanceof Error?error.message:'Не удалось сохранить шаблон.');
  }finally{setSaving(false)}
 }
 return <section className="saved-templates" aria-label="Шаблоны ответов на отзывы">
  <div className="template-intro">
   <div>
    <h2>Шаблоны ответов</h2>
    <p>Шаблоны подбираются автоматически для подходящих отзывов на всех площадках.</p>
   </div>
   <div className="template-intro-actions">
    {!loading&&!error&&<span className="template-count">{total.toLocaleString('ru-RU')} в списке</span>}
    <button className="primary" type="button" disabled={creating||editor!==null} onClick={()=>{setFeedback('');setCreating(true)}}>Новый шаблон</button>
   </div>
  </div>
  {editorial&&<details className="card">
   <summary>Согласованные шаблоны для похожих отзывов · {editorial.items.length}</summary>
   <p className="muted">{editorial.enabled?'Используются в тестовом режиме.':'Сохранены; тестовый подбор сейчас выключен.'} Для каждого нового отзыва проверяются факты и правила магазина. Отправка и обучение отключены.</p>
   <p className="muted">Приветствие и подпись добавляются из действующих правил магазина. Это условные сценарии, а не готовые ответы для любого товара.</p>
   <div className="template-list">{editorial.items.map(item=><article className="template-card" key={item.id}>
    <header className="template-card-head"><strong>{item.title}</strong><span>{item.approval_kind==='exact_body'?'Текст согласован владельцем':'Источник согласования не уточнён'}</span></header>
    <TemplateTopics topics={[item.title]}/><p className="muted">{item.scope}</p>
    <p className="library-answer template-text">{item.body}</p>
   </article>)}</div>
   {!!editorial.contextual_examples?.length&&<div className="template-list">{editorial.contextual_examples.map(item=><article className="template-card" key={item.id}>
    <header className="template-card-head"><strong>{item.title}</strong><span>Одобрен пример в контексте, не дословный шаблон</span></header>
    <TemplateTopics topics={[item.title]}/><p className="muted">{item.scope}</p>
    <p className="library-answer template-text">{item.body}</p>
   </article>)}</div>}
  </details>}
  {integrity?.checked_at&&<details className="card">
   <summary>Аудит библиотеки · исключено контекстов {integrity.quarantined_contexts.toLocaleString('ru-RU')}</summary>
   <p>Проверено текстов: {integrity.templates_checked.toLocaleString('ru-RU')}, контекстов: {integrity.contexts_checked.toLocaleString('ru-RU')}. Полностью исключено шаблонов: {integrity.fully_quarantined_templates.toLocaleString('ru-RU')}.</p>
   <p className="muted">Исходные тексты и история сохранены. Исключённые контексты не участвуют в подборе. Опубликованные ответы не изменены.</p>
   {integrity.items.map(item=><details key={item.id}><summary>Исключено {item.quarantined} из {item.checked} · {Object.keys(item.reasons).join('; ')}</summary><p className="library-answer">{item.text}</p></details>)}
   {integrity.manual_issues.map(item=><details key={item.id}><summary>Ручной шаблон: {item.reasons.join('; ')}</summary><p className="library-answer">{item.text}</p></details>)}
   {integrity.repaired_builtin_templates.map(item=><details key={item.id}><summary>Исправлен стандартный шаблон</summary><p>Было: {item.before}</p><p>Стало: {item.after}</p></details>)}
   {integrity.similar_families.length>0&&<><h3>Смысловые группы (варианты сохранены)</h3>{integrity.similar_families.map(item=><p key={item.name}>{item.name}: {item.variants}</p>)}</>}
  </details>}
  <SimilarityAudit kind="templates"/>
  {creating&&<NewTemplate onCancel={()=>setCreating(false)} onSaved={()=>{setCreating(false);clearFilters();setFeedback('Шаблон добавлен.');setReload(value=>value+1)}}/>}
  <form className="card library-template-filters" onSubmit={event=>{event.preventDefault();setFeedback('');setSearch(input.trim());setOffset(0);setReload(value=>value+1)}}>
   <div className="template-search-field"><label htmlFor="reply-template-search">Ответ или тема отзыва</label><ClearableSearch id="reply-template-search" disabled={editor!==null} value={input} maxLength={120} onChange={setInput} onClear={()=>{setSearch('');setOffset(0);setFeedback('')}} placeholder="Например, слабый аромат"/></div>
   <label>Маркетплейс<select disabled={editor!==null} value={market} onChange={event=>{setFeedback('');setMarket(event.target.value);setTopic('');setOffset(0)}}><option value="">Все площадки</option>{Object.entries(markets).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
   <label>Бренд<select disabled={editor!==null} value={brand} onChange={event=>{setFeedback('');setBrand(event.target.value);setTopic('');setOffset(0)}}><option value="">Все бренды</option>{result?.filters?.brands.map(value=><option key={value}>{value}</option>)}</select></label>
   <label>Категория отзыва<select disabled={editor!==null} value={category} onChange={event=>{setFeedback('');setCategory(event.target.value);setTopic('');setOffset(0)}}><option value="">Все категории</option>{result?.filters?.categories.map(value=><option key={value}>{value}</option>)}</select></label>
   <label>Тема отзыва<select disabled={editor!==null} value={topic} onChange={event=>{setTopic(event.target.value);setOffset(0)}}><option value="">Все темы</option>{result?.filters?.topics?.map(value=><option key={value}>{value}</option>)}</select></label>
   <label>Сортировка<select disabled={editor!==null} value={sort} onChange={event=>{setSort(event.target.value);setOffset(0)}}><option value="recent">По дате проверки / добавления</option><option value="topic">По теме отзыва (А–Я)</option></select></label>
   <div className="template-filter-actions">
    <button type="submit" disabled={editor!==null}>Найти</button>
    {filtered&&<button type="button" disabled={editor!==null} onClick={()=>{clearFilters();setFeedback('')}}>Сбросить</button>}
   </div>
  </form>
  <p role="status" className="template-status">{loading?'Загружаем сохранённые шаблоны…':feedback}</p>
  {error&&<p role="alert">{error} <button onClick={()=>setReload(value=>value+1)}>Повторить</button></p>}
  {!loading&&!error&&total===0&&<div className="empty">Подходящих шаблонов пока нет.</div>}
  {!loading&&!error&&<div className="template-list">{result?.items.map(item=><article className="template-card" key={item.id}>
   <header className="template-card-head">
    <div className="template-categories" aria-label="Категории отзывов">
     {(item.categories.length?item.categories:['Категория неизвестна']).map(category=><span key={category}>{category}</span>)}
    </div>
    {item.ratings.length>0&&<span className="template-rating" aria-label={'Оценки: '+item.ratings.join(', ')}>
     {item.ratings.join(', ')} ★
    </span>}
   </header>
   <div className="template-meta">
    <span>{item.brands?.length?<><strong>{item.brands.length===1?'Бренд':'Бренды'}</strong> {item.brands.join(' · ')}</>:item.manual?'Все бренды':'Бренд не указан'}</span>
    {item.product_scope&&<span>{markets[item.product_scope.marketplace]} · {item.product_scope.product_id} · Артикул производителя: {item.product_scope.article}</span>}
    {!item.manual&&<span>Проверен на {item.marketplaces.map(id=>markets[id]||id).join(' · ')}</span>}
    {item.products.length>0&&<details><summary>Категории товаров ({item.products.length})</summary>{item.products.join(' · ')}</details>}
   </div>
   {item.scope_warning&&<p className="orange">{item.scope_warning}</p>}
   <TemplateTopics topics={item.topics} ownerTopic={item.complaint} positive={item.categories.includes(positiveCategory)}/>
   {editor?.id===item.id?<form className="template-editor" onSubmit={event=>{event.preventDefault();void saveTemplate()}}>
    {editor.complaint!==undefined&&<label>{item.categories.includes(positiveCategory)?'Что понравилось покупателю':'На что жалуется покупатель'}
     <textarea rows={2} value={editor.complaint} required={item.categories.includes(complaintCategory)} maxLength={240} disabled={saving} aria-describedby="edit-template-topic-hint"
      onChange={event=>setEditor({...editor,complaint:event.target.value})}/>
     <small className="muted" id="edit-template-topic-hint">{topicHint}</small>
    </label>}
    <label>Текст ответа<textarea autoFocus rows={5} maxLength={5000} value={editor.text} disabled={saving}
     onChange={event=>setEditor({...editor,text:event.target.value})}/></label>
    {saveError&&<p className="save-error" role="alert">{saveError}</p>}
    <div className="template-footer">
     <small className="muted">{editor.text.length.toLocaleString('ru-RU')} / 5 000</small>
     <div className="button-row">
      <button type="button" disabled={saving} onClick={()=>{setEditor(null);setSaveError('')}}>Отмена</button>
      <button className="primary" type="submit" disabled={saving||!editor.text.trim()||(editor.text.trim()===item.text&&(editor.complaint??'')===(item.complaint??''))}>{saving?'Сохраняем…':'Сохранить'}</button>
     </div>
    </div>
   </form>:<>
    <p className="library-answer template-text">{item.text}</p>
    <div className="template-footer">
     <small className="muted">{item.manual?'Добавлен вручную · проверяется при использовании':item.revision>0?'Изменён владельцем · проверяется при использовании':item.verified_at?`Последняя проверка ${new Date(item.verified_at).toLocaleDateString('ru-RU')}`:''}</small>
     <div className="button-row">
      <button type="button" onClick={async()=>{try{await navigator.clipboard.writeText(item.text);setFeedback('Шаблон скопирован.')}catch{setFeedback('Не удалось скопировать. Текст можно выделить вручную.')}}}>Копировать</button>
      <button className="template-edit-button" type="button" disabled={editor!==null||creating}
       onClick={()=>{setEditor({id:item.id,text:item.text,revision:item.revision,
        complaint:item.manual&&!item.fixedComplaint?(item.complaint??''):undefined});setSaveError('')}}>Редактировать</button>
     </div>
    </div>
   </>}
  </article>)}</div>}
  {!loading&&!error&&total>pageSize&&<div className="button-row"><button disabled={editor!==null||!offset} onClick={()=>setOffset(Math.max(0,offset-pageSize))}>Назад</button><span>{offset+1}–{Math.min(offset+pageSize,total)} из {total.toLocaleString('ru-RU')}</span><button disabled={editor!==null||offset+pageSize>=total} onClick={()=>setOffset(offset+pageSize)}>Далее</button></div>}
 </section>;
}
