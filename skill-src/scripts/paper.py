"""Translate papers in place on a copy, never replace the original PDF."""
from __future__ import annotations
import argparse
from collections import Counter
from pathlib import Path
import re
import shutil
import sys
import tempfile

try:
    import pymupdf as pdf
    from job import answers, assemble, config, digest, inside, open_source, prepare, run_api, store
except ImportError as exc:
    raise SystemExit(f'无法加载 {exc.name}。请在独立环境中安装 requirements.txt。')


def link_targets(doc):
    return Counter((page.number,l.get('kind'),l.get('uri',''),l.get('page',-1),l.get('file',''),l.get('nameddest','')) for page in doc for l in page.get_links())


def quality(src,out,blocks,draw,previews):
    alerts=[];by_id={b['id']:b for b in blocks}
    def clean(s):
        return re.sub(r'[\s*|^\u200b]+','',s).replace('\xad','-').replace('∙','·').replace('•','·')
    with pdf.open(src) as a, pdf.open(out) as b:
        if len(a)!=len(b) or any(x.rect!=y.rect for x,y in zip(a,b)):
            raise ValueError('页数或尺寸变化，未发布此文件')
        before,after=link_targets(a),link_targets(b)
        if before-after:alerts.append(f'丢失或改变了 {sum((before-after).values())} 个原始链接目标')
        if [i[::2]for i in a.get_toc()]!=[i[::2] for i in b.get_toc()]:alerts.append('书签层级或页目标有变化')
        for p in b:
            if previews:
                previews.mkdir(exist_ok=True,parents=True)
                scale=min(1.6,1800/max(p.rect.width,p.rect.height))
                p.get_pixmap(matrix=pdf.Matrix(scale,scale),alpha=False).save(previews/f'{p.number+1:04}.png')
            text=clean(p.get_text())
            for k in draw['rendered']:
                entry=by_id[k]
                if entry['page']==p.number+1 and clean(entry['zh']) not in text:
                    alerts.append(f'第{p.number+1}页 {k} 译文未完整提取，请对照预览（也可能是字体编码或阅读顺序）')
        return {'pages':len(a),'links_before':sum(before.values()),'links_after':sum(after.values()),'bookmarks':len(b.get_toc()),'alerts':alerts}


def unique_output(src,output,partial):
    if src.resolve()==output.resolve():raise ValueError('禁止写入原件')
    if output.suffix.lower()!='.pdf':raise ValueError('输出文件应为 PDF')
    suffix='-待复核' if partial else ''
    for i in range(10000):
        extra=f'-{i+1}' if i else ''
        path=output.with_name(output.stem+suffix+extra+'.pdf')
        if not path.exists() and not path.is_symlink():return path
    raise ValueError('同名文件过多，请换一个输出路径')


def build(src,work,job,cfg,output,previews=False):
    from typeset_pdf import render
    cache,data=answers(job,work)
    blocks,titles,notes,kept=assemble(job,data,cfg)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        staged=Path(tmp)/'translated.pdf'
        with open_source(src) as doc:
            toc=doc.get_toc(simple=False)
            for i,row in enumerate(toc):
                if f'toc{i+1}' in titles:row[1]=titles[f'toc{i+1}']
            if titles:doc.set_toc(toc,collapse=0)
            draw=render(doc,blocks,staged,cfg)
        validation=quality(src,staged,blocks,draw,work/'preview' if previews else None)
        intended={b['id'] for b in blocks if b['action']=='translate'}
        missing=intended-set(draw['rendered'])-set(draw['skipped'])
        for k in missing:draw['skipped'][k]='排版模块未确认写入'
        warnings=job.get('warnings',[])+draw.get('warnings',[])+validation['alerts']
        partial=bool(notes or warnings or draw['skipped'] or not draw['rendered'])
        dest=unique_output(src,output,partial)
        report={'source_sha256':job['sha256'],'output':str(dest),'status':'review' if partial else 'checked',
                'verified_numbers':{k:v['verified_numbers'] for k,v in data['translations'].items() if isinstance(v,dict) and v.get('verified_numbers')},
                'rendered':draw['rendered'],'kept':kept,'skipped':draw['skipped'],'review':notes,'warnings':warnings,
                'validation':validation,'usage_last_checkpoint':cache.get('usage',{}),'region_decisions':{
                    k:{'decision':v.get('decision'),'reason':str(v.get('reason',''))[:240]}for k,v in data['regions'].items()}}
        if digest(src)!=job['sha256']:raise ValueError('处理中原文被修改，未发布输出。')
        with staged.open('rb') as f,dest.open('xb') as g:shutil.copyfileobj(f,g)
        store(work/'report.json',report)
        print(f'已回填 {len(draw["rendered"])} 块；待核对 {len(notes)}，排版跳过 {len(draw["skipped"])}，提示 {len(warnings)}。')
        print(f'输出：{dest}\n报告：{work / "report.json"}')
        return 2 if partial else 0


def add_crop(src,work,job,page,box,replace):
    if not 1<=page<=job['pages']:raise ValueError('页码越界')
    rect=pdf.Rect(box)
    with open_source(src) as d:
        p=d[page-1];bounds=p.rect*p.derotation_matrix
        if rect.is_empty or not bounds.contains(rect) or min(rect.width,rect.height)<5:raise ValueError('区域应为有效的未旋转页面坐标，单位 pt')
        if rect.get_area()>bounds.get_area()*.82:raise ValueError('手动区域只允许局部裁剪；请缩小范围')
        bmap={b['id']:b for b in job['blocks'] if b['page']==page}
        if any(k not in bmap or not rect.intersects(pdf.Rect(bmap[k]['bbox'])) for k in replace):raise ValueError('替换块必须位于裁剪区域')
        rid=f'manual{len(job["regions"])+1}';name=f'manual/{rid}.png';path=inside(work,name)
        path.parent.mkdir(exist_ok=True);scale=min(3,2000/max(rect.width,rect.height))
        p.set_rotation(0);p.get_pixmap(matrix=pdf.Matrix(scale,scale),clip=rect,annots=False).save(path)
    r=dict(id=rid,page=page,bbox=list(rect),reason='manual_crop',block_ids=replace,full_page=False,local_only=False,image=name,sha256=digest(path))
    for k in replace:bmap[k]['action']='review'
    job['regions'].append(r)
    store(work/'pages'/f'{page:04}.json',{'blocks':[b for b in job['blocks']+job['bookmarks']if b['page']==page],'regions':[v for v in job['regions']if v['page']==page]})
    store(work/'manifest.json',job);print(f'新增候选 {rid}: {path}')


def main(argv=None):
    parser=argparse.ArgumentParser(description='保留原版的中文论文翻译。仅 api 子命令访问模型。退出码：0 通过，2 产生待复核稿，1 失败。')
    commands=parser.add_subparsers(dest='cmd',required=True)
    for name,helptext in [('prepare','本地提取并生成区域截图和逐页任务'),('crop','添加一个本地疑难区域'),('render','读取已有译文，本地生成 PDF'),('api','发送给配置的模型并生成 PDF，可断点续跑')]:
        q=commands.add_parser(name,help=helptext)
        q.add_argument('input',type=Path,help='原始 PDF 路径')
        q.add_argument('--work',type=Path,help='独立的任务目录（默认在原件旁）')
        if name=='crop':
            q.add_argument('--page',type=int,required=True);q.add_argument('--box',type=float,nargs=4,required=True,metavar=('X0','Y0','X1','Y1'))
            q.add_argument('--replace',nargs='*',default=[],help='此区域内改由 OCR 处理的原生块 ID')
        if name in ('api','render'):
            q.add_argument('-o','--output',type=Path,help='新 PDF 路径；已有同名文件会自动编号')
            q.add_argument('--config',type=Path,required=name=='api',help='用户信任的本地 JSON 配置')
            q.add_argument('--preview',action='store_true',help='逐页渲染成 PNG 供对照检查')
        if name=='api':
            q.add_argument('--send',choices=['text','regions'],required=True,help='text：只发文本；regions：文本和疑难截图（扫描页可能整页）')
    arg=parser.parse_args(argv);src=arg.input.resolve(strict=True)
    if not src.is_file() or src.suffix.lower()!='.pdf':raise ValueError('请指定 PDF 文件')
    work=(arg.work or src.parent/('.paper-zh-'+digest(src)[:12])).resolve()
    job=prepare(src,work)
    print('任务：',work)
    print('页数',job['pages'],'；原生块',dict(Counter(b['action'] for b in job['blocks'])),'；书签',len(job['bookmarks']),'；疑难区域',dict(Counter(r['reason']for r in job['regions'])),'；整页候选',sum(r['full_page'] for r in job['regions']))
    if arg.cmd=='prepare':return 0
    if arg.cmd=='crop':add_crop(src,work,job,arg.page,arg.box,arg.replace);return 0
    cfg=config(arg.config)
    dest=(arg.output or src.with_name(src.stem[:65]+'-中文版.pdf')).resolve()
    if dest==src or dest.suffix.lower()!='.pdf':raise ValueError('请为译稿指定不同于原件的 PDF 路径')
    if arg.cmd=='api':run_api(job,work,cfg,arg.send)
    return build(src,work,job,cfg,dest,arg.preview)


if __name__=='__main__':
    try:sys.exit(main())
    except KeyboardInterrupt:sys.exit('已中断；已保存的批次可继续使用。')
    except Exception as exc:
        print('失败：',str(exc)[:500],file=sys.stderr);sys.exit(1)
