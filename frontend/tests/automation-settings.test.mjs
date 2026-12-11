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
function component(file){
 const compiled=ts.transpileModule(fs.readFileSync(file,'utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const module={exports:{}};
 const localRequire=name=>name.endsWith('.css')?{}:!name.startsWith('.')?require(name):component([name,name+'.tsx',name+'.ts'].map(value=>path.resolve(path.dirname(file),value)).find(value=>fs.existsSync(value)));
 new Function('require','module','exports',compiled)(localRequire,module,module.exports);return module.exports;
}
test('legacy schedules preserve both groups and payload contains no hidden service settings',()=>{
 const values=scheduleValues({enabled:true,reviews_hours:4,questions_hours:8,drafts_hours:12,drafts_enabled:true});
 assert.deepEqual(schedulePayload(values),{reviews_hours:4,questions_hours:8,drafts_hours:12,question_drafts_hours:12,reviews_sync_enabled:true,questions_sync_enabled:true,drafts_enabled:true,question_drafts_enabled:false,drafts_all_history:false,autonomous_reviews:false,publication_enabled:false,publication_hours:1,publication_reviews:true,publication_questions:true,publication_low_ratings:false,publication_all_low_ratings:false,publication_markets:{wb:true,ozon:true,yandex:true}});
 assert.equal(scheduleValues({enabled:false,drafts_enabled:true}).drafts_enabled,false);
 const separate=schedulePayload({...values,reviews_sync_enabled:false,question_drafts_enabled:true,question_drafts_hours:2});
 assert.equal(separate.questions_sync_enabled,true);assert.equal(separate.question_drafts_hours,2);assert.equal(separate.drafts_hours,12);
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
test('settings header, account forms and synchronization remain aligned in a browser', {timeout:30000}, t=>{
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
 const schedule={enabled:true,autonomous_reviews:true,drafts_enabled:true,publication_enabled:true,publication_low_ratings:true,publication_all_low_ratings:true,publication_runtime:{available:true,stores:[{id:'a',provider:'wb',name:'Wildberries',connected:true},{id:'b',provider:'ozon',name:'Ozon',connected:true},{id:'c',provider:'yandex',name:'Яндекс Маркет',connected:true}]}};
 const markup=[];
 for(const width of [1320,900,520,340]){
  for(const tab of ['connections','answers','automation','notifications','team','security']){
   const header=renderToStaticMarkup(e(Header,{active:tab,onChange:noop,owner:true,store:'Мой Ozon',dirty:false}));
   const body=tab==='connections'?renderToStaticMarkup(connection):tab==='automation'?renderToStaticMarkup(e(Automation,{schedule,onSave:async()=>{}})):'';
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
   for(const section of document.querySelectorAll('.settings-workspace[data-width]')){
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
  };
  fs.writeFileSync(file,'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>'+styles+'\n*{animation:none!important;transition:none!important}</style></head><body>'+markup.join('')+'<script>('+script.toString()+')()</script></body></html>');
  const output=execFileSync(chrome,['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--disable-background-networking','--user-data-dir='+path.join(dir,'profile'),'--window-size=1600,1000','--dump-dom','file://'+file],{encoding:'utf8',timeout:20000,maxBuffer:16*1024*1024,stdio:['ignore','pipe','pipe']});
  const result=output.match(/data-layout-result="([^"]+)"/);
  assert(result,'Browser did not report layout results');
  assert.deepEqual(JSON.parse(Buffer.from(result[1],'base64').toString('utf8')),[]);
 }finally{fs.rmSync(dir,{recursive:true,force:true})}
});
