'use client';
import {useEffect,useRef,useState,type ReactNode} from 'react';
import {hasCustomerText} from './CustomerReview';
import AppIcon from './AppIcon';
import ExternalAnswerIntake from './ExternalAnswerIntake';
import {externalSelection} from './external-answer-broker.mjs';

type Review=Record<string,any>;
const name=(review:Review)=>review.product?.name||'Товар без названия';

export default function ReviewWorkbench({kind="reviews",reviews,selected,canManage,loading,hasError,onToggle,renderDetail,controls,footer,externalOwnerStore}:{kind?:"reviews"|"questions";reviews:Review[];selected:string[];canManage:boolean;loading:boolean;hasError:boolean;onToggle:(id:string)=>void;renderDetail:(review:Review)=>ReactNode;controls:ReactNode;footer:ReactNode;externalOwnerStore?:string}){
  const questions=kind==="questions";
  const [openId,setOpenId]=useState<string|null>(null);
  const [pointerSwap,setPointerSwap]=useState(false);
  const heading=useRef<HTMLHeadingElement>(null);
  const listHeading=useRef<HTMLHeadingElement>(null);
  const openers=useRef(new Map<string,HTMLButtonElement>());
  const focus=useRef<'detail'|'list'|null>(null);
  const lastOpened=useRef<string|null>(null);
  const active=reviews.find(item=>item.id===openId);
  const pilot=externalOwnerStore&&canManage&&active?externalSelection(active,externalOwnerStore,kind):null;
  useEffect(()=>{
    if(active&&focus.current==='detail'){
      focus.current=null;
      heading.current?.focus({preventScroll:true});
      if(window.matchMedia('(max-width:760px)').matches)heading.current?.scrollIntoView({block:'start',behavior:'instant'});
    }else if(!active&&focus.current==='list'){
      focus.current=null;
      const opener=lastOpened.current===null?null:openers.current.get(lastOpened.current);
      (opener||listHeading.current)?.focus();
    }
  },[active?.id]);
  useEffect(()=>{if(openId!==null&&!active&&!loading&&!hasError)setOpenId(null);},[openId,active,loading,hasError]);
  function open(id:string,pointer:boolean){
    lastOpened.current=id;
    if(id===openId){heading.current?.focus({preventScroll:true});return;}
    focus.current='detail';
    setPointerSwap(pointer);
    setOpenId(id);
  }
  function close(){focus.current='list';setOpenId(null);}
  return <div className="review-workbench" data-open={Boolean(active)}>
    <section className="workbench-inbox" aria-labelledby={kind+"-inbox-heading"} aria-busy={loading}>
      <header className="workbench-panel-heading"><h2 id={kind+"-inbox-heading"} ref={listHeading} tabIndex={-1}>{questions?'Список вопросов':'Список отзывов'}</h2><span>{loading?'Обновляем…':reviews.length.toLocaleString('ru-RU')+' показано'}</span></header>
      <div className="workbench-tools">{controls}</div>
      {!!reviews.length&&<ul className="workbench-rows">{reviews.map(review=>{
        const current=active?.id===review.id;
        const status=review.is_answered?'С ответом':review.draft?'Черновик':'Без ответа';
        return <li key={review.id} className="workbench-row" data-current={current}>
          <div className="workbench-bulk"><input type="checkbox" aria-label={(questions?'Выбрать вопрос о товаре ':'Выбрать отзыв о товаре ')+name(review)} checked={selected.includes(review.id)} disabled={!canManage||review.is_answered} onChange={()=>onToggle(review.id)}/></div>
          <button type="button" ref={el=>{if(el)openers.current.set(review.id,el);else openers.current.delete(review.id)}} className="workbench-open-review" aria-label={(questions?'Открыть вопрос: ':'Открыть отзыв: ')+name(review)} aria-controls="review-workbench-detail" aria-current={current?'true':undefined} onClick={event=>open(review.id,event.detail>0)}>
            <span className="workbench-row-meta">{questions?<span className="workbench-row-state">{review.question_type||"Вопрос"}</span>:<span className="workbench-rating" data-low={review.rating<=3}><span aria-hidden="true">{'★'.repeat(Math.max(0,Math.min(5,Number(review.rating)||0)))}{'☆'.repeat(5-Math.max(0,Math.min(5,Number(review.rating)||0)))}</span><span aria-label={review.rating+' из 5'} className="workbench-rating-value">{review.rating}</span></span>}<time dateTime={review.created_at}>{new Date(review.created_at).toLocaleDateString('ru-RU',{day:'numeric',month:'short'})}</time></span>
            <strong>{name(review)}</strong>
            <span className="workbench-snippet">{questions?review.text:hasCustomerText(review)?review.text:'Оценка без текста'}</span>
            <span className="workbench-row-state" data-state={review.is_answered?'answered':review.draft?'draft':'open'}>{status}</span>
          </button>
        </li>;
      })}</ul>}
      {footer}
    </section>
    <section id="review-workbench-detail" className="workbench-detail" aria-labelledby="selected-review-heading" onKeyDown={event=>{if(event.key==='Escape'&&active&&!event.defaultPrevented&&!(event.target as HTMLElement).closest('dialog[open]')){event.preventDefault();event.stopPropagation();close()}}}>
      <header className="workbench-panel-heading"><h2 id="selected-review-heading" tabIndex={-1} ref={heading}>{questions?(active?'Ответ на вопрос':'Карточка вопроса'):(active?'Ответ на отзыв':'Карточка отзыва')}</h2>{active&&<button className="workbench-back" type="button" onClick={close}>{questions?'К списку вопросов':'К списку отзывов'}</button>}</header>
      {pilot&&<ExternalAnswerIntake key={JSON.stringify(pilot)} selection={pilot}/>}
      {active?<div key={active.id} className="workbench-detail-content" data-pointer-swap={pointerSwap}>{renderDetail(active)}</div>:<div className="workbench-detail-empty"><AppIcon name={questions?'Вопросы':'Отзывы'}/><strong>{questions?'Выберите вопрос':'Выберите отзыв'}</strong><p>Здесь появятся текст покупателя, история и действия с ответом.</p></div>}
    </section>
  </div>;
}

