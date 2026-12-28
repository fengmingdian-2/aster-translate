import {isDeepStrictEqual} from 'node:util';
import {tools,toolNames,identity,execute,pageCount} from './tools.mjs';
import {coverage} from './coverage.mjs';
import {choose,workSurface} from './evidence.mjs';
import {parseJSON,forward,attachResults,failure} from './proxy.mjs';
import {sha} from './browser.mjs';
import {summaryKind,progress,checkpoint,restoreTask} from './compact.mjs';

// A sent receipt means the exact user message was written to the local relay,
// not that the provider billed, understood, or accepted the instruction.
function guidanceChannel(log,state){
 const entries=new Map(),replied=new Set();
 let probe;
 function setProbe(fn){probe=fn}
 function confirm(e){if(!e.queued){e.queued=true;log('guidance_queued',{id:e.id,kind:e.kind,turn:e.queuedAt})}}
 function prepare(id,message,kind='message'){const e={id,message,kind,queuedAt:state.turn};entries.set(id,e);return e}
 function drop(e){if(!e.queued)entries.delete(e.id)}
 function match(messages){
  const users=new Set(messages.filter(m=>m.role==='user'&&typeof m.content==='string').map(m=>m.content));
  return [...entries.values()].filter(e=>!e.sent&&users.has(e.message));
 }
 function sent(batch,turn){for(const e of batch){if(e.sent)continue;confirm(e);e.sent=turn;log('guidance_sent',{id:e.id,kind:e.kind,turn})}}
 async function restore(messages){
  if(!probe)return [];
  const present=new Set(match(messages));
  const missing=[...entries.values()].filter(e=>e.queued&&!e.sent&&!present.has(e));
  if(!missing.length)return [];
  const consumed=await probe(missing.map(e=>e.message)),restored=[];
  for(const [i,e] of missing.entries())if(consumed[i]){messages.push({role:'user',content:e.message});restored.push(e.id)}
  return restored;
 }
 function finish(){for(const e of entries.values())if(e.queued&&!e.sent)log('guidance_unsent',{id:e.id,kind:e.kind})}
 function afterCompact(){return [...entries.values()].filter(e=>e.sent).map(e=>e.message).join('\n\n')}
 const marker=/【回复\s*#([1-9]\d*)】([\s\S]*?)【\/回复】/gu;
 function publish(publicText){
  for(const [,number,raw] of publicText.matchAll(marker)){
   const id=Number(number),entry=entries.get(id),text=raw.trim();
   if(!entry?.sent||entry.sent>state.turn||!text||/<\/?(?:think(?:ing)?|reasoning|analysis)\b|data:image\/|\bsk-[\w-]{12,}|Bearer\s+/i.test(text))continue;
   const fingerprint=JSON.stringify([state.turn,id,text]);if(replied.has(fingerprint))continue;
   replied.add(fingerprint);log('translator_reply',{id,text});
  }
 }
 function finalText(text){return text.replace(marker,(all,n)=>entries.get(Number(n))?.sent?'':all).trim()}
 return {prepare,confirm,drop,match,sent,afterCompact,publish,finalText,setProbe,restore,finish};
}

export function createService({live,secret,model,ticket,port,emit,bodyText,signal,vision,stopping,task,resume,offlineTool,inMemoryPost}){
  const {job}=identity(live);
 if(live&&(offlineTool||inMemoryPost))throw failure('no_simulated_tools_in_live');
 const runTool=offlineTool||execute,tracker=progress(resume);
  let compactCount=0,invokedSystem=null,initialTask=null,lastCheckpoint=null;
  const views=coverage(job,pageCount??0),surface=workSurface();
 const state={turn:0,selected:null,draft:null,viewed:null,fatal:null,busy:false,ready:false};
 let pending=[],completed=[];
 function gate(){if(state.fatal||signal.aborted||stopping())throw failure('stopped')}
  function log(event,data){emit(event,{turn:state.turn,...data})}
  const guidance=guidanceChannel(log,state);
 async function invoke(msg){
  const {name,arguments:args}=msg.params;
  const index=pending.findIndex(c=>c.name===name&&isDeepStrictEqual(c.args,args));
  const fallback=pending.findIndex(c=>c.name===name&&c.malformed);
  if(index<0&&fallback<0)throw failure('unmatched_mcp_call');
  const [call]=pending.splice(index<0?fallback:index,1);
  const id={name,tool_call_id:call.tool_call_id,rpcId:msg.id};
  log('tool_call',{...id,args,rawArguments:call.rawArguments,...(name==='paper_save'?{before:surface.before(args)}:{})});
  let item;
  if(call.malformed)item={receipt:{ok:false,error:'invalid_tool_arguments_json',job_id:job}};
  else{
   try{item=await runTool({name,args,live,signal})}
   catch(e){
    gate();const code=e.code==='ERR_ASSERTION'?'artifact_validation_failed':'bridge_execution_error';
    log('error',{...id,stage:'tool',code,recoverable:true});item={receipt:{ok:false,error:code,job_id:job}};
   }
  }
  const {revision=null,kind=null,exit=null,pixels,document,page=null,region_id=null}=item;
  const receipt=surface.observe(name,args,item.receipt,call.tool_call_id);
  const text=JSON.stringify(receipt);
  state.selected=choose(state.selected,{name,...item,receipt},call.tool_call_id);
  if(receipt.ok&&name==='paper_render')state.draft={revision,receipt,sourceId:call.tool_call_id};
  if(receipt.ok&&name==='paper_view')state.viewed={revision,receipt};
  completed.push({...id,text,receipt,pixels,revision,kind,page,region_id});
  tracker.record(completed.at(-1));
  log('tool_result',{...id,ok:receipt.ok,job_id:job,revision,kind,page,region_id,exit,receipt,receiptHash:sha(text),imageHash:pixels?sha(pixels):null,selected:state.selected?.revision??null});
  return {content:[{type:'text',text}]};
 }
 async function mcp(msg,res){
  const {method,id}=msg;let result;
  if(msg.jsonrpc!=='2.0')throw failure('mcp_protocol');
  switch(method){
   case 'initialize':result={protocolVersion:msg.params.protocolVersion,capabilities:{tools:{}},serverInfo:{name:'Paper-local',version:'1'}};break;
   case 'notifications/initialized':res.writeHead(202);res.end();return;
   case 'tools/list':result={tools};state.ready=true;break;
   case 'tools/call':result=await invoke(msg);break;
   default:throw failure('mcp_method');
  }
  res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({jsonrpc:'2.0',id,result}));
 }
 async function completion(b,res){
  if(state.busy)throw failure('duplicate_model_transport');
  const kind=summaryKind(b,model);
  if(kind&&invokedSystem&&task){
   const extra=guidance.afterCompact();
   const {text,details}=checkpoint({task:extra?task+'\n\n已发送的用户传话（按时间顺序，非新增消息）：\n'+extra:task,job,progress:tracker.state,completed,pending});
   lastCheckpoint=text;
   log('compact_local',{localSeq:++compactCount,kind,templateMatch:true,forwarded:false,http:200,taskHash:sha(task),summaryHash:sha(text),
    pendingReceipts:completed.length,pendingImages:completed.filter(c=>c.pixels).length,details});
   res.writeHead(200,{'Content-Type':'application/json'});
   res.end(JSON.stringify({choices:[{message:{role:'assistant',content:text},finish_reason:'stop'}]}));return;
  }
  if(b.model!==model||b.stream!==true||b.stream_options?.include_usage!==true||!Array.isArray(b.messages))throw failure('invalid_request_envelope');
  const sys=b.messages[0],nativeSkill=sys?.role==='system'&&typeof sys.content==='string'&&sys.content.includes(bodyText);
  const explicit=b.messages.some(m=>m.role==='user'&&typeof m.content==='string'&&m.content.includes('The "paper-layout-zh" skill has been invoked for this request'));
  if(!state.turn){if(!nativeSkill||!explicit)throw failure('missing_initial_skill');invokedSystem=sys.content.split('\n\n[CURRENT TIME]')[0]}
  if(!nativeSkill&&compactCount&&invokedSystem&&sys?.role==='system'&&typeof sys.content==='string'){
   const i=sys.content.indexOf('\n\n[CURRENT TIME]');sys.content=invokedSystem+(i===-1?'':sys.content.slice(i));
  }
  if(!b.messages.some(m=>m.role==='system'&&m.content?.includes('paper-layout-zh'))||!Array.isArray(b.tools)||b.tools.some(t=>!toolNames.includes(t.function?.name)))throw failure('unexpected_request_scope');
  if(JSON.stringify(b).includes('data:image/')||JSON.stringify(b).includes(secret))throw failure('unapproved_attachment');
  if(!state.turn && b.messages[1]?.role==='user' && typeof b.messages[1].content==='string'){
   initialTask={role:'user',content:b.messages[1].content};
  }
  const taskRestored=restoreTask(b.messages,initialTask,task,lastCheckpoint);
  state.busy=true;state.turn++;
  const context=attachResults(b,completed,vision);
  context.work=surface.project(b,completed,state.selected);completed=[];
  const restored=await guidance.restore(b.messages);
  const batch=guidance.match(b.messages),turn=state.turn;
  context.guidanceIds=batch.map(e=>e.id);context.hurryIds=batch.filter(e=>e.kind==='hurry').map(e=>e.id);
  if(restored.length)context.guidanceRestored=restored;
  const stage=views.describe(context.images.some(i=>i.kind==='preview')?state.viewed:state.selected||state.draft||state.viewed,tracker.state.lastSave,context.images,{turn,progress:tracker.state,hurry:context.hurryIds});
  if(stage){
    context.coverage=stage.report;
    const last=b.messages.at(-1);
    if(last.role==='user'&&Array.isArray(last.content))last.content.push({type:'text',text:stage.text});
    else b.messages.push({role:'user',content:stage.text});
  }
  context.taskRestored=taskRestored;
  context.compactions=compactCount;context.nativeSkill=!!nativeSkill;context.skillRestored=!nativeSkill&&!!compactCount;
  context.taskPresent=b.messages.some(m=>typeof m.content==='string'&&m.content.includes(task));
  context.toolNames=b.tools.map(t=>t.function.name);context.skillBody=b.messages.some(m=>m.role==='system'&&m.content?.includes(bodyText));
  context.roles=b.messages.map(m=>m.role);context.explicit=b.messages.some(m=>m.role==='user'&&typeof m.content==='string'&&m.content.includes('skill has been invoked for this request'));
  gate();const response=await forward({b,port,ticket,signal,res,emit:log,context,inMemoryPost,onWritten:()=>guidance.sent(batch,turn)});
  guidance.publish(response.publicText);
  views.delivered(context.images,turn,tracker.state.lastSave);
  pending=response.pending.map(c=>{try{return {...c,args:JSON.parse(c.rawArguments||'{}')}}catch{return {...c,malformed:true}}});
  state.finish=response.finish;state.hadTools=pending.length>0;
  await response.release();state.busy=false;
 }
 async function handlePost(req,res){
  if(req.headers.authorization!=='Bearer '+secret){res.writeHead(403);res.end('{}');return}
  try{
   gate();const data=await parseJSON(req);gate();
   if(req.url==='/mcp')await mcp(data,res);else await completion(data,res);
  }catch(e){
   const code=signal.aborted||stopping()?'stopped':e.safeCode||'transport_failed';
   if(!state.fatal){state.fatal=code;log('error',{stage:req.url==='/mcp'?'mcp':'upstream',code,recoverable:false})}
   if(!res.headersSent){res.writeHead(403,{'Content-Type':'application/json'});res.end(JSON.stringify({error:{message:code}}))}
   else if(!res.writableEnded)res.end();
  }
 }
 async function forDelivery(version,via){
  gate();if(state.selected?.revision===version)return state.selected;
  const item=await runTool({name:'paper_select',args:{job_id:job,version},live,signal});
  log('delivery_lookup',{via,version,ok:item.receipt.ok,pdf_sha256:item.receipt.pdf_sha256});
  return choose(null,{name:'paper_select',...item},via);
 }
 return {state,handlePost,forDelivery,guidance};
}
