import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {dirname,basename,resolve} from 'node:path';
import {realpathSync,readdirSync,existsSync} from 'node:fs';
import {read,root,sha} from './browser.mjs';

let index;
export let source,pageCount,sourceIndex;
export const packageHash='6691b422e17d15c12ae45b340fbf4b2b87776ea848a90479b48d43f44f46ad59';
export const bridgeHash='1bdfb3243fc58fa578199cb045a468b541d9a65255b738a2b11a4ae98a0a221a';
// No imports of a local task, history or documents on test/module load.
export function loadJob(){
 const bytes=read('../作业/source.json');index=JSON.parse(bytes);source=index.source_sha256;pageCount=index.page_count;sourceIndex=sha(bytes);
 assert(/^[0-9a-f]{64}$/.test(source)&&Number.isSafeInteger(pageCount)&&pageCount>0);
 assert(/^[A-Za-z0-9_-]{1,120}$/.test(index.job_id));assert.equal(index.zip_sha256,packageHash);preflight();
}
const object=(properties,required=Object.keys(properties))=>({type:'object',properties,required,additionalProperties:false});
const job_id={type:'string',description:'Use the job_id returned by paper_prepare.'};
const page={type:'integer',minimum:1},version={type:'integer',minimum:1},id={type:'string',description:'One exact native or region ID on this page.'};
const offset={type:'integer',minimum:0},limit={type:'integer',minimum:1};
const region_id={type:'string',description:'Exact region ID from the page, for example p1r1.'};
const regionRule={anyOf:[{type:'array',minItems:3,maxItems:3,items:{anyOf:[{type:'string'},{type:'number'}]}},{type:'string',enum:['keep','review']},{type:'object',additionalProperties:true}]};
export const tools=[
 {name:'paper_prepare',description:'Open the authorized document and get job ID, analysis and saved progress. Does not reset it.',inputSchema:object({})},
 {name:'paper_page',description:'Read paired source, bbox, current draft and PDF evidence. Default includes original image. saved=true reads the same pairs without pixels. Optional version for historical PDF, id for a block, offset/limit for rows, charOffset for the long field of one id. image=true can request the original again independently.',inputSchema:object({job_id,page,id,version,saved:{type:'boolean'},image:{type:'boolean'},offset,limit,charOffset:offset},['job_id','page'])},
 {name:'paper_region',description:'Read an individual region image, metadata and prior decision.',inputSchema:object({job_id,region_id})},
 {name:'paper_save',description:'Incremental edits on one page. translations: native ID to Chinese or keep object. regions: ID to [original,Chinese,confidence], {text,zh,confidence,bold?,rotate?}, keep, review or {decision,reason,items:[{bbox,text,zh,confidence,bold?,rotate?,display?}]}. For image labels display=auto (default: try overlay then annotation), note (annotation only), overlay (in-place only). Annotation may be a legend or popup; listOnly is not in the PDF. adjust: region ID to {item:1-based,bbox:[x0,y0,x1,y1]}. Region boxes use 0–1000. Unmentioned IDs stay saved. No rendering.',inputSchema:object({job_id,page,translations:{type:'object',additionalProperties:{anyOf:[{type:'string'},{type:'object'}]}},regions:{type:'object',additionalProperties:regionRule},adjust:{type:'object',additionalProperties:object({item:{type:'integer',minimum:1},bbox:{type:'array',items:{type:'number'},minItems:4,maxItems:4}})}},['job_id','page'])},
 {name:'paper_render',description:'Create a new proof from the current saved answers. No selection change. Technical status is not a quality judgment.',inputSchema:object({job_id})},
 {name:'paper_view',description:'Inspect a rendered page and report, including image-label annotation type, location and readback when available. A popup may not appear on a flat preview. Does not change selection.',inputSchema:object({job_id,version,page})},
 {name:'paper_history',description:'Read progress, versions and the edit timeline. Optional page + id returns the exact past values. offset/limit page through events; charOffset continues a long event. Does not change the selection.',inputSchema:object({job_id,page,id,offset,limit,charOffset:offset},['job_id'])},
 {name:'paper_select',description:'Select a verified existing PDF version for delivery. Reading or editing other versions does not change it. A later selection replaces the previous selection. No new render.',inputSchema:object({job_id,version})}
];
export const toolNames=tools.map(t=>t.name);
export function identity(live){return live?{lane:'real',job:index.job_id}:{lane:'web',job:index?.job_id.replace('-real-','-web-')??'synthetic-web-test'}}
export function preflight(){assert.equal(sha(read('../作业/bridge.py')),bridgeHash);assert.equal(sha(read('../作业/source.json')),sourceIndex)}
function latest(folder,pattern){
 const dir=resolve(root,'../作业',folder);if(!existsSync(dir))return null;assert.equal(realpathSync(dir),dir);
 const numbers=readdirSync(dir).filter(n=>pattern.test(n)&&existsSync(resolve(dir,n,'evidence.json'))).map(n=>Number(n.slice(1))).sort((a,b)=>b-a);
 if(!numbers.length)return null;const n=numbers[0];assert(Number.isSafeInteger(n)&&n>0);return n;
}
export function resumeState(){
 const r=index.resume,n=latest('real',/^v[1-9]\d*$/),s=latest('real/events',/^s[1-9]\d*$/);
 if(r?.version)assert(n>=r.version);
 if(s){const evt=JSON.parse(local(`real/events/s${s}/evidence.json`));assert(evt.revision===s&&evt.source_sha256===source&&evt.job_id===index.job_id);assert.equal(evt.delta_sha256,sha(local(`real/events/s${s}/delta.json`)))}
 if(!n)return s?{version:null,revision:s,lastSave:s,status:'unrendered'}:null;
 const folder=`real/v${n}/`,proof=JSON.parse(local(folder+'evidence.json'));
 assert.equal(proof.source_sha256,source);assert.equal(proof.job_id,index.job_id);assert.equal(proof.version,n);
 if(n===r?.version)for(const k of ['version','revision','pdf_sha256','status'])assert.equal(proof[k],r[k]);
 const file=proof.status==='checked'?'translated.pdf':'translated-待复核.pdf';
 assert.equal(sha(local(folder+file)),proof.pdf_sha256);assert.equal(sha(local(folder+'report.json')),proof.report_sha256);
 return {version:proof.version,revision:proof.revision,lastSave:s??proof.revision,pdf_sha256:proof.pdf_sha256,status:proof.status};
}
const rid=/^p([1-9][0-9]*)r[1-9][0-9]*$/;
export function plan(name,args,live){
 const {job,lane}=identity(live),op=name.slice(6),spec=tools.find(t=>t.name===name)?.inputSchema;
 if(!spec||!args||Array.isArray(args)||typeof args!=='object'||Object.keys(args).some(k=>!Object.hasOwn(spec.properties,k))||spec.required.some(k=>!Object.hasOwn(args,k)))return {error:'invalid_parameter_names'};
 if(op!=='prepare'&&args.job_id!==job)return {error:'invalid_job_id_use_paper_prepare'};
 if('page' in args&&(!Number.isSafeInteger(args.page)||args.page<1||args.page>(pageCount??Infinity)))return {error:'page_out_of_range'};
 if(['saved','image'].some(k=>k in args&&typeof args[k]!=='boolean'))return {error:'expected_boolean'};
 if('version' in args&&(!Number.isSafeInteger(args.version)||args.version<1))return {error:'expected_positive_version'};
 if('id' in args&&(!args.page||typeof args.id!=='string'||!/^[-_a-zA-Z0-9.]+$/.test(args.id)))return {error:'use_page_and_exact_id'};
 if(['offset','limit','charOffset'].some(k=>k in args&&(!Number.isSafeInteger(args[k])||args[k]<(k==='limit'?1:0))))return {error:'invalid_cursor'};
 if(op==='region'&&(typeof args.region_id!=='string'||!rid.test(args.region_id)))return {error:'invalid_region_id'};
 const argv=[lane,op==='select'?'view':op];if(op!=='prepare')argv.push(job);
 if(op==='view'||op==='select')argv.push(String(args.version));
 if(op==='select')argv.push('1');
 if('page' in args)argv.push(String(args.page));
 if(op==='page'&&(args.saved||args.version||args.id||args.image===false)){
  argv.push('saved');if(args.version||args.id)argv.push(String(args.version||0));
 }
 if(args.id)argv.push(args.id);
 if(op==='region')argv.push(args.region_id);
 let input='';if(op==='save'){
  const {job_id:ignored,page:pg,...delta}=args;
  if(!Object.values(delta).length||Object.values(delta).some(d=>!d||Array.isArray(d)||typeof d!=='object')||!Object.values(delta).some(d=>Object.keys(d).length))return {error:'provide_nonempty_page_delta'};
  // Mixed valid/invalid IDs are left to the bridge to report individually.
  input=JSON.stringify(delta);
 }
 return {argv,op,job,lane,input};
}
function bridge(argv,input,signal){
 const env={};for(const key of ['SystemRoot','WINDIR','TEMP','TMP','ProgramFiles','ProgramFiles(x86)','SystemDrive'])if(process.env[key])env[key]=process.env[key];
 return new Promise((ok,no)=>{
  if(process.env.PIT_ASSETS)env.PIT_ASSETS=process.env.PIT_ASSETS;
  const child=spawn(process.env.PIT_PYTHON,['-I','-B','-X','utf8','作业/bridge.py',...argv],{cwd:dirname(root),env,windowsHide:true,shell:false,signal,stdio:['pipe','pipe','ignore']});
  const chunks=[];child.stdout.on('data',chunk=>chunks.push(chunk));child.once('error',no);child.stdin.on('error',()=>{});
  child.once('close',code=>{try{ok({code,d:JSON.parse(Buffer.concat(chunks).toString('utf8'))})}catch{no(new Error('bridge_protocol'))}});child.stdin.end(input);
 });
}
function local(path){const file=resolve(root,'../作业',path);assert.equal(realpathSync(file),file);return read('../作业/'+path)}
function sourceImageHash(number){return index.images[String(number).padStart(4,'0')+'.png']}
export async function execute({name,args,live,signal}){
 const request=plan(name,args,live),{job}=identity(live);
 const problem=error=>({receipt:{ok:false,error,job_id:job}});
 if(request.error)return problem(request.error);
 const {op,lane,argv,input}=request;preflight();const {code,d}=await bridge(argv,input,signal);
 if(!d.ok)return problem(typeof d.error==='string'&&/^[\w-]{1,100}$/.test(d.error)?d.error:'bridge_error');
 assert([0,2].includes(code)&&d.job_id===job&&d.source_sha256===source);
 const {png,preview,pdf,...receipt}=d;assert(!pdf);
 const item={receipt,exit:code,page:args.page??null};
 if((op==='prepare'||op==='render')&&!d.progress){
  const ledger=await bridge([lane,'history',job],'',signal);
  if(ledger.d?.ok&&ledger.d.job_id===job&&ledger.d.source_sha256===source){
   receipt.progress=ledger.d.progress;receipt.version=ledger.d.version;receipt.revision=ledger.d.revision;
  }else receipt.progressUnavailable=true;
 }
 if(op==='save'&&d.saved!==0){
  assert(Number.isSafeInteger(d.revision)&&d.revision>0&&d.page===args.page);
  const event=`${lane}/events/s${d.revision}/`;
  assert.equal(sha(input),d.input_sha256);assert.equal(sha(local(event+'input.json')),d.input_sha256);
  assert.equal(sha(local(event+'delta.json')),d.delta_sha256);
 }
 if(op==='page'&&!png){assert.equal(d.page.number,args.page);assert(!preview&&Array.isArray(d.rows))}
 if((op==='page'&&(args.image??!args.saved))||['region','view'].includes(op)){
  const isRegion=op==='region',isView=op==='view',index=isRegion?Number(rid.exec(args.region_id)[1]):args.page;
  const path=isRegion?`${lane}/regions/${args.region_id}.png`:(isView?`${lane}/v${args.version}/preview/`:'source/')+String(index).padStart(4,'0')+'.png';
  if(isRegion)assert.equal(d.region.id,args.region_id);
  assert.equal(op==='page'?d.page.number:d.page,index);
  const pixels=op==='page'&&!png?local(path):Buffer.from(isView?preview:png,'base64');
  assert(pixels.subarray(0,8).equals(Buffer.from('89504e470d0a1a0a','hex'))&&pixels.equals(local(path)));
  assert.equal(sha(pixels),isView?d.preview_sha256:d.png_sha256??sourceImageHash(index));
  Object.assign(item,{kind:isRegion?'region':isView?'preview':'source',pixels,page:index,region_id:args.region_id??null,revision:isView?args.version:0});
 }
 if(['render','view','select'].includes(op)){
  const n=d.version;assert(Number.isSafeInteger(n)&&n>=1&&(op==='render'||n===args.version));
  const folder=`${lane}/v${n}/`,file=d.report.output;
  assert(['translated.pdf','translated-待复核.pdf'].includes(file));
  const raw=local(folder+'report.json'),report=JSON.parse(raw);
  assert.equal(sha(raw),d.report_sha256);assert.equal(basename(report.output),file);
  // Historical reports can retain their former location. Never dereference that path.
  const proof=JSON.parse(local(folder+'evidence.json'));assert.equal(proof.version,n);assert.equal(proof.job_id,job);
  assert.equal(proof.pdf_sha256,d.pdf_sha256);assert.equal(proof.report_sha256,d.report_sha256);
  assert.equal(report.source_sha256,source);assert.equal(report.status,d.status);
  if(proof.figure_notes_sha256){
   assert.equal(sha(local(folder+'figure-notes.md')),proof.figure_notes_sha256);
   assert.equal(report.figureNotes?.sha256,proof.figure_notes_sha256);
   receipt.figure_notes_sha256=proof.figure_notes_sha256;
  }
  item.revision=n;
  if(op==='select'){
   const document=local(folder+file);assert.equal(sha(document),d.pdf_sha256);assert.equal(document.subarray(0,5).toString(),'%PDF-');
   // The bridge verifies the selected artifact via page 1. Do not call that page's counts document totals.
   item.document=document;item.receipt={ok:true,job_id:job,version:n,revision:d.revision,status:d.status,pdf_sha256:d.pdf_sha256,report_sha256:d.report_sha256,figure_notes_sha256:proof.figure_notes_sha256,report:{output:file,figureNotes:report.figureNotes??null},selected:n};
  }
 }
 // Reading a historical proof must not replace the live draft. Keep the two snapshots distinct.
 if(op==='view'||(op==='page'&&args.version)){
  const current=await bridge([lane,'page',job,String(args.page),'saved'],'' ,signal);
  if(current.d?.ok&&current.d.job_id===job&&current.d.source_sha256===source&&current.d.page?.number===args.page)item.receipt.currentRows=current.d;
  else item.receipt.currentUnavailable=true;
 }
 return item;
}
