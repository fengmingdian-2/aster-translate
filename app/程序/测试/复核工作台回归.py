"""Offline regression for the AT workbench review loop using a synthetic document."""
from pathlib import Path
import json
import shutil
import os
from unittest.mock import patch
import tempfile
import threading
import time
import urllib.error
from urllib.parse import quote
import urllib.request
import runpy

import pymupdf

APP = Path(__file__).resolve().parents[2]
ORIGINAL_SEND = """const send=live?upstream(getKey(),protocol):()=>{throw Error('No network in preflight')};"""
MOCK_SEND = r"""
let step=0,taskPrompt;
const send=async raw=>{
 const b=JSON.parse(raw);
 taskPrompt??=b.messages[1].content;
 assert.equal(b.messages[1].content,taskPrompt);
 const user=b.messages.filter(m=>m.role==='user'&&typeof m.content==='string').map(m=>m.content);
 const one=Boolean(user.find(m=>m.includes('改为第一轮中文标题')));
 const two=Boolean(user.find(m=>m.includes('改为第二轮中文标题')));
 const index=two?2:one?1:0;
 const titles=['首稿中文标题','第一轮中文标题','第二轮中文标题'];
 const translations=Object.fromEntries(meta.blocks.filter(x=>x.action==='translate').map((x,i)=>[x.id,i?'这是测试号 7。':titles[index]]));
 const plans=[
  ['paper_prepare',{}],['paper_page',{job_id:references.job_id,page:1}],
  ['paper_save',{job_id:references.job_id,page:1,translations}],
  ['paper_render',{job_id:references.job_id}],null,
  ['paper_save',{job_id:references.job_id,page:1,translations}],
  ['paper_render',{job_id:references.job_id}],null,
  ['paper_save',{job_id:references.job_id,page:1,translations}],
  ['paper_render',{job_id:references.job_id}],null,
 ];
 assert(step<plans.length);
 if(step>=5&&step<8)assert(one&&!two);
 if(step>=8)assert(one&&two);
 const plan=plans[step++];
 const output=plan?[{type:'function_call',call_id:'call_'+step,name:plan[0],arguments:JSON.stringify(plan[1])}]:
 [{type:'message',id:'msg_'+step,role:'assistant',content:[{type:'output_text',text:'已准备样稿。\n交付版本：v'+(index+1)}]}];
 return JSON.stringify({status:'completed',output,usage:{input_tokens:2000,output_tokens:20,input_tokens_details:{cached_tokens:step===1?0:1700}}});
};"""

def rows(file):
    if not file.is_file():
        return []
    return [json.loads(line) for line in file.read_bytes().splitlines() if line.endswith(b'}')]

def verify_pdf(data, title):
    with pymupdf.open(stream=data, filetype='pdf') as pdf:
        assert title in pdf[0].get_text()

def run(root, stop_after_draft=False):
    clone = root / 'AT'
    clone.mkdir()
    for name in ('程序', '运行素材'):
        shutil.copytree(APP / name, clone / name, ignore=shutil.ignore_patterns('测试', '__pycache__'))
    shutil.copy2(APP / 'engine.py', clone)
    launcher = clone / '程序/引擎/中继/start.mjs'
    script = launcher.read_text(encoding='utf-8')
    assert script.count(ORIGINAL_SEND) == 1
    launcher.write_text(script.replace(ORIGINAL_SEND, MOCK_SEND), encoding='utf-8')
    with patch.dict(os.environ, LOCALAPPDATA=str(root/'test-data')):
        workbench = runpy.run_path(str(clone / '程序/网页入口.py'))
    server_type, handler = workbench['ThreadingHTTPServer'], workbench['Handler']
    with server_type(('127.0.0.1', 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f'http://127.0.0.1:{server.server_port}'
        url = origin + workbench['prefix']
        ident = None
        post = {'Origin': origin, 'X-PIT': '1'}
        def request(route, body=None, headers=None, expected=200):
            if ident:
                route=route.replace('?id='+ident, '?id='+quote(ident))
            data = json.dumps(body).encode() if isinstance(body, dict) else body
            req = urllib.request.Request(url + route, data=data, headers=headers or {})
            try:
                with urllib.request.urlopen(req, timeout=4) as result:
                    assert result.status == expected
                    payload = result.read()
                    return json.loads(payload) if result.headers['Content-Type'].startswith('application/json') else payload
            except urllib.error.HTTPError as error:
                if error.code == expected:
                    return json.loads(error.read())
                raise AssertionError(error.read().decode()) from error
        def status():
            return request('api/status')
        def wait_for(phase, version=None, timeout=35):
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                value = status()
                if value['phase'] in ('failed', 'stopped') and value['phase'] != phase:
                    raise AssertionError({k:value.get(k) for k in ('phase','message','entries','chat')})
                if value['phase'] == phase and (version is None or value['reviewVersion'] == version):
                    return value
                time.sleep(.12)
            raise AssertionError((phase, version, status()))
        try:
            with pymupdf.open() as doc:
                page = doc.new_page(width=360, height=240)
                page.insert_text((25,45),'A sample title for local testing',fontsize=16)
                page.insert_text((25,85),'The test number is 7.')
                sample = doc.tobytes()
            started=request('api/start', sample, {**post,'Content-Type':'application/pdf','X-Base':'https://offline.invalid/v1',
                'X-Protocol':'responses','X-Model':'gpt-6.3-astra','X-Api-Key':'offline-only','X-Filename':'fixture.pdf'})
            ident=started['id']
            folder = workbench['JOBS']/ident
            ledger=folder/'网页/live/events.jsonl'
            for version,title in enumerate(('首稿中文标题','第一轮中文标题','第二轮中文标题'),1):
                view=wait_for('reviewing',version)
                assert view['canChat'] and view['active'] and view['canConfirmReview']
                assert view['reviewTurn']==5+3*(version-1)
                assert 'end' not in {e['event'] for e in rows(ledger)}
                proof=request(f'proof?id={ident}&v={version}')
                verify_pdf(proof,title)
                assert (title in request(f'markdown?id={ident}').decode())
                checkpoint = sum(e['event']=='request' for e in rows(ledger))
                time.sleep(1)
                assert sum(e['event']=='request' for e in rows(ledger))==checkpoint
                if stop_after_draft:
                    request('api/stop',{'id':ident},post)
                    wait_for('stopped')
                    assert not (folder/'网页/确认交付.json').exists()
                    verify_pdf(request(f'proof?id={ident}&v=1'),title)
                    print('PASS: stop during review preserves the draft')
                    return
                if version<3:
                    request('api/confirm-review',{'id':ident,'version':version+1,'turn':view['reviewTurn']},post,expected=400)
                    msg='请改为'+('第一轮中文标题' if version==1 else '第二轮中文标题')
                    request('api/message',{'id':ident,'text':msg},post)
                else:
                    request('api/confirm-review',{'id':ident,'version':version,'turn':view['reviewTurn']},post)
            result=wait_for('completed')
            assert result['canDownload'] and not result['canChat'] and result['deliveryVersion']==3
            verify_pdf(request(f'download?id={ident}'),'第二轮中文标题')
            verify_pdf(request(f'proof?id={ident}&v=1'),'首稿中文标题')
            events=rows(ledger)
            assert len([e for e in events if e['event']=='review_ready'])==3
            assert len([e for e in events if e['event']=='guidance_sent'])==2
            assert len({e['sessionId'] for e in events})==1
            assert events[-1]['profileRemoved'] and events[-1]['status']=='completed'
            print('PASS: review wait, two in-conversation revisions, version downloads, confirmed delivery')
        finally:
            if ident and status()['phase'] in ('running','preparing','reviewing'):
                request('api/stop',{'id':ident},post)
                wait_for('stopped')
            server.shutdown()

with tempfile.TemporaryDirectory(dir=APP) as tmp:
    run(Path(tmp), stop_after_draft=False)
with tempfile.TemporaryDirectory(dir=APP) as tmp:
    run(Path(tmp), stop_after_draft=True)
