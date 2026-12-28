import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(import.meta.url),__dirname=require('node:path').dirname(fileURLToPath(import.meta.url));
const {test}=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');const ts=require('typescript');const React=require('react');const {renderToStaticMarkup}=require('react-dom/server');
const source=fs.readFileSync(require('node:path').join(__dirname,'../app/LiveCanaryPanel.tsx'),'utf8');const compiled=ts.transpileModule(source,{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS}}).outputText;const mod={exports:{}};let calls=0;
new Function('require','module','exports',compiled)(name=>name==='./client'?{api:()=>{calls++;throw Error('unexpected network')}}:require(name),mod,mod.exports);
const {canaryRequest,default:Panel}=mod.exports;
test('canary owner UI renders without network or sending',()=>{const html=renderToStaticMarkup(React.createElement(Panel));assert.match(html,/Проверить состояние/);assert.doesNotMatch(html,/Отправить один ответ/);assert.equal(calls,0)});
test('single canary actions require explicit state and checkbox',()=>{const arm={review_id:'synthetic-review',draft_id:'synthetic-draft',revision:1,text_sha256:'a'.repeat(64),ui_scope:'wb_negative'};assert.equal(canaryRequest({state:'candidate',arm},false),null);assert.deepEqual(canaryRequest({state:'candidate',arm},true),{path:'/settings/live-canary/arm',body:arm});assert.equal(canaryRequest({state:'armed',action_id:'synthetic-action'},false),null);assert.equal(canaryRequest({state:'armed',action_id:'synthetic-action'},true).path,'/settings/live-canary/synthetic-action/confirm');assert.equal(canaryRequest({state:'awaiting',action_id:'synthetic-action'},true),null);assert.equal(canaryRequest({state:'readback',action_id:'synthetic-action'},false),null);assert.equal(canaryRequest({state:'readback',action_id:'synthetic-action'},true).body.provider_readback_verified,true);assert.equal(canaryRequest({state:'unavailable'},true),null)});

test('malformed or stale preview never prepares a request',()=>{assert.equal(canaryRequest({state:'candidate',arm:{review_id:'r',draft_id:'d',revision:2,text_sha256:'a'.repeat(64)}},true),null);assert.equal(canaryRequest({state:'candidate',arm:{review_id:'r',draft_id:'d',revision:1,text_sha256:'bad'}},true),null);});
test('preparation requests exactly one selected review and never send',()=>{const p={review_id:'synthetic-review',review_pin:'b'.repeat(64)};assert.equal(canaryRequest({state:'prepare_candidate',prepare:p},false),null);assert.deepEqual(canaryRequest({state:'prepare_candidate',prepare:p},true),{path:'/settings/live-canary/prepare',body:p});assert.equal(canaryRequest({state:'prepare_candidate',prepare:{review_id:'r',review_pin:'bad'}},true),null);for(const state of ['preparing','pending_review','prepared_review','preparation_failed'])assert.equal(canaryRequest({state,action_id:'no-send'},true),null);});
test('terminal failure diagnostics are allowlisted and never authorize any request',()=>{
 const label=mod.exports.canaryFailureLabel;
 assert.match(label('candidate_text_changed'),/не совпадает/);
 assert.equal(label('secret customer text'),label('legacy_unknown'));
 assert.equal(label('__proto__'),label(undefined));
 assert.equal(canaryRequest({state:'preparation_failed',failure_code:'candidate_text_changed',action_id:'stale-action'},true),null);
 assert.equal(calls,0);
});
test('successor is separate explicit acknowledgment and only exact release pins',()=>{
 const successor={release:'a'.repeat(40),tree:'b'.repeat(40),attestation_sha256:'c'.repeat(64),private:'ignored'};
 assert.equal(canaryRequest({state:'authorize_successor',successor},false),null);
 assert.deepEqual(canaryRequest({state:'authorize_successor',successor},true),{path:'/settings/live-canary/successor/authorize',body:{release:successor.release,tree:successor.tree,attestation_sha256:successor.attestation_sha256,authorize_new_preparation:true}});
 assert.equal(canaryRequest({state:'authorize_successor',successor:{...successor,tree:'invalid'}},true),null);
 assert.equal(canaryRequest({state:'successor_waiting',action_id:'stale'},true),null);
});
