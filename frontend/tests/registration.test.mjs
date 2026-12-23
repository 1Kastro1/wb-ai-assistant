import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(import.meta.url),fs=require('node:fs'),path=require('node:path'),ts=require('typescript'),React=require('react'),{renderToStaticMarkup}=require('react-dom/server');
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../app');
function load(name){const module={exports:{}};const code=ts.transpileModule(fs.readFileSync(path.join(root,name+'.tsx'),'utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS}}).outputText;new Function('require','module','exports',code)(require,module,module.exports);return module.exports.default}
const noop=()=>{},auth={registering:true,initialized:true,username:'',password:'',confirmation:'',busy:false,error:'',receipt:null,onUsername:noop,onPassword:noop,onConfirmation:noop,onSubmit:noop,onToggle:noop,onCheck:noop,onLogin:noop};
test('registration is exactly login and password without invitation or confirmation',()=>{const html=renderToStaticMarkup(React.createElement(load('AuthScreen'),auth));assert.equal((html.match(/<input/g)||[]).length,2);assert(!html.includes('Код приглашения'));assert(!html.includes('Повторите пароль'));assert(html.includes('Отправить заявку'));assert(html.includes('после одобрения'))});
test('request status explains pending accepted rejected and deleted states',()=>{for(const [status,caption] of [['pending','Заявка отправлена'],['accepted','Доступ открыт'],['rejected','Заявка отклонена'],['deleted','Доступ закрыт']]){const html=renderToStaticMarkup(React.createElement(load('AuthScreen'),{...auth,receipt:{username:'anna',receipt:'test',status}}));assert(html.includes(caption));assert.equal((html.match(/<input/g)||[]).length,0);assert(html.includes('@anna'));assert.equal(html.includes('Проверить статус'),status==='pending')}});
test('login, initial setup and receipt share glass appearance without exposing the receipt token',()=>{
 const AuthScreen=load('AuthScreen'),view=props=>renderToStaticMarkup(React.createElement(AuthScreen,{...auth,...props}));
 assert.match(view({registering:false}),/data-glass-theme="pearl" data-glass-motion="on"/);
 assert.match(view({registering:false,initialized:false,theme:'ice',motion:false}),/data-glass-theme="ice" data-glass-motion="off"/);
 const receipt=view({theme:'glass-graphite',motion:false,error:'Тестовая ошибка',receipt:{username:'anna',receipt:'private-receipt-token',status:'pending'}});
 assert.match(receipt,/data-glass-theme="glass-graphite" data-glass-motion="off"/);
 assert.match(receipt,/role="alert"/);
 assert.doesNotMatch(receipt,/private-receipt-token/);
});
test('team shows owner plus employee with removal only for employee',()=>{const html=renderToStaticMarkup(React.createElement(load('TeamAccess'),{users:[{id:'owner',username:'ismailov.kamil',display_name:'Камиль',role:'owner',enabled:true},{id:'anna',username:'anna',display_name:'Анна',role:'member',position:'Менеджер WB',enabled:true}],requests:[{id:'r',username:'new.user',created_at:'2026-10-14T10:00:00Z'}],approver:true,busy:false,error:'',onRefresh:noop,onDecision:noop,onDelete:noop,onToggle:noop,onPosition:noop,onReset:noop}));assert(html.includes('Все пользователи'));assert(html.includes('Принять'));assert(html.includes('Отклонить'));assert(html.includes('Удалить пользователя anna'));assert(!html.includes('Удалить пользователя ismailov.kamil'));assert(html.includes('Поиск пользователя'))});
test('another owner does not see registration queue',()=>{const html=renderToStaticMarkup(React.createElement(load('TeamAccess'),{users:[],requests:[{id:'r',username:'hidden'}],approver:false,busy:false,error:'',onRefresh:noop,onDecision:noop,onDelete:noop,onToggle:noop,onPosition:noop,onReset:noop}));assert(!html.includes('hidden'));assert(!html.includes('Принять'))});
test('pending receipt stores no password and cannot log in automatically',()=>{const page=fs.readFileSync(path.join(root,'page.tsx'),'utf8');assert(page.includes("if(registering){setRegistrationReceipt(r)"));assert(page.includes("sessionStorage.setItem('registration-receipt',JSON.stringify(r))"));assert(page.includes("await api('/users/'+user.id,'DELETE')"));assert(page.includes("askConfirm('Удалить @'"));assert(!page.includes('JSON.stringify({username,password'))});
