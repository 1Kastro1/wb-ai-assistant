import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const read=(path)=>fs.readFileSync(new URL(path,import.meta.url),'utf8');

test('only explicit local approval, no publication and default-off panel',()=>{
 const source=read('../app/OzonOneShotApproval.tsx');
 const parent=read('../app/ReplyLibraryStatus.tsx');
 assert.match(parent,/<OzonOneShotApproval\/>/);
 assert.match(source,/if\(!status\|\|\(!status\.enabled&&!status\.intent_sha256\)\)return null/);
 assert.match(source,/state==='awaiting_owner'/);
 assert.match(source,/if\(!candidate\|\|!ack\|\|busy\)return/);
 assert.match(source,/checked=\{ack\}/);
 assert.match(source,/disabled=\{!ack\|\|busy\}/);
 assert.match(source,/review_id,draft_id,revision,text_sha256,proof_sha256,store_display_sha256,acknowledge:true/);
 assert.match(source,/candidate\.review_text/);
 assert.match(source,/candidate\.answer/);
 assert.match(source,/candidate\.store\.name/);
 assert.match(source,/candidate\.store\.client_id_masked/);
 assert.match(source,/candidate\.store\.store_suffix/);
 assert.match(source,/candidate\.expires_at/);
 assert.match(source,/Отправки ещё не было/);
 assert.match(source,/Отозвать согласие/);
 assert.match(source,/Функция выключена, прежнее согласие недействительно/);
 assert.doesNotMatch(source,/\/actions\/publish|\/settings\/live-canary|\.send\(/);
});
