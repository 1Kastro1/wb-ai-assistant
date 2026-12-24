import test from 'node:test';
import assert from 'node:assert/strict';
import {createManualVoiceDetector} from '../app/voice-capture.mjs';
const rate=16000, chunk=amp=>new Float32Array(rate/10).fill(amp);
test('manual microphone auto-finishes after actual speech and a pause',()=>{
 const d=createManualVoiceDetector(rate);
 for(let i=0;i<5;i++)assert.equal(d.push(chunk(0)).finish,null);
 for(let i=0;i<3;i++){const r=d.push(chunk(.02));assert.equal(r.heard,true);assert.ok(r.level>0);assert.equal(r.finish,null)}
 for(let i=0;i<9;i++)assert.equal(d.push(chunk(0)).finish,null);
 assert.equal(d.push(chunk(0)).finish,'send');assert.equal(d.hasAudio(),true);
});
test('silence never submits a command',()=>{
 const d=createManualVoiceDetector(rate);
 for(let i=0;i<119;i++)assert.equal(d.push(chunk(0)).finish,null);
 assert.equal(d.push(chunk(0)).finish,'empty');assert.equal(d.hasAudio(),false);
});
test('sustained audio has a bounded maximum recording',()=>{
 const d=createManualVoiceDetector(rate);
 for(let i=0;i<249;i++)assert.equal(d.push(chunk(.02)).finish,null);
 assert.equal(d.push(chunk(.02)).finish,'send');
});
test('manual second press can capture quiet real signal without auto-trigger',()=>{
 const d=createManualVoiceDetector(rate);
 for(let i=0;i<8;i++)assert.equal(d.push(chunk(.003)).finish,null);
 assert.equal(d.hasAudio(),true);
});
test('brief gaps between voiced samples do not prevent detection',()=>{
 const d=createManualVoiceDetector(rate);
 const half=amp=>new Float32Array(rate/20).fill(amp);
 assert.equal(d.push(half(.02)).heard,false);
 assert.equal(d.push(half(0)).heard,false);
 assert.equal(d.push(half(.02)).heard,true);
});
