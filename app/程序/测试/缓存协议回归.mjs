// Offline only. No real job, credential, upstream network or local listener.
import assert from 'node:assert/strict';
process.env.PIT_MODEL='gpt-6.2-sol';
process.env.PIT_BASE='https://cnmoai.com/v1';
const {cachedRequest,prefixTracker,parseSSE}=await import('../引擎/中继/relay.mjs');
const {readResponses}=await import('../引擎/中继/responses.mjs');
const {checkpoint,restoreTask}=await import('../引擎/网页/compact.mjs');
const {workSurface}=await import('../引擎/网页/evidence.mjs');
const tool=name=>({type:'function',function:{name,description:name,parameters:{type:'object',properties:{}}}});
const clock='\n\n[CURRENT TIME]\n当前北京时间 (UTC+8): 2026年12月28日星期一 15:00';
const system={role:'system',content:'Aster Translate paper-layout-zh'+clock};
const user={role:'user',content:'Translate this page.'+clock};
const task={model:'gpt-6.2-sol',messages:[system,user],tools:[tool('paper_save'),tool('paper_page')]};
const build=(chat,session='job1',protocol='responses',reuseStatic=true)=>{
 const packed=cachedRequest(JSON.stringify(chat),session,protocol,{reuseStatic});
 assert.equal(packed.headers['session-id'],session);
 assert.equal(packed.headers['Content-Length'],packed.body.length);
 return JSON.parse(packed.body);
};
const a=build(task);
assert(!a.input[0].content.includes('CURRENT TIME'));
assert.equal(a.input[1].content,user.content);
assert(!JSON.stringify(a).includes('prompt_cache_breakpoint'));
assert(!Object.hasOwn(a,'prompt_cache_options'));
assert.equal(a.store,false);
assert(!a.prompt_cache_key.includes('Translate'));
const changed=structuredClone(task);
changed.messages[0].content=system.content.replace('15:00','16:01:02');
changed.messages[1].content='Different title, another task';
changed.tools.reverse();
const b=build(changed,'job2');
assert.equal(a.prompt_cache_key,b.prompt_cache_key);
assert.deepEqual(a.tools,b.tools);
assert.deepEqual(a.input[0],b.input[0]);
assert.notEqual(a.input[1].content,b.input[1].content);
assert.equal(build(task,'job3','responses',false).prompt_cache_key,'job3');
assert.equal(build(task,'other','chat').prompt_cache_key,'other');
assert.equal(build({...task,model:'unsupported'},'new').prompt_cache_key,'new');
assert.notEqual(build({...task,model:'gpt-6.3-astra'}).prompt_cache_key,a.prompt_cache_key);
assert.notEqual(build({...task,tools:task.tools.slice(1)}).prompt_cache_key,a.prompt_cache_key);
const track=prefixTracker();
assert.equal(track(a).change,'first');
const withAnswer={...a,input:[...a.input,{role:'assistant',content:'ok'}]};
assert.equal(track(withAnswer).change,'append');
assert.equal(track(a).change,'shorter');
assert.equal(track(b).same,1);
assert.equal(track({...b,tools:[]}).change,'tools');
assert.equal(track({...b,tools:[],input:[{role:'system',content:'new'}]}).change,'system');

const final={type:'response.completed',response:{status:'completed',output:[{type:'message',id:'a',content:[{type:'output_text',text:'OK'}]}],usage:{input_tokens:1800,output_tokens:10}}};
const frame=e=>'data: '+JSON.stringify(e)+'\n\n';
const meta={type:'response.metadata',metadata:{usage:{input_tokens_details:{cached_tokens:1234,cache_write_tokens:54}}}};
const split=readResponses(frame(meta)+frame(final));
assert.deepEqual(split.usage.prompt_tokens_details,{cached_tokens:1234,cache_write_tokens:54});
assert.equal(readResponses(frame(final)).usage.prompt_tokens_details.cached_tokens,null);
assert.equal(parseSSE(frame({usage:{total_tokens:42}})).usage.total_tokens,42);
for(const [data,want] of [[{prompt_cache_hit_tokens:996},996],[{cached_tokens:0},0],
 [{prompt_tokens_details:{cached_tokens:0},cached_tokens:20},0],[{cached_tokens:1900},null],[{cached_tokens:-7},null]]){
 const r=structuredClone(final);Object.assign(r.response.usage,data);
 assert.equal(readResponses(frame(r)).usage.prompt_tokens_details.cached_tokens,want);
 const parsed=parseSSE(frame({usage:data})+frame({usage:{prompt_tokens:1800,completion_tokens:10}})+'data: [DONE]\n');
 assert.equal(parsed.usage.prompt_tokens_details.cached_tokens,want);
}
const taskText='translate sample';
const u={role:'user',content:'skill invoked\n'+taskText};
const progress={lastSave:9,latestRenderSave:6};
const {text}=checkpoint({task:taskText+'\n\n已发送的用户传话（按时间顺序，非新增消息）：\n【用户催交 #1】',job:'job',progress,completed:[],pending:[]});
const summary={role:'user',content:'[Conversation Summary]\n'+text+'\n\nPlease continue from where we left off.'};
for(const kept of [[],[u]]){
 const rows=[system,{...summary},...kept,{role:'user',content:'extra'}];
 assert(restoreTask(rows,u,taskText,text));
 assert.deepEqual(rows[1],u);
 assert.equal(rows.length,4);
 assert(rows[2].content.includes('用户催交 #1'));
 assert(rows[2].content.includes('"savedAfterLastRender":true'));
 assert.equal(JSON.stringify(rows).split(taskText).length,2);
 assert(!restoreTask(rows,u,taskText,text));
}
assert(!restoreTask([system,{...summary,content:'other'}],u,taskText,text));
const surface=workSurface();
const receipt=surface.observe('paper_prepare',{}, {ok:true,progress:[{page:1,total:3}]},'t');
const item={name:'paper_prepare',receipt,tool_call_id:'t',text:JSON.stringify(receipt)};
const history={messages:[{role:'tool',content:item.text,tool_call_id:'t'}]};
assert.equal(surface.project(history,[item],null).extraChars,0);
assert.equal(history.messages.length,1);
history.messages[0].content='truncated';
assert(surface.project(history,[item],null).extraChars>0);
console.log('PASS: prefix isolation, auto caching, protocol usage, compaction, guidance and workspace receipts');
