import {appendFileSync,closeSync,existsSync,fsyncSync,openSync,readFileSync,readdirSync,realpathSync} from 'node:fs';
import {spawn} from 'node:child_process';
import {randomBytes} from 'node:crypto';
import {setTimeout as wait} from 'node:timers/promises';
import {join,dirname} from 'node:path';
import {monitor,upstream,sha,endpoint,defaultProtocol} from './relay.mjs';
import assert from 'node:assert/strict';
const here=realpathSync(import.meta.dirname),root=dirname(here),web=join(root,'网页'),work=join(root,'作业'),real=join(work,'real');
const log=join(here,'live.jsonl'),stop=join(web,'STOP');
const tools=['paper_prepare','paper_page','paper_region','paper_save','paper_render','paper_view','paper_history','paper_select'];
const assets=realpathSync(process.env.PIT_ASSETS);
const trusted=p=>{assert(realpathSync(p)===p);return readFileSync(p)};
const index=trusted(join(work,'source.json')),manifest=trusted(join(real,'manifest.json'));
const references=JSON.parse(index);
const source=references.source_sha256, pdf=join(work,'source.pdf');
assert(sha(manifest)===references.manifest_sha256&&sha(trusted(pdf))===source);
const meta=JSON.parse(manifest);assert(meta.sha256===source&&meta.pages===references.page_count&&meta.pages>0);
const pageName=f=>/^\d{4,}\.png$/.test(f)&&parseInt(f,10)>0&&parseInt(f,10)<=meta.pages;
const images=new Map();
for(const [f,h] of Object.entries(references.images)){
 assert(pageName(f));images.set(h,join(work,'source',f));
}
for(const {image,sha256,local_only} of meta.regions){
 if(local_only)continue;
 assert(/^regions\/p[1-9]\d*r\d+\.png$/.test(image));images.set(sha256,join(real,image));
}
function allowedImages(hash){
 if(images.has(hash))return sha(trusted(images.get(hash)))===hash;
 for(const v of readdirSync(real).filter(x=>/^v[1-9]\d*$/.test(x))){
  const path=join(real,v,'evidence.json');if(!existsSync(path))continue;
  const ev=JSON.parse(trusted(path));
  if(ev.job_id!==references.job_id||ev.source_sha256!==source||v!=='v'+ev.version)continue;
  for(const [f,h] of Object.entries(ev.previews??{}))if(h===hash&&pageName(f)&&sha(trusted(join(real,v,'preview',f)))===hash)return true;
 }
 return false;
}
const ticket=randomBytes(32).toString('hex');
let fd;
function record(row){
 const raw=JSON.stringify({at:new Date().toISOString(),...row},(k,v)=>{
  if(/^(reasoning.*|thinking|analysis|encrypted_content|headers|secret|authorization|password)$/i.test(k))return undefined;
  if(typeof v!=='string')return v;
  return v.replaceAll(ticket,'[redacted]').replace(/sk-[\w-]{12,}|Bearer\s+[\w.~+/=-]+/gi,'[redacted]').replace(/<(think(?:ing)?|reasoning|analysis)\b[^>]*>[\s\S]*?(?:<\/\1>|$)/gi,'[omitted]');
 });
 appendFileSync(fd,raw+'\n');fsyncSync(fd);
  if(['start','end','error'].includes(row.event))console.log(row.event,row.n??'',row.http??'',row.error??'');
}
const live=process.argv[2]==='--live';assert(live||process.argv[2]==='--check');
const stdinMode=process.argv[3]==='--stdin-key';
const protocol=process.env.PIT_PROTOCOL??defaultProtocol;
const path=endpoint(protocol);
const page=join(root,'观察器/实时.html');
assert(!existsSync(log)&&!existsSync(stop)&&!existsSync(page)&&!existsSync(join(web,'live/events.jsonl')),'Existing run or stop marker');
assert(!existsSync(join(work,'legacy.json'))&&readdirSync(join(real,'answers')).length===0);
const versions=readdirSync(real).filter(x=>/^v\d+$/.test(x));
if(process.env.PIT_RESUME){
 const last=Number(process.env.PIT_RESUME),ev=references.importedEvents,proofs=references.imported||{};
 assert(references.scenario==='continuation'&&last===references.lastSave&&Number.isSafeInteger(last)&&last>0&&ev&&ev[String(last)]);
 assert(versions.length===Object.keys(proofs).length);
 for(const [n,h] of Object.entries(ev)){
  assert(/^[1-9]\d*$/.test(n)&&Number(n)<=last);
  const folder=join(real,'events','s'+n),p=trusted(join(folder,'evidence.json'));assert(sha(p)===h);
  const e=JSON.parse(p);assert(e.job_id===references.job_id&&e.source_sha256===source&&e.revision===Number(n));
  assert(sha(trusted(join(folder,'delta.json')))===e.delta_sha256&&sha(trusted(join(folder,'input.json')))===e.input_sha256);
 }
 for(const v of versions){const raw=trusted(join(real,v,'evidence.json'));assert(sha(raw)===proofs[v.slice(1)]);const e=JSON.parse(raw);assert(e.job_id===references.job_id&&e.source_sha256===source&&e.version===Number(v.slice(1))&&e.revision<=last)}
}else{
 assert(!references.resume&&!references.imported&&!references.importedEvents&&references.scenario==='fresh','Unexpected history');
 assert(!versions.length&&!existsSync(join(real,'events')),'New prepared lane required');
}
assert(Object.keys(references.images).length===meta.pages&&[...images.keys()].every(h=>allowedImages(h))&&!allowedImages('invalid'));
assert(sha(trusted(join(assets,'onepagent/onepagent.html')))==='b487d50c29bbbd81ed6a8e2ddf6a8a38d762f0b409d512b0abc6d6ea3757a65f');
assert(sha(trusted(join(assets,'skills/paper-layout-zh-v1.0.zip')))==='6691b422e17d15c12ae45b340fbf4b2b87776ea848a90479b48d43f44f46ad59');
function getKey(){
 assert(stdinMode,'Launch from the desktop app');
 const key=readFileSync(0,'utf8').trim();assert(/^[!-~]{1,2048}$/.test(key),'Missing or malformed API key');return key;
}
const send=live?upstream(getKey(),protocol):()=>{throw Error('No network in preflight')};
const onRepeat=process.env.PIT_REPEAT_GUARD==='1'?()=>{
  appendFileSync(join(web,'重复暂停'),'same read results',{flag:'wx'});
  appendFileSync(stop,'repeated reads',{flag:'a'});
  record({event:'paused',n:relay.count,reason:'repeated_reads'});
}:null;
const relay=monitor({ticket,port:28751,record,allowedImages,allowedTools:tools,send,protocol,onRepeat,stopped:()=>existsSync(stop)});
await relay.listen();
if(!live){relay.close();console.log('Preflight OK:',path,'No credential or network request.');}
else{
 let timer,watch,exit=1;
 const launch=(args,cwd,env)=>{
   const proc=spawn(process.execPath,args,{cwd,env,stdio:['ignore',args.includes('--watch')?'ignore':'inherit','inherit'],windowsHide:true});
  return new Promise(resolve=>{proc.once('error',()=>resolve(1));proc.once('close',c=>resolve(c??1))});
 };
 try{
  for(const path of [join(root,'观察器/peek.mjs'),join(web,'run.mjs')])trusted(path);
  fd=openSync(log,'wx');
  const env={};for(const k of ['SystemRoot','WINDIR','LOCALAPPDATA','ProgramFiles','ProgramFiles(x86)','ComSpec','PATH','PATHEXT','SystemDrive','TEMP','TMP','USERPROFILE'])if(process.env[k])env[k]=process.env[k];
  for(const k of ['PIT_PYTHON','PIT_CHROME'])if(process.env[k])env[k]=process.env[k];
  if(process.env.PIT_REVIEW_WAIT==='1')env.PIT_REVIEW_WAIT='1';
  env.PIT_ASSETS=assets;env.PIT_SESSION_ID=randomBytes(8).toString('hex');if(process.env.PIT_MODEL)env.PIT_MODEL=process.env.PIT_MODEL;
  record({event:'start',protocol,endpoint:path,session:env.PIT_SESSION_ID,source,job:references.job_id,resume:references.resume??(references.lastSave?{lastSave:references.lastSave,version:null}:null),sourceIndex:sha(index)});
  watch=launch(['观察器/peek.mjs','--watch'],root,env);
  const readyBy=Date.now()+15000;
  while(!existsSync(page)){
   assert(Date.now()<readyBy,'Observer did not start');
   await Promise.race([wait(100),watch.then(()=>{throw Error('Observer not ready')})]);
  }
  console.log('Monitor ready. No turn limit.');
  timer=setInterval(()=>{if(existsSync(stop))relay.stop()},300);
  exit=await launch(['run.mjs','--live'],web,{...env,PIT_TICKET:ticket});
 }finally{
  clearInterval(timer);relay.close();
  if(fd!==undefined){record({event:'end',n:relay.count,exit,failed:relay.failed||exit!==0});closeSync(fd)}
  if(watch&&await watch!==0){console.error('Observer exit: check archive');exit=1}
 }
 process.exitCode=exit||Number(relay.failed);
}
