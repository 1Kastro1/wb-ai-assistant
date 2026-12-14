import {test} from 'node:test';
import assert from 'node:assert/strict';
import {scheduleValues,schedulePayload,autonomousReviewProfile} from '../app/automation-settings.mjs';
import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {createRequire} from 'node:module';
import {execFileSync} from 'node:child_process';
import os from 'node:os';
const require=createRequire(import.meta.url);
// CI browsers occasionally fail to start or finish even on a static page.
// Retry only an infrastructure timeout, never a geometry assertion or crash.
function browserLayoutOutput(chrome,dir,file,windowSize,t,{run=execFileSync,virtualTime=false}={}){
 const flags=['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-extensions','--disable-sync','--no-proxy-server','--window-size='+windowSize];
 if(virtualTime)flags.push('--virtual-time-budget=3000');
 for(let attempt=0;attempt<2;attempt++){
  const profile=path.join(dir,'profile-'+attempt);
  try{
   return run(chrome,[...flags,'--user-data-dir='+profile,'--dump-dom','file://'+file],{encoding:'utf8',timeout:60000,killSignal:'SIGKILL',maxBuffer:40*1024*1024,stdio:['ignore','pipe','pipe']});
  }catch(error){
   if(error.code!=='ETIMEDOUT'||attempt!==0)throw error;
   t.diagnostic('Chromium timed out after 60 seconds; retrying once with a fresh isolated profile.');
  }
 }
}
test('browser geometry runner retries a timeout only, with an isolated profile',()=>{
 const timeout=Object.assign(new Error('timeout'),{code:'ETIMEDOUT'}),profiles=[],diagnostics=[];
 const context={diagnostic:message=>diagnostics.push(message)};
 const output=browserLayoutOutput('chrome','/fixture','/fixture/layout.html','1700,1000',context,{run:(_chrome,args,options)=>{
  profiles.push(args.find(arg=>arg.startsWith('--user-data-dir=')));
  assert.equal(options.timeout,60000);
  assert.equal(options.killSignal,'SIGKILL');
  if(profiles.length===1)throw timeout;
  return '<html data-result="ok"/>';
 }});
 assert.equal(output,'<html data-result="ok"/>');
 assert.equal(profiles.length,2);
 assert.notEqual(profiles[0],profiles[1]);
 assert.equal(diagnostics.length,1);
 let calls=0;
 const crash=new Error('browser crashed');
 assert.throws(()=>browserLayoutOutput('chrome','/fixture','/fixture/layout.html','1700,1000',context,{run:()=>{calls++;throw crash}}),error=>error===crash);
 assert.equal(calls,1);
 calls=0;
 assert.throws(()=>browserLayoutOutput('chrome','/fixture','/fixture/layout.html','1700,1000',context,{run:()=>{calls++;throw timeout}}),error=>error===timeout);
 assert.equal(calls,2);
});
function component(file){
 const compiled=ts.transpileModule(fs.readFileSync(file,'utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const module={exports:{}};
 const localRequire=name=>name.endsWith('.css')?{}:!name.startsWith('.')?require(name):component([name,name+'.tsx',name+'.ts'].map(value=>path.resolve(path.dirname(file),value)).find(value=>fs.existsSync(value)));
 new Function('require','module','exports',compiled)(localRequire,module,module.exports);return module.exports;
}
test('workspace header keeps notification access without duplicate account and assistant buttons',()=>{
 const Topbar=component(path.resolve('app/WorkspaceTopbar.tsx')).default;
 const noop=()=>{};
 for(const owner of [true,false]){
  const markup=renderToStaticMarkup(React.createElement(Topbar,{page:'Главная',approver:owner,requestCount:0,registrationError:'',pending:0,assistantEnabled:true,owner,busy:false,unread:1,testMode:false,safeMode:false,modeKnown:true,realPublishEnabled:true,loggingOut:false,onTeam:noop,onApproval:noop,onAssistant:noop,onNotifications:noop,onLogout:noop}));
  assert.doesNotMatch(markup,/experience-motion-toggle|motion-label|Анимации интерфейса|Анимации вкл\.|Анимации выкл\./);
  assert.doesNotMatch(markup,/class="account-logout"|Ассистент включён|assistant-status/);
  assert.match(markup,/Уведомления: 1 непрочитанных/);
  assert.match(markup,/Рабочий режим/);
 }
});
test('legacy schedules preserve both groups and payload contains no hidden service settings',()=>{
 const values=scheduleValues({enabled:true,reviews_hours:4,questions_hours:8,drafts_hours:12,drafts_enabled:true});
 assert.deepEqual(schedulePayload(values),{reviews_hours:4,questions_hours:8,drafts_hours:12,question_drafts_hours:12,reviews_sync_enabled:true,questions_sync_enabled:true,drafts_enabled:true,question_drafts_enabled:false,drafts_all_history:false,autonomous_reviews:false,publication_enabled:false,publication_hours:1,publication_reviews:true,publication_questions:true,publication_low_ratings:false,publication_all_low_ratings:false,publication_markets:{wb:true,ozon:true,yandex:true}});
 assert.equal(scheduleValues({enabled:false,drafts_enabled:true}).drafts_enabled,false);
 const separate=schedulePayload({...values,reviews_sync_enabled:false,question_drafts_enabled:true,question_drafts_hours:2});
 assert.equal(separate.questions_sync_enabled,true);assert.equal(separate.question_drafts_hours,2);assert.equal(separate.drafts_hours,12);
});

test('complaints have independent, immediately saved per-WB-store switches in automation settings',()=>{
 const Panel=component(path.resolve('app/AutomationSettings.tsx')).default;
 const on={store_id:'wb-a',name:'Основной WB',enabled:true,active:true,can_configure:true,submission_supported:false};
 const off={store_id:'wb-b',name:'Второй WB',enabled:false,active:false,can_configure:true,submission_supported:false};
 const paused={...on,store_id:'wb-c',name:'Третий WB',active:false,pause_reason:'Ассистент выключен'};
 const render=(items,busy=false)=>renderToStaticMarkup(React.createElement(Panel,{schedule:{enabled:true,complaint_automation:items},busy,onSave:async()=>{},onComplaintToggle:async()=>{}}));
 const html=render([on,off,paused]);
 assert.match(html,/Автоматические жалобы/);
 assert.match(html,/Настройка сохраняется сразу/);
 assert.match(html,/Отправка через публичный API WB пока недоступна/);
 const cards=[...html.matchAll(/<div class="automation-complaint-store">([\s\S]*?)<\/label><\/div>/g)].map(match=>match[1]);
 assert.equal(cards.length,3);
 assert.match(cards[0],/Автоподготовка включена/);assert.match(cards[0],/checked=""/);assert.match(cards[0],/role="switch"/);
 assert.match(cards[1],/Выключена/);assert.doesNotMatch(cards[1],/checked=""/);
 assert.match(cards[2],/Ассистент выключен/);assert.match(cards[2],/checked=""/);assert.doesNotMatch(cards[2],/automation-complaint-state is-on/);
 assert.match(render([on],true),/role="switch"[^>]*disabled=""/);
 assert.match(render([]),/Добавьте магазин Wildberries/);
 assert.match(render(undefined),/Настройки жалоб пока недоступны/);
 assert.doesNotMatch(render(undefined),/role="switch"/);
 assert(!('complaint_automation' in schedulePayload(scheduleValues({enabled:true,complaint_automation:[on]}))));
});

test('intervals reject empty values, fractions and values outside one week',()=>{
 const values=scheduleValues({enabled:false});
 for(const key of ['reviews_hours','questions_hours','drafts_hours','question_drafts_hours','publication_hours'])for(const value of ['',0,169,1.5,'abc'])assert.throws(()=>schedulePayload({...values,[key]:value}));
 assert.equal(schedulePayload({...values,reviews_hours:'3'}).reviews_hours,3);
});
test('reviews and questions each have independent update and generation controls',()=>{
 const Panel=component(path.resolve('app/AutomationSettings.tsx')).default;
 const markup=renderToStaticMarkup(React.createElement(Panel,{schedule:{enabled:false},onSave:async()=>{}}));
 assert.equal((markup.match(/type="number"/g)||[]).length,5);
 assert.equal((markup.match(/type="checkbox"/g)||[]).length,9);
 assert.match(markup,/aria-label="Отзывы"/);assert.match(markup,/aria-label="Вопросы"/);
 assert.match(markup,/Обновление данных/);assert.match(markup,/Генерация ответов/);
 assert.match(markup,/даже если закрыть сайт/);assert.match(markup,/после вашего подтверждения/);
 assert.doesNotMatch(markup,/Минимальное качество|Каждые N дней|Резервная копия, каждые/);
});

 test('automatic publication requires an explicit switch and an answer type',()=>{
  const values=scheduleValues({enabled:true,publication_enabled:true,publication_hours:3});
  assert.equal(schedulePayload(values).publication_hours,3);
  assert.throws(()=>schedulePayload({...values,publication_reviews:false,publication_questions:false}),/Выберите ответы/);
  const Panel=component(path.resolve('app/AutomationSettings.tsx')).default;
  const html=renderToStaticMarkup(React.createElement(Panel,{schedule:{enabled:true,publication_enabled:false,publication_runtime:{available:true,stores:[{id:'a',provider:'wb',name:'WB',connected:true},{id:'b',provider:'ozon',name:'Ozon',connected:true},{id:'c',provider:'yandex',name:'Яндекс',connected:true}]}},onSave:async()=>{}}));
  assert.match(html,/Автоматическая выгрузка/);assert.match(html,/публиковаться покупателям автоматически/);
  assert.match(html,/Wildberries/);assert.match(html,/Ozon/);assert.match(html,/Яндекс Маркет/);
  assert.match(html,/Выгрузка выключена/);assert.match(html,/по Москве/);
 });

test('market switches keep their saved scope and communicate deferred saving',()=>{
 const saved={enabled:true,publication_enabled:true,publication_markets:{wb:true,ozon:false,yandex:true}};
 const values=scheduleValues(saved);
 assert.equal(schedulePayload(values).publication_markets.ozon,false);
 assert.deepEqual(scheduleValues({enabled:true}).publication_markets,{wb:true,ozon:true,yandex:true});
 const Panel=component(path.resolve('app/AutomationSettings.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Panel,{schedule:{...saved,publication_runtime:{available:true,stores:[{id:'wb',provider:'wb',name:'Мой WB',enabled:true,connected:true},{id:'oz',provider:'ozon',name:'Мой Ozon',enabled:false,connected:true},{id:'ya',provider:'yandex',name:'Мой Яндекс',enabled:true,connected:true}]}},onSave:async()=>{}}));
 assert.match(html,/aria-label="Автоматическая выгрузка: Wildberries"/);
 assert.match(html,/aria-label="Автоматическая выгрузка: Ozon"/);
 assert.match(html,/aria-label="Автоматическая выгрузка: Яндекс Маркет"/);
 assert.match(html,/Выключено для маркета/);assert.match(html,/применяются после сохранения/);
});

test('sidebar separates connection from publication and groups navigation',()=>{
 const Sidebar=component(path.resolve('app/AppSidebar.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Sidebar,{user:{display_name:'Владелец'},stores:{active:'wb',items:[{id:'wb',name:'Магазин',provider:'wb',connected:true,publication_state:'disabled'}]},page:'Главная',nav:[['','Главная'],['','История действий'],['','Память'],['','Настройки']],pending:0,unread:0,busy:false,onPage:()=>{},onStore:()=>{},onLogout:()=>{}}));
 assert.match(html,/API подключён/);assert.match(html,/Выгрузка выключена/);
 assert.match(html,/КОНТРОЛЬ/);assert.match(html,/УПРАВЛЕНИЕ/);assert.match(html,/aria-current="page"/);
});

 test('low ratings are opt-in and valid as the only publication scope',()=>{
 const values=scheduleValues({enabled:true,publication_enabled:true});
 assert.equal(values.publication_low_ratings,false);
 assert.equal(schedulePayload({...values,publication_reviews:false,publication_questions:false,publication_low_ratings:true}).publication_low_ratings,true);
 const Header=component(path.resolve('app/SettingsHeader.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Header,{active:'automation',onChange:()=>{},owner:true}));
 assert.equal((html.match(/aria-current="page"/g)||[]).length,1);
 const member=renderToStaticMarkup(React.createElement(Header,{active:'answers',onChange:()=>{},owner:false}));
 assert.doesNotMatch(member,/Безопасность|Автоматизация|Команда/);
});

 test('all verified low-rating replies require a separate persisted choice',()=>{
 const values=scheduleValues({enabled:true,publication_low_ratings:true});
 assert.equal(values.publication_all_low_ratings,false);
 assert.equal(schedulePayload({...values,publication_all_low_ratings:true}).publication_all_low_ratings,true);
 const Panel=component(path.resolve('app/AutomationSettings.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Panel,{schedule:{enabled:true,publication_low_ratings:true,publication_all_low_ratings:true},onSave:async()=>{}}));
 assert.match(html,/Режим отправки отзывов 1–3★/);
 assert.match(html,/Все ответы, прошедшие проверку/);
 assert.match(html,/Опасные ситуации остаются для личной проверки/);
 });

test('autonomous review profile explicitly selects all ratings and retains question settings',()=>{
 const old=scheduleValues({enabled:true,questions_sync_enabled:false,question_drafts_enabled:false,publication_questions:false,reviews_hours:4});
 const selected=autonomousReviewProfile(old),payload=schedulePayload(selected);
 assert.equal(payload.autonomous_reviews,true);
 for(const key of ['reviews_sync_enabled','drafts_enabled','drafts_all_history','publication_enabled','publication_reviews','publication_low_ratings','publication_all_low_ratings'])assert.equal(payload[key],true);
 for(const key of ['questions_sync_enabled','question_drafts_enabled','publication_questions'])assert.equal(payload[key],old[key]);
 assert.equal(payload.reviews_hours,4);
 assert.equal(old.autonomous_reviews,false);
});


test('compact automation keeps every schedule field reachable without saving on render',()=>{
 const Panel=component(path.resolve('app/AutomationSettings.tsx')).default;
 const schedule={enabled:true,autonomous_reviews:true,reviews_sync_enabled:true,questions_sync_enabled:false,
  drafts_enabled:true,question_drafts_enabled:true,drafts_all_history:true,reviews_hours:4,questions_hours:8,
  drafts_hours:12,question_drafts_hours:2,publication_enabled:true,publication_hours:3,
  publication_low_ratings:true,publication_all_low_ratings:true,publication_questions:false,
  publication_markets:{wb:true,ozon:false,yandex:true},
  publication_runtime:{available:true,stores:[{id:'one',provider:'wb',name:'Первый WB',connected:true},{id:'two',provider:'wb',name:'Второй WB',connected:true},{id:'oz',provider:'ozon',name:'Ozon',connected:true}]}};
 const original=structuredClone(schedule);
 const markup=renderToStaticMarkup(React.createElement(Panel,{schedule,onSave:async()=>{throw Error('Must not save on render')}}));
 assert.deepEqual(schedule,original);
 assert.match(markup,/aria-pressed="true"[^>]*>Автономно/);
 assert.match(markup,/Расписание и история/);
 assert.match(markup,/Параметры отправки/);
 assert.match(markup,/Состояние магазинов/);
 assert.doesNotMatch(markup,/<details[^>]*\sopen(?:[\s=>]|$)/);
 assert.equal((markup.match(/type="number"/g)||[]).length,5);
 assert.equal((markup.match(/aria-label="Автоматическая выгрузка: Wildberries"/g)||[]).length,1);
 assert.match(markup,/Подключено: 2 из 2/);
 assert.match(markup,/Первый WB/);
 assert.match(markup,/Второй WB/);
 assert.match(markup,/Отзывы: каждые 4 ч\./);
 assert.match(markup,/Вопросы: выкл\./);
 assert.match(markup,/Выключено для маркета/);
 assert.match(markup,/type="submit" disabled=""[^>]*>Сохранить расписание/);
 assert.match(markup,/Опасные ситуации остаются для личной проверки/);
});

test('each settings tab has one active item and member navigation stays restricted',()=>{
 const Header=component(path.resolve('app/SettingsHeader.tsx')).default;
 for(const active of ['connections','answers','automation','notifications','team','security']){
  const markup=renderToStaticMarkup(React.createElement(Header,{active,onChange:()=>{},owner:true,dirty:true,store:'Мой магазин'}));
  assert.equal((markup.match(/aria-current="page"/g)||[]).length,1);
  assert.equal((markup.match(/<button /g)||[]).length,6);
  assert.doesNotMatch(markup,/<header\b/);
  assert.match(markup,/Есть изменения/);
 }
 const markup=renderToStaticMarkup(React.createElement(Header,{active:'connections',onChange:()=>{},owner:false,store:'Мой магазин'}));
 assert.equal((markup.match(/<button /g)||[]).length,2);
 assert.match(markup,/Мой магазин/);
 assert.doesNotMatch(markup,/Автоматизация|Команда и доступ|Система/);
});


// The real component markup and application styles are measured by Chromium.
// Content widths also cover the desktop sidebar-open/collapsed case.
test('settings header, account forms and synchronization remain aligned in a browser', {timeout:180000}, t=>{
 const chrome=[process.env.CHROME_BIN,'/usr/bin/google-chrome','/usr/bin/google-chrome-stable','/usr/bin/chromium','/usr/bin/chromium-browser'].filter(Boolean).find(file=>fs.existsSync(file));
 if(!chrome){
  if(process.env.CI)assert.fail('Chromium is required for settings geometry regression');
  return t.skip('No local Chromium binary');
 }
 const Header=component(path.resolve('app/SettingsHeader.tsx')).default;
 const Connection=component(path.resolve('app/MarketplaceConnection.tsx')).default;
 const AddStore=component(path.resolve('app/AddStorePanel.tsx')).default;
 const Automation=component(path.resolve('app/AutomationSettings.tsx')).default;
 const e=React.createElement,noop=()=>{};
 const store={id:'fixture-ozon',name:'Мой Ozon',provider:'ozon',config:{client_id:'12345'}};
 const add=e(AddStore,{provider:'wb',name:'',busy:false,onProvider:noop,onName:noop,onAdd:noop});
 const queued={tone:'working',state:'queued',progress:0};
 const connection=e(Connection,{store,stores:{items:[store]},name:'Ozon',connected:true,owner:true,canManage:true,busy:false,token:'',config:{},setToken:noop,setConfig:noop,status:{state:'idle'},onSelect:noop,onSave:noop,onTest:noop,onSync:noop,productSync:{tone:'success',count:78472,title:'11.12.2026, 01:34:01'},reviewSync:queued,questionSync:queued,addStore:add});
 const schedule={complaint_automation:[{store_id:'wb-main',name:'Основной магазин WB '+('Очень длинное название '.repeat(5)),enabled:true,active:true,can_configure:true,submission_supported:false},{store_id:'wb-second',name:'Второй магазин WB '+('X'.repeat(120)),enabled:true,active:false,pause_reason:'Расписание автоматизации на паузе',can_configure:true,submission_supported:false}],enabled:true,autonomous_reviews:true,drafts_enabled:true,publication_enabled:true,publication_low_ratings:true,publication_all_low_ratings:true,publication_runtime:{available:true,stores:[{id:'a',provider:'wb',name:'Wildberries',connected:true},{id:'b',provider:'ozon',name:'Ozon',connected:true},{id:'c',provider:'yandex',name:'Яндекс Маркет',connected:true}]}};
 const markup=[];
 for(const width of [1320,900,520,340]){
  for(const tab of ['connections','answers','automation','notifications','team','security']){
   const header=renderToStaticMarkup(e(Header,{active:tab,onChange:noop,owner:true,store:'Мой Ozon',dirty:false}));
   const body=tab==='connections'?renderToStaticMarkup(connection):tab==='automation'?renderToStaticMarkup(e(Automation,{schedule,onSave:async()=>{},onComplaintToggle:async()=>{}})):'';
   markup.push('<div class="shell" style="display:block;width:'+width+'px;min-height:0;margin:0;padding:0"><main class="main" style="margin:0;width:100%;padding:0"><div class="body" data-settings-tab="'+tab+'" style="width:100%;margin:0;padding:0"><section class="settings-workspace" data-section="'+tab+'" data-width="'+width+'">'+header+body+'</section></div></main></div>');
  }
 }
 const page=fs.readFileSync('app/page.tsx','utf8');
 const imports=[...page.matchAll(/import\s+['"]\.\/([^'"]+\.css)['"]/g)].map(match=>match[1]);
 const styles=[...new Set(['style.css',...imports,...fs.readdirSync('app').filter(file=>file.endsWith('.css'))])].map(file=>fs.readFileSync(path.join('app',file),'utf8')).join('\n');
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wb-settings-layout-'));
 try{
  const file=path.join(dir,'layout.html');
  const script=()=>{
   const errors=[];
   const rect=node=>node.getBoundingClientRect();
   const close=(a,b)=>Math.abs(a-b)<=2;
   function check(ok,label){if(!ok)errors.push(label)}
   const sections=document.querySelectorAll('.settings-workspace[data-width]');
   check(sections.length===24,'all 24 settings fixtures must render');
   for(const section of sections){
    const width=Number(section.dataset.width),tab=section.dataset.section,context=width+' '+tab+': ';
    const header=section.querySelector('.settings-overview'),intro=rect(header.querySelector('.settings-intro')),nav=rect(header.querySelector('.settings-navigation')),scope=rect(header.querySelector('.settings-context')),outer=rect(section);
    check(getComputedStyle(header).display==='grid',context+'header must be a vertical grid');
    check(nav.top>=intro.bottom+8,context+'navigation below heading');
    check(scope.top>=nav.bottom+8,context+'context below navigation');
    check(close(nav.left,outer.left)&&close(nav.right,outer.right),context+'navigation full width');
    const buttons=[...header.querySelectorAll('.settings-navigation button')].map(rect);
    const columns=width>1030?6:width>580?3:2;
    check(buttons.filter(button=>close(button.top,buttons[0].top)).length===columns,context+'correct number of columns');
    check(buttons.every(button=>close(button.width,buttons[0].width)&&close(button.height,buttons[0].height)),context+'equal tab sizes');
    check(buttons.every(button=>button.left>=nav.left-1&&button.right<=nav.right+1),context+'tabs contained');
    check(section.scrollWidth<=section.clientWidth+2,context+'no horizontal overflow');
    if(tab==='automation'){
     const complaints=section.querySelector('.automation-complaint-controls'),bounds=rect(complaints);
     const stores=[...complaints.querySelectorAll('.automation-complaint-store')];
     check(stores.length===2,context+' both WB complaint switches visible');
     check(close(bounds.left,outer.left)&&close(bounds.right,outer.right),context+' complaint settings align with workspace');
     check(complaints.scrollWidth<=complaints.clientWidth+2,context+' complaint settings fit');
     for(const store of stores){
      const card=rect(store),copy=rect(store.querySelector('.automation-complaint-store-copy')),toggle=rect(store.querySelector('.automation-toggle'));
      check(card.left>=bounds.left-2&&card.right<=bounds.right+2,context+' store contained');
      check(copy.right<=toggle.left+2&&toggle.right<=card.right+2,context+' complaint switch does not overlap name');
      check(store.scrollWidth<=store.clientWidth+2,context+' long store name wraps');
     }
    }
    if(tab==='connections'){
     const grid=section.querySelector('.connection-grid'),panels=[...grid.querySelectorAll(':scope > .connection-panel')],p=panels.map(rect),sync=rect(section.querySelector('.marketplace-sync'));
     check(panels.length===2,context+'both connection cards');
     check(close(sync.left,outer.left)&&close(sync.right,outer.right),context+'full-width synchronization');
     check(sync.top>=Math.max(...p.map(r=>r.bottom))+10,context+'sync below both cards');
     const syncCards=[...section.querySelectorAll('.marketplace-sync-card')],cards=syncCards.map(rect);
     if(width>760){
      check(close(p[0].top,p[1].top)&&close(p[0].bottom,p[1].bottom)&&close(p[0].width,p[1].width),context+'equal account card geometry');
      const fields=panels.map(panel=>[...panel.querySelectorAll('.connection-fields input,.connection-fields select')].map(rect));
      check(fields[0].length===2&&fields[1].length===2&&fields[0].every((field,index)=>close(field.top,fields[1][index].top)&&close(field.height,fields[1][index].height)),context+'form field alignment');
      check(cards.every(card=>close(card.top,cards[0].top)&&close(card.bottom,cards[0].bottom)&&close(card.width,cards[0].width)),context+'equal synchronization cards');
      const controls=syncCards.map(card=>rect(card.querySelector('.sync-card-button')));
      check(controls.every(control=>close(control.top,controls[0].top)&&close(control.bottom,controls[0].bottom)),context+'sync buttons aligned');
     }else{
      check(p[1].top>=p[0].bottom+10&&p.every(r=>close(r.width,outer.width)),context+'account cards stack');
      check(cards.slice(1).every((card,i)=>card.top>=cards[i].bottom+8),context+'sync cards stack');
     }
    }
   }
   document.body.dataset.layoutResult=btoa(unescape(encodeURIComponent(JSON.stringify(errors))));
   document.body.replaceChildren();
  };
  fs.writeFileSync(file,'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>'+styles+'\n*{animation:none!important;transition:none!important}</style></head><body>'+markup.join('')+'<script>('+script.toString()+')()</script></body></html>');
  const output=browserLayoutOutput(chrome,dir,file,'1600,1000',t);
  const result=output.match(/data-layout-result="([^"]+)"/);
  assert(result,'Browser did not report layout results');
  assert.deepEqual(JSON.parse(Buffer.from(result[1],'base64').toString('utf8')),[]);
 }finally{fs.rmSync(dir,{recursive:true,force:true})}
});


// Browser layout fixtures use actual React components and the application CSS.
// Each iframe has its own viewport, so viewport AND content queries are exercised.
// These are isolated synthetic records, not data retrieved from any shop.
test('redesigned workspace stays inside the viewport with real controls and long records', {timeout:180000}, t=>{
 const chrome=[process.env.CHROME_BIN,'/usr/bin/google-chrome','/usr/bin/google-chrome-stable','/usr/bin/chromium','/usr/bin/chromium-browser'].filter(Boolean).find(file=>fs.existsSync(file));
 if(!chrome){if(process.env.CI)assert.fail('Chromium is required for workspace geometry regression');return t.skip('No local Chromium binary')}
 const e=React.createElement,noop=()=>{},asyncNoop=async()=>{},load=name=>component(path.resolve('app/'+name+'.tsx')).default;
 const Sidebar=load('AppSidebar'),Topbar=load('WorkspaceTopbar'),Welcome=load('HomeWelcome'),Incoming=component(path.resolve('app/HomeIncoming.tsx')).IncomingActivityView,Server=load('OperationsCenter');
 const ReviewHeader=load('ReviewHeader'),Review=load('ReviewCard'),Question=load('QuestionCard'),ProductLibrary=load('ProductLibrary'),Overview=load('MarketplaceOverview');
 const AnalyticsSummary=load('AnalyticsStoreSummary'),Feedback=load('ProductFeedbackInsights');
 const {QuestionFilters,FeedbackActions}=component(path.resolve('app/FeedbackControls.tsx'));
 const Batch=load('BatchDraftPanel'),AnswerTabs=load('ReviewAnswerTabs'),Filters=load('ReviewFilters');
 const Header=load('SettingsHeader'),Automation=load('AutomationSettings'),Connection=load('MarketplaceConnection'),AddStore=load('AddStorePanel');
 const Notifications=load('NotificationInbox'),Rules=load('MemoryRules'),History=load('ActivityHistory'),Library=load('ReplyLibraryStatus'),Team=load('TeamAccess'),Skills=load('AiSkills');
 const render=(C,props={})=>renderToStaticMarkup(e(C,props));
 const stamp='2026-12-11T09:00:00Z',long='Очень длинное название товара с уточнениями о совместимости и характеристиках';
 const stores=['wb','ozon','yandex'].map((provider,i)=>({id:provider,name:['Основной магазин','Мой Ozon','Магазин Яндекс Маркета'][i],provider,connected:true,publication_state:'enabled',can_operate:true}));
 const user={role:'owner',username:'owner',display_name:'Владелец рабочего пространства'};
 const nav=['Главная','Ассистент','Отзывы','Вопросы','Товары','Аналитика','Сторнирование штрафов','История действий','Уведомления','Память','Библиотека ответов','AI Skills','Настройки'].map(name=>[name,name]);
 const product={id:'123456789012345678901',name:long,brand:'Производитель',marketplace:'wb',category:'Автотовары',facts:[]};
 const review={id:'r',product,product_id:product.id,marketplace:'wb',text:long+' '+long,rating:2,created_at:stamp,risk:'NORMAL',is_answered:false};
 const controls={checked:false,toggle:noop,busy:false,assistantEnabled:true,canManage:true,generating:false,generationError:'',generate:noop,save:asyncNoop,feedback:noop,publish:asyncNoop,storageKey:'fixture'};
 const counts={reviews:78472,reviews_unanswered:1234,reviews_negative:901,reviews_answered:77238,reviews_drafts:438,questions:251,questions_unanswered:79,questions_answered:172,questions_drafts:32};
 const server={scope:'all',observed_at:stamp,running_jobs:1,automation_enabled:true,market_processes:stores.map(store=>({...store,counts:{unanswered:12345,ready:14829,published_today:102,personal:399,negative_published_today:17},queued_approvals:12})),tasks:[]};
 const schedule={complaint_automation:[{store_id:'wb-main',name:'Основной магазин WB '+('Очень длинное название '.repeat(5)),enabled:true,active:true,can_configure:true,submission_supported:false},{store_id:'wb-second',name:'Второй магазин WB '+('X'.repeat(120)),enabled:true,active:false,pause_reason:'Расписание автоматизации на паузе',can_configure:true,submission_supported:false}],enabled:true,autonomous_reviews:true,drafts_enabled:true,publication_enabled:true,publication_low_ratings:true,publication_all_low_ratings:true,publication_runtime:{available:true,stores}};
 const connection=render(Connection,{store:{...stores[1],config:{client_id:'12345'}},stores:{items:stores},name:'Ozon',connected:true,owner:true,canManage:true,busy:false,token:'',config:{},setToken:noop,setConfig:noop,status:{state:'idle'},onSelect:noop,onSave:noop,onTest:noop,onSync:noop,productSync:{tone:'success',count:78472,title:'11.12.2026, 01:34:01'},reviewSync:{tone:'working',state:'queued'},questionSync:{tone:'working',state:'queued'},addStore:e(AddStore,{provider:'wb',name:'',busy:false,onProvider:noop,onName:noop,onAdd:noop})});
 const settings=(tab,body='')=>'<section class="settings-workspace" data-section="'+tab+'">'+render(Header,{active:tab,onChange:noop,owner:true,store:'Мой Ozon',dirty:false})+body+'</section>';
 const activityStores=stores.map((store,index)=>({...store,name:store.name+' · '+long,reviews:123456*(index+1),questions:1234*(index+1)}));
 const activity={period:'today',buckets:Array.from({length:24},(_,i)=>({start:new Date(Date.parse('2026-12-11T00:00:00Z')+i*3600000).toISOString(),reviews:12345+i*100,questions:i*10})),totals:{reviews:740736,questions:7404},stores:activityStores,updated_at:stamp};
 const activityProps={period:'today',mode:'incoming',data:activity,displayStores:activityStores,busy:false,error:false,onPeriod:noop,onMode:noop,onRetry:noop,onOpenStore:noop};
 const loadedActivity=render(Incoming,activityProps);
 const loadingActivity=render(Incoming,{...activityProps,mode:'answered',period:'week',data:null});
 const failedActivity=render(Incoming,{...activityProps,mode:'answered',period:'week',data:null,error:true});
 assert.match(loadedActivity,/class="incoming-plot"/);
 assert.equal((loadedActivity.match(/class="incoming-market"/g)||[]).length,3);
 assert.doesNotMatch(loadedActivity,/aria-busy="true"/);
 assert.equal((loadingActivity.match(/disabled=""/g)||[]).length,6);
 assert.equal((failedActivity.match(/disabled=""/g)||[]).length,6);
 assert.match(failedActivity,/График временно недоступен/);
 assert.doesNotMatch(loadingActivity,/740736|123456|class="incoming-plot"/);
 const home='<section class="home-dashboard">'+render(Welcome,{busy:false,onRefresh:async()=>true})+loadedActivity+render(Server,{initial:server,allMarkets:true,onConnections:noop,onAttention:noop})+'</section>';
 const homeLoading='<section class="home-dashboard">'+loadingActivity+'</section>';
 const homeError='<section class="home-dashboard">'+failedActivity+'</section>';
 const feedbackActions={count:0,eligible:2,canManage:true,busy:false,canGenerate:true,onSelect:noop,onClear:noop,onGenerate:noop};
 const batch={id:'batch',status:'running',kind:'drafts',result:{account_id:'wb',total:123456,processed:34567,attention:23,current_reviews:[]}};
 const reviewPage='<section class="reviews-workspace">'+render(ReviewHeader,{automation:{enabled:true,state:'running'},count:2,total:78472,publicationState:'enabled'})+'<div class="reviews-filter-bar">'+render(AnswerTabs,{value:'unanswered',busy:false,onChange:noop})+'<div class="toolbar review-search-toolbar"><input value="Длинный поисковый запрос"/>'+render(Filters,{value:{ratings:['1','2','3'],text:['with_text'],answers:['unanswered'],drafts:[],manual:false,technical:false,product:null,brands:[long],categories:[]},scope:'fixture',busy:false,onApply:noop})+'<button class="action-button">Найти</button></div></div>'+render(FeedbackActions,feedbackActions)+render(Batch,{job:batch,onCancel:noop,onReview:noop,publicationState:'enabled'})+'<div class="review-list">'+render(Review,{...controls,review,automatic:true})+render(Review,{...controls,review:{...review,id:'r2',rating:5},generating:true,automatic:true})+'</div></section>';
 const questionPage='<section class="questions-workspace">'+render(ReviewHeader,{kind:'questions',automation:{enabled:true,state:'running'},count:1,total:123456,publicationState:'enabled'})+render(QuestionFilters,{stats:{total:123456,unanswered:98765,drafts:12345,answered:24691},value:'draft',query:'',topic:'',busy:false,onChange:noop,onQuery:noop,onTopic:noop,onSearch:async()=>true})+render(FeedbackActions,{...feedbackActions,count:1})+render(Batch,{kind:'questions',job:{...batch,kind:'question_drafts',result:{processed:1}},onCancel:noop,onReview:noop,publicationState:'enabled'})+'<div class="review-list">'+render(Question,{...controls,question:{...review,id:'q',marketplace:'ozon_question',question_type:'Совместимость'},generating:true,automatic:true})+'</div></section>';
 const analyticsStats={period_days:30,total:78472,unanswered:1234,negative:901,published:77238,average:4.89,rating_distribution:{1:321,2:280,3:300,4:4571,5:73000},negative_topics:{'запах':200,'упаков':157,'совместим':97},problem_products:[{id:product.id,name:long+' '+long,brand:long,negative:1234,average:2,total:74839}]};
 const analytics='<section class="home-analytics analytics-workspace">'+render(Overview,{overview:{days:30,totals:counts,stores:stores.map(store=>({...store,name:store.name+' '+long,...counts}))},activeId:'wb',days:30,busy:false,onPeriod:noop,onSelect:noop})+render(AnalyticsSummary,{name:long,stats:analyticsStats,quality:{period_days:30,store_id:'wb',scored:12345,passed:12000,average_score:97.8},days:30,storeId:'wb'})+render(Feedback,{stats:analyticsStats,storeId:'wb',onAttention:noop,onReviews:noop})+'</section>';
 const pages=[
  ['Главная',home],['Главная',homeLoading],['Главная',homeError],['Аналитика',analytics],
  ['Отзывы',reviewPage],['Вопросы',questionPage],
  ['Товары','<section class="products-workspace"><h1>Товары</h1>'+render(ProductLibrary,{products:[product],renderCard:()=>null,onFilter:noop})+'</section>'],
  ['История действий',render(History,{owner:true})],['Уведомления',render(Notifications,{data:{active_count:2,unread:2,items:[{id:'n',store_id:'wb',title:'Ошибка синхронизации',message:long+' '+long,kind:'incident:job:reviews',severity:'error',created_at:stamp,read:false},{id:'n2',store_id:'ozon',title:'Проверка ответов не завершена',message:long,kind:'incident:job:drafts',severity:'warning',created_at:stamp,read:false}],history:[]},stores:stores.map(store=>({...store,name:store.name+' '+long})),busy:false,onConnections:noop,onAutomation:noop,onHome:noop})],
  ['Память',render(Rules,{items:[],products:[product],owner:true,onRefresh:asyncNoop,onPropose:asyncNoop,onDelete:noop})],
  ['Библиотека ответов',render(Library,{})],['AI Skills',render(Skills,{})],
  ['Настройки',settings('connections',connection)],['Настройки',settings('automation',render(Automation,{schedule,onSave:asyncNoop,onComplaintToggle:asyncNoop}))],
  ['Настройки',settings('team',render(Team,{users:[{...user,id:'o',enabled:true},{id:'m',role:'member',username:'manager',display_name:'Менеджер с длинным именем',position:'Менеджер Яндекс Маркет',enabled:true}],requests:[],approver:true,busy:false,error:'',onRefresh:noop,onDecision:noop,onDelete:noop,onToggle:noop,onPosition:noop,onReset:noop,onAccess:noop}))]
 ];
 const shell=(page,body,collapsed=false)=>{
  let sidebar=render(Sidebar,{user,stores:{active:'wb',items:stores},page,nav,pending:12,unread:128,busy:false,onPage:noop,onStore:noop,onLogout:noop});
  if(collapsed)sidebar=sidebar.replace(/class="sidebar\s*"/,'class="sidebar is-collapsed"');
  const top=render(Topbar,{page,approver:true,requestCount:123,registrationError:'',pending:12,assistantEnabled:true,owner:true,busy:false,unread:128,testMode:true,safeMode:true,modeKnown:true,realPublishEnabled:true,loggingOut:false,onTeam:noop,onApproval:noop,onAssistant:noop,onNotifications:noop,onLogout:noop});
  return '<div class="shell experience-shell" data-fixture="'+page+(collapsed?' collapsed':'')+'">'+sidebar+'<main class="main">'+top+'<div class="body">'+body+'</div></main></div>';
 };
 const page=fs.readFileSync('app/page.tsx','utf8'),imports=[...page.matchAll(/import\s+['"]\.\/([^'"]+\.css)['"]/g)].map(match=>match[1]);
 const all=fs.readdirSync('app').filter(file=>file.endsWith('.css'));
 const styles=[...new Set(['style.css',...all.filter(file=>!imports.includes(file)),...imports])].filter(file=>file!=='experience.css').concat('experience.css').map(file=>fs.readFileSync(path.join('app',file),'utf8')).join('\n');
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wb-workspace-geometry-'));
 try{
  const escape=value=>value.replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  const frames=[1600,1280,1024,760,390,340].map(width=>{
   const body=pages.map(([name,body])=>shell(name,body)).join('')+shell('Главная',home,true)+shell('Настройки',settings('connections',connection),true);
   const html='<!doctype html><html lang="ru" data-motion="off"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>'+styles+'</style></head><body>'+body+'</body></html>';
   return '<iframe title="Fixture '+width+'" style="display:block;width:'+width+'px;height:900px;border:0" srcdoc="'+escape(html)+'"></iframe>';
  }).join('');
  const script=()=>{
   const errors=[],rect=node=>node.getBoundingClientRect(),inside=(child,parent)=>child.left>=parent.left-2&&child.right<=parent.right+2;
   const frames=document.querySelectorAll('iframe');
   if(frames.length!==6)errors.push('All six viewport fixtures are required');
   for(const frame of frames){
    const doc=frame.contentDocument;
    if(!doc?.documentElement){errors.push(frame.title+': frame unavailable');continue}
    const width=doc.documentElement.clientWidth;
    const check=(ok,message)=>{if(!ok)errors.push(width+': '+message)};
    const shells=doc.querySelectorAll('.experience-shell');
    check(shells.length===17,'all 17 page/state fixtures must render');
    for(const shell of shells){
     const label=shell.dataset.fixture,main=shell.querySelector(':scope>.main'),sidebar=shell.querySelector(':scope>.sidebar'),body=main.querySelector('.body'),top=main.querySelector('.experience-topbar');
     check(inside(rect(main),rect(shell)),label+' main contained');
     check(inside(rect(sidebar),rect(shell)),label+' sidebar contained');
     check(width>900?rect(sidebar).right<=rect(main).left+2:rect(sidebar).bottom<=rect(main).top+2,label+' sidebar and main do not overlap');
     check(body.scrollWidth<=body.clientWidth+2,label+' body horizontal overflow '+body.scrollWidth+'/'+body.clientWidth);
     const coming=sidebar.querySelector('button[data-coming-soon]'),slot=coming?.querySelector('.nav-coming-soon'),pill=slot?.querySelector('.nav-coming-soon-pill'),pillText=pill?.querySelector('.nav-coming-soon-text');
     check(Boolean(coming&&slot&&pill&&pillText),label+' coming-soon badge exists');
     if(width>900&&coming&&slot&&pill&&pillText){
      const collapsed=sidebar.classList.contains('is-collapsed');
      check(rect(slot).width>=rect(pill).width-1,label+' badge reserves actual width');
      check(doc.defaultView.getComputedStyle(pill,'::after').animationName==='none'&&doc.defaultView.getComputedStyle(pillText).animationName==='none',label+' reduced-motion badge is static');
      if(!collapsed){
       check(rect(pillText).width>19&&doc.defaultView.getComputedStyle(pillText).display!=='none',label+' full badge text visible');
       check(rect(coming.querySelector('.nav-copy')).right<=rect(slot).left+2,label+' title does not overlap badge');
      }
      const p=rect(pill),s=rect(slot),cx=(p.left+p.right)/2,cy=(p.top+p.bottom)/2;
      const expanded={left:cx-(p.width+2)*1.23/2,right:cx+(p.width+2)*1.23/2,top:cy-(p.height+2)*1.48/2,bottom:cy+(p.height+2)*1.48/2};
      check(inside(expanded,s)&&expanded.top>=s.top-2&&expanded.bottom<=s.bottom+2,label+' soft pulse outline fits reserved slot');
      check(inside(expanded,rect(coming)),label+' expanded pulse fits navigation button');
      if(!doc.defaultView.matchMedia('(prefers-reduced-motion: reduce)').matches){
       doc.documentElement.dataset.motion='on';
       check(doc.defaultView.getComputedStyle(pill,'::after').animationName==='penalty-soft-ring',label+' outline animates with motion enabled');
       if(!collapsed)check(doc.defaultView.getComputedStyle(pillText).animationName==='penalty-soft-word',label+' label gently pulses with motion enabled');
       doc.documentElement.dataset.motion='off';
      }
     }
     const complaintSettings=body.querySelector('.automation-complaint-controls');
     if(complaintSettings){
      const bounds=rect(complaintSettings);
      check(inside(bounds,rect(body)),label+' complaint settings contained');
      check(complaintSettings.scrollWidth<=complaintSettings.clientWidth+2,label+' complaint settings no overflow');
      const cards=[...complaintSettings.querySelectorAll('.automation-complaint-store')];
      check(cards.length===2,label+' two independent WB complaint switches');
      for(const card of cards){
       const box=rect(card),copy=rect(card.querySelector('.automation-complaint-store-copy')),toggle=rect(card.querySelector('.automation-toggle'));
       check(inside(box,bounds)&&inside(copy,box)&&inside(toggle,box),label+' complaint controls contained');
       check(copy.right<=toggle.left+2,label+' complaint store name does not overlap switch');
       check(card.scrollWidth<=card.clientWidth+2,label+' complaint card text wraps');
      }
     }
     const feedbackHeading=body.querySelector('.feedback-heading');
     if(feedbackHeading){
      const bounds=rect(feedbackHeading);
      const parts=[...feedbackHeading.children].map(rect);
      check(parts.every(p=>inside(p,bounds)&&p.top>=bounds.top-2&&p.bottom<=bounds.bottom+2),label+' feedback header contains children');
      check(parts[0].right<=parts[1].left+2||parts[0].bottom<=parts[1].top+2,label+' feedback title and status do not overlap');
      const filters=body.querySelector('.reviews-filter-bar,.feedback-filter-panel');
      check(Boolean(filters)&&rect(filters).top>=bounds.bottom+4,label+' filter follows header');
      for(const item of body.querySelectorAll('.question-view-tabs,.question-view-tabs>button,.question-search-row,.feedback-action-area,.feedback-selection,.feedback-filter-panel,.batch-workspace')){
       check(inside(rect(item),rect(body)),label+' feedback element contained '+item.className);
       check(item.scrollWidth<=item.clientWidth+2,label+' feedback element no overflow '+item.className);
      }
      const manual=body.querySelector('.feedback-manual');
      if(label==='Отзывы')check(Boolean(manual)&&!manual.open&&!body.querySelector('.feedback-selection'),label+' idle bulk controls collapsed');
     }
     const productTable=body.querySelector('.product-table');
     if(productTable){
      check(inside(rect(productTable),rect(body)),label+' table scroll region contained');
      check(productTable.tabIndex===0&&productTable.getAttribute('aria-label')==='Каталог товаров',label+' table accessible by keyboard');
      check(doc.defaultView.getComputedStyle(productTable).position==='relative',label+' table establishes local positioning');
      check(doc.defaultView.getComputedStyle(productTable.querySelector('th:nth-child(2)')).display!=='none',label+' brand column remains available');
      if(productTable.clientWidth<590){
       check(productTable.scrollWidth>productTable.clientWidth,label+' wide table scrolls internally');
       const initialScroll=productTable.scrollLeft;
       productTable.scrollLeft=productTable.scrollWidth;
       check(productTable.scrollLeft>initialScroll,label+' rightmost product controls can be reached');
       check(inside(rect(productTable.querySelector('td:last-child button')),rect(productTable)),label+' last product action visible after scrolling');
       productTable.scrollLeft=initialScroll;
      }
     }
     check(top.scrollWidth<=top.clientWidth+2,label+' toolbar horizontal overflow');
     check(!top.querySelector('.account-logout,.assistant-status'),label+' no duplicate header controls');
     check(Boolean(top.querySelector('.notification-button')),label+' notification trigger stays available');
     check(!top.querySelector('.experience-motion-toggle'),label+' animation control absent');
     for(const item of top.children)check(inside(rect(item),rect(top)),label+' toolbar item contained: '+item.className);
     const settings=body.querySelector('.settings-overview');
     if(settings){
      const intro=rect(settings.querySelector('.settings-intro')),tabs=rect(settings.querySelector('.settings-navigation')),context=rect(settings.querySelector('.settings-context'));
      check(tabs.top>=intro.bottom+8&&context.top>=tabs.bottom+8,label+' settings rows do not overlap');
     }
     const analytics=body.querySelector('.analytics-workspace');
     if(analytics){
       for(const [selector,next] of [['.analytics-heading','.analytics-kpis'],['.analytics-store-heading','.analytics-store-grid']]){
        const heading=analytics.querySelector(selector),grid=analytics.querySelector(next),bounds=rect(heading),gridBounds=rect(grid);
        const style=doc.defaultView.getComputedStyle(heading);
        check(style.backgroundColor==='rgba(0, 0, 0, 0)'&&parseFloat(style.paddingLeft)===0,label+' content heading is not a toolbar '+selector);
        check(Math.abs(bounds.left-gridBounds.left)<=2&&Math.abs(bounds.right-gridBounds.right)<=2,label+' heading aligns with card grid '+selector);
        check(gridBounds.top>=bounds.bottom+8,label+' heading is separated from cards '+selector);
        for(const child of heading.querySelectorAll('h1,h2,p,button,.analytics-period,.analytics-meta')){
         const r=rect(child);
         check(inside(r,bounds)&&r.top>=bounds.top-2&&r.bottom<=bounds.bottom+2,label+' heading contains '+child.className+' '+child.textContent.slice(0,40)+' '+selector);
        }
        const text=heading.firstElementChild,control=heading.lastElementChild,t=rect(text),c=rect(control);
        check(t.right<=c.left+2||t.bottom<=c.top+2,label+' heading text and controls do not overlap '+selector);
        check(Math.abs(t.left-gridBounds.left)<=2,label+' heading text starts on card edge '+selector);
        const lines=[...text.children].map(rect);
        for(let i=1;i<lines.length;i++)check(lines[i].top>=lines[i-1].bottom-2,label+' heading text lines do not overlap '+selector);
       }
      for(const item of analytics.querySelectorAll('.analytics-kpi,.analytics-panel,.analytics-market-row,.problem-product')){
       check(inside(rect(item),rect(analytics)),label+' analytics item contained '+item.className);
       check(item.scrollWidth<=item.clientWidth+2,label+' analytics item overflow '+item.className);
      }
      check(analytics.querySelectorAll('.analytics-kpi').length===4,label+' four overview metrics');
      check(analytics.querySelectorAll('.analytics-market-row').length===3,label+' all marketplace rows');
      check(analytics.querySelector('.feedback-panel-anchor')?.hidden,label+' no empty product panel');
      const topicPanel=analytics.querySelector('.analytics-topics'),watchlist=analytics.querySelector('.problem-products');
      if(topicPanel&&watchlist){
       const t=rect(topicPanel),w=rect(watchlist);
       check(Math.abs(t.left-w.left)<=2&&Math.abs(t.right-w.right)<=2&&w.top>=t.bottom+6,label+' topics and watchlist stack without a blank side column');
      }
      for(const chart of analytics.querySelectorAll('.analytics-ring,.analytics-topic,.analytics-product-tools')){
       check(inside(rect(chart),rect(analytics)),label+' chart/control contained');
      }
     }
     const notifications=body.querySelector('.notification-center');
     if(notifications){
      const overview=notifications.querySelector('.notification-overview');
      check(Boolean(overview),label+' notification status exists');
      for(const node of notifications.querySelectorAll('.notification-overview,.notification-toolbar,.notification-incident')){
       const bounds=rect(node);
       check(inside(bounds,rect(notifications)),label+' notification block contained '+node.className);
       check(node.scrollWidth<=node.clientWidth+2,label+' notification block horizontal overflow '+node.className);
       for(const child of node.children){
        const r=rect(child);
        check(inside(r,bounds)&&r.top>=bounds.top-2&&r.bottom<=bounds.bottom+2,label+' notification child contained '+child.className);
       }
      }
      check(notifications.querySelectorAll('.notification-incident').length===2,label+' two active incidents');
      check(notifications.querySelector('.notification-active-list').firstElementChild.classList.contains('critical'),label+' critical incident first');
     }
     const activity=body.querySelector('.home-incoming');
     if(activity){
      const plot=activity.querySelector('.incoming-plot,.incoming-loading');
      check(Boolean(plot),label+' graph/loading area exists');
      if(plot){
       check(inside(rect(plot),rect(activity)),label+' graph/loading area contained');
       check(rect(plot).height>=206,label+' chart height is reserved');
       const svg=plot.querySelector('svg');
       if(svg)check(inside(rect(svg),rect(plot)),label+' graph SVG contained');
      }
      for(const card of activity.querySelectorAll('.incoming-market')){
       check(inside(rect(card),rect(activity)),label+' store activity card contained');
       check(card.scrollWidth<=card.clientWidth+2,label+' store activity card overflow');
       for(const button of card.querySelectorAll('button'))check(button.scrollWidth<=button.clientWidth+2,label+' store button overflow');
      }
     }
     const refresh=body.querySelector('.experience-hero .action-button');
     if(refresh){
      const before=rect(refresh),labelNode=refresh.querySelector('.action-content>span:last-child');
      labelNode.textContent='Обновляем…';const after=rect(refresh);
      check(Math.abs(before.width-after.width)<=2&&Math.abs(before.height-after.height)<=2,label+' action does not resize');
      const orbit=body.querySelector('.experience-hero-orbit i:nth-child(2)');
      check(doc.defaultView.getComputedStyle(orbit).animationName==='none',label+' motion preference respected');
     }
    }
    check(doc.documentElement.scrollWidth<=width+2,'document horizontal overflow '+doc.documentElement.scrollWidth+'/'+width);
   }
   document.body.dataset.layoutResult=btoa(unescape(encodeURIComponent(JSON.stringify(errors))));
   document.body.replaceChildren();
  };
  const file=path.join(dir,'layout.html');
  fs.writeFileSync(file,'<!doctype html><html><head><meta charset="utf-8"></head><body>'+frames+'<script>window.addEventListener("load",()=>('+script.toString()+')())</script></body></html>');
  const output=browserLayoutOutput(chrome,dir,file,'1700,1000',t,{virtualTime:true});
  const result=output.match(/data-layout-result="([^"]+)"/);
  assert(result,'Browser did not report workspace geometry');
  assert.deepEqual(JSON.parse(Buffer.from(result[1],'base64').toString('utf8')),[]);
 }finally{fs.rmSync(dir,{recursive:true,force:true})}
});
