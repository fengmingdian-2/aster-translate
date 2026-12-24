"""Optional reader aids for figure labels, independent of translation and redaction.
Only the submitted source/translation pair is displayed. Annotations never count
as replacements. The original renderer verifies the resulting pages afterwards.
"""
from collections import defaultdict
import hashlib
import json
import math
import os
import re
import tempfile

from PIL import Image, ImageChops, ImageDraw
import pymupdf as pdf

_GRAPHICS = {'image','vector_figure','vector_text','manual_crop','no_text_layer','hidden_scan','scan'}


def _compact(s):
    return re.sub(r'\s+', '', s)


def _plain(s):
    return ' '.join(s.split())


def _pagebox(region,item):
    x,y,r,b=region['bbox']
    return [origin+v*extent/1000 for origin,v,extent in zip([x,y,x,y],item['bbox'],[r-x,b-y,r-x,b-y])]


def _raster(page):
    scale=min(2.,2200/max(page.rect.width,page.rect.height))
    pix=page.get_pixmap(matrix=pdf.Matrix(scale,scale),alpha=False,annots=True)
    return Image.frombytes('RGB',(pix.width,pix.height),pix.samples),scale


def _pixel(box,scale):
    r=pdf.Rect(box)
    return (math.floor(r.x0*scale),math.floor(r.y0*scale),math.ceil(r.x1*scale),math.ceil(r.y1*scale))


def _busy(page,image,scale,regions):
    # Require a genuinely blank band, not the apparently empty interior of an
    # image, an unpainted link or the centre of a chart with a thin outline.
    red,green,blue=ImageChops.difference(image,Image.new('RGB',image.size,'white')).split()
    busy=ImageChops.lighter(ImageChops.lighter(red,green),blue).point(lambda v:255 if v else 0)
    draw=ImageDraw.Draw(busy)
    protected=[r['bbox'] for r in regions]+[i['bbox'] for i in page.get_image_info()]
    protected.extend(l['from'] for l in page.get_links())
    protected.extend(a.rect for a in page.annots())
    protected.extend(w.rect for w in page.widgets())
    protected.extend(b[:4] for b in page.get_text('blocks',flags=pdf.TEXTFLAGS_TEXT))
    for rect in protected:draw.rectangle(_pixel(pdf.Rect(rect)+(-2,-2,2,2),scale),fill=255)
    return busy


def _bands(busy,scale,left,right):
    x0,x1=math.floor(left*scale),math.ceil(right*scale)
    if x1<=x0:return
    projection=busy.crop((x0,0,x1,busy.height)).getprojection()[1]
    start=0
    for end,occupied in enumerate([*projection,1]):
        if not occupied:continue
        if (end-start)/scale>=16:
            yield pdf.Rect(left,start/scale+3,right,end/scale-3)
        start=end+1


def _icon_space(busy,scale,anchor):
    choices=[];width=busy.width/scale
    for x in (width-28,4,width*.5-12):
        if x<2 or x+24>width-2:continue
        for band in _bands(busy,scale,x,x+24):
            if band.height<24:continue
            top=min(max(anchor,band.y0),band.y1-24)
            choices.append((abs(top-anchor),x,top))
    if not choices:return None
    _,x,y=min(choices)
    return pdf.Point(x,y)


def _lines(s,font,size,width):
    # Break only between complete pairs or at character boundaries. Reject a
    # label which this local font cannot faithfully express instead of clipping.
    if len(s)>4096 or any(ord(c)>65535 or not font.has_glyph(ord(c),fallback=True) for c in set(s)):
        return None
    lines=[];start=0;length=0
    for i,w in enumerate(font.char_lengths(s,fontsize=size)):
        if w>width:return None
        if length+w>width:
            lines.append(s[start:i]);start=i;length=0
        length+=w
    lines.append(s[start:]);return lines


def _legend(page,entries,busy,scale):
    width=page.rect.width
    if width<160:return None
    font=pdf.Font('china-s');margin=min(36,width*.065)
    anchor=entries[0]['sourceBox'][3]
    choices=sorted(_bands(busy,scale,margin,width-margin),key=lambda b:abs(b.y0-anchor))
    for size in (9.5,8.5):
        # Pack short bilingual pairs into columns, top to bottom by visual row.
        for columns in (3,2,1):
            col=(width-2*margin)/columns
            if col<122:continue
            rows=[];line_height=size*1.45;y=0
            for i in range(0,len(entries),columns):
                group=entries[i:i+columns]
                text=[_lines(e['label'],font,size,col-7) for e in group]
                if not all(text):return None
                count=max(map(len,text))
                for j,ls in enumerate(text):rows.append((group[j],ls,margin+j*col,y))
                y+=count*line_height+1.5
            band=next((r for r in choices if r.height>=y+1),None)
            if band is None:continue
            writer=pdf.TextWriter(page.rect)
            for entry,ls,x,y0 in rows:
                box=pdf.Rect(x,band.y0+y0,x+col-2,band.y0+y0+len(ls)*line_height)
                for j,line in enumerate(ls):
                    writer.append((x+1,box.y0+size*1.1+j*line_height),line,font=font,fontsize=size)
                entry.update(annotationType='legend',annotationBox=list(box))
            with pdf.open() as layer:
                sheet=layer.new_page(width=page.rect.width,height=page.rect.height)
                writer.write_text(sheet,color=(.06,.16,.25));layer.subset_fonts()
                page.show_pdf_page(page.rect,layer,0,overlay=True)
            return [e['annotationBox'] for e in entries]
    return None


def _popup(page,entries,busy,scale):
    # Standard /Text annotations have Unicode /Contents; their font is selected
    # by the viewer. An opaque icon may only be placed on measured blank space.
    rects=[];used=ImageDraw.Draw(busy);groups=[]
    for e in entries:
        if len(e['label'])>12000:continue
        if not groups or sum(len(v['label'])+1 for v in groups[-1])+len(e['label'])>1400:
            groups.append([])
        groups[-1].append(e)
    for group in groups:
        pt=_icon_space(busy,scale,group[0]['sourceBox'][1])
        if pt is None:continue
        message='图内文字对照（原图保留，译文待核）\n'+'\n'.join(v['label'] for v in group)
        a=page.add_text_annot(pt,message,icon='Note')
        a.set_info(title='图内文字对照',subject='原图保留；点击或在批注列表中阅读')
        a.set_popup(pdf.Rect(10,10,min(330,page.rect.width-4),min(260,page.rect.height-4)))
        a.set_open(False)
        box=a.rect
        if not page.rect.contains(box) or busy.crop(_pixel(box,scale)).getbbox():
            raise ValueError('no_clear_icon_space')
        used.rectangle(_pixel(box+(-2,-2,2,2),scale),fill=255);rects.append(list(box))
        for e in group:e.update(annotationType='popup',annotationBox=list(box),annotationId=a.info['id'])
    return rects


def read_note(page,info):
    if info.get('annotationType')=='legend':
        box=pdf.Rect(info['annotationBox']);lines=[]
        for block in page.get_text('rawdict',flags=pdf.TEXTFLAGS_TEXT|pdf.TEXT_IGNORE_ACTUALTEXT)['blocks']:
            for line in block.get('lines',[]):
                chars=[]
                for span in line['spans']:
                    for c in span['chars']:
                        rect=pdf.Rect(c['bbox'])
                        if (rect.tl+rect.br)*.5 in box:chars.append(c['c'])
                if chars:lines.append(''.join(chars))
        return ''.join(lines)
    if info.get('annotationType')=='popup':
        for a in page.annots(types=(pdf.PDF_ANNOT_TEXT,)):
            if a.info['id']==info['annotationId'] and abs(a.rect-pdf.Rect(info['annotationBox']))<.1:
                return next((s for s in a.info['content'].splitlines() if s.startswith(info['marker'])),None)
    return None


def _apply_page(raw,n,entries,regions):
    # Commit a candidate page only after reopening it and checking the actual
    # text/annotation, geometry, and the pixels outside its new annotation boxes.
    for strategy in (_legend,_popup):
        trial=[dict(e) for e in entries]
        try:
            with pdf.open(stream=raw,filetype='pdf') as d:
                page=d[n-1];bounds=page.rect;before,scale=_raster(page)
                busy=_busy(page,before,scale,regions)
                boxes=strategy(page,trial,busy,scale)
                if not boxes:continue
                candidate=d.tobytes(garbage=2,deflate=True)
            with pdf.open(stream=candidate,filetype='pdf') as check:
                page=check[n-1];after,_=_raster(page)
                if page.rect!=bounds:continue
                changes=ImageChops.difference(before,after);diff=changes.copy();clear=ImageDraw.Draw(diff)
                for box in boxes:clear.rectangle(_pixel(box,scale),fill='black')
                if diff.getbbox():continue
                for e in trial:
                    if e.get('annotationType') not in ('popup','legend'):continue
                    text=read_note(page,e)
                    if not text or _compact(text)!=_compact(e['label']):raise ValueError('note_not_confirmed')
                    if not changes.crop(_pixel(e['annotationBox'],scale)).getbbox():
                        raise ValueError('legend_not_visible')
            for src,dst in zip(trial,entries):dst.update(src)
            return candidate
        except Exception:
            # No intermediate bytes escape. If even a note would damage the
            # artwork, retain the translated PDF and give the complete list.
            continue
    return raw


class Plan:
    def __init__(self,manifest,saved):
        self.entries={};self.regions=defaultdict(list)
        for region in manifest['regions']:
            n=region['page'];rid=region['id'];self.regions[n].append(region)
            decision=saved[n]['regions'].get(rid,{})
            if decision.get('decision')!='ocr':continue
            for i,item in enumerate(decision.get('items',[]),1):
                mode=item.get('display','auto');key=f'{rid}.{i}'
                if mode=='auto' and region['reason'] not in _GRAPHICS:continue
                a,b,c,d=item['bbox'];pos=f'{round((a+c)/20)}%,{round((b+d)/20)}%'
                marker=f'[{key} @ {pos}] '
                self.entries[key]=dict(id=key,page=n,mode=mode,marker=marker,sourceBox=_pagebox(region,item),
                    label=marker+_plain(item['text'])+' → '+_plain(item['zh']),confidence=item['confidence'])

    def drawing(self,blocks):
        # Explicit note means leave the original region untouched. Preserve IDs
        # and numbering even in mixed overlay / note items within one figure.
        return [dict(b,action='keep') if self.entries.get(b['id'],{}).get('mode')=='note' else b for b in blocks]

    def finish(self,path,draw):
        groups=defaultdict(list);rendered=set(draw['rendered'])
        for key,e in self.entries.items():
            if key in rendered:
                e['annotationType']='overlay';continue
            e['annotationType']='listOnly'
            reason=draw['skipped'].get(key)
            if e['mode']=='note':
                e['reason']='已选择保留原图、另作标注'
            elif e['mode']=='auto' and reason:
                e['reason']=reason
            else:
                e['reason']=reason or '未通过原始条目审核或未参与覆盖';continue
            groups[e['page']].append(e)
        if groups:
            raw=path.read_bytes()
            for n,entries in groups.items():
                entries.sort(key=lambda e:(e['sourceBox'][1],e['sourceBox'][0]))
                raw=_apply_page(raw,n,entries,self.regions[n])
            if any(e['annotationType'] in ('legend','popup') for e in self.entries.values()):
                with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as fp:
                    fp.write(raw)
                os.replace(fp.name,path)
            draw['warnings'].append('部分图签未覆盖原图，另有图例、批注或清单；请核对实际显示方式。')

    def report(self,folder):
        if not self.entries:return
        path=folder/'report.json';report=json.loads(path.read_bytes())
        entries={};lines=['# 图内文字对照清单','', '按原页和图内位置定位；坐标为区域内中心点百分比（自左、上起）。原文来自识别提交，需对图复核。',
            '图例可直接阅读；弹注需点击便签或打开 PDF 批注列表，部分浏览器与打印不显示。仅列清单表示该项未写进 PDF。','']
        names={'overlay':'原位覆盖','legend':'页内图例','popup':'PDF 弹注','listOnly':'仅列清单'}
        for k,e in self.entries.items():
            mode=e.get('annotationType','listOnly');info={name:v for name,v in e.items() if name!='label'}
            if mode in ('legend','popup'):
                prior=report['skipped'].pop(k,None)
                if prior:info['overlayReason']=prior
            entries[k]=info
            lines.extend([f"第 {e['page']} 页 · {names[mode]} · 申报置信度 {e['confidence']}",'','    '+e['label'],''])
            if e.get('reason'):lines.extend(['    '+_plain(e['reason']),''])
        payload=('\n'.join(lines)+'\n').encode('utf8')
        with (folder/'figure-notes.md').open('xb') as f:f.write(payload)
        report['figureItems']=entries
        report['figureNotes']=dict(file='figure-notes.md',sha256=hashlib.sha256(payload).hexdigest())
        with tempfile.NamedTemporaryFile(dir=folder,delete=False) as fp:
            fp.write(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False).encode('utf8'))
        os.replace(fp.name,path)
