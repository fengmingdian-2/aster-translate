"""Local Windows entry. The user key reaches the relay via a one-shot stdin pipe only."""
from pathlib import Path
import os, sys, shutil, subprocess, json, hashlib, re, runpy
from urllib.parse import urlsplit

HERE=Path(__file__).resolve().parent
ENGINE=HERE/'程序/引擎'
ASSETS=HERE/'运行素材'
PROTOCOLS={'responses':'Responses  ·  /v1/responses（默认）','chat':'Chat Completions  ·  /v1/chat/completions'}
HASH=lambda b:hashlib.sha256(b).hexdigest()
HIDDEN=getattr(subprocess,'CREATE_NO_WINDOW',0)

def node_runtime():
    node=os.environ.get('ASTER_NODE') or shutil.which('node.exe')
    if not node or not Path(node).is_absolute() or not Path(node).is_file():
        raise RuntimeError('找不到 Node.js 24 或更高版本。')
    return str(Path(node).resolve())

def runtimes():
    import pymupdf, PIL
    node=node_runtime()
    chrome=os.environ.get('ASTER_CHROME')
    if not chrome:
        chrome=next((p for k in ('ProgramFiles','LOCALAPPDATA','ProgramFiles(x86)') if os.environ.get(k)
                     for p in [Path(os.environ[k])/'Google/Chrome/Application/chrome.exe'] if p.is_file()),None)
    if not chrome or not Path(chrome).is_absolute() or not Path(chrome).is_file():
        raise RuntimeError('找不到 Google Chrome，请检查安装或 ASTER_CHROME。')
    py=Path(sys.executable)
    if not py.is_absolute() or not py.is_file():raise RuntimeError('缺少 Python 解释器。')
    env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','LOCALAPPDATA','PROGRAMFILES','PROGRAMFILES(X86)','COMSPEC','PATH','PATHEXT','SYSTEMDRIVE','TEMP','TMP','USERPROFILE','APPDATA'}}
    env.update(PIT_CHROME=str(Path(chrome).resolve()),PIT_PYTHON=str(py),PIT_ASSETS=str(ASSETS))
    return py,node,env

def copy_engine(dest):
    files={'中继':['start.mjs','relay.mjs','responses.mjs','models.mjs'],'观察器':['peek.mjs'],
           '网页':['run.mjs','service.mjs','compact.mjs','coverage.mjs','tools.mjs','delivery.mjs','browser.mjs','proxy.mjs','evidence.mjs'],
           '作业':['init.py','bridge.py','adapter.py','navigation.py','figure_notes.py']}
    for folder,names in files.items():
        for name in names:
            src=ENGINE/folder/name; dst=dest/folder/name
            if not src.is_file() or src.resolve()!=src:raise RuntimeError('缺少必要的本机组件：'+name)
            dst.parent.mkdir(parents=True,exist_ok=True)
            with dst.open('xb') as f:f.write(src.read_bytes())

def result(root):
    events=[json.loads(line) for line in (root/'网页/live/events.jsonl').read_bytes().splitlines()]
    if events[-1].get('status')=='draft_available':raise RuntimeError('未确认选稿。仅有工作稿，请在作业目录中核对，不算已交付。')
    if events[-1].get('status')=='no_selection':raise RuntimeError('Agent 未选定可用的交付版本。可在本次作业中查看记录。')
    if events[-1].get('status')!='completed':raise RuntimeError('任务已停止，工作稿仍保存在当前作业。')
    downloads=[e for e in events if e.get('event')=='download' and e.get('postCloseVerified') and e.get('confirmed',True)]
    if len(downloads)!=1:raise RuntimeError('Agent 尚未交付可核验的 PDF。请查看本次作业。')
    d=downloads[0]; pdf=(root/'网页'/d['file']).resolve()
    if pdf.parent!=root/'网页/live/下载' or pdf.suffix.lower()!='.pdf' or HASH(pdf.read_bytes())!=d['sha256']:
        raise RuntimeError('交付文件未通过完整性核对。')
    v=root/'作业/real'/('v'+str(int(d['revision'])))
    raw=(v/'report.json').read_bytes();report=json.loads(raw)
    ev=json.loads((v/'evidence.json').read_bytes());idx=json.loads((root/'作业/source.json').read_bytes())
    if not (ev['job_id']==idx['job_id']==d['job_id'] and ev['source_sha256']==idx['source_sha256']==report['source_sha256']
            and ev['version']==d['revision'] and ev['pdf_sha256']==d['sha256'] and HASH(raw)==ev['report_sha256']==d['report_sha256']
            and ev['status']==d['status']==report['status']):raise RuntimeError('版本报告与交付件不一致。')
    findings=['交付版本：v'+str(d['revision']),'脚本状态：'+str(d['status'])+'（不代表人工审校）','',
              *[r['text'] for r in events if r.get('event')=='final'],'','排版器记录：']
    if ev.get('figure_notes_sha256'):
        figure_file=v/'figure-notes.md'
        if (figure_file.is_file() and figure_file.resolve()==figure_file and
            HASH(figure_file.read_bytes())==ev['figure_notes_sha256']==report.get('figureNotes',{}).get('sha256')):
            findings.append(f"同版双语图签清单：作业/real/v{d['revision']}/figure-notes.md。图例、点击批注及仅列清单不等于图内原位替换。")
        else:findings.append('同版图签清单缺失或校验失败；PDF 可独立核对。')
    findings.extend(f"{k}：{v}" for k,v in report.get('skipped',{}).items())
    findings.extend(f"第 {i.get('page','?')} 页 {i.get('id','')}：{i.get('reason','')}" for i in report.get('review',[]))
    findings.extend(str(v) for v in report.get('warnings',[])+report.get('validation',{}).get('alerts',[]))
    if report.get('navigation',{}).get('differences'):findings.append('链接差异：'+json.dumps(report['navigation']['differences'],ensure_ascii=False))
    summary=root/'交付说明.txt'
    if not summary.exists():
        with summary.open('x',encoding='utf-8-sig') as target:target.write('\n'.join(findings))
    return pdf,d.get('status')

def normalize_base(value):
    value=value.strip().rstrip('/')
    try:
        u=urlsplit(value);port=u.port
    except ValueError:raise ValueError('请检查服务基址和端口。')
    if u.scheme!='https' or not u.hostname or u.username is not None or u.query or u.fragment or not re.fullmatch(r'[A-Za-z0-9.-]+(?::[0-9]+)?',u.netloc) or not re.fullmatch(r'(/[A-Za-z0-9._~-]+)*',u.path) or '..' in u.path:raise ValueError('请填写 HTTPS 服务基址，不含密钥、参数或空格。')
    path=re.sub(r'/(?:chat/completions|responses|models)$','',u.path) or '/v1'
    return 'https://'+u.netloc+path

def list_models(base,secret):
    node=node_runtime()
    env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','SYSTEMDRIVE'}}
    env['PIT_BASE']=normalize_base(base)
    try:
        proc=subprocess.run([node,ENGINE/'中继/models.mjs'],input=secret.encode('ascii'),env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=HIDDEN,timeout=25)
        result=json.loads(proc.stdout)
    except subprocess.TimeoutExpired:raise RuntimeError('读取模型列表超时，未自动重试。')
    except (OSError,ValueError):raise RuntimeError('模型列表组件未正常启动，请使用新版完整目录。')
    if result.get('models'):return result['models']
    code=result.get('error','NETWORK')
    reason={'HTTP_401':'密钥未通过认证','HTTP_403':'服务拒绝访问模型列表','HTTP_404':'此基址没有模型列表接口','HTTP_429':'请求受限','ECONNRESET':'连接被重置','ENOTFOUND':'域名解析失败','TIMEOUT':'服务超时','HTML':'返回的是网页而非模型列表','EMPTY':'没有可选模型','NOT_JSON':'响应不是有效 JSON','NO_LIST':'响应中没有模型列表','SERVICE_ERROR':'服务返回错误','TOO_LARGE':'列表超过 8 MiB'}.get(code,'无法读取模型列表')
    raise RuntimeError(f'{reason}（{code}）。可手填模型名。')

def execute(source,key,root,notify,*,offline=False,protocol='responses',base,model,style='',previous=None,filename='',repeat_guard=False,cache_mode='auto',review_wait=False):
    if protocol not in PROTOCOLS:raise RuntimeError('请选择正确的请求接口。')
    if not isinstance(model,str) or not re.fullmatch(r'[A-Za-z0-9_.:/+-]{1,180}',model):raise RuntimeError('请填写模型标识。')
    base=normalize_base(base)
    py,node,env=runtimes();root.mkdir(parents=True,exist_ok=False);copy_engine(root)
    (root/'文档名.txt').write_text(filename or source.name,encoding='utf8')
    if style:(root/'风格.txt').write_text(style,encoding='utf8')
    if review_wait:env['PIT_REVIEW_WAIT']='1'
    env.update(PIT_CACHE_MODE='job' if cache_mode=='job' else 'auto',PIT_PROTOCOL=protocol,PIT_BASE=base,PIT_MODEL=model,PIT_REPEAT_GUARD='1' if repeat_guard else '0')
    if source.suffix.lower()!='.pdf' or not source.is_file():raise RuntimeError('请选择可读取的 PDF。')
    if source.stat().st_size>128*1024**2:raise RuntimeError('文件超过 128 MiB，请选择较小的论文。')
    shutil.copyfile(source,root/'作业/source.pdf')
    def run(cmd,stdin=b''):
        return subprocess.run(cmd,cwd=root,input=stdin,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=HIDDEN).returncode
    if (root/'网页/STOP').exists():return None
    init=subprocess.run([py,'-I','-B','-X','utf8','作业/init.py'],cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=HIDDEN)
    if init.returncode:
        try:reason=json.loads(init.stdout)['error']
        except (ValueError,KeyError):reason='unknown'
        issues={'rotated_or_empty_page':'当前版本暂不支持旋转页或尺寸无效的页面。','permission_or_page_count':'请检查密码、复制和编辑权限，或页数是否超过 500 页。','pending_redactions':'此文件有未应用的删改标记，为避免泄露请先处理后再导入。','wrong_package':'本机技能包缺失或被修改，请检查解压目录。'}
        raise RuntimeError(issues.get(reason,'本机 PDF 分析失败，未调用模型。请检查文件完整性和依赖。'))
    if (root/'网页/STOP').exists():return None
    if previous:
        try:checkpoint=runpy.run_path(str(HERE/'程序/续译.py'))['restore'](previous,root)
        except Exception:raise RuntimeError('原文、存稿或版本证据不完整，无法续译。原作业保留，未调用模型。') from None
        env['PIT_RESUME']=str(checkpoint['lastSave'])
        (root/'续自.txt').write_text(previous.name,encoding='utf8')
    if (root/'网页/STOP').exists():return None
    if run([node,'中继/start.mjs','--check']):raise RuntimeError('启动检查失败。请确认没有另一项翻译正在运行。')
    if run([node,'--input-type=module','-e',"import {loadJob,resumeState,toolNames} from './网页/tools.mjs';loadJob();const s=resumeState();if((s?.lastSave??0)!==Number(process.env.PIT_RESUME||0)||!toolNames.includes('paper_select'))throw Error('unexpected history or incomplete interface')"]):raise RuntimeError('作业校验失败，未发出模型请求。')
    if offline or (root/'网页/STOP').exists():return None
    notify(PROTOCOLS[protocol]+'  ·  正在翻译与核对。')
    rc=run([node,'中继/start.mjs','--live','--stdin-key'],key.encode('ascii'))
    if (root/'网页/STOP').exists():raise RuntimeError('已停止。已保存的工作稿不会被删除。')
    if rc:
        ledger=root/'中继/live.jsonl'
        if ledger.is_file():
            with ledger.open(encoding='utf8') as log:
                failure=next((r for r in map(json.loads,log) if r.get('event')=='error'),None)
            if failure:
                http=failure.get('http');stage=failure.get('stage')
                if stage=='parse':raise RuntimeError(f"服务返回 HTTP {http}，本机解析未通过：{failure.get('error')}（{failure.get('bytesIn',0)} 字节）。未重发，可能已计费。")
                if http in (401,403):raise RuntimeError('服务未接受本次认证，请核对密钥及模型权限。未自动重发。')
                if http and 400<=http<600:raise RuntimeError(f'服务返回 HTTP {http}，任务已中断。未自动重发。')
                if stage in ('tls','connect','headers'):raise RuntimeError('连接中断，未收到服务响应头。费用未知，未自动重发。')
        raise RuntimeError('任务中断，未自动重发。请检查本地作业记录。')
    return result(root)
