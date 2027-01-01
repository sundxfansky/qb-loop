"""Single-instance qB Loop dashboard. Only the monitor thread performs resets."""
import collections
import hmac
import json
import os
import secrets
import threading
import time
import urllib.error
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import engine as qb
from engine import check

STATIC = Path(__file__).parent / "static"
ADMIN = os.getenv("ADMIN_PASSWORD","")
LOCK = threading.RLock()
WAKE = threading.Event()
sessions = {}
failures = collections.deque(maxlen=10)
defaults = dict(url=os.getenv("QB_URL","http://127.0.0.1:8080").rstrip("/"),
    username=os.getenv("QB_USERNAME","admin"), password=os.getenv("QB_PASSWORD",""),
    target=None, enabled=False, rounds=0, events=[])
cfg = defaults.copy()
status = dict(busy=False, connected=False, version="", torrents=[], error="", phase="", sampled=0)
client = None
MAX_TORRENT = 32*1024*1024

def persist():
    temp = qb.CFG.with_suffix(".tmp")
    with temp.open("w",encoding="utf8") as f:
        json.dump(cfg,f,ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    temp.replace(qb.CFG)

def event(text,level="info"):
    with LOCK:
        cfg["events"].insert(0,dict(time=datetime.now(timezone.utc).isoformat(), text=text, level=level))
        del cfg["events"][100:]
        qb.log(text)
        persist()

def reason(exc):
    if isinstance(exc,RuntimeError):
        return str(exc)
    if isinstance(exc, urllib.error.HTTPError):
        return f"qB 返回 HTTP {exc.code}，请检查 WebUI 登录、权限和接口版本。"
    if isinstance(exc, OSError):
        return "无法完成操作，请检查 qB 地址、网络和数据卷权限。"
    return "响应异常，请核对 qB 版本、种子文件和设置。"

def connect(settings):
    u=urlsplit(settings['url'])
    check(u.scheme in ('http','https') and u.hostname and not u.username and not u.password and not u.query and not u.fragment,'请输入完整的 qB WebUI 地址。')
    return qb.Client(settings)

class LoginRequired(RuntimeError):
    pass

def test_connection(settings, mode):
    check(mode in ('auto','none','password'), '请选择连接方式。')
    if mode in ('none','auto'):
        try:
            q=connect(dict(settings,username='',password=''))
            rows=q.info()
        except urllib.error.HTTPError as exc:
            if exc.code not in (401,403):
                raise
            if mode=='none' or not settings['username'] or not settings['password']:
                raise LoginRequired('qB 不允许免登录，请使用用户名和密码。') from exc
        else:
            settings.update(username='',password='')
            return q,rows
    check(settings['username'] and settings['password'],'请填写 qB 的用户名和密码。')
    q=connect(settings)
    return q,q.info()

def save_backup(h,blob):
    path=qb.backup(h)
    try:
        qb.verify(blob,h)
    except (ValueError,IndexError,RecursionError) as exc:
        raise RuntimeError('种子文件损坏或格式错误。') from exc
    tmp=path.with_suffix('.part')
    tmp.write_bytes(blob)
    qb.verify(tmp.read_bytes(),h)
    tmp.replace(path)

def import_backup(h,blob):
    with LOCK:
        check(not cfg['enabled'] and not status['busy'] and not qb.PENDING.exists(),'请先关闭循环并完成检查。')
        check(client and status['connected'] and client.one(h),'任务不存在或已断开连接。')
        save_backup(h,blob)
        event('已校验并保存种子备份','ok')

def rows_for_ui(rows):
    keys=('name','hash','total_size','size','content_path','save_path','completed','state','dlspeed','progress')
    return [{k:t.get(k) for k in keys} for t in rows]

def snapshot():
    with LOCK:
        return dict(status, **{k:cfg[k] for k in ("url","username","enabled","rounds","target")},
                    can_export=getattr(client,'can_export',None),
                    backups=[p.stem for p in qb.ROOT.glob('*.torrent') if p.is_file()] if client and not client.can_export else [],
                    events=cfg["events"].copy(),
                    pending=qb.PENDING.exists(),has_password=bool(cfg["password"]))

def phase(text):
    with LOCK:
        status["phase"]=text
        event(text)

def poll():
    global client
    with LOCK:
        if not cfg['password'] and cfg['username'] and not client:
            status.update(error='请先连接 qBittorrent WebUI。')
            return 30
        previous=local=client
        settings=cfg.copy()
    try:
        if not local:
            local=connect(settings)
        rows=local.info()
        with LOCK:
            if client is not previous or any(cfg[k]!=settings[k] for k in ("username","url","password","target","enabled")):
                return 1
            client=local
            status.update(connected=True,version=local.version,torrents=rows_for_ui(rows),sampled=int(time.time()),error="")
            if not cfg["enabled"]:
                return 5
            target=cfg["target"]
            t=next((t for t in rows if t["hash"]==target["hash"]),None)
            status["busy"]=True
    except Exception as exc:
        with LOCK:
            if client is not previous:
                return 1
            client=None
            status.update(connected=False,error=reason(exc))
        return 30
    try:
        if qb.cycle(local,target,t,phase):
            with LOCK:
                cfg["rounds"]+=1
                # Don't present the pre-reset sample as the new round.
                status["torrents"]=[row for row in status["torrents"] if row['hash']!=target['hash']]
                event(f"第 {cfg['rounds']} 轮重置完成","ok")
            return 1
    except Exception as exc:
        with LOCK:
            cfg["enabled"]=False
            status["error"]=reason(exc)
            event("已关闭循环。"+reason(exc),"error")
    finally:
        with LOCK:
            status.update(busy=False,phase="")
    return 5

def monitor():
    while True:
        try:
            delay=poll()
        except Exception as exc:
            with LOCK:
                cfg["enabled"]=False
                status.update(error=reason(exc),busy=False,phase="")
                qb.log("监控异常，已停止自动操作",type(exc).__name__)
            delay=30
        WAKE.wait(delay)
        WAKE.clear()

def change(action,data):
    global client
    with LOCK:
        check(not status['busy'],'正在执行重置，完成后才能更改设置。')
        if action=='disable':
            cfg["enabled"]=False
            event("已关闭循环，qB 原任务保持原状")
        elif action=='recover':
            check(qb.PENDING.exists() and not cfg['enabled'] and cfg['target'],'没有待处理的重置。')
            check(data.get('confirm')==cfg['target']['hash'][-6:],'哈希末六位不匹配。')
            qb.PENDING.unlink()
            event("已确认人工检查，循环仍关闭")
        elif action=='connect':
            check(not cfg["enabled"] and not qb.PENDING.exists(),'请先关闭循环并处理未完成的重置。')
            url=data['url'].strip().rstrip('/')
            username=data.get('username','').strip()
            password=data.get('password','')
            if not password and username and url==cfg['url'] and username==cfg['username']:
                password=cfg['password']
            settings=dict(url=url,username=username,password=password)
            mode=data.get('auth_mode','password' if username else 'none')
            new,rows=test_connection(settings,mode)
            if cfg["url"]!=url:
                cfg.update(target=None,rounds=0)
            cfg.update(settings)
            client=new
            status.update(connected=True,version=new.version,torrents=rows_for_ui(rows),error="",sampled=int(time.time()))
            method='密码登录' if settings['username'] else '免登录'
            event(f'WebUI 连接成功（{method}），已读取 {len(rows)} 个任务','ok')
        elif action=='enable':
            check(not cfg['enabled'] and not qb.PENDING.exists(),'已启用或存在未完成的重置。')
            check(client and status['connected'],'请先连接 qB。')
            h=data['hash']
            path=qb.backup(h)
            check(data.get('confirm')==h[-6:],'请输入目标哈希末六位。')
            unit=data['unit']
            limit=data['amount']
            check(type(limit) is int and 1<=limit<=1000000 and unit in ('GB','GiB'),'请输入 1 到 1,000,000 之间的整数阈值。')
            t=client.one(h)
            check(t and t['progress']<1 and t['content_path']==data['content_path'] and t['total_size']==data['total_size'],'任务已变化或完成，请重新选择。')
            target={k:t[k] for k in ('hash','name','content_path','save_path','total_size')}
            target.update(download_path=t.get('download_path',''),limit=limit*(qb.G if unit=='GiB' else 10**9),unit=unit,amount=limit)
            qb.validate(t,target)
            qb.unique(client,target)
            if client.can_export:
                save_backup(h,client.api('torrents/export?hash='+h))
            else:
                check(path.is_file(),'该版本无法导出种子，请先提供原始 .torrent 文件。')
                qb.verify(path.read_bytes(),h)
            if cfg['target']!=target:
                cfg['rounds']=0
            cfg.update(target=target,enabled=True)
            try:
                event(f"已备份种子并开启循环，阈值 {limit} {unit}","ok")
            except Exception:
                cfg['enabled']=False
                raise
        else:
            raise RuntimeError('未知操作。')
        WAKE.set()
        return snapshot()

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self,*args):
        pass

    def send(self,obj,code=200,kind="application/json",cookie=None):
        payload=obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type",kind+"; charset=utf-8")
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        if cookie is not None:
            self.send_header("Set-Cookie","qbloop="+cookie+"; HttpOnly; SameSite=Strict; Path=/"+("; Secure" if os.getenv("SECURE_COOKIE")=="1" else ""))
        self.end_headers()
        self.wfile.write(payload)

    def session(self):
        cookie=SimpleCookie(self.headers.get("Cookie",""))
        return cookie["qbloop"].value if "qbloop" in cookie else ""

    def authorized(self):
        with LOCK:
            return sessions.get(self.session(),0)>time.time()

    def do_GET(self):
        self.path=self.path.partition("?")[0]
        assets={"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css"),"/icon.svg":("icon.svg","image/svg+xml")}
        if self.path in assets:
            name,kind=assets[self.path]
            return self.send((STATIC/name).read_bytes(),kind=kind)
        if self.path=="/health":
            return self.send({"ok":True})
        if self.path=="/api/state":
            return self.send(snapshot()) if self.authorized() else self.send({},401)
        self.send({},404)

    def do_POST(self):
        try:
            length=int(self.headers.get("Content-Length","0"))
            if self.path=="/api/backup":
                if not self.authorized():
                    return self.send({},401)
                if self.headers.get("X-QB-Loop")!="1" or self.headers.get_content_type()!="application/x-bittorrent":
                    return self.send({},403)
                check(0<length<=MAX_TORRENT,'请提供不超过 32 MiB 的 .torrent 文件。')
                h=self.headers.get('X-Torrent-Hash','')
                qb.backup(h)
                import_backup(h,self.rfile.read(length))
                return self.send(snapshot())
            if not (0<length<=8192 and self.headers.get("X-QB-Loop")=="1" and self.headers.get_content_type()=="application/json"):
                return self.send({},403)
            data=json.loads(self.rfile.read(length))
            if self.path=="/api/login":
                with LOCK:
                    now=time.time()
                    if len(failures)==10 and now-failures[0]<60:
                        return self.send({"error":"请稍等一分钟后再登录。"},429)
                    if not hmac.compare_digest(ADMIN.encode(),data["password"].encode()):
                        failures.append(now)
                        return self.send({"error":"管理密码不正确。"},401)
                    failures.clear()
                    for key in list(sessions):
                        if sessions[key]<=now: sessions.pop(key)
                    token=secrets.token_urlsafe(32)
                    sessions[token]=now+43200
                    return self.send(snapshot(),cookie=token)
            if not self.authorized():
                return self.send({},401)
            if self.path=="/api/logout":
                with LOCK:
                    sessions.pop(self.session(),None)
                return self.send({},cookie="")
            if not self.path.startswith('/api/'):
                return self.send({},404)
            result=change(self.path[5:],data)
        except LoginRequired as exc:
            return self.send({"error":str(exc),"login_required":True},400)
        except Exception as exc:
            return self.send({"error":reason(exc)},400)
        self.send(result)

def main():
    check(len(ADMIN)>=12,"请设置至少 12 位的 ADMIN_PASSWORD。")
    qb.ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    if qb.CFG.exists():
        cfg.update(json.loads(qb.CFG.read_text(encoding="utf8")))
    if qb.PENDING.exists():
        cfg['enabled']=False
        event('上次重置中断，请检查 qB 并手动恢复。','error')
    server=ThreadingHTTPServer((os.getenv("BIND","0.0.0.0"),int(os.getenv("PORT","8787"))),Handler)
    threading.Thread(target=monitor,daemon=True).start()
    server.serve_forever()

if __name__=="__main__":
    main()
