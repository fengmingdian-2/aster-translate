"""Local one-shot setup for a NEW station. Put your authorized original at source.pdf.
Run python -I -B -X utf8 init.py. No request-supplied file paths or network.
"""
import contextlib, hashlib, io, json, os, sys, zipfile
from pathlib import Path
import pymupdf as pdf

ROOT=Path(__file__).resolve().parent
ZIP=Path(os.environ['PIT_ASSETS'])/'skills/paper-layout-zh-v1.0.zip'
EXPECTED='6691b422e17d15c12ae45b340fbf4b2b87776ea848a90479b48d43f44f46ad59'

def must(ok,reason):
    if not ok:raise ValueError(reason)

def digest(raw):return hashlib.sha256(raw).hexdigest()

def local(name):
    path=ROOT/name
    must(path.resolve()==path and path.is_relative_to(ROOT),'unexpected_path')
    return path

def write(name,raw):
    path=local(name);path.parent.mkdir(exist_ok=True,parents=True)
    with path.open('xb') as f:f.write(raw)

def main():
    must(len(sys.argv)==1,'no_arguments')
    must(not any(local(f).exists() for f in ('source.json','real','source','legacy.json','web','check')),'fresh_station_required')
    src=local('source.pdf');must(0<src.stat().st_size<=128*1024**2,'input_limit')
    must(ZIP.resolve()==ZIP and digest(ZIP.read_bytes())==EXPECTED,'wrong_package')
    with pdf.open(src) as doc:
        mask=pdf.PDF_PERM_COPY|pdf.PDF_PERM_MODIFY
        must(doc.is_pdf and not doc.needs_pass and doc.permissions&mask==mask and 1<=len(doc)<=500,'permission_or_page_count')
        must(not any(next(pg.annots(types=(pdf.PDF_ANNOT_REDACT,)),None) for pg in doc),'pending_redactions')
        must(all(not pg.rotation and min(pg.rect.width,pg.rect.height)>0 for pg in doc),'rotated_or_empty_page')
        sha=digest(src.read_bytes())
        with zipfile.ZipFile(ZIP) as archive:
            for name in ['scripts/paper.py','scripts/analyze.py','scripts/job.py','scripts/typeset_pdf.py','SKILL.md','references/answers.md']:
                rel='paper-layout-zh/'+name;dest='package/'+rel;raw=archive.read(rel)
                if not local(dest).exists():write(dest,raw)
                must(local(dest).read_bytes()==raw,'package_changed')
        sys.path.insert(0,str(local('package/paper-layout-zh/scripts')))
        import paper
        work=local('real')
        with contextlib.redirect_stdout(io.StringIO()):
            must(paper.main(['prepare',str(src),'--work',str(work)])==0,'prepare_failed')
        manifest=(work/'manifest.json').read_bytes();m=json.loads(manifest)
        must(m['sha256']==sha,'source_changed')
        images={};pages={};bounds=[]
        for pg in doc:
            n=f'{pg.number+1:04}';scale=min(1.6,1800/max(pg.rect.width,pg.rect.height))
            data=pg.get_pixmap(matrix=pdf.Matrix(scale,scale),alpha=False).tobytes('png')
            write(f'source/{n}.png',data);images[n+'.png']=digest(data)
            pages[n+'.json']=digest((work/'pages'/(n+'.json')).read_bytes());bounds.append(list(pg.rect))
        index=dict(job_id='paper-real-'+sha[:12],scenario='fresh',source_sha256=sha,zip_sha256=EXPECTED,
                   page_count=len(doc),manifest_sha256=digest(manifest),pages=pages,images=images,pageBoxes=bounds)
    must(digest(src.read_bytes())==sha,'source_changed')
    write('source.json',json.dumps(index,indent=2).encode())
    print(json.dumps(dict(ok=True,job_id=index['job_id'],pages=len(bounds),source_sha256=sha)))

if __name__=='__main__':
    try:main()
    except Exception as exc:
        print(json.dumps(dict(ok=False,error=str(exc) if type(exc) is ValueError else type(exc).__name__)))
        sys.exit(1)
