import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import pymupdf as pdf
import job
import paper


def sample():
    b={'id':'b1','page':1,'bbox':[10,10,200,35],'role':'heading','text':'Study results','size':14,'bold':True,'color':0,'action':'translate','rotate':0}
    r={'id':'r1','page':1,'bbox':[10,100,210,200],'reason':'image','block_ids':[],'image':'image.png','full_page':False,'local_only':False}
    return {'schema':1,'sha256':'abc','blocks':[b],'regions':[r],'bookmarks':[],'warnings':[],'pages':1}


def decision():
    return {'decision':'ocr','items':[{'text':'Anxiety','zh':'焦虑','bbox':[10,200,500,310],'confidence':0.97,'rotate':0,'bold':False}]}


class Offline:
    def __init__(self):self.usage={};self.text=[];self.images=[]
    def translate(self,blocks,glossary):
        self.text.extend(blocks);return {b['id']:'研究结果' for b in blocks}
    def inspect(self,r,png):
        self.images.append((r,png));return decision()


class Pipeline(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.job=sample();self.cfg=job.config();self.client=Offline()
        path=self.root/'image.png';path.write_bytes(b'\x89PNG\r\n\x1a\n' + b'fake')
        self.job['regions'][0]['sha256']=job.digest(path)
    def test_validation(self):
        for src,zh in [('Study 14.0%','研究14.1%'),('a^1,2^','文^2^'),('2.1','2.1%'),('**a**','甲'),('a|b','甲乙'),('www.site.org','网址')]:
            self.assertTrue(job.mismatch(src,zh))
        self.assertFalse(job.mismatch('**Results** 7·3% | 1 234^1,2^','**结果** 7.3%|1,234^1,2^'))
        self.assertFalse(job.mismatch('2001–03, 10 000, Jan 1, 2001','2001–2003年，每万人年，2001年1月1日'))
        self.assertTrue(job.mismatch('2001–03','2001–2004年'))
    def test_manual_number_check(self):
        result={'translations':{'b1':{'zh':'研究结果1','verified_numbers':'核对过首段中英文序号'}},'regions':{}}
        blocks,_,notes,_=job.assemble(self.job,result,self.cfg)
        self.assertEqual(blocks[0]['zh'],'研究结果1');self.assertFalse(any(n['id']=='b1'for n in notes))
        result['translations']['b1']['zh']='研究结果^2^'
        self.assertTrue(any(n['id']=='b1' for n in job.assemble(self.job,result,self.cfg)[2]))
    def test_cache_and_consent(self):
        for mode in ['text','text','regions','regions']:
            job.run_api(self.job,self.root,self.cfg,mode,self.client)
            if mode=='text':self.assertFalse(self.client.images)
        self.assertEqual(len(self.client.text),1);self.assertEqual(len(self.client.images),1)
        self.assertEqual(set(self.client.text[0]),{'page','id','role','text'})
        self.assertNotIn('image',self.client.images[0][0]);self.assertNotIn('sha256',self.client.images[0][0])
        with self.assertRaises(ValueError):job.run_api(self.job,self.root,{**self.cfg,'model':'different'},'regions',self.client)
    def test_guard(self):
        r=self.job['regions'][0];r['local_only']=True
        job.run_api(self.job,self.root,self.cfg,'regions',self.client);self.assertFalse(self.client.images)
        r['local_only']=False;r['sha256']='wrong'
        with self.assertRaises(ValueError):job.run_api(self.job,self.root,self.cfg,'regions',self.client)
        self.assertFalse(self.client.images)
        with self.assertRaises(ValueError):job.inside(self.root,'../a.png')
    def test_manual_edits(self):
        job.run_api(self.job,self.root,self.cfg,'text',self.client)
        job.store(self.root/'answers'/'1.json',{'translations':{'b1':'研究发现'},'regions':{'r1':decision()}})
        _,res=job.answers(self.job,self.root)
        blocks,_,notes,_=job.assemble(self.job,res,self.cfg)
        self.assertFalse(notes);self.assertEqual(blocks[0]['zh'],'研究发现')
        self.assertEqual(blocks[-1]['bbox'],[12.,120.,110.,131.]);self.assertTrue(blocks[-1]['ocr'])
        job.store(self.root/'answers'/'2.json',{'translations':{'b1':'不同'}})
        with self.assertRaises(ValueError):job.answers(self.job,self.root)
    def test_ocr_rejection(self):
        for mistake in [{'confidence':0.6},{'bbox':[-1,2,3,4]},{'bbox':[0,0,1000,1000]},{'zh':'焦虑1'},{'text':'5.6'}]:
            r=decision();r['items'][0].update(mistake)
            blocks,_,notes,_=job.assemble(self.job,{'translations':{'b1':'研究结果'},'regions':{'r1':r}},self.cfg)
            self.assertTrue(notes);self.assertFalse(any(b['ocr'] for b in blocks))
    def test_source_is_immutable(self):
        src=self.root/'a.pdf';src.write_bytes(b'preserve')
        with self.assertRaises(ValueError):paper.unique_output(src,src,False)
        self.assertNotEqual(src,paper.unique_output(self.root/'b.pdf',src,False))
        self.assertEqual(src.read_bytes(),b'preserve')
    def test_cli_roundtrip(self):
        src=self.root/'论文 (draft).pdf';work=self.root/'job';target=self.root/'out.pdf'
        with pdf.open() as d:
            p=d.new_page();p.insert_text((50,90),'Study results',fontsize=16,fontname='hebo')
            p.insert_link({'kind':pdf.LINK_URI,'from':pdf.Rect(48,70,146,93),'uri':'https://example.org/'})
            d.set_toc([[1,'Study results',1]]);d.save(src)
        sha=job.digest(src);args=[str(src),'--work',str(work)]
        with patch('socket.socket.connect',side_effect=AssertionError('network request')):
            self.assertEqual(paper.main(['prepare',*args]),0)
            manifest=job.load(work/'manifest.json');self.assertFalse(manifest['regions'])
            translations={b['id']:'研究结果' for b in manifest['blocks']+manifest['bookmarks']}
            job.store(work/'answers'/'001.json',{'translations':translations})
            self.assertEqual(paper.main(['render',*args,'--output',str(target),'--preview']),0)
        self.assertEqual(job.digest(src),sha);self.assertTrue((work/'preview'/'0001.png').exists())
        with pdf.open(target) as out:
            self.assertIn('研究结果',out[0].get_text());self.assertEqual(out.get_toc()[0][1],'研究结果')
            self.assertEqual(out[0].get_links()[0]['uri'],'https://example.org/')
    def test_mixed_page(self):
        src=self.root/'mixed.pdf';work=self.root/'job'
        with pdf.open() as img:
            img.new_page(width=280,height=110).insert_text((42,64),'Anxiety',fontsize=20)
            png=img[0].get_pixmap().tobytes('png')
        with pdf.open() as d:
            p=d.new_page();p.insert_text((55,100),'Study results show changes over time in the population.',fontsize=12)
            p.insert_image(pdf.Rect(52,180,332,290),stream=png)
            p=d.new_page(width=280,height=110);p.insert_image(p.rect,stream=png);d.save(src)
        data=job.prepare(src,work);self.assertTrue(any(r['page']==1 and not r['full_page'] for r in data['regions']))
        self.assertTrue(any(r['page']==2 and r['full_page'] for r in data['regions']))
        self.assertFalse(any(r['page']==1 and r['full_page'] for r in data['regions']))
        self.assertEqual(job.prepare(src,work)['sha256'],job.digest(src))
        with src.open('ab')as f:f.write(b'\n')
        with self.assertRaises(ValueError):job.prepare(src,work)

if __name__=='__main__':unittest.main()
