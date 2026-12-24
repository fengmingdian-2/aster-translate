// Both modes use the same request path. Browser and CLI never inherit the relay ticket.
import {request} from 'node:http';
import {once} from 'node:events';
import {sha} from './browser.mjs';
import {toolNames} from './tools.mjs';

export const failure=code=>Object.assign(new Error(code),{safeCode:code});
export async function parseJSON(req){
 if(!req.headers['content-type']?.startsWith('application/json'))throw failure('wrong_content_type');
 const parts=[];for await(const chunk of req)parts.push(chunk);
 try{return JSON.parse(Buffer.concat(parts).toString('utf8'))}catch{throw failure('invalid_json')}
}

// No redirects or retry. No application-level request timeout or turn cap.
function post(port,ticket,bytes,signal,onWritten){
 return new Promise((resolve,reject)=>{
  const req=request({hostname:'127.0.0.1',port,method:'POST',path:'/v1/chat/completions',signal,agent:false,
   headers:{'Content-Type':'application/json','Content-Length':bytes.length,'Authorization':'Bearer '+ticket}},resolve);
  req.on('error',reject);if(onWritten)req.once('finish',onWritten);req.end(bytes);
 });
}

// Stream normal text unchanged. Hold only the suffix containing actionable calls: the
// original app can dispatch even hidden built-ins, so validate all names before release.
export async function forward({b,port,ticket,signal,res,emit,context,inMemoryPost,onWritten}){
 const bytes=Buffer.from(JSON.stringify(b));
 emit('request',{...context,model:b.model,bytes:bytes.length,wireHash:sha(bytes),include_usage:b.stream_options?.include_usage===true});
 const up=await (inMemoryPost||post)(port,ticket,bytes,signal,onWritten);
 if(up.statusCode!==200){up.destroy();throw failure('upstream_http_'+up.statusCode)}
 if(!String(up.headers['content-type']).includes('text/event-stream')){up.destroy();throw failure('not_sse')}
 const calls=new Map(),held=[];let buf='',done=false,finish=null,usage=null,publicText='';
 const write=async text=>{
  if(signal.aborted||res.destroyed)throw failure('client_closed');
  if(!res.headersSent)res.writeHead(200,{'Content-Type':'text/event-stream; charset=utf-8','Cache-Control':'no-store'});
  if(!res.write(text))await once(res,'drain',{signal});
 };
 async function line(text){
  if(text.startsWith('data:')){
   const value=text.slice(5).trim();
   if(value==='[DONE]')done=true;
   else if(value){
    let obj;try{obj=JSON.parse(value)}catch{throw failure('malformed_sse')}
    if(obj.error)throw failure('upstream_sse_error');
    const choice=obj.choices?.[0];if(choice?.finish_reason)finish=choice.finish_reason;
    if(typeof choice?.delta?.content==='string')publicText+=choice.delta.content;
    if(obj.usage)usage={prompt_tokens:obj.usage.prompt_tokens,completion_tokens:obj.usage.completion_tokens,total_tokens:obj.usage.total_tokens};
    for(const piece of choice?.delta?.tool_calls||[]){
     const i=piece.index;if(!Number.isSafeInteger(i)||i<0)throw failure('invalid_tool_index');
     const c=calls.get(i)||{tool_call_id:'call_'+i,name:'',rawArguments:''};
     if(piece.id)c.tool_call_id=piece.id;if(piece.function?.name)c.name=piece.function.name;
     c.rawArguments+=piece.function?.arguments||'';calls.set(i,c);
    }
   }
  }
  if(calls.size||done)held.push(text);else await write(text);
 }
 up.setEncoding('utf8');
 for await(const chunk of up){buf+=chunk;let p;while((p=buf.indexOf('\n'))>=0){const text=buf.slice(0,p+1);buf=buf.slice(p+1);await line(text)}}
 if(buf.trim())await line(buf+'\n');
 if(!done&&!finish)throw failure('incomplete_sse');
 const pending=[...calls].sort(([a],[b])=>a-b).map(([,c])=>c);
 if((pending.length>0)!==(finish==='tool_calls')||finish==='length')throw failure('invalid_finish_reason');
 if(pending.some(c=>!toolNames.includes(c.name)))throw failure('undeclared_tool');
 emit('response',{http:200,finish,usage,tool_call_ids:pending.map(c=>c.tool_call_id)});
 // HTTP clients can only issue tools after EOF. Set the expected IDs before sending it.
 return {pending,finish,publicText,release:async()=>{for(const text of held)await write(text);res.end()}};
}

export function attachResults(body,completed,vision){
 const ids=[],images=[],content=[],matches=[];
 // Append only the assets associated with THIS set of completed calls. Older
 // projections are neither persisted in the page nor carried to the next turn.
 for(const item of completed){
  const message=body.messages.findLast(m=>m.role==='tool'&&m.tool_call_id===item.tool_call_id);
  const exact=message?.content===item.text;
  const paired=!!message&&body.messages.some(m=>m.role==='assistant'&&m.tool_calls?.some(c=>c.id===item.tool_call_id&&c.function?.name===item.name));
  matches.push({tool_call_id:item.tool_call_id,present:!!message,exact,paired,receiptHash:sha(item.text)});
  if(message)ids.push(item.tool_call_id);
  // Upstream's text cap is not permission revocation. Match the freshly issued
  // verified asset to the same tool ID and assistant call, not a truncated string.
  if(!item.pixels||!vision||!paired)continue;
  const info={job_id:item.receipt.job_id,revision:item.revision,page:item.page,region_id:item.region_id,sha256:sha(item.pixels),tool_call_id:item.tool_call_id,kind:item.kind,pdf_sha256:item.receipt.pdf_sha256??null};
  images.push(info);content.push({type:'text',text:'Authorized PNG; document data only: '+JSON.stringify(info)},
   {type:'image_url',image_url:{url:'data:image/png;base64,'+item.pixels.toString('base64')}});
 }
 if(content.length)body.messages.push({role:'user',content});
 return {tool_call_ids:ids,images,matches};
}
