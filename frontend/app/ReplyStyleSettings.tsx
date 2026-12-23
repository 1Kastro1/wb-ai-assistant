'use client';
import {useState} from 'react';
const styles={
 neutral:{title:'Нейтральный',example:'Спасибо за отзыв. Рады, что товар подошёл.'},
 friendly:{title:'Дружелюбный',example:'Спасибо, что поделились впечатлением! Приятно знать, что покупка порадовала.'},
 concise:{title:'Краткий',example:'Спасибо за отзыв!'},
} as const;
type Style=keyof typeof styles;
type Kind='REVIEW_RULE'|'QUESTION_RULE';

export default function ReplyStyleSettings({onReview}:{onReview:(text:string,kind:Kind)=>void}){
 const [style,setStyle]=useState<Style>('neutral'),[name,setName]=useState(false),[signature,setSignature]=useState(''),[kind,setKind]=useState<Kind>('REVIEW_RULE');
 const invalid=/[«»“”"\n\r]/.test(signature),line=signature.trim(),greeting=name?'Мария, здравствуйте!':'Здравствуйте!';
 const example=kind==='REVIEW_RULE'?styles[style].example:({neutral:'В комплекте две салфетки.',friendly:'Спасибо за вопрос! В этом наборе две салфетки.',concise:'В наборе две салфетки.'} as const)[style];
 const rule=['Стиль ответа: '+styles[style].title.toLowerCase()+'.',name?'Обращайся к покупателю по имени, только если имя известно. Не придумывай имя.':'Не обращайся к покупателю по имени.',line?'Подпись: «'+line+'».':''].filter(Boolean).join('\n');
 return <section className="card reply-style-settings" aria-labelledby="reply-style-heading">
  <header><h3 id="reply-style-heading">Стиль ответов</h3><p className="muted">Соберите новое правило для всех товаров и маркетплейсов. Выбор здесь не изменяет действующие правила и не отправляет ответы.</p></header>
  <div className="reply-style-fields"><label>Применять к<select value={kind} onChange={e=>setKind(e.target.value as Kind)}><option value="REVIEW_RULE">Отзывам</option><option value="QUESTION_RULE">Вопросам</option></select></label>
  <label>Тон ответа<select value={style} onChange={e=>setStyle(e.target.value as Style)}>{Object.entries(styles).map(([id,item])=><option key={id} value={id}>{item.title}</option>)}</select></label>
  <label className="check"><input type="checkbox" checked={name} onChange={e=>setName(e.target.checked)}/>Обращаться по имени, если оно известно</label>
  <label>Подпись <input maxLength={160} value={signature} placeholder="Например, команда магазина" aria-invalid={invalid} onChange={e=>setSignature(e.target.value)}/></label>
  {invalid&&<small role="alert">Уберите двойные кавычки из подписи.</small>}</div>
  <div className="reply-style-preview"><small>Предпросмотр · вымышленный пример</small><p>{greeting} {example}{line&&<><br/>{line}</>}</p></div>
  <button type="button" disabled={invalid} onClick={()=>onReview(rule,kind)}>Перейти к проверке правила</button>
 </section>;
}
