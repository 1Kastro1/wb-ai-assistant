import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {execFileSync} from 'node:child_process';
import {createRequire} from 'node:module';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
const require=createRequire(import.meta.url);
function component(file){
 const compiled=ts.transpileModule(fs.readFileSync(file,'utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const module={exports:{}};
 const localRequire=name=>name.endsWith('.css')?{}:!name.startsWith('.')?require(name):component([name,name+'.tsx',name+'.ts',name+'.mjs'].map(value=>path.resolve(path.dirname(file),value)).find(value=>fs.existsSync(value)));
 new Function('require','module','exports',compiled)(localRequire,module,module.exports);return module.exports;
}
const {default:Library,ReplyLibraryOverview,CaseCard,libraryProgress}=component(path.resolve('app/ReplyLibraryStatus.tsx'));
const e=React.createElement,noop=()=>{};
const stages=[
 {account_id:'yandex',marketplace:'yandex',total:1000,checked:100,verified:95},
 {account_id:'wb',marketplace:'wb',total:3000,checked:3000,verified:2950,completed_at:'2026-12-11T00:00:00Z'},
 {account_id:'ozon',marketplace:'ozon',total:6000,checked:900,verified:850,scan_finished:true}
];
const data={library:{unique_templates:356},counts:{verified:3895,attention:90,retry:60,blocked:10,technical_stopped:5},maintenance:true,safe_mode:false,job:{id:'audit',status:'running',stage:0,checked:4000,total:10000,stages}};
const render=(C,props)=>renderToStaticMarkup(e(C,props));
test('library shows weighted archive progress and independent marketplace states',()=>{
 assert.equal(libraryProgress(4000,10000),40);
 assert.equal(libraryProgress(0,0),null);
 assert.equal(libraryProgress(200,100),100);
 const html=render(ReplyLibraryOverview,{data,onTab:noop});
 assert.match(html,/Общий прогресс проверки: 40%/);
 assert.match(html,/Проверка Яндекс Маркет: 10%/);
 assert.match(html,/Проверка Wildberries: 100%/);
 assert.match(html,/Проверка Ozon: 15%/);
 assert.match(html,/Ожидает повторов/);assert.match(html,/Завершено/);
 assert.match(html,/Это не число опубликованных ответов/);
 assert.match(html,/массовая генерация приостановлены/);
 assert.equal((html.match(/class="library-metric /g)||[]).length,4);
 assert.match(html,/75/);
});
test('unknown, empty, failed and cancelled jobs are not represented as active or successful',()=>{
 const view=value=>render(ReplyLibraryOverview,{data:value,onTab:noop});
 assert.match(view(null),/Загружаем состояние библиотеки/);
 assert.match(view({...data,job:null}),/ещё не запускалась/);
 assert.match(view({...data,safe_mode:true}),/Отправка ответов заблокирована/);
 for(const status of ['failed','cancelled','interrupted']){
  const html=view({...data,job:{...data.job,status}});
  assert.doesNotMatch(html,/Обработка продолжается|Проверяется<\/span>/);
  assert.match(html,/Остановлено/);
 }
 assert.doesNotMatch(view({...data,job:{...data.job,total:0}}),/NaN|Infinity/);
});
test('library keeps maintenance and all existing navigation accessible without loading advanced controls by default',()=>{
 const html=render(Library,{});
 for(const label of ['Обзор','Шаблоны','Требуют внимания','Повторы','История','Дополнительные сведения и обслуживание'])assert(html.includes(label));
 assert.doesNotMatch(html,/Обновить ответы по правилам/);
});
test('case cards keep the original buyer message and rule, distinguish publication conflicts and retain navigation',()=>{
 const html=render(CaseCard,{item:{review_id:'r',marketplace:'wb',rating:2,product:'Лампа',status:'attention',category:'publication',review_text:'Текст покупателя',answer:'Ответ продавца',issues:['Сверка отправки'],attempts:2,updated_at:'2026-12-11T00:00:00Z',suggestion:{text:'Существующее правило',enabled:false}},onRule:noop,onOpen:noop});
 for(const label of ['Текст покупателя','Ответ продавца','Сверка отправки','Существующее правило','Открыть в правилах','Открыть отзыв','Требуется сверка с маркетплейсом'])assert(html.includes(label));
});
test('library metrics, populated progress and long cases fit all six workspace widths',{timeout:140000},t=>{
 const chrome=[process.env.CHROME_BIN,'/usr/bin/google-chrome','/usr/bin/google-chrome-stable','/usr/bin/chromium','/usr/bin/chromium-browser'].filter(Boolean).find(file=>fs.existsSync(file));
 if(!chrome){if(process.env.CI)assert.fail('Chromium is required for library layout regression');return t.skip('No local Chromium binary')}
 const imports=[...fs.readFileSync('app/page.tsx','utf8').matchAll(/import\s+['"]\.\/([^'"]+\.css)['"]/g)].map(m=>m[1]);
 const all=fs.readdirSync('app').filter(file=>file.endsWith('.css'));
 const styles=[...new Set(['style.css',...all.filter(file=>!imports.includes(file)),...imports])].filter(file=>file!=='experience.css').concat('experience.css').map(file=>fs.readFileSync(path.join('app',file),'utf8')).join('\n');
 const long='Очень длинное название товара и подробное объяснение покупателя '.repeat(12)+'X'.repeat(160);
 const fixture={...data,library:{unique_templates:123456789},job:{...data.job,checked:999999999,total:1234567890,stages:stages.map(stage=>({...stage,checked:12345678,total:98765432}))}};
 const body=render(ReplyLibraryOverview,{data:fixture,onTab:noop})+render(CaseCard,{item:{marketplace:'wb',rating:1,product:long,review_text:long,answer:long,status:'technical_attention',issues:[long],attempts:4,updated_at:'2026-12-11',suggestion:{text:long,enabled:true}},onRule:noop,onOpen:noop});
 const escape=s=>s.replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
 const frames=[1600,1280,1024,760,390,340].map(width=>'<iframe style="width:'+width+'px;height:850px;display:block;border:0" srcdoc="'+escape('<!doctype html><html data-motion="off"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>'+styles+'</style></head><body><div class="shell experience-shell"><aside class="sidebar"></aside><main class="main"><div class="body"><section class="reply-library">'+body+'</section></div></main></div></body></html>')+'"></iframe>').join('');
 const script=()=>{
  const errors=[],frames=document.querySelectorAll('iframe'),rect=node=>node.getBoundingClientRect();
  if(frames.length!==6)errors.push('Missing viewport fixtures');
  for(const frame of frames){
   const doc=frame.contentDocument,width=doc.documentElement.clientWidth,check=(ok,message)=>{if(!ok)errors.push(width+': '+message)};
   const library=doc.querySelector('.reply-library');
   if(!library){errors.push('Library fixture missing');continue}
   check(doc.documentElement.scrollWidth<=width+2,'document fits viewport');
   check(library.querySelectorAll('.library-metric').length===4,'four metrics');
   check(library.querySelectorAll('.library-market').length===3,'three marketplace cards');
   for(const node of library.querySelectorAll('.library-metric,.library-market,.library-scan,.library-case,.library-case-issues')){
    check(rect(node).left>=rect(library).left-2&&rect(node).right<=rect(library).right+2,'contained '+node.className);
    check(node.scrollWidth<=node.clientWidth+2,'no overflow '+node.className);
   }
   for(const header of library.querySelectorAll('header')){
    const bounds=rect(header);
    for(const child of header.querySelectorAll('h1,h2,h3,p,small,.library-state')){
     const r=rect(child);
     check(r.top>=bounds.top-2&&r.bottom<=bounds.bottom+2,'header contains text '+header.className);
    }
    const sibling=header.nextElementSibling;
    if(sibling)check(rect(sibling).top>=bounds.bottom-2,'header does not overlap following content '+header.className);
   }
   const extra=library.querySelector('.library-case-extra');extra.open=true;
   check(extra.scrollWidth<=extra.clientWidth+2,'long expanded answer wraps');
  }
  document.body.dataset.result=btoa(unescape(encodeURIComponent(JSON.stringify(errors))));document.body.replaceChildren();
 };
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wb-library-layout-'));
 try{
  const file=path.join(dir,'layout.html');
  fs.writeFileSync(file,'<!doctype html><meta charset="utf-8"><body>'+frames+'<script>window.addEventListener("load",()=>('+script.toString()+')())</script></body>');
  let output;
  for(let n=0;n<2;n++){try{output=execFileSync(chrome,['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--disable-background-networking','--user-data-dir='+path.join(dir,'profile-'+n),'--window-size=1600,1000','--virtual-time-budget=3000','--dump-dom','file://'+file],{encoding:'utf8',timeout:60000,killSignal:'SIGKILL',maxBuffer:20*1024*1024,stdio:['ignore','pipe','pipe']});break}catch(e){if(e.code!=='ETIMEDOUT'||n===1)throw e;t.diagnostic('Chromium timeout, retrying once')}}
  const result=output?.match(/data-result="([^"]+)"/);assert(result,'Browser did not report library geometry');assert.deepEqual(JSON.parse(Buffer.from(result[1],'base64').toString('utf8')),[]);
 }finally{fs.rmSync(dir,{recursive:true,force:true})}
});
