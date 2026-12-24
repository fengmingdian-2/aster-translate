"""Local-only layout adapter. Never rewrites stored answers or the original ZIP.
All accepted alternate masks must independently pass the package's original pixel tests.
"""
import contextlib
import re
import unicodedata
from unittest.mock import patch
import pymupdf as pdf


@contextlib.contextmanager
def installed(manifest,notes,figures=None):
    import typeset_pdf as ts, job, navigation
    render_native,layout_native,paint_native=ts.render,ts._layout,ts._paint
    areas={};clearance={}
    original_wrap,background,mismatch,source=ts._wrap,ts._background,job.mismatch,ts._source
    regions={r['id']:r for r in manifest['regions'] if r['reason']=='invalid_text'}
    current={};cache={};masks={}

    def wrap(paragraphs,limit):
        # Use the native wrapping policy, then move a split decimal token intact.
        lines=original_wrap(paragraphs,limit)
        if not lines:return lines
        for row in paragraphs:
            if not any(g.char.isdigit() for g in row):continue
            s=''.join(g.char for g in row)
            for m in re.finditer(r'[+−-]?\d+(?:[.,·]\d+)+(?:%|％)?',s):
                token=row[m.start():m.end()]
                positions={id(g) for g in token}
                touched=[i for i,l in enumerate(lines) if any(id(g) in positions for g in l)]
                if len(touched)<2:continue
                if sum(g.width for g in token)>limit:return None
                i=touched[0]
                for j in touched:lines[j]=[g for g in lines[j] if id(g) not in positions]
                if not lines[i]:return None
                if sum(g.width for g in token+lines[i+1])<=limit:lines[i+1]=token+lines[i+1]
                else:lines.insert(i+1,token)
        return lines

    def marks(src,zh):
        # Asterisks immediately preceding identical p thresholds are literal,
        # not markdown delimiters. Leave counts, comparisons and numerals intact.
        result=mismatch(src,zh)
        if result!='加粗或换行标记变化':return result
        pattern=r'(?<![*＊])([*＊]{1,3})\s*([pP]\s*[<>≤≥=]\s*\d+(?:\.\d+)?)'
        def signatures(s):return [(len(a),re.sub(r'\s','',b)) for a,b in re.findall(pattern,s)]
        if not signatures(src) or signatures(src)!=signatures(zh) or '**' in zh:return result
        alt=re.sub(pattern,lambda m:m[0].replace('*','＊'),src)
        return mismatch(alt,zh)

    def selected(block,box,spans):
        current.clear();current.update(block)
        return source(block,box,spans)

    def mask(page,box):
        key=current.get('id','');reg=regions.get(key.split('.')[0])
        if not reg or page.rotation or not current.get('ocr'):
            return background(page,box)
        n=page.number
        if n not in cache:
            cache[n]=(page.get_drawings(),[pdf.Rect(im['bbox']) for im in page.get_image_info()],
                      [(c,pt) for span,_ in ts._characters(page) for c,pt in span])
        paths,images,chars=cache[n]
        # Detect a numbered list with matching source and submitted row labels.
        a=re.findall(r'^\s*(\d+)\s+',current['text'],re.M);b=re.findall(r'^\s*(\d+)\s+',current['zh'],re.M)
        nearby=[g for g in paths if g['rect'].intersects(box+(-4,-1,0,0)) and g['rect'].x1<=box.x0]
        list_marks=len(a)>=2 and a==b and len(a)==len(nearby) and all(g['rect'].height<=5 for g in nearby)
        try:
            base=background(page,box)
        except ValueError as exc:
            if '边缘' not in str(exc):raise
            base=None
        if base is not None and not list_marks:return base
        def reject():raise ValueError('未找到无邻字、无图线的安全遮罩边界')
        if len(reg['block_ids'])!=1:reject()
        inside=[c for c,pt in chars if pt in box]
        if not inside or not all(unicodedata.category(c)=='Co' for c in inside):reject()
        candidate=pdf.Rect(box)
        for g in paths:
            r=g['rect']
            if not (r.intersects(box) or (list_marks and g in nearby)):continue
            # Never treat strokes, rectangles, rules, minus signs or symbols
            # with long straight segments as edge glyphs.
            if not (g['type']=='f' and 1<=r.width<=8 and 1<=r.height<=9 and
                    sum(t[0]=='c' for t in g['items'])>=6 and
                    not any(t[0]=='re' or (t[0]=='l' and abs(t[2]-t[1])>8) for t in g['items'])):reject()
            candidate|=r
        for pad in (.4,.6,.8):
            attempt=candidate+(-pad,-pad,pad,pad)
            if not page.rect.contains(attempt) or any(im.intersects(attempt) for im in images):continue
            if any(pt in attempt and pt not in box for _,pt in chars):continue
            if any(g['rect'].intersects(attempt) and not candidate.contains(g['rect']) for g in paths):continue
            if any(other.intersects(attempt) and not other.intersects(box) for other in masks.get(n,[])):continue
            try:color=background(page,attempt)
            except ValueError:continue
            notes.append(dict(id=key,page=n+1,original=list(box),mask=list(attempt),indexed=list_marks))
            box.x0,box.y0,box.x1,box.y1=attempt
            masks.setdefault(n,[]).append(attempt)
            return color
        reject()

    def render(doc,blocks,output,config):
        if figures is not None:blocks=figures.drawing(blocks)
        clearance.clear()
        for page in doc:
            reserved=[pdf.Rect(b['bbox']) for b in blocks if b['page']==page.number+1 and b.get('bbox')]
            reserved.extend(pdf.Rect(im['bbox']) for im in page.get_image_info())
            reserved.extend(pdf.Rect(d['rect'])+(-.25,-.25,.25,.25) for d in page.get_drawings())
            reserved.extend(l['from'] for l in page.get_links())
            clearance[page.number+1]=(page,reserved)
        result=navigation.render_protected(render_native,doc,blocks,output,config,notes,areas)
        if figures is not None:
            try:figures.finish(output,result)
            except Exception:
                for e in figures.entries.values():
                    if e.get('annotationType')!='overlay':e['annotationType']='listOnly'
                result['warnings'].append('图签标注未能验证，保留原译稿；请查双语图签清单。')
        return result

    def layout(block,fonts,box,minimum):
        orig=pdf.Rect(block['bbox'])
        # Do not suppress the original renderer's own retry path.
        if box!=orig:return layout_native(block,fonts,box,minimum)
        try:return layout_native(block,fonts,box,minimum)
        except ValueError as exc:
            if block.get('ocr') or block.get('rotate') or box.height>17 or '排不下' not in str(exc):raise
        page,reserved=clearance[block['page']]
        if page.rotation:raise ValueError('旋转页不借用净空')
        for extra in (0,2,4,8,12):
            for down in (0,.2,.5,1):
                frame=box+(0,0,extra,down)
                if frame==orig or not page.rect.contains(frame):continue
                strips=[pdf.Rect(orig.x1,orig.y0,frame.x1,frame.y1),pdf.Rect(orig.x0,orig.y1,frame.x1,frame.y1)]
                if any(not strip.is_empty and any(strip.intersects(r) for r in reserved if r!=orig and not orig.contains(r)) for strip in strips):continue
                try:runs=layout_native(block,fonts,frame,minimum)
                except ValueError:continue
                # Confirm continuous background from an actual rendered strip.
                if any(not strip.is_empty and not uniform(page,strip) for strip in strips):continue
                notes.append(dict(kind='clearance',id=block['id'],original=list(box),frame=list(frame)))
                box.x1,box.y1=frame.x1,frame.y1
                reserved.append(pdf.Rect(frame))
                return runs
        raise ValueError('原框容量不足，邻区不可借用')

    def uniform(page,strip):
        pix=page.get_pixmap(matrix=pdf.Matrix(3,3),clip=strip,alpha=False)
        if not pix.width or not pix.height:return False
        data=pix.samples
        return all(max(data[i::3])-min(data[i::3])<=16 for i in range(3))

    def paint(page,plans,fonts):
        for block,box,runs,bg in plans:areas[block['id']]=pdf.Rect(box)
        return paint_native(page,plans,fonts)

    def titles(doc,toc,collapse=1):
        return navigation.title_only(doc,toc,collapse,notes=notes)

    with (patch.object(ts,'_source',selected),patch.object(ts,'_background',mask),patch.object(ts,'_wrap',wrap),
          patch.object(ts,'render',render),patch.object(ts,'_layout',layout),patch.object(ts,'_paint',paint),
          patch.object(pdf.Document,'set_toc',titles),patch.object(job,'mismatch',marks)):
        yield
