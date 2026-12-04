const assert=require('node:assert/strict');
const {ForegroundSyncController}=require('./web/foreground.js');

(async()=>{
 const number='+12025550123';
 const cached={side:'incoming',text:'saved before tapping'};
 const fresh={side:'incoming',text:'new bubble'};
 const context={device:'D',allowed:true,busy:false};
 const requests=[],paints=[];
 let now=1000, signature='["previous conversation"]';
 const controller=new ForegroundSyncController({
  client:'test',clock:()=>now,context:()=>context,signature:()=>signature,
  status:()=>{},apply:()=>{},afterPaint:callback=>paints.push(callback),
  request:async body=>{
   requests.push(body);
   if(body.action==='probe')return {phase:'identified',phone_number:number,
     conversations:[{phone_number:number,messages:[cached]}]};
   return {phase:'prepared'};
  }
 });
 controller.retarget('D');
 controller.sessionPrepared=true;
 controller.beginAttempt(700);
 controller.seekArmed=true;
 await controller.tick();
 const probe=requests.find(request=>request.action==='probe');
 assert.match(probe.attempt_id,/^[a-zA-Z0-9_-]{1,64}$/);
 const paint=()=>paints.shift()();
 const sent=()=>requests.filter(request=>request.action==='wall_presentation');
 signature=controller.attempt.baseline;
 controller.presentAfterPaint('progress',number,[cached]);
 paint();
 assert.equal(sent().length,0,'the newly identified chat’s cached history does not count');

 signature='["new matching content"]';
 controller.presentAfterPaint('progress',number,[fresh]);
 assert.equal(sent().length,0,'wait until a paint can occur');
 now=1900;
 paint();
 assert.equal(sent().length,1);
 assert.equal(sent()[0].attempt_id,probe.attempt_id);
 assert.equal(sent()[0].source,'progress');
 assert.equal(sent()[0].elapsed_ms,1200);

 controller.beginAttempt(1900);
 controller.presentAfterPaint('progress',number,[fresh]);
 context.device='E';
 controller.retarget('E');
 paint();
 assert.deepEqual(sent().map(request=>request.outcome),['presented','cancelled']);
 console.log('Wall presentation binds the recognized conversation, input timestamp, and paint.');
})().catch(error=>{console.error(error);process.exitCode=1;});
