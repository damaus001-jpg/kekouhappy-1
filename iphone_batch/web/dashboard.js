/* A thumbnail wall; the existing viewers remain the only video subscribers. */
class GlobalMonitor {
 constructor({pick, menu, refresh, sort}) {
  Object.assign(this,{pick,menu,refresh,sort});this.visible=true;this.tiles=new Map();this.sequence=0;
  this.grid=document.getElementById('monitor-grid');
  this.section=document.getElementById('global-monitor');
  // 实时画面列表栏：实时画面左侧竖排的手机编号按钮栏（DOM 节点 id=current-display-devices）。
  this.screenListBar=document.getElementById('current-display-devices');this.screenListBarSignature='';this.displayOrder=[];
  const taskListButton=document.getElementById('sms-task-list-open');
  if(taskListButton)taskListButton.replaceChildren(document.createTextNode('任务'),document.createElement('br'),document.createTextNode('列表'));
  const statsEntryButton=document.getElementById('daily-stats-open');
  if(statsEntryButton)statsEntryButton.replaceChildren(document.createTextNode('今日'),document.createElement('br'),document.createTextNode('统计'));
  this.layoutButton=document.getElementById('monitor-layout');
  this.sizeSlider=document.getElementById('monitor-size');this.sizeLabel=document.getElementById('monitor-size-value');
  this.sizes={};for(const mode of ['single','double'])try{const n=Number(localStorage.getItem('monitor-size-'+mode));if(n>=50&&n<=480)this.sizes[mode]=n;}catch{}
  let single=false;try{single=localStorage.getItem('monitor-layout')==='single';}catch{}
  this.setLayout(single,false);
  this.layoutButton.addEventListener('click',()=>this.setLayout(!this.single));
  this.sizeSlider.addEventListener('input',()=>{
   const mode=this.single?'single':'double';this.sizes[mode]=Number(this.sizeSlider.value);
   try{localStorage.setItem('monitor-size-'+mode,String(this.sizes[mode]));}catch{}
   this.updateSize();
  });
  this.resizeObserver=new ResizeObserver(()=>this.updateSize());this.resizeObserver.observe(this.grid);
  document.getElementById('monitor-refresh').addEventListener('click',refresh);
  document.getElementById('monitor-sort').addEventListener('change',event=>sort(event.target.value));
  window.addEventListener('message',event=>this.receive(event));
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)this.tick();});
  this.timer=setInterval(()=>this.tick(),250);
  window.addEventListener('pagehide',()=>{clearInterval(this.timer);this.resizeObserver.disconnect();for(const tile of this.tiles.values())this.revoke(tile);});
 }
 setLayout(single,persist=true){
  this.single=single;this.section.dataset.layout=single?'single':'double';this.grid.scrollLeft=0;
  this.layoutButton.textContent=single?'双排显示':'单排显示';this.layoutButton.setAttribute('aria-pressed',String(single));
  if(persist)try{localStorage.setItem('monitor-layout',single?'single':'double');}catch{}
  this.updateSize();
 }
 updateSize(){
  const mode=this.single?'single':'double',gap=parseFloat(getComputedStyle(this.grid).columnGap)||12;
  const preferred=this.sizes[mode]??(this.single?Math.max(50,Math.min(480,(this.grid.clientWidth-gap*4)/5)):160);
  const count=Math.max(1,Math.floor((this.grid.clientWidth+gap)/(preferred+gap)));
  const width=this.single?preferred:Math.max(1,(this.grid.clientWidth-gap*(count-1))/count);
  this.grid.style.setProperty('--monitor-tile-width',width+'px');
  // Preserve the sorted reading order across each visible pair of rows.
  [...this.grid.children].forEach((tile,index)=>{
   tile.style.gridRow=this.single?'':String(Math.floor(index/count)%2+1);
   tile.style.gridColumn=this.single?'':String(Math.floor(index/(count*2))*count+index%count+1);
  });
  this.sizeSlider.value=String(Math.round(preferred));this.sizeLabel.textContent=Math.round(width)+' px';
 }
 openWorkbench(){document.querySelector('main').scrollIntoView({behavior:'smooth',block:'start'});}
 scrollToTop(){document.getElementById('global-monitor').scrollIntoView({behavior:'smooth',block:'start'});}
 revoke(tile){if(tile.url){URL.revokeObjectURL(tile.url);tile.url=null;}}
 render(ordered,cards,sortValue) {
  this.cards=cards;
  this.displayOrder=ordered;
  const connected=new Set(ordered.map(row=>row.device.udid));
  for(const [id,tile] of this.tiles)if(!connected.has(id)){this.revoke(tile);tile.node.remove();this.tiles.delete(id);}
  document.getElementById('monitor-count').textContent=ordered.length+' 台设备 · '+[...this.tiles.values()].filter(tile=>tile.url&&tile.device?.ready).length+' 台已显示 · '+ordered.filter(row=>row.device.ready).length+' 台投屏就绪';
  document.getElementById('monitor-empty').hidden=ordered.length!==0;
  document.getElementById('monitor-sort').value=sortValue;
  const now=Date.now();
  ordered.forEach(({device,index,label,followupCount},position)=>{
   let tile=this.tiles.get(device.udid);
   if(!tile){
    const node=document.createElement('button');node.type='button';node.className='monitor-tile';node.dataset.udid=device.udid;
    const heading=document.createElement('span');heading.className='monitor-tile-heading';
    const flip=document.createElement('span');flip.className='monitor-device-flip';
    const number=document.createElement('strong'),backLabel=document.createElement('strong');number.className='monitor-device-front';backLabel.className='monitor-device-back';backLabel.textContent='待跟进';flip.append(number,backLabel);
    const badge=document.createElement('span');badge.className='monitor-badge';
    const mark=document.createElement('span');mark.className='monitor-mark';mark.hidden=true;heading.append(flip,mark,badge);
    const screen=document.createElement('span');screen.className='monitor-screen';
    const image=document.createElement('img');image.alt='';image.hidden=true;image.draggable=false;
    const placeholder=document.createElement('span');placeholder.className='monitor-placeholder';screen.append(image,placeholder);
    node.append(heading,screen);
    tile={node,number,flip,backLabel,badge,mark,image,placeholder,nextAt:now+position*1500/Math.max(1,ordered.length),url:null,received:0,pending:null};
    node.addEventListener('click',()=>this.pick(device.udid));
    node.addEventListener('contextmenu',event=>this.menu(event,tile.device,tile.index));
    this.tiles.set(device.udid,tile);
   }
   tile.device=device;tile.index=index;
   tile.node.classList.toggle('monitor-selected',device.udid===this.selected);
   const frame=cards.get(device.udid)?.frame;
   if(tile.frame!==frame){tile.frame=frame;tile.pending=null;tile.received=0;tile.firstRequestAt=0;this.revoke(tile);tile.image.hidden=true;tile.image.removeAttribute('src');}
   tile.number.textContent='设备 '+label.number;
   const hasFollowup=followupCount>0||label.followup===true;
   tile.flip.classList.toggle('has-followup',hasFollowup);
   tile.backLabel.hidden=!hasFollowup;
   const pendingIm=label.pending_im===true,pendingCard=label.pending_card===true,smsPaused=device.sms_paused===true;
   tile.node.classList.toggle('pending-im',pendingIm);
   tile.node.classList.toggle('pending-card',pendingCard);
   tile.node.classList.toggle('paused-send',smsPaused);
   tile.mark.textContent=smsPaused?'发送已暂停':(pendingCard?(pendingIm?'待换卡·待解IM':'待换卡'):pendingIm?'待解IM':'');
   tile.mark.hidden=!tile.mark.textContent;
   const count=device.notifications?.card_count??device.notifications?.items?.length??0;
   tile.badge.textContent=count?String(count):'';tile.badge.hidden=!count;
   tile.node.title=device.name+' · '+device.udid.slice(-8)+(smsPaused?' · 发送已暂停':'')+(pendingCard?' · 待换卡':'')+(pendingIm?' · 待解IM':'')+(followupCount?' · 待跟进 '+followupCount:label.followup?' · 待跟进':'')+' · 点击进入操作；右键管理设备';
   tile.node.setAttribute('aria-label','设备 '+label.number+'，'+(smsPaused?'发送已暂停，':(pendingCard?(pendingIm?'待换卡、待解IM':'待换卡'):pendingIm?'待解IM':''))+(device.ready?'，点击进入操作':(device.error||'正在准备投屏')));
   this.updateState(tile,now);this.grid.append(tile.node);
  });
  this.updateSize();
  this.syncScreenListBar();
 }
 syncScreenListBar(){
  if(!this.screenListBar)return;
  const entries=this.displayOrder.filter(({device})=>{
   const tile=this.tiles.get(device.udid);return !!(tile?.url&&device.ready);
  });
  const signature=[this.selected||'',...entries.map(({device,label})=>device.udid+':'+label.number+(label.pending_im===true?':im':'')+(label.pending_card===true?':card':'')+(device.sms_paused===true?':paused':''))].join('|');
  if(signature===this.screenListBarSignature)return;
  const newSmsButton=document.getElementById('new-sms-task');
  const taskListButton=document.getElementById('sms-task-list-open');
  const statsButton=document.getElementById('daily-stats-open');
  this.screenListBarSignature=signature;this.screenListBar.replaceChildren();this.screenListBar.hidden=false;
  if(newSmsButton)this.screenListBar.append(newSmsButton);
  if(taskListButton)this.screenListBar.append(taskListButton);
  if(statsButton)this.screenListBar.append(statsButton);
  for(const {device,index,label} of entries){
   const button=document.createElement('button');button.type='button';button.className='current-display-device';
   if(label.pending_im===true)button.classList.add('pending-im');
   if(label.pending_card===true)button.classList.add('pending-card');
   if(device.sms_paused===true)button.classList.add('paused-send');
   button.textContent=label.number;
   button.title='切换到 '+label.number+(device.sms_paused===true?' · 发送已暂停':'')+(label.pending_card===true?' · 待换卡':'')+(label.pending_im===true?' · 待解IM':'');
   button.setAttribute('aria-pressed',String(device.udid===this.selected));
   button.setAttribute('aria-haspopup','menu');
   if(device.udid===this.selected)button.classList.add('current');
   button.addEventListener('click',()=>this.pick(device.udid));
   button.addEventListener('contextmenu',event=>this.menu(event,device,index));
   button.addEventListener('keydown',event=>{
    if(event.key==='ContextMenu'||(event.shiftKey&&event.key==='F10')){
     const bounds=button.getBoundingClientRect();
     this.menu({preventDefault:()=>event.preventDefault(),clientX:bounds.left,clientY:bounds.bottom},device,index);
    }
   });
   this.screenListBar.append(button);
  }
 }
 updateState(tile,now){
  const ready=tile.device.ready,stale=tile.received&&now-tile.received>10000;
  const waiting=ready&&!tile.received&&tile.firstRequestAt&&now-tile.firstRequestAt>15000;
  tile.node.classList.toggle('monitor-stale',!!stale||tile.streamState==='retrying'||!ready);
  const alert=tile.device.enabled!==false&&((!ready&&!tile.device.reconnecting&&!tile.device.trust_pending)||!!stale||tile.streamState==='retrying');
  tile.node.classList.toggle('monitor-offline-alert',!!alert);
  tile.placeholder.hidden=!!tile.url;
  const status=tile.device.enabled===false?'已断开，右键选择“接入此台”':tile.device.trust_pending?'正在检查并修复信任，如手机弹窗请确认':tile.device.reconnecting?(tile.device.reconnect_stage==='trusting'?'正在检查并修复信任，如手机弹窗请确认':'正在重新连接，请稍候'):!ready?tile.device.error||tile.device.reconnect_error||'正在准备手机画面，请稍候':stale?'更新中断，保留上次画面':tile.streamState==='retrying'?'画面重连中':waiting?'暂未收到手机画面，可右键重新连接此设备':tile.received?'画面已显示':'正在等待手机画面';
  tile.placeholder.textContent=status;
  tile.node.setAttribute('aria-label',tile.number.textContent+'，'+status+'；点击进入操作，右键管理设备');
 }
 tick(){
  if(!this.visible||document.hidden||!this.cards)return;
  const now=Date.now();
  for(const [id,tile] of this.tiles){
   this.updateState(tile,now);
   if(!tile.device.ready||!tile.frame||now<tile.nextAt)continue;
   if(tile.pending&&now-tile.requested<6000)continue;
   const card=this.cards.get(id);if(card?.frame!==tile.frame)continue;
   tile.pending='monitor-'+(++this.sequence);tile.requested=now;tile.nextAt=now+1500;if(!tile.firstRequestAt)tile.firstRequestAt=now;
   card.frame.contentWindow.postMessage({type:'monitor-snapshot',id:tile.pending},card.origin);
  }
 }
 receive(event){
  if(event.data?.type!=='monitor-snapshot-result'||!this.visible)return;
  for(const [id,tile] of this.tiles){
   const card=this.cards?.get(id);
   if(!card?.frame||event.source!==card.frame.contentWindow||event.origin!==card.origin||event.data.id!==tile.pending)continue;
   tile.pending=null;tile.streamState=event.data.state;
   const blob=event.data.image;
   if(!(blob instanceof Blob)||blob.type!=='image/jpeg'||blob.size>1024*1024)return;
   const previous=tile.url;tile.url=URL.createObjectURL(blob);tile.image.src=tile.url;tile.image.hidden=false;
   if(previous)URL.revokeObjectURL(previous);
   this.syncScreenListBar();
   tile.received=Date.now();this.updateState(tile,tile.received);return;
  }
 }
}


const cards=new Map();let active=null;let busy=false;let latest=[];let controlPaused=false;
const smsHandoverRequests=new Map();
const smsTakeoverDialog=document.getElementById('sms-takeover-dialog');
const smsTakeoverCover=document.createElement('button');
const smsTakeoverLabel=document.createElement('span');
const smsResumeLocal=document.createElement('button');
smsTakeoverCover.type=smsResumeLocal.type='button';
smsTakeoverCover.className='sms-takeover-cover';
smsResumeLocal.id='sms-resume-local';
smsResumeLocal.textContent='本机继续自动发送';
smsTakeoverCover.hidden=smsResumeLocal.hidden=true;
smsTakeoverCover.append(smsTakeoverLabel);
document.getElementById('selected').append(smsTakeoverCover,smsResumeLocal);
let smsTakeoverTarget=null;

function smsInputBlocked(device){
 return !!device&&(smsHandoverRequests.has(device.udid)||device.sms_task_busy||device.sms_resuming||
  (device.sms_task_active&&!device.sms_paused));
}

function syncSmsHandover(device){
 const request=device&&smsHandoverRequests.get(device.udid);
 const blocked=smsInputBlocked(device);
 const canControl=!!device?.ready&&!device.readonly&&device.enabled!==false&&controlOwner===device.udid;
 smsTakeoverCover.hidden=devicePreview||!device?.ready||!blocked;
 smsTakeoverCover.disabled=!canControl||!!request||device?.sms_resuming===true||
  (device?.sms_paused===true&&device.sms_task_busy===true);
 smsTakeoverLabel.textContent=request==='resume'||device?.sms_resuming?'正在核对短信列表…':
  request==='pause'?'正在请求接管…':device?.sms_paused&&device.sms_task_busy?'正在完成当前一条…':'自动发送中 · 点击接管';
 smsResumeLocal.hidden=devicePreview||!device?.sms_paused||blocked;
 smsResumeLocal.disabled=blocked||!canControl||busy||workspaceBusy||!!phonePastePending;
 if(smsTakeoverDialog.open&&smsTakeoverTarget?.udid!==device?.udid)smsTakeoverDialog.close();
}

async function changeSmsHandover(device,action){
 if(!device?.sms_task_id||smsHandoverRequests.has(device.udid))return;
 smsHandoverRequests.set(device.udid,action);
 render(latest,active);
 try{
  await deviceRequest('/api/sms-tasks/'+device.sms_task_id+'/'+action,{method:'POST',
   headers:{'Content-Type':'application/json'},body:JSON.stringify({device:device.udid})},145000);
  await refresh();
 }catch(error){notice(error.message);}
 finally{smsHandoverRequests.delete(device.udid);render(latest,active);void refresh();}
}

smsTakeoverCover.addEventListener('click',()=>{
 const device=latest.find(row=>row.udid===active);
 if(smsTakeoverCover.disabled||!device?.sms_task_id)return;
 smsTakeoverTarget=device;
 smsTakeoverDialog.showModal();
});
document.getElementById('sms-takeover-cancel').addEventListener('click',()=>smsTakeoverDialog.close());
document.getElementById('sms-takeover-confirm').addEventListener('click',()=>{
 const device=latest.find(row=>row.udid===active&&row.sms_task_id===smsTakeoverTarget?.sms_task_id);
 smsTakeoverDialog.close();
 if(device&&device.udid===smsTakeoverTarget?.udid&&!device.sms_paused)void changeSmsHandover(device,'pause');
});
smsResumeLocal.addEventListener('click',()=>{
 if(!smsResumeLocal.disabled)void changeSmsHandover(latest.find(row=>row.udid===active),'resume');
});
const phoneScaleInput=document.createElement('input'),phoneScaleValue=document.createElement('output');
phoneScaleInput.type='range';phoneScaleInput.id='phone-screen-size';phoneScaleInput.min='50';phoneScaleInput.max='130';phoneScaleInput.step='5';
let phoneScreenScale=100;try{const saved=Number(localStorage.getItem('phone-screen-size'));if(saved>=50&&saved<=130)phoneScreenScale=saved;}catch{}
phoneScaleInput.value=String(phoneScreenScale);phoneScaleValue.value=phoneScreenScale+'%';phoneScaleValue.textContent=phoneScreenScale+'%';
const workbench=document.querySelector('main'),phoneViewport=document.getElementById('selected'),phonePanel=document.querySelector('.phone-panel');
function syncPhoneScaleLayout(){
 workbench.style.height=Math.round(window.innerHeight*phoneScreenScale/100)+'px';
 schedulePhoneLayout();
}
function applyPhoneScale(){
 phoneScreenScale=Number(phoneScaleInput.value);phoneScaleValue.value=phoneScreenScale+'%';phoneScaleValue.textContent=phoneScaleValue.value;
 try{localStorage.setItem('phone-screen-size',String(phoneScreenScale));}catch{}
 syncPhoneScaleLayout();
}
phoneScaleInput.addEventListener('input',applyPhoneScale);
const phoneSizeLabel=document.createElement('label');phoneSizeLabel.className='phone-screen-size-control';phoneSizeLabel.title='调整实时画面默认大小，仍随窗口空间自适应';phoneSizeLabel.append('画面大小 ',phoneScaleInput,phoneScaleValue);
document.querySelector('.phone-panel .section-title h2').after(phoneSizeLabel);
const phoneDisplayTools=document.createElement('div');phoneDisplayTools.className='phone-display-tools';
phoneSizeLabel.after(phoneDisplayTools);
phoneDisplayTools.append(phoneSizeLabel,document.querySelector('.phone-panel .phone-actions'));
let phoneLayoutFrame=null;
function schedulePhoneLayout(){
 if(phoneLayoutFrame===null)phoneLayoutFrame=requestAnimationFrame(updatePhoneLayout);
}
function updatePhoneLayout(){
 phoneLayoutFrame=null;
 const aspect=cards.get(active)?.videoAspect||9/19.5;
 if(window.innerWidth<=820){
  const titleHeight=phonePanel.querySelector('.section-title').getBoundingClientRect().height;
  const screenHeight=Math.ceil(Math.max(1,phoneViewport.clientWidth-18)/aspect+18);
  const height=Math.ceil(titleHeight+8+screenHeight)+'px';
  if(phonePanel.style.height!==height)phonePanel.style.height=height;
  return;
 }
 phonePanel.style.removeProperty('height');
 if(!phoneViewport.clientHeight)return;
 // Reserve the reading panel's minimum width while allowing the live screen
 // to grow with the slider instead of stopping at a fixed 30vw/440px ceiling.
 const sideRailWidth=72;
 const limit=Math.max(270,window.innerWidth-440-sideRailWidth);
 // The embedded stage reserves 12px padding and 4px frame clearance;
 // #selected adds a 2px border. Use source dimensions, never scaled width.
 const fitted=Math.max(0,phoneViewport.clientHeight-16)*aspect+18;
 const width=Math.ceil(Math.max(220,Math.min(limit,fitted))+sideRailWidth)+'px';
 if(workbench.style.getPropertyValue('--phone-column-width')!==width)workbench.style.setProperty('--phone-column-width',width);
}
const phoneLayoutObserver=new ResizeObserver(schedulePhoneLayout);
phoneLayoutObserver.observe(workbench);phoneLayoutObserver.observe(phoneViewport);
window.addEventListener('pagehide',()=>{phoneLayoutObserver.disconnect();if(phoneLayoutFrame!==null)cancelAnimationFrame(phoneLayoutFrame);});
window.addEventListener('resize',syncPhoneScaleLayout);
syncPhoneScaleLayout();
let selectionRevision=0;
let controlOwner=null;
const devicePreview=location.hash==='#preview-devices';
const globalMonitor=typeof GlobalMonitor==='function'?new GlobalMonitor({
 pick:udid=>select(udid),menu:(event,device,index)=>showDeviceMenu(event,device,index),
 refresh:()=>refreshDevices(),sort:value=>{sortControl.value=value;sortControl.dispatchEvent(new Event('change'));}
}):null;
if(globalMonitor){
 const back=document.createElement('button');back.id='monitor-back';back.type='button';back.className='secondary monitor-back';back.textContent='↑ 设备列表';
 const page=document.scrollingElement||document.documentElement;
 let navDestination='devices';
 const updateNav=()=>{back.dataset.destination=navDestination;back.textContent=navDestination==='screen'?'↓ 当前画面':'↑ 设备列表';};
 back.addEventListener('click',()=>{
  const goToScreen=back.dataset.destination==='screen';
  navDestination=goToScreen?'devices':'screen';updateNav();
  const top=goToScreen?Math.max(0,page.scrollHeight-window.innerHeight):0;
  window.scrollTo(0,top);
 });
 const title=document.querySelector('.phone-panel .section-title h2'),titleBox=document.createElement('div');
 titleBox.className='phone-title-container';title.before(titleBox);titleBox.append(title,back);
 const toolsToggle=document.createElement('button');toolsToggle.id='phone-display-tools-toggle';toolsToggle.type='button';toolsToggle.className='secondary phone-display-tools-toggle';
 let toolsCollapsed=false;try{toolsCollapsed=localStorage.getItem('phone-display-tools-collapsed')==='true';}catch{}
 const syncToolsToggle=()=>{
  phoneDisplayTools.hidden=toolsCollapsed;toolsToggle.textContent=toolsCollapsed?'展开工具':'收起工具';
  toolsToggle.title=toolsCollapsed?'展开画面大小、主页、截屏和设备信息':'折叠画面大小、主页、截屏和设备信息';
  toolsToggle.setAttribute('aria-expanded',String(!toolsCollapsed));
 };
 toolsToggle.addEventListener('click',()=>{
  toolsCollapsed=!toolsCollapsed;try{localStorage.setItem('phone-display-tools-collapsed',String(toolsCollapsed));}catch{}
  syncToolsToggle();schedulePhoneLayout();
 });
 titleBox.append(toolsToggle);syncToolsToggle();
 const syncNav=()=>{
  const maxTop=Math.max(0,page.scrollHeight-window.innerHeight);
  if(maxTop>1)navDestination=page.scrollTop>=maxTop/2?'devices':'screen';
  updateNav();
 };
 window.addEventListener('scroll',syncNav,{passive:true});window.addEventListener('resize',syncNav);syncNav();
}
function showGlobalMonitor(){
 closeDeviceMenu();globalMonitor?.scrollToTop();
}
let refreshingDevices=false,deviceRefreshQueued=false;
const refreshDevicesButton=document.getElementById('refresh-devices');
function syncDeviceRefreshControls(){
 if(!refreshDevicesButton)return;
 refreshDevicesButton.disabled=refreshingDevices;
 refreshDevicesButton.textContent=refreshingDevices?'…':deviceRefreshQueued?'↻…':'↻';
 refreshDevicesButton.title=deviceRefreshQueued?'已安排刷新，等待当前操作结束':refreshingDevices?'正在重新检测 USB 手机':'重新检测 USB 手机';
 refreshDevicesButton.setAttribute('aria-busy',String(refreshingDevices||deviceRefreshQueued));
 if(deviceRefreshQueued&&!busy&&!workspaceBusy&&!refreshingDevices)void refreshDevices();
}
async function deviceRequest(url,options,timeout=15000){
 const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),timeout);
 try{
  const response=await fetch(url,{...options,signal:controller.signal});
  const result=await response.json();if(!response.ok)throw Error(result.error||'设备操作失败');
  return result;
 }catch(error){if(error.name==='AbortError')throw Error('设备操作超时，请检查连接后刷新重试。');throw error;}
 finally{clearTimeout(timer);}
}
async function refreshDevices(){
 if(refreshingDevices)return;
 if(devicePreview){render(previewDevices,previewSelection);notice('预览模式：已刷新模拟设备');return;}
 if(busy||workspaceBusy){
  deviceRefreshQueued=true;syncDeviceRefreshControls();
  notice('当前操作尚未结束，已安排设备刷新；结束后自动检查连接。');return;
 }
 deviceRefreshQueued=false;refreshingDevices=true;syncDeviceRefreshControls();
 notice('正在重新检测 USB 并检查当前手机连接…');
 try{
  const result=await deviceRequest('/api/devices/refresh',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  await refresh();
  if(active&&controlOwner!==active&&latest.some(d=>d.udid===active&&d.ready)){
   const selectedState=await deviceRequest('/api/select',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({udid:active})});
   controlOwner=selectedState.active;render(latest,selectedState.selected??selectedState.active,controlOwner);
  }
  notice('已重新检测 USB：当前识别到 '+result.count+' 台手机。');
  const card=cards.get(active);
  if(card?.frame&&controlOwner===active)card.frame.contentWindow.postMessage({type:'input-recover'},card.origin);
 }catch(error){notice(error.message);}
 finally{refreshingDevices=false;syncDeviceRefreshControls();}
}
refreshDevicesButton?.addEventListener('click',refreshDevices);
const phoneHomeButton=document.getElementById('phone-home');
const phoneScreenshotButton=document.getElementById('phone-screenshot');
const screenshotDialog=document.getElementById('phone-screenshot-dialog');
const screenshotStatus=document.getElementById('phone-screenshot-status');
const screenshotNative=document.getElementById('screenshot-native');
const screenshotComputer=document.getElementById('screenshot-computer');
const screenshotDownload=document.getElementById('screenshot-download');
let screenshotRequest=null,screenshotTimer=null,screenshotSequence=0;
let screenshotDownloadUrl=null,screenshotDownloadName='',screenshotUseDownloads=false;
try{screenshotUseDownloads=localStorage.getItem('screenshot-use-downloads')==='true';}catch{}
function clearScreenshotDownload(){
 if(screenshotDownloadUrl)URL.revokeObjectURL(screenshotDownloadUrl);
 screenshotDownloadUrl=null;screenshotDownloadName='';screenshotDownload.hidden=true;
}
function downloadScreenshot(){
 if(!screenshotDownloadUrl)return;
 const link=document.createElement('a');link.href=screenshotDownloadUrl;link.download=screenshotDownloadName;
 document.body.appendChild(link);link.click();link.remove();
}
screenshotDownload.addEventListener('click',downloadScreenshot);
function offerScreenshotDownload(blob,filename,message){
 clearScreenshotDownload();screenshotDownloadUrl=URL.createObjectURL(blob);screenshotDownloadName=filename;
 screenshotDownload.hidden=false;downloadScreenshot();screenshotStatus.textContent=message;
}
function rememberScreenshotWriteDenied(error){
 if(!['NotAllowedError','SecurityError','NotSupportedError'].includes(error?.name))return;
 screenshotUseDownloads=true;
 try{localStorage.setItem('screenshot-use-downloads','true');}catch{}
}
function syncScreenshotActions(){
 const available=!devicePreview&&latest.some(d=>d.udid===active&&d.ready);
 phoneScreenshotButton.disabled=!!screenshotRequest||!available;
 screenshotComputer.disabled=!!screenshotRequest||!available;
 screenshotNative.disabled=!!screenshotRequest||!available||controlOwner!==active||busy||workspaceBusy||controlPaused;
 screenshotNative.title=screenshotNative.disabled&&!screenshotRequest?'请先接入当前手机，等待控制连接就绪':'';
}
function clearPhoneScreenshot(){
 clearTimeout(screenshotTimer);screenshotTimer=null;screenshotRequest=null;
 clearScreenshotDownload();
 syncScreenshotActions();
}
document.getElementById('phone-screenshot-close').addEventListener('click',()=>screenshotDialog.close());
screenshotDialog.addEventListener('close',clearPhoneScreenshot);
phoneScreenshotButton?.addEventListener('click',()=>{
 const device=latest.find(d=>d.udid===active&&d.ready),card=cards.get(active);
 if(devicePreview||screenshotRequest||!device||!card?.frame)return;
 window.ForegroundSync?.activity('manual');
 clearPhoneScreenshot();
 screenshotDialog.dataset.device=active;
 document.getElementById('phone-screenshot-title').textContent='设备 '+deviceLabel(device,latest.indexOf(device)).number+' · 截屏';
 screenshotStatus.textContent=window.showSaveFilePicker&&!screenshotUseDownloads?'请选择截屏方式。':'当前浏览器使用下载保存；如需选择文件夹，请开启浏览器“下载前询问保存位置”。';
 screenshotDialog.showModal();
});
function requestScreenshot(mode){
 syncScreenshotActions();
 if(!screenshotDialog.open||screenshotDialog.dataset.device!==active||
    (mode==='native'?screenshotNative:screenshotComputer).disabled)return;
 const card=cards.get(active),device=latest.find(d=>d.udid===active);
 if(!card?.frame||!device)return;
 clearScreenshotDownload();
 window.ForegroundSync?.activity('manual');
 const stamp=new Date(),z=n=>String(n).padStart(2,'0');
 const filename='设备'+deviceLabel(device,latest.indexOf(device)).number+'_'+stamp.getFullYear()+z(stamp.getMonth()+1)+z(stamp.getDate())+'_'+z(stamp.getHours())+z(stamp.getMinutes())+z(stamp.getSeconds())+'.png';
 const request=screenshotRequest={id:'screenshot-'+(++screenshotSequence),udid:active,frame:card.frame,origin:card.origin,mode,filename};
 syncScreenshotActions();
 screenshotStatus.textContent=mode==='native'?'正在发送手机截屏指令…':'正在截取实时画面…';
 // Invoke the picker during the click's user activation. Store a settled result
 // immediately so cancellation cannot create an unhandled rejection.
 if(mode==='computer'&&window.showSaveFilePicker&&!screenshotUseDownloads){
  try{request.file=window.showSaveFilePicker({suggestedName:filename,types:[{description:'PNG 图片',accept:{'image/png':['.png']}}]}).then(handle=>({handle}),error=>({error}));}
  catch(error){request.file=Promise.resolve({error});}
 }
 screenshotTimer=setTimeout(()=>{
  if(screenshotRequest!==request)return;
  clearPhoneScreenshot();screenshotStatus.textContent=mode==='native'?'未收到截屏结果，请先查看手机相册，再决定是否重试。':'截屏超时，请确认实时画面连接后重试。';
 },16000);
 card.frame.contentWindow.postMessage({type:mode==='native'?'native-screenshot':'canvas-screenshot',id:request.id},card.origin);
}
screenshotNative.addEventListener('click',()=>requestScreenshot('native'));
screenshotComputer.addEventListener('click',()=>requestScreenshot('computer'));
async function finishScreenshot(event){
 const request=screenshotRequest;
 if(!request||event.source!==request.frame.contentWindow||event.origin!==request.origin||event.data.id!==request.id)return;
 if(event.data.type!==(request.mode==='native'?'native-screenshot-result':'canvas-screenshot-result'))return;
 if(request.received)return;
 request.received=true;
 if(active!==request.udid||cards.get(active)?.frame!==request.frame){screenshotDialog.close();return;}
 clearTimeout(screenshotTimer);screenshotTimer=null;
 const current=()=>screenshotRequest===request&&screenshotDialog.open&&active===request.udid;
 try{
  if(event.data.error)throw Error(event.data.error);
  if(request.mode==='native'){
   if(event.data.ok!==true)throw Error('截屏指令未完成，请检查手机连接。');
   screenshotStatus.textContent='截屏指令已发送，请在这台手机的“照片”中查看。';return;
  }
  const blob=event.data.image;
  if(!(blob instanceof Blob)||blob.type!=='image/png'||!blob.size||blob.size>24*1024*1024)throw Error('截图数据无效，请重试。');
  const signature=new Uint8Array(await blob.slice(0,8).arrayBuffer());
  if(signature.length!==8||![137,80,78,71,13,10,26,10].every((value,index)=>signature[index]===value))throw Error('截图不是有效的 PNG 图片，请重试。');
  if(!current())return;
  if(request.file){
   screenshotStatus.textContent='请选择电脑上的保存位置…';
   const {handle,error}=await request.file;
   if(!current())return;
   if(error?.name==='AbortError')throw error;
   let writable;
   try{
    if(error)throw error;
    writable=await handle.createWritable();
    if(!current()){await writable.abort();return;}
    await writable.write(blob);await writable.close();
    if(current())screenshotStatus.textContent='已保存到电脑：'+handle.name;
   }catch(writeError){
    if(writable)await writable.abort().catch(()=>{});
    if(!current())return;
    rememberScreenshotWriteDenied(writeError);
    offerScreenshotDownload(blob,handle?.name||request.filename,'直接写入失败，已改用浏览器下载完整图片。保存位置以浏览器设置为准；如需选择文件夹，请开启“下载前询问保存位置”。未出现下载时，可点击下方按钮重试。');
   }
  }else{
   offerScreenshotDownload(blob,request.filename,'已交给浏览器下载；保存位置以浏览器设置为准。如需选择文件夹，请开启“下载前询问保存位置”。未出现下载时，可点击下方按钮重试。');
  }
 }catch(error){if(current())screenshotStatus.textContent=error.name==='AbortError'?'已取消保存。':(error.message||'截屏失败，请重试。');}
 finally{if(screenshotRequest===request){screenshotRequest=null;syncScreenshotActions();}}
}
phoneHomeButton?.addEventListener('click',()=>{
 if(!active||controlOwner!==active||busy||workspaceBusy||controlPaused||devicePreview)return;
 window.ForegroundSync?.activity('manual');
 const card=cards.get(active);
 if(!card?.frame){notice('手机画面尚未连接，请稍后重试');return;}
 card.frame.contentWindow.postMessage({type:'device-home'},card.origin);
});
window.addEventListener('message',event=>{
 if(event.data?.type==='native-screenshot-result'||event.data?.type==='canvas-screenshot-result'){void finishScreenshot(event);return;}
 if(event.data?.type==='video-dimensions'){
  const {width,height}=event.data;
  if(!Number.isInteger(width)||!Number.isInteger(height)||width<=0||height<=0||width>16384||height>16384)return;
  for(const [udid,card] of cards){
   if(!card.frame||event.source!==card.frame.contentWindow||event.origin!==card.origin)continue;
   card.videoAspect=width/height;if(udid===active)schedulePhoneLayout();return;
  }
  return;
 }
 if(event.data?.type==='manual-input-result'){
  const card=cards.get(active);
  if(!card?.frame||event.source!==card.frame.contentWindow||event.origin!==card.origin)return;
  if(event.data.ok===false&&typeof event.data.message==='string'){
   const device=latest.find(row=>row.udid===active);
   const label=device?deviceLabel(device,latest.indexOf(device)).number:'';
   const message=event.data.message.slice(0,300);
   notice('设备 '+label+'：'+message);
   if(card.connectionNotice){card.connectionNotice.hidden=false;card.connectionNotice.textContent=message;}
  }
  return;
 }
 if(event.data?.type==='clipboard-paste-result'){
  const card=cards.get(active);
  if(!card?.frame||event.source!==card.frame.contentWindow||event.origin!==card.origin)return;
  if(typeof event.data.message==='string')notice(event.data.message.slice(0,300));
  return;
 }
 if(event.data?.type==='input-health-result'){
  const card=cards.get(active);
  if(!card?.frame||event.source!==card.frame.contentWindow||event.origin!==card.origin)return;
  const state=event.data;
  card.inputReady=state.ready===true;
  card.controlReady=state.ready===true;
  syncWorkspaceControls();
  if(card.connectionNotice){
   card.connectionNotice.hidden=state.ready===true||state.state==='inactive';
   card.connectionNotice.textContent=state.state==='unavailable'?'控制连接不可用，点击设备列表刷新重试':'控制连接检查与恢复中…';
  }
  if(state.manual&&state.ready)notice('当前设备输入连接'+(state.recovered?'已重新建立':'检查通过')+'，请确认实际操控效果。');
  if(state.ready&&state.prewarmed)notice('已切换设备，输入连接已准备');
  return;
 }
 if(event.data?.type!=='device-home-result')return;
 const card=cards.get(active);
 if(!card?.frame||event.source!==card.frame.contentWindow||event.origin!==card.origin)return;
 notice(event.data.ok?'已请求返回手机主页':event.data.error||'返回手机主页失败，请检查手机连接');
});
let revealingDeveloperMode=false;
let developerModeFeedbackDevice=null;
const revealDeveloperModeButton=document.getElementById('reveal-developer-mode');
const developerModeStatus=document.getElementById('developer-mode-status');
const deviceSetupLabel=document.getElementById('device-setup-device');
function syncDeveloperModeButton(){
 const selectedDevice=latest.find(device=>device.udid===active);
 if(deviceSetupLabel){deviceSetupLabel.textContent=selectedDevice?'设备'+deviceLabel(selectedDevice,latest.indexOf(selectedDevice)).number:'';deviceSetupLabel.hidden=!selectedDevice;}
 if(!revealDeveloperModeButton)return;
 revealDeveloperModeButton.disabled=!selectedDevice||selectedDevice.readonly===true||busy||workspaceBusy||revealingDeveloperMode||devicePreview;
 revealDeveloperModeButton.textContent=revealingDeveloperMode?'正在显示入口…':'显示开发者入口';
 if(developerModeFeedbackDevice!==active){
  developerModeFeedbackDevice=active;
  developerModeStatus.textContent=active?'仅显示当前手机的设置入口；请在手机上手动开启开发者模式：设置内搜索“开发者”或“Developer”，若找不到，就点击本弹窗的“显示开发者入口”按钮后间隔10秒再搜索。':'选中手机后，请在手机上手动开启开发者模式：设置内搜索“开发者”或“Developer”，若找不到，就点击本弹窗的“显示开发者入口”按钮后间隔10秒再搜索。';
 }
}
revealDeveloperModeButton?.addEventListener('click',async()=>{
 if(revealDeveloperModeButton.disabled)return;
 const device=active;
 const row=latest.find(d=>d.udid===device);
 const label=row?deviceLabel(row,latest.indexOf(row)).number:device.slice(-8);
 revealingDeveloperMode=true;syncDeveloperModeButton();
 developerModeStatus.textContent='正在为设备 '+label+' 显示入口…';
 try{
  const response=await fetch('/api/developer-mode/reveal',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({device})});
  const result=await response.json();
  if(!response.ok)throw Error(result.error||'显示入口失败，请检查手机连接后重试');
  if(active===device)developerModeStatus.textContent='设备 '+label+'：'+result.message;
 }catch(error){if(active===device)developerModeStatus.textContent='设备 '+label+'：'+error.message;}
 finally{revealingDeveloperMode=false;syncDeveloperModeButton();}
});
let usbStabilityRunning=false;
const usbStabilityButton=document.getElementById('usb-stability-run');
usbStabilityButton?.addEventListener('click',async()=>{
 if(usbStabilityRunning||devicePreview)return;
 usbStabilityRunning=true;usbStabilityButton.disabled=true;
 try{
  const result=await deviceRequest('/api/usb-stability/run',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'},8000);
  notice(result.message||'已请求运行设备掉线防护脚本');
 }catch(error){notice('请求失败：'+error.message);}
 finally{usbStabilityRunning=false;usbStabilityButton.disabled=false;}
});
const usbHostStatus=document.getElementById('usb-host-status');
const usbHostIsolate=document.getElementById('usb-host-isolate');
const usbHostRestore=document.getElementById('usb-host-restore');
const usbHostRefresh=document.getElementById('usb-host-refresh');
let usbHostConfiguration=null;
let usbHostBusy=false;
function syncUsbHostActions(){
 usbHostIsolate.hidden=usbHostConfiguration==='isolated';
 usbHostRestore.hidden=!['isolated','incomplete'].includes(usbHostConfiguration);
 usbHostIsolate.disabled=usbHostBusy||!['default','incomplete'].includes(usbHostConfiguration);
 usbHostRestore.disabled=usbHostBusy;
 usbHostRefresh.disabled=usbHostBusy||devicePreview;
}
async function refreshUsbHosts(){
 if(usbHostBusy||devicePreview)return;
 usbHostBusy=true;
 syncUsbHostActions();
 usbHostStatus.textContent='正在读取苹果 USB 驱动宿主…';
 try{
  const {configuration,interfaces,unconfirmed,hosts}=await deviceRequest('/api/apple-usb-hosts',{});
  usbHostConfiguration=configuration;
  const setting={default:'配置为默认共享',isolated:'已保存单台单宿主配置',incomplete:'上次设置未完成，可重新启用或恢复默认共享',external:'检测到其他程序的 UMDF 配置，请先核对系统设置'}[configuration];
  const live=interfaces?`当前 ${interfaces} 个苹果 USB 接口，${hosts.length} 个宿主`:'当前未检测到苹果 USB 驱动接口';
  const distribution=hosts.map(host=>`${host.devices.slice().sort().join('、')||`${host.interfaces} 个接口`} → PID ${host.pid}`).join('；');
  const pending=configuration==='isolated'&&hosts.some(host=>host.interfaces>1)?'。当前仍有共享宿主，配置需重启 Windows 生效':'';
  usbHostStatus.textContent=`${setting}。${live}${unconfirmed?`，${unconfirmed} 个接口尚未确认宿主`:''}${pending}${distribution?`。${distribution}`:''}。`;
 }catch(error){
  usbHostConfiguration=null;
  usbHostStatus.textContent=error.message;
 }finally{usbHostBusy=false;syncUsbHostActions();}
}
async function changeUsbHosts(mode){
 if(usbHostBusy||devicePreview)return;
 usbHostBusy=true;
 syncUsbHostActions();
 usbHostStatus.textContent='等待 Windows 管理员授权…';
 try{
  const result=await deviceRequest('/api/apple-usb-hosts/'+mode,{method:'POST'},120000);
  usbHostStatus.textContent=result.message;
 }catch(error){usbHostStatus.textContent=error.message;}
 finally{usbHostBusy=false;syncUsbHostActions();}
}
if(usbHostStatus&&usbHostIsolate&&usbHostRestore&&usbHostRefresh){
 syncUsbHostActions();
 const deviceSetup=usbHostStatus.closest?.('details');
 deviceSetup?.addEventListener('toggle',()=>{if(deviceSetup.open)void refreshUsbHosts();});
 usbHostRefresh.addEventListener('click',refreshUsbHosts);
 usbHostIsolate.addEventListener('click',()=>changeUsbHosts('isolate'));
 usbHostRestore.addEventListener('click',()=>changeUsbHosts('restore'));
}
let previewSelection=null;
const previewDevices=Array.from({length:20},(_,i)=>({
 udid:'preview-device-'+(i+1),number:String(i+1).padStart(2,'0'),name:'iPhone '+(i+1),
 followup:[2,5,10,13].includes(i),
 ready:false,port:8080+i,
 notifications:{card_count:[3,0,12,1,0,6,0,2,0,0,5,0,8,0,1,0,0,4,0,99][i],last_checked:'2026-10-18T12:00:00Z'}
}));
let editingDevice=null;
let previewLoadedDevice=null;
const sortControl=document.getElementById('device-sort');
const followupControl=document.getElementById('device-followup');
const sortStorageKey='iphone-device-sort-v2:'+(devicePreview?'preview':'device');
sortControl.value='number';
try{const saved=localStorage.getItem(sortStorageKey);if(['number','unread','followup'].includes(saved))sortControl.value=saved;}catch{}
sortControl.addEventListener('change',()=>{
 try{localStorage.setItem(sortStorageKey,sortControl.value);}catch{}
 render(latest,active);
});
let deviceMenuTarget=null;
const accessRequests=new Set();
const accessNotices=new Map();
const reconnectRequests=new Set(),reconnectNotices=new Map();
const deviceMenu=document.getElementById('device-context-menu');
const rebuildReadingButton=document.getElementById('device-context-rebuild-reading');
function closeDeviceMenu(){deviceMenu.hidden=true;deviceMenuTarget=null;}
function showDeviceMenu(event,device,index){
 event.preventDefault();deviceMenuTarget={device,index};deviceMenu.hidden=false;
 const connectionButton=document.getElementById('device-context-connection'),readonlyButton=document.getElementById('device-context-readonly');
 connectionButton.textContent=device.enabled===false?'接入此台':'断开此台：停止画面和操作';
 readonlyButton.textContent=device.readonly?'允许操作':'仅监看：锁定鼠标和键盘';
 connectionButton.disabled=readonlyButton.disabled=devicePreview||workspaceBusy||busy||accessRequests.has(device.udid)||device.trust_pending||device.reconnecting;
 const reconnectButton=document.getElementById('device-context-reconnect');
 reconnectButton.disabled=device.enabled===false||devicePreview||device.trust_pending||device.reconnecting||reconnectRequests.has(device.udid)||workspaceBusy||busy;
 reconnectButton.textContent=device.reconnecting?'正在重新连接…':'重新连接此设备';
 reconnectButton.title='按需修复此台信任连接，再恢复画面与操控；手机若出现信任提示，请完成确认。';
 rebuildReadingButton.disabled=device.udid!==active||controlOwner!==active||!device.ready||device.readonly||
  device.sms_task_busy||controlPaused||reconnectButton.disabled;
 rebuildReadingButton.title=device.udid===active?'重建短信读取连接':'请先选中此设备';
 const rebootButton=document.getElementById('device-context-reboot');
 rebootButton.disabled=reconnectButton.disabled||device.readonly;
 rebootButton.textContent=device.reconnecting&&device.reconnect_operation==='reboot'?'正在重启手机…':'重启此手机…';
 rebootButton.title='重启这台手机，开机后工作台会自动重新连接。';
 const label=deviceLabel(device,index);
 document.getElementById('device-context-followup').setAttribute('aria-checked',String(label.followup));
 document.getElementById('device-context-none').setAttribute('aria-checked',String(!label.followup));
 document.getElementById('device-context-pending-im').setAttribute('aria-checked',String(label.pending_im===true));
 document.getElementById('device-context-pending-card').setAttribute('aria-checked',String(label.pending_card===true));
 const pauseSendButton=document.getElementById('device-context-pause-send');
 pauseSendButton.hidden=!(device.sms_task_active===true);
 if(!pauseSendButton.hidden){
  const smsPaused=device.sms_paused===true;
  pauseSendButton.textContent=smsPaused?'继续当前设备自动发送':'暂停当前设备自动发送';
  pauseSendButton.setAttribute('aria-checked',String(smsPaused));
 }
 const bounds=deviceMenu.getBoundingClientRect();
 deviceMenu.style.left=Math.max(4,Math.min(event.clientX,window.innerWidth-bounds.width-4))+'px';
 deviceMenu.style.top=Math.max(4,Math.min(event.clientY,window.innerHeight-bounds.height-4))+'px';
 document.getElementById('device-context-edit').focus();
}
async function changeDeviceAccess(device,changes){
 if(devicePreview||workspaceBusy||busy||accessRequests.has(device.udid))return;
 accessRequests.add(device.udid);
 const label=deviceLabel(device,latest.indexOf(device)).number;
 const action='enabled' in changes?(changes.enabled?'接入':'断开'):(changes.readonly?'切换为仅监看':'允许操作');
 notice('设备 '+label+' 正在'+action+'…');
 try{
  const result=await deviceRequest('/api/devices/access',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({device:device.udid,...changes})});
  if(changes.enabled===true){accessNotices.set(device.udid,{label});notice('设备 '+label+' 正在排队接入，等待画面连接…');}
  else{accessNotices.delete(device.udid);notice('设备 '+label+' 已完成'+action);}
  await refresh();
 }catch(error){notice('设备 '+label+' '+action+'未完成：'+error.message);}
 finally{accessRequests.delete(device.udid);render(latest,active,controlOwner);}
}
document.getElementById('device-context-connection').addEventListener('click',()=>{
 const target=deviceMenuTarget;closeDeviceMenu();if(target)return changeDeviceAccess(target.device,{enabled:target.device.enabled===false});
});
document.getElementById('device-context-readonly').addEventListener('click',()=>{
 const target=deviceMenuTarget;closeDeviceMenu();if(target)return changeDeviceAccess(target.device,{readonly:!target.device.readonly});
});
document.getElementById('device-context-edit').addEventListener('click',()=>{
 const target=deviceMenuTarget;closeDeviceMenu();if(target)editDevice(target.device,target.index);
});
rebuildReadingButton.addEventListener('click',async()=>{
 const target=deviceMenuTarget;closeDeviceMenu();
 if(!target||rebuildReadingButton.disabled||!window.ForegroundSync)return;
 const label=deviceLabel(target.device,target.index).number;
 notice('设备 '+label+' 正在重建短信识别…');
 const result=await window.ForegroundSync.rebuildReading(target.device.udid);
 if(result.phase==='cancelled'&&active!==target.device.udid)return;
 const messages={prepared:'短信识别连接已重建，请点击手机中的短信会话',busy:'设备正在处理操作，请稍后再重建短信识别',
  cancelled:'短信识别重建已取消',unavailable:'请选中可操作的设备后重建短信识别',
  trust_required:'请在手机上确认信任后再重建短信识别'};
 notice('设备 '+label+' '+(messages[result.phase]||'短信识别未能重建，请稍后重试'));
});
document.getElementById('device-context-reconnect').addEventListener('click',async()=>{
 const target=deviceMenuTarget;closeDeviceMenu();if(!target||target.device.enabled===false||devicePreview)return;
 const device=target.device,label=deviceLabel(device,target.index).number;
 if(reconnectRequests.has(device.udid)||device.reconnecting||workspaceBusy||busy)return;
 reconnectRequests.add(device.udid);notice('设备 '+label+'：正在检查信任并恢复画面与操控连接…');
 try{
  const response=await fetch('/api/devices/reconnect',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({device:device.udid}),signal:AbortSignal.timeout(10000)});
  const result=await response.json();if(!response.ok)throw Error(result.error||'重新连接未完成');
  reconnectNotices.set(device.udid,{job:result.job,label});
 }catch(error){notice('设备 '+label+'：'+error.message);}
 finally{reconnectRequests.delete(device.udid);refresh();}
});
document.getElementById('device-context-reboot').addEventListener('click',async()=>{
 const target=deviceMenuTarget;closeDeviceMenu();if(!target||devicePreview)return;
 const device=target.device,label=deviceLabel(device,target.index).number;
 if(device.enabled===false||device.readonly||device.trust_pending||device.reconnecting||reconnectRequests.has(device.udid)||workspaceBusy||busy)return;
 if(!window.confirm('确定重启设备 '+label+'（'+device.name+'）吗？\n此手机的画面和操作会暂时断开，开机后工作台会自动重连。'))return;
 reconnectRequests.add(device.udid);notice('设备 '+label+'：正在发送重启指令…');
 try{
  const response=await fetch('/api/devices/reboot',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({device:device.udid,confirm:device.udid}),signal:AbortSignal.timeout(10000)});
  const result=await response.json();if(!response.ok)throw Error(result.error||'重启请求未完成');
  reconnectNotices.set(device.udid,{job:result.job,label,operation:'reboot'});
 }catch(error){notice('设备 '+label+'：重启请求未确认，请检查手机状态；未自动重复发送。'+error.message);}
 finally{reconnectRequests.delete(device.udid);refresh();}
});
for(const [id,followup] of [['device-context-followup',true],['device-context-none',false]]){
 document.getElementById(id).addEventListener('click',()=>{
  const target=deviceMenuTarget;closeDeviceMenu();if(target)setDeviceFollowup(target.device,followup);
 });
}
for(const [id,key] of [['device-context-pending-im','pending_im'],['device-context-pending-card','pending_card']]){
 document.getElementById(id).addEventListener('click',()=>{
  const target=deviceMenuTarget;closeDeviceMenu();if(!target)return;
  const label=deviceLabel(target.device,target.index);
  setDeviceMark(target.device,{[key]:!label[key]});
 });
}
document.getElementById('device-context-pause-send').addEventListener('click',async()=>{
 const target=deviceMenuTarget;closeDeviceMenu();if(!target)return;
 const device=latest.find(row=>row.udid===target.device.udid);
 if(device)await changeSmsHandover(device,device.sms_paused?'resume':'pause');
});
followupControl.addEventListener('change',()=>{
 const context=contactFollowupContext();
 if(!context)return;
 const records=contactFollowups(context.device);
 if(followupControl.checked)records[context.key]={followup:true,contact:currentConversation.contact,
  phone_number:context.key.startsWith('phone:')?'+'+context.key.slice(6):null};else delete records[context.key];
 if(!persistDeviceFollowups(context.device,records)){syncContactFollowup();return;}
 render(latest,active);
});
document.addEventListener('pointerdown',event=>{if(!deviceMenu.contains(event.target))closeDeviceMenu();},true);
window.addEventListener('blur',closeDeviceMenu);
document.addEventListener('keydown',event=>{if(event.key==='Escape')closeDeviceMenu();});
document.addEventListener('scroll',closeDeviceMenu,true);
window.addEventListener('resize',closeDeviceMenu);
const readingPopups=new Map();
function positionReadingCards(){
 for(const [id,selector] of [['followup-panel','.followup-contact-list']]){
  const panel=document.getElementById(id);
  const popup=readingPopups.get(id)||panel.querySelector(selector);if(!popup)continue;
  if(!panel.open){if(readingPopups.has(id)){panel.append(popup);popup.classList.remove('reading-floating-card');readingPopups.delete(id);}continue;}
  if(!readingPopups.has(id)){popup.classList.add('reading-floating-card');document.body.append(popup);readingPopups.set(id,popup);}
  const bounds=panel.getBoundingClientRect();
  popup.style.maxWidth=Math.max(80,window.innerWidth-24)+'px';
  popup.style.width='max-content';
  const popupWidth=Math.min(popup.getBoundingClientRect().width,window.innerWidth-24);
  const top=Math.min(bounds.bottom+6,window.innerHeight-100);
  popup.style.width=popupWidth+'px';
  popup.style.left=Math.max(12,Math.min(bounds.right-popupWidth,window.innerWidth-popupWidth-12))+'px';
  popup.style.top=Math.max(12,top)+'px';
  popup.style.maxHeight=Math.max(80,window.innerHeight-top-12)+'px';
 }
}
document.getElementById('followup-panel').addEventListener('toggle',positionReadingCards);
window.addEventListener('resize',positionReadingCards);
document.addEventListener('scroll',positionReadingCards,true);
// 状态标记后端持久化：升级安装包、更换浏览器入口或皮卡丘 webview 存储重建都不再丢。
// localStorage 仅作为本地缓存；后端可用时以后端为准。
const backendMarks={labels:{},followups:{},loaded:false,dirty:false};
let backendMarksTimer=0;
function scheduleBackendMarksSave(){
 if(devicePreview)return;
 clearTimeout(backendMarksTimer);
 backendMarksTimer=setTimeout(async()=>{
  try{
   await deviceRequest('/api/device-marks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({version:1,labels:backendMarks.labels,followups:backendMarks.followups})});
   backendMarks.dirty=false;
  }catch(error){notice('标记已保存在本页，但同步到后台失败：'+error.message);}
 },400);
}
async function loadBackendMarks(){
 if(devicePreview)return;
 try{
  const server=await deviceRequest('/api/device-marks',{},6000);
  const labels=(server&&typeof server.labels==='object'&&server.labels)||{};
  const followups=(server&&typeof server.followups==='object'&&server.followups)||{};
  let migrated=false;
  try{
   for(let index=0;index<localStorage.length;index++){
    const key=localStorage.key(index);if(!key)continue;
    if(key.startsWith('iphone-device-label:device:')){
     const udid=key.slice('iphone-device-label:device:'.length);
     if(!labels[udid]){const saved=JSON.parse(localStorage.getItem(key)||'null');if(saved&&typeof saved==='object'){labels[udid]=saved;migrated=true;}}
    }else if(key.startsWith('iphone-contact-followups:device:')){
     const udid=key.slice('iphone-contact-followups:device:'.length);
     if(!followups[udid]){const saved=JSON.parse(localStorage.getItem(key)||'null');if(saved&&typeof saved==='object'&&!Array.isArray(saved)){followups[udid]=saved;migrated=true;}}
    }
   }
  }catch{}
  backendMarks.labels={...labels,...backendMarks.labels};
  backendMarks.followups={...followups,...backendMarks.followups};
  backendMarks.loaded=true;
  if(migrated||backendMarks.dirty){backendMarks.dirty=true;scheduleBackendMarksSave();}
  refresh();
 }catch{backendMarks.loaded=true;refresh();}
}
function deviceLabelKey(device){return 'iphone-device-label:'+(devicePreview?'preview:':'device:')+device.udid;}
function contactFollowupStorageKey(device){return 'iphone-contact-followups:'+(devicePreview?'preview:':'device:')+device.udid;}
function contactFollowups(device){
 if(!devicePreview&&backendMarks.loaded){
  const remote=backendMarks.followups[device.udid];
  if(remote&&typeof remote==='object'&&!Array.isArray(remote))return remote;
 }
 try{
  const saved=JSON.parse(localStorage.getItem(contactFollowupStorageKey(device))||'{}');
  return saved&&typeof saved==='object'&&!Array.isArray(saved)?saved:{};
 }catch{return {};}
}
function isContactFollowup(value){return value===true||value?.followup===true;}
function contactFollowupCount(device){return Object.values(contactFollowups(device)).filter(isContactFollowup).length;}
const followupProfileCache=new Map();
let followupRenderRevision=0;
function normalizedProfilePhone(value){
 const raw=String(value||'').trim(),digits=raw.replace(/\D/g,'');
 if(!digits)return '';
 if(digits.length===10)return '1'+digits;
 if(digits.length===11&&digits.startsWith('1'))return digits;
 return digits;
}
function followupProfile(device,number){
 const key=device+':phone:'+normalizedProfilePhone(number);
 if(!followupProfileCache.has(key))followupProfileCache.set(key,fetch('/api/contact-profile?'+new URLSearchParams({device,phone:number}),{cache:'no-store'})
  .then(async response=>{const data=await response.json();if(!response.ok||data.error)throw Error(data.error||'资料读取失败');return data.fields||{};})
  .catch(()=>({})));
 return followupProfileCache.get(key);
}
window.addEventListener('contact-profile-saved',event=>{
 const {device}=event.detail||{};
 followupProfileCache.clear();
 if(device===active)renderFollowupContacts();
});
function contactFollowupContext(){
 const device=latest.find(row=>row.udid===active);
 if(!device||typeof currentConversation==='undefined'||!currentConversation)return null;
 if((devicePreview?previewLoadedDevice:workspaceDevice)!==device.udid)return null;
 const contact=String(currentConversation.phone_number||currentConversation.contact||'').trim();
 if(!contact)return null;
 const digits=contact.replace(/\D/g,'');
 const key=/^\+?[\d\s().-]+$/.test(contact)&&digits.length>=7?'phone:'+digits:'contact:'+contact;
 return {device,key};
}
function syncContactFollowup(){
 const context=contactFollowupContext();
 followupControl.disabled=!context;
 followupControl.checked=!!(context&&isContactFollowup(contactFollowups(context.device)[context.key]));
 followupControl.title=context?'标记当前联系人，同一手机的同一联系人只计一次':'先读取联系人会话';
 renderFollowupContacts();
}
function followupTextSelected(node){
 const selection=window.getSelection();
 return !!(selection&&!selection.isCollapsed&&(node.contains(selection.anchorNode)||node.contains(selection.focusNode)));
}
function bindFollowupContact(row,device,number){
 row.querySelector('.followup-open').onclick=()=>openFollowupContact(device,number);
}
function renderFollowupContacts(){
 const list=document.getElementById('followup-contact-list');
 if(followupTextSelected(list)||Array.from(list.children).some(row=>row.followupSelecting))return;
 const renderRevision=++followupRenderRevision;
 const existing=new Map(Array.from(list.querySelectorAll('.followup-contact'),row=>[row.dataset.followupKey,row]));
 const device=latest.find(row=>row.udid===active);
 const records=device?Object.entries(contactFollowups(device)).filter(([,value])=>isContactFollowup(value)):[];
 document.getElementById('followup-contact-count').textContent=String(records.length);
 if(!records.length){const hint=document.createElement('span');hint.className='muted';hint.textContent='在阅读区勾选联系人后显示在这里。';list.replaceChildren(hint);return;}
 const rows=[];
 for(const [key,value] of records){
  const number=key.startsWith('phone:')?'+'+key.slice(6):null;
  const rowKey=device.udid+':'+key;
  const button=existing.get(rowKey)||document.createElement('div');button.className='followup-contact';
  button.dataset.followupKey=rowKey;
  button.removeAttribute('role');button.removeAttribute('tabindex');button.removeAttribute('aria-disabled');
  if(!existing.has(rowKey)){
   const open=document.createElement('button');open.type='button';open.className='followup-open';open.textContent='打开';
   const label=document.createElement('span');label.className='followup-copy-text';label.textContent=number||value?.contact||key.slice(8);
   button.append(open,label);
  }
  const open=button.querySelector('.followup-open');open.disabled=workspaceBusy||!number;
  open.setAttribute('aria-label',number?'打开 '+number:'没有完整号码，无法打开');
  button.querySelector('.followup-copy-text').title='拖选文字后复制';
  bindFollowupContact(button,device.udid,number);rows.push(button);
  if(number)followupProfile(device.udid,number).then(fields=>{
   if(renderRevision!==followupRenderRevision||!button.isConnected||button.followupSelecting||followupTextSelected(button))return;
   const summary=['日期','姓名','年龄','工作','地区','婚否','爱好'].map(name=>
    String(fields[name]||'').replace(/\s+/g,' ').trim()).filter(Boolean).join(' ');
   const text=summary?number+' '+summary:number;
   const label=button.querySelector('.followup-copy-text');
   if(label.textContent!==text){label.textContent=text;positionReadingCards();}
  });
 }
 let cursor=list.firstChild;
 for(const row of rows){if(row===cursor)cursor=cursor.nextSibling;else list.insertBefore(row,cursor);}
 while(cursor){const next=cursor.nextSibling;cursor.remove();cursor=next;}
 positionReadingCards();
}
async function openFollowupContact(device,number){
 if(workspaceBusy||busy||!number||active!==device)return;
 if(draftEl.value.trim()||generatedDraft){notice('回复草稿已保留，请先处理草稿再打开其他会话。');return;}
 if(devicePreview){
  const conversation=savedConversations.find(row=>String(row.phone_number||'').replace(/\D/g,'')===number.slice(1));
  if(conversation){currentConversationId=conversation.id;renderConversation();render(latest,active);}
  notice('预览：已选择 '+number+'；真实设备会输入此号码打开会话。');return;
 }
 const revision=workspaceRevision;
 await operation('正在手机打开 '+number+'，核验号码并进入正文输入框…',async()=>{
  const result=await workspaceRequest('open',{phone_number:number},device);
  if(revision!==workspaceRevision||active!==device)return;
  if(result.phone_number!==number)throw Error('打开后的号码不一致，请核对手机。');
  await loadWorkspace(device,true,result.conversation_id);
  notice('手机已打开 '+number+'；'+(result.scope||'请自行输入短信内容'));
 });
}
async function showDeviceFollowups(device){
 if(workspaceBusy||busy)return;
 if(draftEl.value.trim()||generatedDraft){notice('回复草稿已保留，请先处理草稿再切换。');return;}
 if(active!==device)await select(device);
 if(active===device){document.getElementById('followup-panel').open=true;renderFollowupContacts();}
}
function loadPreviewContacts(device){
 if(typeof savedConversations==='undefined'||previewLoadedDevice===device?.udid)return;
 previewLoadedDevice=device?.udid||null;
 savedConversations=device?Array.from({length:3},(_,index)=>({
  id:device.udid+'-contact-'+index,contact:'预览联系人 '+(index+1),phone_number:'+15550000'+String(index+1).padStart(3,'0'),
  messages:[{side:'incoming',time:'12:00',kind:'text',text:'Hello, can we talk later?',translation_zh:'你好，我们可以晚点聊吗？'}]
 })):[];
 currentConversationId=savedConversations[0]?.id||null;
 renderConversation();
}
function deviceLabel(device,index){
 let saved=null;
 if(!devicePreview&&backendMarks.loaded){
  const remote=backendMarks.labels[device.udid];
  if(remote&&typeof remote==='object')saved=remote;
 }
 if(!saved)try{saved=JSON.parse(localStorage.getItem(deviceLabelKey(device))||'null');}catch{}
 return {number:typeof saved?.number==='string'&&saved.number.trim()?saved.number:device.number||String(index+1).padStart(2,'0'),
  followup:typeof saved?.followup==='boolean'?saved.followup:saved?.remark==='待跟进'||device.followup===true,
  pending_im:typeof saved?.pending_im==='boolean'?saved.pending_im:device.pending_im===true,
  pending_card:typeof saved?.pending_card==='boolean'?saved.pending_card:device.pending_card===true};
}
function persistDeviceLabel(device,label){
 try{localStorage.setItem(deviceLabelKey(device),JSON.stringify(label));}
 catch{notice('保存失败，请允许此页面使用本地存储后重试。');return false;}
 if(!devicePreview&&device.udid){backendMarks.labels[device.udid]=label;backendMarks.dirty=true;scheduleBackendMarksSave();}
 return true;
}
function persistDeviceFollowups(device,records){
 try{localStorage.setItem(contactFollowupStorageKey(device),JSON.stringify(records));}
 catch{notice('保存失败，请允许此页面使用本地存储后重试。');return false;}
 if(!devicePreview&&device.udid){backendMarks.followups[device.udid]=records;backendMarks.dirty=true;scheduleBackendMarksSave();}
 return true;
}
function setDeviceFollowup(device,followup){
 const label=deviceLabel(device,latest.indexOf(device));
 if(!persistDeviceLabel(device,{...label,followup}))return;
 render(latest,active);
}
function setDeviceMark(device,changes){
 const label=deviceLabel(device,latest.indexOf(device));
 if(!persistDeviceLabel(device,{...label,...changes}))return;
 render(latest,active);
}
function editDevice(device,index){
 const label=deviceLabel(device,index);editingDevice=device;
 document.getElementById('device-number-input').value=label.number;
 document.getElementById('device-label-error').textContent='';
 document.getElementById('device-label-dialog').showModal();
 document.getElementById('device-number-input').focus();
}
document.getElementById('device-label-cancel').addEventListener('click',()=>document.getElementById('device-label-dialog').close());
document.getElementById('device-label-form').addEventListener('submit',event=>{
 event.preventDefault();if(!editingDevice)return;
 const number=document.getElementById('device-number-input').value.trim();
 const error=document.getElementById('device-label-error');
 if(!number||number.length>16){error.textContent='编号必填，最多 16 字。';return;}
 const label=deviceLabel(editingDevice,latest.indexOf(editingDevice));
 if(!persistDeviceLabel(editingDevice,{...label,number})){error.textContent='保存失败，请允许此页面使用本地存储后重试。';return;}
 document.getElementById('device-label-dialog').close();editingDevice=null;
 render(latest,active);
});
function sendFocus(card,on,selected=card.node.classList.contains('selected')){if(card.frame) card.frame.contentWindow.postMessage({type:'device-focus',active:on,visible:true,selected,working:workspaceBusy,controlReady:card.controlReady===true},card.origin);}
function releasePreview(card){
 if(!card.frame)return;
 sendFocus(card,false);
 card.frame.onload=null;card.frame.remove();card.frame=null;
 card.cover?.remove();card.cover=null;
 card.connectionNotice?.remove();card.connectionNotice=null;
 card.inputReady=false;
 card.lastActive=undefined;card.lastVisible=undefined;card.lastWorking=undefined;
}
function render(rows,selected,controller=controlOwner){
 latest=rows;active=selected;controlOwner=controller;
 schedulePhoneLayout();
 if(globalMonitor)globalMonitor.selected=selected;
 for(const [udid,job] of accessNotices){
  const row=rows.find(device=>device.udid===udid);
  if(!row||row.enabled===false){notice('设备 '+job.label+' 接入已停止');accessNotices.delete(udid);}
  else if(row.ready){notice('设备 '+job.label+' 已完成接入，连接已就绪');accessNotices.delete(udid);}
  else notice('设备 '+job.label+' 正在接入：'+(row.error||'等待画面连接…'));
 }
 for(const [udid,job] of reconnectNotices){
  const row=rows.find(device=>device.udid===udid);
  if(!row){notice('设备 '+job.label+' 已断开，请接入后刷新设备列表');reconnectNotices.delete(udid);}
  else if(row.reconnect_id===job.job&&!row.reconnecting){
   notice('设备 '+job.label+'：'+(row.reconnect_state==='ready'?(job.operation==='reboot'?'手机已重启，画面与操控已恢复':'系统会话与连接已重建')+'（'+(row.reconnect_elapsed||0)+'秒）':row.reconnect_error||'连接恢复未完成，请检查手机状态'));
   reconnectNotices.delete(udid);
  }else if(row.reconnect_id===job.job&&row.reconnecting){
   const stages={stopping:'停止旧连接',rebooting:'发送手机重启指令',waiting_boot:'等待手机开机，开机后自动重连',trusting:'检查并修复信任（若手机弹窗，请确认）',resetting:'清理手机端远程会话',starting:'建立新连接',checking:'检查操控通道'};
   notice('设备 '+job.label+'：正在'+(stages[row.reconnect_stage]||'重新连接')+'，已用时 '+(row.reconnect_elapsed||0)+' 秒…');
  }
 }
 syncDeviceRefreshControls();
 const connected=new Set(rows.map(device=>device.udid));
 // Keep ready viewers connected so a newly selected device already has a
 // decoded frame. Non-selected viewers throttle canvas drawing in viewer.js.
 for(const [udid,card] of cards){
  if(!rows.some(d=>d.udid===udid&&d.ready))releasePreview(card);
  if(!connected.has(udid)){card.node.remove();cards.delete(udid);}
 }
 syncDeveloperModeButton();
 if(screenshotDialog.open&&(!rows.some(d=>d.udid===selected&&d.ready)||screenshotDialog.dataset.device!==selected)){
  screenshotDialog.close();clearPhoneScreenshot();
 }
 const selectedDevice=rows.find(device=>device.udid===selected);
 controlPaused=smsInputBlocked(selectedDevice);
 syncSmsHandover(selectedDevice);
 syncScreenshotActions();
 if(phoneHomeButton)phoneHomeButton.disabled=!(controlOwner===selected&&rows.some(row=>row.udid===selected&&row.ready))||busy||workspaceBusy||controlPaused||devicePreview;
 if(devicePreview)loadPreviewContacts(selectedDevice);else{loadWorkspace(selected);syncWorkspaceControls();}
 syncContactFollowup();
 document.getElementById('device-count').textContent=rows.length+' 台';
 const deviceList=document.getElementById('device-list');deviceList.replaceChildren();
 const ordered=rows.map((device,index)=>({device,index,label:deviceLabel(device,index),followupCount:contactFollowupCount(device)}));
 ordered.sort((a,b)=>{
  const available=Number(b.device.ready===true)-Number(a.device.ready===true);
  if(available)return available;
  const manualOff=Number(a.device.enabled===false)-Number(b.device.enabled===false);
  if(manualOff)return manualOff;
  const numberOrder=String(a.label.number).localeCompare(String(b.label.number),undefined,{numeric:true})||a.index-b.index;
  return sortControl.value==='unread'&&rows.some(row=>row.notifications?.enabled===true)?
   ((b.device.notifications?.card_count??b.device.notifications?.items?.length??0)-(a.device.notifications?.card_count??a.device.notifications?.items?.length??0)||a.index-b.index):
   sortControl.value==='followup'?(b.followupCount-a.followupCount||a.index-b.index):numberOrder;
 });
 for(const {device:d,index,label,followupCount} of ordered){
  const entry=document.createElement('button');entry.type='button';entry.className='device-entry'+(selected===d.udid?' current':'');entry.disabled=busy||workspaceBusy||refreshingDevices;entry.setAttribute('aria-pressed',String(selected===d.udid));
  entry.dataset.udid=d.udid;
  const number=label.number;
  const nameWrap=document.createElement('span');nameWrap.className='device-number-wrap';
  const name=document.createElement('strong');name.textContent='设备 '+number;nameWrap.append(name);
  const remark=document.createElement('span');remark.className='device-remark'+(followupCount||label.followup?' followup':'');remark.textContent=followupCount||label.followup?'待跟进 '+followupCount:'无';
  remark.title='阅读区已勾选 '+followupCount+' 位联系人';
  remark.addEventListener('click',event=>{event.stopPropagation();showDeviceFollowups(d.udid);});
  const detail=document.createElement('span');detail.className='device-state';
  const phone=document.createElement('span');phone.className='device-phone';phone.setAttribute('aria-hidden','true');
  const notification=d.notifications;
  const setupError=String(d.error||'');
  const setupState=d.enabled===false?'已手动断开':setupError.includes('开发者模式未开启')?'开发者模式关闭':setupError.includes('信任')?'需解锁并信任':setupError.includes('镜像准备失败')?'投屏准备失败':'正在准备投屏';
  detail.textContent=devicePreview?'':!d.ready?setupState:d.readonly?'仅监看':d.active?'当前控制':'';
  entry.title='设备 '+number+' · '+remark.textContent+' · '+d.name+' · '+d.udid.slice(-8)+' · '+detail.textContent+
   (d.error?' · '+d.error:'');
  entry.setAttribute('aria-label',entry.title);
  entry.append(phone,nameWrap,remark);if(detail.textContent)entry.append(detail);entry.onclick=()=>select(d.udid);
  const tile=document.createElement('div');tile.className='device-tile';
  tile.addEventListener('contextmenu',event=>showDeviceMenu(event,d,index));
  entry.setAttribute('aria-haspopup','menu');
  entry.addEventListener('keydown',event=>{
   if(event.key==='ContextMenu'||(event.shiftKey&&event.key==='F10')){
    const bounds=entry.getBoundingClientRect();
    showDeviceMenu({preventDefault:()=>event.preventDefault(),clientX:bounds.left,clientY:bounds.bottom},d,index);
   }
  });
  tile.append(entry);deviceList.append(tile);
 }
 if(devicePreview){
  const device=rows.find(d=>d.udid===selected);
  const label=device?deviceLabel(device,rows.indexOf(device)):null;
  document.getElementById('empty').style.display='';
  for(const id of ['capture-current','refresh-messages','send-reply'])document.getElementById(id).disabled=true;
  globalMonitor?.render(ordered,cards,sortControl.value);
  return;
 }
 for(const d of rows){
  let card=cards.get(d.udid);
  if(!card){
   const node=document.createElement('article');node.dataset.udid=d.udid;
   const label=document.createElement('div');label.className='label';
   const name=document.createElement('span');name.textContent=d.name+' · '+d.udid.slice(-6);
   const button=document.createElement('button');button.className='pick';button.textContent='选择控制';button.onclick=()=>select(d.udid);
   const connectionButton=document.createElement('button');connectionButton.className='pick';
   connectionButton.onclick=()=>{const device=latest.find(row=>row.udid===d.udid);if(device)return changeDeviceAccess(device,{enabled:device.enabled===false});};
   label.append(name,button,connectionButton);node.append(label);
   const waiting=document.createElement('div');waiting.className='waiting';waiting.textContent='正在启动投屏…';node.append(waiting);
   card={node,button,connectionButton,waiting,frame:null,origin:'http://127.0.0.1:'+d.port};cards.set(d.udid,card);
  }
  if(!d.ready)card.waiting.textContent=d.error||'正在启动投屏…';
  card.controlReady=d.control_ready===true&&!d.readonly&&d.enabled!==false&&!d.sms_task_busy;
  card.connectionButton.textContent=d.enabled===false?'接入此台':'断开此台';
  card.connectionButton.disabled=busy||workspaceBusy||accessRequests.has(d.udid)||d.reconnecting||d.trust_pending;
  if(d.ready&&!card.frame){
   card.inputReady=false;
   const frame=document.createElement('iframe');frame.title=d.name+' 实时画面';frame.src=card.origin+'/?batch=1&manager='+encodeURIComponent(location.origin);frame.allow='clipboard-read; clipboard-write';
   frame.onload=()=>sendFocus(card,controlOwner===d.udid&&active===d.udid&&!controlPaused&&!busy,active===d.udid);card.frame=frame;card.waiting.remove();card.node.append(frame);
   const cover=document.createElement('button');cover.className='cover';cover.textContent='选择 '+d.name;cover.setAttribute('aria-label','选择 '+d.name+' 进行控制');cover.onclick=()=>select(d.udid);card.cover=cover;card.node.append(cover);
   const connectionNotice=document.createElement('div');connectionNotice.className='input-connection-status';connectionNotice.setAttribute('role','status');connectionNotice.textContent='控制连接检查中…';card.connectionNotice=connectionNotice;card.node.append(connectionNotice);
  }
  if(!card.frame&&card.waiting.parentElement!==card.node)card.node.append(card.waiting);
  const on=selected===d.udid;card.node.classList.toggle('selected',on);card.button.textContent=d.readonly?'仅监看':on&&controlOwner===d.udid?'正在控制':'选择控制';card.button.disabled=!d.ready||d.readonly||busy;
  const target=document.getElementById('selected');if(card.node.parentElement!==target)target.append(card.node);
  card.node.hidden=!on;
  const foreground=on;
  const controllable=foreground&&controlOwner===d.udid&&!d.readonly&&d.enabled!==false&&!controlPaused&&!busy;
  if(card.frame)card.frame.inert=foreground&&controlPaused;
  if(card.lastActive!==controllable||card.lastVisible!==foreground||card.lastWorking!==workspaceBusy||card.lastControlReady!==card.controlReady){sendFocus(card,controllable,foreground);card.lastActive=controllable;card.lastVisible=foreground;card.lastWorking=workspaceBusy;card.lastControlReady=card.controlReady;}
 }
 const empty=document.getElementById('empty');if(empty)empty.style.display=selected?'none':'';
 const owner=rows.find(d=>d.udid===selected);
 const ownerLabel=owner?deviceLabel(owner,rows.indexOf(owner)):null;
 globalMonitor?.render(ordered,cards,sortControl.value);
}
let pendingSelect=null;
async function select(udid){
 if(workspaceBusy||refreshingDevices||phonePastePending)return;
 if(busy){pendingSelect=udid;return;}
 window.ForegroundSync?.activity('select');
 globalMonitor?.openWorkbench();
 if(devicePreview){previewSelection=udid;render(previewDevices,previewSelection);return;}
  if(busy||workspaceBusy||refreshingDevices)return;selectionRevision++;busy=true;active=udid;controlOwner=null;for(const card of cards.values()){sendFocus(card,false);card.lastActive=false;}render(latest,active);
 try{const j=await deviceRequest('/api/select',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({udid})});active=j.selected??j.active;controlOwner=j.active;const card=cards.get(udid);if(card)card.controlReady=j.control_ready===true;}
 catch(e){active=null;controlOwner=null;notice(e.message);}
 finally{
  busy=false;render(latest,active);refresh();
  if(pendingSelect!==null){const next=pendingSelect;pendingSelect=null;if(next!==active)select(next);}
 }
}
const cpuUsage=document.getElementById('cpu-usage');let cpuUsageExpiry=null;
function showCpuUsage(value){
 clearTimeout(cpuUsageExpiry);cpuUsageExpiry=null;
 if(!cpuUsage)return;
 const valid=typeof value==='number'&&Number.isFinite(value)&&value>=0&&value<=100;
 const percent=valid?Math.round(value):null;
 document.getElementById('cpu-percent').textContent=valid?percent+'%':'--%';
 document.getElementById('cpu-bar-fill').style.width=(percent??0)+'%';
 cpuUsage.setAttribute('aria-label',valid?'CPU 使用率 '+percent+'%':'CPU 使用率暂不可用');
 cpuUsage.dataset.level=!valid?'unknown':percent>=90?'critical':percent>=80?'high':'normal';
 cpuUsage.title=valid?'整台电脑的 CPU 使用率；占用较高时，可断开暂不使用的手机。':'暂时无法获取整台电脑的 CPU 使用率';
 if(valid)cpuUsageExpiry=setTimeout(()=>showCpuUsage(null),5000);
}
window.addEventListener('pagehide',()=>clearTimeout(cpuUsageExpiry));
let cpuRefreshing=false;
async function refreshCpuUsage(){
 if(devicePreview||cpuRefreshing)return;
 cpuRefreshing=true;
 try{const j=await deviceRequest('/api/cpu',{cache:'no-store'},2500);showCpuUsage(j.cpu_percent);}
 catch{showCpuUsage(null);}
 finally{cpuRefreshing=false;}
}
let stateRequest=0,stateApplied=0;
async function refresh(){if(devicePreview){showCpuUsage(null);render(previewDevices,previewSelection);return;}const revision=selectionRevision,request=++stateRequest;try{const j=await deviceRequest('/api/state',{cache:'no-store'},8000);if(busy||revision!==selectionRevision||request<stateApplied)return;stateApplied=request;const serviceError=document.getElementById('device-service-error');if(serviceError){serviceError.textContent=j.device_discovery_error||'';serviceError.hidden=!j.device_discovery_error;}render(j.devices,j.selected??j.active,j.active);}catch(e){if(request>=stateApplied)notice('管理页面连接中断');}}
refresh();refreshCpuUsage();loadBackendMarks();if(!devicePreview){setInterval(refresh,2000);setInterval(refreshCpuUsage,3000);}

// New-message tasks: browser storage restores unfinished form input; submission
// creates a durable backend task, which sends now or at the selected local time.
(() => {
 const dialog=document.getElementById('new-sms-dialog'),form=document.getElementById('new-sms-form');
 const get=id=>document.getElementById('new-sms-'+id);
 const storageKey='iphone-new-sms-task-draft:v1';
 const textLibraryKey='iphone-new-sms-text-library:v1';
 let imported=null,devices={},fileRevision=0,inflight=false,saveTimer=0;
 const status=(message,error=false)=>{get('status').textContent=message;get('status').dataset.error=String(error);};
 function normalize(value){
  const clean=value.trim().replace(/[\s()\-]/g,'');
  if(/^\+\d{7,15}$/.test(clean))return clean;
  if(/^\d{10}$/.test(clean))return '+1'+clean;
  if(/^1\d{10}$/.test(clean))return '+'+clean;
  return null;
 }
 function parseNumbers(text){
  const seen=new Set(),numbers=[],invalid=[];let duplicates=0;
  text.replace(/^\uFEFF/,'').split(/\r?\n/).forEach((line,index)=>{
   if(!line.trim())return;
   const number=normalize(line);
   if(!number){invalid.push(index+1);return;}
   if(seen.has(number)){duplicates++;return;}
   seen.add(number);numbers.push(number);
  });
  return {numbers,duplicates,invalid};
 }
 const texts=()=>get('texts').value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
 function showImport(){
  const preview=get('number-preview');preview.replaceChildren();preview.hidden=!imported?.numbers?.length;
  if(!imported){get('file-info').textContent='尚未导入文件';return;}
  get('file-info').textContent=imported.name+' · '+imported.numbers.length+' 个有效号码'+
   (imported.duplicates?' · 去重 '+imported.duplicates+' 个':'')+
   (imported.invalid.length?' · 无效行 '+imported.invalid.slice(0,8).join('、')+(imported.invalid.length>8?'…':''):'');
  preview.textContent=imported.numbers.slice(0,6).join('　')+(imported.numbers.length>6?'　…':'');
 }
 function captureDevices(){
  for(const row of get('devices').querySelectorAll('[data-device]')){
   const previous=devices[row.dataset.device]||{};
   devices[row.dataset.device]={selected:row.querySelector('input[type=checkbox]').checked,
    min:Number(row.querySelector('[data-min]')?.value??previous.min??15),
    max:Number(row.querySelector('[data-max]')?.value??previous.max??25)};
  }
 }
 function windowMode(){return form.querySelector('[name=new-sms-start-mode]:checked').value==='daily_window';}
 const clampNumber=(value,min,max)=>Math.max(min,Math.min(max,value));
 function windowMinutes(){
  const start=get('window-start').value,end=get('window-end').value;
  if(!start||!end)return 420;
  const [sh,sm]=start.split(':').map(Number),[eh,em]=end.split(':').map(Number);
  const total=eh*60+em-(sh*60+sm);
  return total>0?total:420;
 }
 // 用户于 2026-12-03 指定：每日窗口的主要人工设置是起止时间；
 // 平均间隔/σ/每小时上限按号码数与设备数自动生成，仍可手动修改。
 function autoWindowParams(){
  if(!windowMode())return;
  captureDevices();
  const numberCount=imported?.numbers?.length||0;
  const deviceCount=Object.values(devices).filter(value=>value.selected).length;
  if(!numberCount||!deviceCount)return;
  const perDevice=Math.ceil(numberCount/deviceCount);
  const meanMinutes=clampNumber(Math.round(windowMinutes()/perDevice),1,120);
  get('interval-mean').value=String(meanMinutes);
  get('sigma').value='0.45';
  get('per-hour').value=String(clampNumber(Math.ceil(60/meanMinutes)+1,1,60));
  updateWindowPlan();
 }
 function updateWindowPlan(){
  const plan=document.getElementById('new-sms-window-plan');
  if(!plan||!windowMode()){if(plan)plan.hidden=true;return;}
  captureDevices();
  const numberCount=imported?.numbers?.length||0;
  const deviceCount=Object.values(devices).filter(value=>value.selected).length;
  if(!numberCount||!deviceCount){plan.hidden=true;return;}
  const minutes=windowMinutes();
  const meanMinutes=clampNumber(Math.round(Number(get('interval-mean').value)||1),1,120);
  const perHour=clampNumber(Math.round(Number(get('per-hour').value)||10),1,60);
  const estimate=Math.min(numberCount,Math.floor(minutes/meanMinutes)*deviceCount);
  const cap=Math.min(numberCount,Math.ceil(minutes/60)*perHour*deviceCount);
  plan.hidden=false;
  plan.textContent='预计每天可发约 '+estimate+' 条（硬上限 '+cap+' 条）；号码 '+numberCount+' 个，'+
   (estimate>=numberCount?'当天窗口内可发完。':'当天发不完，剩余次日窗口继续。');
 }
 function saveLocalDraft(){
  captureDevices();
  const currentDevices=Object.fromEntries(Object.entries(devices).filter(([id])=>latest.some(device=>device.udid===id)));
  const draft={version:1,name:get('name').value,imported,texts:texts(),devices:currentDevices,
   concurrency:Number(get('concurrency').value),startMode:form.querySelector('[name=new-sms-start-mode]:checked').value,
   startLocal:get('start-at').value,schedule:{windowStart:get('window-start').value,windowEnd:get('window-end').value,
    intervalMean:Number(get('interval-mean').value),sigma:Number(get('sigma').value),perHour:Number(get('per-hour').value),
    startDate:get('window-start-date').value},
   savedAt:new Date().toISOString(),status:'draft'};
  try{localStorage.setItem(storageKey,JSON.stringify(draft));}catch{}
 }
 function scheduleLocalDraftSave(){clearTimeout(saveTimer);saveTimer=setTimeout(saveLocalDraft,250);}
 function renderDevices(){
  const list=get('devices');list.replaceChildren();
  if(!latest.length){const hint=document.createElement('p');hint.className='new-sms-hint muted';hint.textContent='尚未发现设备，连接手机后重新打开此弹窗。';list.append(hint);return;}
  const wm=windowMode();
  document.getElementById('new-sms-device-heading').classList.toggle('window-mode',wm);
  latest.map((device,index)=>({device,index,label:deviceLabel(device,index)}))
   .sort((a,b)=>String(a.label.number).localeCompare(String(b.label.number),undefined,{numeric:true}))
   .forEach(({device,label})=>{
    const settings=devices[device.udid]||{selected:device.udid===active&&device.ready===true,min:15,max:25};
    const blocked=device.readonly||device.enabled===false;
    const row=document.createElement('div');row.className='new-sms-device-row';row.dataset.device=device.udid;row.dataset.ready=String(device.ready===true);
    if(wm)row.classList.add('window-mode');
    const title=document.createElement('label'),check=document.createElement('input');check.type='checkbox';check.checked=!!settings.selected&&!blocked;check.disabled=!!blocked;
    const name=document.createElement('span');name.textContent='设备 '+label.number;
    title.append(check,name);
    if(blocked||!device.ready){const note=document.createElement('small');note.textContent=blocked?'不可用':'待连接';title.append(note);}
    row.append(title);
    if(!wm){
     for(const field of ['min','max']){
      const input=document.createElement('input');input.type='number';input.min='1';input.max='86400';input.value=String(Number.isFinite(settings[field])?settings[field]:15);
      input.setAttribute('data-'+field,'');input.setAttribute('aria-label','设备 '+label.number+(field==='min'?' 最小间隔秒数':' 最大间隔秒数'));input.disabled=!!blocked;row.append(input);
     }
    }
    list.append(row);
   });
 }
 const updateTiming=()=>{
  const mode=form.querySelector('[name=new-sms-start-mode]:checked').value;
  const scheduled=mode==='scheduled',windowed=mode==='daily_window';
  get('start-at').disabled=!scheduled;
  get('window-fields').hidden=!windowed;
  get('window-pace').hidden=!windowed;
  get('default-interval').hidden=windowed;
  document.getElementById('new-sms-device-hint').textContent=windowed
   ?'每日窗口模式下忽略上方间隔，按任务级平均间隔与 σ 计算，各台独立计时。'
   :'从本条发送动作起，等待该设备下一次新建；等待期间其他设备继续运行。最小值与最大值相同即为固定间隔。';
  get('submit').textContent=scheduled?'保存定时发送':windowed?'保存每日窗口任务':'立即发送';
  renderDevices();updateWindowPlan();
 };
 const terminal=new Set(['completed','completed_with_errors','failed','uncertain','cancelled']);
 const activeSet=new Set(['running','waiting_for_device','queued','scheduled','paused']);
 const stateLabels={running:'正在发送',waiting_for_device:'等待设备',queued:'即将进行',scheduled:'即将进行',paused:'已暂停',completed:'已完成',completed_with_errors:'部分完成',failed:'失败',uncertain:'待核对',cancelled:'已取消'};
 const taskListDialog=document.getElementById('sms-task-list-dialog');
 const expandedTasks=new Set(),taskDetails=new Map();
 let listTimer=0,listFetching=false;
 const numberHistoryForm=document.getElementById('number-history-form');
 const numberHistoryInput=document.getElementById('number-history-input');
 const numberHistorySubmit=document.getElementById('number-history-submit');
 const numberHistoryResults=document.getElementById('number-history-results');
 const numberHistoryNumber=document.getElementById('number-history-number');
 const numberHistoryCount=document.getElementById('number-history-count');
 const numberHistoryStatus=document.getElementById('number-history-status');
 const numberHistorySends=document.getElementById('number-history-sends');
 const numberHistoryThreads=document.getElementById('number-history-threads');
 const numberHistoryEmpty=document.getElementById('number-history-empty');
 const numberHistoryNote=document.getElementById('number-history-note');
 const sendStatusLabels={sent_verified:'已确认发送',failed:'失败',uncertain:'结果不明',skipped:'已跳过',
  queued:'未发送',cancelled:'已取消',sending:'发送中',sent:'已发送'};
 let numberHistoryRevision=0,numberHistoryBusy=false;
 function historyElement(tag,className,text){
  const node=document.createElement(tag);
  if(className)node.className=className;
  if(text!==undefined&&text!==null)node.textContent=text;
  return node;
 }
 function historyStamp(value){
  const text=String(value||'').trim();
  const match=text.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  return match?`${match[1]}-${match[2]}-${match[3]} ${match[4]}:${match[5]}`:text;
 }
 function historyMessageTime(message){
  const value=String(message?.time||'').trim();
  if(!value)return '时间未知';
  const iso=value.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
  if(iso)return `${iso[4]}:${iso[5]} UTC`;
  const clock=value.match(/^(\d{1,2}):(\d{2})(?::\d{2})?\s*([ap]m)?$/i);
  if(clock){
   let hour=Number(clock[1]);
   if(clock[3])hour=hour%12+(clock[3].toLowerCase()==='pm'?12:0);
   return String(hour).padStart(2,'0')+':'+clock[2];
  }
  return value;
 }
 function setTaskListView(show){
  const wrap=taskListDialog.querySelector('.sms-task-table-wrap');
  const empty=document.getElementById('sms-task-list-empty');
  if(wrap)wrap.hidden=!show;
  if(!show&&empty)empty.hidden=true;
  numberHistoryResults.hidden=show;
  if(show)numberHistoryStatus.textContent='';
 }
 function numberHistoryDeviceText(udid,deviceNumbers){
  const index=latest.findIndex(device=>device.udid===udid);
  const label=String(index>=0?deviceLabel(latest[index],index).number:deviceNumbers[udid]||'').trim();
  if(!label)return '设备编号未知';
  if(label.startsWith('设备'))return label;
  return '设备'+(/^\d+$/.test(label)?label.padStart(2,'0'):label);
 }
 function renderNumberHistorySends(sends,summary,deviceNumbers){
  numberHistorySends.replaceChildren();
  const heading=historyElement('div','number-history-section-title',
   `发送记录：已确认 ${summary.sent||0} · 失败 ${summary.failed||0} · 结果不明 ${summary.uncertain||0} · 共 ${summary.total||0} 条`);
  numberHistorySends.append(heading);
  if(!sends.length){
   numberHistorySends.append(historyElement('p','new-sms-hint muted','没有找到该号码的任务或手动发送记录。'));
  }else{
   const list=historyElement('div','number-history-send-list');
   for(const row of sends.slice(0,30)){
    const item=historyElement('div','number-history-send');
    const status=String(row.status||'');
    const badge=historyElement('span','number-history-send-status'+(status==='failed'?' failed':status==='uncertain'?' uncertain':status==='sent_verified'?' sent':''),
     sendStatusLabels[status]||status||'状态未知');
    const deviceBadge=historyElement('span','number-history-device',numberHistoryDeviceText(row.device,deviceNumbers));
    const source=row.source==='manual'?'手动回复':(row.task_name||'任务发送');
    const meta=historyElement('span','number-history-send-meta',
     [historyStamp(row.sent_at)||historyStamp(row.created_at)||'时间未知',source].join(' · '));
    const head=historyElement('div','number-history-send-head');
    head.append(deviceBadge,badge,meta);
    item.append(head);
    if(row.text)item.append(historyElement('div','number-history-send-text',row.text));
    if(row.error)item.append(historyElement('div','number-history-send-error',row.error));
    list.append(item);
   }
   numberHistorySends.append(list);
   if(sends.length>30)numberHistorySends.append(historyElement('p','new-sms-hint muted',`仅显示最近 30 条，共 ${sends.length} 条。`));
  }
  numberHistorySends.hidden=false;
 }
 function renderNumberHistoryThreads(conversations,deviceNumbers){
  numberHistoryThreads.replaceChildren();
  for(const group of conversations){
   const section=historyElement('section','number-history-thread');
   const heading=historyElement('div','number-history-thread-head');
   const title=historyElement('strong','number-history-thread-title');
   title.append(historyElement('span','number-history-device',numberHistoryDeviceText(group.device,deviceNumbers)));
   const contact=String(group.contact||'').trim();
   const phone=String(group.phone_number||'').trim();
   if(contact&&contact.replace(/\D/g,'')!==phone.replace(/\D/g,''))title.append(' · '+contact);
   const meta=historyElement('span','muted',
    `${group.message_count||0} 条气泡 · ${group.snapshots||0} 份已保存记录 · 最近保存 ${historyStamp(group.last_captured)||'时间未知'}`);
   heading.append(title,meta);
   section.append(heading);
   const list=historyElement('div','number-history-messages');
   let previousDate='';
   for(const message of group.messages||[]){
    const dateLabel=typeof readingDateLabel==='function'?readingDateLabel(message):(message.date||'');
    const dateText=(dateLabel||message.date||'日期未知').replace(/\s+\d{1,2}:\d{2}$/,'')||'日期未知';
    if(dateText!==previousDate){
     list.append(historyElement('div','message-date',dateText));
     previousDate=dateText;
    }
    const outgoing=message.side==='outgoing';
    const node=historyElement('div','message '+(outgoing?'outgoing':message.side==='incoming'?'incoming':'unknown'));
    const side=outgoing?'我方':message.side==='incoming'?'对方':'待核对';
    node.append(historyElement('div','message-meta',`${side} · ${historyMessageTime(message)}`));
    const bubble=historyElement('div','bubble');
    const body=message.text||(message.kind==='attachment'?'[附件消息]':message.decode_error?'[正文解析未完成]':'[无文字内容]');
    bubble.append(historyElement('div','original',body));
    node.append(bubble);
    const statusText=typeof readingBubbleStatus==='function'?readingBubbleStatus(message):'';
    if(statusText)node.append(historyElement('div','message-status'+(message.bubble_status?.delivery==='not_delivered'?' failed':''),statusText));
    list.append(node);
   }
   section.append(list);
   numberHistoryThreads.append(section);
  }
 }
 async function runNumberHistoryQuery(){
  const raw=String(numberHistoryInput.value||'').trim();
  if(raw.replace(/\D/g,'').length<7){
   setTaskListView(false);
   numberHistoryNumber.textContent=raw||'—';numberHistoryCount.textContent='';
   numberHistoryStatus.textContent='请输入至少 7 位号码';
   numberHistorySends.hidden=true;numberHistorySends.replaceChildren();
   numberHistoryThreads.replaceChildren();numberHistoryEmpty.hidden=true;numberHistoryNote.hidden=true;
   numberHistoryInput.focus();return;
  }
  if(numberHistoryBusy)return;
  numberHistoryBusy=true;numberHistorySubmit.disabled=true;numberHistorySubmit.textContent='查询中…';
  const revision=++numberHistoryRevision;
  setTaskListView(false);
  numberHistoryNumber.textContent=raw;numberHistoryCount.textContent='';numberHistoryStatus.textContent='正在读取已上墙记录…';
  numberHistorySends.hidden=true;numberHistorySends.replaceChildren();
  numberHistoryThreads.replaceChildren();numberHistoryEmpty.hidden=true;
  numberHistoryEmpty.textContent='没有找到该号码已上墙的气泡。';numberHistoryNote.hidden=true;
  try{
   const data=await deviceRequest('/api/number-history?number='+encodeURIComponent(raw),{cache:'no-store'},20000);
   if(revision!==numberHistoryRevision)return;
   numberHistoryNumber.textContent=data.number||raw;
   const total=(data.conversations||[]).reduce((count,item)=>count+(item.message_count||0),0);
   numberHistoryCount.textContent=` · 已上墙 ${total} 条气泡 · ${(data.conversations||[]).length} 个设备会话 · 发送记录 ${data.send_summary?.total||0} 条`;
   numberHistoryStatus.textContent='';
   const deviceNumbers=data.device_numbers||{};
   renderNumberHistorySends(data.sends||[],data.send_summary||{},deviceNumbers);
   renderNumberHistoryThreads(data.conversations||[],deviceNumbers);
   numberHistoryEmpty.hidden=total>0;
   numberHistoryEmpty.textContent=(data.send_summary?.total||0)>0
    ?'没有找到该号码已上墙的气泡；上方发送记录显示它有过发送。'
    :'没有找到该号码已上墙的气泡。';
   numberHistoryNote.hidden=false;
   numberHistoryNote.textContent=`只读取电脑已保存的上墙记录，不读取手机；合并 ${data.matched_files||0} 份上墙保存记录并去重。`;
  }catch(error){
   if(revision!==numberHistoryRevision)return;
   numberHistoryStatus.textContent='查询失败：'+error.message;
   numberHistoryEmpty.hidden=false;
   numberHistoryEmpty.textContent='查询失败：'+error.message;
  }finally{
   if(revision===numberHistoryRevision){numberHistoryBusy=false;numberHistorySubmit.disabled=false;numberHistorySubmit.textContent='查询';}
  }
 }
 numberHistoryForm.addEventListener('submit',event=>{event.preventDefault();void runNumberHistoryQuery();});
 document.getElementById('number-history-back').addEventListener('click',()=>{
  numberHistoryRevision++;numberHistoryBusy=false;
  numberHistorySubmit.disabled=false;numberHistorySubmit.textContent='查询';
  setTaskListView(true);void refreshTaskList();
 });
 document.getElementById('sms-task-list-open').addEventListener('click',async()=>{
  setTaskListView(true);
  taskListDialog.showModal();await refreshTaskList();
  clearInterval(listTimer);listTimer=setInterval(()=>{if(taskListDialog.open&&numberHistoryResults.hidden)void refreshTaskList();},3000);
 });
 document.getElementById('sms-task-list-close').addEventListener('click',()=>taskListDialog.close());
 taskListDialog.addEventListener('close',()=>{
  clearInterval(listTimer);listTimer=0;expandedTasks.clear();taskDetails.clear();
  numberHistoryRevision++;numberHistoryBusy=false;
  numberHistorySubmit.disabled=false;numberHistorySubmit.textContent='查询';
  setTaskListView(true);
 });
 function downloadNumbers(filename,numbers){
  if(!numbers.length){notice('没有可导出的号码');return;}
  const text='\ufeff'+numbers.join('\r\n')+'\r\n';
  const url=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'})),link=document.createElement('a');
  link.href=url;link.download=filename;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
 }
 function taskUnsentNumbers(task){
  return (task.items||[]).filter(item=>item.status==='queued'||item.status==='cancelled').map(item=>item.number);
 }
 function taskFailedNumbers(task){
  return (task.items||[]).filter(item=>['failed','uncertain','skipped'].includes(item.status)||item.phase==='return_failed')
   .map(item=>item.number).filter(Boolean);
 }
 function deviceName(udid){
  const index=latest.findIndex(device=>device.udid===udid);
  return index>=0?'设备 '+deviceLabel(latest[index],index).number:udid.slice(-4);
 }
 function renderTaskDetail(task,container){
  container.replaceChildren();
  const wrap=document.createElement('div');wrap.className='task-detail';
  const counts=task.counts||{};
  const sent=counts.sent_verified||0,skipped=counts.skipped||0,failed=counts.failed||0;
  const queued=counts.queued||0,cancelled=counts.cancelled||0,unsent=queued+cancelled;
  const summary=document.createElement('p');summary.className='task-detail-summary';
  summary.textContent=`总数 ${task.total||0} · 已确认发送 ${sent} · 失败 ${failed} · 结果不明跳过 ${skipped} · 未发送 ${unsent}${cancelled?`（其中已取消 ${cancelled}）`:''}`;
  wrap.append(summary);
  if(task.error){const line=document.createElement('p');line.className='task-detail-error muted';line.textContent=task.error;wrap.append(line);}
  const removed=task.removed_duplicates||[];
  if(removed.length){
   const line=document.createElement('p');line.className='task-detail-removed';
   line.textContent=`已自动剔除 ${removed.length} 个今天已发送过的号码（未重复发送）`;
   const exp=document.createElement('button');exp.type='button';exp.className='secondary';exp.textContent='导出剔除号码';
   exp.addEventListener('click',()=>downloadNumbers(`已剔除号码_${task.date}_${task.id.slice(0,8)}.txt`,removed));
   line.append(' ',exp);wrap.append(line);
  }
  const deviceRow=document.createElement('div');deviceRow.className='task-detail-devices';
  const deviceNumber=udid=>{
   const index=latest.findIndex(device=>device.udid===udid);
   return index>=0?String(deviceLabel(latest[index],index).number):udid.slice(-4);
  };
  const deviceRows=[...(task.device_progress||[])].sort((a,b)=>
   deviceNumber(a.udid).localeCompare(deviceNumber(b.udid),undefined,{numeric:true}));
  const deviceControls=activeSet.has(task.status)&&task.status!=='paused';
  for(const device of deviceRows){
   const row=document.createElement('div');row.className='task-detail-device';
   const info=document.createElement('span');
   info.textContent=`${deviceName(device.udid)}：${device.sent}/${device.total} 已发 · 失败 ${device.failed} · 剩余 ${device.remaining}`;
   if(device.paused)info.textContent+=' · 已暂停';
   if(device.cancelled)info.textContent+=' · 已取消';
   row.append(info);
   if(deviceControls){
    if(device.paused){
     const startOne=document.createElement('button');startOne.type='button';startOne.className='secondary';startOne.textContent='本机开始';
     startOne.addEventListener('click',async()=>{
      startOne.disabled=true;
      try{await deviceRequest('/api/sms-tasks/'+encodeURIComponent(task.id)+'/resume',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({device:device.udid})},10000);notice('已开始此台。');void refreshTaskList();}
      catch(error){notice('未能开始此台：'+error.message);}
      finally{startOne.disabled=false;}
     });
     row.append(startOne);
    }else if(!device.cancelled){
     const pauseOne=document.createElement('button');pauseOne.type='button';pauseOne.className='secondary';pauseOne.textContent='本机暂停';
     pauseOne.addEventListener('click',async()=>{
      if(!confirm('确定暂停此台？正在发送的单条短信会先完成，此台排队号码保留。'))return;
      pauseOne.disabled=true;
      try{await deviceRequest('/api/sms-tasks/'+encodeURIComponent(task.id)+'/pause',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({device:device.udid})},8000);notice('已请求暂停此台。');void refreshTaskList();}
      catch(error){notice('暂停此台失败：'+error.message);}
      finally{pauseOne.disabled=false;}
     });
     const cancelOne=document.createElement('button');cancelOne.type='button';cancelOne.className='secondary';cancelOne.textContent='本机取消';
     cancelOne.addEventListener('click',async()=>{
      if(!confirm('确定取消此台的剩余号码？正在发送的单条短信会先完成，此台排队号码不再发送。'))return;
      cancelOne.disabled=true;
      try{await deviceRequest('/api/sms-tasks/'+encodeURIComponent(task.id)+'/cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({device:device.udid})},8000);notice('已取消此台剩余号码。');void refreshTaskList();}
      catch(error){notice('取消此台失败：'+error.message);}
      finally{cancelOne.disabled=false;}
     });
     row.append(pauseOne,cancelOne);
    }
   }
   deviceRow.append(row);
  }
  wrap.append(deviceRow);
  // 用户于 2026-12-02 指定：展开任务不再逐条展示号码明细表，保留汇总、设备进度与操作按钮。
  const actions=document.createElement('div');actions.className='task-detail-actions';
  const exportUnsent=document.createElement('button');exportUnsent.type='button';exportUnsent.className='secondary';
  exportUnsent.textContent='一键导出未发送号码';
  exportUnsent.addEventListener('click',()=>downloadNumbers(`未发送号码_${task.date}_${task.id.slice(0,8)}.txt`,taskUnsentNumbers(task)));
  actions.append(exportUnsent);
  const exportFailed=document.createElement('button');exportFailed.type='button';exportFailed.className='secondary';
  exportFailed.textContent='导出失败号码';
  exportFailed.addEventListener('click',()=>downloadNumbers(`失败手机号_${task.date}_${task.id.slice(0,8)}.txt`,taskFailedNumbers(task)));
  actions.append(exportFailed);
  if(activeSet.has(task.status)){
   if(task.status!=='paused'){
    const pauseAll=document.createElement('button');pauseAll.type='button';pauseAll.textContent='全部暂停';
    pauseAll.addEventListener('click',async()=>{
     if(!confirm('确定暂停整个任务？正在发送的单条短信会先完成，排队号码保留，可随时开始。'))return;
     pauseAll.disabled=true;
     try{await deviceRequest('/api/sms-tasks/'+encodeURIComponent(task.id)+'/pause',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'},8000);notice('已请求暂停；正在发送的单条会先完成。');void refreshTaskList();}
     catch(error){notice('暂停失败：'+error.message);}
     finally{pauseAll.disabled=false;}
    });
    actions.append(pauseAll);
   }else{
    const startAll=document.createElement('button');startAll.type='button';startAll.textContent='全部开始';
    startAll.addEventListener('click',async()=>{
     startAll.disabled=true;
     try{await deviceRequest('/api/sms-tasks/'+encodeURIComponent(task.id)+'/resume',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'},10000);notice('已开始，请在任务列表查看进度。');void refreshTaskList();}
     catch(error){notice('未能开始：'+error.message);}
     finally{startAll.disabled=false;}
    });
    actions.append(startAll);
   }
   const cancel=document.createElement('button');cancel.type='button';cancel.textContent='全部取消';
   cancel.addEventListener('click',async()=>{
    if(!confirm('确定取消整个任务？正在发送的单条短信会先完成，排队号码不再发送。'))return;
    cancel.disabled=true;
    try{await deviceRequest('/api/sms-tasks/'+encodeURIComponent(task.id)+'/cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'},8000);notice('已请求取消；正在发送的单条会先完成，不会自动重发。');void refreshTaskList();}
    catch(error){notice('取消失败：'+error.message);}
    finally{cancel.disabled=false;}
   });
   actions.append(cancel);
  }
  if(['failed','uncertain','completed_with_errors'].includes(task.status)){
   const resume=document.createElement('button');resume.type='button';
   resume.textContent=task.status==='uncertain'?'继续发送剩余号码':task.status==='completed_with_errors'?'重发失败号码':'继续发送';
   resume.addEventListener('click',async()=>{
    if(task.status==='uncertain'&&!confirm('发送结果不明的号码将被跳过且不会自动重发。请确认你已在手机上核对过这些号码。是否继续发送剩余号码？'))return;
    if(task.status==='completed_with_errors'&&!confirm('将重发明确失败的号码；结果不明已跳过的号码不会重发。是否继续？'))return;
    resume.disabled=true;
    try{await deviceRequest('/api/sms-tasks/'+encodeURIComponent(task.id)+'/resume',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'},10000);notice('已继续发送，请在任务列表查看进度。');void refreshTaskList();}
    catch(error){notice('未能继续：'+error.message);}
    finally{resume.disabled=false;}
   });
   actions.append(resume);
  }
  wrap.append(actions);container.append(wrap);
 }
 async function refreshTaskList(){
  if(listFetching)return;listFetching=true;
  const body=document.getElementById('sms-task-list-body'),empty=document.getElementById('sms-task-list-empty');
  const wrap=taskListDialog.querySelector('.sms-task-table-wrap');
  const scrollTop=wrap?wrap.scrollTop:0;
  try{
   for(const id of expandedTasks){
    try{taskDetails.set(id,await deviceRequest('/api/sms-tasks?id='+encodeURIComponent(id),{cache:'no-store'},8000));}
    catch(error){taskDetails.set(id,{read_error:'无法读取任务详情：'+error.message});}
   }
   const result=await deviceRequest('/api/sms-tasks/daily',{cache:'no-store'},10000);
   const rows=new Map();
   for(const row of body.querySelectorAll('tr[data-task-id]'))rows.set(row.dataset.taskId,row);
   const expandRows=new Map();
   for(const row of body.querySelectorAll('tr.task-expand-row[data-expand-for]'))expandRows.set(row.dataset.expandFor,row);
   const seen=new Set(),seenExpanded=new Set(),ordered=[];
   for(const task of result.tasks){
    seen.add(task.id);
    const unsent=Math.max(0,(task.total||0)-(task.sent||0)-(task.failed||0));
    let row=rows.get(task.id);
    if(!row){
     row=document.createElement('tr');row.dataset.taskId=task.id;
     const date=document.createElement('td');row.append(date);
     const st=document.createElement('td');row.append(st);
     const sentCell=document.createElement('td');row.append(sentCell);
     const repliedCell=document.createElement('td');row.append(repliedCell);
     const unsentCell=document.createElement('td');row.append(unsentCell);
     const replyRateCell=document.createElement('td');row.append(replyRateCell);
     const action=document.createElement('td');
     const toggle=document.createElement('button');toggle.type='button';toggle.className='secondary';
     action.append(toggle);row.append(action);
     row.addEventListener('click',event=>{if(event.target!==toggle)toggle.click();});
     toggle.addEventListener('click',()=>{
      if(expandedTasks.has(task.id)){expandedTasks.delete(task.id);taskDetails.delete(task.id);}
      else expandedTasks.add(task.id);
      void refreshTaskList();
     });
    }
    row.dataset.active=String(activeSet.has(task.status));
    row.cells[0].textContent=task.date;
    row.cells[1].textContent=task.name+' · '+(stateLabels[task.status]||task.status)
     +(task.schedule?` · 每日 ${task.schedule.window_start}–${task.schedule.window_end} · 每台≤${task.schedule.per_hour}条/时`:'')
     +(task.status==='scheduled'?' · '+new Date(task.due_at*1000).toLocaleTimeString():'');
    row.cells[2].textContent=String(task.sent);
    // 用户于 2026-12-05 指定：已发送数右侧显示回复数；失败数与未发送数合并为“未发送”；回复率放在未发送与操作之间，精确到 0.1%。
    row.cells[3].textContent=String(task.replied??0);
    row.cells[4].textContent=String(Math.max(0,(task.total||0)-(task.sent||0)));
    row.cells[5].textContent=task.sent?Number(task.reply_rate||0).toFixed(1)+'%':'—';
    row.cells[6].querySelector('button').textContent=expandedTasks.has(task.id)?'收起':'展开';
    ordered.push(row);
    if(expandedTasks.has(task.id)){
     let expandRow=expandRows.get(task.id);
     if(!expandRow){
      expandRow=document.createElement('tr');expandRow.className='task-expand-row';expandRow.dataset.expandFor=task.id;
      const cell=document.createElement('td');cell.colSpan=7;expandRow.append(cell);
     }
     const cell=expandRow.cells[0];
     const detail=taskDetails.get(task.id);
     if(detail&&!detail.read_error){
      const key=JSON.stringify(detail);
      if(expandRow.dataset.detailKey!==key){
       renderTaskDetail(detail,cell);
       expandRow.dataset.detailKey=key;
      }
     }else{
      cell.textContent=(detail&&detail.read_error)||'正在读取任务详情…';
      expandRow.dataset.detailKey='';
     }
     ordered.push(expandRow);
     seenExpanded.add(task.id);
    }
   }
   for(const row of ordered)body.append(row);
   for(const [id,row] of rows)if(!seen.has(id))row.remove();
   for(const [id,row] of expandRows)if(!seenExpanded.has(id))row.remove();
   empty.hidden=result.tasks.length>0;
   if(wrap)wrap.scrollTop=scrollTop;
  }catch(error){empty.hidden=false;empty.textContent='任务列表暂不可用：'+error.message;}
  finally{listFetching=false;}
 }
 function open(){
  let draft=null;try{draft=JSON.parse(localStorage.getItem(storageKey)||'null');}catch{}
  imported=null;devices={};get('texts').value='';get('min').value='15';get('max').value='25';get('concurrency').value='2';
  get('window-start').value='06:00';get('window-end').value='13:00';get('interval-mean').value='7';get('sigma').value='0.45';get('per-hour').value='10';
  const now=new Date(),tomorrow=new Date(now.getFullYear(),now.getMonth(),now.getDate()+1,6),z=n=>String(n).padStart(2,'0');
  get('window-start-date').value=now.getFullYear()+'-'+z(now.getMonth()+1)+'-'+z(now.getDate());
  get('name').value='短信任务 '+now.getFullYear()+'-'+z(now.getMonth()+1)+'-'+z(now.getDate())+'-'+z(now.getHours())+'-'+z(now.getMinutes());
  get('start-at').value=tomorrow.getFullYear()+'-'+z(tomorrow.getMonth()+1)+'-'+z(tomorrow.getDate())+'T06:00';
  form.querySelector('[name=new-sms-start-mode][value=immediate]').checked=true;
  if(draft?.version===1){
   if(draft.imported&&Array.isArray(draft.imported.numbers)&&Array.isArray(draft.imported.invalid))imported=draft.imported;
   if(draft.devices&&typeof draft.devices==='object')devices=draft.devices;
   get('name').value=draft.name||get('name').value;
   get('texts').value=Array.isArray(draft.texts)?draft.texts.join('\n'):'';
   get('concurrency').value=String(Math.min(3,draft.concurrency||2));
   if(draft.startMode==='scheduled'||draft.startMode==='daily_window')form.querySelector('[name=new-sms-start-mode][value='+draft.startMode+']').checked=true;
   if(draft.startLocal)get('start-at').value=draft.startLocal;
   if(draft.schedule&&typeof draft.schedule==='object'){
    if(draft.schedule.windowStart)get('window-start').value=draft.schedule.windowStart;
    if(draft.schedule.windowEnd)get('window-end').value=draft.schedule.windowEnd;
    if(draft.schedule.startDate&&draft.schedule.startDate>=get('window-start-date').value)get('window-start-date').value=draft.schedule.startDate;
    if(Number.isFinite(draft.schedule.intervalMean))get('interval-mean').value=String(draft.schedule.intervalMean);
    if(Number.isFinite(draft.schedule.sigma))get('sigma').value=String(draft.schedule.sigma);
    if(Number.isFinite(draft.schedule.perHour))get('per-hour').value=String(draft.schedule.perHour);
   }
  }
  fileRevision++;get('file').value='';showImport();renderDevices();updateTiming();
  if(!draft?.version&&!get('texts').value){try{const savedLibrary=JSON.parse(localStorage.getItem(textLibraryKey)||'null');if(savedLibrary&&Array.isArray(savedLibrary.texts))get('texts').value=savedLibrary.texts.join('\n');}catch{}}
  get('text-count').textContent=texts().length+' 条';
  get('timezone').textContent='本地时区：'+Intl.DateTimeFormat().resolvedOptions().timeZone;
  status(draft?'已恢复上次未提交的配置。':(get('texts').value.trim()?'已保留上次短信文本库，可直接复用或修改。':'导入号码、填写正文并选择设备。'));
  get('submit').disabled=false;inflight=false;
  dialog.showModal();
 }
 function resetForm(){
  imported=null;devices={};fileRevision++;get('file').value='';
  get('texts').value='';get('name').value='';get('min').value='15';get('max').value='25';get('concurrency').value='2';
  get('start-at').value='';form.querySelector('[name=new-sms-start-mode][value=immediate]').checked=true;
  get('window-start').value='06:00';get('window-end').value='13:00';get('interval-mean').value='7';get('sigma').value='0.45';get('per-hour').value='10';
  const resetNow=new Date(),zr=n=>String(n).padStart(2,'0');
  get('window-start-date').value=resetNow.getFullYear()+'-'+zr(resetNow.getMonth()+1)+'-'+zr(resetNow.getDate());
  try{localStorage.removeItem(storageKey);}catch{}
  showImport();renderDevices();updateTiming();
  get('text-count').textContent='0 条';
  status('导入号码、填写正文并选择设备。');
 }
 document.getElementById('new-sms-task').addEventListener('click',open);
 get('close').addEventListener('click',()=>dialog.close());
 dialog.addEventListener('close',()=>{fileRevision++;clearTimeout(saveTimer);});
 form.addEventListener('input',scheduleLocalDraftSave);
 form.addEventListener('change',scheduleLocalDraftSave);
 form.querySelectorAll('[name=new-sms-start-mode]').forEach(input=>input.addEventListener('change',()=>{updateTiming();if(windowMode())autoWindowParams();}));
 form.querySelector('.new-sms-file-button').addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();get('file').click();}});
 get('texts').addEventListener('input',()=>{get('text-count').textContent=texts().length+' 条';});
 get('window-start').addEventListener('change',()=>{if(windowMode())autoWindowParams();});
 get('window-end').addEventListener('change',()=>{if(windowMode())autoWindowParams();});
 get('interval-mean').addEventListener('input',updateWindowPlan);
 get('per-hour').addEventListener('input',updateWindowPlan);
 get('select-all').addEventListener('click',()=>{for(const row of get('devices').querySelectorAll('[data-device]')){const input=row.querySelector('input[type=checkbox]');input.checked=row.dataset.ready==='true'&&!input.disabled;}scheduleLocalDraftSave();if(windowMode())autoWindowParams();});
 get('select-none').addEventListener('click',()=>{get('devices').querySelectorAll('input[type=checkbox]').forEach(input=>{input.checked=false;});scheduleLocalDraftSave();if(windowMode())autoWindowParams();});
 get('apply-interval').addEventListener('click',()=>{
  const min=Number(get('min').value),max=Number(get('max').value);
  if(!Number.isInteger(min)||!Number.isInteger(max)||min<1||max<min||max>86400){status('请输入有效间隔：1–86400 秒，最大值不能小于最小值。',true);return;}
  for(const row of get('devices').querySelectorAll('[data-device]'))if(row.querySelector('input[type=checkbox]').checked){row.querySelector('[data-min]').value=String(min);row.querySelector('[data-max]').value=String(max);}
  status('已应用到勾选设备，各台仍可单独修改。');
  scheduleLocalDraftSave();
 });
 get('file').addEventListener('change',async()=>{
  const file=get('file').files[0],revision=++fileRevision;if(!file)return;
  if(!/\.txt$/i.test(file.name)||file.size>2*1024*1024){status('请选择不超过 2 MB 的 TXT 文件。',true);return;}
  try{
   const bytes=new Uint8Array(await file.arrayBuffer());let text;
   if(bytes[0]===255&&bytes[1]===254)text=new TextDecoder('utf-16le').decode(bytes);
   else if(bytes[0]===254&&bytes[1]===255)text=new TextDecoder('utf-16be').decode(bytes);
   else{try{text=new TextDecoder('utf-8',{fatal:true}).decode(bytes);}catch{text=new TextDecoder('gb18030',{fatal:true}).decode(bytes);}}
   const parsed=parseNumbers(text);
   if(revision!==fileRevision||!dialog.open)return;
   imported={name:file.name,importedAt:new Date().toISOString(),...parsed};showImport();
   if(windowMode())autoWindowParams();
   status(parsed.numbers.length?'号码已导入，原 TXT 不变。':'未找到有效号码，请检查文件内容。',!parsed.numbers.length);scheduleLocalDraftSave();
  }catch{if(revision===fileRevision)status('文件读取失败，请检查文件编码或重新选择。',true);}
 });
 form.addEventListener('submit',async event=>{
  event.preventDefault();captureDevices();
  if(inflight)return;
  if(devicePreview){status('预览模式不能创建或发送短信任务。',true);return;}
  const available=new Set(latest.filter(device=>!device.readonly&&device.enabled!==false).map(device=>device.udid));
  const ready=new Set(latest.filter(device=>device.ready&&!device.readonly&&device.enabled!==false).map(device=>device.udid));
  const selected=Object.entries(devices).filter(([id,value])=>value.selected&&available.has(id));
  if(!imported?.numbers.length){status('请先导入有效号码 TXT。',true);return;}
  if(imported.invalid.length){status('TXT 存在无效行，请修正后重新导入；任务未创建。',true);return;}
  const library=texts();if(!library.length||library.some(text=>text.length>6000)){status('文本库至少需要一条正文，每条不超过 6000 字。',true);return;}
  if(!selected.length){status('请至少勾选一台参与设备。',true);return;}
  if(!windowMode()&&selected.some(([,value])=>!Number.isInteger(value.min)||!Number.isInteger(value.max)||value.min<1||value.max<value.min||value.max>86400)){status('请检查勾选设备的间隔：1–86400 秒，最大值不能小于最小值。',true);return;}
  const concurrency=Number(get('concurrency').value);if(!Number.isInteger(concurrency)||concurrency<1||concurrency>3||concurrency>selected.length){status('在途自动发送同时最多 3 台，且不能超过所选设备数。',true);return;}
  const startMode=form.querySelector('[name=new-sms-start-mode]:checked').value,startLocal=get('start-at').value;
  if(startMode==='scheduled'&&(!startLocal||!Number.isFinite(new Date(startLocal).getTime())||new Date(startLocal).getTime()<=Date.now())){status('请选择未来的定时开始日期和时间。',true);return;}
  if(startMode==='immediate'&&selected.some(([id])=>!ready.has(id))){status('立即发送所选设备必须已就绪；设备恢复画面后重试，或改为定时发送。',true);return;}
  let schedule=null;
  if(startMode==='daily_window'){
   const windowStart=get('window-start').value,windowEnd=get('window-end').value,startDate=get('window-start-date').value;
   const nowCheck=new Date(),zn=n=>String(n).padStart(2,'0'),todayValue=nowCheck.getFullYear()+'-'+zn(nowCheck.getMonth()+1)+'-'+zn(nowCheck.getDate());
   if(!startDate||startDate<todayValue){status('每日窗口开始日期必须为今天或之后的日期。',true);return;}
   if(!windowStart||!windowEnd||windowStart>=windowEnd){status('请设置有效的每日窗口：结束时间必须晚于开始时间。',true);return;}
   const intervalMean=Number(get('interval-mean').value),perHour=Number(get('per-hour').value),sigma=Number(get('sigma').value);
   if(!Number.isInteger(intervalMean)||intervalMean<1||intervalMean>120){status('平均间隔须为 1–120 分钟。',true);return;}
   if(![0.35,0.45,0.60].includes(sigma)){status('间隔波动 σ 档位无效。',true);return;}
   if(!Number.isInteger(perHour)||perHour<1||perHour>60){status('每小时上限须为 1–60 条。',true);return;}
   // 后端字段为下划线键；旧版前端误用驼峰键导致“每日窗口参数无效”。
   schedule={window_start:windowStart,window_end:windowEnd,interval_mean:intervalMean*60,sigma,per_hour:perHour,start_date:startDate};
  }
  const taskDevices=Object.fromEntries(selected.map(([id,value])=>[id,{min:value.min,max:value.max}]));
  const payload={name:get('name').value.trim(),numbers:imported.numbers,texts:library,devices:taskDevices,concurrency,startMode,
   startAt:startMode==='scheduled'?new Date(startLocal).toISOString():null,schedule,timezone:Intl.DateTimeFormat().resolvedOptions().timeZone};
  inflight=true;get('submit').disabled=true;get('submit').setAttribute('aria-busy','true');status(startMode==='scheduled'?'正在保存定时发送任务…':startMode==='daily_window'?'正在保存每日窗口任务…':'正在创建立即发送任务…');
  try{
   const task=await deviceRequest('/api/sms-tasks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)},20000);
   const removed=(task.removed_duplicates||[]).length;
   try{library.length?localStorage.setItem(textLibraryKey,JSON.stringify({texts:library,savedAt:new Date().toISOString()})):localStorage.removeItem(textLibraryKey);}catch{}
   resetForm();dialog.close();
   notice((startMode==='scheduled'?'定时发送任务已保存；到时会自动执行。':startMode==='daily_window'?'每日窗口任务已保存；只在所选时段发送，未发完次日继续。':'立即发送任务已创建，后台开始执行。')+
    (removed?` 已自动剔除 ${removed} 个今天已发送过的号码（未重复发送）。`:'')+'请在任务列表查看进度。');
  }catch(error){status('任务未创建：'+error.message,true);}
  finally{inflight=false;get('submit').disabled=false;get('submit').removeAttribute('aria-busy');}
 });
 const statsDialog=document.getElementById('daily-stats-dialog');
 if(statsDialog){
  const statsRefresh=document.getElementById('daily-stats-refresh'),statsClose=document.getElementById('daily-stats-close'),
   statsOpen=document.getElementById('daily-stats-open'),statsChart=document.getElementById('daily-stats-chart'),
   statsTooltip=document.getElementById('daily-stats-tooltip'),statsLegend=document.getElementById('daily-stats-legend');
  let statsCache=null,statsView='daily',statsLoading=false;
  const SERIES=[
   {key:'sent',label:'发送',color:'#e8e6c8',dashed:false,axis:'count'},
   {key:'replied',label:'回复',color:'#4AADE8',dashed:false,axis:'count'},
   {key:'detailed',label:'详聊',color:'#B48EAD',dashed:false,axis:'count'},
   {key:'reply_rate',label:'回复率',color:'#6fbf73',dashed:true,axis:'rate'},
   {key:'detailed_rate',label:'详聊转化率',color:'#f27979',dashed:true,axis:'rate'}];
  statsLegend.innerHTML=SERIES.map(s=>`<span class="legend-item"><span class="legend-dot${s.dashed?' dashed':''}" style="border-color:${s.color}"></span>${s.label}${s.axis==='rate'?'（右侧 %）':''}</span>`).join('');
  const statsPoints=()=>(statsCache&&statsCache[statsView])||[];
  function renderStatsChart(){
   const data=statsPoints(),W=760,H=300,padL=46,padR=56,padT=16,padB=30;
   const plotW=W-padL-padR,plotH=H-padT-padB;
   const xFor=i=>data.length<=1?padL+plotW/2:padL+plotW*i/(data.length-1);
   const maxCount=Math.max(1,...data.map(d=>Math.max(d.sent,d.replied,d.detailed)));
   const yCount=v=>padT+plotH-Math.min(v,maxCount)/maxCount*plotH;
   const yRate=v=>padT+plotH-Math.min(Math.max(v,0),60)/60*plotH;
   let html='';
   for(let i=0;i<=4;i++){
    const y=padT+plotH-plotH*i/4;
    html+=`<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W-padR}" y2="${y.toFixed(1)}" stroke="rgba(255,255,255,.10)"/>`;
    html+=`<text x="${padL-6}" y="${(y+4).toFixed(1)}" text-anchor="end" font-size="10" fill="#9aa089">${Math.round(maxCount*i/4)}</text>`;
    html+=`<text x="${W-padR+6}" y="${(y+4).toFixed(1)}" font-size="10" fill="#9aa089">${Math.round(60*i/4)}%</text>`;
   }
   data.forEach((d,i)=>{
    const label=statsView==='daily'?`${Number(d.day.slice(5,7))}/${Number(d.day.slice(8,10))}`:(d.label||d.day.slice(5));
    html+=`<text x="${xFor(i).toFixed(1)}" y="${H-8}" text-anchor="middle" font-size="10" fill="#9aa089">${label}</text>`;
   });
   for(const s of SERIES){
    const yFn=s.axis==='rate'?yRate:yCount;
    const path=data.map((d,i)=>`${i?'L':'M'}${xFor(i).toFixed(1)},${yFn(d[s.key]).toFixed(1)}`).join('');
    html+=`<path d="${path}" fill="none" stroke="${s.color}" stroke-width="2"${s.dashed?' stroke-dasharray="5 4"':''} stroke-linejoin="round"/>`;
    data.forEach((d,i)=>{
     html+=`<circle cx="${xFor(i).toFixed(1)}" cy="${yFn(d[s.key]).toFixed(1)}" r="3" fill="${s.color}" data-stats-index="${i}"/>`;
    });
   }
   html+=`<line id="stats-guide" x1="0" y1="${padT}" x2="0" y2="${H-padB}" stroke="rgba(255,255,255,.28)" visibility="hidden"/>`;
   statsChart.innerHTML=html;
   statsChart.onmousemove=event=>{
    const dataNow=statsPoints();if(!dataNow.length)return;
    const rect=statsChart.getBoundingClientRect();
    const sx=(event.clientX-rect.left)/rect.width*W;
    let index=0,best=Infinity;
    dataNow.forEach((d,i)=>{const dist=Math.abs(xFor(i)-sx);if(dist<best){best=dist;index=i;}});
    const d=dataNow[index],x=xFor(index);
    const guide=statsChart.querySelector('#stats-guide');
    if(guide){guide.setAttribute('x1',x.toFixed(1));guide.setAttribute('x2',x.toFixed(1));guide.setAttribute('visibility','visible');}
    const dayLabel=statsView==='daily'?d.day:(d.label||d.day);
    const rate=value=>value===0?'0.0%':(value*100).toFixed(1)+'%';
    statsTooltip.innerHTML=`<div class="tooltip-day">${dayLabel}</div>`+
     `发送 ${d.sent} · 回复 ${d.replied} · 详聊 ${d.detailed}<br>`+
     `回复率 ${rate(d.reply_rate)} · 详聊转化率 ${rate(d.detailed_rate)}`;
    statsTooltip.hidden=false;
    const wrap=statsTooltip.parentElement.getBoundingClientRect();
    const left=Math.min(Math.max(0,x/W*rect.width-75),wrap.width-160);
    statsTooltip.style.left=left+'px';
    statsTooltip.style.top=Math.max(0,((padT)/H)*rect.height+4)+'px';
   };
   statsChart.onmouseleave=()=>{statsTooltip.hidden=true;const guide=statsChart.querySelector('#stats-guide');if(guide)guide.setAttribute('visibility','hidden');};
  }
  async function loadStats(){
   if(statsLoading)return;statsLoading=true;
   statsRefresh.disabled=true;statsRefresh.textContent='统计中…';
   try{
    statsCache=await deviceRequest('/api/daily-stats',{},20000);
    document.getElementById('daily-sent').textContent=String(statsCache.sent_today??'—');
    document.getElementById('daily-replied').textContent=String(statsCache.replied_today??'—');
    document.getElementById('daily-detailed').textContent=String(statsCache.detailed_today??'—');
    renderStatsChart();
   }catch(error){notice('今日统计读取失败：'+error.message);}
   finally{statsLoading=false;statsRefresh.disabled=false;statsRefresh.textContent='刷新统计';}
  }
  const rememberOpen=()=>{try{sessionStorage.setItem('stats-dialog-open',statsDialog.open?'1':'0');}catch(error){}};
  statsOpen.addEventListener('click',()=>{if(!statsDialog.open)statsDialog.showModal();rememberOpen();void loadStats();});
  statsClose.addEventListener('click',()=>statsDialog.close());
  statsDialog.addEventListener('close',rememberOpen);
  statsRefresh.addEventListener('click',()=>void loadStats());
  if(sessionStorage.getItem('stats-dialog-open')==='1'){
   setTimeout(()=>{if(!statsDialog.open){statsDialog.showModal();rememberOpen();void loadStats();}},80);
  }
  for(const tab of document.querySelectorAll('.daily-stats-tab')){
   tab.addEventListener('click',()=>{
    statsView=tab.dataset.statsView;
    for(const other of document.querySelectorAll('.daily-stats-tab'))other.setAttribute('aria-selected',String(other===tab));
    renderStatsChart();
   });
  }
 }
})();









