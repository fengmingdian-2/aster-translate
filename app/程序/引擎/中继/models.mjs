// User-initiated model list only. No redirects, retries, prompt or PDF.
import {readFileSync} from 'node:fs';
import {get} from 'node:https';
import {gunzipSync,inflateSync,brotliDecompressSync} from 'node:zlib';
const base=new URL(process.env.PIT_BASE);
const key=readFileSync(0,'utf8').trim();
if(base.protocol!=='https:'||base.username||base.password||base.search||base.hash||!/^[!-~]{1,2048}$/.test(key))throw Error('Invalid configuration');
base.pathname=base.pathname.replace(/\/+$/,'')+'/models';
const max=8*1024*1024;
const fail=code=>{throw Object.assign(Error(),{code})};
let stage='CONNECT';
try{
 const res=await new Promise((ok,no)=>{
  const req=get(base,{agent:false,signal:AbortSignal.timeout(20000),
   headers:{Authorization:'Bearer '+key,Accept:'application/json','Accept-Encoding':'identity','User-Agent':'AsterTranslate/1.0'}},ok);
  req.once('error',no);
  req.once('socket',s=>{s.once('connect',()=>stage='TLS');s.once('secureConnect',()=>stage='HEADERS')});
 });
 stage='BODY';
 if(res.statusCode!==200){res.destroy();fail('HTTP_'+res.statusCode)}
 const chunks=[];let n=0;
 for await(const b of res){n+=b.length;if(n>max)fail('TOO_LARGE');chunks.push(b)}
 let bytes=Buffer.concat(chunks);
 const encoding=(res.headers['content-encoding']||'identity').toLowerCase();
 if(encoding!=='identity'){
  const decode={gzip:gunzipSync,br:brotliDecompressSync,deflate:inflateSync}[encoding];
  if(!decode)fail('ENCODING');bytes=decode(bytes,{maxOutputLength:max});
 }
 const raw=bytes.toString('utf8').replace(/^\uFEFF/,'').trim();
 if(raw.startsWith('<'))fail('HTML');
 let json;try{json=JSON.parse(raw)}catch{fail('NOT_JSON')}
 const items=[json,json?.data,json?.models,json?.data?.models].find(Array.isArray);
 if(!items)fail(json?.error?'SERVICE_ERROR':'NO_LIST');
 const ids=items.map(x=>typeof x==='string'?x:x?.id??x?.name??x?.model).filter(id=>typeof id==='string'&&/^[\w.:/+-]{1,180}$/.test(id)&&!id.includes(key)&&!/^sk-/.test(id));
 if(!ids.length)fail('EMPTY');
 console.log(JSON.stringify({models:[...new Set(ids)].sort()}));
}catch(e){const code=e.name==='AbortError'?'TIMEOUT':/^[A-Z0-9_]{1,64}$/.test(e.code||'')?e.code:'NETWORK';console.log(JSON.stringify({error:code==='ECONNRESET'?stage+'_ECONNRESET':code}))}
