import assert from 'node:assert/strict';
import {join,dirname} from 'node:path';
import {existsSync,mkdirSync,realpathSync,readFileSync,writeFileSync} from 'node:fs';
import {root,read,wait,sha} from './browser.mjs';

// The CDP browser owns its staging area, never the durable output directory.
// Only the bytes read back from the completed Chrome download are published.
export async function nativeBinaryInput({rpc,profile},file,bytes){
 assert(/^(?:论文-中文版-v\d+(?:-未确认样稿)?(?:-待复核)?\.pdf|offline-input\.bin)$/.test(file));
 const source=join(profile,file);writeFileSync(source,bytes,{flag:'wx'});assert.equal(realpathSync(source),source);
 const {root:doc}=await rpc('DOM.getDocument',{depth:0});
 const {nodeId}=await rpc('DOM.querySelector',{nodeId:doc.nodeId,selector:'#fileInput'});assert(nodeId);
 await rpc('DOM.setFileInputFiles',{nodeId,files:[source]});
}
export async function receiveDownload({page,selected,choice,job,lane,turn,dest,emit}){
 const {js,rpc,profile,downloads}=page;
 const {document,revision,sourceId,receipt}=selected;
 assert(dest==='live');
 const file=`论文-中文版-v${revision}${choice.confirmed?'':'-未确认样稿'}${receipt.status==='review'?'-待复核':''}.pdf`;
 const relative=dest+'/下载/'+file,persistent=join(root,relative);
 const dir=dirname(persistent);if(!existsSync(dir))mkdirSync(dir);assert.equal(realpathSync(dir),dir);assert(!existsSync(persistent));
 const stage=join(profile,'chrome-staging');mkdirSync(stage);assert.equal(realpathSync(stage),stage);
 const raw=join(stage,file);
 await rpc('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:stage,eventsEnabled:true});
 await nativeBinaryInput(page,file,document);await wait(()=>js(`!!vfsResolve('/${file}')?.binary`),120000);
 const vfs=await js(`(async()=>{const b=await vfsGetBinary('/${file}');return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',b)),n=>n.toString(16).padStart(2,'0')).join('')})()`);
 assert.equal(vfs,receipt.pdf_sha256);await js(`openFileViewer('/${file}')`);
 assert(await js(`document.getElementById('fvPath').textContent==='/${file}'&&document.querySelector('#fileViewer.show button[onclick="downloadCurrentFile()"]')?.getClientRects().length>0&&attachedFiles.length===0`));
 await js(`document.querySelector('#fileViewer.show button[onclick="downloadCurrentFile()"]').click()`);
 const info=()=>[...downloads.values()].find(x=>x.file===file);
 try{await wait(()=>info()?.state==='completed'&&existsSync(raw),120000)}
 finally{emit('download_progress',{turn,revision,observed:info()||null,found:existsSync(raw)})}
 const event=info();assert.equal(event.receivedBytes,document.length);assert.equal(realpathSync(raw),raw);
 const downloaded=readFileSync(raw);assert(downloaded.equals(document));
 const folder=`../作业/${lane}/v${revision}/`;
 assert(downloaded.equals(read(folder+receipt.report.output)));assert.equal(sha(read(folder+'report.json')),receipt.report_sha256);
 writeFileSync(persistent,downloaded,{flag:'wx',flush:true});
 const result={turn,job_id:job,revision,selectionSource:choice.via,confirmed:choice.confirmed,tool_call_id:choice.via==='paper_select'?sourceId:null,file:relative,bytes:downloaded.length,sha256:sha(downloaded),vfs,preview_sha256:receipt.preview_sha256,report_sha256:receipt.report_sha256,output:receipt.report.output,status:receipt.status,chromeGuid:event.guid};
 if(receipt.figure_notes_sha256)result.figure_notes_sha256=receipt.figure_notes_sha256;
 emit('download_staged',result);return result;
}

export function verifyAfterClose(result,report,emit){
 assert(report.profileRemoved&&report.serverClosed&&report.processExited);
 const file=join(root,result.file);assert.equal(realpathSync(file),file);
 const disk=readFileSync(file);assert.equal(disk.length,result.bytes);assert.equal(sha(disk),result.sha256);
 emit('download',{...result,postCloseVerified:true,processExited:report.processExited,cdpClosed:report.cdpClosed,profileRemoved:report.profileRemoved});
}
