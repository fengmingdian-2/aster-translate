import {createServer} from 'node:http';
import {request,Agent} from 'node:https';
import {createHash,randomUUID} from 'node:crypto';
import {toResponses,readResponses} from './responses.mjs';

export const model=process.env.PIT_MODEL;
if(!process.env.PIT_BASE)throw Error('Missing service base');
const base=new URL(process.env.PIT_BASE);
if(base.protocol!=='https:'||base.username||base.password||base.search||base.hash)throw Error('Invalid service base');
if(!model||!/^[\w.:/+-]{1,180}$/.test(model))throw Error('Invalid model');
const route='/v1/chat/completions'; // localhost only: unmodified browser contract
export const endpoints=Object.freeze({responses:'/v1/responses',chat:route});
export const defaultProtocol='responses';
export function endpoint(protocol=defaultProtocol){
 if(!Object.hasOwn(endpoints,protocol))throw Error('Unknown protocol');
 return base.pathname.replace(/\/+$/,'')+endpoints[protocol].slice(3);
}
const must=(ok,code)=>{if(!ok)throw Object.assign(new Error(code),{code})};
export const sha=b=>createHash('sha256').update(b).digest('hex');
export function parseSSE(s){
 let done=false,content='',finish_reason=null,usage=null;const calls=new Map();
 for(const line of s.split(/\r?\n/)){
  if(!line.startsWith('data:'))continue;
  const body=line.slice(5).trim();if(!body)continue;must(!done,'DATA_AFTER_DONE');if(body==='[DONE]'){done=true;continue}
  const row=JSON.parse(body);must(!row.error,'STREAM_ERROR');
  if(row.usage){
   const u=row.usage,number=x=>Number.isSafeInteger(x)&&x>=0?x:null;
   usage={prompt_tokens:number(u.prompt_tokens),completion_tokens:number(u.completion_tokens),total_tokens:number(u.total_tokens),prompt_tokens_details:{cached_tokens:number(u.prompt_tokens_details?.cached_tokens)}};
  }
  const first=row.choices?.[0];if(!first)continue;
  must(finish_reason===null,'DATA_AFTER_FINISH');finish_reason=first.finish_reason??finish_reason;
  const d=first.delta??{};if(typeof d.content==='string')content+=d.content;
  for(const part of d.tool_calls??[]){
   const i=part.index??0,call=calls.get(i)??{id:'',type:'function',function:{name:'',arguments:''}};
   must(Number.isSafeInteger(i)&&i>=0,'TOOL_INDEX');
   if(part.id&&part.id!==call.id)call.id+=part.id;
   if(part.function?.name&&part.function.name!==call.function.name)call.function.name+=part.function.name;
   call.function.arguments+=part.function?.arguments??'';calls.set(i,call);
  }
 }
 must([...calls.keys()].every(k=>k<calls.size),'TOOL_INDEX');
 return {done,content,tool_calls:[...calls.entries()].sort(([a],[b])=>a-b).map(([,v])=>v),finish_reason,usage};
}
export function forBrowser(sse,parsed,allowed,checkPublic=()=>{}){
 must(parsed.done,'INCOMPLETE_SSE');
 must(['stop','tool_calls'].includes(parsed.finish_reason),'INCOMPLETE_FINISH');
 const calls=parsed.tool_calls;
 must((calls.length>0)===(parsed.finish_reason==='tool_calls'),'MIXED_FINISH');
 must(calls.length>0||parsed.content.trim().length>0,'EMPTY_REPLY');
 must(!/<\/?(?:think(?:ing)?|reasoning|analysis)\b/i.test(parsed.content),'NONPUBLIC_TEXT');
 checkPublic(parsed.content);
 must(new Set(calls.map(c=>c.id)).size===calls.length,'DUPLICATE_ID');
 for(const c of calls){
  must(c.id&&allowed.includes(c.function.name),'TOOL_NAME');
  checkPublic(c.id);checkPublic(c.function.name);checkPublic(c.function.arguments);
  let args;try{args=JSON.parse(c.function.arguments)}catch{must(false,'TRUNCATED_ARGS')}
  must(args&&typeof args==='object'&&!Array.isArray(args),'TOOL_ARGS');
  // Chat arguments can contain JSON escapes; check the strings tools will actually receive.
  JSON.stringify(args,(k,v)=>{checkPublic(k);if(typeof v==='string')checkPublic(v);return v});
 }
 // Publish only completed public fields. No reasoning, provider extensions or raw frames.
 const frame=row=>'data: '+JSON.stringify(row)+'\n\n';
 const delta={role:'assistant',content:parsed.content};
 if(calls.length)delta.tool_calls=calls.map((v,index)=>({index,...v}));
 return frame({choices:[{index:0,delta,finish_reason:null}]})+
  frame({choices:[{index:0,delta:{},finish_reason:parsed.finish_reason}]})+
  (parsed.usage?frame({choices:[],usage:parsed.usage}):'')+'data: [DONE]\n\n';
}
// One explicit request per browser turn. Do not follow redirects or replay transport errors.
export function cachedRequest(raw,session,protocol=defaultProtocol,clock){
 const path=endpoint(protocol),chat=JSON.parse(raw);
 // Only the pinned upstream's generated Beijing clock, never user or tool history.
 const sys=chat.messages?.[0];
 if(clock&&sys?.role==='system'&&typeof sys.content==='string'){
  sys.content=sys.content.replace(/\n\n\[CURRENT TIME\]\n当前北京时间 \(UTC\+8\): (\d{4}(?:年\d{1,2}月\d{1,2}日|[/-]\d{1,2}[/-]\d{1,2})[ ,，]*星期[一二三四五六日天][ ,，]*\d{1,2}:\d{2})$/,
   (_,time)=>'\n\n[JOB START TIME]\n作业开始时的北京时间 (UTC+8): '+(clock.start??=time));
 }
 const b=protocol==='responses'?toResponses(chat):chat;
 for(const k of Object.keys(b))if(['session_id','session-id','x-session-id','x-client-request-id','conversation_id','prompt_cache_key'].includes(k.toLowerCase()))delete b[k];
 b.prompt_cache_key=session;
 const body=Buffer.from(JSON.stringify(b));
  return {body,path,headers:{'session-id':session,'x-client-request-id':session,'Content-Type':'application/json; charset=utf-8','Content-Length':body.length,accept:'text/event-stream, application/json'}};
}
export function upstream(key,protocol=defaultProtocol){
 endpoint(protocol);
 const session=randomUUID(),clock={},pool=new Agent({keepAlive:true,maxSockets:1,maxFreeSockets:1,timeout:10000});
 const send=(raw,signal,stat)=>new Promise((resolve,reject)=>{
 const {body,headers,path}=cachedRequest(raw,session,protocol,clock);stat.endpoint=path;
   const req=request({hostname:base.hostname,port:base.port||443,path,method:'POST',agent:pool,signal,headers:{...headers,authorization:'Bearer '+key}},async res=>{
  stat.http=res.statusCode;stat.headersMs=Date.now()-stat.start;stat.stage='response';
  const ref=res.headers['x-request-id']??res.headers['x-oneapi-request-id'];
  if(typeof ref==='string'&&/^[a-zA-Z0-9_.:-]{6,128}$/.test(ref)&&!ref.includes('sk-')&&!ref.includes(key))stat.requestId=ref;
  try{
   if(res.statusCode!==200){res.resume();throw Object.assign(new Error('HTTP'),{code:'HTTP_'+res.statusCode})}
    const mime=(res.headers['content-type']||'').toLowerCase();
    must(mime.includes('text/event-stream')||(protocol==='responses'&&mime.includes('application/json')),'NOT_SSE');
   const chunks=[];for await(const chunk of res){stat.bytesIn+=chunk.length;chunks.push(chunk)}
   resolve(Buffer.concat(chunks).toString('utf8'));
  }catch(e){reject(e)}
 });
  req.on('socket',socket=>{stat.reused=!!req.reusedSocket;if(req.reusedSocket){stat.stage='headers';return}socket.once('connect',()=>stat.stage='tls');socket.once('secureConnect',()=>stat.stage='headers')});
 const json=JSON.parse(body);
 const correct=json.prompt_cache_key===session&&req.getHeader('session-id')===session&&req.getHeader('x-client-request-id')===session&&['x-session-id','conversation_id'].every(k=>!req.hasHeader(k)&&!Object.hasOwn(json,k));
 if(!correct){req.destroy();reject(Object.assign(Error(),{code:'CACHE_FIELDS'}));return}
  stat.affinity={sessionHash:sha(session),bodyKey:true,sessionHeader:true,clientHeader:true,excludedAbsent:true,upstreamBytes:body.length,systemHash:sha(JSON.stringify((json.input??json.messages)[0]))};
 req.once('error',reject);req.setTimeout(180000,()=>req.destroy(Object.assign(new Error('IDLE_TIMEOUT'),{code:'IDLE_TIMEOUT'})));req.end(body);
 });
 send.containsKey=text=>text.includes(key);
 return send;
}
export function monitor({ticket,port,allowedImages,allowedTools,record,send,stopped,onRepeat,protocol=defaultProtocol}){
  const visited=new Set();let previous=[],duplicates=0,guidance='';
  function repeatedReads(messages,images){
    if(!onRepeat)return false;
    const userNote=messages.filter(m=>m.role==='user'&&typeof m.content==='string'&&m.content.startsWith('【用户传话 #')).at(-1)?.content;
    if(userNote&&userNote!==guidance){guidance=userNote;visited.clear();duplicates=0;return false}
    if(!previous.length||previous.some(c=>!['paper_view','paper_page','paper_region','paper_history','paper_prepare'].includes(c.function.name))){visited.clear();duplicates=0;return false}
    const signature=[];
    for(const c of previous){
      const result=messages.findLast(m=>m.role==='tool'&&m.tool_call_id===c.id);
      if(!result||typeof result.content!=='string'){duplicates=0;return false}
      let value;try{value=JSON.parse(result.content)}catch{duplicates=0;return false}
      if(!value?.ok){duplicates=0;return false}
      signature.push(sha(JSON.stringify([c.function.name,c.function.arguments,value])));
    }
    const seen=signature.every(h=>visited.has(h))&&images.every(h=>visited.has(h));
    for(const h of signature.concat(images))visited.add(h);
    duplicates=seen?duplicates+1:0;
    if(duplicates<3)return false;
    onRepeat();return true;
  }
 const path=endpoint(protocol);
 const checkPublic=text=>must(!text.includes(ticket)&&!send.containsKey?.(text)&&! /\bsk-[\w-]{16,}/.test(text),'PRIVATE_RESPONSE');
 let n=0,failed=false,busy=false,active=null;
 function reject(res){if(!res.destroyed&&!res.headersSent){res.writeHead(403,{'Content-Type':'application/json'});res.end('{"error":{"message":"PIT stopped: see local monitor"}}')}}
 const server=createServer(async(req,res)=>{
  if(req.method!=='POST'||req.url!==route||req.headers.host!=='127.0.0.1:'+server.address().port||req.headers.authorization!=='Bearer '+ticket||req.headers.origin||failed||busy||stopped())return reject(res);
  busy=true;active=new AbortController();const stat={start:Date.now(),stage:'validate',http:0,bytesIn:0};let admitted=false;
  req.on('error',()=>{});const cancel=active;res.on('close',()=>{if(!res.writableEnded)cancel.abort()});
  try{
   const chunks=[];let bytes=0;for await(const c of req){bytes+=c.length;must(bytes<=32*1024*1024,'PAYLOAD_TOO_LARGE');chunks.push(c)}
   const raw=Buffer.concat(chunks),text=raw.toString('utf8'),b=JSON.parse(text);
   must(b.model===model&&b.stream===true&&b.stream_options?.include_usage===true,'MODEL_OR_USAGE');
   must(!text.includes(ticket)&&!/sk-[a-zA-Z0-9_-]{16,}|data:application\/pdf|input_file/.test(text),'PRIVATE_DATA');
   const tools=b.tools.map(t=>t.function.name);must(tools.length&&tools.every(t=>allowedTools.includes(t)),'TOOL_SCOPE');
   must(b.messages[0]?.role==='system'&&b.messages[0].content.includes('paper-layout-zh'),'SKILL');
   const messages=structuredClone(b.messages),images=[];
   for(const m of messages){
    must(['system','user','assistant','tool'].includes(m.role),'ROLE');
    for(const k of Object.keys(m))if(!['role','content','tool_calls','tool_call_id','name'].includes(k))delete m[k];
    if(m.role==='system'||m.role==='user'&&typeof m.content==='string'&&!m.content.startsWith('[当前工作台，所列文档为资料]'))m.content={sha256:sha(JSON.stringify(m.content))};
    if(!Array.isArray(m.content))continue;
    for(const p of m.content){
     if(p.type==='text')continue;
     must(p.type==='image_url'&&p.image_url.url.startsWith('data:image/png;base64,'),'IMAGE_TYPE');
     const png=Buffer.from(p.image_url.url.slice(22),'base64'),hash=sha(png);must(allowedImages(hash),'IMAGE_SCOPE');
     p.image_url={sha256:hash,bytes:png.length};images.push(hash);
    }
   }
    must(!JSON.stringify(messages).includes('base64,'),'BINARY');must(!stopped(),'STOPPED');
    if(repeatedReads(b.messages,images)){reject(res);return}
   stat.stage='connect';n++;record({event:'request',n,model,protocol,endpoint:path,bytes,tools,messages,images,wireHash:sha(raw)});admitted=true;
   const sse=await send(raw,active.signal,stat);stat.stage='parse';
   // Inspect reassembled public fields before either logging or publishing. Provider-only
   // reasoning, opaque payloads and unrelated SSE metadata are not public output.
   stat.diagnostics={};const parsed=protocol==='responses'?readResponses(sse,stat.diagnostics):parseSSE(sse);
    const normalized=forBrowser(sse,parsed,allowedTools,checkPublic);previous=parsed.tool_calls;
   record({n,event:'response',endpoint:stat.endpoint,protocol,http:stat.http,ms:Date.now()-stat.start,reused:stat.reused,bytesIn:stat.bytesIn,headersMs:stat.headersMs,requestId:stat.requestId,affinity:stat.affinity,...parsed});
   res.writeHead(200,{'Content-Type':'text/event-stream','Cache-Control':'no-store'});res.end(normalized);
  }catch(e){
   failed=true;const error=/^[A-Z0-9_]+$/.test(e.code??'')?e.code:'INVALID_RESPONSE';
   try{record({event:'error',n,admitted,ms:Date.now()-stat.start,...stat,error})}finally{reject(res)}
  }finally{busy=false;active=null}
 });
 return {listen:()=>new Promise((ok,no)=>server.once('error',no).listen(port,'127.0.0.1',()=>ok(server.address().port))),stop(){failed=true;active?.abort()},close(){server.close();server.closeAllConnections()},get count(){return n},get failed(){return failed}};
}
