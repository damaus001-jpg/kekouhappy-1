const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');

function setup(results){
 let now=10000, serial=0;
 const timers=new Map(), calls=[], statuses=[], notices=[];
 const context={device:'D',allowed:true,busy:false,readingAvailable:true};
 const sandbox={module:{exports:{}},AbortController,console,
  setTimeout(fn,ms){const id=++serial;timers.set(id,{fn,at:now+ms});return id;},
  clearTimeout(id){timers.delete(id);}};
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'web/foreground.js'),'utf8'),sandbox);
 const controller=new sandbox.module.exports.ForegroundSyncController({
  client:'test',clock:()=>now,context:()=>context,status:text=>statuses.push(text),apply:()=>{},
  reconnectNotice:text=>notices.push(text),
  request:async body=>{
   calls.push(body);
   if(body.action==='prepare'||body.action==='rebuild')return {phase:'prepared'};
   if(body.action==='probe')return results.shift()||{phase:'not_found'};
   return {phase:'released'};
  }
 });
 const probes=()=>calls.filter(c=>c.action==='probe');
 async function advance(ms){
  now+=ms;
  for(const [id,timer] of [...timers])if(timer.at<=now){
   timers.delete(id);timer.fn();
  }
  for(let i=0;i<12;i++)await Promise.resolve();
 }
 controller.retarget('D');
 return {controller,context,advance,probes,statuses,notices,calls};
}

(async()=>{
 const found={phase:'identified',phone_number:'+12025550123'};
 const manual=setup([found]);
 manual.context.allowed=false;
 assert.equal((await manual.controller.rebuildReading('E')).phase,'unavailable');
 assert.equal((await manual.controller.rebuildReading('D')).phase,'prepared');
 await manual.controller.tick();
 assert.deepEqual(manual.calls.filter(c=>c.action!=='cancel').map(c=>[c.action,c.device]),[['rebuild','D']]);
 manual.context.allowed=true;
 manual.controller.activity('tap-complete');await manual.advance(0);
 assert.equal(manual.controller.number,found.phone_number);
 assert.equal(manual.calls.filter(c=>c.action==='prepare').length,0);

 const dashboard=fs.readFileSync(path.join(__dirname,'web/dashboard.js'),'utf8');
 const menuHandler=dashboard.slice(dashboard.indexOf("rebuildReadingButton.addEventListener('click'"),
  dashboard.indexOf("document.getElementById('device-context-reconnect').addEventListener"));
 const rebuilt=[],menuNotices=[];
 let menuClick;
 const menu={deviceMenuTarget:{device:{udid:'D'},index:0},active:'D',
  rebuildReadingButton:{disabled:false,addEventListener(_,handler){menuClick=handler;}},
  closeDeviceMenu(){menu.deviceMenuTarget=null;},deviceLabel:()=>({number:'25A'}),notice:text=>menuNotices.push(text),
  window:{ForegroundSync:{async rebuildReading(device){rebuilt.push(device);return {phase:'prepared'};}}}};
 vm.runInNewContext(menuHandler,menu);
 await menuClick();
 assert.deepEqual(rebuilt,['D']);
 assert.match(menuNotices.at(-1),/25A.*短信识别连接已重建/);


 const second=setup([{phase:'not_found'},found]);
 second.controller.activity('tap-complete');await second.advance(0);
 assert.equal(second.probes().length,1);
 await second.advance(299);assert.equal(second.probes().length,1);
 await second.advance(1);assert.equal(second.probes().length,2);
 await second.advance(1000);assert.equal(second.probes().length,2);
 assert.equal(second.controller.number,found.phone_number);
 assert.equal(second.probes()[1].probe_attempt,2);

 const failed=setup([]);
 failed.controller.activity('tap-complete');
 await failed.advance(0);await failed.advance(300);await failed.advance(300);
 await failed.advance(10000);assert.equal(failed.probes().length,3);
 failed.controller.activity('tap-complete');await failed.advance(0);
 assert.equal(failed.probes()[3].probe_attempt,1);

 const recoveryMessage='短信读取暂未恢复，请再次点击短信会话重试。';
 const reconnectPending={phase:'not_found',reconnect_pending:true};
 const silent=setup([{phase:'not_found'},reconnectPending,
  {phase:'not_found',message:recoveryMessage}]);
 silent.controller.activity('tap-complete');await silent.advance(0);await silent.advance(300);
 assert.match(silent.notices.at(-1),/未读取到手机页面元素，3 秒/);
 await silent.advance(1000);assert.match(silent.notices.at(-1),/2 秒/);
 await silent.advance(1000);assert.match(silent.notices.at(-1),/1 秒/);
 await silent.advance(999);assert.equal(silent.probes().length,2);
 await silent.advance(1);
 assert.equal(silent.probes().length,3);
 assert.equal(silent.probes()[2].reconnect_after_countdown,true);
 assert.equal(silent.notices.at(-1),'');
 assert.equal(silent.statuses.at(-1),recoveryMessage);
 assert.equal(new Set(silent.probes().map(p=>p.attempt_id)).size,1,'reconnection stays within the same tap');

 const reconnectFailed=setup([{phase:'not_found'},reconnectPending,{phase:'error',message:'AX unavailable'}]);
 reconnectFailed.controller.activity('tap-complete');await reconnectFailed.advance(0);await reconnectFailed.advance(300);
 await reconnectFailed.advance(3000);
 assert.equal(reconnectFailed.statuses.at(-1),recoveryMessage);

 const interrupted=setup([{phase:'not_found'},reconnectPending]);
 interrupted.controller.activity('tap-complete');await interrupted.advance(0);await interrupted.advance(300);
 interrupted.controller.activity('pointer-start');await interrupted.advance(3000);
 assert.equal(interrupted.probes().length,2,'manual input cancels scheduled reconnect');
 assert.equal(interrupted.notices.at(-1),'');

 const scrolled=setup([]);
 scrolled.controller.activity('tap-complete');await scrolled.advance(0);
 scrolled.controller.activity('scroll');await scrolled.advance(500);
 assert.equal(scrolled.probes().length,1);

 const switched=setup([]);
 switched.controller.activity('tap-complete');await switched.advance(0);
 switched.context.device='E';switched.controller.retarget('E');
 await switched.advance(500);assert.equal(switched.probes().length,1);

 const busy=setup([found]);
 busy.context.busy=true;busy.controller.activity('tap-complete');await busy.advance(0);
 assert.equal(busy.probes().length,0);
 busy.context.busy=false;await busy.controller.tick();
 assert.equal(busy.probes().length,1);

 const first=setup([found]);
 first.controller.activity('tap-complete');await first.advance(0);await first.advance(3000);
 assert.equal(first.probes().length,1);
 console.log('300ms retries, early success, 3-attempt limit, new tap reset, busy queue and stale task cancellation passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
