// Per-version transport state, not a claim about comprehension or quality.
export function coverage(job,pages){
 const records=new Map(),seen=new Map();
 const id=i=>i.job_id+':'+i.revision+':'+i.pdf_sha256;
 function remember(map,images){for(const i of images){
  if(i.kind!=='preview'||i.job_id!==job||!i.pdf_sha256||!Number.isInteger(i.page)||i.page<1||i.page>pages)continue;
  const k=id(i),m=map.get(k)||new Map(),prev=m.get(i.page);
  if(prev&&prev.sha!==i.sha256)throw Error('preview_changed_without_new_version');
  m.set(i.page,{sha:i.sha256,count:(prev?.count??0)+1});map.set(k,m);
 }}
 function visits(images,turn,lastSave,commit){
  const batch=new Map(),repeat=[];
  for(const i of images){
   if(i.job_id!==job||!i.sha256)continue;
   const old=batch.get(i.sha256)||seen.get(i.sha256);
   const curr={count:(old?.count||0)+1,turn,save:lastSave,kind:i.kind,version:i.revision,page:i.page,region:i.region_id};
   if(old)repeat.push({...curr,tool_call_id:i.tool_call_id,sha256:i.sha256,previousTurn:old.turn,previousVersion:old.version,previousPage:old.page,newSave:lastSave>old.save});
   batch.set(i.sha256,curr);
  }
  if(commit)for(const [hash,value] of batch)seen.set(hash,value);
  return repeat;
 }
 return {delivered(images,turn,lastSave){remember(records,images);visits(images,turn,lastSave,true)},describe(selected,lastSave,images,{turn,progress={},hurry=[]}={}){
  const repeat=visits(images,turn,lastSave,false),v=selected?.revision??progress.latestVersion;
  if(!v&&!lastSave&&!progress.lastSaveOutcome&&!repeat.length&&!hurry.length)return null;
  const r=selected?.receipt||{pdf_sha256:progress.latestPDF,revision:progress.latestRenderSave,status:progress.latestStatus};
  const key=id({job_id:job,revision:v,pdf_sha256:r.pdf_sha256});
  const prior=records.get(key)||new Map(),next=new Map([[key,new Map(prior)]]);remember(next,images);
  const shown=next.get(key),missing=Array.from({length:pages},(_,i)=>i+1).filter(p=>!shown.has(p));
  const duplicates=[...shown.values()].reduce((a,x)=>a+x.count-1,0),stale=Number.isInteger(r.revision)&&lastSave>r.revision;
  const report={version:v??null,pdf:r.pdf_sha256,previouslySent:prior.size,includingNow:shown.size,pages,missing,duplicates,stale,repeat,lastSave,selected:progress.selected?.version??null};
  const lines=['[本机投递与稿件事实，不代表已读或质量判断]'];
  if(hurry.length)lines.push(`本次有用户催交 ${hurry.map(n=>'#'+n).join('、')}，请结合最新要求考虑交付。`);
  if(v){
   const gap=missing.length?'未投递页：'+missing.slice(0,16).join('、')+(missing.length>16?` 等共 ${missing.length} 页`:''):'本版预览均已投递';
   lines.push(`v${v}（${r.status||'状态未知'}，渲染基于 r${r.revision??'?'}）：含本次已投 ${shown.size}/${pages} 页，重复 ${duplicates} 次。${gap}。当前保存 r${lastSave}${stale?'，有较新保存未纳入此版。':'。'}`);
  }else lines.push(`工作稿 r${lastSave}，尚无已知可选 PDF。`);
  const outcome=progress.lastSaveOutcome;
  if(outcome){
   const change=outcome.observed;
   const compared=change?`，与已见内容比较：不同 ${change.different}、原值 ${change.same}、回到旧值 ${change.returnedToEarlier}、未知 ${change.unknown}`:'';
   lines.push(`最近提交（第${outcome.page}页）：保存 ${outcome.saved}、未保存 ${outcome.rejected}${compared}。保存序号不等于实改。`);
  }
  if(repeat.length){
   const describe=x=>`${x.kind==='preview'?'v'+x.version+'预览':x.kind==='region'?'区域'+x.region:'原图'}第${x.page}页（第${x.count}次；上次#${x.previousTurn}${x.previousVersion!==x.version?'，跨版本':''}；${x.newSave?'其后有保存':'其后无新保存'}）`;
   lines.push(`本批 ${repeat.length} 张与先前 PNG 字节相同：${repeat.slice(0,8).map(describe).join('、')}${repeat.length>8?'等':''}。同图不等于文件相同，弹注也可能不在图上显示。`);
  }
  if(progress.latestVersion)lines.push(`最新 v${progress.latestVersion}，${progress.selected?'已选 v'+progress.selected.version:'未选稿'}。如已足够，可直接终答，独立一行写“交付版本：vN”指定实际版本；已有选稿时可直接终答。无需重复取图来触发下载。`);
  else if(lastSave)lines.push('已有保存，可用 paper_render 生成样稿。');
  return {report,text:lines.join('\n')};
 }};
}
