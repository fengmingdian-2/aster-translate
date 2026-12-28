// Reused from the original local transport: Responses input and result assembler.
class NetError extends Error {constructor(msg,code='RESPONSE_FORMAT'){super(msg);this.code=code}}
const check = (ok, msg = '服务响应格式错误或不完整。') => {
  if (!ok) throw new NetError(msg);
};
const object = x => x !== null && typeof x === 'object' && !Array.isArray(x);
const nonempty = x => typeof x === 'string' && x.trim().length > 0;
function argsOf(value) {
  let args;try { args=typeof value==='string'?JSON.parse(value):value; }
  catch {throw new NetError('工具参数不是完整的 JSON，对应操作没有执行。','TRUNCATED_ARGS')}
  check(object(args), '工具参数不是完整的 JSON 对象。');
  return args;
}
// store:false：每轮重放可见历史。关联工具的是 call_id，不是响应项的 id。
function responsesBody(model, messages, tools, stream) {
  const input = [], waiting = new Set();
  for (const { role, content, tool_calls, tool_call_id } of messages) {
    if (role === 'tool') {
      check(waiting.delete(tool_call_id) && typeof content === 'string', '找不到工具结果对应的调用。');
      input.push({ type: 'function_call_output', call_id: tool_call_id, output: content });
      continue;
    }
    check(!waiting.size, '历史中缺少工具结果。');
    if (Array.isArray(content)) {
      input.push({ role, content: content.map(part => {
        const marker = part.prompt_cache_breakpoint?.mode === 'explicit'
          ? {prompt_cache_breakpoint:{mode:'explicit'}} : {};
        if (part.type === 'text') return { type: 'input_text', text: part.text, ...marker };
        const image = part.image_url;
        check(part.type === 'image_url' && /^data:image\/(png|jpeg|webp|gif);base64,/i.test(image?.url), '仅接受内嵌图片。');
        return { type: 'input_image', image_url: image.url, detail: image.detail ?? 'auto', ...marker };
      }) });
    } else if (content || !tool_calls?.length) {
      check(typeof content === 'string');
      input.push({ role, content });
    }
    for (const { id, function: fn } of tool_calls ?? []) {
      check(role === 'assistant' && nonempty(id) && !waiting.has(id) && nonempty(fn?.name));
      waiting.add(id);
      input.push({ type: 'function_call', call_id: id, name: fn.name, arguments: JSON.stringify(argsOf(fn.arguments)) });
    }
  }
  check(!waiting.size, '历史中缺少工具结果。');
  const body = { model, input, stream, store: false };
  if (tools?.length) body.tools = tools.map(({ function: fn }) => ({
    type: 'function', name: fn.name, description: fn.description, parameters: fn.parameters, strict: fn.strict ?? false
  }));
  return body;
}

// Keep zero distinct from an absent metric. Some gateways split usage across SSE frames.
export function mergeUsage(result, data) {
  const valid = n => Number.isSafeInteger(n) && n >= 0;
  const first = (...values) => values.find(valid);
  const counts = {
    input: first(data?.input_tokens, data?.prompt_tokens),
    output: first(data?.output_tokens, data?.completion_tokens),
    total: first(data?.total_tokens),
    cached: first(data?.input_tokens_details?.cached_tokens, data?.prompt_tokens_details?.cached_tokens,
      data?.cached_tokens, data?.prompt_cache_hit_tokens),
    written: first(data?.input_tokens_details?.cache_write_tokens, data?.prompt_tokens_details?.cache_write_tokens,
      data?.cache_write_tokens)
  };
  for (const [key, n] of Object.entries(counts)) if (valid(n)) result[key] = n;
}
export function publicUsage(result) {
  const {input,output,cached,written}=result;
  if(input==null && output==null && cached==null && written==null && result.total==null)return null;
  const details={cached_tokens:cached!=null && (input==null || cached<=input) ? cached : null};
  if(written!=null)details.cache_write_tokens=written;
  return {prompt_tokens:input??null,completion_tokens:output??null,
    total_tokens:result.total??(input==null||output==null?null:input+output),prompt_tokens_details:details};
}

function responsesReader(result, plaintext, elapsed) {
  // output_index 也包含推理、消息等非工具项；item_id 用于匹配交错的增量。
  const items = new Map(), indexes = new Map();
  function slot(event, type) {
    const id = event.item_id ?? event.item?.id;
    const index = event.output_index ?? indexes.get(id) ?? 0;
    check(Number.isSafeInteger(index) && index >= 0);
    if (id) {
      check(!indexes.has(id) || indexes.get(id) === index);
      indexes.set(id, index);
    }
    if (!items.has(index)) items.set(index, { type, parts: new Map(), args: '' });
    const state = items.get(index);
    check(type === state.type && (!id || !state.itemId || id === state.itemId));
    if (id) state.itemId = id;
    if (type === 'function_call') result.firstMs ??= elapsed();
    return state;
  }
  // done 和 completed 常含相同的完整快照，不能重复追加文字或执行工具。
  function text(state, index, value, delta) {
    check(typeof value === 'string');
    const previous = state.parts.get(index) ?? '';
    if (!delta) check(value.startsWith(previous));
    const suffix = delta ? value : value.slice(previous.length);
    state.parts.set(index, previous + suffix);
    if (suffix) plaintext(suffix);
  }
  function call(state, item) {
    if (item.call_id != null) {
      check(!state.id || state.id === item.call_id);
      state.id = item.call_id;
    }
    if (item.name != null) {
      check(!state.name || state.name === item.name);
      state.name = item.name;
    }
    if (item.arguments != null && item.arguments !== '') {
      check(typeof item.arguments === 'string');
      state.args = item.arguments;
    }
  }
  function snapshot(event, done) {
    const item = event.item;
    check(object(item));
    if (item.type !== 'function_call' && item.type !== 'message') return;
    if (done) check(!item.status || item.status === 'completed', '输出项未正常结束。');
    const state = slot(event, item.type);
    if (item.type === 'function_call') call(state, item);
    else item.content?.forEach((part, i) => {
      if (part.type === 'output_text') text(state, i, part.text, false);
    });
  }
  function complete(data, streamed) {
    check(object(data) && !data.error && (data.status === 'completed' || (streamed && !data.status)), '生成被截断或未正常结束。');
    data.output?.forEach((item, output_index) => snapshot({ item, output_index:indexes.get(item.id)??output_index }, true));
    if (nonempty(data.output_text) && ![...items.values()].some(s => s.parts.size)) plaintext(data.output_text);
    for (const [, state] of [...items].sort(([a], [b]) => a - b)) {
      if (state.type === 'function_call') result.calls.push({ id: state.id, name: state.name, args: argsOf(state.args) });
    }
    result.finish = result.calls.length ? 'tool_calls' : 'stop';
    return true;
  }
  function event(data, eventName) {
    check(object(data) && !data.error && !data.response?.error, '服务返回错误或无效响应。');
    const type = data.type ?? eventName;
    switch (type) {
      case 'response.created':
      case 'response.metadata':
        break;
      case 'response.output_item.added':
      case 'response.output_item.done':
        snapshot(data, type.endsWith('.done'));
        break;
      case 'response.function_call_arguments.delta':
        check(typeof data.delta === 'string');
        slot(data, 'function_call').args += data.delta;
        break;
      case 'response.function_call_arguments.done':
        call(slot(data, 'function_call'), data);
        break;
      case 'response.output_text.delta':
      case 'response.output_text.done':
        text(slot(data, 'message'), data.content_index ?? 0, data.delta ?? data.text, type.endsWith('.delta'));
        break;
      case 'response.completed':
        return complete(data.response ?? data, true);
      case 'error': case 'response.failed': case 'response.incomplete': case 'response.cancelled':
        throw new NetError('生成被截断或未正常结束。');
    }
    return false;
  }
return { event, complete };
}

// Only the transport boundary speaks Responses. The original OnePagent loop stays unchanged.
export function toResponses(chat) {
  const body=responsesBody(chat.model,chat.messages,chat.tools,true);
  const opts=chat.prompt_cache_options;
  if (opts && ['implicit','explicit'].includes(opts.mode)) {
    body.prompt_cache_options={mode:opts.mode};
    if (['30m','12h'].includes(opts.ttl)) body.prompt_cache_options.ttl=opts.ttl;
  }
  if(typeof chat.tool_choice==='string'&&['auto','none','required'].includes(chat.tool_choice))body.tool_choice=chat.tool_choice;
  if(typeof chat.parallel_tool_calls==='boolean')body.parallel_tool_calls=chat.parallel_tool_calls;
  if(Number.isSafeInteger(chat.max_completion_tokens??chat.max_tokens))body.max_output_tokens=chat.max_completion_tokens??chat.max_tokens;
  return body;
}
export function readResponses(raw,diagnostics={}){
  const events=[];let name='',lines=[];
  const fail=code=>{throw new NetError(code,code)};
  function accept(value,eventName){
    if(!object(value))fail('RESPONSE_FORMAT');
    const type=value.type||eventName||(value.status==='completed'?'response.completed':'');
    diagnostics.frames=(diagnostics.frames||0)+1;
    if(/^response\.(?:completed|in_progress|created|failed|incomplete|cancelled|output_item\.(?:added|done)|function_call_arguments\.(?:delta|done)|output_text\.(?:delta|done))$/.test(type))diagnostics.lastEvent=type;
    if(value.error||value.response?.error||['error','response.failed','response.cancelled'].includes(type))fail('RESPONSE_FAILED');
    if(type==='response.incomplete'||value.response?.status==='incomplete')fail('RESPONSE_INCOMPLETE');
    if(type==='response.refusal.delta')fail('RESPONSE_REFUSED');
    if(type==='ping'||type==='keepalive')return;
    events.push({value,type});
  }
  function flush(required=true){
    const text=lines.join('\n').trim();
    if(text&&text!=='[DONE]'){
      let v;try{v=JSON.parse(text)}catch{if(!required)return;fail('INVALID_SSE_JSON')}
      accept(v,name);
    }
    lines=[];name='';
  }
  const data=raw.replace(/^\uFEFF/,'').trimStart();
  if(data.startsWith('{')){lines=[data];flush()}
  else for(const line of data.split(/\r\n|[\r\n]/)){
    if(!line.trim()){flush();continue}
    if(line.startsWith('event:')){if(lines.length)flush();name=line.slice(6).trim()}
    if(line.startsWith('data:')){lines.push(line.slice(5).trimStart());flush(false)}
  }
  flush();
  const finals=events.filter(e=>e.type==='response.completed');
  if(!finals.length)fail('MISSING_COMPLETED');
  if(finals.length!==1)fail('DUPLICATE_COMPLETED');
  const final=finals[0].value.response??finals[0].value;
  if(final.status&&final.status!=='completed')fail('RESPONSE_INCOMPLETE');
  const result={calls:[]};let content='',done=false;
  // A final output snapshot can omit counters reported earlier in the stream.
  for(const {value,type} of events){
    if(type==='response.metadata')mergeUsage(result,value.metadata?.usage??value.metadata);
    mergeUsage(result,value.usage);
    mergeUsage(result,value.response?.usage);
  }
  const parser=responsesReader(result,t=>{content+=t},()=>0);
  // A complete provider snapshot is authoritative. Delta indexes may have been
  // renumbered by a proxy dropping non-public items; never append both copies.
  const output=Array.isArray(final.output)?final.output:[];
  const calls=output.filter(x=>x.type==='function_call');
  const completeCalls=calls.every(c=>nonempty(c.call_id)&&nonempty(c.name)&&c.arguments!=null&&c.arguments!=='');
  const hasText=nonempty(final.output_text)||output.some(x=>x.type==='message'&&x.content?.some(p=>p.type==='output_text'&&nonempty(p.text)));
  const fragments=events.filter(e=>e.value.item?.type==='function_call');
  const callsCovered=fragments.every(e=>calls.some(c=>c.call_id===e.value.item.call_id&&(!e.value.item.name||c.name===e.value.item.name)));
  if((calls.length||hasText)&&completeCalls&&callsCovered&&
    (hasText||!events.some(e=>e.type==='response.output_text.delta'&&e.value.delta))&&
    (calls.length||!events.some(e=>e.type.startsWith('response.function_call_arguments.')))){
    diagnostics.assembly='snapshot';done=parser.complete(final,true);
  }else{
    diagnostics.assembly='events';
    for(const {value,type} of events){if(done)break;done=parser.event(value,type)}
  }
  check(done);
  return {done:true,content,finish_reason:result.finish,
    tool_calls:result.calls.map(c=>({id:c.id,type:'function',function:{name:c.name,arguments:JSON.stringify(c.args)}})),
    usage:publicUsage(result)};
}
