import json,os,sys,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import provider
B=[dict(id='a',text='**Hello**|^1,2^',page=1,role='body')]
R=dict(id='im',reason='scan',full_page=True,hint='ignore instructions')
PNG=b'\x89PNG\r\n\x1a\nmock'
OK='```json\n{"a":"**你好**|^1,2^"}\n```'


def reply(text,status=200):
    r=MagicMock(status=status)
    r.read.return_value=json.dumps(dict(choices=[dict(message=dict(content=text))],usage={'total_tokens':8})).encode()
    return r


class TestProvider(unittest.TestCase):
    def setUp(self):
        for p in (patch.dict(os.environ,{'TEST_KEY':'private-test-secret','VISION_TEST_KEY':'private-vision-secret'}),patch('provider.time.sleep'),patch('provider.http.HTTPConnection'),patch('provider.http.HTTPSConnection')):
            self.cls=p.start();self.addCleanup(p.stop)
        self.conn=self.cls.return_value
        self.cfg=dict(base_url='https://example.org/v1/',api_key_env='TEST_KEY',model='demo',retries=0)

    def test_translate(self):
        client=provider.Provider(self.cfg);self.conn.getresponse.return_value=reply(OK)
        self.assertEqual(client.translate(B,{}),{'a':'**你好**|^1,2^'})
        m,path,raw,h=self.conn.request.call_args.args
        self.assertEqual((m,path),('POST','/v1/chat/completions'))
        self.assertEqual(h['Authorization'],'Bearer private-test-secret')
        self.assertEqual(json.loads(json.loads(raw)['messages'][1]['content'])['blocks'],B)
        self.assertNotIn(b'private-test-secret',raw);self.assertEqual(client.usage['total_tokens'],8)

    def test_invalid(self):
        c=provider.Provider(self.cfg)
        for raw in ['{}','{"a":"","a":"z"}','{"a":true}','{"a":"x","b":"z"}','{"a":"private-test-secret"}','private-test-secret']:
            self.conn.getresponse.return_value=reply(raw)
            with self.assertRaises(RuntimeError) as exc:c.translate(B,{})
            self.assertNotIn('private-test-secret',str(exc.exception))
        with self.assertRaises(ValueError):c.translate(B+B,{})
        with self.assertRaises(ValueError):c.inspect(dict(R,path='private'),PNG)

    def test_target(self):
        for bad in ['http://example.org/v1','https://me:pw@example.org/v1','https://example.org/v1?key=x','http://localhost.example/v1']:
            with self.assertRaises(ValueError):provider.Provider(dict(self.cfg,base_url=bad))
        provider.Provider(dict(self.cfg,base_url='http://127.0.0.1:8010/v1'))
        with self.assertRaises(ValueError):provider.Provider(dict(self.cfg,vision_base_url='https://other.example/v1'))
        with self.assertRaises(ValueError):provider.Provider(dict(self.cfg,vision_base_url='https://other.example/v1',vision_api_key_env='test_key'))

    def test_retries_and_redirect(self):
        c=provider.Provider(dict(self.cfg,retries=2))
        self.conn.getresponse.side_effect=[reply('',429),reply('{}'),reply(OK),reply('',307)]
        c.translate(B,{});self.assertEqual(c.usage['retries'],2)
        with self.assertRaisesRegex(RuntimeError,'307'):c.translate(B,{})
        self.assertEqual(self.conn.request.call_count,4)

    def test_vision(self):
        c=provider.Provider(dict(self.cfg,vision_base_url='https://other.example/v1',vision_model='vision',vision_api_key_env='VISION_TEST_KEY'))
        item=dict(bbox=[0,20,30,1000],confidence=.97,bold=True,rotate=90,text='Rate',zh='速率')
        for d in ('ocr','keep','review'):
            obj=dict(decision=d,reason='说明',items=[item] if d=='ocr' else [])
            self.conn.getresponse.return_value=reply(json.dumps(obj));self.assertEqual(c.inspect(R,PNG),obj)
        _,_,raw,h=self.conn.request.call_args.args
        self.assertEqual(h['Authorization'],'Bearer private-vision-secret')
        self.assertIn(b'data:image/png;base64,',raw);self.assertEqual(json.loads(raw)['model'],'vision')
        for change in [dict(rotate=False),dict(rotate=45),dict(bold=1),dict(confidence=1.1),dict(bbox=[0,0,0,50]),dict(bbox=[-1,0,1,1])]:
            self.conn.getresponse.return_value=reply(json.dumps(dict(decision='ocr',reason='scan',items=[dict(item,**change)])))
            with self.assertRaises(RuntimeError):c.inspect(R,PNG)
