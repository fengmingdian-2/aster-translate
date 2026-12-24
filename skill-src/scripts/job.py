"""Local job storage, API routing and review gates for paper-layout-zh."""
from __future__ import annotations
import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path
import pymupdf as pdf

SCHEMA = 1
DEFAULTS = dict(model='gpt-4.1-mini', base_url='https://api.openai.com/v1',
                api_key_env='PAPER_API_KEY', timeout=120, retries=2, max_tokens=8192,
                glossary={}, batch_chars=3800, batch_blocks=20, min_font=5.5,
                ocr_confidence=0.89, max_requests=80, max_images=15)


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def store(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', delete=False, dir=path.parent) as fp:
        fp.write(raw)
    os.replace(fp.name, path)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as fp:
        for chunk in iter(lambda: fp.read(1024**2), b''):
            h.update(chunk)
    return h.hexdigest()


def config(path=None):
    opts = load(path) if path else {}
    if not isinstance(opts, dict):
        raise ValueError('配置应为 JSON 对象')
    allowed = set(DEFAULTS) | {'vision_model','vision_base_url','vision_api_key_env','font','bold_font'}
    if set(opts) - allowed:
        raise ValueError('配置含不支持的字段；不要写入密钥，请使用环境变量。')
    cfg = {**DEFAULTS, **opts}
    for key in ['max_requests','max_images','batch_chars','batch_blocks']:
        if type(cfg[key]) is not int or cfg[key] < (0 if key=='max_images' else 1):
            raise ValueError(f'无效配置: {key}')
    if not 0.5 <= cfg['ocr_confidence'] <= 1 or not 3 <= cfg['min_font'] <= 24:
        raise ValueError('请检查 min_font 和 ocr_confidence。')
    if not isinstance(cfg['glossary'],dict):
        raise ValueError('glossary 应为术语到译法的映射')
    return cfg


def inside(work, name):
    path = (work / name).resolve()
    if not path.is_relative_to(work.resolve()):
        raise ValueError('作业路径越界')
    return path


def open_source(src):
    doc=pdf.open(src)
    if not doc.is_pdf or doc.needs_pass or not doc.page_count:
        doc.close()
        raise ValueError('需要可读取、未加密且非空的 PDF。')
    if any(a.type[0]==pdf.PDF_ANNOT_REDACT for page in doc for a in page.annots()):
        doc.close()
        raise ValueError('原文件存在尚未应用的删改批注，为避免暴露或误删，请先在本地处理后另存。')
    return doc


def prepare(src, work):
    from analyze import analyze
    path = work / 'manifest.json'
    if path.exists():
        job=load(path)
        if job['schema']!=SCHEMA or job['sha256']!=digest(src):
            raise ValueError('原文件或作业版本已变化。请用新的 --work 目录。')
        return job
    if work.exists() and any(work.iterdir()):
        raise ValueError('工作目录非空且没有有效任务；请指定新的空目录。')
    work.mkdir(parents=True,exist_ok=True)
    with open_source(src) as doc:
        result = analyze(doc,work)
        job = dict(schema=SCHEMA,sha256=digest(src),pages=len(doc),**result)
        job['bookmarks']=[dict(id=f'toc{i+1}',page=max(1,min(len(doc),row[2])),role='bookmark',
                              text=row[1],action='translate') for i,row in enumerate(doc.get_toc()) if row[1].strip()]
        for r in job['regions']:
            img=inside(work,r['image'])
            r['sha256']=digest(img)
            rect=pdf.Rect(r['bbox']);page=doc[r['page']-1]
            area=(page.rect*page.derotation_matrix).get_area()
            # A full-page graphic in an otherwise readable PDF must not be sent as a crop.
            r['local_only']=bool(rect.get_area() > area*.83 and not r.get('full_page'))
        ids=[b['id']for key in ('blocks','regions','bookmarks') for b in job[key]]
        if len(set(ids))!=len(ids):
            raise ValueError('解析返回了重复编号')
        for i in range(1,len(doc)+1):
            pageblocks=[b for b in job['blocks']+job['bookmarks'] if b['page']==i]
            regs=[r for r in job['regions'] if r['page']==i]
            store(work/'pages'/f'{i:04}.json',{'blocks':pageblocks,'regions':regs})
        (work/'answers').mkdir(exist_ok=True)
        store(path,job)
    return job


def answers(job,work):
    cache=work/'api-cache.json'
    data=load(cache) if cache.exists() else {'translations':{},'regions':{},'usage':[]}
    if data.get('sha256',job['sha256'])!=job['sha256']:
        raise ValueError('缓存与当前任务不符。')
    result={k:dict(data[k]) for k in ('translations','regions')}
    seen=set()
    for f in sorted((work/'answers').glob('*.json')):
        part=load(f)
        if not isinstance(part,dict) or not set(part)<=set(result):
            raise ValueError(f'{f.name} 仅支持 translations 和 regions 两个对象')
        for name,entries in part.items():
            if not isinstance(entries,dict):
                raise ValueError(f'{name} 必须是对象')
            for key,val in entries.items():
                if key in seen:
                    raise ValueError(f'人工答案重复: {key}')
                seen.add(key);result[name][key]=val
    for key,pool in [('translations',job['blocks']+job['bookmarks']),('regions',job['regions'])]:
        extra=set(result[key])-{b['id'] for b in pool}
        if extra:
            raise ValueError(f'答案包含未知编号: {sorted(extra)[:4]}')
    return data,result


def chunks(blocks,cfg):
    group=[];length=0
    for b in blocks:
        if group and (length+len(b['text'])>cfg['batch_chars'] or len(group)>=cfg['batch_blocks']):
            yield group;group=[];length=0
        group.append({k:b[k]for k in ('id','page','role','text')});length+=len(b['text'])
    if group:yield group


def run_api(job,work,cfg,send,client=None):
    from provider import Provider
    if send not in ('text','regions'):
        raise ValueError('必须显式选择 --send text 或 --send regions')
    cache,current=answers(job,work)
    stamp=hashlib.sha256(json.dumps({k:cfg.get(k) for k in ['base_url','model','vision_model','vision_base_url','glossary']},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    if cache.get('settings',stamp)!=stamp:
        raise ValueError('模型地址、模型或术语表已更改，为避免混译请指定新的 --work。')
    cache.update(sha256=job['sha256'],settings=stamp)
    client=client or Provider(cfg)
    done=images=0
    def checkpoint():
        cache['usage']=client.usage
        store(work/'api-cache.json',cache)
    wanted=[b for b in job['blocks']+job['bookmarks'] if b['action']=='translate' and b['id'] not in current['translations']]
    for batch in chunks(wanted,cfg):
        if done>=cfg['max_requests']:break
        print(f'翻译批次 {done+1}：{batch[0]["id"]} 等 {len(batch)} 块',flush=True)
        translated=client.translate(batch,cfg['glossary'])
        if set(translated)!={b['id'] for b in batch}:raise ValueError('翻译编号不完整，未保存本批次')
        cache['translations'].update(translated);done+=1;checkpoint()
    if send=='regions':
        native={b['id']:b for b in job['blocks']}
        for r in job['regions']:
            if images>=cfg['max_images'] or done>=cfg['max_requests']:break
            if r['id'] in current['regions'] or r['local_only']:continue
            path=inside(work,r['image']);png=path.read_bytes()
            if not png.startswith(b'\x89PNG\r\n\x1a\n') or hashlib.sha256(png).hexdigest()!=r['sha256']:
                raise ValueError('区域图像有变化，停止发送。请在新工作目录重建任务。')
            req={k:r[k] for k in ('id','reason','full_page')}
            # Hidden layers can contain unrelated material. The visual model only
            # needs the rendered crop, not an untrusted hidden transcription.
            req['hint']='' if r['reason'] in ('hidden_text','hidden_scan','scan','image') else ' '.join(native[key]['text'] for key in r.get('block_ids',[]) if key in native)[:800]
            print(f'视觉决策 {r["id"]}：{r["reason"]}',flush=True)
            cache['regions'][r['id']]=client.inspect(req,png);images+=1;done+=1;checkpoint()
    print(f'本轮完成 {done} 批，其中截图 {images} 张。')


def _numbers(t):
    t=t.replace('**','').replace('％','%')
    t=re.sub(r'(?<=\d)[·](?=\d)','.',t)
    t=re.sub(r'(?<=\d)[, \u2009\xa0\u202f](?=\d{3}(?!\d))','',t)
    t=re.sub(r'(?<!\d)((?:19|20)\d\d)[–-](\d\d)(?!\d)',lambda m:m[1]+'–'+m[1][:2]+m[2],t)
    t=t.replace('每万人年','每10000人年').replace('每百人年','每100人年')
    t=re.sub(r'(?<=\d)\s+%','%',t)
    months='Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
    t=re.sub(r'\b('+'|'.join(months)+r')[a-z]*\s+(?=\d{1,2},\s*\d{4})',lambda m:str(months.index(m[1])+1)+'月',t)
    return Counter(re.findall(r'\d+(?:\.\d+)?%?',t))


def mismatch(src,zh):
    if not isinstance(zh,str) or not zh.strip():return '缺少译文'
    if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd\ue000-\uf8ff]',zh):return '译文含不可用字符'
    for mark in ('**','|'):
        if src.count(mark)!=zh.count(mark):return '加粗或换行标记变化'
    if re.findall(r'\^([^\^]+)\^',src)!=re.findall(r'\^([^\^]+)\^',zh):return '引文上标变化'
    for literal in re.findall(r'(?:https?://|www\.)[^\s|<>]+|[\w.+-]+@[\w.-]+',src):
        if literal.rstrip('.,;:)]') not in zh:return '网址或邮箱变化'
    if _numbers(src)!=_numbers(zh):return '数字或百分号变化'
    if src.strip()==zh.strip() and len(src)>45 and re.search('[a-z]{3}',src) and not re.search('[\u4e00-\u9fff]',src):return '长段落仍为原文'
    return ''


def fraction(a,b):
    return (a & b).get_area()/max(0.01,min(a.get_area(),b.get_area()))


def assemble(job,result,cfg):
    notes=[];blocks=[];titles={};ocr=[];retired=set();kept=[]
    def flag(b,reason):notes.append({'id':b['id'],'page':b['page'],'reason':reason})
    for b in job['blocks']+job['bookmarks']:
        k=b['id'];zh=result['translations'].get(k);role=b['role']
        if b['action']=='review':continue
        if b['action']=='keep' and zh is None:continue
        if zh is not None and isinstance(zh,dict) and zh.get('keep') is True:
            kept.append(k);continue
        explanation=''
        if isinstance(zh,dict):
            explanation=zh.get('verified_numbers','')
            zh=zh.get('zh')
        error=mismatch(b['text'],zh)
        if error=='数字或百分号变化':
            if isinstance(explanation,str) and explanation.strip():
                error=''
            else:
                a,c=_numbers(b['text']),_numbers(zh)
                error+=f'：原文多 {list((a-c).elements())[:15]}；译文多 {list((c-a).elements())[:15]}'
        if error:flag(b,error);continue
        if role=='bookmark':titles[k]=zh.replace('**','').replace('|',' ')
        elif b['text'].strip()==zh.strip():kept.append(k)
        else:blocks.append(dict(b,zh=zh,action='translate',ocr=False))
    native={b['id']:b for b in job['blocks']};resolved=set()
    for region in job['regions']:
        rid=region['id'];decision=result['regions'].get(rid) or {};ids=set(region.get('block_ids',[]))
        if not isinstance(decision,dict):raise ValueError(f'{rid}: 期待区域决策对象')
        resolved.update(ids)
        if decision.get('decision')=='keep':
            kept.append(rid);continue
        items=decision.get('items')
        if decision.get('decision')!='ocr' or not isinstance(items,list) or not items:
            flag(region,'待视觉复核：'+str(decision.get('reason',region['reason']))[:240]);continue
        clip=pdf.Rect(region['bbox']);group=[]
        for i,item in enumerate(items):
            index=f'{rid}.{i+1}'
            try:
                x0,y0,x1,y1=map(float,item['bbox']);conf=float(item['confidence']);rot=item.get('rotate',0)
                if not (0<=x0<x1<=1000 and 0<=y0<y1<=1000 and rot in (0,90,180,270)):raise ValueError('坐标或方向无效')
                if not cfg['ocr_confidence']<=conf<=1:raise ValueError('置信度不足')
                r=pdf.Rect(clip.x0+x0*clip.width/1000,clip.y0+y0*clip.height/1000,clip.x0+x1*clip.width/1000,clip.y0+y1*clip.height/1000)
                if min(r.width,r.height)<2.5 or (r.get_area()>clip.get_area()*.87 and (not ids or region['reason']=='vector_figure' or region['full_page'])):raise ValueError('识别框过小或遮挡范围过大')
                text=item['text'];zh=item['zh']
                if not isinstance(text,str) or not re.search(r'[a-zA-Z\u4e00-\u9fff]',text):raise ValueError('纯数值或空白框不回填')
                err=mismatch(text,zh)
                if err:raise ValueError(err)
                if text.strip()==zh.strip():continue
                if any(b['page']==region['page'] and b['id'] not in ids and fraction(r,pdf.Rect(b['bbox']))>.16 for b in job['blocks']+ocr+group):raise ValueError('与原生文字或已识别区域重叠')
                if ids and region['reason'] in ('invalid_text','hidden_text','manual_crop') and not any((r & pdf.Rect(native[k]['bbox'])).get_area()>0 for k in ids):raise ValueError('与待替换区不相交')
                height=r.width if rot in (90,270) else r.height
                size=min(12,max(4.5,height*.85))
                placeholder=region['reason']=='vector_figure' and ''.join(native[k]['text'] for k in region.get('block_ids',[])).replace(' ','').lower()=='<figure>'
                group.append(dict(id=index,page=region['page'],bbox=list(r),text=text,zh=zh,role='label' if len(text)<80 else 'body',action='translate',size=size,color=0,bold=bool(item.get('bold')),rotate=rot,ocr=True,placeholder_only=placeholder))
            except (ValueError,TypeError,KeyError,OverflowError) as exc:
                flag(region,f'{index}: {str(exc)[:120]}')
        if group:
            ocr.extend(group);retired.update(ids)
        else:flag(region,'无可安全回填的 OCR 框')
    ready={b['id']for b in blocks}
    for b in job['blocks']:
        if b['action']=='review' and b['id'] not in resolved:flag(b,'分析器标记为待复核')
        if b['id'] not in ready|retired:blocks.append(dict(b,action='keep',ocr=False))
    return blocks+ocr,titles,notes,kept
