'use client';
import {useState} from 'react';
import {caseReportSections,caseFilename} from './penalty-case-report.mjs';
import {supportPacket,supportCsv} from './penalty-support-packet.mjs';
import styles from './penalty-case-report.module.css';

type ReportCase=Parameters<typeof caseReportSections>[0];
export default function PenaltyCaseReport({row,unavailable=false,onPrepare}:{row:ReportCase;unavailable?:boolean;onPrepare:()=>void}){
 const [copied,setCopied]=useState('');
 const packet=supportPacket(row,unavailable);
 if(row.archived)return <p>Архив прошлого подключения. Материалы не предназначены для повторной отправки.</p>;
 if(unavailable)return <p>Журнал не обновлён. Обновите журнал перед подготовкой материалов.</p>;
 const dim=row.kind==='dimensions';
 async function copy(){if(!packet)return;try{await navigator.clipboard.writeText(packet.text);setCopied('Текст скопирован.')}catch{setCopied('Выделите текст и скопируйте вручную.');}}
 function download(){
  if(!packet)return;
  const url=URL.createObjectURL(new Blob([supportCsv(packet)],{type:'text/csv;charset=utf-8'}));
  const link=document.createElement('a'); link.href=url;link.download=caseFilename(row);document.body.appendChild(link);
  try{link.click()}finally{link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000)}
 }
 return <section className={styles.report} aria-label="Материалы для поддержки">
  {packet?<><div className={styles.head}><h3>{packet.stored?'Текст обращения':'Запрос на проверку начисления'}</h3><button type="button" onClick={()=>void copy()}>Скопировать текст</button></div>
   {packet.snapshotNote&&<p className={styles.note}>{packet.snapshotNote}</p>}<textarea className={styles.message} aria-label="Текст для поддержки" readOnly value={packet.text} rows={5}/>{copied&&<small role="status">{copied}</small>}
   <div className={styles.head}><div><b>Файл для поддержки</b><p>Краткая выписка по этому случаю. Не заменяет исходный отчёт WB.</p></div><button type="button" onClick={download}>Скачать выписку CSV</button></div></>:<p>Готового текста нет. Для обращения нужна сверка исходного отчёта.</p>}
  {dim&&<div className={styles.help}><p>{packet?.stored?'К обращению приложите оригинальный XLSX из кабинета WB за период удержания. Ассистент его не хранит.':'Для оспаривания нужны исходный XLSX из кабинета WB и описание расхождения по фото замера. Само начисление не доказывает ошибку.'}</p>
   <button type="button" onClick={onPrepare}>{packet?.stored?'Подготовить пакет с оригиналом XLSX':'Добавить оригинал XLSX и основание'}</button></div>}
 </section>;
}
