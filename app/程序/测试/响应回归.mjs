import {strict as assert} from 'node:assert';
import {readResponses} from '../引擎/中继/responses.mjs';
const call={type:'function_call',id:'fc_1',call_id:'call_1',name:'paper_prepare',arguments:'{}',status:'completed'};
const frame=x=>'data: '+JSON.stringify(x)+'\n\n';
const start=frame({type:'response.output_item.added',item:{...call,arguments:'',status:'in_progress'},output_index:1});
const arg=frame({type:'response.function_call_arguments.delta',item_id:'fc_1',output_index:1,delta:'{}'});
const final={status:'completed',output:[call],usage:{input_tokens:130,output_tokens:4,input_tokens_details:{cached_tokens:100}}};
const end=frame({type:'response.completed',response:final});
const list=[end,start+arg+end,(start+arg+end).replaceAll('\n\n','\n'),(start+arg+end).replaceAll('\n','\r'),JSON.stringify(final),end+frame({type:'ping'}),start+arg+frame({type:'response.output_item.done',item:call,output_index:1})+end];
for(const raw of list){const r=readResponses(raw);assert.equal(r.tool_calls.length,1);assert.equal(r.tool_calls[0].id,'call_1');assert.equal(r.usage.prompt_tokens_details.cached_tokens,100)}
for(const raw of [start+arg,start+arg+'data: [DONE]\n\n',frame({type:'response.failed'}),frame({type:'response.incomplete'}),end.replace('"{}"','"{"'),frame({type:'response.completed',response:{status:'incomplete',output:[call]}})])assert.throws(()=>readResponses(raw));
console.log('PASS: 7 complete variants, 6 incomplete/failed streams rejected');
