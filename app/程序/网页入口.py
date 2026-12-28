"""Local Aster Translate workbench. Installation files are read-only."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, unquote, parse_qs, quote
import json, os, re, runpy, secrets, socket, sys, tempfile, threading, time, webbrowser

APP=Path(__file__).resolve().parent
HOME=APP.parent
LOCAL=Path(os.environ.get('LOCALAPPDATA',''))
if not LOCAL.is_absolute() or str(LOCAL).startswith(('\\\\','//')):
    raise RuntimeError('未找到本机 LOCALAPPDATA，无法安全确定作业目录。')
JOBS=LOCAL/'AsterTranslate/jobs'
STATIC=APP/'工作台'
engine=runpy.run_path(str(HOME/'engine.py'))
Reader=runpy.run_path(str(APP/'运行记录.py'))['Reader']
markdown=runpy.run_path(str(APP/'译文导出.py'))['markdown']
guard=threading.RLock()
active={'preparing','running','reviewing','confirming','stopping'}
state=dict(id='',phase='idle',message='请选择 PDF。',filename='',model='',protocol='responses',external=False)
job=reader=out=None
closing=False
prefix='/'+secrets.token_urlsafe(24)+'/'
chat=[];chat_pos=0

def ensure_jobs():
    if JOBS.resolve()!=JOBS or JOBS.is_relative_to(HOME):
        raise ValueError('作业目录不能指向安装目录或重定向路径。')
    JOBS.mkdir(parents=True,exist_ok=True)
    if JOBS.resolve()!=JOBS:raise ValueError('本机作业目录不能是链接。')

def regular(path):
    return path.is_file() and path.resolve()==path

def last_row(path):
    if not regular(path):return {}
    with path.open('rb') as f:
        f.seek(max(0,path.stat().st_size-4096));lines=f.read().splitlines()
    try:return json.loads(lines[-1]) if lines else {}
    except ValueError:return {}

def version_index(folder,idx=None):
    """Published metadata only. File bytes are verified again on explicit download."""
    versions=[];figures=[]
    if not folder:return versions,figures
    base=folder/'作业';real=base/'real'
    if not regular(base/'source.json') or not real.is_dir() or real.resolve()!=real:return versions,figures
    try:
        if idx is None:idx=json.loads((base/'source.json').read_bytes())
        for child in real.iterdir():
            if not re.fullmatch(r'v[1-9][0-9]{0,15}',child.name) or child.resolve()!=child:continue
            try:
                marker=child/'evidence.json'
                if not regular(marker) or not regular(child/'report.json'):continue
                ev=json.loads(marker.read_bytes());n=int(child.name[1:])
                if not (ev['version']==n and ev['job_id']==idx['job_id'] and ev['source_sha256']==idx['source_sha256']
                        and (ev['status'],ev['exit_code']) in (('checked',0),('review',2))):continue
                if not regular(child/('translated.pdf' if ev['exit_code']==0 else 'translated-待复核.pdf')):continue
                versions.append(n)
                if ev.get('figure_notes_sha256') and regular(child/'figure-notes.md'):figures.append(n)
            except (OSError,ValueError,TypeError,KeyError,AttributeError):continue
    except (OSError,ValueError):return [],[]
    return sorted(versions,reverse=True),sorted(figures,reverse=True)

def confirmed_version(folder,pdf):
    if not pdf:return None
    log=folder/'网页/live/events.jsonl'
    if not regular(log):return None
    with log.open('rb') as stream:
        for line in stream:
            if b'"download"' not in line:continue
            try:e=json.loads(line)
            except ValueError:continue
            if (e.get('event')=='download' and e.get('postCloseVerified') and e.get('confirmed',True)
                    and e.get('file')=='live/下载/'+pdf.name and type(e.get('revision')) is int
                    and e.get('sha256')==engine['HASH'](pdf.read_bytes())):
                return e['revision']
    return None

def job_info(folder):
    if not re.fullmatch(r'作业-\d{8}-\d{6}-[0-9a-f]{6}',folder.name) or folder.resolve()!=folder:return None
    base=folder/'作业';real=base/'real'
    if not regular(base/'source.pdf') or not regular(base/'source.json'):return None
    idx=json.loads((base/'source.json').read_bytes());sha=idx['source_sha256']
    if not re.fullmatch('[a-f0-9]{64}',sha):return None
    source=folder/'文档名.txt';name=source.read_text(encoding='utf8')[:180] if regular(source) else '原件 '+sha[:10]
    versions,figures=version_index(folder,idx)
    saves=[]
    for f in (real/'events').glob('s*/evidence.json'):
        if regular(f) and re.fullmatch('s[1-9][0-9]*',f.parent.name):
            v=json.loads(f.read_bytes())
            if v.get('source_sha256')==sha and v.get('saved',0)>0:saves.append((int(v['revision']),int(v['page'])))
    last,page=max(saves,default=(0,0));end=last_row(folder/'中继/live.jsonl');closed=end.get('event')=='end'
    if not closed and not ports_busy() and not (folder==job and state['phase'] in active):closed=True
    style=folder/'风格.txt'
    return dict(id=folder.name,name=name,source=sha[:10],pages=idx['page_count'],savedPages=sorted({s[1] for s in saves}),lastPage=page,revision=last,version=max(versions,default=0),versions=versions,figureVersions=figures,canResume=bool(closed and last),finished=closed,style=style.read_text(encoding='utf8')[:1000] if regular(style) else '')

def proof_bytes(root,number,figure=False):
    if type(number) is not int or number<1:raise ValueError('样稿版号无效。')
    base=root/'作业';folder=base/'real'/f'v{number}'
    def read_local(p):
        if not regular(p):raise ValueError('找不到已保存版本。')
        return p.read_bytes()
    marker=read_local(folder/'evidence.json');ev=json.loads(marker);index=json.loads(read_local(base/'source.json'))
    seal=index.get('imported',{}).get(str(number))
    if seal and engine['HASH'](marker)!=seal:raise ValueError('历史版本证据不匹配。')
    if (ev['job_id']!=index['job_id'] or ev['source_sha256']!=index['source_sha256'] or ev['version']!=number
            or (ev['status'],ev['exit_code']) not in (('checked',0),('review',2))):raise ValueError('版本与原件不匹配。')
    report_raw=read_local(folder/'report.json');report=json.loads(report_raw)
    if (engine['HASH'](report_raw)!=ev['report_sha256'] or report['source_sha256']!=index['source_sha256']
            or report['status']!=ev['status']):raise ValueError('同版报告校验失败。')
    data=read_local(folder/('translated.pdf' if ev['exit_code']==0 else 'translated-待复核.pdf'))
    if engine['HASH'](data)!=ev['pdf_sha256']:raise ValueError('版本校验失败。')
    if figure:
        ref=report.get('figureNotes') or {}
        if ref.get('file')!='figure-notes.md' or not ev.get('figure_notes_sha256'):raise ValueError('本版无图签清单。')
        data=read_local(folder/'figure-notes.md')
        if not engine['HASH'](data)==ev['figure_notes_sha256']==ref.get('sha256'):raise ValueError('图签与该版 PDF 不匹配。')
    return data

def past_jobs():
    if not JOBS.is_dir() or JOBS.resolve()!=JOBS:return
    for f in JOBS.glob('作业-20*'):
        try:info=job_info(f)
        except (ValueError,OSError,KeyError,TypeError):continue
        if info:yield f,info

def previous_job(ticket):
    options=[(p,i) for p,i in past_jobs() if i['id']==ticket]
    if len(options)!=1:raise ValueError('未找到唯一的本机作业，请刷新历史列表。')
    return options[0]

def message_text(t):
    if not isinstance(t,str) or len(t)>1000 or '\x00' in t or re.search(r'\bsk-[\w-]{12,}|Bearer\s+\S+',t,re.I):raise ValueError('消息不得包含密钥，最多 1000 字。')
    return t.strip()

def conversation():
    global chat_pos
    if not job or state['external']:return []
    f=job/'网页/live/events.jsonl'
    if regular(f):
        with f.open('rb') as stream:
            stream.seek(chat_pos)
            while True:
                line=stream.readline()
                if not line.endswith(b'\n'):break
                chat_pos=stream.tell()
                if not any(tag in line for tag in (b'guidance_',b'translator_reply',b'"final"',b'"review_ready"')):continue
                try:evt=json.loads(line)
                except ValueError:continue
                typ=evt.get('event')
                if typ in ('guidance_sent','guidance_queued','guidance_error','guidance_unsent'):
                    for m in chat:
                        if m.get('id')==evt.get('id') and m['role']=='user':m['status']={'guidance_sent':'已转交中继','guidance_queued':'已排队','guidance_error':'未能排队','guidance_unsent':'未发出（任务结束前未转交）'}[typ]
                if typ=='review_ready' and state['phase'] in ('running','reviewing'):
                    turn,version=evt.get('turn'),evt.get('version')
                    if type(turn) is int and turn>0:
                        version=version if type(version) is int and version>0 else None
                        if not queued_message():
                            hint=f'样稿 v{version} 可下载。你可以在本对话中发修改要求。' if version else '暂时没有可交付的 PDF。你可以在本对话中补充要求。'
                            state.update(phase='reviewing',reviewTurn=turn,reviewVersion=version,message=hint)
                if typ in ('translator_reply','final','review_ready') and evt.get('text'):
                    text=str(evt['text'])[:8000]
                    if not chat or chat[-1]['text']!=text:chat.append(dict(role='assistant',text=text,status='最终答复' if typ=='final' else '翻译员'))
    if state['phase'] not in active:
        for m in chat:
            if m['role']=='user' and m['status'] in ('已提交','已排队'):m['status']='任务已结束，未确认发出'
    return chat[-100:]

def queued_message():
    return any(m['role']=='user' and m['status'] in ('已提交','已排队') for m in chat)

def ports_busy():
    for port in (28750,28751):
        with socket.socket() as s:
            try:s.bind(('127.0.0.1',port))
            except OSError:return True
    return False

def existing():
    global job,reader
    if not JOBS.is_dir() or JOBS.resolve()!=JOBS or not ports_busy():return
    for p in sorted(JOBS.glob('作业-20*'),reverse=True):
        if not re.fullmatch(r'作业-\d{8}-\d{6}-[0-9a-f]{6}',p.name) or p.resolve()!=p:continue
        log=p/'中继/live.jsonl'
        if not regular(log) or last_row(log).get('event')=='end':continue
        try:
            with log.open('rb') as f:first=json.loads(f.readline(4096))
            if first.get('event')!='start':continue
            job=p;reader=Reader(p);state.update(id=p.name,phase='running',filename='已有本机作业',external=True,protocol=first.get('protocol','responses'),message='只读查看。要停止请使用原启动窗口。');return
        except (ValueError,OSError):continue

def update_external():
    global out
    if not state['external'] or state['phase'] not in active:return
    end=last_row(job/'网页/live/events.jsonl')
    if end.get('event')!='end':
        if not ports_busy():state.update(phase='failed',message='原作业已退出，未确认结果。')
        return
    phase=end.get('status','failed')
    state.update(phase='stopped' if phase=='stopped' else 'failed',message='原作业已结束，请在原窗口核对。')
    if phase=='completed':
        downloads=job/'网页/live/下载'
        choices=[p for p in downloads.glob('*.pdf') if regular(p)]
        if len(choices)==1:
            with (job/'网页/live/events.jsonl').open(encoding='utf8') as f:
                event=next((e for e in map(json.loads,f) if e.get('event')=='download' and e.get('postCloseVerified') and e.get('confirmed',True)),None)
            if event and engine['HASH'](choices[0].read_bytes())==event['sha256']:
                out=choices[0];state.update(phase='completed' if event.get('status')=='checked' else 'review',deliveryVersion=event.get('revision'),message='原作业已完成，文件已核对。')

def output_folder():
    # Only allow paths owned by this server, never a path supplied by the browser.
    if job and job.parent==JOBS and job.resolve()==job:
        if out and out.parent==job/'网页/live/下载' and regular(out):
            return out.parent,'译稿所在目录'
        real=job/'作业/real'
        if real.is_dir() and real.resolve()==real:
            versions=[p for p in real.iterdir() if re.fullmatch(r'v[1-9]\d*',p.name) and p.resolve()==p and regular(p/'evidence.json') and any(regular(p/name) for name in ('translated.pdf','translated-待复核.pdf'))]
            if versions:
                v=max(versions,key=lambda p:int(p.name[1:]))
                return v,'最近排版 '+v.name+'（工作稿）'
            if (real/'events').is_dir() and (real/'events').resolve()==real/'events':
                return real/'events','已保存的修改（尚无排版 PDF）'
        if job.is_dir():return job,'本次作业（尚无排版 PDF）'
    return JOBS,'全部本机作业'

def status():
    with guard:
        update_external()
        messages=conversation()
        d=dict(state,active=state['phase'] in active,canMarkdown=bool(job and regular(job/'作业/real/manifest.json') and (job/'作业/real/events').is_dir()),canNotes=bool(job and regular(job/'交付说明.txt')),canDownload=bool(out and regular(out)))
        folder,label=output_folder()
        d['chat']=[dict(m) for m in messages]
        d['canChat']=not state['external'] and state['phase'] in ('running','reviewing')
        versions,figures=version_index(job)
        d['canConfirmReview']=not state['external'] and state['phase']=='reviewing' and state.get('reviewVersion') in versions and not queued_message()
        proof=versions[0] if versions else None
        d['canDownload']=d['canDownload'] and d.get('deliveryVersion') in versions
        matching=d.get('deliveryVersion') if d.get('deliveryVersion') else proof
        d.update(proofVersion=proof,versions=versions,figureVersions=figures,
                 figureVersion=matching if matching in figures else None,canFigureNotes=matching in figures)
        d.update(turns=0,input=0,output=0,cached=None,cacheRate=None,entries=[],outputLabel=label,outputPath=str(folder),jobsPath=str(JOBS))
        if reader:
            try:d.update(reader.snapshot())
            except Exception:d['entries']=[dict(time='',turn=0,kind='warning',text='暂时无法读取日志，翻译未受影响。')]
        return d

def work(root,source,secret,base,protocol,model,style,previous,filename,repeat_guard,cache_mode):
    global out
    def note(msg):
        with guard:
            if state['phase']!='stopping':state.update(phase='running',message=msg)
    phase='failed';msg='未完成，请查看本次日志。';pdf=None
    try:
        with tempfile.TemporaryDirectory(dir=JOBS,prefix='.upload-') as folder:
            if previous:path=previous/'作业/source.pdf'
            else:path=Path(folder)/'input.pdf';path.write_bytes(source)
            del source
            result=engine['execute'](path,secret,root,note,protocol=protocol,base=base,model=model,style=style,previous=previous,filename=filename,repeat_guard=repeat_guard,cache_mode=cache_mode,review_wait=True)
            if result:
                pdf,quality=result;phase='completed' if quality=='checked' else 'review'
                msg='译稿已保存。' if phase=='completed' else '已保存待复核稿，详见交付说明。'
            else:phase='stopped';msg='已停止。'
    except RuntimeError as e:
        msg=str(e).replace(secret,'[已隐藏]')
        if (root/'网页/STOP').exists():phase='stopped'
        elif last_row(root/'网页/live/events.jsonl').get('status')=='draft_available':phase='draft'
    except Exception:msg='本机组件或文件操作失败，未自动重发。请检查目录权限和依赖。'
    finally:
        if regular(root/'网页/重复暂停'):
            phase='stopped';msg='连续重复读取相同材料，已暂停，未发出下一次请求。可下载工作稿或从历史任务继续。'
        try:delivery=confirmed_version(root,pdf)
        except (OSError,ValueError,TypeError,AttributeError):delivery=None
        with guard:out=pdf;state.update(phase=phase,message=msg,deliveryVersion=delivery)

def start(data,filename,base,key,protocol,model,style='',previous=None,repeat_guard=False,cache_mode='auto'):
    if cache_mode not in ('auto','job'):raise ValueError('请检查缓存设置。')
    global job,out,reader,chat,chat_pos
    if not re.fullmatch(r'[A-Za-z0-9_.:/+-]{1,180}',model) or protocol not in ('chat','responses'):raise ValueError('请检查模型名和请求模式。')
    if not previous and (not filename.lower().endswith('.pdf') or b'%PDF-' not in data[:1024]):raise ValueError('请选择有效的 PDF 文件。')
    if not re.fullmatch('[!-~]{1,2048}',key) or key in style:raise ValueError('请核对 API Key，勿将密钥写入要求。')
    with guard:
        update_external()
        if closing or state['phase'] in active or ports_busy():raise ValueError('有作业仍在运行，未启动第二次翻译。')
        ticket=time.strftime('作业-%Y%m%d-%H%M%S-')+secrets.token_hex(3)
        ensure_jobs()
        job=JOBS/ticket;reader=Reader(job);out=None;chat=[];chat_pos=0
        state.update(id=ticket,phase='preparing',external=False,deliveryVersion=None,reviewVersion=None,reviewTurn=None,filename=Path(filename).name[:200],protocol=protocol,model=model,message='正在本机读取论文。')
        threading.Thread(target=work,args=(job,data,key,base,protocol,model,style,previous,state['filename'],repeat_guard,cache_mode),daemon=False).start()
        return {'ok':True,'id':ticket}

def signal_stop(root):
    while True:
        with guard:
            if job!=root or state['phase']!='stopping':return
            if (root/'网页').is_dir():
                (root/'网页/STOP').touch(exist_ok=True);return
        time.sleep(.1)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def setup(self):super().setup();self.connection.settimeout(45)
    def send(self,data,media='application/json; charset=utf-8',code=200,download=None):
        if isinstance(data,dict):data=json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(code);self.send_header('Content-Type',media);self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','same-origin')
        self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:")
        if download:self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(download,safe=''))
        self.end_headers();self.wfile.write(data)
    def dispatch(self):
        global closing
        host='127.0.0.1:'+str(self.server.server_port);url=urlsplit(self.path)
        if self.headers.get('Host')!=host or not url.path.startswith(prefix) or url.netloc:return self.send({'error':'无效入口'},code=403)
        route=url.path[len(prefix):]
        if self.command=='GET':
            if route in ('','index.html','style.css','app.js'):
                name=route or 'index.html';media={'html':'text/html','css':'text/css','js':'text/javascript'}[name.split('.')[-1]]
                return self.send((STATIC/name).read_bytes(),media+'; charset=utf-8')
            if route=='api/status':return self.send(status())
            if route=='api/history':return self.send({'jobs':sorted((info for f,info in past_jobs()),key=lambda x:x['id'],reverse=True)})
            if route in ('history-md','proof','figure-notes'):
                params=parse_qs(url.query)
                if len(params.get('id',[]))!=1:raise ValueError('缺少唯一作业编号。')
                folder,info=previous_job(params['id'][0])
                if route=='history-md':
                    try:body=markdown(folder).encode('utf-8')
                    except Exception:return self.send({'error':'没有可导出的已保存译文。'},code=409)
                    return self.send(body,'text/markdown; charset=utf-8',download='工作稿-r'+str(info['revision'])+'.md')
                if len(params.get('v',[]))!=1 or not re.fullmatch('[1-9][0-9]{0,15}',params['v'][0]):raise ValueError('请选择有效版号。')
                version=int(params['v'][0])
                if version not in info['versions']:raise ValueError('未找到该版样稿。')
                if route=='figure-notes':
                    return self.send(proof_bytes(folder,version,figure=True),'text/markdown; charset=utf-8',download=f'双语图签清单-v{version}.md')
                return self.send(proof_bytes(folder,version),'application/pdf',download=f'排版样稿-v{version}.pdf')
            if route in ('markdown','download','notes'):
                with guard:
                    if not job or parse_qs(url.query).get('id')!=[state['id']]:return self.send({'error':'作业已切换'},code=404)
                    if route=='markdown':
                        try:body=markdown(job).encode('utf-8')
                        except Exception:return self.send({'error':'当前没有可核验的已保存译文。'},code=409)
                        return self.send(body,'text/markdown; charset=utf-8',download='已保存译文.md')
                    path={'download':out,'notes':job/'交付说明.txt'}[route]
                    if not path or not regular(path):return self.send({'error':'文件尚未生成'},code=404)
                    if route=='notes':return self.send(path.read_bytes(),'text/plain; charset=utf-8')
                    data=path.read_bytes();v=state.get('deliveryVersion')
                    if not v or data!=proof_bytes(job,v):return self.send({'error':'交付稿与选定版不一致，请核对历史样稿。'},code=409)
                    return self.send(data,'application/pdf',download=path.name)
        if self.command=='POST':
            if self.headers.get('Origin')!='http://'+host or self.headers.get('X-PIT')!='1' or self.headers.get('Transfer-Encoding'):return self.send({'error':'请求来源无效，请使用启动器打开网页'},code=403)
            length=int(self.headers.get('Content-Length','0'))
            if not 0<=length<=(128*1024**2 if route=='api/start' else 16384):return self.send({'error':'文件或请求过大'},code=413)
            raw=self.rfile.read(length)
            if len(raw)!=length:raise ValueError('文件未传完。')
            if route=='api/start':
                base=engine['normalize_base'](self.headers.get('X-Base',''));key=self.headers.get('X-Api-Key','')
                if not re.fullmatch('[!-~]{1,2048}',key):raise ValueError('请填写密钥。')
                return self.send(start(raw,unquote(self.headers.get('X-Filename','')),base,key,self.headers.get('X-Protocol','responses'),self.headers.get('X-Model',''),message_text(unquote(self.headers.get('X-Style',''))),repeat_guard=self.headers.get('X-Repeat-Guard')=='1',cache_mode=self.headers.get('X-Cache-Mode','auto')))
            args=json.loads(raw or b'{}')
            if route=='api/resume':
                previous,info=previous_job(args.get('id'))
                if not info['canResume'] or info['revision']!=args.get('revision'):raise ValueError('保存点已变化或尚无已保存译文，请刷新列表。')
                return self.send(start(None,info['name'],engine['normalize_base'](args.get('base','')),args.get('key',''),args.get('protocol','responses'),args.get('model',''),message_text(args.get('style','')),previous,args.get('repeatGuard') is True,args.get('cacheMode','auto')))
            if route=='api/history-folder':
                folder,_=previous_job(args.get('id'));os.startfile(str(folder),'open');return self.send({'ok':True})
            if route=='api/message':
                with guard:
                    conversation()
                    if not job or args.get('id')!=state['id'] or state['external'] or state['phase'] not in ('running','reviewing'):raise ValueError('当前任务无法接收修改。')
                    text=message_text(args.get('text'))
                    if not text:raise ValueError('请填写要发送的消息。')
                    box=job/'传话';box.mkdir(exist_ok=True)
                    if box.resolve()!=box:raise ValueError('传话目录无效。')
                    n=1+sum(m['role']=='user' for m in chat);tmp=box/f'{n:06}.tmp'
                    item=dict(id=n,text=text,kind='message')
                    with tmp.open('x',encoding='utf8') as f:json.dump(item,f,ensure_ascii=False)
                    tmp.rename(box/f'{n:06}.json');chat.append(dict(**item,role='user',status='已提交'))
                    if state['phase']=='reviewing':
                        state.update(phase='running',message='已收到修改要求，正在同一对话中继续。')
                return self.send({'ok':True,'id':n})
            if route=='api/confirm-review':
                with guard:
                    conversation()
                    turn,version=args.get('turn'),args.get('version')
                    if (not job or args.get('id')!=state['id'] or state['external'] or state['phase']!='reviewing'
                        or type(turn) is not int or turn!=state.get('reviewTurn')
                        or type(version) is not int or version!=state.get('reviewVersion') or queued_message()):
                        raise ValueError('样稿或修改要求已更新，请刷新后确认。')
                    proof_bytes(job,version)
                    marker=job/'网页/确认交付.json'
                    if marker.parent.resolve()!=marker.parent or marker.exists():
                        raise ValueError('无法记录确认，请检查任务状态。')
                    tmp=marker.with_suffix('.tmp')
                    with tmp.open('x',encoding='utf8') as f:json.dump(dict(turn=turn,version=version),f)
                    tmp.rename(marker)
                    state.update(phase='confirming',message=f'正在核验并交付 v{version}。')
                return self.send({'ok':True})
            if route=='api/open-folder':
                with guard:
                    if args.get('id')!=state['id']:return self.send({'error':'作业已经切换，请重新点击。'},code=409)
                    if args.get('kind') not in ('output','jobs'):raise ValueError('未识别的目录类型。')
                    ensure_jobs()
                    folder=output_folder()[0] if args['kind']=='output' else JOBS
                    if not folder.is_dir() or folder.resolve()!=folder or not folder.is_relative_to(JOBS):raise ValueError('输出目录尚未就绪。')
                    try:os.startfile(str(folder),'open')
                    except OSError:raise ValueError('无法打开资源管理器，请复制页面上的路径。')
                return self.send({'ok':True})
            if route=='api/models':
                base=engine['normalize_base'](args.get('base',''));key=args.get('key','')
                if not re.fullmatch('[!-~]{1,2048}',key):raise ValueError('请填写密钥。')
                return self.send({'ok':True,'models':engine['list_models'](base,key)})
            if route=='api/stop':
                with guard:
                    if not job or state['external'] or args.get('id')!=state['id'] or state['phase'] not in ('preparing','running','reviewing'):raise ValueError('没有可由此窗口停止的当前作业。')
                    state.update(phase='stopping',message='正在停止，已发出的请求可能计费。')
                    threading.Thread(target=signal_stop,args=(job,),daemon=True).start()
                return self.send({'ok':True})
            if route=='api/shutdown':
                with guard:
                    if state['phase'] in active and not state['external']:raise ValueError('请先停止当前翻译，再关闭服务。')
                    closing=True
                self.send({'ok':True});threading.Thread(target=self.server.shutdown,daemon=True).start();return
        self.send({'error':'找不到此功能'},code=404)
    def do_GET(self):
        try:self.dispatch()
        except (BrokenPipeError,ConnectionResetError):return
        except (ValueError,RuntimeError) as e:self.send({'error':str(e)[:180]},code=400)
        except Exception:self.send({'error':'本地请求失败，请检查文件及运行环境。'},code=500)
    do_POST=do_GET

if __name__=='__main__':
    engine['runtimes']()
    ensure_jobs()
    for f in ['index.html','app.js','style.css']:
        if not regular(STATIC/f):raise SystemExit('Missing: '+f)
    existing()
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        url=f'http://127.0.0.1:{server.server_port}'+prefix
        print('请保持此窗口开启。若浏览器未打开，请将下方本机地址复制到浏览器。请勿分享地址。\n'+url,flush=True)
        try:webbrowser.open(url,new=2)
        except Exception:pass
        try:server.serve_forever()
        except KeyboardInterrupt:pass
