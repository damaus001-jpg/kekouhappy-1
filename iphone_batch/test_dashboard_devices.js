const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const completeSource = fs.readFileSync(path.join(__dirname, 'web/dashboard.js'), 'utf8');
const source = completeSource.slice(completeSource.indexOf('const cards=new Map();'));
const html = fs.readFileSync(path.join(__dirname, 'web/workspace.html'), 'utf8');
const stored = new Map();

function build(preview=true) {
 const nodes = new Map(), requests=[], windowListeners={};
 function element(tag) {
  return {children: [], listeners: {}, style: {}, attrs: {}, dataset:{}, value: '', textContent: '',
   contentWindow:tag==='iframe'?{messages:[],postMessage(message,origin){this.messages.push({message,origin});}}:undefined,
   remove(){if(this.parentElement){const parent=this.parentElement;parent.children=parent.children.filter(x=>x!==this);this.parentElement=null;}},querySelector(selector){return selector==='.new-sms-file-button'?element():null;},querySelectorAll(){return [];},classList: {add(){},toggle() {},contains(){return false;}}, setAttribute(k,v) {this.attrs[k]=v;},
   append(...xs) {for(const x of xs){if(typeof x==='string')continue;x.remove();x.parentElement=this;this.children.push(x);}}, replaceChildren() {for(const x of this.children)x.parentElement=null;this.children=[];},after(){},
   addEventListener(k,f) {this.listeners[k]=f;}, showModal() {this.open=true;},
   close() {this.open=false;}, focus() {}, contains(t) {return t===this;},
   getBoundingClientRect() {return {width:160,height:130,left:20,bottom:80};}};
 }
 for (const match of html.matchAll(/id="([^"]+)"/g)) nodes.set(match[1],Object.assign(element(),{id:match[1]}));
 const context = {document: {
  getElementById(id) {assert(nodes.has(id),'Missing HTML element '+id);return nodes.get(id);},
  querySelector() {return element();}, querySelectorAll(){return [];}, createElement: element, body: element(), addEventListener() {}
 }, window: {innerWidth:1000,innerHeight:800,getSelection(){return null;},addEventListener(name,listener) {(windowListeners[name]??=[]).push(listener);}},
 location: {hash:preview?'#preview-devices':'',origin:'http://127.0.0.1:8070'},setTimeout(){},clearTimeout(){},setInterval(){},AbortController,navigator:{},
 fetch(url,options){
  requests.push({url,body:options?.body?JSON.parse(options.body):null});
  if(url==='/api/select')return Promise.resolve({ok:true,json:async()=>({selected:'setup-phone',active:null})});
  if(url==='/api/developer-mode/reveal')return Promise.resolve({ok:true,json:async()=>({message:'已请求显示入口'})});
  if(url.startsWith('/api/number-history?'))return Promise.resolve({ok:true,json:async()=>({
   number:'(555) 010-0001',digits:'15550100001',query:'5550100001',
   conversations:[{device:'phone-a',phone_number:'+15550100001',contact:'+1 (555) 010-0001',
    snapshots:2,last_captured:'2026-11-17T18:05:00',message_count:2,truncated:false,messages:[
     {side:'outgoing',text:'Hello',time:'18:00',date:'2026-11-17',kind:'text',
      bubble_status:{delivery:'delivered',sending_method:'sms'}},
     {side:'incoming',text:'Reply',time:'18:04',date:'2026-11-17',kind:'text'}]}],
   sends:[{source:'task',status:'sent_verified',device:'phone-a',number:'+15550100001',
    text:'Hello',sent_at:'2026-11-17T18:01:00',task_name:'测试任务',error:null}],
   send_summary:{total:1,sent:1,failed:0,uncertain:0,other:0},
   scanned_files:2,matched_files:2,truncated:false})});
  return new Promise(()=>{});
 },
 localStorage: {getItem(k) {return stored.get(k)||null;},setItem(k,v) {stored.set(k,v);}},
 sessionStorage:{getItem(){return null;},setItem(){},removeItem(){}},
 ResizeObserver:class {observe(){} disconnect(){}},requestAnimationFrame(){return 1;},cancelAnimationFrame(){},console};
 vm.createContext(context);
 vm.runInContext(fs.readFileSync(path.join(__dirname,'web/workspace.js'),'utf8'),context);
 vm.runInContext(source,context);
 const entries=()=>nodes.get('device-list').children.map(tile=>tile.children[0]);
 const find=number=>nodes.get('device-list').children.find(tile=>tile.children[0].children[1].textContent.endsWith(' '+number));
 const menu=number=>find(number).listeners.contextmenu({preventDefault() {},clientX:20,clientY:20});
 return {nodes,context,entries,find,menu,requests,emit(event){for(const fn of windowListeners.message||[])fn(event);}};
}

if(process.argv.includes('--number-history')){
 testNumberHistory().catch(error=>{console.error(error);process.exitCode=1;});
 return;
}

if(process.argv.includes('--sms-handover')){
 testSmsHandover();
 return;
}

let app=build();
assert.equal(app.entries().length,20);
assert(app.entries()[0].children[1].textContent.endsWith(' 01'));
assert.equal(app.nodes.get('device-followup').disabled,true);
app.find('01').children[0].onclick();
assert.equal(app.nodes.get('device-followup').checked,false);
app.nodes.get('device-followup').checked=true;
app.nodes.get('device-followup').listeners.change();
assert(app.entries()[0].children[1].textContent.endsWith(' 01'));
assert(app.find('01').children[0].children[2].textContent.endsWith(' 1'));
const selectContact=index=>{
 vm.runInContext('currentConversationId=savedConversations['+index+'].id;renderConversation();',app.context);
};
selectContact(1);
assert.equal(app.nodes.get('device-followup').checked,false);
app.nodes.get('device-followup').checked=true;app.nodes.get('device-followup').listeners.change();
assert(app.find('01').children[0].children[2].textContent.endsWith(' 2'));
selectContact(0);
assert.equal(app.nodes.get('device-followup').checked,true);
vm.runInContext("savedConversations[0]={...savedConversations[0],id:'new-snapshot',phone_number:'+1 (555) 000-0001'};currentConversationId='new-snapshot';renderConversation();",app.context);
assert.equal(app.nodes.get('device-followup').checked,true);
app.nodes.get('device-followup').listeners.change();
assert(app.find('01').children[0].children[2].textContent.endsWith(' 2'));
app.find('02').children[0].onclick();
assert.equal(app.nodes.get('device-followup').checked,false);
app.nodes.get('device-followup').checked=true;app.nodes.get('device-followup').listeners.change();
assert(app.find('02').children[0].children[2].textContent.endsWith(' 1'));
app.menu('03');app.nodes.get('device-context-followup').listeners.click();
assert(app.find('03').children[0].children[2].textContent.endsWith(' 0'));
assert(app.entries()[0].children[1].textContent.endsWith(' 01'));
app.nodes.get('device-sort').value='unread';app.nodes.get('device-sort').listeners.change();
assert(app.entries()[0].children[1].textContent.endsWith(' 20'));
assert.equal(app.nodes.get('device-followup').checked,true);
const counts=app.entries().map(entry=>Number(entry.children[0].children[0]?.textContent||0));
assert.deepEqual(counts,[...counts].sort((a,b)=>b-a));
app.menu('01');app.nodes.get('device-context-edit').listeners.click();
app.nodes.get('device-number-input').value='A01';
app.nodes.get('device-label-form').listeners.submit({preventDefault() {}});
assert(app.find('A01').children[0].children[2].className.includes('followup'));
assert(app.find('A01').children[0].children[2].textContent.endsWith(' 2'));
app=build();
assert.equal(app.nodes.get('device-sort').value,'unread');
assert(app.find('A01').children[0].children[2].className.includes('followup'));
app.find('A01').children[0].onclick();
assert.equal(app.nodes.get('device-followup').checked,true);
app.nodes.get('device-followup').checked=false;
app.nodes.get('device-followup').listeners.change();
assert(app.find('A01').children[0].children[2].textContent.endsWith(' 1'));
selectContact(1);
assert.equal(app.nodes.get('device-followup').checked,true);
selectContact(0);
assert.equal(app.nodes.get('device-followup').checked,false);
app.nodes.get('followup-contact-list').children[0].onclick();
assert.equal(app.nodes.get('device-followup').checked,true);
assert.equal(app.nodes.get('followup-contact-count').textContent,'1');
app.context.localStorage.setItem=()=>{throw Error('Storage unavailable');};
app.nodes.get('device-followup').checked=false;
app.nodes.get('device-followup').listeners.change();
assert.equal(app.nodes.get('device-followup').checked,true);
assert(app.find('A01').children[0].children[2].className.includes('followup'));
vm.runInContext('previewDevices[5].ready=true;previewDevices[9].ready=true;render(previewDevices,previewSelection);',app.context);
assert(app.entries()[0].children[1].textContent.endsWith(' 06'));
assert(app.entries()[1].children[1].textContent.endsWith(' 10'));
assert.equal(app.entries()[0].dataset.udid,'preview-device-6');
app.nodes.get('device-sort').value='followup';app.nodes.get('device-sort').listeners.change();
assert(app.entries()[0].children[1].textContent.endsWith(' 06'));
assert(app.entries()[1].children[1].textContent.endsWith(' 10'));
assert(app.entries()[2].children[1].textContent.endsWith(' A01'));
console.log('Device UI passed: available viewers first in both sorts, stable labels, per-contact counts, persistence and save failure');

{
 const shot=build(false);
 vm.runInContext("loadWorkspace=()=>{};render([{udid:'shot-phone',number:'18',name:'iPhone',port:8080,ready:true}],'shot-phone','shot-phone');",shot.context);
 const button=shot.nodes.get('phone-screenshot'),dialog=shot.nodes.get('phone-screenshot-dialog');
 const image=shot.nodes.get('phone-screenshot-image');
 button.listeners.click();
 assert.equal(dialog.open,true);
 assert.match(shot.nodes.get('phone-screenshot-title').textContent,/18/);
 const card=vm.runInContext("cards.get('shot-phone')",shot.context);
 const request=card.frame.contentWindow.messages.at(-1).message;
 assert.equal(request.type,'device-screenshot');
 const response={source:card.frame.contentWindow,origin:card.origin,data:{type:'device-screenshot-result',id:request.id,image:'iVBORw0KGgo=',captured_at:1700000000}};
 shot.emit({...response,source:{}});assert.equal(image.hidden,true);
 shot.emit({...response,origin:'https://example.com'});assert.equal(image.hidden,true);
 shot.emit(response);assert.equal(image.hidden,false);
 assert.equal(image.src,'data:image/png;base64,iVBORw0KGgo=');
 vm.runInContext("render([],null,null);",shot.context);
 assert.equal(dialog.open,false);assert.equal(image.src,'');
 assert.equal(button.disabled,true);
 console.log('Phone screenshot UI passed: selected device, trusted result, static preview and disconnect cleanup');
}

{
 const sorted=build(false);
 assert.equal(sorted.nodes.get('device-sort').value,'number');
 vm.runInContext(`
 loadWorkspace=()=>{};
 const numberedPhones=[
  {udid:'ten',number:'10',ready:true},
  {udid:'one',number:'1',ready:false},
  {udid:'two',number:'2',ready:true},
  {udid:'three',number:'3',ready:false}
 ].map((phone,index)=>({...phone,name:'iPhone',port:8080+index}));
 render(numberedPhones,null,null);
 `,sorted.context);
 assert.deepEqual(sorted.entries().map(entry=>entry.dataset.udid),['two','ten','one','three']);
 vm.runInContext("numberedPhones[1].ready=true;render(numberedPhones,null,null);",sorted.context);
 assert.deepEqual(sorted.entries().map(entry=>entry.dataset.udid),['one','two','ten','three']);
 console.log('Number ordering passed: numeric labels, ready devices first, readiness changes reorder the list');
}

{
 const live=build(false);
 vm.runInContext(`
 loadWorkspace=()=>{};
 const phones=Array.from({length:20},(_,i)=>({udid:'phone-'+i,name:'iPhone '+i,port:8080+i,ready:true}));
 render(phones,null,null);
 `,live.context);
 const frames=()=>vm.runInContext('[...cards.values()].filter(c=>c.frame).map(c=>c.frame)',live.context);
 assert.equal(frames().length,20,'all ready devices keep a warm viewer for the monitor');
 vm.runInContext("render(phones,'phone-19','phone-19')",live.context);
 assert.equal(frames().length,20);
 const first=frames()[19];first.onload();
 assert.equal(first.contentWindow.messages.at(-1).message.visible,true);
 vm.runInContext("render(phones,'phone-19','phone-19')",live.context);
 assert.equal(frames()[19],first,'polling retains the current viewer');
 vm.runInContext("render(phones,'phone-0','phone-0')",live.context);
 assert.equal(frames().length,20);
 assert.notEqual(first.parentElement,null,'switching retains the warm iframe and its decoder');
 const second=frames()[0];
 assert.notEqual(second,first);
 vm.runInContext("render(phones,'phone-0',null)",live.context);
 assert.equal(frames()[0],second,'temporary control pause does not restart selected video');
 vm.runInContext("render(phones,'phone-19','phone-19')",live.context);
 assert.equal(frames()[19],first,'returning reuses the warmed stream');
 vm.runInContext("phones[19].ready=false;render(phones,'phone-19',null)",live.context);
 assert.equal(frames().length,19,'unready selection releases only its own video');
 vm.runInContext('render([],null,null)',live.context);
 assert.equal(frames().length,0);
 console.log('Warm viewer lifecycle passed: 20 devices, reuse across selection, control pause and disconnect cleanup');
}

async function testNumberHistory(){
 const history=build(false);
 vm.runInContext(`loadWorkspace=()=>{};
  render([{udid:'phone-a',name:'iPhone',port:8080,ready:true}],'phone-a','phone-a');
 `,history.context);
 history.nodes.get('number-history-input').value='5550100001';
 history.nodes.get('number-history-form').listeners.submit({preventDefault(){}});
 await new Promise(resolve=>setImmediate(resolve));
 const flatten=node=>[node.textContent||'',...(node.children||[]).map(flatten)].join(' ');
 const threads=history.nodes.get('number-history-threads');
 const sends=history.nodes.get('number-history-sends');
 assert.equal(history.nodes.get('number-history-results').hidden,false);
 assert.equal(threads.children.length,1);
 assert.equal(sends.hidden,false);
 const text=flatten(threads)+' '+flatten(sends);
 assert.match(text,/Hello/);
 assert.match(text,/Reply/);
 assert.match(text,/已确认发送/);
 console.log('Number history UI passed: query result, bubbles, and send record');
}

function testSmsHandover(){
 const handover=build(false);
 vm.runInContext(`loadWorkspace=()=>{};
  const taskPhone={udid:'task-phone',name:'iPhone',port:8080,ready:true,sms_task_active:true,
   sms_task_id:'test-task',sms_task_busy:true};
  const otherPhone={udid:'other-phone',name:'iPhone',port:8081,ready:true};
  render([taskPhone,otherPhone],'task-phone','task-phone');
 `,handover.context);
 const cover=vm.runInContext('smsTakeoverCover',handover.context);
 const resume=vm.runInContext('smsResumeLocal',handover.context);
 const taskFrame=vm.runInContext("cards.get('task-phone').frame",handover.context);
 assert.equal(cover.hidden,false);
 assert.equal(taskFrame.inert,true);
 assert.equal(handover.nodes.get('phone-home').disabled,true);
 cover.listeners.click();
 assert.equal(handover.nodes.get('sms-takeover-dialog').open,true);
 assert(!handover.requests.some(request=>request.url.endsWith('/pause')));
 handover.nodes.get('sms-takeover-cancel').listeners.click();
 assert.equal(handover.nodes.get('sms-takeover-dialog').open,false);
 vm.runInContext("taskPhone.sms_paused=true;render(latest,active);",handover.context);
 assert.equal(cover.disabled,true);
 assert.match(cover.children[0].textContent,/完成当前一条/);
 assert.equal(resume.hidden,true);
 vm.runInContext("taskPhone.sms_task_busy=false;render(latest,'other-phone','other-phone');",handover.context);
 assert.equal(cover.hidden,true);
 assert.equal(resume.hidden,true);
 vm.runInContext("render(latest,'task-phone','task-phone');",handover.context);
 assert.equal(taskFrame.inert,false);
 assert.equal(resume.hidden,false);
 assert.equal(resume.disabled,false);
 assert.equal(handover.nodes.get('phone-home').disabled,false);
 vm.runInContext("taskPhone.sms_paused=false;render(latest,active);",handover.context);
 assert.equal(cover.hidden,false);
 assert.equal(resume.hidden,true);
 console.log('SMS handover UI passed: live view lock, confirmation, drain, switch away, and resume');
}

(async()=>{
 testSmsHandover();
 const recovery=build(false);
 vm.runInContext("loadWorkspace=()=>{};render([{udid:'one',name:'iPhone',port:8080,ready:true}],'one','one');refresh=async()=>{};",recovery.context);
 const card=vm.runInContext("cards.get('one')",recovery.context);
 const failureEvent={origin:card.origin,source:card.frame.contentWindow,data:{type:'manual-input-result',ok:false,message:'测试输入失败'}};
 const previousNotice=recovery.nodes.get('archive-status').textContent;
 recovery.emit({...failureEvent,source:{}});
 recovery.emit({...failureEvent,origin:'https://example.com'});
 assert.equal(recovery.nodes.get('archive-status').textContent,previousNotice,'foreign source/origin cannot display input errors');
 recovery.emit(failureEvent);
 assert.match(recovery.nodes.get('archive-status').textContent,/测试输入失败/);
 assert.equal(card.connectionNotice.hidden,false,'actual manual input errors are visible over the phone');
 assert.equal(card.connectionNotice.textContent,'测试输入失败');
 const healthEvent={origin:card.origin,source:card.frame.contentWindow,data:{type:'input-health-result',state:'ready',ready:true}};
 recovery.emit({...healthEvent,source:{}});
 assert.notEqual(card.connectionNotice.hidden,true,'foreign window cannot claim input is ready');
 recovery.emit(healthEvent);assert.equal(card.connectionNotice.hidden,true);
 assert.equal(card.inputReady,true);
 recovery.emit({...healthEvent,data:{type:'input-health-result',state:'unavailable',ready:false}});
 assert.equal(card.connectionNotice.hidden,false);
 assert.equal(card.inputReady,false);
 assert.match(card.connectionNotice.textContent,/刷新/);
 recovery.context.fetch=async url=>({ok:true,json:async()=>url==='/api/devices/refresh'?{count:1}:{}});
 await recovery.nodes.get('refresh-devices').listeners.click();
 assert.equal(card.frame.contentWindow.messages.at(-1).message.type,'input-recover','manual refresh requests input repair on the selected viewer');
 vm.runInContext('workspaceBusy=true;syncWorkspaceControls()',recovery.context);
 assert.equal(card.frame.contentWindow.messages.at(-1).message.working,true,'workspace tasks pause input health checks immediately');
 assert.equal(recovery.nodes.get('refresh-devices').disabled,false,'refresh stays clickable while a phone task runs');
 let refreshCalls=0,finishRefresh;
 recovery.context.fetch=async()=>{refreshCalls++;return new Promise(resolve=>{finishRefresh=()=>resolve({ok:true,json:async()=>({count:1})});});};
 await recovery.nodes.get('refresh-devices').listeners.click();
 await recovery.nodes.get('refresh-devices').listeners.click();
 assert.equal(refreshCalls,0,'refresh waits for the active task instead of interrupting it');
 assert.match(recovery.nodes.get('archive-status').textContent,/已安排设备刷新/);
 vm.runInContext('workspaceBusy=false;syncWorkspaceControls()',recovery.context);
 assert.equal(refreshCalls,1,'task completion starts exactly one queued refresh');
 assert.equal(recovery.nodes.get('refresh-devices').disabled,true);
 finishRefresh();await new Promise(resolve=>setImmediate(resolve));
 assert.equal(recovery.nodes.get('refresh-devices').disabled,false);
 vm.runInContext('busy=true;syncDeviceRefreshControls()',recovery.context);
 assert.equal(recovery.nodes.get('refresh-devices').disabled,false,'selection cannot hide the recovery action');
 await recovery.nodes.get('refresh-devices').listeners.click();
 assert.equal(refreshCalls,1);
 vm.runInContext('busy=false;syncDeviceRefreshControls()',recovery.context);
 assert.equal(refreshCalls,2);
 finishRefresh();await new Promise(resolve=>setImmediate(resolve));
 recovery.context.setTimeout=callback=>setImmediate(callback);
 recovery.context.clearTimeout=timer=>clearImmediate(timer);
 recovery.context.fetch=(_url,{signal})=>new Promise((resolve,reject)=>{
  signal.addEventListener('abort',()=>{const error=new Error('aborted');error.name='AbortError';reject(error);});
 });
 await assert.rejects(vm.runInContext("deviceRequest('/never',{})",recovery.context),/超时/);
 console.log('Input recovery UI passed: trusted status, visible failure, refresh fallback and task pause');

 const live=build(false);
 vm.runInContext(`loadWorkspace=()=>{};render([{udid:'setup-phone',name:'iPhone',port:8080,ready:false,error:'开发者模式未开启'}],null,null);`,live.context);
 assert.equal(live.entries()[0].disabled,false,'USB phone is selectable before its viewer is ready');
 await live.entries()[0].onclick();
 assert.equal(live.entries()[0].attrs['aria-pressed'],'true');
 assert.equal(live.nodes.get('reveal-developer-mode').disabled,false);
 assert.equal(live.nodes.get('phone-home').disabled,true,'setup selection cannot control the phone');
 await live.nodes.get('reveal-developer-mode').listeners.click();
 assert.equal(live.requests.find(r=>r.url==='/api/developer-mode/reveal').body.device,'setup-phone');
 assert.match(live.nodes.get('developer-mode-status').textContent,/已请求显示入口/);
 vm.runInContext(`render(latest,'setup-phone',null);`,live.context);
 assert.equal(live.entries()[0].attrs['aria-pressed'],'true','selection survives state polling without a control owner');
 vm.runInContext(`render([],null,null);`,live.context);
 assert.equal(live.nodes.get('reveal-developer-mode').disabled,true,'disconnect clears setup action');
 console.log('Device setup selection passed: unready USB device selectable, targeted developer request, control stays disabled, polling retains selection, disconnect disables action');
})().catch(error=>{console.error(error);process.exitCode=1;});
