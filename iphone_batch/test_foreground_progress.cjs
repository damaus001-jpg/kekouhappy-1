const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {ForegroundSyncController}=require('./web/foreground.js');

function testProgressRetention(){
 const foreground=fs.readFileSync(path.join(__dirname,'web/foreground.js'),'utf8');
 const workspace=fs.readFileSync(path.join(__dirname,'web/workspace.js'),'utf8');
 const number='+12025550123',other='+12025550124';
 const row=(text,side,time)=>({side,kind:'text',text,time});
 const [a,b,c,d]=[row('Earlier outgoing','outgoing','14:00'),row('Earlier inbound','incoming','14:05'),
  row('Previous outgoing','outgoing','20:16'),row('New inbound','incoming','09:20')];
 const old={id:'archive',phone_number:number,messages:[b,c]};
 const messagesEl={scrollTop:0,scrollHeight:0,clientHeight:0};
 const notices=[];
 const sandbox={
  active:'D',workspaceDevice:'D',workspaceRevision:0,workspaceBusy:false,phonePastePending:null,
  savedConversations:[old],currentConversation:old,currentConversationId:old.id,
  messagesEl,draftEl:{value:''},sendBlocked:false,resizeDraft(){},syncWorkspaceControls(){},
  window:{ForegroundSync:{number,presentAfterPaint(){}}},
  document:{querySelector:()=>null,getElementById:()=>({textContent:''})},
  notice:text=>notices.push(text),
  renderConversation(){sandbox.currentConversation=sandbox.savedConversations.find(c=>c.id===sandbox.currentConversationId)||null;},
 };
 vm.runInNewContext(foreground.slice(0,foreground.indexOf('class ForegroundSyncController'))+
  workspace.slice(workspace.indexOf('let readingKeySerial='),workspace.indexOf('function outgoingReceiptKey('))+
  foreground.slice(foreground.indexOf(' function applyForeground('),foreground.indexOf(' window.ForegroundSync=new')),sandbox);
 const rows=()=>Array.from(sandbox.currentConversation?.messages||[],r=>r.text);
 const progress=(messages,device='D')=>sandbox.applyForeground({phase:'reading_progress',progress:{
  device,read_id:'read',phone_number:number,contact:number,messages}});
 const archive=(phase,record=old)=>sandbox.applyForeground({phase,phone_number:record.phone_number,conversations:[record]});
 const expected=[a,b,c,d].map(r=>r.text);
 progress([a,b,c,d]);
 assert.deepEqual(rows(),expected);
 archive('unconfirmed');
 archive('identified',{...old,phone_number:'1 (202) 555-0123'});
 assert.deepEqual(rows(),expected,'old records must not erase a newly observed inbound bubble');
 assert.match(notices.at(-1),/待核对保存/);
 progress([a,b,c,d,{...d}]);
 archive('saved',{...old,messages:[a,b,c,d]});
 assert.deepEqual(rows(),[...expected,d.text],'a single saved occurrence cannot replace two observed bubbles');
 const settled={...old,id:'settled',messages:[a,b,c,d,{...d}]};
 archive('saved',settled);
 assert.equal(sandbox.currentConversation,settled,'covering saved data replaces the live view without union');
 progress([a,b,c,d]);
 sandbox.applyForeground({phase:'identified',conversations:[]});
 assert.equal(sandbox.currentConversation.ui_reading,true,'starting recognition alone does not clear progress');
 sandbox.applyForeground({phase:'identified',phone_number:other,conversations:[]});
 assert.deepEqual(rows(),[],'a different identified number clears the earlier live view');
 const stale={...old,messages:[row('Stale archive row','incoming','08:00')]};
 sandbox.savedConversations=[stale];sandbox.currentConversation=stale;sandbox.currentConversationId=stale.id;
 const visibleWindow=(device,phoneNumber)=>sandbox.applyForeground({phase:'unconfirmed',phone_number:number,conversations:[stale],
  visible_window:{device,phone_number:phoneNumber,contact:number,messages:[a,b,c,d]}});
 progress([a,b,c,d]);
 assert.deepEqual(rows(),['Stale archive row'],'an ambiguous partial scan cannot overwrite the archive');
 visibleWindow('E',number);visibleWindow('D',other);
 assert.deepEqual(rows(),['Stale archive row'],'a verified window from another device or number is ignored');
 const revision=sandbox.workspaceRevision;
 visibleWindow('D',number);
 assert.deepEqual(rows(),expected,'complete same-recipient scan shows only the four phone rows in order');
 assert.match(sandbox.currentConversation.scope,/待核对保存/);
 assert.equal(sandbox.workspaceRevision,revision+1,'an older archive request cannot overwrite the verified window');
 archive('unconfirmed',stale);
 assert.deepEqual(rows(),expected,'an archive-only retry does not undo the exact phone window');
 sandbox.active='E';sandbox.workspaceDevice='E';
 sandbox.savedConversations=[];sandbox.currentConversation=null;sandbox.currentConversationId=null;
 progress([a,b,c,d]);
 assert.deepEqual(rows(),[],'progress from an earlier device does not enter the new device wall');
}

(async()=>{
 testProgressRetention();
 let finish;
 const applied=[],statuses=[],context={device:'D',allowed:true,busy:false};
 let value={device:'D',read_id:'read',revision:1,updated_at:Date.now()+1000,
  phone_number:'+12025550123',messages:[{text:'First'}]};
 const ctl=new ForegroundSyncController({client:'test',context:()=>context,status:text=>statuses.push(text),apply:r=>applied.push(r),
  request:async body=>body.action==='progress'?{phase:'reading_progress',progress:value}:
   body.action==='tick'?new Promise(resolve=>{finish=resolve;}):{phase:'prepared'}});
 ctl.retarget('D');ctl.sessionPrepared=true;ctl.number=value.phone_number;
 const pending=ctl.tick();
 assert.equal(statuses.length,0,'background polling does not flash a checking/loading label');
 await ctl.pollProgress();
 assert.equal(applied[0].phase,'reading_progress','first body must render while the main read request remains unresolved');
 await ctl.pollProgress();assert.equal(applied.length,1,'same snapshot is not rendered repeatedly');
 const previous= value;
 value={...value,phone_number:'+12025550124',revision:2};
 await ctl.pollProgress();assert.equal(applied.length,1,'a fresh progress file for a different chat must not render');
 value=previous;
 value={...value,revision:2,messages:[{text:'Older'},{text:'First'}]};
 await ctl.pollProgress();assert.equal(applied[1].progress.messages.length,2);
 context.device='E';await ctl.pollProgress();assert.equal(applied.length,2,'old-device progress cannot overwrite a new selection');
 context.device='D';finish({phase:'waiting',phone_number:ctl.number});await pending;
 assert.equal(ctl.progressWatch,null);
 assert.equal(statuses.at(-1),'已同步，等待新消息');
 ctl.nextAt=0;
 const verifiedTick=ctl.tick();
 const verified={phase:'unconfirmed',phone_number:ctl.number,visible_window:value};
 finish(verified);await verifiedTick;
 assert.equal(applied[2],verified,'a verified window reaches the view without an archive response');
 context.busy=true;ctl.beginProgress();value={...value,revision:3};
 await ctl.pollProgress();assert.equal(applied.length,4,'manual capture progress is visible despite the operation busy flag');
 value={...value,revision:4,updated_at:0};await ctl.pollProgress();assert.equal(applied.length,4,'stale capture files are ignored');
 ctl.endProgress();
 console.log('Read progress displays before request completion and survives stale archives; confirmed saves, revisions and context switches guarded');
})().catch(error=>{console.error(error);process.exitCode=1;});
