"""Optional geometry-only link repair. Translation is drawn exactly once.
Report ambiguous hits; never use navigation as a condition of PDF delivery.
"""
from collections import defaultdict
from itertools import groupby
import tempfile
from pathlib import Path
import re
import pymupdf as pdf


def title_only(doc,toc,collapse=1,*,notes=None):
    # PyMuPDF set_toc serializes named destinations as inert entries. Keep the
    # existing outline nodes, /Dest, /A, hierarchy and initial collapse state.
    notes=[] if notes is None else notes
    try:
        before=doc.get_toc(False)
        xrefs=doc.get_outline_xrefs()
        if len(before)!=len(toc) or len(before)!=len(xrefs):
            notes.append(dict(kind='bookmark',reason='outline_structure_changed'))
            return 0
    except Exception:
        notes.append(dict(kind='bookmark',reason='outline_unavailable'))
        return 0
    for i,(old,new) in enumerate(zip(before,toc)):
        if old[1]==new[1]:continue
        try:
            if old[::2]!=new[::2] or xrefs[i]!=old[3]['xref']:raise ValueError()
            doc.xref_set_key(xrefs[i],'Title',pdf.get_pdf_str(new[1]))
        except Exception:
            notes.append(dict(kind='bookmark',id=f'toc{i+1}',reason='title_not_updated'))
    return len(toc)


def target(l):
    return tuple(str(l.get(k)) for k in ('kind','uri','nameddest','name','page','to','zoom','file'))


def outline(d):
    return [(level,title,n,target(details)) for level,title,n,details in d.get_toc(False)]


def glyphs(page):
    flags=(pdf.TEXTFLAGS_TEXT & ~pdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE)|pdf.TEXT_IGNORE_ACTUALTEXT
    return [(c['c'],pdf.Rect(c['bbox']),round(c['origin'][1],1),bool(s['flags']&1),
             l['dir']==(1.,0.) and bool(s.get('alpha',255)) and bool(s.get('char_flags',16)&24))
            for b in page.get_text('rawdict',flags=flags)['blocks'] for l in b.get('lines',())
            for s in l['spans'] for c in s['chars'] if not c['c'].isspace()]


def inside(g,box):return [v for v in g if (v[1].tl+v[1].br)*.5 in box]
def string(g):return ''.join(v[0] for v in g)
def clean(s):return re.sub(r'\s|\*\*|\^|\|','',s).replace('\xad','-')


def supers(g):
    return [(m[0],m.span()) for m in re.finditer(r'[0-9]+',''.join(c if sup else ' ' for c,_,_,sup,_ in g))]


def figure(text,new,span):
    for kind,zh in [(r'Fig\.|Figure','图'),('Table','表'),('Box','框')]:
        matches=list(re.finditer(r'(?<![a-zA-Z])(?:'+kind+r')\s*(\d+)(?![\da-zA-Z])',text))
        for m in matches:
            for i in (0,1):
                if tuple(len(clean(text[:j])) for j in m.span(i))!=span:continue
                hits=list(re.finditer(zh+'('+m[1]+r')(?![a-zA-Z\d])',new))
                if len(hits)==1 and sum(t[1]==m[1] for t in matches)==1:return hits[0].span(i)


def box_for(part,box,all_chars):
    if not part or not all(c[4] for c in part) or len(set(c[2] for c in part))!=1:raise ValueError('multiline_or_missing')
    rect=pdf.Rect(part[0][1])
    for a,b in zip(part,part[1:]):
        if b[1].x0<=a[1].x0 or b[1].x0-a[1].x1>min(4,a[1].height*.5):raise ValueError('separated_glyphs')
        rect|=b[1]
    rect&=box
    if rect.is_empty or inside(all_chars,rect)!=part:raise ValueError('adjacent_glyph')
    if any((rect&c[1]).get_area()<.55*c[1].get_area() for c in part):raise ValueError('clipped_glyph')
    return rect


def plan(block,area,links,original,rendered):
    old=inside(original,pdf.Rect(block['bbox']));new=inside(rendered,area)
    s,t=string(old),string(new)
    if clean(s)!=clean(block['text']) or clean(t)!=clean(block['zh']):raise ValueError('inventory')
    before,after=supers(old),supers(new)
    refs=defaultdict(list);uris=defaultdict(list);found={}
    for idx,l in links:
        pos=[i for i,c in enumerate(old) if (c[1].tl+c[1].br)*.5 in l['from']]
        if not pos or pos!=list(range(pos[0],pos[-1]+1)) or inside(original,l['from'])!=old[pos[0]:pos[-1]+1]:raise ValueError('source_range')
        span=(pos[0],pos[-1]+1);label=s[slice(*span)]
        if (label,span) in before:
            if [v[0] for v in before]!=[v[0] for v in after]:raise ValueError('citation_sequence')
            refs[label].append(target(l));start,end=after[before.index((label,span))][1]
        else:
            mapped=figure(block['text'],t,span)
            if mapped:start,end=mapped
            elif l.get('uri'):
                uri=l['uri'].removeprefix('mailto:')
                if not uri or label not in uri:raise ValueError('unknown_external_label')
                uris[uri].append((pos[0],idx,label));continue
            else:raise ValueError('unknown_label')
        found[idx]=new[start:end]
    if any(len(set(v))!=1 or len(v)!=sum(z[0]==k for z in before) for k,v in refs.items()):raise ValueError('ambiguous_citation')
    for uri,parts in uris.items():
        parts.sort()
        if ''.join(x[2] for x in parts)!=uri or s.count(uri)!=1 or t.count(uri)!=1:raise ValueError('url_fragment')
        pos=t.index(uri);group=new[pos:pos+len(uri)]
        rows=[list(row) for _,row in groupby(group,key=lambda c:c[2])]
        if len(rows)!=len(parts):raise ValueError('url_line_count')
        for (_,idx,_),row in zip(parts,rows):found[idx]=row
    return {i:(box_for(chars,area,rendered),string(chars)) for i,chars in found.items()}


def relocate(src,stage,blocks,areas,issues):
    changes={};original=[]
    for a,b in zip(src,stage):
        links=a.get_links();saved=b.get_links();original.append([target(l) for l in links])
        if original[-1]!=[target(l) for l in saved]:
            for i,l in enumerate(links):
                if i>=len(saved) or target(l)!=target(saved[i]):
                    issues.append(dict(page=a.number+1,index=i,box=list(l['from']),reason='target_changed'))
            if len(saved)>len(links):issues.append(dict(page=a.number+1,reason='extra_links'))
            continue
        if not links:continue
        x,y=glyphs(a),glyphs(b);owners={};moves={};refused={}
        for block in blocks:
            k=block['id']
            if block['page']!=a.number+1 or k not in areas:continue
            area=areas[k];box=pdf.Rect(block['bbox']);touch=[]
            for i,l in enumerate(links):
                if not (box.intersects(l['from']) or area.intersects(l['from'])):continue
                if inside(inside(x,box),l['from']):touch.append((i,l))
            if not touch:continue
            try:
                if a.rotation or any(not saved[i].get('xref') or stage.xref_get_key(saved[i]['xref'],'QuadPoints')[0]!='null' for i,_ in touch):raise ValueError('unsupported_link')
                if any(l['kind'] in (pdf.LINK_GOTO,pdf.LINK_NAMED) and not 0<=l.get('page',-1)<len(src) for _,l in touch):raise ValueError('unresolved_destination')
                mapping=plan(block,area,touch,x,y)
                for i,pair in mapping.items():
                    if i in owners:refused[i]='multiple_owners'
                    owners[i]=k;moves[i]=pair
            except ValueError as exc:
                for i,_ in touch:owners[i]=k;refused[i]=str(exc)
        # Retaining one original box may expose a new collision. Recheck until
        # all remaining moves are disjoint from both moved and retained links.
        while True:
            conflicts={i for i,(r,_) in moves.items() if i not in refused and any(
                r.intersects(moves[j][0] if j in moves and j not in refused else l['from'])
                for j,l in enumerate(links) if i!=j)}
            if not conflicts:break
            refused.update(dict.fromkeys(conflicts,'overlap'))
        for i,l in enumerate(links):
            area=l['from'];old=string(inside(x,area));now=string(inside(y,area))
            if i in refused or (i not in moves and old!=now):
                issues.append(dict(id=owners.get(i),page=a.number+1,index=i,box=list(area),
                                   before=old[:80],after=now[:80],reason=refused.get(i,'neighbor_link')))
        for i,(rect,text) in moves.items():
            if i in refused:continue
            stage.xref_set_key(saved[i]['xref'],'Rect','['+' '.join(f'{v:.7f}' for v in rect*~b.transformation_matrix)+']')
            changes[(b.number,i)]=(owners[i],text,list(links[i]['from']))
    return changes,original


def render_protected(native,doc,blocks,output,config,notes,areas):
    # Retain the translated bytes BEFORE changing any link rectangles. Even an
    # unexpected backend exception cannot undo or rerun the translation.
    areas.clear();snapshot=doc.tobytes()
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        tmp=Path(directory)/'staged.pdf'
        with pdf.open(stream=snapshot,filetype='pdf') as translated:
            result=native(translated,blocks,tmp,config)
        raw=tmp.read_bytes()
    issues=[];changes={};count=0;bookmarks=0
    try:
        with pdf.open(stream=snapshot,filetype='pdf') as src,pdf.open(stream=raw,filetype='pdf') as stage:
            bookmarks=len(outline(src))
            if outline(src)!=outline(stage):issues.append(dict(reason='outline_changed'))
            active={k:v for k,v in areas.items() if k in result['rendered']}
            changes,targets=relocate(src,stage,blocks,active,issues)
            count=sum(map(len,targets))
            if changes:
                updated=stage.tobytes(garbage=2,deflate=True)
                with pdf.open(stream=updated,filetype='pdf') as final:
                    if outline(stage)!=outline(final):raise ValueError('outline changed')
                    for pg in final:
                        links=pg.get_links()
                        if [target(l) for l in links]!=[target(l) for l in stage[pg.number].get_links()]:raise ValueError('target changed')
                        hits=[(i,h) for (n,i),h in changes.items() if n==pg.number]
                        if not hits:continue
                        g=glyphs(pg)
                        for i,(_,text,_) in hits:
                            if string(inside(g,links[i]['from']))!=text:raise ValueError('saved label changed')
                raw=updated
    except Exception as exc:
        issues.append(dict(reason='navigation_unverified',detail=type(exc).__name__))
        for (n,i),(k,_,box) in changes.items():
            issues.append(dict(id=k,page=n+1,index=i,box=box,reason='original_rect_retained'))
        changes={}
    notes.append(dict(kind='navigation',anchored=len(changes),targets=count,bookmarks=bookmarks,differences=issues))
    with output.open('xb') as f:f.write(raw)
    return result
