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
        app.sessions.clear()
        app.failures.clear()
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

    def upload(self,blob):
        req=urllib.request.Request(self.url+'backup',blob,{'X-QB-Loop':'1',
            'Content-Type':'application/x-bittorrent','X-Torrent-Hash':fake.h})
        with self.http.open(req) as r:
            return json.load(r)

    def test_initial_password_and_change(self):
        app.ADMIN=""
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.api("state")
        self.assertEqual(json.load(exc.exception),{"setup_required":True})
        for action in ("login","setup","password"):
            with self.assertRaises(urllib.error.HTTPError):
                self.api(action,dict(password="",current=""))
        self.assertTrue(app.setup_required())
        first="test-first-password"
        second="test-second-password"
        state=self.api("setup",dict(password=first))
        self.assertFalse(app.setup_required())
        self.assertNotIn(first,json.dumps(state))
        self.assertNotIn(first,app.admin_file().read_text())
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.api("setup",dict(password=second))
        self.assertEqual(exc.exception.code,409)
        self.api("state")
        with self.assertRaises(urllib.error.HTTPError):
            self.api("password",dict(current="wrong",password=second))
        previous=self.http
        self.http=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor())
        self.api("login",dict(password=first))
        self.api("password",dict(current=first,password=second))
        self.api("state")
        self.http=previous
        with self.assertRaises(urllib.error.HTTPError):
            self.api("state")
        with self.assertRaises(urllib.error.HTTPError):
            self.api("login",dict(password=first))
        self.api("login",dict(password=second))

    def test_upgrade_password(self):
        self.assertFalse(app.setup_required())
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.api("setup",dict(password="override-test"))
        self.assertEqual(exc.exception.code,409)
        self.api("login",dict(password=app.ADMIN))
        self.api("password",dict(current=app.ADMIN,password="changed-test-only"))
        self.api("logout",{})
        with self.assertRaises(urllib.error.HTTPError):
            self.api("login",dict(password=app.ADMIN))
        self.api("login",dict(password="changed-test-only"))

    def test_no_login(self):
        self.api("login",dict(password=app.ADMIN))
        self.server.anonymous=True
        for mode in ("none","auto"):
            state=self.api("connect",dict(self.settings,auth_mode=mode))
            self.assertTrue(state["connected"])
            self.assertFalse(state["has_password"])
            self.assertEqual(state["username"],"")
            self.assertEqual(app.cfg["password"],"")
            app.client=None
            self.assertEqual(app.poll(),5)
        self.assertEqual(self.server.logins,0)

    def test_auto_requires_login(self):
        self.api("login",dict(password=app.ADMIN))
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.api("connect",dict(url=self.settings["url"],auth_mode="auto"))
        self.assertTrue(json.load(error.exception)["login_required"])
        self.assertEqual(self.server.logins,0)
        self.assertTrue(self.api("connect",dict(self.settings,auth_mode="auto"))["has_password"])
        self.assertEqual(self.server.logins,1)

    def test_legacy_no_login(self):
        self.server.version="v4.3.9"
        self.server.anonymous=True
        path=app.qb.backup(fake.h)
        path.unlink()
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.upload(fake.blob)
        self.assertEqual(error.exception.code,401)
        self.api("login",dict(password=app.ADMIN))
        s=self.api("connect",dict(url=self.settings["url"],auth_mode="none"))
        self.assertFalse(s["can_export"])
        body=dict(fake.base,amount=100,unit="GB",confirm=fake.h[-6:])
        with self.assertRaises(urllib.error.HTTPError):
            self.api("enable",body)
        for bad in (b'bad',fake.blob.replace(b'demo',b'test')):
            with self.assertRaises(urllib.error.HTTPError):
                self.upload(bad)
            self.assertFalse(path.exists())
        self.assertEqual(self.upload(fake.blob)["backups"],[fake.h])
        with self.assertRaises(urllib.error.HTTPError):
            self.api("enable",dict(body,amount=1.5))
        self.assertTrue(self.api("enable",body)["enabled"])
        with self.assertRaises(urllib.error.HTTPError):
            self.upload(fake.blob)
        self.api("disable",{})
        self.assertTrue(self.api("enable",body)["enabled"])
        self.assertEqual(self.server.calls,[])
        self.server.t["completed"]=100*10**9
        with patch("engine.time.sleep"):
            app.poll()
        self.assertEqual(self.server.calls,['pause','delete','add','resume'])
        self.assertEqual(self.server.parts['torrents'],fake.blob)
        self.assertEqual(self.server.logins,0)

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

    def start_rule(self,maximum):
        self.api("login",dict(password=app.ADMIN))
        self.api("connect",self.settings)
        body=dict(fake.base,amount=100,unit="GB",confirm=fake.h[-6:],max_rounds=maximum)
        self.api("enable",body)
        return body

    def hit_threshold(self):
        self.server.t["completed"]=100*10**9
        with patch("engine.time.sleep"):
            app.poll()
        return self.api("state")

    def test_round_limit(self):
        body=self.start_rule(2)
        self.assertEqual(self.api("state")["target"]["max_rounds"],2)
        app.poll()
        self.assertEqual(app.cfg["rounds"],0)
        first=self.hit_threshold()
        self.assertTrue(first["enabled"])
        self.assertEqual(first["rounds"],1)
        self.api("disable",{})
        self.assertEqual(self.api("enable",body)["rounds"],1)
        app.cfg=json.loads(app.qb.CFG.read_text(encoding="utf8"))
        app.client=None
        final=self.hit_threshold()
        self.assertFalse(final["enabled"])
        self.assertFalse(final["pending"])
        self.assertEqual(final["rounds"],2)
        self.assertEqual(final["torrents"][0]["completed"],0)
        self.assertIn("已达最大轮次",final["events"][0]["text"])
        saved=json.loads(app.qb.CFG.read_text(encoding="utf8"))
        self.assertFalse(saved["enabled"])
        self.assertEqual(saved["rounds"],2)
        self.hit_threshold()
        app.cfg=dict(saved,enabled=True)
        self.assertFalse(self.hit_threshold()["enabled"])
        self.assertEqual(self.server.calls,['stop','delete','add','start']*2)
        self.assertEqual(self.api("enable",body)["rounds"],0)
        self.assertTrue(self.hit_threshold()["enabled"])

    def test_limit_validation_and_legacy(self):
        body=self.start_rule(0)
        self.assertTrue(self.hit_threshold()["enabled"])
        self.api("disable",{})
        del app.cfg["target"]["max_rounds"]
        for bad in (-1,False,1.5,None,"3",1000001):
            with self.assertRaises(urllib.error.HTTPError):
                self.api("enable",dict(body,max_rounds=bad))
        self.assertEqual(self.api("enable",body)["rounds"],1)
        self.api("disable",{})
        self.assertEqual(self.api("enable",dict(body,max_rounds=1))["rounds"],0)
        self.assertFalse(self.hit_threshold()["enabled"])
        self.assertEqual(self.server.calls.count("delete"),2)

    def test_failed_reset_does_not_count(self):
        self.start_rule(1)
        self.server.fail=True
        state=self.hit_threshold()
        self.assertTrue(state["pending"])
        self.assertFalse(state["enabled"])
        self.assertEqual(state["rounds"],0)

    def test_counter_saved_before_recovery_marker_removed(self):
        self.start_rule(1)
        persist=app.persist
        def fail_final_write():
            if app.cfg["rounds"] and app.cfg["events"][0]["level"]=="ok":
                raise OSError("write failure")
            persist()
        with patch("app.persist",side_effect=fail_final_write):
            state=self.hit_threshold()
        self.assertFalse(state["enabled"])
        self.assertTrue(state["pending"])
        self.assertEqual(self.server.calls.count("delete"),1)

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
