/* Foreground conversation reading. This is separate from notification scanning. */
// 内容签名：同 ID 会话只有这些字段全部一致才视为无变化（含绝对日期、
// 发送方式与已读时间变化，2026-12-03 协作评审）。
function wallReadingSignature(rows){
 return JSON.stringify((rows||[]).map(row=>[row.side,row.text,row.time,row.kind,row.date,row.date_label,
  row.bubble_status?.delivery,row.bubble_status?.sending_method,row.bubble_status?.read_time]));
}
const wallNumberKey=number=>String(number||'').replace(/\D/g,'');
function savedCoversReadingRows(saved,visible){
 if(!visible.length)return true;
 let next=0;
 for(const row of saved||[]){
  if(readingRowsMatch(row,visible[next])&&++next===visible.length)return true;
 }
 return false;
}
class ForegroundSyncController {
 constructor({request,context,apply,status,reconnectNotice=()=>{},baseline=()=>[],clock=()=>Date.now(),client=crypto.randomUUID(),signature=()=>'',afterPaint=callback=>callback()}){
   Object.assign(this,{request,context,apply,status,reconnectNotice,baseline,clock,client,signature,afterPaint});
  this.sendSerial=0;
  this.submissions=new Map();
  this.progressWatch=null;this.progressPending=null;
  this.generation=1;this.device=null;this.number=null;this.pending=null;this.nextAt=0;
  this.seekArmed=false;
  this.sessionDevice=null;this.preparePending=null;this.prepareAt=0;this.sessionPrepared=false;
  this.prepareTask=null;this.keepPreparedOffscreen=false;this.lastProbeGeneration=-1;
  this.probeAttempts=0;this.probeRetryTimer=null;this.probeReconnect=false;
  this.expectedSend=null;this.sendCheck=null;this.sendTimer=null;
  this.manualUntil=0;this.held=false;this.keysHeld=false;this.historyPaused=false;this.inputPaused=false;
  this.attempt=null;this.attemptSerial=0;
 }
 invalidate(){
  this.endProgress();
  clearTimeout(this.sendTimer);this.sendTimer=null;this.sendCheck=null;
  clearTimeout(this.probeRetryTimer);this.probeRetryTimer=null;
  if(this.probeReconnect){this.probeReconnect=false;this.reconnectNotice('');}
  const generation=this.generation++;
  this.pending?.abort();
  this.request({action:'cancel',client:this.client,generation}).catch(()=>{});
  this.nextAt=0;
 }
 retarget(device){
  if(device===this.device)return;
  this.finishAttempt('cancelled');
  this.releaseSession();this.device=device;this.number=null;this.seekArmed=false;this.historyPaused=false;this.inputPaused=false;this.held=false;this.keysHeld=false;
 }
 releaseSession(){
  const device=this.sessionDevice,generation=this.generation;
  this.preparePending?.abort();this.preparePending=null;
  this.sessionDevice=null;this.sessionPrepared=false;this.prepareAt=0;this.keepPreparedOffscreen=false;
  this.invalidate();this.seekArmed=false;
  this.expectedSend=null;
  this.submissions.clear();
  if(device)this.request({action:'release',client:this.client,generation,device}).catch(()=>{});
 }
 rebuildReading(device){
  const context=this.context();
  if(device!==context.device||!context.readingAvailable)return Promise.resolve({phase:'unavailable'});
  this.retarget(device);
  if(context.busy||this.preparePending||this.sendCheck)return Promise.resolve({phase:'busy'});
  this.finishAttempt('cancelled');this.invalidate();this.number=null;this.seekArmed=false;
  this.sessionPrepared=false;this.keepPreparedOffscreen=!context.allowed;
  return this.prepare(context,true);
 }
 prepare(context,rebuild=false){
  if(!rebuild){
   if(!context.allowed){
    if(this.sessionDevice&&!(this.keepPreparedOffscreen&&context.readingAvailable))this.releaseSession();
    return;
   }
   this.keepPreparedOffscreen=false;
   if(context.busy||this.held||this.keysHeld||this.seekArmed||this.pending||this.clock()<this.manualUntil||this.sessionPrepared||this.preparePending||this.clock()<this.prepareAt)return;
  }
  const device=this.device,generation=this.generation,abort=new AbortController();
  this.sessionDevice=device;this.preparePending=abort;this.prepareAt=this.clock()+2000;
  this.prepareTask=this.request({action:rebuild?'rebuild':'prepare',client:this.client,generation,device},abort.signal).then(result=>{
   if(abort.signal.aborted||device!==this.device||generation!==this.generation)return {phase:'cancelled'};
   this.sessionPrepared=result.phase==='prepared';
   if(rebuild&&this.sessionPrepared)this.status('短信识别连接已重建，请点击短信会话',false);
   if(!rebuild&&result.phase==='trust_required'&&!this.pending&&!this.number&&!this.seekArmed)this.showTrustRequired(result);
   return result;
  }).catch(error=>abort.signal.aborted?{phase:'cancelled'}:{phase:'error',message:error.message})
   .finally(()=>{if(this.preparePending===abort){this.preparePending=null;this.prepareTask=null;}});
  return this.prepareTask;
 }
 showTrustRequired(result){
  this.sessionPrepared=false;this.prepareAt=Infinity;this.nextAt=Infinity;
  this.status(result.message,false);
 }
 beginProgress(number=null){
   const watch={device:this.device||this.context().device,generation:this.generation,since:Date.now(),revision:null,number};
  this.progressWatch=watch;return watch;
 }
 endProgress(watch=null){
  if(watch&&this.progressWatch!==watch)return;
  this.progressWatch=null;this.progressPending?.abort();this.progressPending=null;
 }
 async pollProgress(){
  const watch=this.progressWatch,context=this.context();
  if(!watch||this.progressPending||!context.allowed||context.device!==watch.device||watch.generation!==this.generation)return;
  const abort=new AbortController();this.progressPending=abort;
  try{
   const result=await this.request({action:'progress',client:this.client,generation:watch.generation,device:watch.device},abort.signal);
   const value=result.progress,current=this.context();
   if(this.progressWatch!==watch||abort.signal.aborted||!current.allowed||current.device!==watch.device||
       !value||value.device!==watch.device||value.updated_at<watch.since||!value.messages?.length||
       (watch.number&&wallNumberKey(value.phone_number)!==wallNumberKey(watch.number)))return;
   const revision=value.read_id+':'+value.revision;
   if(revision===watch.revision)return;
   watch.revision=revision;
   this.apply({phase:'reading_progress',progress:value});
   this.status('正在补充会话，已有内容保留',false);
  }catch(error){}finally{if(this.progressPending===abort)this.progressPending=null;}
 }
 retryProbe(reconnect=false){
  if(this.probeAttempts>=3)return false;
  this.invalidate();this.number=null;this.seekArmed=true;
  this.probeReconnect=reconnect;
  this.nextAt=this.clock()+(reconnect?3000:300);
  const generation=this.generation;
  const schedule=()=>{
   this.probeRetryTimer=null;
   if(generation!==this.generation||!this.seekArmed)return;
   const remaining=this.nextAt-this.clock();
   if(remaining<=0){void this.tick();return;}
   if(reconnect)this.reconnectNotice('未读取到手机页面元素，'+Math.ceil(remaining/1000)+' 秒后自动重连读取服务');
   this.probeRetryTimer=setTimeout(schedule,reconnect?Math.min(1000,remaining):remaining);
  };
  schedule();
  this.status(reconnect?'手机页面读取无响应，准备自动重连':'会话尚未稳定，正在重试识别号码',false);
  return true;
 }
 // 一次进入 = 从手指抬起（tap-complete）到阅读区首批合格气泡呈现。
 // attempt_id 随 probe/tick 透传后端；最终用 wall_presentation 上报结果。
 beginAttempt(tapReleasedAt){
  if(this.attempt)this.finishAttempt('cancelled');
   const id=this.client.replace(/[^a-zA-Z0-9_-]/g,'').slice(0,40)+'-'+(++this.attemptSerial);
  const startedAt=(typeof tapReleasedAt==='number'&&tapReleasedAt>0&&tapReleasedAt<this.clock()+60_000)?tapReleasedAt:this.clock();
   const attempt={id,device:this.device,startedAt,baseline:wallReadingSignature([]),reported:false,timer:0};
  attempt.timer=setTimeout(()=>this.finishAttempt('timeout'),30_000);
  this.attempt=attempt;
 }
 presentAfterPaint(source,number,messages){
   const attempt=this.attempt,generation=this.generation,signature=this.signature();
   if(!attempt||!this.number||wallNumberKey(number)!==wallNumberKey(this.number)||!messages?.length)return;
   this.afterPaint(()=>{
    const context=this.context();
    if(this.attempt!==attempt||this.generation!==generation||!context.allowed||context.device!==attempt.device||
       wallNumberKey(number)!==wallNumberKey(this.number)||this.signature()!==signature)return;
    this.reportPresentation('presented',source,{number,messages});
   });
 }
 reportPresentation(outcome,source=null,{number=null,messages=null}={}){
  const attempt=this.attempt;
  if(!attempt||attempt.reported)return;
  if(outcome==='presented'){
   if(!source)return;
   if(!Array.isArray(messages)||!messages.length)return;
    if(!this.number||wallNumberKey(number)!==wallNumberKey(this.number))return;
   // 旧缓存及未衔接的旧记录不算成功：内容必须比进入前有变化。
   if(this.signature()===attempt.baseline)return;
  }
  attempt.reported=true;clearTimeout(attempt.timer);attempt.timer=0;
  const elapsed_ms=Math.max(0,Math.round(this.clock()-attempt.startedAt));
  const body={action:'wall_presentation',client:this.client,generation:this.generation,device:attempt.device,
   attempt_id:attempt.id,outcome,elapsed_ms};
  if(outcome==='presented')body.source=source;
  this.request(body).catch(()=>{});
  // 一次进入只有一次结果：上报即结束，后续绘制/失败不再重复上报。
  this.attempt=null;
 }
 finishAttempt(outcome){
  this.reportPresentation(outcome);
  const attempt=this.attempt;
  if(attempt){clearTimeout(attempt.timer);attempt.timer=0;this.attempt=null;}
 }
 prepareSend(number,text,id=null){
  if(!number||typeof text!=='string'||!text.trim())return null;
  return {id:id||this.client+':'+(++this.sendSerial),device:this.device||this.context().device,
   number,text,baseline:this.baseline(number)};
 }
 expectSend(number,text,id=null,prepared=null){
  if(number)this.expectedSend=prepared||this.prepareSend(number,text,id)||{number,text:null};
 }
 startSendCheck(receipt=this.expectedSend){
  const number=receipt?.number||this.number;
  if(!number||!this.context().allowed)return false;
  const expected=receipt?.text??null;
  this.invalidate();this.seekArmed=false;
  this.historyPaused=false;this.inputPaused=false;this.held=false;this.keysHeld=false;
  this.sendCheck={number,expected,attempts:0,generation:this.generation,device:this.device,
   sendExpected:!!receipt,receipt};
  void this.checkSent();
  return true;
 }
 async checkSent(){
  const task=this.sendCheck,context=this.context();
  if(!task)return;
  if(task.generation!==this.generation||task.device!==context.device||!context.allowed){
   if(this.sendCheck===task)this.sendCheck=null;
   return;
  }
  const later=()=>{
   if(this.sendCheck!==task)return;
   if(task.attempts>=3){
    this.sendCheck=null;
    if(!task.sendExpected){this.number=null;this.activity('tap-complete');return;}
    this.status('发送结果待核对，请检查手机会话',false);return;
   }
   this.sendTimer=setTimeout(()=>{this.sendTimer=null;void this.checkSent();},300);
  };
  if((context.inputBusy??context.busy)||this.pending){later();return;}
  const abort=new AbortController();this.pending=abort;task.attempts++;
  this.status('正在核对发送后的最新气泡',false);
  try{
   const result=await this.request({action:'sent_tail',client:this.client,generation:task.generation,
    device:task.device,phone_number:task.number,expected_text:task.expected},abort.signal);
   if(this.sendCheck!==task||abort.signal.aborted||this.context().device!==task.device||!this.context().allowed)return;
   if(result.phase==='send_saved'){
    this.sendCheck=null;if(this.expectedSend===task.receipt)this.expectedSend=null;this.number=result.phone_number;this.nextAt=this.clock()+2000;
    result.confirmed_receipt_id=task.receipt?.id;
    this.apply(result);this.status('已核对最新气泡',false);return;
   }
   if(result.phase==='trust_required'){this.sendCheck=null;this.showTrustRequired(result);return;}
   if(result.phase==='send_changed'){
    this.sendCheck=null;this.expectedSend=null;this.number=null;
    // Detach the pending bubble from the stale conversation. The actual
    // number is reported so the bubble can be re-attached elsewhere later.
    if(result.expected_number&&task.receipt)window.removeOutgoingReceipt?.(task.device,result.expected_number,task.receipt.id);
    this.activity('tap-complete');return;
   }
   if(result.phase==='cancelled'){
    this.sendCheck=null;this.expectedSend=null;this.status('会话已变化，本次发送结果待核对',false);return;
   }
   later();
  }catch(error){if(!abort.signal.aborted)later();}
  finally{if(this.pending===abort)this.pending=null;}
 }
 activity(kind,details={}){
  this.retarget(this.context().device);
  if(this.probeReconnect){this.seekArmed=false;this.invalidate();}
  clearTimeout(this.probeRetryTimer);this.probeRetryTimer=null;
  const now=this.clock();
  if(kind==='paste-ready'){
   if(this.number&&typeof details.text==='string')this.expectSend(this.number,details.text,details.id);
   return;
  }
  if(kind==='send-start'){
   if(details.id){
    this.submissions.set(details.id,this.expectedSend);
    this.expectedSend=null;
    while(this.submissions.size>32)this.submissions.delete(this.submissions.keys().next().value);
   }
   return;
  }
  if(kind==='send-complete'){
   const receipt=details.id?this.submissions.get(details.id):this.expectedSend;
   if(details.id)this.submissions.delete(details.id);
   if(receipt?.device===this.device&&typeof receipt.text==='string'&&receipt.text.trim()&&this.context().allowed){
    this.apply({phase:'send_acknowledged',phone_number:receipt.number,after_send:true,receipt});
   }
   this.startSendCheck(receipt);
   if(this.expectedSend===receipt)this.expectedSend=null;
   return;
  }
  if(kind==='tap-complete'){
   const context=this.context();
   if(!context.allowed)return;
   if(!this.historyPaused&&(this.expectedSend||this.number)&&this.startSendCheck())return;
   if(this.lastProbeGeneration===this.generation)this.invalidate();
   this.beginAttempt(details.tapReleasedAt);
   this.nextAt=0;
   this.probeAttempts=0;
   this.number=null;this.seekArmed=true;this.historyPaused=false;this.inputPaused=false;
   this.manualUntil=now;this.held=false;this.keysHeld=false;
   this.apply({phase:'identified',conversations:[]});
   this.status('点击已确认，正在识别会话号码',false);
   setTimeout(()=>void this.tick(),0);
   return;
  }
  if(this.sendCheck)this.invalidate();
  this.seekArmed=false;
  if(kind==='select'){this.finishAttempt('cancelled');this.releaseSession();this.number=null;}
  if(this.pending)this.invalidate();
  this.manualUntil=now+(kind==='pointer-start'||kind==='pointer-end'?400:1800);
  if(kind==='pointer-start'){this.held=true;this.inputPaused=false;}
  if(kind==='pointer-end')this.held=false;
  if(kind==='key-state')this.keysHeld=details.keysHeld===true;
  if(kind==='scroll')this.historyPaused=true;
  if(kind==='select'){this.historyPaused=false;this.inputPaused=false;this.held=false;this.keysHeld=false;}
  if(kind==='key'||kind==='paste')this.inputPaused=false;
  if(kind==='key'&&details.editing===true)this.expectedSend=null;
  if(kind==='key'&&this.number&&!this.expectedSend)this.expectedSend={number:this.number,text:null};
 }
 resume(){
  this.historyPaused=false;this.inputPaused=false;this.held=false;this.manualUntil=this.clock()+300;
  this.invalidate();
  if(!this.number){this.seekArmed=false;this.status('点击手机会话以识别号码',false);}
 }
 stop(){this.releaseSession();this.held=false;this.keysHeld=false;}
 async tick(){
  const context=this.context();
  this.retarget(context.device);
  if(this.sendCheck)return;
  this.prepare(context);
  if(!this.number&&!this.seekArmed){
   if(this.nextAt!==Infinity)this.status(context.allowed?'点击短信会话以识别号码':!context.allowed?'等待当前手机操作区可见':'等待手机画面点击',false);
   return;
  }
  const paused=!context.allowed||context.busy||this.held||this.keysHeld||this.historyPaused||this.inputPaused||this.clock()<this.manualUntil;
  if(paused){
   if(this.pending)this.invalidate();
   if(this.probeReconnect&&!(context.allowed&&context.busy)){this.invalidate();this.seekArmed=false;}
   if(!this.number&&!(context.allowed&&context.busy&&this.seekArmed))this.seekArmed=false;
   this.status(this.historyPaused?'手机滚动后已暂停':this.inputPaused?'手机输入框已有草稿，已暂停':context.busy?'正在人工操作，自动读取让路':!context.allowed?'等待当前手机操作区可见':'等待人工操作结束',this.historyPaused||this.inputPaused);
   return;
  }
  if(this.pending||this.probeRetryTimer!==null||this.clock()<this.nextAt)return;
  const device=this.device,generation=this.generation,abort=new AbortController();
  const action=this.number?'tick':'probe';
  const reconnecting=action==='probe'&&this.probeReconnect;
  this.sessionDevice=device;
  if(action==='probe'){this.seekArmed=false;this.lastProbeGeneration=generation;this.probeAttempts++;}
  this.pending=abort;
   const progressWatch=action==='tick'?this.beginProgress(this.number):null;
  if(action==='probe'){
   const message=reconnecting?'正在自动重连短信读取服务…':'正在识别刚点击的会话号码';
   this.status(message,false);
   if(reconnecting)this.reconnectNotice(message);
  }
  try{
   if(action==='probe'&&this.prepareTask)await this.prepareTask;
   if(generation!==this.generation||abort.signal.aborted)return;
   const result=await this.request({action,client:this.client,generation,device,
    ...(this.attempt?.id?{attempt_id:this.attempt.id}:{}),
    ...(action==='probe'?{probe_attempt:this.probeAttempts}:{}),
    ...(reconnecting?{reconnect_after_countdown:true}:{})},abort.signal);
   const current=this.context();
   if(generation!==this.generation||device!==current.device||!current.allowed||abort.signal.aborted)return;
   if(current.busy){if(action==='probe')this.retryProbe();return;}
   if(result.phase==='trust_required'){this.finishAttempt('trust_required');this.showTrustRequired(result);return;}
   if(action==='tick'&&result.phase==='awaiting_tap'&&this.number){
    // Cancelling a read advances the client generation. Its new backend state
    // has no verified recipient, even while this view still displays a number.
    if(this.retryProbe())return;
    this.number=null;this.seekArmed=false;this.nextAt=Infinity;
    this.status('读取已中断，请点击当前短信会话重新识别',false);return;
   }
   if(action==='probe'&&['not_found','busy','awaiting_tap','error'].includes(result.phase)){
    if(this.retryProbe(result.reconnect_pending===true))return;
    if(result.phase==='busy'){this.nextAt=this.clock()+1000;return;}
    if(result.phase==='awaiting_tap'){this.nextAt=Infinity;return;}
    this.nextAt=Infinity;this.seekArmed=false;
    this.finishAttempt(result.phase);
    this.status(reconnecting?'短信读取暂未恢复，请再次点击短信会话重试。':
     result.message||(result.phase==='not_found'?'请打开短信会话，再点一次手机画面':'短信读取未完成，请再次点击短信会话重试。'),false);
    return;
   }
   // A successful identification starts the read immediately; the visible
   // bubbles of a fresh conversation must reach the wall within seconds.
   const followupDelay=action==='probe'&&result.phase==='identified'?0:Math.max(300,Number(result.next_seconds||2)*1000);
   this.nextAt=result.phase==='not_found'?Infinity:this.clock()+followupDelay;
   if(result.phase==='error'){
    this.sessionPrepared=false;
    if(action==='probe')this.nextAt=Infinity;
    this.finishAttempt('error');
   }
   if(result.clear_conversation){this.number=null;this.seekArmed=false;}
   if(result.phone_number)this.number=result.phone_number;
   if(action==='probe'&&result.phase==='identified'&&this.attempt){
    const cached=result.conversations?.find(record=>wallNumberKey(record.phone_number)===wallNumberKey(this.number));
    this.attempt.baseline=wallReadingSignature(cached?.messages);
   }
   if(result.conversations||result.visible_window)this.apply(result);
   if(result.phase==='input_paused'){this.inputPaused=true;this.finishAttempt('paused');}
   const labels={identified:'已识别号码，准备自动读取',not_found:'本次未识别，等待下一次手机画面点击',awaiting_tap:'点击手机会话以识别号码',saved:'已同步，等待新消息',waiting:result.message||'已同步，等待新消息',
    changed:'发现变化，准备补读',unconfirmed:'气泡衔接未确认，历史已保留',seeking:'等待打开短信会话',
    busy:action==='probe'?'本次未识别：人工任务繁忙，等待下一次手机画面点击':'人工任务优先，稍后继续',input_paused:'手机输入框已有草稿，已暂停',error:result.message||'读取未完成'};
   this.status(labels[result.phase]||'等待当前会话更新',this.inputPaused);
  }catch(error){
   if(!abort.signal.aborted&&generation===this.generation&&action==='probe'&&this.retryProbe())return;
   if(!abort.signal.aborted&&generation===this.generation){
    this.nextAt=Infinity;this.seekArmed=false;this.finishAttempt('error');
    this.status(reconnecting?'短信读取暂未恢复，请再次点击短信会话重试。':'本次识别未完成，请再次点击手机会话重试',false);
   }
  }finally{
   if(reconnecting&&generation===this.generation){this.probeReconnect=false;this.reconnectNotice('');}
   if(this.pending===abort)this.pending=null;
   if(progressWatch)this.endProgress(progressWatch);
  }
 }
}

if(typeof module!=='undefined'&&module.exports)module.exports={ForegroundSyncController};
else {
 const status=document.getElementById('foreground-status'),resume=document.getElementById('foreground-resume');
 const reconnectNotice=document.createElement('div');
 reconnectNotice.className='foreground-reconnect-notice';reconnectNotice.setAttribute('role','status');
 reconnectNotice.hidden=true;phoneViewport.append(reconnectNotice);
 function applyForeground(result){
  const visibleWindow=result.phase==='unconfirmed'?result.visible_window:null;
  if(result.phase==='reading_progress'||visibleWindow){
   const value=visibleWindow||result.progress;
   if(value.device!==workspaceDevice||workspaceDevice!==active)return;
   const number=wallNumberKey(value.phone_number);
   if(visibleWindow&&(workspaceBusy||phonePastePending||!number||
     number!==wallNumberKey(result.phone_number)||number!==wallNumberKey(window.ForegroundSync.number)||
     !Array.isArray(value.messages)||!value.messages.length))return;
   window.ForegroundSync.number=value.phone_number;
   const sameNumber=wallNumberKey(currentConversation?.phone_number)===number;
   const rows=visibleWindow?value.messages:mergeReadingRows(sameNumber?currentConversation.messages:[],value.messages,{progress:true});
   const id=visibleWindow?'live-window:'+number:'live:'+value.read_id;
   if(visibleWindow&&currentConversationId===id&&wallReadingSignature(currentConversation?.messages)===wallReadingSignature(rows))return;
   const scope='已显示 '+rows.length+' 条；'+(visibleWindow?'待核对保存。':'正在补充读取，已有历史保留。');
   const conversation={id,phone_number:value.phone_number,contact:value.contact,messages:rows,ui_reading:true,
    source:visibleWindow?'native-visible-window':'native-reading-progress',scope};
   if(visibleWindow)++workspaceRevision;
   savedConversations=savedConversations.filter(c=>!c.ui_reading);
   savedConversations.unshift(conversation);currentConversationId=conversation.id;
   renderConversation({preserveInput:sameNumber});
   window.ForegroundSync?.presentAfterPaint?.('progress',value.phone_number,rows);
   return;
  }
  if(result.phase==='send_acknowledged'){
   const receipt=result.receipt;
   if(receipt.device!==workspaceDevice||workspaceDevice!==active)return;
   const number=currentConversation?.phone_number||window.ForegroundSync.number;
   if(String(number||'').replace(/\D/g,'')!==String(receipt.number).replace(/\D/g,''))return;
   if(acknowledgeOutgoing(receipt)){
    renderConversation({preserveInput:true});
    scrollReadingToBottom();
   }
   return;
  }
  const finishingRead=currentConversation?.ui_reading===true;
  if(workspaceBusy||phonePastePending||workspaceDevice!==active)return;
  const records=result.conversations||[];
  const displayedNumber=wallNumberKey(currentConversation?.phone_number);
  const recordNumber=wallNumberKey(records[0]?.phone_number);
  const resultNumber=wallNumberKey(result.phone_number)||recordNumber;
  const sameContact=!!displayedNumber&&displayedNumber===recordNumber;
  if(result.phase==='identified'&&!records.length&&currentConversation&&(!resultNumber||resultNumber===displayedNumber))return;
  if(finishingRead&&displayedNumber&&resultNumber===displayedNumber&&(!recordNumber||sameContact)){
   const confirmed=result.phase==='saved'||result.phase==='send_saved';
   if(!confirmed||!savedCoversReadingRows(records[0]?.messages,currentConversation.messages)){
    const scope='已显示 '+currentConversation.messages.length+' 条，新增气泡待核对保存。';
    if(currentConversation.scope!==scope){currentConversation.scope=scope;notice(scope);}
    return;
   }
  }
  // 已保存序列覆盖当前会话的进度后，直接用保存数据替换阅读区。
  if(result.confirmed_receipt_id){
   readingOutgoingRows(workspaceDevice,result.phone_number,records[0]?.messages||[]);
   saveOutgoingReceipts(workspaceDevice,result.phone_number,
    outgoingReceipts(workspaceDevice,result.phone_number).filter(r=>r.id!==result.confirmed_receipt_id));
  }
  const keptDraft=draftEl.value,keptBlocked=sendBlocked;
  // 2026-12-03 上墙评审：墙文件 ID 固定，同一会话后端会从 1 条更新到 2 条
  // （新增气泡、绝对日期、发送方式、已读时间）。仅当后端记录与当前渲染
  // 内容完全一致时才跳过重绘，内容有变化必须渲染。
  if(!result.confirmed_receipt_id&&currentConversationId===(records[0]?.id||null)&&currentConversation?.phone_number===window.ForegroundSync.number
   &&wallReadingSignature(currentConversation?.messages)===wallReadingSignature(records[0]?.messages))return;
  const containers=[messagesEl,document.querySelector('.work-panel')].filter(Boolean);
  const sameNumber=currentConversation?.phone_number===window.ForegroundSync.number;
  const positions=containers.map(node=>({node,top:node.scrollTop||0,
   bottom:node.scrollHeight-node.clientHeight-(node.scrollTop||0)<32}));
  ++workspaceRevision;savedConversations=records;currentConversationId=records[0]?.id||null;
  renderConversation({preserveInput:sameContact===true});
  if(sameContact&&(result.after_send||finishingRead)){draftEl.value=keptDraft;sendBlocked=keptBlocked;resizeDraft();syncWorkspaceControls();}
  if(!currentConversation)document.getElementById('peer-phone').textContent=window.ForegroundSync.number||'—';
  for(const {node,top,bottom} of positions)node.scrollTop=!sameNumber||bottom?node.scrollHeight:top;
  if(result.phase==='saved'){
   window.ForegroundSync?.presentAfterPaint?.('saved',result.phone_number||records[0]?.phone_number,records[0]?.messages);
  }
 }
 window.ForegroundSync=new ForegroundSyncController({
  request:async(body,signal)=>{
   const response=await fetch('/api/foreground',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body),signal:signal?AbortSignal.any([signal,AbortSignal.timeout(80000)]):AbortSignal.timeout(10000),keepalive:['cancel','release'].includes(body.action)});
   const result=await response.json();if(!response.ok||result.error)throw Error(result.error||'自动读取请求失败');return result;
  },
  context:()=>{
   const device=latest.find(row=>row.udid===active),rect=phoneViewport.getBoundingClientRect();
   const readingAvailable=!!(active&&workspaceDevice===active&&!devicePreview&&!document.hidden&&
    controlOwner===active&&!controlPaused&&device?.ready&&device.enabled!==false&&!device.readonly);
   return {device:active,readingAvailable,allowed:readingAvailable&&rect.bottom>0&&rect.top<window.innerHeight,
    busy:busy||workspaceBusy||!!phonePastePending||!!draftEl.value.trim()||!!generatedDraft||refreshingDevices,
    inputBusy:busy||workspaceBusy||!!phonePastePending||refreshingDevices};
  },apply:applyForeground,
  reconnectNotice:text=>{reconnectNotice.textContent=text;reconnectNotice.hidden=!text;},
  baseline:number=>outgoingBaseline(workspaceDevice,number),
  signature:()=>wallReadingSignature(currentConversation?.messages),
  afterPaint:callback=>requestAnimationFrame(()=>requestAnimationFrame(callback)),
  status:(text,paused)=>{const label='自动读取：'+text;if(status.textContent!==label)status.textContent=label;resume.hidden=!paused;}
 });
 resume.addEventListener('click',()=>window.ForegroundSync.resume());
 window.addEventListener('message',event=>{
  if(event.data?.type!=='phone-activity')return;
  const card=cards.get(active);
  if(!card?.frame||event.source!==card.frame.contentWindow||event.origin!==card.origin)return;
  if(['pointer-start','pointer-end','tap-complete','send-start','send-complete','scroll','key','key-state','paste','paste-ready'].includes(event.data.kind))window.ForegroundSync.activity(event.data.kind,{keysHeld:event.data.keysHeld===true,editing:event.data.editing===true,text:event.data.text,id:event.data.id,tapReleasedAt:event.data.tapReleasedAt});
 });
 document.addEventListener('visibilitychange',()=>{if(document.hidden)window.ForegroundSync.stop();});
 const timer=setInterval(()=>{void window.ForegroundSync.tick();void window.ForegroundSync.pollProgress();},500);
 window.addEventListener('pagehide',()=>{clearInterval(timer);window.ForegroundSync.stop();});
}
