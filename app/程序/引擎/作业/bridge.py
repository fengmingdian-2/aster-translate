"""Fixed local prepare/page/region/save/render/view/history. No user paths.
Answer events are append-only; immutable version snapshots use the original renderer.
Only the hosting adapter selects web or real. Never expose the lane to tool callers.
"""
import base64, contextlib, hashlib, io, json, os, re, sys, zipfile
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parent
ZIP=Path(os.environ['PIT_ASSETS'])/'skills/paper-layout-zh-v1.0.zip'
SOURCE=ROOT/'source.pdf'
ZIP_SHA='6691b422e17d15c12ae45b340fbf4b2b87776ea848a90479b48d43f44f46ad59'
LIMIT=1024*1024


def check(test,reason):
    if not test:raise ValueError(reason)


def sha(b):return hashlib.sha256(b).hexdigest()
def b64(b):return base64.b64encode(b).decode('ascii')
def encode(obj):return json.dumps(obj,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()


def local(p):
    check(p.is_relative_to(ROOT) and p.resolve()==p,'path_rejected')
    return p


def checked(p,h):
    raw=local(p).read_bytes();check(sha(raw)==h,'evidence_mismatch');return raw


def write(p,b):
    with local(p).open('xb') as f:f.write(b)


def publish(p,b):
    temp=local(p.with_suffix('.pending'));write(temp,b)
    check(not local(p).exists(),'already_published');temp.rename(p)


def unique(items):
    obj=dict(items);check(len(obj)==len(items),'duplicate_key');return obj


def setup():
    index=json.loads(local(ROOT/'source.json').read_bytes())
    check(SOURCE.resolve()==SOURCE and sha(SOURCE.read_bytes())==index['source_sha256'],'wrong_source')
    check(ZIP.resolve()==ZIP and sha(ZIP.read_bytes())==ZIP_SHA,'wrong_package')
    folder=local(ROOT/'package/paper-layout-zh/scripts')
    with zipfile.ZipFile(ZIP) as archive:
        for name in ('paper.py','job.py','analyze.py','typeset_pdf.py'):
            checked(folder/name,sha(archive.read('paper-layout-zh/scripts/'+name)))
    sys.path.insert(0,str(ROOT))  # local readback helpers are also used by page/view under -I
    sys.path.insert(0,str(folder));import paper
    with paper.open_source(SOURCE) as d:
        mask=paper.pdf.PDF_PERM_COPY|paper.pdf.PDF_PERM_MODIFY
        check(d.permissions & mask==mask and len(d)==index['page_count'],'permissions_or_page_count')
    return paper,index


def cli(paper,op,w,saved=None):
    args=[op,str(SOURCE),'--work',str(w)]
    if op=='render':args.extend(['--preview','-o',str(w/'translated.pdf')])
    with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
        if op!='render':return paper.main(args)
        sys.path.insert(0,str(ROOT));import adapter,figure_notes
        notes=[];manifest=json.loads((w/'manifest.json').read_bytes())
        figures=figure_notes.Plan(manifest,saved)
        with adapter.installed(manifest,notes,figures):
            rc=paper.main(args)
        figures.report(w)
        nav=next((x for x in notes if x.get('kind')=='navigation'),{})
        nav.setdefault('differences',[]).extend(x for x in notes if x.get('kind')=='bookmark')
        write(w/'adaptation.json',encode(dict(maskChanges=[x for x in notes if x.get('kind') not in ('bookmark','navigation')],navigation=nav,adapter_sha256=sha((ROOT/'adapter.py').read_bytes()),navigation_sha256=sha((ROOT/'navigation.py').read_bytes()),figure_notes_sha256=sha((ROOT/'figure_notes.py').read_bytes()))))
        return rc


def integer(s,maximum=None):
    check(re.fullmatch('[1-9][0-9]*',s) and (maximum is None or int(s)<=maximum),'invalid_index')
    return int(s)


def version_numbers(w):
    return sorted(int(p.name[1:]) for p in w.iterdir() if re.fullmatch('v[1-9][0-9]*',p.name))


def log_numbers(w):
    folder=local(w/'events')
    return sorted(int(p.name[1:]) for p in folder.iterdir() if re.fullmatch('s[1-9][0-9]*',p.name)) if folder.exists() else []


def reserve(parent,prefix,numbers):
    parent.mkdir(exist_ok=True)
    n=max(numbers,default=0)+1
    while True:
        path=local(parent/f'{prefix}{n}')
        try:path.mkdir()
        except FileExistsError:n+=1
        else:return n,path


def item_bbox(r,blocks):
    rect=[blocks[i]['bbox'] for i in r['block_ids']]
    left,top,right,bottom=r['bbox']
    coords=[min(b[0] for b in rect),min(b[1] for b in rect),max(b[2] for b in rect),max(b[3] for b in rect)]
    return [max(0,min(1000,round((v-origin)*1000/w,4))) for v,origin,w in zip(coords,[left,top]*2,[right-left,bottom-top]*2)]


def item(r,blocks,value):
    if isinstance(value,str) and value in ('keep','review'):
        return dict(decision=value,items=[])
    if isinstance(value,list):
        check(len(value)==3,'expected_text_zh_confidence')
        value=dict(zip(('text','zh','confidence'),value))
    check(isinstance(value,dict),'expected_region_object')
    if 'decision' not in value:
        check(r.get('block_ids'),'explicit_item_bbox_required')
        ref=blocks[r['block_ids'][0]]
        value=dict(decision='ocr',items=[dict({'bbox':item_bbox(r,blocks),'rotate':ref['rotate'],'bold':ref['bold']},**value)])
    check(value.get('decision') in ('keep','review','ocr') and set(value)<={'decision','reason','items'},'invalid_decision')
    seq=value.get('items',[])
    check(isinstance(seq,list) and len(seq)<=300,'invalid_items')
    if value['decision']=='ocr':check(seq,'missing_items')
    for part in seq:
        check(isinstance(part,dict) and set(part)<={'text','zh','confidence','bbox','rotate','bold','display'},'bad_item_keys')
        check(part.get('display','auto') in ('auto','note','overlay'),'bad_display')
        check(all(isinstance(part.get(k),str) and 0<len(part[k])<=32768 for k in ('text','zh')),'missing_text_or_zh')
        check(type(part.get('confidence')) in (float,int) and 0<=part['confidence']<=1,'missing_confidence')
        box=part.get('bbox');check(isinstance(box,list) and len(box)==4 and all(type(x) in (float,int) and 0<=x<=1000 for x in box),'bad_region_coordinates')
        check(box[0]<box[2] and box[1]<box[3] and part.get('rotate',0) in (0,90,180,270) and type(part.get('bold',False)) is bool,'bad_box_or_style')
    return value


def snapshot(w,state):
    saved={n:dict(translations={},regions={}) for n in range(1,state['pages']+1)};history=[]
    for n in log_numbers(w):
        folder=local(w/'events'/f's{n}');proof=local(folder/'evidence.json')
        if not proof.exists():continue
        raw=proof.read_bytes()
        if n<=len(legacy['events']):check(sha(raw)==legacy['events'][n-1],'wrong_legacy_event')
        meta=json.loads(raw);check(meta['job_id']==state['job_id'] and meta['revision']==n and meta['source_sha256']==state['source_sha256'],'wrong_revision')
        checked(folder/'input.json',meta['input_sha256']);part=json.loads(checked(folder/'delta.json',meta['delta_sha256']))
        for kind in ('translations','regions'):saved[meta['page']][kind].update(part[kind])
        meta['ids']=list(part['translations'])+list(part['regions'])
        history.append(meta)
    check(len(history)>=len(legacy['events']) and all(x['revision']==i for i,x in enumerate(history[:len(legacy['events'])],1)),'missing_legacy_event')
    return saved,history


def summary(report,dest,page=None):
    def belongs(k):return page is None or k.startswith((f'p{page}r',f'p{page}b'))
    rendered=[k for k in report['rendered'] if belongs(k)]
    skipped={k:v for k,v in report['skipped'].items() if belongs(k)}
    review=[x for x in report['review'] if page is None or x['page']==page]
    figures={k:v for k,v in report.get('figureItems',{}).items() if belongs(k)}
    ann=[k for k,v in figures.items() if v['annotationType'] in ('legend','popup')]
    listed=[k for k,v in figures.items() if v['annotationType']=='listOnly']
    warnings=[]
    if any(v['annotationType']=='popup' for v in figures.values()):warnings.append('PDF 弹注需点击便签或打开批注列表，部分阅读器或打印不显示。')
    if any(v['annotationType']=='legend' for v in figures.values()):warnings.append('双语图例位于页内净空，原图文字保留。')
    if listed:warnings.append('部分图签仅在清单，未写入 PDF。')
    return dict(output=dest.name,status=report['status'],rendered=len(rendered),skipped=len(skipped),review=len(review),
                annotated=len(ann),annotatedIds=ann,listOnly=len(listed),listOnlyIds=listed,
                annotationWarnings=warnings,figureNotes=report.get('figureNotes'),
                skippedExamples=list(skipped.items())[:None if page else 10],reviewExamples=review[:None if page else 10],warnings=report['warnings'][:5],
                skippedIds=list(skipped),reviewIds=list(dict.fromkeys(x['id'] for x in review)),
                links_before=report['validation']['links_before'],links_after=report['validation']['links_after'])


def proof_at(w,state,n):
    folder=local(w/f'v{n}');entry=legacy['versions'].get(str(n));path=local(folder/'evidence.json')
    proof=json.loads(checked(path,entry['sha256']) if entry else path.read_bytes())
    check(proof['job_id']==state['job_id'] and proof['source_sha256']==state['source_sha256'] and proof['version']==n,'wrong_version')
    return proof


def latest(w,state):
    for n in reversed(version_numbers(w)):
        if local(w/f'v{n}/evidence.json').is_file():return proof_at(w,state,n)


def stored(w,proof,page):
    name=f'{page:04}.json'
    if not proof or name not in proof['answers']:return dict(translations={},regions={})
    return json.loads(checked(w/f"v{proof['version']}"/'answers'/name,proof['answers'][name]))


def read_report(w,proof):
    if not proof:return {}
    return json.loads(checked(w/f"v{proof['version']}"/'report.json',proof['report_sha256']))


def result_state(report):
    groups={}
    def add(k,state,reason=None):
        groups.setdefault(k.split('.')[0],[]).append((state,reason))
        if '.' in k:groups[k]=[(state,reason)]
    for k in report.get('kept',[]):add(k,'kept')
    for k in report.get('rendered',[]):add(k,'rendered')
    for k,reason in report.get('skipped',{}).items():add(k,'skipped',reason)
    for row in report.get('review',[]):
        k,reason=row['id'],row['reason']
        item=re.match(re.escape(k)+r'\.\d+(?=:)',reason)
        add(item[0] if item else k,'review',reason)
    for k,info in report.get('figureItems',{}).items():
        outcome=info['annotationType']
        if outcome=='overlay':continue
        state='annotated' if outcome in ('legend','popup') else 'listOnly'
        if k in groups:
            parent=k.split('.')[0]
            for entry in groups[k]:
                if entry in groups[parent]:groups[parent].remove(entry)
            del groups[k]
        add(k,state,info.get('reason'))
    for k,rows in groups.items():
        states={v[0] for v in rows}
        groups[k]=('partial' if len(states)>1 else rows[0][0],next((v[1] for v in rows if v[1]),None))
    return groups


def submitted(v):return v.get('zh') if isinstance(v,dict) else v


def readback(old,value,text):
    # This is a native glyph substring check, not a claim about OCR or visibility.
    if old!='rendered':return 'notAttempted' if old!='unverified' else 'unknown'
    if text is None or not isinstance(value,str):return 'unknown'
    def clean(s):return re.sub(r'\s','',s).replace('\xad','-')
    needle=clean(re.sub(r'\*\*|\||\^','',value))
    return 'match' if needle and needle in clean(text) else 'notFound'


def item_details(region,answer,states,chars,figures=None,page=None):
    import pymupdf as pdf
    x,y,x1,y1=region['bbox'];result=[]
    for i,v in enumerate(answer.get('items',[]),1):
        k=region['id']+'.'+str(i);old,reason=states.get(k,('unverified',None))
        box=pdf.Rect([a+t*extent/1000 for t,a,extent in zip(v['bbox'],[x,y]*2,[x1-x,y1-y]*2)])
        actual=''.join(c for c,pt in chars if pt in box)
        detail=dict(item=i,status=old,readback=readback(old,v['zh'],actual))
        info=(figures or {}).get(k)
        if info:
            detail.update(annotationType=info['annotationType'],annotationBox=info.get('annotationBox'))
            if old=='annotated':
                import figure_notes
                try:text=figure_notes.read_note(page,info) if page is not None else None
                except Exception:text=None
                detail['annotationText']=text
                expected=info['marker']+v['text']+'→'+v['zh']
                detail['readback']='unknown' if text is None else 'match' if re.sub(r'\s','',expected)==re.sub(r'\s','',text) else 'notFound'
        if reason:detail['reason']=reason
        if detail['readback']=='notFound':detail['actualText']=actual
        result.append(detail)
    return result


def title_status(prev,title):
    s=submitted(prev)
    return 'rendered' if isinstance(s,str) and s.replace('**','').replace('|',' ')==title else 'unverified'


def number_hint(src,dst):
    # Advisory only. Never infer which measured quantity a number belongs to.
    if not isinstance(dst,str):return None
    nums=r'[+−-]?\d+(?:[.,·]\d+)*(?:[%％])?'
    def tokens(t):return re.findall(nums,t.replace('−','-').replace('％','%'))
    before,after=tokens(src),tokens(dst)
    sup=lambda t:re.findall(r'\^([^\^|]+)\^',t)
    if before==after and sup(src)==sup(dst):return None
    return dict(source=before,submitted=after,orderOnly=before!=after and Counter(before)==Counter(after),
                sourceSuperscripts=sup(src),submittedSuperscripts=sup(dst))


def compare(w,p,page,saved,proof,only=None):
    import pymupdf as pdf
    report=read_report(w,proof);status=result_state(report);previous=stored(w,proof,p)
    output=None;toc=[];rows=[]
    if proof:
        name='translated.pdf' if proof['exit_code']==0 else 'translated-待复核.pdf'
        raw=checked(w/f"v{proof['version']}"/name,proof['pdf_sha256'])
        output=pdf.open(stream=raw,filetype='pdf');toc=output.get_toc()
    try:
        rendered=output[p-1] if output else None
        # Read native characters, not /ActualText substitutions or the saved
        # answer. A source box may contain neighbours; never call this OCR.
        chars=[]
        if rendered is not None:
            for b in rendered.get_text('rawdict',flags=pdf.TEXTFLAGS_TEXT|pdf.TEXT_IGNORE_ACTUALTEXT)['blocks']:
                for line in b.get('lines',[]):
                    for span in line['spans']:
                        for c in span['chars']:
                            rect=pdf.Rect(c['bbox']);chars.append((c['c'],(rect.tl+rect.br)*.5))
        for kind in ('blocks','regions'):
            field='translations' if kind=='blocks' else 'regions'
            for block in page[kind]:
                k=block['id']
                if only is not None and k not in only:continue
                answer=saved[field].get(k);prev=previous[field].get(k)
                default='kept' if block.get('action')=='keep' else 'unsaved' if prev is None else 'unverified'
                old,reason=status.get(k,(default,None))
                now='pending' if answer!=prev else old
                item={key:block[key] for key in ('id','text','bbox','action','role','reason','block_ids') if key in block}
                if kind=='blocks' and block['action']=='review':
                    item.update(text=None,regionIds=[r['id'] for r in page['regions'] if k in r.get('block_ids',[])])
                    if only is None:continue
                if kind=='regions':item.update(action='review',role='region',text=None)
                actual=None
                if output and 'bbox' in block:
                    box=pdf.Rect(block['bbox']);actual=''.join(c for c,center in chars if center in box)
                elif output and k.startswith('toc') and k[3:].isdigit() and 1<=int(k[3:])<=len(toc):
                    actual=toc[int(k[3:])-1][1]
                    if old=='unverified':
                        old=title_status(prev,actual);now='pending' if answer!=prev else old
                item.update(saved=answer,actualText=actual,status=now,renderStatus=old,
                            renderRevision=proof['revision'] if proof else None,reason=reason or block.get('reason'))
                if prev!=answer:item['submittedInVersion']=prev
                if kind=='regions' and prev and prev.get('decision')=='ocr':
                    details=item_details(block,prev,status,chars,report.get('figureItems'),rendered)
                    item['itemStatus']=details
                    checks={x['readback'] for x in details}
                    item['readback']=next(iter(checks)) if len(checks)==1 else 'mixed'
                else:item['readback']=readback(old,submitted(prev),actual)
                if field=='translations':
                    hint=number_hint(block['text'],answer.get('zh') if isinstance(answer,dict) else answer)
                    if hint:item['numberHint']=hint
                elif answer:
                    hints=[dict(item=i,**hint) for i,v in enumerate(answer.get('items',[]),1)
                           if (hint:=number_hint(v['text'],v['zh']))]
                    if hints:item['numberHint']=hints
                rows.append(item)
    finally:
        if output:output.close()
    return rows


def progress(w,manifest,saved,proof):
    status=result_state(read_report(w,proof));groups={p:set() for p in saved}
    titles={}
    if manifest.get('bookmarks') and proof:
        import pymupdf as pdf
        name='translated.pdf' if proof['exit_code']==0 else 'translated-待复核.pdf'
        with pdf.open(stream=checked(w/f"v{proof['version']}"/name,proof['pdf_sha256']),filetype='pdf') as d:
            titles={f'toc{i}':item[1] for i,item in enumerate(d.get_toc(),1)}
    for b in manifest['blocks']+manifest['bookmarks']:
        if b['action']=='translate':groups[b['page']].add(b['id'])
    for r in manifest['regions']:groups[r['page']].add(r['id'])
    out=[]
    for p,items in saved.items():
        prev=stored(w,proof,p);old={**prev['regions'],**prev['translations']};new={**items['regions'],**items['translations']}
        for k in set(old)&set(titles):status.setdefault(k,(title_status(old[k],titles[k]),None))
        ids=groups[p]|set(old)|set(new)
        counts=Counter('pending' if old.get(k)!=new.get(k) else status.get(k,('unverified' if k in old else 'unsaved',))[0] for k in ids)
        out.append(dict(page=p,total=len(ids),saved=len(new),**{k:counts[k] for k in ('rendered','annotated','listOnly','partial','kept','skipped','review','pending','unverified','unsaved')}))
    return out


def version(w,state,n,page=None):
    folder=local(w/f'v{n}');entry=legacy['versions'].get(str(n));proof=proof_at(w,state,n)
    report=json.loads(checked(folder/'report.json',proof['report_sha256']))
    dest=local(folder/('translated.pdf' if proof['exit_code']==0 else 'translated-待复核.pdf'))
    expected=entry['originalOutput'] if entry else str(dest)
    check(report['output']==expected and Path(expected).name==dest.name and report['status']==proof['status'],'wrong_report')
    checked(dest,proof['pdf_sha256'])
    if proof.get('figure_notes_sha256'):
        checked(folder/'figure-notes.md',proof['figure_notes_sha256'])
        check(report['figureNotes']['sha256']==proof['figure_notes_sha256'],'wrong_figure_notes')
    for name,h in proof['answers'].items():
        check(re.fullmatch(r'\d{4}\.json',name),'wrong_answer');checked(folder/'answers'/name,h)
    result={k:v for k,v in proof.items() if k not in ('answers','previews','events')}
    result['report']=summary(report,dest,page)
    if proof.get('adaptation_sha256') and not entry:
        nav=json.loads(checked(folder/'adaptation.json',proof['adaptation_sha256'])).get('navigation')
        if nav:
            diffs=nav.get('differences',[])
            nav['differenceCount']=len(diffs)
            nav['differences']=[x for x in diffs if x.get('page',page)==page] if page else diffs[:10]
            result['report']['navigation']=nav
    if page:
        name=f'{page:04}.png';digest=proof['previews'][name]
        result.update(page=page,preview=b64(checked(folder/'preview'/name,digest)),preview_sha256=digest)
    return proof['exit_code'],result


def render(paper,w,state,index,saved,history):
    check(history,'no_answers')
    n,folder=reserve(w,'v',version_numbers(w))
    # Exact prepared snapshot, without API cache or a previous version's answers.
    (folder/'answers').mkdir();(folder/'pages').mkdir()
    write(folder/'manifest.json',checked(w/'manifest.json',index['manifest_sha256']))
    for name,h in index['pages'].items():write(folder/'pages'/name,checked(w/'pages'/name,h))
    ids={}
    for p,items in saved.items():
        if not any(items.values()):continue
        raw=encode(items);name=f'{p:04}.json'
        write(folder/'answers'/name,raw);ids[name]=sha(raw)
    code=cli(paper,'render',folder,saved);check(code in (0,2),'render_failed')
    dest=folder/('translated.pdf' if code==0 else 'translated-待复核.pdf')
    report_bytes=local(folder/'report.json').read_bytes();report=json.loads(report_bytes)
    check(report['source_sha256']==state['source_sha256'] and Path(report['output'])==dest and report['status']==('checked' if code==0 else 'review'),'wrong_output')
    previews={};import pymupdf as pdf
    with pdf.open(dest) as doc:
        check(len(doc)==state['pages'],'wrong_page_count')
        for pg in doc:
            name=f'{pg.number+1:04}.png';png=local(folder/'preview'/name).read_bytes()
            factor=min(1.6,1800/max(pg.rect.width,pg.rect.height))
            check(pg.get_pixmap(matrix=pdf.Matrix(factor,factor),alpha=False).tobytes('png')==png,'preview_mismatch')
            previews[name]=sha(png)
    proof=dict(state,version=n,revision=history[-1]['revision'],status=report['status'],exit_code=code,pdf_sha256=sha(dest.read_bytes()),
               report_sha256=sha(report_bytes),previews=previews,answers=ids,events=[e['input_sha256'] for e in history],
               adaptation_sha256=sha((folder/'adaptation.json').read_bytes()))
    if report.get('figureNotes'):
        digest=report['figureNotes']['sha256'];checked(folder/'figure-notes.md',digest)
        proof['figure_notes_sha256']=digest
    publish(folder/'evidence.json',encode(proof));return version(w,state,n)


def run():
    global legacy
    args=sys.argv[1:];check(len(args)>=2 and args[0] in ('web','real','check'),'invalid_lane')
    lane,op,*args=args;w=local(ROOT/lane);paper,index=setup();pages=index['page_count']
    job=index['job_id'] if lane=='real' else index['job_id'].replace('-real-',f'-{lane}-')
    legacy=dict(versions={},events=[])
    if lane=='real' and index.get('resume'):check(index.get('imported'),'missing_import_evidence')
    if lane=='real' and index.get('imported'):
        for n,h in index['imported'].items():
            check(n.isdecimal() and 0<int(n)<=index['resume']['version'],'bad_import_number')
            d=local(w/('v'+n));ev=json.loads(checked(d/'evidence.json',h))
            check(ev['version']==int(n) and ev['job_id']==job and ev['source_sha256']==index['source_sha256'],'bad_import')
            report=json.loads(checked(d/'report.json',ev['report_sha256']))
            legacy['versions'][n]=dict(sha256=h,originalOutput=report['output'])
    full=op=='page' and len(args) in (3,4,5) and args[2]=='saved'
    requested=0;only=None;history_page=None
    if full:
        if len(args)>=4 and args[3]!='0':requested=integer(args[3])
        if len(args)==5:only={args[4]}
        args=args[:2]
    if op=='history' and len(args) in (2,3):
        if args[1]!='0':history_page=integer(args[1],pages)
        if len(args)==3:only={args[2]}
        args=args[:1]
    arity={'prepare':0,'page':2,'region':2,'save':2,'render':1,'view':3,'history':1}
    check(arity.get(op)==len(args) and (op=='prepare' or args[0]==job),'invalid_operation_or_job')
    state=dict(ok=True,job_id=job,source_sha256=index['source_sha256'],zip_sha256=ZIP_SHA,pages=pages)
    if op=='prepare' and not (w/'manifest.json').exists():check(cli(paper,'prepare',w)==0,'prepare_failed')
    manifest=json.loads(checked(w/'manifest.json',index['manifest_sha256']))
    regs={r['id']:r for r in manifest['regions']};blocks={b['id']:b for b in manifest['blocks']+manifest['bookmarks']}
    if op=='view':
        n=integer(args[1]);p=integer(args[2],pages);code,out=version(w,state,n,p)
        proof=proof_at(w,state,n);name=f'{p:04}.json'
        page=json.loads(checked(w/'pages'/name,index['pages'][name]))
        out['rows']=compare(w,p,page,stored(w,proof,p),proof)
        return code,out
    saved,history=snapshot(w,state);counts=[sum(len(v) for v in s.values()) for s in saved.values()];revision=history[-1]['revision'] if history else 0
    proof=proof_at(w,state,requested) if requested else latest(w,state)
    current=proof['version'] if proof else None
    if op=='prepare':
        return 0,dict(state,revision=revision,regionCounts=[sum(r['page']==p for r in regs.values()) for p in range(1,pages+1)],savedCounts=counts,
            blockActions=Counter(b['action'] for b in blocks.values()),regionReasons=Counter(r['reason'] for r in regs.values()))
    if op=='history':
        versions=[]
        for n in version_numbers(w):
            marker=local(w/f'v{n}/evidence.json')
            if not marker.exists():continue
            entry=legacy['versions'].get(str(n));proof=json.loads(checked(marker,entry['sha256']) if entry else marker.read_bytes());check(proof['job_id']==job and proof['version']==n and proof['source_sha256']==index['source_sha256'],'wrong_version')
            versions.append({k:proof[k] for k in ('version','revision','status','exit_code','pdf_sha256','report_sha256')})
        events=[]
        for record in history:
            if history_page and record['page']!=history_page:continue
            if only and not only.intersection(record['ids']):continue
            row={k:record[k] for k in ('page','revision','ids')}
            if only:
                delta=json.loads(checked(w/'events'/f"s{record['revision']}"/'delta.json',record['delta_sha256']))
                row['value']={**delta['regions'],**delta['translations']}[next(iter(only))]
            events.append(row)
        return 0,dict(state,revision=revision,version=current,savedCounts=counts,versions=versions,events=events,progress=progress(w,manifest,saved,proof))
    if op=='render':return render(paper,w,state,index,saved,history)
    if op=='region':
        rid=args[1];check(rid in regs,'unknown_region');region=regs[rid];name=f'regions/{rid}.png'
        check(not region['local_only'] and region['image']==name,'local_only')
        return 0,dict(state,revision=revision,region=region,page=region['page'],saved=saved[region['page']]['regions'].get(rid),
                      png=b64(checked(w/name,region['sha256'])),png_sha256=region['sha256'])
    p=integer(args[1],pages);name=f'{p:04}.json';page=json.loads(checked(w/'pages'/name,index['pages'][name]))
    if op=='page':
        answer=stored(w,proof,p) if requested else saved[p]
        rows=compare(w,p,page,answer,proof,only)
        if only:
            check(rows,'unknown_id_on_page')
            answer={k:{i:v for i,v in vals.items() if i in only} for k,vals in answer.items()}
        if full:return 0,dict(state,version=current,revision=revision,page=dict(number=p),saved=answer,rows=rows)
    if op=='page':
        data=[]
        x,y,right,bottom=index['pageBoxes'][p-1]
        for r in page['regions']:
            b=blocks[r['block_ids'][0]] if r['block_ids'] else {'rotate':0,'bold':False};entry=dict(id=r['id'],bbox=[round(1000*(v-origin)/d) for v,origin,d in zip(r['bbox'],[x,y]*2,[right-x,bottom-y]*2)])
            if not r['block_ids']:entry['explicitBoxRequired']=True
            if len(r['block_ids'])>1:entry['multi']=len(r['block_ids'])
            if b['rotate']:entry['rotate']=b['rotate']
            if b['bold']:entry['bold']=True
            data.append(entry)
        pic=f'{p:04}.png';h=index['images'][pic]
        native=[b for b in page['blocks'] if b['action']!='review']
        return 0,dict(state,version=current,revision=revision,rows=rows,page=dict(number=p,coordinates='page1000',blockCoordinates='pt',regions=data,blocks=native,
            blockActions=Counter(b['action'] for b in page['blocks']),regionReasons=Counter(r['reason'] for r in page['regions'])),
            page_sha256=index['pages'][name],saved={k:v['decision'] for k,v in saved[p]['regions'].items()},savedTranslations=list(saved[p]['translations']),png=b64(checked(ROOT/'source'/pic,h)),png_sha256=h)
    raw=sys.stdin.buffer.read(LIMIT+1);check(0<len(raw)<=LIMIT,'input_size')
    obj=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=unique,parse_constant=lambda _:check(False,'nonfinite'))
    check(isinstance(obj,dict) and set(obj)<={'translations','regions','adjust'},'invalid_delta')
    return save_delta(w,state,p,page,manifest,blocks,regs,saved,revision,raw,obj,proof)


def save_delta(w,state,p,page,manifest,blocks,regs,saved,revision,raw,obj,proof):
    requested=obj.get('translations',{});entries=obj.get('regions',{});adjust=obj.get('adjust',{})
    check(all(isinstance(d,dict) for d in (requested,entries,adjust)) and (requested or entries or adjust),'empty_or_bad_delta')
    tr={};values={};rejected=[]
    for k,v in requested.items():
        try:
            check(k in blocks,'unknown_block')
            check(blocks[k]['page']==p,'wrong_page')
            check(blocks[k]['action']!='review','use_region_instead')
            check((isinstance(v,str) and v.strip()) or (isinstance(v,dict) and set(v)<={'keep','zh','verified_numbers'} and
                isinstance(v.get('zh',''),str) and isinstance(v.get('verified_numbers',''),str) and
                type(v.get('keep',False)) is bool and (v.get('keep') is True or v.get('zh','').strip())),'invalid_translation')
            tr[k]=v
        except ValueError as exc:rejected.append(dict(id=k,reason=str(exc),field='translations'))
    for k in dict.fromkeys([*entries,*adjust]):
        try:
            check(k in regs,'unknown_region');check(regs[k]['page']==p,'wrong_page')
            check(not (k in entries and k in adjust),'conflicting_region_adjust')
            if k in entries:values[k]=item(regs[k],blocks,entries[k]);continue
            change=adjust[k]
            check(isinstance(change,dict) and set(change)=={'item','bbox'} and type(change['item']) is int,'invalid_adjust')
            old=saved[p]['regions'].get(k);check(old and old.get('decision')=='ocr' and 1<=change['item']<=len(old['items']),'missing_saved_item')
            copy=json.loads(encode(old));copy['items'][change['item']-1]['bbox']=change['bbox'];values[k]=item(regs[k],blocks,copy)
        except (ValueError,TypeError,KeyError) as exc:rejected.append(dict(id=k,reason=str(exc)[:100],field='regions' if k in entries else 'adjust'))
    keys=set(values)|set(tr);prior=set(saved[p]['regions'])|set(saved[p]['translations'])
    meta=dict(state,revision=revision,page=p,saved=len(keys),revised=len(keys&prior),pageSaved=len(keys|prior),
              pageRegions=len(page['regions']),acceptedIds=sorted(keys),partial=bool(keys and rejected),rejected=rejected,
              saveStatus='rejected' if not keys else 'partial' if rejected else 'saved')
    if keys:
        rev,event=reserve(w/'events','s',log_numbers(w));delta=encode(dict(translations=tr,regions=values))
        write(event/'input.json',raw);write(event/'delta.json',delta)
        meta.update(revision=rev,input_sha256=sha(raw),delta_sha256=sha(delta))
        publish(event/'evidence.json',encode(meta))
        saved[p]['translations'].update(tr);saved[p]['regions'].update(values)
    return 0,dict(meta,version=proof['version'] if proof else None,
                  rows=compare(w,p,page,saved[p],proof,keys|{r['id'] for r in rejected}),
                  progress=progress(w,manifest,saved,proof))


if __name__=='__main__':
    try:code,res=run()
    except (Exception,SystemExit) as exc:
        msg=str(exc);code,res=1,dict(ok=False,error=msg if isinstance(exc,ValueError) and re.fullmatch('[a-z_]{1,64}',msg) else type(exc).__name__)
    sys.stdout.buffer.write(encode(res));sys.exit(code)
