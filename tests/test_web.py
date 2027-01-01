import json
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch
import app
import test_engine as fake

class Dashboard(unittest.TestCase):
    def setUp(self):
        fixture=fake.Tests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.server=fixture.s
        self.server.t['completed']=50*app.qb.G
        app.cfg=dict(app.defaults,events=[])
        app.client=None
        app.ADMIN="local-test-only"
        self.http=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor())
        service=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        threading.Thread(target=service.serve_forever,args=(.01,),daemon=True).start()
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)
        self.url=f'http://127.0.0.1:{service.server_port}/api/'
        self.settings=dict(url=fixture.cfg['url'],username="admin",password="qb-test-secret")

    def api(self,action,body=None):
        req=urllib.request.Request(self.url+action, json.dumps(body).encode() if body is not None else None,
            {'X-QB-Loop':'1','Content-Type':'application/json'})
        with self.http.open(req) as r:
            return json.load(r)

    def test_auth(self):
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.api("state")
        self.assertEqual(exc.exception.code,401)
        self.api("login",dict(password=app.ADMIN))
        s=self.api("connect",self.settings)
        self.assertNotIn(self.settings["password"],json.dumps(s))
        self.assertNotIn(app.ADMIN,json.dumps(s))
        self.assertFalse(s["enabled"])
        self.api("logout",{})
        with self.assertRaises(urllib.error.HTTPError):
            self.api("state")

    def test_enable(self):
        self.api("login",dict(password=app.ADMIN))
        self.api("connect",self.settings)
        body=dict(fake.base,amount=100,unit="GB",confirm="wrong")
        with self.assertRaises(urllib.error.HTTPError):
            self.api("enable",body)
        self.assertFalse(app.cfg['enabled'])
        body.update(confirm=fake.h[-6:])
        self.assertTrue(self.api("enable",body)["enabled"])
        self.assertEqual(app.poll(),5)
        self.assertEqual(self.server.calls,[])
        self.server.t["completed"]=100*10**9
        with patch("engine.time.sleep"):
            app.poll()
        self.assertEqual(self.api("state")["rounds"],1)
        self.assertEqual(self.server.calls,['stop','delete','add','start'])
        self.assertFalse(self.api("disable",{})["enabled"])
        self.assertFalse(json.loads(app.qb.CFG.read_text(encoding="utf8"))["enabled"])
