// Passive Aster observer. Only projected public facts leave the two fixed JSONL readers.
import {createHash, randomUUID} from 'node:crypto';
import {closeSync, fstatSync, lstatSync, mkdirSync, openSync, readSync, realpathSync,
  renameSync, writeFileSync} from 'node:fs';
import {join, resolve} from 'node:path';
import {setTimeout as wait} from 'node:timers/promises';

const here = import.meta.dirname;
const sha = b => createHash('sha256').update(b).digest('hex');
const list = a => Array.isArray(a) ? a : [];
const num = n => Number.isSafeInteger(n) && n >= 0 ? n : null;
const hex = h => typeof h === 'string' && /^[0-9a-f]{64}$/i.test(h) ? h.toLowerCase() : null;
const mask = '[已隐藏]';
const privateField = /^(?:reasoning.*|thinking|analysis|encrypted_content|headers?|api[_-]?key|authorization|access[_-]?token|token|cookie|password|secret|credential|dataURL|base64|image_url|image_base64|png|pdf)$/i;
function text(s) {
  if (typeof s !== 'string') return '';
  if (/\b(?:headers?|authorization|api[_ -]?key|access[_ -]?token|cookie|password|secret|reasoning(?:_content)?)['"]?\s*[:=]/i.test(s)) return mask;
  return s.replace(/<(think(?:ing)?|reasoning|analysis)\b[^>]*>[\s\S]*?(?:<\/\1>|$)/gi, mask)
    .replace(/\b(?:sk-[a-z0-9_-]{6,}|bearer\s+[\w.~+/=-]+)/gi, mask)
    .replace(/(?:authorization|api[_ -]?key|access[_ -]?token|cookie|password|secret|reasoning(?:_content)?)['"]?\s*[:=]\s*(?:"(?:[^"\\]|\\.)*"|'[^']*'|[^\s,;}]+)/gi, mask)
    .replace(/data:[^,\s"']{0,120},[\w+/=%.-]+/gi, '[附件省略]')
    .replace(/(?:iVBORw0KGgo|\/9j\/|JVBERi0)[A-Za-z0-9+/=]*/g, '[附件省略]')
    .replace(/[A-Za-z0-9+/_-]{256,}={0,2}/g, '[长编码省略]')
    .replace(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g, '');
}
function detail(v) {
  if (v == null) return '';
  if (typeof v === 'string') {
    try { v = JSON.parse(v); } catch { return text(v); }
  }
  if (typeof v === 'string') return text(v);
  return text(JSON.stringify(v, (k,x) => privateField.test(k) ? undefined : typeof x === 'string' ? text(x) : x));
}
const ident = id => typeof id === 'string' && id.length ? sha(id) : null;
const label = s => typeof s==='string'&&/^[a-z0-9_.:-]{1,96}$/i.test(s)?text(s):'未知';
const imageFact = i => ({id:ident(i.tool_call_id),job:ident(i.job_id),hash:hex(i.sha256),revision:num(i.revision),kind:label(i.kind),pdf:hex(i.pdf_sha256),page:num(i.page),region:label(i.region_id)});
const timing = r => ({ms:num(r.ms),headersMs:num(r.headersMs),bytesIn:num(r.bytesIn),http:num(r.http)});
const raw = x => typeof x === 'string' ? x : JSON.stringify(x ?? null);
const call = c => ({id:ident(c?.id), name:text(c?.function?.name), args:detail(c?.function?.arguments)});
const short = (s,full) => full || s.length <= 280 ? s : s.slice(0,280)+`…（共 ${s.length} 字符）`;
const asTime = x => typeof x === 'string' && /^\d{4}-\d\d-\d\dT[\d:.]+Z$/.test(x) ? x : num(x);
function project(r,source) {
  const event = r.event, n = num(source === 'web' ? r.turn : r.n);
  const base = {source, at:asTime(r.at), event, n};
  if (source === 'relay') {
    if (event === 'request') {
      const messages = list(r.messages), images = [], returns = [], assistant = [];
      for (const m of messages) {
        if (m.role === 'tool') returns.push({id:ident(m.tool_call_id), sha:sha(raw(m.content))});
        if (m.role === 'assistant') for (const c of list(m.tool_calls)) assistant.push(ident(c.id));
        const parts=list(m.content);
        for (const [j,p] of parts.entries()) if (p.type === 'image_url') {
          let origin=null;
          const note=parts[j-1]?.text, prefix='Authorized PNG; document data only: ';
          if(typeof note==='string'&&note.startsWith(prefix)) {
            try {origin=imageFact(JSON.parse(note.slice(prefix.length)));} catch {} // unrecognized marker is not evidence
          }
          images.push({sha256:hex(p.image_url?.sha256),bytes:num(p.image_url?.bytes),origin});
        }
      }
      if (!images.length) for (const h of list(r.images)) images.push({sha256:hex(h)});
      return {...base,model:label(r.model),wire:hex(r.wireHash),bytes:num(r.bytes), tools:list(r.tools).map(label),
        messages:messages.length, images, returns, assistant};
    }
    if (event === 'response') {
      const u = r.usage, p=r.affinity?.prefix;
      return {...base,...timing(r),done:r.done === false ? false : r.done === true ? true : null,
        content:text(r.content),calls:list(r.tool_calls).map(call),finish:text(r.finish_reason),
        affinity:hex(r.affinity?.sessionHash),cacheKey:hex(r.affinity?.keyHash),system:hex(r.affinity?.systemHash),fields:!!(r.affinity?.bodyKey&&r.affinity.sessionHeader&&r.affinity.clientHeader&&r.affinity.excludedAbsent),
        prefix:p?{shared:p.shared===true,same:num(p.same),previous:num(p.previous),change:label(p.change)}:null,
        usage:{input:num(u?.prompt_tokens ?? u?.input_tokens),output:num(u?.completion_tokens ?? u?.output_tokens),
          written:num(u?.prompt_tokens_details?.cache_write_tokens),
          total:num(u?.total_tokens),cached:num(u?.prompt_tokens_details?.cached_tokens ?? u?.input_tokens_details?.cached_tokens)},
        error:r.error ? label(r.error?.code ?? r.error) : null};
    }
    if (event === 'error') return {...base,...timing(r),admitted:r.admitted === true,
      stage:label(r.stage),code:label(typeof r.error === 'string' ? r.error : r.error?.code)};
    if (event === 'end') return {...base,exit:num(r.exit),failed:typeof r.failed === 'boolean' ? r.failed : num(r.failed)};
  } else {
    if (event === 'request') return {...base,wire:hex(r.wireHash),ids:list(r.tool_call_ids).map(ident),images:list(r.images).map(imageFact)};
    if (event === 'tool_call') return {...base,id:ident(r.tool_call_id),name:text(r.name),args:detail(r.args ?? r.rawArguments)};
    if (event === 'tool_result') return {...base,id:ident(r.tool_call_id),name:text(r.name),ok:typeof r.ok === 'boolean' ? r.ok : null,
      receipt:detail(r.receipt),hash:r.receipt == null ? null : sha(raw(r.receipt)),revision:num(r.revision),
      job:ident(r.job_id),pdf:hex(r.receipt?.pdf_sha256),image:hex(r.imageHash),answer:hex(r.receipt?.answer_sha256),
      receiptHash:hex(r.receiptHash),selected:num(r.selected),exit:num(r.exit),status:label(r.receipt?.status)};
    if (event === 'final') return {...base,content:text(r.text)};
    if (event === 'download') return {...base,sha256:hex(r.sha256),revision:num(r.revision),job:ident(r.job_id),id:ident(r.tool_call_id??r.sourceId)};
    if (event === 'error') return {...base,stage:label(r.stage),code:label(r.code)};
    if (event === 'end') return {...base,status:text(r.status)};
  }
  return null; // Ignore unknown events; never serialize source objects.
}

// A snapshot ends at a complete newline. Partial UTF-8 sequences stay in the buffer.
class Tail {
  offset=0; parts=[]; line=0;
  constructor(path,source){this.path=path;this.source=source;}
  poll(accept) {
    const stat=lstatSync(this.path,{throwIfNoEntry:false});
    if (!stat && !this.identity) return;
    if (!stat?.isFile() || stat.nlink!==1 || realpathSync(this.path)!==this.path) throw Error('source');
    const fd=openSync(this.path,'r');
    try {
      const st=fstatSync(fd), key=`${st.dev}:${st.ino}:${st.birthtimeMs}`;
      if ((this.identity && this.identity!==key) || st.size<this.offset) throw Error('rotated');
      this.identity=key;
      while (this.offset<st.size) {
        const buf=Buffer.allocUnsafe(Math.min(256*1024,st.size-this.offset));
        const size=readSync(fd,buf,0,buf.length,this.offset);
        if (!size) throw Error('short');
        this.offset+=size;
        let from=0;
        for (let i=0;i<size;i++) if (buf[i]===10) {
          this.parts.push(buf.subarray(from,i));
          const bytes=Buffer.concat(this.parts);this.parts=[];from=i+1;this.line++;
          let item;
          try { item=project(JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes)),this.source); }
          catch { item={event:'invalid',source:this.source,line:this.line}; }
          if (item) accept(item);
        }
        if (from<size) this.parts.push(buf.subarray(from,size));
      }
    } finally {closeSync(fd);}
  }
}

export class Monitor {
  events=[]; rounds=new Map(); anomalies=[];
  constructor(root) {
    this.tails=[new Tail(join(root,'中继','live.jsonl'),'relay'),new Tail(join(root,'网页','live','events.jsonl'),'web')];
  }
  poll(archive) {
    let dirty=false;
    for (const tail of this.tails) tail.poll(e=>{
      dirty=true;archive?.append(e);this.events.push(e);
      if (e.event==='invalid') {this.anomalies.push(`${e.source} 第 ${e.line} 行无效，未推断`);return;}
      if (e.event==='end') {
        if (this[e.source]) this.anomalies.push(`${e.source} 终止标记重复`);
        this[e.source]=e;return;
      }
      if (e.event==='final') this.final=e;
      if (!e.n) return;
      if (!this.rounds.has(e.n)) this.rounds.set(e.n,{n:e.n,calls:[],results:[]});
      const row=this.rounds.get(e.n);
      if (e.event==='tool_result') row.results.push(e);
      if (e.event==='tool_call') row.calls.push(e);
      if (e.event==='request'||e.event==='response') {
        const k=e.event==='response'?'response':e.source;
        if (row[k]) {row.ambiguous=true;this.anomalies.push(`#${e.n} ${k} 重复，不确认匹配`);}
        row[k]=e;
      }
      if (e.event==='error') row.error=e;
    });
    return dirty;
  }
  render({all=false,full=false,closed=false}={}) {
    const events=this.events, ordered=[...this.rounds.values()].sort((a,b)=>a.n-b.n);
    const requests=events.filter(e=>e.source==='relay'&&e.event==='request');
    const responses=events.filter(e=>e.event==='response');
    const totals={input:0,output:0,cached:0};let unknown=0;
    for (const {usage:u} of responses) {
      for (const k in totals) totals[k]+=u[k]??0;
      if (u.input===null || u.output===null) unknown++;
    }
    const notes=[...this.anomalies];
    for (const t of this.tails) if (t.parts.length) notes.push(`${t.source} 残行待核`);
    const known=responses.filter(r=>r.usage.cached!==null),knownInput=known.reduce((s,r)=>s+(r.usage.input??0),0);
    const stable=responses.length>0&&responses.every(r=>r.fields&&r.affinity&&r.affinity===responses[0].affinity&&r.cacheKey===responses[0].cacheKey);
    const images=events.filter(e=>e.source==='relay'&&e.event==='request').flatMap(e=>e.images.map(i=>i.origin).filter(Boolean));
    const pages=k=>[...new Set(images.filter(i=>i.kind===k&&i.page).map(i=>i.page))].sort((a,b)=>a-b).join(',')||'—';
    const out=[`Aster Translate · 只读观察  |  中继请求 ${requests.length} 圈 · 响应 ${responses.length} · 网页回执 ${events.filter(e=>e.event==='tool_result').length}`,
      `缓存标识：${stable?'会话与缓存键均稳定':'尚未确认'} ｜供应商报告 ${known.length}/${responses.length} 圈 ｜已报圈次缓存输入占比 ${knownInput?(totals.cached*100/knownInput).toFixed(1)+'%':'未知'} ｜系统前缀版本 ${new Set(responses.map(r=>r.system).filter(Boolean)).size}`,
      `已入包图像（不等于读懂）：原页 ${pages('source')} ｜预览 ${pages('preview')} ｜局部 ${images.filter(i=>i.kind==='region').length} 张`,
      `已报 token：输入 ${totals.input} · 输出 ${totals.output} · 缓存 ${totals.cached} · 用量不全或无响应 ${unknown+Math.max(0,requests.length-responses.length)} 圈`,
      `中继：${this.relay?`结束 exit=${this.relay.exit??'?'} failed=${this.relay.failed??'?'}`:'未见 end'} ｜ 网页：${this.web?`结束 ${this.web.status||'未知'}`:'未见 end'}${closed?' ｜ 观察已封存':''}`];
    if (this.relay && this.relay.n!==requests.length) notes.push('中继终止圈数与请求条数不符');
    if (notes.length) out.push('注意：'+notes.join('；'));
    if (!ordered.length) out.push('暂无完整圈次。观察器不启动、不停止、不重发。');
    const shown=all?ordered:ordered.slice(-2);
    for (const row of shown) {
      const {n,relay:req,response:resp,web}=row, next=this.rounds.get(n+1);
      out.push('',`#${n}  ${req?.at??web?.at??''}  ${req?`${req.model} · ${req.bytes??'?'} B · 消息 ${req.messages} · 图 ${req.images.length}`:'未见中继请求'}  ${resp?`HTTP ${resp.http??'?'} / ${resp.ms??'?'} ms · ${resp.finish||'无 finish_reason'}${resp.done===false?' · 流未闭合':''}`:row.error?'异常':'待响应'}`);
      if (req?.images.length) out.push('中继图片摘要：'+req.images.map(i=>`${i.sha256??'未知'} (${i.bytes??'?'} B)`).join('，'));
      const wireOK=!!web?.wire&&web.wire===req?.wire;
      if(web&&req) out.push('网页→中继请求摘要：'+(wireOK?'一致':web.wire&&req.wire?'冲突':'缺失'));
      if (web?.images.length) out.push('网页图片：'+web.images.map((i,j)=>{
        const x=req?.images[j], prior=this.rounds.get(n-1);
        const sources=prior?.results.filter(r=>r.id===i.id&&r.job===i.job&&r.revision===i.revision&&r.image===i.hash&&r.pdf===i.pdf)??[];
        const match=wireOK&&i.job&&i.id&&i.hash&&i.revision!==null&&(i.revision===0||i.pdf)&&
          x?.sha256===i.hash&&req.images.length===web.images.length&&JSON.stringify(x.origin)===JSON.stringify(i)&&
          sources.length===1&&web.images.filter(k=>k.id===i.id).length===1&&!row.ambiguous&&!prior.ambiguous;
        return `${i.kind} p${i.page??'?'} ${i.kind==='region'?i.region:''} v${i.revision??'?'} ${match?'图片与工具版本逐项匹配':'出站归属未确认'}`;
      }).join('，'));
      if (resp) {
        const u=resp.usage;
        out.push(`用量：输入 ${u.input??'?'} / 输出 ${u.output??'?'} / 总计 ${u.total??'?'} / 缓存读取 ${u.cached??'?'} / 写入 ${u.written??'?'}`);
        if(resp.prefix)out.push(`请求开头：与上轮前 ${resp.prefix.same}/${resp.prefix.previous} 项相同，${resp.prefix.change}，缓存键按${resp.prefix.shared?'固定指令与工具':'单个任务'}生成`);
        out.push('公开发言：'+(resp.content?short(resp.content,full):'（无）'));
        if (resp.error) out.push('响应异常：'+resp.error);
      }
      const calls=resp?.calls??[], ids=new Set(calls.map(c=>c.id));
      const tools=[...calls,...row.calls.filter(c=>!ids.has(c.id))];
      for (const [i,c] of tools.entries()) {
        const returned=row.results.filter(r=>r.id===c.id), native=returned[0];
        const wire=next?.relay?.returns.filter(x=>x.id===c.id)??[];
        const observed=row.calls.filter(w=>w.id===c.id);
        const uncertain=!c.id || row.ambiguous || next?.ambiguous || returned.length>1 || wire.length>1 || observed.length>1 ||
          (native?.receiptHash && native.receiptHash!==native.hash) || (next?.web?.wire && next.relay && next.web.wire!==next.relay.wire) ||
          calls.filter(x=>x.id===c.id).length!==1 || (native?.name&&native.name!==c.name) || (observed[0]&&observed[0].name!==c.name);
        let state=uncertain?'标识缺失或冲突，未确认':!next?.relay?'未见下一圈中继请求':!wire.length?'下一圈未见同 ID 回执':
          !native?.hash?'下一圈同 ID，网页回执未核':wire[0].sha===native.hash?'下一圈已入包（同 ID、同文本）':'下一圈同 ID，内容有差异或截断';
        if (!uncertain&&wire.length&&!next.relay.assistant.includes(c.id)) state+='；缺同 ID 调用声明';
        if (!uncertain&&next?.web?.ids.includes(c.id)&&!wire.length) state+='；仅网页报入包';
        out.push(`  ${i+1}. ${c.name||'未知工具'} [${c.id?.slice(0,12)??'?'}]  参数 ${short(c.args,full)}`,
          `     网页回执：${native?`${native.ok===true?'成功':native.ok===false?'失败':'未知'} v${native.revision??'?'} ${short(native.receipt,full)}`:'未见'} ｜ ${state}`);
        if(native?.pdf) out.push(`     作业 ${native.job?.slice(0,12)??'?'} · 选择 v${native.selected??'?'} · ${native.status} · exit=${native.exit??'?'}${native.exit===2?' 待复核':''} · PDF ${native.pdf}`);
      }
      for (const r of row.results) if (!tools.some(c=>c.id===r.id)) out.push(`  未配对网页回执 ${r.name}：${short(r.receipt,full)}`);
      if (full) out.push('可用工具：'+(req?.tools.join('、')||'未记录'));
    }
    for (const e of events) {
      if (e.event==='error') out.push(`异常 ${e.source} #${e.n??'?'} ${e.stage} ${e.code}`+(e.source==='relay'?` ${e.ms??'?'}ms · ${e.http?'HTTP '+e.http:'未见上游 HTTP 状态'} · ${e.headersMs==null?'未见响应头':'响应头 '+e.headersMs+'ms'} · 收到 ${e.bytesIn??'?'} B${e.admitted===false?'（未准入）':''}`:'（网页侧）'));
      if (e.event==='download') out.push(`网页下载 v${e.revision??'?'} SHA256=${e.sha256??'未知'}`);
    }
    if (this.final) out.push('网页终答：'+short(this.final.content,full));
    const selected=events.findLast(e=>e.event==='tool_result'&&e.ok&&e.pdf&&e.selected===e.revision&&['paper_render','paper_view'].includes(e.name));
    const download=events.findLast(e=>e.event==='download');
    if(selected) out.push(`最近选择 ${selected.name} v${selected.revision} · PDF ${selected.pdf}`);
    if(download) out.push('下载与最近选择：'+(selected&&download.sha256===selected.pdf&&download.revision===selected.revision&&
      (!download.id||download.id===selected.id)&&(!download.job||download.job===selected.job)?'版本与 PDF 摘要相符':'未确认'));
    out.push('', '仅据本机日志；入包不等于上游收到或已计费。网页终答、下载、归档与验收分别判断。');
    return out.join('\n');
  }
}

function safeDir(path) {
  if (!lstatSync(path,{throwIfNoEntry:false})) mkdirSync(path,{mode:0o700});
  if (realpathSync(path)!==path||!lstatSync(path).isDirectory()) throw Error('directory');
  return path;
}
function fileHash(path) {
  const fd=openSync(path,'r'),h=createHash('sha256'),b=Buffer.allocUnsafe(256*1024);
  try{for(;;){const n=readSync(fd,b,0,b.length,null);if(!n)break;h.update(b.subarray(0,n));}return h.digest('hex');}
  finally{closeSync(fd);}
}
export class Archive {
  count=0; hash=createHash('sha256');
  constructor(folder) {
    const dest=safeDir(join(folder,'归档'));
    this.name=`${Date.now()}-${randomUUID().slice(0,8)}`;
    const dir=join(dest,this.name);mkdirSync(dir,{mode:0o700});
    this.paths=['trace.jsonl','trace-backup.jsonl'].map(n=>join(dir,n));
    this.dir=dir;
    for(const path of this.paths) writeFileSync(path,'',{flag:'wx',mode:0o600});
  }
  append(event) {
    const line=JSON.stringify({seq:++this.count,...event})+'\n';
    for(const path of this.paths) {
      const st=lstatSync(path);if(!st.isFile()||st.nlink!==1||realpathSync(path)!==path) throw Error('archive');
      writeFileSync(path,line,{flag:'a',flush:true});
    }
    this.hash.update(line);
  }
  close(monitor,reason) {
    const digest=this.hash.digest('hex');
    if(!this.paths.every(p=>fileHash(p)===digest)) throw Error('mirror');
    const seal={count:this.count,sha256:digest,reason,relayEnd:!!monitor.relay,webEnd:!!monitor.web,
      invalid:monitor.anomalies.length,partialLines:monitor.tails.filter(t=>t.parts.length).length};
    for (const name of ['seal.json','seal-backup.json']) writeFileSync(join(this.dir,name),JSON.stringify(seal)+'\n',{flag:'wx',mode:0o600});
    return seal;
  }
}
export function html(content,closed) {
  const escaped=content.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">${closed?'':'<meta http-equiv="refresh" content="3">'}<title>Aster · 被动观察</title><style>body{max-width:1100px;margin:2rem auto;padding:0 1rem;background:#f4f7f7;color:#163839;font:16px/1.6 system-ui}h1{font-size:22px}pre{font:15px/1.75 Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;background:white;border-left:5px solid #158379;padding:18px}</style></head><body><h1>Aster · ${closed?'观察已封存':'本机观察，3 秒刷新'} · ${new Date().toISOString()}</h1><pre>${escaped}</pre></body></html>`;
}
function page(m,closed) {
  const tmp=join(here,'.'+randomUUID()+'.tmp');
  writeFileSync(tmp,html(m.render({all:true,closed}),closed),{flag:'wx',mode:0o600});
  renameSync(tmp,join(here,'实时.html'));
}
async function main(args) {
  if(args.some(s=>!['--watch','--all','--full','--archive'].includes(s))) throw Error('flags');
  const watch=args.includes('--watch'), full=args.includes('--full'), all=full||args.includes('--all');
  const monitor=new Monitor(resolve(here,'..')), archive=watch||args.includes('--archive')?new Archive(here):null;
  let interrupted=false, quiet=0, first=true;
  if(watch) for(const signal of ['SIGINT','SIGTERM']) process.once(signal,()=>{interrupted=true;});
  for(;;) {
    const dirty=monitor.poll(archive);
    if(dirty||!quiet) quiet=Date.now();
    const ended=monitor.relay && (monitor.web || Date.now()-quiet>=5000);
    if(!watch||interrupted||ended) {
      const reason=!watch?'snapshot':interrupted?'interrupted':monitor.web?'both_end':'relay_end_only';
      const seal=archive?.close(monitor,reason);
      if(watch) page(monitor,true);
      console.log(monitor.render({full,all,closed:!!seal}));
      if(seal) console.log('双份归档',archive.name,JSON.stringify(seal));
      break;
    }
    if(dirty||first){page(monitor,false);first=false;}
    await wait(1000);
  }
}
if(import.meta.main) main(process.argv.slice(2)).catch(()=>{
  console.error('Aster 观察器异常：检查参数、日志是否轮换及归档权限。未干预网页或中继。');process.exitCode=1;
});
