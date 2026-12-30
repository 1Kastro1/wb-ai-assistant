import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {createRequire} from 'node:module';
import {execFileSync} from 'node:child_process';
import os from 'node:os';
const require=createRequire(import.meta.url);
function component(file){
 const compiled=ts.transpileModule(fs.readFileSync(file,'utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const module={exports:{}};
 const localRequire=name=>name.endsWith('.css')?{}:!name.startsWith('.')?require(name):component([name,name+'.tsx',name+'.ts'].map(value=>path.resolve(path.dirname(file),value)).find(value=>fs.existsSync(value)));
 new Function('require','module','exports',compiled)(localRequire,module,module.exports);return module.exports;
}
const {default:List,ComplaintTable,ComplaintDetails,ComplaintDrawerFrame,ComplaintAutomationPanel,complaintQuery}=component(path.resolve('app/ReviewComplaintsList.tsx'));
const e=React.createElement,noop=()=>{};
const item={id:'local:1',product_id:'131257',product:'Лампа автомобильная H1 с очень длинным названием',image_url:'',rating:1,date:'2026-09-17T19:42:00Z',reason:'Нецензурная лексика',text:'Просьба проверить отзыв.',status:'pending'};
const detail={review:{...item,external_id:'wb-feedback-id',text:'Текст отзыва покупателя',seller_answer:'Ответ продавца покупателю'},reasons:{profanity:'Нецензурная лексика'},draft:{reason:'profanity',evidence:'',revision:1,text:item.text,status:'pending',updated_at:'2026-10-11T12:00:00Z'}};
test('complaints open on automatic drafts with search, filters and separate moderation views',()=>{
 const html=renderToStaticMarkup(e(List,{assistantEnabled:true}));
 assert.match(html,/aria-pressed="true">Черновики/);assert.match(html,/Ждут ответа/);
 assert.match(html,/Есть ответ/);assert.match(html,/Черновики/);
 assert.match(html,/Поиск по артикулам WB/);assert.match(html,/Фильтры/);
 assert.match(html,/локальные записи/i);assert.match(html,/Отправка и сверка статусов в кабинете WB/);
 assert.doesNotMatch(html,/131257|Просьба проверить/);
});
test('complaint filters are encoded in a server request before pagination',()=>{
 const p=new URLSearchParams(complaintQuery('resolved',' 131257 ',{reason:'profanity',rating:'1'},20));
 assert.deepEqual(Object.fromEntries(p),{status:'resolved',offset:'20',limit:'20',article:'131257',reason:'profanity',rating:'1'});
 assert.deepEqual(Object.fromEntries(new URLSearchParams(complaintQuery('draft','',{reason:'',rating:''},0))),{status:'draft',offset:'0',limit:'20'});
});
test('complaint row opens an accessible dialog and details distinguish review and moderation',()=>{
 const html=renderToStaticMarkup(e(ComplaintTable,{items:[item,{...item,id:'local:2',status:'approved'}],onOpen:noop}));
 assert.match(html,/aria-haspopup="dialog"/);assert.match(html,/Арт. WB: 131257/);assert.match(html,/aria-label="1 из 5"/);
 assert.match(html,/17\.09\.2026 в 22:42/);assert.match(html,/Одобрена/);
 const drawer=renderToStaticMarkup(e(ComplaintDrawerFrame,{onClose:noop},e(ComplaintDetails,{item,detail})));
 assert.match(drawer,/<dialog/);assert.match(drawer,/Закрыть жалобу/);assert.match(drawer,/Текст отзыва покупателя/);
 assert.match(drawer,/wb-feedback-id/);assert.match(drawer,/Ответ продавца покупателю/);
 assert.match(drawer,/Статус сохранён в ассистенте/);assert.match(drawer,/Решение модератора — в кабинете WB/);
 assert.doesNotMatch(drawer,/Жалоба отправлена автоматически/);
 const missing=renderToStaticMarkup(e(ComplaintDetails,{item,detail:{...detail,draft:null}}));
 assert.match(missing,/больше не найдена/);
});
test('complaint editor keeps saved values and hides duplicate cabinet action inside the drawer',()=>{
 const Editor=component(path.resolve('app/ReviewComplaint.tsx')).default;
 const html=renderToStaticMarkup(e(Editor,{reviewId:item.id,assistantEnabled:true,initial:detail}));
 assert.match(html,/Редактировать жалобу/);assert.match(html,/Нецензурная лексика/);
 assert.match(html,/Подготовить текст/);assert.match(html,/Копировать текст/);
 assert.match(html,/Сохранить изменения/);assert.match(html,/Статус по данным WB/);
 assert.match(html,/Просьба проверить отзыв/);assert.doesNotMatch(html,/seller\.wildberries\.ru/);
 assert.doesNotMatch(html,/<details[^>]*\bopen=""/);
});
test('complaints table and right drawer fit desktop and mobile screens in Chromium',{timeout:140000},t=>{
 const chrome=[process.env.CHROME_BIN,'/usr/bin/google-chrome','/usr/bin/google-chrome-stable','/usr/bin/chromium','/usr/bin/chromium-browser'].filter(Boolean).find(file=>fs.existsSync(file));
 if(!chrome){if(process.env.CI)assert.fail('Chromium is required for complaint layout regression');return t.skip('No local Chromium binary')}
 const imports=[...fs.readFileSync('app/page.tsx','utf8').matchAll(/import\s+['"]\.\/([^'"]+\.css)['"]/g)].map(m=>m[1]);
 const all=fs.readdirSync('app').filter(file=>file.endsWith('.css'));
 const styles=[...new Set(['style.css',...all.filter(file=>!imports.includes(file)),...imports])].filter(file=>file!=='experience.css').concat('experience.css').map(file=>fs.readFileSync(path.join('app',file),'utf8')).join('\n');
 const long='Очень длинное название и подробное описание '.repeat(15)+'X'.repeat(160);
 const fixture={...item,product:long,text:long,source:'automatic',auto_stale:true};
 const Editor=component(path.resolve('app/ReviewComplaint.tsx')).default;
 const autoPanel=renderToStaticMarkup(e(ComplaintAutomationPanel,{data:{supported:true,submission_supported:false,enabled:true,active:true,can_configure:true,running:true,checked:123456,prepared:12345,last_checked_at:'2026-12-11T00:00:00Z',reviewed_ai:123456,deferred_ai:17,model_note:'Дополнительная проверка отложена: локальная модель недоступна.',moderation:{approved:12345,rejected:999,source:'local'}},busy:false,error:'',onToggle:noop}));
 const body=autoPanel+renderToStaticMarkup(e(ComplaintTable,{items:[fixture],onOpen:noop}))+renderToStaticMarkup(e(ComplaintDrawerFrame,{onClose:noop},e(React.Fragment,null,e(ComplaintDetails,{item:fixture,detail:{...detail,review:{...detail.review,product:long,text:long},draft:{...detail.draft,text:long}}}),e(Editor,{reviewId:fixture.id,assistantEnabled:true,initial:detail}))));
 const escape=s=>s.replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
 const frames=[1600,1280,1024,760,390,340].map(width=>'<iframe style="width:'+width+'px;height:800px;border:0;display:block" srcdoc="'+escape('<!doctype html><html data-motion="off"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>'+styles+'</style></head><body><div class="shell experience-shell"><main class="main"><div class="body"><section class="review-complaints-list">'+body+'</section></div></main></div></body></html>')+'"></iframe>').join('');
 const script=()=>{
  const errors=[],rect=e=>e.getBoundingClientRect();
  const frames=document.querySelectorAll('iframe');if(frames.length!==6)errors.push('Missing viewport fixtures');
  for(const frame of frames){
   const doc=frame.contentDocument,width=doc.documentElement.clientWidth,check=(ok,label)=>{if(!ok)errors.push(width+': '+label)};
   const list=doc.querySelector('.review-complaints-list'),table=doc.querySelector('.review-complaints-scroll'),drawer=doc.querySelector('.complaint-drawer');
   if(!list||!table||!drawer){errors.push('Fixture missing');continue}
   check(table.scrollWidth<=table.clientWidth+2,'table has no horizontal overflow');
   const automation=list.querySelector('.complaint-automation'),box=rect(automation);
   check(automation.scrollWidth<=automation.clientWidth+2,'automation banner has no horizontal overflow');
   for(const node of automation.children){const r=rect(node);check(r.left>=box.left-2&&r.right<=box.right+2&&r.top>=box.top-2&&r.bottom<=box.bottom+2,'automation banner contains '+node.className)}
   check(doc.documentElement.scrollWidth<=width+2,'document has no horizontal overflow');
   // Exercise actual root scrollbar behavior instead of manually simulating it.
   const root=doc.documentElement,win=doc.defaultView;
   const beforeGutter=win.getComputedStyle(root).scrollbarGutter;
   const beforeOverflow=win.getComputedStyle(root).overflowY;
   const background=doc.createElement('div');background.style.height='1200px';list.append(background);
   check(root.scrollHeight>root.clientHeight,'background has real vertical scrolling');
   drawer.showModal();
   const modalWidth=root.clientWidth;
   check(win.getComputedStyle(root).scrollbarGutter==='auto','reserved root gutter released while open');
   check(win.getComputedStyle(root).overflowY==='hidden','background scroll locked while open');
   check(modalWidth===win.innerWidth,'full viewport available to drawer');
   const r=rect(drawer),content=drawer.querySelector('.complaint-drawer-body');
   check(doc.defaultView.getComputedStyle(drawer).position==='fixed','drawer uses fixed viewport positioning');
   check(doc.defaultView.getComputedStyle(drawer).animationName==='none','reduced motion is respected');
   check(Math.abs(r.right-modalWidth)<=2,'drawer is anchored to right '+r.right+'/'+modalWidth);
   check(r.left>=-2&&r.width<=Math.min(560,modalWidth)+2,'drawer fits viewport');
   check(Math.abs(r.top)<=2,'drawer is anchored to top');
   check(content.scrollWidth<=content.clientWidth+2,'drawer text wraps');
   check(rect(drawer.querySelector('.complaint-drawer-footer')).bottom<=frame.clientHeight+2,'drawer footer fits viewport');
   check(content.scrollHeight>content.clientHeight,'long content has internal scroll');
   const editor=drawer.querySelector('.complaint-edit-panel');
   check(Boolean(editor),'complaint editor remains available');
   if(editor){editor.open=true;check(editor.scrollWidth<=editor.clientWidth+2,'opened editor fits drawer');check(content.scrollWidth<=content.clientWidth+2,'editing does not cause horizontal overflow')}
   check(drawer.querySelectorAll('a[href="https://seller.wildberries.ru/"]').length===1,'one cabinet action in drawer');
   drawer.close();
   check(win.getComputedStyle(root).scrollbarGutter===beforeGutter,'root gutter restored on close');
   check(win.getComputedStyle(root).overflowY===beforeOverflow,'root overflow restored on close');
   background.remove();
  }
  document.body.dataset.result=btoa(unescape(encodeURIComponent(JSON.stringify(errors))));document.body.replaceChildren();
 };
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wb-complaint-layout-'));
 try{
  const file=path.join(dir,'layout.html');
  fs.writeFileSync(file,'<!doctype html><meta charset="utf-8"><body>'+frames+'<script>window.addEventListener("load",()=>('+script.toString()+')())</script></body>');
  let output;
  for(let n=0;n<2;n++){try{output=execFileSync(chrome,['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--disable-background-networking','--user-data-dir='+path.join(dir,'profile-'+n),'--window-size=1600,1000','--virtual-time-budget=3000','--dump-dom','file://'+file],{encoding:'utf8',timeout:60000,killSignal:'SIGKILL',maxBuffer:20*1024*1024,stdio:['ignore','pipe','pipe']});break}catch(e){if(e.code!=='ETIMEDOUT'||n===1)throw e;t.diagnostic('Chromium timeout, retrying once')}}
  const result=output?.match(/data-result="([^"]+)"/);assert(result,'Browser did not report complaint geometry');
  assert.deepEqual(JSON.parse(Buffer.from(result[1],'base64').toString('utf8')),[]);
 }finally{fs.rmSync(dir,{recursive:true,force:true})}
});

test('automatic drafts visibly distinguish preparation from actual moderation',()=>{
 const data={supported:true,submission_supported:false,enabled:true,active:true,can_configure:true,running:true,checked:400,prepared:3,last_checked_at:'2026-12-11T00:00:00Z'};
 const markup=renderToStaticMarkup(e(ComplaintAutomationPanel,{data,busy:false,error:'',onToggle:noop}));
 assert.match(markup,/Автоподготовка включена/);
 assert.match(markup,/Проверено: 400/);assert.match(markup,/Создано: 3/);
 assert.match(markup,/Черновики не считаются отправленными/);
 assert.match(markup,/Приостановить/);
 assert.doesNotMatch(renderToStaticMarkup(e(ComplaintAutomationPanel,{data:{...data,can_configure:false},busy:false,error:'',onToggle:noop})),/Приостановить/);
 const paused=renderToStaticMarkup(e(ComplaintAutomationPanel,{data:{...data,active:false,pause_reason:'Ассистент выключен'},busy:false,error:'',onToggle:noop}));
 assert.match(paused,/Ассистент выключен/);assert.doesNotMatch(paused,/Автоподготовка включена/);
 const row={...item,source:'automatic',status:'draft',auto_stale:true};
 const table=renderToStaticMarkup(e(ComplaintTable,{items:[row],onOpen:noop}));
 assert.match(table,/Автоматически/);assert.match(table,/Отзыв изменился/);
 const drawer=renderToStaticMarkup(e(ComplaintDetails,{item:row,detail:{...detail,draft:{...detail.draft,status:'draft',source:'automatic',auto_stale:true}}}));
 assert.match(drawer,/не отправлено в WB/);assert.match(drawer,/Покупатель изменил отзыв/);
});

test('two-model provenance, deferred checks and local moderation counts are distinct from WB receipts',()=>{
 const data={supported:true,submission_supported:false,enabled:true,active:true,can_configure:true,checked:400,prepared:3,reviewed_ai:5,deferred_ai:2,last_checked_at:'2026-12-11T00:00:00Z',model_note:'Локальная модель недоступна',moderation:{approved:7,rejected:2,source:'local'}};
 const html=renderToStaticMarkup(e(ComplaintAutomationPanel,{data,busy:false,error:'',onToggle:noop}));
 assert.match(html,/Проверено моделями: 5/);assert.match(html,/Отложено: 2/);
 assert.match(html,/Локальная модель недоступна/);
 assert.match(html,/Одобрено: <b>7<\/b>/);assert.match(html,/Отклонено: <b>2<\/b>/);
 assert.match(html,/не сверены по API WB/);
 const row={...item,source:'automatic',verification:'two_models',status:'draft'};
 assert.match(renderToStaticMarkup(e(ComplaintTable,{items:[row],onOpen:noop})),/Две модели/);
 const drawer=renderToStaticMarkup(e(ComplaintDetails,{item:row,detail:{...detail,draft:{...detail.draft,status:'draft',source:'automatic',verification:'two_models'}}}));
 assert.match(drawer,/проверено двумя моделями/);
 assert.match(drawer,/не отправлено в WB/);
});


test('complaint panel distinguishes an unstarted scan from actual processing',()=>{
 const data={supported:true,submission_supported:false,enabled:true,active:true,can_configure:true,running:true,scan_status:'queued',scan_attempts:0,checked:0,prepared:0};
 const render=value=>renderToStaticMarkup(e(ComplaintAutomationPanel,{data:value,busy:false,error:'',onToggle:noop}));
 const initial=render(data);
 assert.match(initial,/Ожидает первого запуска в очереди/);
 assert.match(initial,/Текущий проход: проверено 0 · создано 0/);
 assert.doesNotMatch(initial,/Проверка выполняется/);
 assert.match(render({...data,scan_status:'running',scan_attempts:1}),/Проверка выполняется/);
 assert.match(render({...data,scan_attempts:1}),/Ожидает следующей обработки в очереди/);
});


test('manual complaint handoff exposes copy actions without pretending to send or reconcile a complaint',()=>{
 const {default:Handoff,complaintCopyValues}=component(path.resolve('app/ComplaintHandoff.tsx'));
 const props={status:'draft',article:'131257',externalId:'wb-feedback-id',reason:'profanity',text:'Просим проверить наличие нарушения правил публикации отзывов.'};
 assert.deepEqual(complaintCopyValues(props),{article:props.article,externalId:props.externalId,text:props.text});
 for(const invalid of [{stale:true},{status:'pending'},{reason:''},{text:'коротко'},{text:'а'.repeat(1001)}]){
  assert.equal(complaintCopyValues({...props,...invalid}).text,'');
 }
 const ready=renderToStaticMarkup(e(Handoff,props));
 assert.match(ready,/Копировать артикул/);
 assert.match(ready,/Копировать ID отзыва/);
 assert.match(ready,/Копировать жалобу/);
 assert.match(ready,/Копирование не отправляет жалобу и не меняет её статус/);
 assert.doesNotMatch(ready,/disabled=""/);
 const stale=renderToStaticMarkup(e(Handoff,{...props,stale:true}));
 assert.match(stale,/disabled="">Копировать жалобу/);
 assert.match(stale,/Отзыв изменился: проверьте основание/);
 const resolved=renderToStaticMarkup(e(Handoff,{...props,status:'approved'}));
 assert.doesNotMatch(resolved,/Копировать жалобу/);
 assert.match(resolved,/Сверка жалобы в WB/);
 const drawer=renderToStaticMarkup(e(ComplaintDetails,{item,detail:{...detail,draft:{...detail.draft,status:'draft',evidence:'Проверяемое обстоятельство',text:props.text}}}));
 assert.match(drawer,/Подтверждённые обстоятельства/);
 assert.match(drawer,/Проверяемое обстоятельство/);
 assert.match(drawer,/Копировать жалобу/);
});


test('opt-in semantic screening shows separate candidates, local metrics and per-reason outcomes',()=>{
 const data={supported:true,submission_supported:false,enabled:true,active:true,can_configure:true,
  semantic_enabled:true,scan_breakdown:{exact:4,strict:2,semantic:1,rejected:3},last_model_elapsed_ms:2500,
  moderation:{approved:3,rejected:1,source:'local',by_reason:{unrelated:{approved:3,rejected:1}}}};
 const html=renderToStaticMarkup(e(ComplaintAutomationPanel,{data,busy:false,error:'',onToggle:noop,onSemanticToggle:noop}));
 assert.match(html,/Выключить смысловой отбор/);assert.match(html,/спорные черновики требуют ручной сверки/);
 assert.match(html,/строгие правила: 4/);assert.match(html,/смысловой отбор: 1/);
 assert.match(html,/отклонено моделями: 3/);assert.match(html,/Последняя модельная проверка: 2,5 с/);
 assert.match(html,/Не относится к товару: 3 одобрено · 1 отклонено/);
 assert.doesNotMatch(renderToStaticMarkup(e(ComplaintAutomationPanel,{data:{...data,can_configure:false},busy:false,error:'',onToggle:noop,onSemanticToggle:noop})),/Выключить смысловой отбор/);
 const row={...item,source:'automatic',verification:'semantic_two_models',status:'draft'};
 assert.match(renderToStaticMarkup(e(ComplaintTable,{items:[row],onOpen:noop})),/Требует ручной сверки/);
 const {default:Handoff,complaintCopyValues}=component(path.resolve('app/ComplaintHandoff.tsx'));
 const props={status:'draft',article:'1',externalId:'wb-id',reason:'unrelated',text:'Просим проверить наличие нарушения правил публикации отзывов.',requiresReview:true};
 assert.equal(complaintCopyValues(props).text,'');
 assert.equal(complaintCopyValues({...props,confirmed:true}).text,props.text);
 assert.equal(complaintCopyValues({...props,confirmed:true,stale:true}).text,'');
 const handoff=renderToStaticMarkup(e(Handoff,props));
 assert.match(handoff,/Я сверил полный отзыв/);assert.match(handoff,/disabled="">Копировать жалобу/);
});


test('fresh complaint scan shows separate last-slice counts rather than archive totals',()=>{
 const data={supported:true,submission_supported:false,enabled:true,active:true,checked:400,prepared:3,
  last_checked_at:'2026-12-11T00:00:00Z',
  recent_scan:{checked:17,prepared:2,reviewed_ai:1,deferred_ai:0,checked_at:'2026-12-11T01:00:00Z'}};
 const html=renderToStaticMarkup(e(ComplaintAutomationPanel,{data,busy:false,error:'',onToggle:noop}));
 assert.match(html,/Проверено: 400/);assert.match(html,/Создано: 3/);
 assert.match(html,/Последняя приоритетная порция/);
 assert.match(html,/17 проверено · 2 новых черновиков/);
 assert.match(html,/Отдельно от архивного прохода/);
 assert.doesNotMatch(renderToStaticMarkup(e(ComplaintAutomationPanel,{data:{...data,recent_scan:null},busy:false,error:'',onToggle:noop})),/Последняя приоритетная порция/);
});

test('already reported draft shows pending WB result without generation or another manual submission',()=>{
 const Editor=component(path.resolve('app/ReviewComplaint.tsx')).default;
 const reported={...detail,wb_reported:true,can_mark_hidden:true,draft:{...detail.draft,status:'wb_reported',source:'automatic',submitted:false}};
 const html=renderToStaticMarkup(e(ComplaintDetails,{item,detail:reported,onSaved:noop}));
 assert.match(html,/Жалоба уже подана — решение в WB/);
 assert.match(html,/скрытие отзыва не подтверждено/);
 assert.match(html,/Отзыв уже скрыт<\/button>/);
 assert.doesNotMatch(html,/Копировать жалобу|Ручная подача в WB/);
 const editor=renderToStaticMarkup(e(Editor,{reviewId:item.id,assistantEnabled:true,initial:reported}));
 assert.doesNotMatch(editor,/Подготовить текст|Копировать текст|Сохранить черновик/);
 assert.match(editor,/Отметить: одобрена/);
 assert.match(editor,/Отметить: отклонена/);
 const withoutDraft=renderToStaticMarkup(e(Editor,{reviewId:item.id,assistantEnabled:true,initial:{...reported,draft:null}}));
 assert.match(withoutDraft,/Повторно подавать её не нужно/);
 assert.doesNotMatch(withoutDraft,/Подготовить текст|Сохранить черновик|Отметить: одобрена/);
});

test('owner-hidden case stays in history with no new generation, copy or outcome claim',()=>{
 const Editor=component(path.resolve('app/ReviewComplaint.tsx')).default;
 const hidden={...detail,can_mark_hidden:true,draft:{...detail.draft,status:'owner_hidden',submitted:false}};
 const html=renderToStaticMarkup(e(ComplaintDetails,{item,detail:hidden,onSaved:noop}));
 assert.match(html,/Отзыв уже скрыт/);
 assert.match(html,/по отметке пользователя/);
 assert.match(html,/решение модератора через API WB не подтверждено/);
 assert.doesNotMatch(html,/Отзыв уже скрыт<\/button>|Копировать жалобу|Одобрена/);
 const editor=renderToStaticMarkup(e(Editor,{reviewId:item.id,assistantEnabled:true,initial:hidden}));
 assert.doesNotMatch(editor,/Подготовить текст|Копировать текст|Отметить: одобрена|Сохранить черновик/);
 const listing=renderToStaticMarkup(e(List,{assistantEnabled:true}));
 assert.match(listing,/Есть ответ \/ история/);
});

test('hidden action is visible only to authorized users with a saved active exact case',()=>{
 const {isHiddenConfirmationAvailable}=component(path.resolve('app/ReviewComplaint.tsx'));
 for(const status of ['draft','pending','wb_reported']){
  const candidate={...detail,draft:{...detail.draft,status}};
  const permitted=renderToStaticMarkup(e(ComplaintDetails,{item,detail:{...candidate,can_mark_hidden:true},onSaved:noop}));
  const denied=renderToStaticMarkup(e(ComplaintDetails,{item,detail:{...candidate,can_mark_hidden:false},onSaved:noop}));
  assert.match(permitted,/Отзыв уже скрыт<\/button>/);
  assert.doesNotMatch(denied,/Отзыв уже скрыт<\/button>/);
 }
 assert.equal(isHiddenConfirmationAvailable(null),false);
 for(const status of ['owner_hidden','approved','rejected'])assert.equal(isHiddenConfirmationAvailable({...detail.draft,status}),false);
});
