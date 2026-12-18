import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../app');
const source=fs.readFileSync(path.join(root,'page.tsx'),'utf8');

test('feedback workspace keeps matching cards and loading state visible, but waits for restored store scope',()=>{
 for(const [page,list] of [['Отзывы','reviews'],['Вопросы','questions']]){
  assert.ok(source.includes("{page === '"+page+"' && viewReady===viewKey && <section className=\""+list+"-workspace\">"));
 }
 assert.match(source,/aria-busy=\{reviewLoading\|\|sectionLoading\}/);
 assert.match(source,/aria-busy=\{questionLoading\|\|sectionLoading\}/);
 assert.match(source,/isVisible:\(\)=>document.visibilityState==='visible'&&!feedbackReadBusy.current/);
 assert.match(source,/poller.start\(\);if\(page==='Настройки'\)poller.wake\(\)/);
});

test('loading no longer hides feedback headings, filter controls or matching cards at desktop and mobile widths',{timeout:140000},t=>{
 const chrome=[process.env.CHROME_BIN,'/usr/bin/google-chrome','/usr/bin/google-chrome-stable','/usr/bin/chromium','/usr/bin/chromium-browser'].filter(Boolean).find(file=>fs.existsSync(file));
 if(!chrome){if(process.env.CI)assert.fail('Chromium is required for feedback loading regression');return t.skip('No local Chromium binary')}
 const imports=[...source.matchAll(/import\s+['"]\.\/([^'"]+\.css)['"]/g)].map(m=>m[1]);
 const styles=['style.css',...imports].map(file=>fs.readFileSync(path.join(root,file),'utf8')).join('\n');
 const escape=s=>s.replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
 const frames=[1440,390].flatMap(width=>['reviews','questions'].map(kind=>{
  const label=kind==='reviews'?'Отзывы':'Вопросы';
  const markup='<!doctype html><html lang="ru" data-motion="off"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+styles+'</style></head><body><div class="shell experience-shell"><main class="main is-section-loading"><div class="body"><div class="section-skeleton">Обновляем раздел</div><section class="'+kind+'-workspace"><div class="reviews-heading feedback-heading"><h1>'+label+'</h1></div><div class="reviews-filter-bar"><input value="Фильтр"><button>Найти</button></div><div class="review-list" aria-busy="true"><article class="card">Ранее загруженная карточка</article></div></section><section class="other-section">Не относится к списку</section></div></main></div></body></html>';
  return '<iframe data-case="'+kind+'-'+width+'" style="width:'+width+'px;height:800px;border:0" srcdoc="'+escape(markup)+'"></iframe>';
 })).join('');
 const script=()=>{
  const results=[];
  for(const frame of document.querySelectorAll('iframe')){
   const doc=frame.contentDocument,win=doc.defaultView;
   const shown=selector=>{const el=doc.querySelector(selector);return Boolean(el&&el.getBoundingClientRect().height>0&&win.getComputedStyle(el).visibility!=='hidden')};
   for(const selector of ['h1','.reviews-filter-bar','input','.review-list','.review-list article'])if(!shown(selector))results.push(frame.dataset.case+': '+selector+' hidden');
   if(shown('.other-section'))results.push(frame.dataset.case+': unrelated section visible');
  }
  document.body.dataset.result=btoa(unescape(encodeURIComponent(JSON.stringify(results))));
  document.body.replaceChildren();
 };
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wb-feedback-loading-'));
 try{
  const file=path.join(dir,'feedback.html');
  fs.writeFileSync(file,'<!doctype html><meta charset="utf-8"><body>'+frames+'<script>window.addEventListener("load",()=>('+script.toString()+')())</script></body>');
  let output;
  for(let n=0;n<2;n++){try{output=execFileSync(chrome,['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--disable-background-networking','--user-data-dir='+path.join(dir,'profile-'+n),'--window-size=1600,1000','--virtual-time-budget=3000','--dump-dom','file://'+file],{encoding:'utf8',timeout:60000,killSignal:'SIGKILL',maxBuffer:24*1024*1024,stdio:['ignore','pipe','pipe']});break}catch(e){if(e.code!=='ETIMEDOUT'||n===1)throw e;t.diagnostic('Chromium timeout, retrying once')}}
  const result=output?.match(/data-result="([^"]+)"/);
  assert(result,'Browser did not report loading visibility');
  assert.deepEqual(JSON.parse(Buffer.from(result[1],'base64').toString('utf8')),[]);
 }finally{fs.rmSync(dir,{recursive:true,force:true})}
});
