import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
function component(file){
 const compiled=ts.transpileModule(fs.readFileSync(file,'utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const module={exports:{}};
 const localRequire=name=>name.endsWith('.css')?{}:!name.startsWith('.')?require(name):component([name,name+'.tsx',name+'.ts',name+'.mjs'].map(value=>path.resolve(path.dirname(file),value)).find(value=>fs.existsSync(value)));
 new Function('require','module','exports',compiled)(localRequire,module,module.exports);return module.exports;
}
const {NotificationInboxView:View}=component(path.resolve('app/NotificationInbox.tsx'));
const stores=[{id:'wb',provider:'wb',name:'Основной магазин'}],noop=()=>{};
const critical={id:'a',kind:'incident:job:reviews',severity:'error',title:'API недоступен',message:'Проверьте подключение',store_id:'wb',created_at:'2026-12-11T00:00:00Z',read:true};
const warning={id:'b',kind:'incident:job:drafts',severity:'warning',title:'Подготовка не завершена',message:'Исчерпаны попытки',created_at:'2026-12-12T00:00:00Z',read:false};
const legacy={id:'old',kind:'negative_reviews',severity:'warning',title:'Негативные отзывы требуют внимания',message:'Без ответа 5000',created_at:'2026-12-12T00:00:00Z',read:false};
const closed={...critical,id:'c',kind:'resolved:job:reviews',title:'Прежний сбой API'};
const render=(data,tab='active')=>renderToStaticMarkup(React.createElement(View,{data,stores,busy:false,onConnections:noop,onAutomation:noop,onHome:noop,tab,onTab:noop}));
test('notification page prioritizes current problems rather than unread repetitions',()=>{
 const html=render({active_count:2,unread:1,items:[warning,critical],history:[legacy,closed]});
 assert.match(html,/Есть критические сбои/);
 assert(html.indexOf('API недоступен')<html.indexOf('Подготовка не завершена'));
 assert.match(html,/Подключения/);assert.match(html,/Wildberries/);assert.match(html,/Основной магазин/);
 assert.doesNotMatch(html,/Прочитать все|Только непрочитанные|Без ответа 5000|Прежний сбой API/);
 assert.equal((html.match(/class="notification-incident /g)||[]).length,2);
});
test('healthy state shows zero active problems without hiding history',()=>{
 const data={active_count:0,unread:0,items:[],history:[legacy,closed]};
 assert.match(render(data),/Нет проблем, требующих внимания/);
 assert.doesNotMatch(render(data),/Без ответа 5000/);
 const history=render(data,'history');
 assert.match(history,/Прежний сбой API/);assert.match(history,/Закрыто/);
 assert.match(history,/Без ответа 5000/);assert.match(history,/В истории/);
});
test('legacy API response is not mistaken for verified healthy or critical state',()=>{
 const data={unread:227,items:[legacy]};
 assert.match(render(data),/Проверяем состояние/);
 assert.doesNotMatch(render(data),/Нет проблем, требующих внимания|Есть критические сбои|Без ответа 5000/);
 assert.match(render(data,'history'),/Без ответа 5000/);
});


test('bell preview remains available even when incidents are already read',()=>{
 const {default:Topbar,NotificationPreview}=component(path.resolve('app/WorkspaceTopbar.tsx'));
 const top=renderToStaticMarkup(React.createElement(Topbar,{page:'Главная',approver:false,pending:0,assistantEnabled:true,unread:0,testMode:false,safeMode:false,onTeam:noop,onApproval:noop,onNotifications:noop}));
 assert.match(top,/Уведомления: 0 непрочитанных/);
 assert.match(top,/aria-expanded="false"/);
 assert.doesNotMatch(top,/notification-bell-count|Последние уведомления|Выйти из аккаунта|Ассистент включён/);
 const preview=renderToStaticMarkup(React.createElement(NotificationPreview,{id:'preview',data:{active_count:2,unread:1,items:[critical,warning]},stores,onOpen:noop,onClose:noop}));
 assert.match(preview,/role="dialog"/);assert.match(preview,/Проверьте подключение/);
 assert.match(preview,/Исчерпаны попытки/);assert.match(preview,/Все уведомления/);
 assert.match(preview,/notification-unread-dot/);
});


test('paused assistant does not hide test mode or publication block',()=>{
 const Topbar=component(path.resolve('app/WorkspaceTopbar.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Topbar,{page:'Главная',approver:false,pending:0,assistantEnabled:false,unread:0,testMode:true,safeMode:true,modeKnown:true,realPublishEnabled:true,onTeam:noop,onApproval:noop,onNotifications:noop}));
 assert.match(html,/Ассистент приостановлен/);assert.match(html,/Тестовый режим/);assert.match(html,/Отправка заблокирована/);assert.doesNotMatch(html,/Рабочий режим/);
});

test('integrated header never calls unknown real publication permission live',()=>{
 const Topbar=component(path.resolve('app/WorkspaceTopbar.tsx')).default;
 const props={page:'Главная',approver:false,pending:0,assistantEnabled:true,unread:0,testMode:false,safeMode:false,onTeam:noop,onApproval:noop,onNotifications:noop};
 const unknown=renderToStaticMarkup(React.createElement(Topbar,props));
 assert.match(unknown,/Режим отправки: уточняется/);
 assert.doesNotMatch(unknown,/Рабочий режим/);
 const blocked=renderToStaticMarkup(React.createElement(Topbar,{...props,modeKnown:true,realPublishEnabled:false}));
 assert.match(blocked,/Реальная отправка запрещена/);
});

test('review toolbar joins the active store and allowed modes without replacing actions',()=>{
 const Topbar=component(path.resolve('app/WorkspaceTopbar.tsx')).default;
 const props={page:'Отзывы',activeStore:'oz',stores:[{id:'wb',name:'Первый магазин',provider:'wb'},{id:'oz',name:'Второй магазин',provider:'ozon'}],approver:true,requestCount:2,pending:1,assistantEnabled:true,unread:4,testMode:true,safeMode:false,onTeam:noop,onApproval:noop,onNotifications:noop};
 const restricted=renderToStaticMarkup(React.createElement(Topbar,props));
 assert.match(restricted,/role="img" data-marketplace="ozon" aria-label="Ozon"/);
 assert.match(restricted,/Второй магазин/);
 assert.doesNotMatch(restricted,/Мои жалобы|Первый магазин|Рабочее пространство|Выбран:/);
 assert.match(restricted,/Заявки пользователей \(2\)/);
 assert.match(restricted,/На подтверждение \(1\)/);
 assert.match(restricted,/Уведомления: 4 непрочитанных/);
 assert.match(restricted,/Тестовый режим/);
 const enabled=renderToStaticMarkup(React.createElement(Topbar,{...props,activeStore:'wb',reviewSections:{complaints:true,onChange:noop}}));
 assert.match(enabled,/aria-label="Раздел отзывов"/);
 assert.match(enabled,/aria-pressed="false">Отзывы/);
 assert.match(enabled,/aria-pressed="true">Мои жалобы/);
});
