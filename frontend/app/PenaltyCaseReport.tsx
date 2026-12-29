'use client';
import {caseReportSections,caseReportCsv,caseFilename,REPORT_TITLE,REPORT_NOTE} from './penalty-case-report.mjs';
import styles from './penalty-case-report.module.css';

type ReportCase=Parameters<typeof caseReportSections>[0];
export default function PenaltyCaseReport({row,unavailable=false}:{row:ReportCase;unavailable?:boolean}){
 const reportRow=unavailable?{...row,financial:undefined}:row;
 function download(){
  const url=URL.createObjectURL(new Blob([caseReportCsv(reportRow)],{type:'text/csv;charset=utf-8'}));
  const link=document.createElement('a'); link.href=url;link.download=caseFilename(reportRow);document.body.appendChild(link);
  try{link.click()}finally{link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000)}
 }
 return <section className={styles.report} aria-label={REPORT_TITLE}>
  <div className={styles.head}><div><h3>{REPORT_TITLE}</h3><p>{REPORT_NOTE}</p></div><button type="button" onClick={download}>Скачать отчёт CSV</button></div>
  {row.archived&&<p className={styles.note}>Архив прошлого подключения. Только сведения, сохранённые при подготовке; финансовые данные текущего магазина не привязываются.</p>}
  {unavailable&&<p className={styles.note}>Журнал не обновлён. Текущие финансовые сведения не включены в отчёт.</p>}
  {caseReportSections(reportRow).map(group=><section className={styles.section} key={group.title}><h4>{group.title}</h4><dl className={styles.grid}>{group.rows.map((item:{label:string;value:string})=><div key={item.label} className={item.label==='Текст'||item.label==='Результат сверки владельцем'?styles.wide:undefined}><dt>{item.label}</dt><dd>{item.value}</dd></div>)}</dl></section>)}
 </section>;
}
