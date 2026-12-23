import test from 'node:test';
import assert from 'node:assert/strict';
import {storePeriodBars} from '../app/store-period-bars.mjs';
test('selected-store daily intervals sum incoming reviews only, with no synthetic peak or question counts',()=>{
 const buckets=Array.from({length:30},(_,i)=>({start:new Date(Date.UTC(2026,1,i+1)).toISOString(),reviews:i===29?4:0,questions:13}));
 const bars=storePeriodBars(buckets,'month');
 assert.equal(bars.length,6);
 assert.deepEqual(bars.map(x=>x.value),[0,0,0,0,0,4]);
 assert.match(bars[0].range,/01.02.+05.02/);
});
test('unknown days stay missing; one Moscow hourly point is not extrapolated',()=>{
 assert.deepEqual(storePeriodBars([],'week'),[]);
 assert.deepEqual(storePeriodBars([{start:'2026-02-01T22:00:00Z',reviews:6}],'today'),[{from:'01:00',range:'01:00',value:6}]);
});
