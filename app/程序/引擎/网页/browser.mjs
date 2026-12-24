// Starts only the pinned page on loopback; no upstream source injection or modification.
import {createServer} from 'node:http';
import {spawn} from 'node:child_process';
import {existsSync,readFileSync,realpathSync,mkdtempSync,rmSync} from 'node:fs';
import {join,basename,dirname} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
export const root=realpathSync(import.meta.dirname),read=f=>readFileSync(join(root,f)),sha=b=>createHash('sha256').update(b).digest('hex');
export const asset=f=>readFileSync(join(process.env.PIT_ASSETS,f));
export const origin='http://127.0.0.1:28750',endpoint=origin+'/v1',endpointUrl=endpoint+'/chat/completions';
const url=origin+'/onepagent.html',cdn='https://cdn.bootcdn.net/ajax/libs/marked/11.1.1/marked.min.js';
export async function wait(check,ms=12000){const end=Date.now()+ms;do{if(await check())return;await delay(100)}while(Date.now()<end);throw Error('timeout')}
export async function withPage({report,handlePost,action}){
 const page=asset('onepagent/onepagent.html'),marked=asset('onepagent/marked-11.1.1.min.js');
 assert.equal(sha(page),'b487d50c29bbbd81ed6a8e2ddf6a8a38d762f0b409d512b0abc6d6ea3757a65f');
 assert.equal(sha(marked),'f33a2d78362bde001670e3a29b01fd0dc16a7f9194d042a775af89270ab38b74');
 Object.assign(report,{html:sha(page),marked:sha(marked),origin,blocked:0,errors:0});
 const server=createServer((req,res)=>{
  if(req.headers.host==='127.0.0.1:28750'&&req.method==='POST'&&req.headers.origin===origin&&['/mcp','/v1/chat/completions'].includes(req.url)){
   handlePost(req,res).catch(e=>{report.errors++;report.errorAt=e.stack?.split('\n').find(s=>s.includes('.mjs:'))?.match(/[\w-]+\.mjs:\d+/)?.[0]||'request';if(!res.headersSent)res.writeHead(403);res.end('{}')});return;
  }
  if(req.headers.host!=='127.0.0.1:28750'||req.method!=='GET'||req.url!=='/onepagent.html'){res.writeHead(404);res.end();return}
  res.writeHead(200,{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','Content-Security-Policy':`default-src 'none'; script-src 'self' 'unsafe-inline' ${cdn}; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'self'; worker-src 'none'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'`});res.end(page);
 });
 let ws,seq=0,browser,profile;const calls=new Map(),downloads=new Map();
 function rpc(method,params={}){return new Promise((resolve,reject)=>{const id=++seq;const t=setTimeout(()=>{calls.delete(id);reject(Error('CDP timeout'))},120000);t.unref();calls.set(id,m=>{clearTimeout(t);if(m.error)reject(Error('CDP error'));else resolve(m.result)});ws.send(JSON.stringify({id,method,params}))})}
 async function js(expression){const r=await rpc('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,userGesture:true});if(r.exceptionDetails){report.pageException=r.exceptionDetails.exception?.className;throw Error('page')}return r.result.value}
 async function onmsg(e){const m=JSON.parse(e.data);if(m.id){calls.get(m.id)?.(m);calls.delete(m.id);return}
  if(m.method==='Network.responseReceived'&&m.params.response.url===endpointUrl)(report.loopbackStatus??=[]).push(m.params.response.status);
  if(m.method==='Network.loadingFailed'&&m.params.corsErrorStatus)report.cors=m.params.corsErrorStatus.corsError;
  if(m.method==='Browser.downloadWillBegin'||m.method==='Browser.downloadProgress'){
   const {guid,suggestedFilename,state,receivedBytes,totalBytes}=m.params;
   const d=downloads.get(guid)||{guid};if(suggestedFilename)d.file=suggestedFilename;
   if(state)Object.assign(d,{state,receivedBytes,totalBytes});downloads.set(guid,d);
  }
  if(m.method!=='Fetch.requestPaused')return;
  const {requestId,request:r}=m.params;
  if(r.method==='GET'&&r.url===url)return rpc('Fetch.continueRequest',{requestId});
  if(r.method==='GET'&&r.url===cdn)return rpc('Fetch.fulfillRequest',{requestId,responseCode:200,responseHeaders:[{name:'Content-Type',value:'text/javascript'},{name:'Access-Control-Allow-Origin',value:origin}],body:marked.toString('base64')});
  if(r.method==='POST'&&[origin+'/mcp',endpointUrl].includes(r.url))return rpc('Fetch.continueRequest',{requestId});
  report.blocked++;return rpc('Fetch.failRequest',{requestId,errorReason:'BlockedByClient'});
 }
 try{
  await new Promise((ok,no)=>server.once('error',no).listen(28750,'127.0.0.1',ok));
  profile=mkdtempSync(join(root,'isolated-'));const env={TMP:profile,TEMP:profile};for(const key of ['SystemRoot','WINDIR','LOCALAPPDATA','ProgramFiles','ProgramFiles(x86)','ComSpec','PATH','PATHEXT','SystemDrive'])if(process.env[key])env[key]=process.env[key];
  browser=spawn(process.env.PIT_CHROME,['--headless=new','--remote-debugging-port=0','--user-data-dir='+profile,'--disable-extensions','--disable-sync','--disable-background-networking','--disable-component-update','--disable-default-apps','--disable-breakpad','--no-first-run','--no-default-browser-check','--disable-quic','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1','--proxy-server=http://127.0.0.1:1','--proxy-bypass-list=<-loopback>;127.0.0.1:28750','--window-size=1540,960','about:blank'],{stdio:'ignore',env,windowsHide:true});
  const portfile=join(profile,'DevToolsActivePort');await wait(()=>existsSync(portfile)&&readFileSync(portfile,'utf8').includes('/devtools/browser/'));
  const port=readFileSync(portfile,'utf8').split(/\r?\n/)[0];assert(/^\d+$/.test(port));const base='127.0.0.1:'+port;
  const target=(await (await fetch('http://'+base+'/json/list',{redirect:'error'})).json()).find(t=>t.type==='page'&&t.url==='about:blank');assert(target.webSocketDebuggerUrl.startsWith('ws://'+base+'/devtools/page/'));
  ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise((ok,no)=>{ws.onopen=ok;ws.onerror=no});ws.onmessage=e=>onmsg(e).catch(()=>report.errors++);
  await rpc('Network.enable',{maxPostDataSize:2097152});await rpc('Network.setBypassServiceWorker',{bypass:true});await rpc('Fetch.enable',{patterns:[{urlPattern:'*'}]});
  await rpc('Page.navigate',{url});await wait(()=>js(`document.readyState==='complete'&&typeof visibleConvId!=='undefined'&&!!visibleConvId&&!!document.querySelector('.conv-item')&&!!window.marked`));
  assert(await js(`skills.length===0&&conversation.length===0&&mcpTools.length===0&&!_keys.api_key`));
  const upload=(selector,name,type,bytes)=>js(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});const data=Uint8Array.from(atob('${bytes.toString('base64')}'),c=>c.charCodeAt(0));const dt=new DataTransfer();dt.items.add(new File([data],${JSON.stringify(name)},{type:${JSON.stringify(type)}}));el.files=dt.files;el.dispatchEvent(new Event('change'))})()`);
  await action({rpc,js,upload,downloads,profile});
 }finally{
  if(ws?.readyState===1){await rpc('Browser.close').catch(()=>{});ws.close()}
  if(browser)await wait(()=>browser.exitCode!==null||browser.signalCode!==null,10000).catch(()=>{});
  report.processExited=!!browser&&(browser.exitCode!==null||browser.signalCode!==null);
  report.cdpClosed=!ws||ws.readyState===3;
  server.close();server.closeAllConnections();if(profile&&dirname(profile)===root&&/^isolated-[A-Za-z0-9_-]{6}$/.test(basename(profile))&&realpathSync(profile)===profile){try{rmSync(profile,{recursive:true,maxRetries:9,retryDelay:200})}catch{console.log('cleanup pending',basename(profile))}}
  report.profileRemoved=!profile||!existsSync(profile);report.serverClosed=!server.listening;
 }
}
