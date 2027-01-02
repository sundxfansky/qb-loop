import engine as m, unittest, tempfile, threading, hashlib, json, io
from http.server import BaseHTTPRequestHandler,HTTPServer
from unittest.mock import patch
from contextlib import redirect_stdout
from urllib.parse import parse_qs
from email.parser import BytesParser
from pathlib import Path

info=b'd6:lengthi1099511627776e4:name4:demo12:piece lengthi1048576e6:pieces20:aaaaaaaaaaaaaaaaaaaae'
blob=b'd4:info'+info+b'e'
h=hashlib.sha1(info).hexdigest()
base=dict(name='demo',hash=h,save_path='/media',content_path='/media/demo',size=1024*m.G,total_size=1024*m.G,completed=100*m.G,progress=0.1,state='downloading')
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_GET(self):
        s=self.server
        if not s.anonymous and self.headers.get('Cookie')!='SID=test':
            self.send_error(403)
            return
        if self.path=='/api/v2/app/version': out=s.version.encode()
        elif self.path=='/api/v2/torrents/export?hash='+h: out=blob
        elif self.path.startswith('/api/v2/torrents/export?hash=') and hasattr(s,'exports'):
            out=s.exports[self.path.split('=')[-1]]
        elif self.path.startswith('/api/v2/torrents/info'):
            rows=([s.t] if s.t else [])+s.others
            if '?' in self.path:
                rows=[row for row in rows if self.path.endswith('='+row['hash'])]
            out=json.dumps(rows).encode()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(out)
    def do_POST(self):
        s=self.server
        body=self.rfile.read(int(self.headers['Content-Length']))
        a=self.path.split('/')[-1]
        stop='pausedDL' if s.version.startswith('v4') else 'stoppedDL'
        if a=='login':
            s.logins+=1
            self.send_response(200)
            self.send_header('Set-Cookie','SID=test; Path=/')
            self.end_headers()
            self.wfile.write(b'Ok.')
            return
        if not s.anonymous and self.headers.get('Cookie')!='SID=test':
            self.send_error(403)
            return
        s.calls.append(a)
        if a=='add':
            msg=BytesParser().parsebytes(('Content-Type: '+self.headers['Content-Type']+'\r\n\r\n').encode()+body)
            s.parts={p.get_param('name',header='Content-Disposition'):p.get_payload(decode=True) for p in msg.get_payload()}
            if s.fail:
                self.send_error(500)
                return
            s.t=dict(base,completed=0,state=stop,progress=0.0)
        else:
            fields=parse_qs(body.decode())
            if fields.get('hashes')!=[h]:
                self.send_error(400)
                return
            if a in ('stop','pause'):s.t['state']=stop
            elif a=='delete' and fields.get('deleteFiles')==['true']:s.t=None
            elif a in ('start','resume'):s.t['state']='downloading'
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'Ok.')

class Tests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        m.ROOT=Path(d.name)
        m.CFG=m.ROOT/'settings.json'
        m.PENDING=m.ROOT/'reset.pending'
        m.backup(h).write_bytes(blob)
        s=self.s=HTTPServer(('127.0.0.1',0),Handler)
        s.t=base.copy()
        s.version='v5.0.3'
        s.fail=False
        s.others=[dict(base,hash='b'*40,content_path='/media/other')]
        s.calls=[]
        s.anonymous=False
        s.logins=0
        threading.Thread(target=s.serve_forever,args=(.01,),daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        self.cfg=dict(base,limit=100*m.G,url='http://127.0.0.1:'+str(s.server_port),username='admin',password='test')
    def cycle(self):
        with patch('engine.time.sleep'),redirect_stdout(io.StringIO()):
            return m.cycle(m.Client(self.cfg),self.cfg,self.s.t)
    def test_v5(self):
        self.assertTrue(self.cycle())
        self.assertEqual(self.s.calls,['stop','delete','add','start'])
        self.assertEqual(self.s.parts['torrents'],blob)
        self.assertEqual(self.s.parts['savepath'],b'/media')
        self.assertEqual(self.s.parts['stopped'],b'true')
        self.assertFalse(m.PENDING.exists())
        self.assertFalse(self.cycle())
        self.s.t['completed']=101*m.G
        self.assertTrue(self.cycle())
    def test_v4(self):
        self.s.version='v4.6.7'
        self.cycle()
        self.assertEqual(self.s.calls,['pause','delete','add','resume'])
    def test_skip(self):
        self.s.t['completed']-=1
        self.assertFalse(self.cycle())
        self.s.t.update(base,state='stoppedDL')
        self.assertFalse(self.cycle())
        self.s.t.update(base,progress=1)
        self.assertFalse(self.cycle())
        self.assertEqual(self.s.calls,[])
    def test_backup(self):
        m.backup(h).write_bytes(blob.replace(b'demo',b'test'))
        with self.assertRaises(RuntimeError):self.cycle()
        self.assertEqual(self.s.calls,[])
    def test_shared(self):
        self.s.others[0]['content_path']='/media/demo/sub'
        with self.assertRaises(RuntimeError):self.cycle()
        self.assertEqual(self.s.calls,[])
    def test_fail(self):
        self.s.fail=True
        with self.assertRaises(OSError):self.cycle()
        self.assertTrue(m.PENDING.exists())
        self.assertTrue(m.backup(h).exists())
        self.s.t=base.copy()
        with self.assertRaises(RuntimeError):self.cycle()
        self.assertEqual(self.s.calls,['stop','delete','add'])
