'use client';
import type {ReactNode} from 'react';
import ClearableSearch from './ClearableSearch';
import AppIcon from './AppIcon';
import ActionButton from './ActionButton';

type Filter='all'|'unanswered'|'draft'|'answered';
type Row=Record<string,any>;
const tabs:[Filter,string,string][]=[['all','Все','total'],['unanswered','Ждут ответа','unanswered'],['draft','С черновиком','drafts'],['answered','Есть ответ','answered']];
export function QuestionFilters({stats,value,query,topic,busy,onChange,onQuery,onTopic,onSearch,onClearSearch}:{stats:Row;value:string;query:string;topic:string;busy:boolean;onChange:(value:Filter)=>void;onQuery:(value:string)=>void;onTopic:(value:string)=>void;onSearch:()=>Promise<boolean>;onClearSearch?:()=>void}){
 return <div className="feedback-filter-panel questions-filter-panel" role="region" aria-label="Поиск и фильтры вопросов">
  <div className="question-view-tabs" role="group" aria-label="Состояние ответа">{tabs.map(([key,label,field])=><button type="button" className={value===key?'selected':''} key={key} aria-pressed={value===key} disabled={busy} onClick={()=>onChange(key)}><span>{label}</span><b>{typeof stats[field]==='number'?stats[field].toLocaleString('ru-RU'):'—'}</b></button>)}</div>
  <div className="question-search-row"><div className="feedback-search"><AppIcon name="search"/><ClearableSearch aria-label="Поиск вопросов" placeholder="Текст вопроса, товар или бренд" value={query} onChange={onQuery} clearDisabled={busy} onClear={onClearSearch} onKeyDown={e=>{if(e.key==='Enter'&&!busy)void onSearch()}}/></div><select aria-label="Тема вопроса" value={topic} disabled={busy} onChange={e=>onTopic(e.target.value)}><option value="">Все темы</option>{['применение','совместимость','комплектность','размер','состав','наличие','общее'].map(item=><option key={item}>{item}</option>)}</select><ActionButton label="Найти" pendingLabel="Ищем…" successLabel="Найдено" disabled={busy} onAction={onSearch}/></div>
 </div>;
}

export function FeedbackActions({count,eligible,canManage,busy,canGenerate,onSelect,onClear,onGenerate,children}:{count:number;eligible:number;canManage:boolean;busy:boolean;canGenerate:boolean;onSelect:()=>void;onClear:()=>void;onGenerate:()=>void;children?:ReactNode}){
 if(!canManage||(!count&&!eligible&&!children))return null;
 return <div className="feedback-action-area">
  {count>0?<div className="feedback-selection" role="group" aria-label="Выбранные обращения"><span><AppIcon name="check"/><b>Выбрано: {count.toLocaleString('ru-RU')}</b></span><div><button type="button" disabled={busy} onClick={onClear}>Снять выбор</button>{eligible>count&&<button type="button" disabled={busy} onClick={onSelect}>Выбрать страницу</button>}<button type="button" className="primary" disabled={busy||!canGenerate} onClick={onGenerate}>Подготовить выбранные ({count})</button></div></div>:<details className="feedback-manual"><summary>Ручные действия <AppIcon name="chevron"/></summary><div>{eligible>0&&<button type="button" disabled={busy} onClick={onSelect}>Выбрать страницу</button>}{children}{eligible===0&&!children&&<span className="muted">На странице нет обращений без ответа.</span>}</div></details>}
 </div>;
}
