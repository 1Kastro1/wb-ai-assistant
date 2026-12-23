import test from 'node:test';
import assert from 'node:assert/strict';
import {dashboardCountAt,dashboardCountStart,dashboardCountDuration} from '../app/dashboard-counter.mjs';
test('first valid positive value counts from 1; zero and unavailable are never faked',()=>{
 assert.equal(dashboardCountStart(null,1236,true),1);
 assert.equal(dashboardCountStart(52,1236,false),1);
 assert.equal(dashboardCountStart(52,0,true),0);
 assert.equal(dashboardCountStart(52,null,true),null);
 assert.equal(dashboardCountStart(null,4.8,true),1);
});
test('changed values start where the last frame stopped; identical values stay unchanged',()=>{
 assert.equal(dashboardCountStart(83,100,true),83);
 assert.equal(dashboardCountStart(83,83,true),83);
 assert.equal(dashboardCountStart(0,1236,true),0);
});
test('counting is monotonic, eases out, and settles exactly after 720 ms',()=>{
 assert.equal(dashboardCountDuration,720);
 assert.equal(dashboardCountAt(1,1236,0),1);
 assert.equal(dashboardCountAt(1,1236,720),1236);
 assert.equal(dashboardCountAt(1,1236,800),1236);
 assert.ok(dashboardCountAt(1,1236,100)>1);
 assert.ok(dashboardCountAt(1,1236,360)>618);
 assert.ok(dashboardCountAt(215,75,360)<215);
 assert.equal(dashboardCountAt(215,75,720),75);
 for(let t=0;t<720;t+=12)assert.ok(dashboardCountAt(1,1236,t)<=dashboardCountAt(1,1236,t+12));
});
