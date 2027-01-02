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
        app.initialize()
        self.d=app.device("default")
        self.d.cfg["url"]=fixture.cfg["url"]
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
        if body is not None:
            body=dict({"downloader":self.d.id,"hash":fake.h,"max_rounds":0},**body)
        result=self.request(action,body)
        if "downloaders" not in result:
            return result
        d=result["downloaders"][0]
        return dict(d,**(d["jobs"][0] if d["jobs"] else {"enabled":False}))

    def request(self,action,body=None):
        req=urllib.request.Request(self.url+action, json.dumps(body).encode() if body is not None else None,
            {'X-QB-Loop':'1','Content-Type':'application/json'})
        with self.http.open(req) as r:
            return json.load(r)

    def upload(self,blob,device_id=None):
        req=urllib.request.Request(self.url+'backup',blob,{'X-QB-Loop':'1',
            'Content-Type':'application/x-bittorrent','X-Torrent-Hash':fake.h,'X-Downloader':device_id or self.d.id})
        with self.http.open(req) as r:
            return json.load(r)["downloaders"][0]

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
            self.assertEqual(self.d.cfg["password"],"")
            self.d.client=None
            self.assertEqual(self.d.poll(),5)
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
            self.d.poll()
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
            self.d.poll()
        return self.api("state")

    def test_round_limit(self):
        body=self.start_rule(2)
        self.assertEqual(self.api("state")["target"]["max_rounds"],2)
        self.d.poll()
        self.assertEqual(self.d.jobs[fake.h]["rounds"],0)
        first=self.hit_threshold()
        self.assertTrue(first["enabled"])
        self.assertEqual(first["rounds"],1)
        self.api("disable",{})
        self.assertEqual(self.api("enable",body)["rounds"],1)
        app.initialize()
        self.d=app.device("default")
        final=self.hit_threshold()
        self.assertFalse(final["enabled"])
        self.assertFalse(final["pending"])
        self.assertEqual(final["rounds"],2)
        self.assertEqual(final["torrents"][0]["completed"],0)
        self.assertIn("已达最大轮次",final["events"][0]["text"])
        saved=json.loads(app.qb.CFG.read_text(encoding="utf8"))["downloaders"]["default"]["jobs"][fake.h]
        self.assertFalse(saved["enabled"])
        self.assertEqual(saved["rounds"],2)
        self.hit_threshold()
        self.d.jobs[fake.h]=dict(saved,enabled=True)
        self.assertFalse(self.hit_threshold()["enabled"])
        self.assertEqual(self.server.calls,['stop','delete','add','start']*2)
        self.assertEqual(self.api("enable",body)["rounds"],0)
        self.assertTrue(self.hit_threshold()["enabled"])

    def test_limit_validation_and_legacy(self):
        body=self.start_rule(0)
        self.assertTrue(self.hit_threshold()["enabled"])
        self.api("disable",{})
        del self.d.jobs[fake.h]["target"]["max_rounds"]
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
            if self.d.jobs[fake.h]["rounds"] and self.d.cfg["events"][0]["level"]=="ok":
                raise OSError("write failure")
            persist()
        with patch("app.persist",side_effect=fail_final_write):
            state=self.hit_threshold()
        self.assertFalse(state["enabled"])
        self.assertTrue(state["pending"])
        self.assertEqual(self.server.calls.count("delete"),1)

    def test_migrate_existing_and_pending(self):
        old=dict(self.settings,events=[],enabled=True,rounds=2,
                 target=dict(fake.base,amount=100,limit=100*10**9,unit='GB',max_rounds=5))
        app.qb.CFG.write_text(json.dumps(old))
        app.initialize()
        d=app.device("default")
        self.assertTrue(d.jobs[fake.h]["enabled"])
        self.assertEqual(d.jobs[fake.h]["rounds"],2)
        self.assertEqual(d.jobs[fake.h]["target"]["max_rounds"],5)
        self.assertEqual(app.qb.backup(fake.h,d.directory).read_bytes(),fake.blob)
        app.qb.CFG.write_text(json.dumps(old))
        app.qb.PENDING.write_text(fake.h)
        app.initialize()
        app.initialize()
        state=app.snapshot()["downloaders"][0]
        self.assertFalse(state["jobs"][0]["enabled"])
        self.assertTrue(state["jobs"][0]["pending"])
        self.assertEqual(state["jobs"][0]["rounds"],2)
        self.assertNotIn(self.settings["password"],json.dumps(state))

    def test_duplicate_torrent_on_two_downloaders(self):
        body=self.start_rule(1)
        second=fake.HTTPServer(('127.0.0.1',0),fake.Handler)
        second.version="v4.3.9"
        second.anonymous=True
        second.t=fake.base.copy()
        second.others=[]
        second.calls=[]
        second.fail=False
        threading.Thread(target=second.serve_forever,args=(.01,),daemon=True).start()
        self.addCleanup(second.server_close)
        self.addCleanup(second.shutdown)
        settings=dict(create=True,name="second",auth_mode="none",url=f"http://127.0.0.1:{second.server_port}")
        result=self.request("connect",settings)
        key=result["selected_id"]
        self.assertNotIn(self.settings["password"],json.dumps(result))
        self.assertEqual(len(result["downloaders"]),2)
        with self.assertRaises(urllib.error.HTTPError):
            self.request("connect",dict(settings,name="duplicate",url=settings["url"]+"/"))
        with self.assertRaises(urllib.error.HTTPError):
            self.request("disable",dict(hash=fake.h))
        other=app.device(key)
        payload=dict(body,downloader=key,max_rounds=2)
        with self.assertRaises(urllib.error.HTTPError):
            self.request("enable",payload)
        self.upload(fake.blob,key)
        self.assertNotEqual(self.d.directory,other.directory)
        self.request("enable",payload)
        with self.assertRaises(urllib.error.HTTPError):
            self.request("remove",payload)
        self.server.fail=True
        self.hit_threshold()
        self.assertTrue(self.d.marker(fake.h).exists())
        self.assertFalse(other.marker(fake.h).exists())
        with patch("engine.time.sleep"):
            other.poll()
        self.assertEqual(other.jobs[fake.h]["rounds"],1)
        self.assertEqual(self.d.jobs[fake.h]["rounds"],0)
        self.assertEqual(second.calls,["pause","delete","add","resume"])
        app.initialize()
        self.assertTrue(app.device(key).jobs[fake.h]["enabled"])
        self.assertFalse(app.device("default").jobs[fake.h]["enabled"])
        self.request("disable",payload)
        self.request("forget",payload)
        self.request("remove",payload)
        self.assertEqual(len(app.devices),1)
        self.assertTrue(self.d.marker(fake.h).exists())
        with self.assertRaises(urllib.error.HTTPError):
            self.request("enable",payload)

    def test_multiple_rules_do_not_share_state(self):
        import hashlib
        body=self.start_rule(1)
        info=fake.info.replace(b"demo",b"next")
        h=hashlib.sha1(info).hexdigest()
        self.server.exports={h:b"d4:info"+info+b"e"}
        row=dict(fake.base,name="next",hash=h,content_path="/media/next",completed=10**9)
        self.server.others=[row]
        second=dict(body,hash=h,confirm=h[-6:],amount=50,max_rounds=4,content_path=row["content_path"])
        self.api("enable",second)
        self.assertEqual(len(self.d.jobs),2)
        with self.assertRaises(urllib.error.HTTPError):
            self.api("enable",second)
        self.hit_threshold()
        self.assertFalse(self.d.jobs[fake.h]["enabled"])
        self.assertTrue(self.d.jobs[h]["enabled"])
        self.assertEqual(self.d.jobs[h]["rounds"],0)
        self.assertEqual(self.d.jobs[h]["target"]["amount"],50)
        self.api("forget",{})
        self.assertIn(h,self.d.jobs)
        self.api("disable",dict(hash=h))
        self.assertFalse(self.d.jobs[h]["enabled"])
        self.assertEqual(self.server.calls,["stop","delete","add","start"])

    def test_enable(self):
        self.api("login",dict(password=app.ADMIN))
        self.api("connect",self.settings)
        body=dict(fake.base,amount=100,unit="GB",confirm="wrong")
        with self.assertRaises(urllib.error.HTTPError):
            self.api("enable",body)
        self.assertFalse(self.d.jobs)
        body.update(confirm=fake.h[-6:])
        self.assertTrue(self.api("enable",body)["enabled"])
        self.assertEqual(self.d.poll(),5)
        self.assertEqual(self.server.calls,[])
        self.server.t["completed"]=100*10**9
        with patch("engine.time.sleep"):
            self.d.poll()
        self.assertEqual(self.api("state")["rounds"],1)
        self.assertEqual(self.server.calls,['stop','delete','add','start'])
        self.assertFalse(self.api("disable",{})["enabled"])
        self.assertFalse(json.loads(app.qb.CFG.read_text(encoding="utf8"))["downloaders"]["default"]["jobs"][fake.h]["enabled"])
