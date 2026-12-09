'use client';
import {useState} from 'react';
import {api} from './client';

type Item={id:string;text:string;text_truncated:boolean;scope?:string;kind?:string;brands?:string[];categories?:string[];products?:string[];ratings?:number[];marketplaces?:string[]};
type Pair={score:number;left:Item;right:Item;warnings:string[]};
type Report={checked:number;total:number;truncated:boolean;threshold:number;matches:number;pairs:Pair[]};
function ItemText({item}:{item:Item}){
 const context=[item.kind,item.scope,item.brands?.join(', '),item.categories?.join(', '),item.products?.join(', '),item.ratings?.join(', '),item.marketplaces?.join(', ')].filter(Boolean).join(' · ');
 return <div><small className="muted">{context}</small><p style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{item.text}{item.text_truncated?' …':''}</p></div>
}
export default function SimilarityAudit({kind}:{kind:'templates'|'rules'}){
 const [report,setReport]=useState<Report|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 async function run(){
  if(busy)return;
  setBusy(true);setError('');setReport(null);
  try{setReport(await api('/review-library/similarity?kind='+kind,'GET',undefined,60000))}
  catch(e){setError(e instanceof Error?e.message:'Не удалось проверить сходство.')}
  finally{setBusy(false)}
 }
 return <details className="card">
  <summary>{kind==='rules'?'Похожие правила и возможные различия':'Похожие шаблоны ответов'}</summary>
  <p className="muted">Локальный поиск похожих формулировок. Процент показывает сходство текста, а не правильность или одинаковый смысл. Правила, история и разрешения не меняются.</p>
  <button type="button" disabled={busy} onClick={()=>void run()}>{busy?'Проверяем…':'Найти похожие'}</button>
  {error&&<p role="alert">{error}</p>}
  {report&&<>
   <p role="status">Проверено {report.checked.toLocaleString('ru-RU')} из {report.total.toLocaleString('ru-RU')}. Найдено пар: {report.matches.toLocaleString('ru-RU')} при пороге {report.threshold}%.</p>
   {report.truncated&&<p className="muted">Проверена только ограниченная часть библиотеки. Это не полный аудит.</p>}
   {report.matches>report.pairs.length&&<p className="muted">Показано {report.pairs.length} наиболее близких пар.</p>}
   {report.pairs.map(pair=><details key={pair.left.id+':'+pair.right.id}><summary>{pair.score.toLocaleString('ru-RU')}% сходства{pair.warnings.length?' · '+pair.warnings.join('; '):''}</summary><ItemText item={pair.left}/><hr/><ItemText item={pair.right}/></details>)}
  </>}
 </details>
}
