"""Aster Translate: isolated browser smoke test. Use only an offline, synthetic job."""
import json, runpy, subprocess, tempfile
from pathlib import Path
import pymupdf

appdir=Path(__file__).resolve().parents[2]
app=runpy.run_path(str(appdir/'engine.py'))
_,node,env=app['runtimes']()
env.update(PIT_PROTOCOL='responses',PIT_MODEL='gpt-6.3-astra',PIT_BASE='https://offline.invalid/v1')
with tempfile.TemporaryDirectory(dir=appdir) as tmp:
    base=Path(tmp)
    src=base/'fixture.pdf'
    with pymupdf.open() as fixture:
        page=fixture.new_page(width=360,height=240)
        page.insert_text((25,45),'A sample document for local testing',fontsize=14)
        page.insert_text((25,80),'The sky is blue. Keep the diagram on this page.')
        fixture.save(src)
    job=base/'test'
    app['execute'](src,'',job,lambda *_:None,offline=True,base=env['PIT_BASE'],model=env['PIT_MODEL'])
    # Only change the temporary copy. Replace the provider before any model call.
    launcher=job/'中继/start.mjs'
    code=launcher.read_text(encoding='utf8')
    old='const send=live?upstream(getKey(),protocol):()=>{throw Error(\'No network in preflight\')};'
    assert code.count(old)==1
    mock=r"""
import {cachedRequest,prefixTracker} from './relay.mjs';
let step=0,prev=[],firstSys,clock={reuseStatic:true};
const track=prefixTracker();
const send=async (raw,signal,stat)=>{
 const {body}=cachedRequest(raw,'local-id',protocol,clock);
 const parsed=JSON.parse(body),input=parsed.input;
 stat.affinity={prefix:track(parsed)};
 const rows=input.map(a=>sha(JSON.stringify(a)));
 let same=0;while(same<rows.length&&prev[same]===rows[same])same++;
 const system=JSON.stringify(input[0]);firstSys??=system;
 let bytes=0;while(bytes<system.length&&system[bytes]===firstSys[bytes])bytes++;
 console.log('Wire',step+1,JSON.stringify({tools:sha(JSON.stringify(parsed.tools)).slice(0,8),same,system:system.length,stable:bytes,
 time:system.includes('CURRENT TIME'),roles:input.map(a=>(a.role||a.type)+':'+JSON.stringify(a).length)}));
 prev=rows;
 const plans=[['paper_prepare',{}],['paper_page',{job_id:references.job_id,page:1}],['paper_history',{job_id:references.job_id}],['paper_page',{job_id:references.job_id,page:1,saved:true}]];
 const plan=plans[step++];
 const output=plan?[{type:'function_call',call_id:'call_'+step,name:plan[0],arguments:JSON.stringify(plan[1])}]:
 [{type:'message',id:'msg_5',role:'assistant',content:[{type:'output_text',text:'Offline check complete.'}]}];
 return JSON.stringify({status:'completed',output,usage:{input_tokens:2000,output_tokens:20,input_tokens_details:{cached_tokens:step===1?0:1700}}});
};"""
    launcher.write_text(code.replace(old,mock),encoding='utf8')
    run=subprocess.run([node,'中继/start.mjs','--live','--stdin-key'],cwd=job,env=env,timeout=75)
    rows=[json.loads(l) for l in (job/'中继/live.jsonl').read_text(encoding='utf8').splitlines()]
    assert run.returncode==0
    prefixes=[r['affinity']['prefix'] for r in rows if r['event']=='response']
    assert [p['change'] for p in prefixes[:3]]==['first','append','append']
    assert all(p['same']>=2 for p in prefixes[1:])
    events=[json.loads(l) for l in (job/'网页/live/events.jsonl').read_text(encoding='utf8').splitlines()]
    print([(e['event'],e.get('name'),e.get('ok'),e.get('stage')) for e in events if e['event'] in ('tool_result','error','end')])
    reader=runpy.run_path(str(appdir/'程序/运行记录.py'))['Reader'](job)
    metrics=reader.snapshot()
    print({k:v for k,v in metrics.items() if k not in ('entries','lastSave')})
    assert metrics['cacheMiss']==3200 and metrics['cacheLast']['same']==8
    assert metrics['cached']==6800 and metrics['cacheRate']==68 and metrics['responses']==5
    assert [e['ok'] for e in events if e['event']=='tool_result']==[True]*4
