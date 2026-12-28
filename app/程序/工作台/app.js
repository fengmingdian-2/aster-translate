(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const text = (id, value) => { const t = String(value ?? ''); if ($(id).textContent !== t) $(id).textContent = t; };
  const show = (id, visible) => { $(id).hidden = !visible; };
  const count = n => Number.isFinite(n) ? n.toLocaleString('zh-CN') : '—';
  const phases = {
    idle: ['待开始','muted'], preparing: ['正在准备','busy'], running: ['翻译中','busy'],
    reviewing: ['等你复核','warn'], confirming: ['正在交付','busy'],
    stopping: ['正在停止','warn'], completed: ['已完成','ok'], failed: ['运行出错','error'],
    stopped: ['已停止','warn'], review: ['待复核','warn'], draft: ['未确认样稿','warn']
  };
  const roles = new Set(['request','usage','save','render','select','download','error','warning','end','tool','result']);
  const modelPattern = /^[A-Za-z0-9_.:/+\-]{1,180}$/;
  let saving = false;
  let state = {phase:'idle'}, online = false, closed = false, pending = '', file = null;
  let timer, pollVersion = 0, lastLog = '', lastId, stopId = null, opening = null, loading = false;
  let lastBase = $('base').value;
  let resumed=null, sending=false,previousChat='';
  const active = () => Boolean(state.active || ['preparing','running','reviewing','confirming','stopping'].includes(state.phase));
  const external = () => Boolean(state.external && active());
  const ready = () => online && !closed && !pending && !opening && !active() && !loading && !saving;
  const canTalk = () => online && !closed && !pending && !opening && ['running','reviewing'].includes(state.phase) && state.canChat!==false && !external() && !!state.id && stopId!==state.id;
  const styleCount = () => text('styleCount',`${Array.from($('styleText').value).length} / 1000`);
  const nearChatEnd = () => {const box=$('messages');return box.scrollHeight-box.scrollTop-box.clientHeight<28};
  function scrollChat(){const box=$('messages');box.scrollTop=box.scrollHeight;show('chatLatest',false)}
  function chatFeedback(message='',error=false){describe('chatFeedback',message,error);show('chatFeedback',!!message)}
  function mask(value) {
    let s = String(value ?? '');
    if ($('key').value.trim()) s = s.replaceAll($('key').value.trim(),'[已隐藏]');
    return s.replace(/(?:Bearer\s+|sk-)[^\s"',，。]+/gi,'[已隐藏]');
  }
  function notice(message = '') { text('notice',mask(message)); show('notice',!!message); }
  function describe(id, message, error = false) { text(id,mask(message)); $(id).classList.toggle('error',error); }
  function hideKey() {
    $('key').type = 'password'; $('reveal').setAttribute('aria-pressed','false');
    $('reveal').title = '显示密钥'; $('reveal').setAttribute('aria-label','显示密钥');
  }
  function clearKey() { hideKey(); $('key').value = ''; }
  function baseURL() {
    const v = $('base').value.trim();
    if (!/^https:\/\/[^/]/i.test(v) || /[\s?#\\@]/.test(v)) return null;
    try {
      const u = new URL(v);
      if (u.username || u.password || u.protocol !== 'https:') return null;
      if (/\/(?:models|responses|chat\/completions)\/*$/i.test(u.pathname)) return null;
      return u.origin + u.pathname.replace(/\/+$/,'');
    } catch { return null; }
  }
  function validate(withFile) {
    const key = $('key').value.trim(), model = $('model').value.trim();
    if (!$('base').value.trim()) return '请先填写模型服务的 API 地址、密钥和模型名称。';
    if (!baseURL()) return '请填写 HTTPS 基址，不含具体接口、凭据或参数。';
    if (!/^[\x21-\x7e]+$/.test(key)) return '请填写有效的 API Key，检查是否含空格或换行。';
    if (!withFile) return '';
    if (!modelPattern.test(model)) return '请填写服务商提供的模型名称，或读取列表后选择（最多 180 个字符）。';
    if (!file&&!resumed) return '请选择一份待翻译的 PDF，或从历史任务继续。';
    return '';
  }
  function controls() {
    const running = active(), enabled = ready(), ro = external();
    $('settings').disabled = !enabled; $('drop').disabled = !enabled; $('pdf').disabled = !enabled;
    $('styleText').disabled=!enabled;$('fresh').disabled=!enabled;
    const talking=canTalk(),hasChat=!!state.chat?.length;
    styleCount();
    show('talk',talking||hasChat||(!ro&&running));show('compose',talking);show('talkHint',talking);
    show('chatEmpty',talking&&!hasChat);show('messages',hasChat);
    text('talkTitle',running?'与翻译员对话':'本次对话记录');
    const reviewing=state.phase==='reviewing'&&online&&!closed&&!ro&&stopId!==state.id;
    text('talkStatus',closed?'服务已关闭':!online?'连接中断':reviewing?'等你复核 · 可以继续修改':talking?'翻译中 · 可以随时提问':state.phase==='preparing'?'翻译开始后可以提问':running?'正在结束':'对话已结束');
    const reviewVersion=Number.isSafeInteger(state.reviewVersion)&&state.versions?.includes(state.reviewVersion);
    show('reviewActions',Boolean(reviewing&&reviewVersion));
    show('reviewHelp',reviewing);
    text('reviewHelp',reviewVersion?'可以先下载样稿，再在下方发送修改要求。等待你的决定期间不会请求模型。':'可以在下方补充要求。等待你的消息期间不会请求模型。');
    show('reviewPdf',Boolean(reviewing&&reviewVersion));
    if(reviewing&&reviewVersion){
      $('reviewPdf').href=`./proof?id=${encodeURIComponent(state.id)}&v=${state.reviewVersion}`;
      text('reviewPdf',`下载待复核稿 v${state.reviewVersion}`);
    }else $('reviewPdf').removeAttribute('href');
    show('confirmReview',Boolean(reviewing&&reviewVersion));
    $('confirmReview').disabled=!reviewing||!state.canConfirmReview||sending||Boolean(pending);
    text('sendNote',sending?'发送中…':'发送');
    $('sendNote').disabled=sending||!talking||!$('say').value.trim();
    $('start').disabled = !enabled || !!validate(true);
    $('stop').disabled = !online || !running || ro || !state.id || ['stopping','confirming'].includes(state.phase) || !!pending || stopId === state.id;
    const canOpen=Boolean(online&&!closed&&state.outputPath&&!opening);
    $('openOutput').disabled=$('openJobs').disabled=!canOpen;
    $('openOutput').title=state.outputPath||'新功能需重启本机工作台，当前任务不受影响';
    show('folderInfo',Boolean(state.outputPath&&state.id));
    text('outputLabel',state.outputLabel);text('outputPath',state.id?state.outputPath:'');
    $('openJobs').title=state.jobsPath||'';
    $('shutdown').disabled = !online || closed || !!pending || !!opening || running || loading || saving;
    show('stop', !ro); show('start',!ro); show('readOnly',ro);
    show('setupDoc', !running && !opening); show('activeDoc',running || !!opening);
    text('startText',pending==='start' || opening?'正在提交…':resumed?'继续翻译':'开始翻译');
    const target=baseURL();
    show('cacheOptions', ['https://cnmoai.com','https://cnmoai.com/v1'].includes(target)
      && $('protocol').value==='responses' && ['gpt-6.2-sol','gpt-6.3-astra'].includes($('model').value.trim()));
    text('destination',target ? target+(new URL(target).pathname==='/'?'/v1':'')+($('protocol').value==='responses'?'/responses':'/chat/completions') : '你选择的模型服务');
    if (closed) describe('actionNote','本机服务已关闭。再次使用请重新打开启动器。');
    else if (!online) describe('actionNote','待本机服务连接后可操作。');
    else if (ro) describe('actionNote','这是桌面端启动的任务，请回到桌面端操作。');
    else if (pending==='start' || opening) describe('actionNote','正在提交至本机，请勿重复启动。');
    else if (running) describe('actionNote',state.phase==='stopping'||stopId===state.id?'已请求停止，正在等待任务退出。':state.message || '可随时停止。关闭网页不等于停止任务。');
    else if (loading) describe('actionNote','正在读取模型列表…');
    else describe('actionNote',validate(true) || '已就绪。点击开始后将调用所选模型。');
  }
  async function api(path, options = {}, timeout = 12000) {
    const ctrl = new AbortController();
    const cancel = setTimeout(() => ctrl.abort(),timeout);
    try {
      const response = await fetch('./api/'+path, {cache:'no-store',redirect:'error',mode:'same-origin',referrerPolicy:'same-origin',signal:ctrl.signal,...options});
      const data = await response.json();
      if (!response.ok || data.error) throw new Error(mask(data.error || `本机服务返回 ${response.status}`));
      return data;
    } catch (e) {
      if (e instanceof TypeError || e instanceof SyntaxError || e.name==='AbortError') throw new Error('本机服务未及时返回有效结果，请查看连接与任务状态。');
      throw e;
    } finally { clearTimeout(cancel); }
  }
  const send = (route,body,timeout) => api(route,{method:'POST',headers:{'X-PIT':'1','Content-Type':'application/json'},body:JSON.stringify(body)},timeout);
  function link(name, enabled) {
    const el=$(name), available=Boolean(online && !closed && enabled && state.id);
    if (available) el.setAttribute('href','./'+name+'?id='+encodeURIComponent(state.id));
    else el.removeAttribute('href');
    el.setAttribute('aria-disabled',String(!available));
    if(name!=='markdown') el.hidden=!available;
  }
  function versionLinks(panel,row,history=false) {
    const versions=(row.versions||[]).filter(v=>Number.isSafeInteger(v)&&v>0);
    const figures=new Set(row.figureVersions||[]);
    const key=JSON.stringify([row.id,versions,[...figures],row.deliveryVersion,history&&row.revision]);
    if(panel.dataset.key===key)return;
    const old=panel.dataset.job===row.id?Number(panel.querySelector('select')?.value):null;
    panel.replaceChildren();panel.dataset.key=key;panel.dataset.job=row.id;
    panel.hidden=!row.id||(!versions.length&&!(history&&row.revision));
    if(panel.hidden)return;
    function add(label){
      const a=document.createElement('a');a.download='';a.textContent=label;panel.append(a);return a;
    }
    const id=encodeURIComponent(row.id);
    if(history&&row.revision)add('导出工作稿 .md').href=`./history-md?id=${id}`;
    if(!versions.length)return;
    const select=document.createElement('select');select.setAttribute('aria-label','选择排版样稿版本');
    for(const v of versions)select.add(new Option(`v${v}${v===row.deliveryVersion?' · 交付版':''}`,String(v)));
    const initial=versions.includes(row.deliveryVersion)?row.deliveryVersion:versions[0];
    select.value=String(versions.includes(old)&&panel.dataset.picked==='yes'?old:initial);
    panel.dataset.picked=versions.includes(old)?panel.dataset.picked||'no':'no';
    panel.append(select);
    const pdf=add('下载样稿 PDF'),notes=add('双语图签清单 .md');
    function update(){
      const v=Number(select.value);pdf.href=`./proof?id=${id}&v=${v}`;
      notes.hidden=!figures.has(v);
      if(notes.hidden)notes.removeAttribute('href');else notes.href=`./figure-notes?id=${id}&v=${v}`;
    }
    select.onchange=()=>{panel.dataset.picked='yes';update()};update();
  }
  const atEnd=()=> $('log').scrollHeight-$('log').scrollTop-$('log').clientHeight<22;
  function scrollEnd(){ $('log').scrollTop=$('log').scrollHeight;show('latest',false); }
  function renderLog() {
    const list=(Array.isArray(state.entries)?state.entries:[]).filter(e=>e&&roles.has(e.kind)&&e.text&&!['request','usage','tool'].includes(e.kind));
    const action=list.slice().reverse().find(e=>!['request','usage','end'].includes(e.kind)) || list.at(-1);
    text('latestAction',action ? `最近动作 · ${mask(action.text)}` : '');show('latestAction',!!action);
    const serial=JSON.stringify([state.id,list]);
    if(serial===lastLog)return;
    const log=$('log'), follow=atEnd() || lastId!==state.id;
    const top=log.scrollTop;lastId=state.id;lastLog=serial;
    show('emptyLog',!list.length);show('log',list.length>0);
    const batch=document.createDocumentFragment();
    for(const e of list.slice(-100)){
      const li=document.createElement('li');li.className=e.kind;
      const time=document.createElement('time');time.textContent=String(e.time??'').slice(-8);
      const turn=document.createElement('span');turn.className='round';turn.textContent=({save:'保存',render:'排版',select:'选稿',download:'完成',warning:'提示',error:'异常',end:'结束',result:'处理'})[e.kind]||'';
      const value=document.createElement('span');value.textContent=mask(e.text);
      li.append(time,turn,value);batch.append(li);
    }
    log.replaceChildren(batch);
    if(follow)scrollEnd();else{log.scrollTop=top;show('latest',!!list.length&&!atEnd())}
  }
  let cacheStamp='';
  function renderCache(hasTask) {
    const c=state.cacheLast;
    text('cacheMiss',hasTask?count(state.cacheMiss):'—');
    show('cacheDetails',Boolean(hasTask&&c));
    if(!hasTask||!c)return;
    const stamp=JSON.stringify([state.id,state.responses,c]);
    if(cacheStamp===stamp)return;
    cacheStamp=stamp;
    const summary=c.read==null?'供应商未报告缓存':c.read===0?'缓存读取为 0':`读取 ${count(c.read)} / ${count(c.total)}`;
    text('cacheSummary',`上轮${summary} · 已报告 ${state.cacheReported}/${state.responses} 轮 · 查看明细`);
    const same=c.previous>0?`与上轮开头相同的消息共 ${c.same} 项，${c.change}。`:'';
    const mode=c.shared?'复用固定指令与工具的缓存键':'每篇独立缓存键';
    const written=c.write==null?'未报告':count(c.write);
    text('cacheInfo',`${mode}。上轮缓存写入 ${written}。${same}比例只统计报告了缓存的请求。相同消息数无法推算实际计费。`);
    const rows=document.createDocumentFragment();
    for(const e of (state.entries||[]).filter(e=>e.kind==='usage').slice(-10).reverse()){
      const row=document.createElement('li');row.textContent=`第 ${e.turn} 轮 · ${e.text}`;rows.append(row);
    }
    $('cacheRows').replaceChildren(rows);
  }
  function render() {
    const p=state.phase, [label,tone]=phases[p]||['状态未知','warn'];
    text('connection',closed?'服务已关闭':online?'本机服务在线':'连接中断');
    $('connection').dataset.tone=closed?'muted':online?'ok':'error';
    text('phase',closed?'已关闭':!online?'状态未更新':opening?'正在提交':label);
    $('phase').dataset.tone=online?tone:'muted';
    const hasTask=!!state.id && p!=='idle';
    text('activeFile',opening?.name||state.filename||'正在处理 PDF');
    text('activeModel',[state.model,state.protocol==='chat'?'Chat Completions':state.protocol==='responses'?'Responses':''].filter(Boolean).join(' · '));
    link('markdown',state.canMarkdown);link('download',state.canDownload);link('notes',state.canNotes);
    versionLinks($('proofLinks'),online&&!closed&&hasTask&&!state.external?state:{});
    show('result',hasTask && (!active() || state.canDownload || state.canNotes));
    $('result').dataset.tone=tone;
    text('resultTitle',`${label} · ${state.filename||'本次任务'}`);
    text('resultText',mask(state.message || (state.canDownload?'请下载后核对版面与内容。':'当前没有可下载的文件。')));
    text('download',saving?'正在另存…':p==='draft'?'下载样稿':p==='review'?'下载待复核稿':'下载 PDF');
    const versions=[['工作稿 r',state.currentRevision],['最新排版 v',state.latestVersion],['选定版本 v',state.selectedVersion]].filter(([,n])=>n>0).map(([tag,n])=>tag+n);
    text('versions',versions.join(' · '));show('versions',versions.length>0);
    text('originLabel',!hasTask?'':active()?`本次任务 · ${state.model||''}`:'上次任务');
    for(const k of ['turns','input','output','cached'])text(k,hasTask?count(state[k]):'—');
    text('rate',hasTask&&Number.isFinite(state.cacheRate)?state.cacheRate.toFixed(1)+'%':'');
    renderCache(hasTask);
    const save=state.lastSave;
    const latest=save?.saved>0?`最近保存 · 第 ${save.page} 页，${save.saved} 项${save.revised>0?'，修改 '+save.revised+' 项':''}${save.revision?' · r'+save.revision:''}`:'';
    const line=[latest,active()?versions.join(' · '):''].filter(Boolean).join('　');
    text('recent',line);show('recent',hasTask && !!line);
    text('emptyText',hasTask?'等待本次任务的处理结果。':'在此查看实际处理的页面、保存的修改和排版结果。首次保存后可导出 .md。');
    const msgs=Array.isArray(state.chat)?state.chat:[],serial=JSON.stringify([state.id,msgs]);
    controls();
    if(serial!==previousChat){
      const panel=$('messages'),follow=nearChatEnd()||lastId!==state.id;
      previousChat=serial;
      for(const [i,m] of msgs.entries()){
        const mine=m.role==='user',unsent=mine&&/未发出|未能|未确认/.test(m.status||'');
        const title=mine?`我 · ${m.status||'已提交'}`:m.status==='最终答复'?'翻译员 · 最终答复':'翻译员';
        let row=panel.children[i];
        if(!row){row=document.createElement('article');row.append(document.createElement('strong'),document.createElement('p'));panel.append(row)}
        row.className=mine?(unsent?'user unsent':'user'):'translator';
        if(row.firstChild.textContent!==title)row.firstChild.textContent=title;
        const body=mask(m.text);if(row.lastChild.textContent!==body)row.lastChild.textContent=body;
      }
      while(panel.children.length>msgs.length)panel.lastElementChild.remove();
      if(follow)scrollChat();else show('chatLatest',!!msgs.length&&!nearChatEnd());
    }
    renderLog();
  }
  async function refresh() {
    if(closed)return;
    clearTimeout(timer);const version=++pollVersion;
    try {
      const updated=await api('status');if(version!==pollVersion||closed)return;
      if(!Object.hasOwn(phases,updated.phase))throw new Error('状态异常');
      if(!online)notice();online=true;
      if(opening && (updated.id===opening.id || updated.active))opening=null;
      if(updated.active&&!active()){clearKey();}
      if(updated.id!==state.id || !updated.active)stopId=null;
      if(updated.id!==state.id){show('saveMessage',false);$('say').value='';chatFeedback()}
      state=updated;
    } catch {
      if(version!==pollVersion||closed)return;
      online=false;notice('暂时无法连接本机服务，正在重新获取状态。任务可能仍在运行，请勿重复启动。');
    }
    render();timer=setTimeout(refresh,active()||opening?1100:3200);
  }
  function pick(files) {
    if(!ready()||!files?.length)return;
    const picked=Array.from(files); // FileList is live: snapshot it before clearing the input.
    $('pdf').value='';
    const f=picked[0];
    const problem=picked.length!==1?'每次只能选择一份 PDF。':!f?.name||!/\.pdf$/i.test(f.name)?'请选择扩展名为 .pdf 的文件。':!f.size?'文件为空，请确认文件已下载到本机。':f.size>128*1024*1024?'文件超过 128 MiB。':'';
    text('fileIssue',problem);show('fileIssue',!!problem);
    if(problem){file=null;text('filename','请重新选择 PDF');text('pdfHint',problem);text('choose','浏览文件');controls();return}
    file=f;resumed=null;show('resumeCard',false);show('drop',true);notice();
    text('filename',f.name);text('pdfHint',`${(f.size/1048576).toFixed(2)} MiB · 已选中，尚未发送`);text('choose','更换文件');controls();
  }
  $('drop').onclick=()=>$('pdf').click();$('pdf').onchange=e=>pick(e.target.files);
  document.addEventListener('dragover',e=>e.preventDefault());document.addEventListener('drop',e=>e.preventDefault());
  $('drop').ondragover=e=>{e.preventDefault();if(ready())$('drop').classList.add('over')};
  $('drop').ondragleave=()=>$('drop').classList.remove('over');
  $('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('over');pick(e.dataTransfer.files)};
  $('reveal').onclick=()=>{
    if($('key').type==='text'){hideKey();return}
    $('key').type='text';$('reveal').setAttribute('aria-pressed','true');$('reveal').title='隐藏密钥';$('reveal').setAttribute('aria-label','隐藏密钥');
  };
  for(const k of ['base','model','protocol','key'])$(k).addEventListener('input',()=>{
    if(lastBase!==$('base').value){lastBase=$('base').value;clearKey();$('models').replaceChildren();describe('modelMessage','地址已更换，请重新填写密钥并核对模型。')}
    controls();
  });
  $('latest').onclick=scrollEnd;$('log').onscroll=()=>show('latest',!atEnd());
  $('loadModels').onclick=async()=>{
    if(!ready())return;
    const issue=validate(false);if(issue){describe('modelMessage',issue,true);return}
    hideKey();loading=true;controls();text('loadModels','读取中…');
    try{
      const d=await send('models',{base:baseURL(),key:$('key').value.trim()},45000);
      const names=[...new Set((d.models||[]).map(m=>typeof m==='string'?m:m?.id).filter(m=>typeof m==='string'&&modelPattern.test(m)))];
      $('models').replaceChildren(...names.map(m=>new Option(m,m)));
      describe('modelMessage',names.length?`已读取 ${names.length} 个模型。点击输入框选择，或直接填写。`:'服务未列出模型，可直接填写名称。');
      if(names.length&&!names.includes($('model').value.trim())){$('model').value='';}
    }catch(e){describe('modelMessage',e.message,true)}
    finally{loading=false;controls();text('loadModels','读取列表');if(ready())$('model').focus()}
  };
  async function operate(kind,work){
    if(pending||closed||!online)return;
    notice();hideKey();pending=kind;clearTimeout(timer);++pollVersion;controls();
    try{await work()}
    catch(e){notice(e.message);}
    finally{pending='';if(!closed)await refresh();else render()}
  }
  function finishSelection(){
    resumed=null;file=null;show('resumeCard',false);show('drop',true);show('fileIssue',false);
    text('filename','选择 PDF 或拖放到这里');text('pdfHint','英文原件 → 简体中文 PDF · 保留原版式');text('choose','浏览文件');
    $('styleText').value='';$('historyBox').open=false;controls();
  }
  $('fresh').onclick=finishSelection;
  $('historyBox').ontoggle=async()=>{
    if(!$('historyBox').open)return;
    const panel=$('historyList');panel.textContent='读取本机作业…';
    try{
      const {jobs}=await api('history');panel.replaceChildren();
      if(!jobs.length)panel.textContent='暂无本机作业。';
      for(const row of jobs){
        const article=document.createElement('article');const info=`${row.pages} 页 · ${row.revision?'最近保存 r'+row.revision+'（第 '+row.lastPage+' 页）':'没有已保存译文'} · ${row.version?'最近排版 v'+row.version:'未排版'}`;
        article.textContent=`${row.name}  ·  ${row.id}\n${info}\n`;
        const open=document.createElement('button');open.type='button';open.textContent='打开作业目录';open.onclick=()=>send('history-folder',{id:row.id}).catch(e=>notice(e.message));article.append(open);
        const btn=document.createElement('button');btn.type='button';btn.textContent=row.canResume?'选择此断点':row.finished?'无保存点':'尚未结束';btn.disabled=!row.canResume;
        btn.onclick=()=>{if(!ready())return;finishSelection();resumed=row;show('resumeCard',true);show('drop',false);text('resumeName',row.name);text('resumeInfo',info+'。将从已保存内容继续，仍可能检查或修订既有页面。');$('styleText').value=row.style||'';controls()};
        const links=document.createElement('div');links.className='proof-links';versionLinks(links,row,true);
        article.append(btn,links);panel.append(article);
      }
    }catch(e){panel.textContent=e.message}
  };
  $('styleText').oninput=styleCount;
  $('messages').onscroll=()=>show('chatLatest',!nearChatEnd());
  $('chatLatest').onclick=scrollChat;
  $('say').oninput=()=>{chatFeedback();controls()};
  $('say').onkeydown=e=>{
    if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)&&!e.isComposing&&!e.repeat){e.preventDefault();$('sendNote').click()}
  };
  $('sendNote').onclick=async()=>{
    if(!canTalk()||sending)return;
    const id=state.id,body=$('say').value.trim();if(!body)return;
    sending=true;chatFeedback();controls();
    try{
      await send('message',{id,text:body});
      if(id===state.id){if($('say').value.trim()===body)$('say').value='';scrollChat()}
    }catch(e){if(id===state.id)chatFeedback(e.message+' 请先核对对话记录，避免重复发送。',true)}
    finally{sending=false;await refresh();if(id===state.id&&canTalk()&&document.activeElement===$('sendNote'))$('say').focus()}
  };
  $('start').onclick=()=>{
    if(!ready()||validate(true))return;
    const chosen=file,old=resumed,style=$('styleText').value.trim();
    if(old&&!confirm(`继续 ${old.name}，从保存 r${old.revision} 开始？\n将向 ${baseURL()} 发送原文与已存译文，可能产生新费用。旧任务保留。`))return;
    operate('start',async()=>{
      const base=baseURL(),model=$('model').value.trim(),protocol=$('protocol').value,key=$('key').value.trim();
      const cacheMode=$('cacheMode').value;
      const data=old?await send('resume',{id:old.id,revision:old.revision,base,model,protocol,key,style,cacheMode},30000):await api('start',{method:'POST',headers:{'X-PIT':'1','Content-Type':'application/pdf','X-Base':base,'X-Model':model,'X-Protocol':protocol,'X-Filename':encodeURIComponent(chosen.name),'X-Api-Key':key,'X-Style':encodeURIComponent(style),'X-Cache-Mode':cacheMode},body:chosen},120000);
      if(!data.ok)throw new Error('未确认启动，请核对当前状态。');
      if(data.id)opening={id:data.id,name:(old||chosen).name};
      clearKey();$('say').value='';finishSelection();
    });
  };
  async function openFolder(kind){
    try{await send('open-folder',{id:state.id,kind});notice()}
    catch(e){notice(e.message)}
  }
  $('openOutput').onclick=()=>openFolder('output');
  $('openJobs').onclick=()=>openFolder('jobs');
  $('stop').onclick=()=>{
    if($('stop').disabled||external()||!active())return;
    const id=state.id;operate('stop',async()=>{await send('stop',{id});stopId=id});
  };
  $('confirmReview').onclick=()=>{
    if($('confirmReview').disabled)return;
    const {id,reviewVersion:version,reviewTurn:turn}=state;
    if(!confirm(`确认交付 v${version} 并结束这次对话？`))return;
    operate('confirm',async()=>{await send('confirm-review',{id,version,turn})});
  };
  $('markdown').addEventListener('click',async e=>{
    const href=e.currentTarget.getAttribute('href');
    if(!href||!state.canMarkdown){e.preventDefault();return}
    if(!window.showSaveFilePicker)return;
    e.preventDefault();let writer;
    try{
      const handle=await window.showSaveFilePicker({suggestedName:'已保存译文.md',types:[{description:'Markdown',accept:{'text/markdown':['.md']}}]});
      const res=await fetch(href,{mode:'same-origin',cache:'no-store',redirect:'error'});
      if(!res.ok||!res.headers.get('Content-Type')?.startsWith('text/markdown'))throw Error('not_ready');
      const content=await res.blob();writer=await handle.createWritable();await writer.write(content);await writer.close();writer=null;
      show('saveMessage',true);describe('saveMessage','已另存当前工作稿：'+handle.name);
    }catch(error){if(writer)await writer.abort().catch(()=>{});if(error.name!=='AbortError')notice('未能导出工作稿，请在保存译文后重试。')}
  });
  $('download').addEventListener('click',async e=>{
    const link=e.currentTarget,href=link.getAttribute('href'),id=state.id;
    if(saving||!online||!state.canDownload||!href||!id){e.preventDefault();return}
    // Unsupported browsers use the original attachment link and browser preferences.
    if(typeof window.showSaveFilePicker!=='function')return;
    e.preventDefault();
    const stem=String(state.filename||'论文').replace(/\.pdf$/i,'').replace(/[\x00-\x1f<>:"/\\|?*]/g,'_').trim().slice(0,100)||'论文';
    const suffix=state.phase==='draft'?'样稿':state.phase==='review'?'待复核稿':'中文版';
    const suggestedName=`${stem}-${suffix}.pdf`;
    const feedback=(msg,error=false)=>{if(state.id===id){show('saveMessage',true);describe('saveMessage',msg,error)}};
    saving=true;link.setAttribute('aria-busy','true');controls();
    let handle,stream;
    try{
      handle=await window.showSaveFilePicker({suggestedName,types:[{description:'PDF 文档',accept:{'application/pdf':['.pdf']}}]});
      feedback('正在保存 PDF…');
      const response=await fetch(href,{mode:'same-origin',redirect:'error',cache:'no-store',referrerPolicy:'same-origin'});
      if(!response.ok||response.headers.get('Content-Type')?.split(';')[0].trim()!=='application/pdf')throw new Error('invalid_download');
      const pdf=await response.blob();
      if(!pdf.size||!(await pdf.slice(0,1024).text()).includes('%PDF-'))throw new Error('invalid_download');
      stream=await handle.createWritable();await stream.write(pdf);await stream.close();stream=null;
      feedback(`已保存：${handle.name}`);
    }catch(err){
      if(stream)await stream.abort().catch(()=>{});
      if(err.name==='AbortError'&&!handle)feedback('已取消另存。');
      else if(!handle&&['SecurityError','NotSupportedError','TypeError'].includes(err.name)){
        const a=document.createElement('a');a.href=href;a.download=suggestedName;document.body.append(a);a.click();a.remove();
        feedback('浏览器未开放另存窗口，已改用浏览器下载。');
      }else feedback('未能保存 PDF，请确认文件仍可下载，或选择其他保存目录。',true);
    }finally{saving=false;link.removeAttribute('aria-busy');render()}
  });
  $('shutdown').onclick=()=>{
    if($('shutdown').disabled||active())return;
    if(!confirm('关闭本机服务后，网页将无法再下载文件。请确认已保存需要的结果。作业目录不会被删除。'))return;
    operate('shutdown',async()=>{await send('shutdown',{});closed=true;online=false;clearKey();file=null;notice('本机服务已关闭，可以关闭此页面。')});
  };
  window.addEventListener('pagehide',()=>{clearKey();clearTimeout(timer);++pollVersion});
  window.addEventListener('pageshow',e=>{if(e.persisted&&!closed)refresh()});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)hideKey()});
  clearKey();refresh();
})();
