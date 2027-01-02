"""qB Loop dashboard with one independent worker per qBittorrent instance."""
import collections
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import urllib.error
from datetime import datetime, timezone
from contextlib import nullcontext
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import engine as qb
from engine import check

STATIC = Path(__file__).parent / "static"
ADMIN = os.getenv("ADMIN_PASSWORD","")
LOCK = threading.RLock()
devices = {}
running = False
sessions = {}
failures = collections.deque(maxlen=10)
defaults = dict(url=os.getenv("QB_URL","http://127.0.0.1:8080").rstrip("/"),
    username=os.getenv("QB_USERNAME","admin"), password=os.getenv("QB_PASSWORD",""),
    target=None, enabled=False, rounds=0)
MAX_TORRENT = 32*1024*1024
PASSWORD_ROUNDS = 600_000

def admin_file():
    return qb.ROOT / "admin.json"

def setup_required():
    return not ADMIN and not admin_file().exists()

def password_digest(password, salt, rounds):
    return hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),rounds).hex()

def valid_admin(password):
    path=admin_file()
    if not path.exists():
        return bool(ADMIN) and hmac.compare_digest(ADMIN.encode(),password.encode())
    record=json.loads(path.read_text(encoding="utf8"))
    digest=password_digest(password,record["salt"],record["rounds"])
    return hmac.compare_digest(record["digest"],digest)

def save_admin(password):
    check(isinstance(password,str) and len(password.strip())>=12,"管理密码至少需要 12 个字符。")
    salt=secrets.token_hex(16)
    record=dict(salt=salt,rounds=PASSWORD_ROUNDS,digest=password_digest(password,salt,PASSWORD_ROUNDS))
    path=admin_file()
    temp=path.with_suffix(".tmp")
    with temp.open("w",encoding="utf8") as f:
        json.dump(record,f)
        f.flush()
        os.fsync(f.fileno())
    temp.replace(path)
    sessions.clear()

def persist():
    temp = qb.CFG.with_suffix(".tmp")
    with temp.open("w",encoding="utf8") as f:
        json.dump(dict(schema=2,downloaders={k:d.cfg for k,d in devices.items()}),f,ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    temp.replace(qb.CFG)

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

def save_backup(path,h,blob):
    try:
        qb.verify(blob,h)
    except (ValueError,IndexError,RecursionError) as exc:
        raise RuntimeError('种子文件损坏或格式错误。') from exc
    tmp=path.with_suffix('.part')
    tmp.write_bytes(blob)
    qb.verify(tmp.read_bytes(),h)
    tmp.replace(path)

def rows_for_ui(rows):
    keys=('name','hash','total_size','size','content_path','save_path','completed','state','dlspeed','progress')
    return [{k:t.get(k) for k in keys} for t in rows]


def reached(job):
    maximum=job["target"].get("max_rounds",0)
    check(type(maximum) is int and 0<=maximum<=1000000,"最大轮次设置无效。")
    return maximum>0 and job["rounds"]>=maximum


def endpoint(url):
    u=urlsplit(url)
    return (u.scheme,u.hostname,u.port or (443 if u.scheme=='https' else 80),u.path.rstrip('/'))


class Downloader:
    """One polling thread per WebUI. Only this thread resets its tasks."""
    def __init__(self, key, config):
        self.id=key
        self.cfg=config
        self.jobs=config["jobs"]
        self.directory=qb.ROOT if key=="default" else qb.ROOT/"downloaders"/key
        self.directory.mkdir(parents=True,exist_ok=True)
        self.client=None
        self.status=dict(connected=False,version="",torrents=[],error="",sampled=0)
        self.wake=threading.Event()
        self.edit=threading.Lock()
        self.busy=None
        self.phase=""

    def marker(self,h):
        return qb.backup(h,self.directory).with_suffix(".pending")

    def active(self):
        return self.busy or any(job["enabled"] or self.marker(h).exists()
                                for h,job in self.jobs.items())

    def event(self,text,level="info",h=None):
        with LOCK:
            record=dict(time=datetime.now(timezone.utc).isoformat(),text=text,level=level,hash=h)
            self.cfg["events"].insert(0,record)
            del self.cfg["events"][100:]
            qb.log(self.id,h[-6:] if h else "-",text)
            persist()

    def public(self):
        jobs=[]
        for h,job in self.jobs.items():
            jobs.append(dict(job,busy=h==self.busy,phase=self.phase if h==self.busy else "",
                             pending=self.marker(h).exists()))
        return dict(self.status,id=self.id,name=self.cfg['name'],url=self.cfg['url'],
                    username=self.cfg['username'],has_password=bool(self.cfg["password"]),
                    jobs=jobs,events=self.cfg['events'].copy(),
                    can_export=getattr(self.client,'can_export',None),
                    backups=[p.stem for p in self.directory.glob("*.torrent")]
                            if self.client and not self.client.can_export else [])

    def online(self,client,rows):
        self.client=client
        self.status.update(connected=True,version=client.version,torrents=rows_for_ui(rows),
                           sampled=int(time.time()),error="")

    def notify(self,text):
        with LOCK:
            self.phase=text
            self.event(text,h=self.busy)

    def finish(self,row):
        with LOCK:
            h=self.busy
            job=self.jobs[h]
            job["rounds"]+=1
            fresh=rows_for_ui([row])[0]
            self.status["torrents"]=[fresh if t["hash"]==h else t for t in self.status["torrents"]]
            message=f"第 {job['rounds']} 轮重置完成，已重新开始下载。"
            if reached(job):
                job["enabled"]=False
                message+="已达最大轮次，循环已关闭。"
            self.event(message,"ok",h)

    def poll(self):
        with LOCK:
            previous=self.client
            settings=self.cfg.copy()
            if not settings["password"] and settings["username"] and not previous:
                self.status.update(error="请先连接 qBittorrent WebUI。")
                return 30
            jobs=list(self.jobs.items())
        try:
            client=previous or connect(settings)
            rows=client.info()
            by_hash={t['hash']:t for t in rows}
        except Exception as exc:
            with LOCK:
                if self.client is previous:
                    self.client=None
                    self.status.update(connected=False,error=reason(exc))
            return 30
        with LOCK:
            if devices.get(self.id) is not self or self.client is not previous:
                return 1
            self.online(client,rows)
        changed=False
        for h,job in jobs:
            with LOCK:
                if self.client is not client or devices.get(self.id) is not self:
                    break
                if self.jobs.get(h) is not job or not job['enabled']:
                    continue
                self.busy=h
            try:
                if reached(job):
                    with LOCK:
                        job['enabled']=False
                        self.event("已达最大轮次，循环已关闭。","ok",h)
                    continue
                # Re-read after another reset. The earlier sample may be minutes old.
                row=client.one(h) if changed else by_hash.get(h)
                if qb.cycle(client,job["target"],row,self.notify,self.finish,self.directory):
                    changed=True
            except Exception as exc:
                changed=True
                with LOCK:
                    job.update(enabled=False,error=reason(exc))
                    self.event("已关闭循环。"+reason(exc),"error",h)
            finally:
                with LOCK:
                    self.busy=None
                    self.phase=""
        return 1 if changed else 5

    def monitor(self):
        while True:
            with LOCK:
                if devices.get(self.id) is not self:
                    return
            try:
                delay=self.poll()
            except Exception as exc:
                with LOCK:
                    self.status.update(error=reason(exc),connected=False)
                    qb.log(self.id,"监控异常",type(exc).__name__)
                delay=30
            self.wake.wait(delay)
            self.wake.clear()

    def start(self):
        if running:
            threading.Thread(target=self.monitor,daemon=True).start()

    def prepare(self,h,data=None,blob=None):
        """Verify and back up a task without holding the dashboard lock over HTTP."""
        with self.edit:
            with LOCK:
                check(devices.get(self.id) is self,"下载器已变化，请刷新。")
                path=qb.backup(h,self.directory)
                old=self.jobs.get(h,{})
                check(not old.get('enabled') and h!=self.busy and not self.marker(h).exists(),
                      '该任务已启用或存在未完成的重置。')
                client=self.client
                check(client and self.status['connected'],'请先连接 qB。')
            if blob is not None:
                check(client.one(h),'任务不存在。')
                save_backup(path,h,blob)
                self.event("已校验并保存种子备份","ok",h)
                return
            check(data.get("confirm")==h[-6:],"请输入目标哈希末六位。")
            unit=data["unit"]
            amount=data["amount"]
            maximum=data["max_rounds"]
            check(type(amount) is int and 1<=amount<=1000000 and unit in ("GB","GiB"),
                  "请输入 1 到 1,000,000 之间的整数阈值。")
            check(type(maximum) is int and 0<=maximum<=1000000,
                  "最大轮次必须是 0 到 1,000,000 之间的整数。")
            t=client.one(h)
            check(t and 0<=t["progress"]<1 and t["content_path"]==data["content_path"]
                  and t["total_size"]==data["total_size"],"任务已变化或完成，请重新选择。")
            target={k:t[k] for k in ("hash","name","content_path","save_path","total_size")}
            target.update(download_path=t.get("download_path",""),unit=unit,amount=amount,
                          limit=amount*(qb.G if unit=="GiB" else 10**9),max_rounds=maximum)
            qb.validate(t,target)
            qb.unique(client,target)
            if client.can_export:
                save_backup(path,h,client.api("torrents/export?hash="+h))
            else:
                check(path.is_file(),"该版本无法导出种子，请先提供原始 .torrent 文件。")
                qb.verify(path.read_bytes(),h)
            with LOCK:
                check(client is self.client,"下载器连接已变化，请重新确认。")
                previous=old.get("target",{})
                same=all(previous.get(k)==target[k] for k in ("hash","content_path","limit"))
                same=same and previous.get("max_rounds",0)==maximum
                rounds=old["rounds"] if same and not reached(old) else 0
                self.jobs[h]=dict(target=target,enabled=True,rounds=rounds,error="")
                try:
                    label=f"最多 {maximum} 轮" if maximum else "不限轮次"
                    self.event(f"已备份种子并开启循环，阈值 {amount} {unit}，{label}","ok",h)
                except Exception:
                    self.jobs[h]["enabled"]=False
                    raise
            self.wake.set()

    def control(self,action,h,data):
        with LOCK:
            job=self.jobs.get(h)
            check(job and devices.get(self.id) is self,"未找到指定循环。")
            check(h!=self.busy,"该任务正在重置，请稍候。")
            if action=="disable":
                job["enabled"]=False
                self.event("已关闭循环，qB 原任务保持原状",h=h)
            elif action=="recover":
                check(self.marker(h).exists() and not job["enabled"],"没有待处理的重置。")
                check(data.get("confirm")==h[-6:],"哈希末六位不匹配。")
                self.marker(h).unlink()
                job["error"]=""
                self.event("已确认人工检查，循环仍关闭",h=h)
            elif action=="forget":
                check(not job["enabled"] and not self.marker(h).exists() and not self.edit.locked(),
                      "请先关闭该循环并完成检查。")
                del self.jobs[h]
                self.event("已移除循环规则，保留 qB 任务和种子备份",h=h)
            else:
                raise RuntimeError("未知操作。")
            self.wake.set()


def snapshot():
    with LOCK:
        return {"downloaders":[d.public() for d in devices.values()]}


def device(key):
    with LOCK:
        check(key in devices,"下载器不存在，请刷新页面。")
        return devices[key]


def configure(data):
    adding=data.get("create") is True
    current=None if adding else device(data["downloader"])
    with (current.edit if current else nullcontext()):
        url=data["url"].strip().rstrip("/")
        user=data.get("username","").strip()
        password=data.get("password","")
        name=data.get("name","").strip() or urlsplit(url).netloc
        check(name and len(name)<=60,"下载器名称需为 1 到 60 个字符。")
        with LOCK:
            if current:
                check(devices.get(current.id) is current and not current.active(),
                      "请先关闭此下载器上的循环并处理未完成的重置。")
                if url!=current.cfg["url"]:
                    check(not current.jobs,"更换地址前请移除旧规则，或新增下载器。")
                elif user and not password and user==current.cfg["username"]:
                    password=current.cfg["password"]
        settings=dict(url=url,username=user,password=password)
        mode=data.get("auth_mode","password" if user else "none")
        new,rows=test_connection(settings,mode)
        with LOCK:
            for other in devices.values():
                if other is not current:
                    check(endpoint(other.cfg["url"])!=endpoint(url),"此 WebUI 地址已经添加。")
                    check(other.cfg["name"]!=name,"下载器名称已存在，请换一个名称。")
            # A new endpoint gets a new identity and never inherits old backups.
            replace=current and endpoint(current.cfg["url"])!=endpoint(url)
            if adding or replace:
                d=Downloader(secrets.token_hex(8),dict(jobs={},events=[]))
                if replace:
                    del devices[current.id]
                    current.wake.set()
                devices[d.id]=d
            else:
                d=current
            d.cfg.update(settings,name=name)
            d.online(new,rows)
            method="密码登录" if settings["username"] else "免登录"
            d.event(f"WebUI 连接成功（{method}），已读取 {len(rows)} 个任务","ok")
            if adding or replace:
                d.start()
            else:
                d.wake.set()
            return d.id


def change(action,data):
    if action=="connect":
        key=configure(data)
        return dict(snapshot(),selected_id=key)
    d=device(data.get("downloader"))
    if action=="remove":
        with d.edit, LOCK:
            check(devices.get(d.id) is d and len(devices)>1,"至少保留一个下载器。")
            check(not d.jobs and not d.active(),"请先移除此下载器的循环规则。")
            del devices[d.id]
            d.wake.set()
            persist()
    elif action=="enable":
        d.prepare(data["hash"],data=data)
    else:
        d.control(action,data["hash"],data)
    return snapshot()


def initialize():
    global devices
    saved=json.loads(qb.CFG.read_text(encoding="utf8")) if qb.CFG.exists() else {}
    if "downloaders" in saved:
        check(saved.get("schema")==2 and saved["downloaders"],"下载器配置格式不正确。")
        devices={key:Downloader(key,c) for key,c in saved["downloaders"].items()}
    else:
        legacy={**defaults,**saved}
        jobs={}
        if legacy.get("target"):
            h=legacy["target"]["hash"]
            jobs[h]={k:legacy[k] for k in ("target","enabled","rounds")}
        d=Downloader("default",dict(name="默认下载器",jobs=jobs,events=legacy.get("events",[]),
            **{k:legacy[k] for k in ("url","username","password")}))
        devices={d.id:d}
        if qb.PENDING.exists():
            h=qb.PENDING.read_text().strip()
            check(h in jobs,"上次重置标记与任务不匹配，请检查数据卷。")
            qb.PENDING.replace(d.marker(h))
    for d in devices.values():
        for h,job in d.jobs.items():
            check(h==job["target"]["hash"],"任务配置与哈希不一致。")
            if d.marker(h).exists():
                job.update(enabled=False,error="上次重置中断，请检查 qB 并手动恢复。")
    if saved:
        persist()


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

    def authenticate(self,action,data):
        with LOCK:
            now=time.time()
            if action=="setup":
                if not setup_required():
                    return self.send({"error":"管理密码已设置，请登录。"},409)
                save_admin(data["password"])
            else:
                changing=action=="password"
                if changing and not self.authorized():
                    return self.send({},401)
                if len(failures)==10 and now-failures[0]<60:
                    return self.send({"error":"请稍等一分钟后再试。"},429)
                if not valid_admin(data["current"] if changing else data["password"]):
                    failures.append(now)
                    return self.send({"error":"当前管理密码不正确。"},400 if changing else 401)
                if changing:
                    save_admin(data["password"])
            failures.clear()
            for key in list(sessions):
                if sessions[key]<=now:
                    sessions.pop(key)
            token=secrets.token_urlsafe(32)
            sessions[token]=now+43200
            result=snapshot()
        return self.send(result,cookie=token)

    def do_GET(self):
        self.path=self.path.partition("?")[0]
        assets={"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css"),"/icon.svg":("icon.svg","image/svg+xml")}
        if self.path in assets:
            name,kind=assets[self.path]
            return self.send((STATIC/name).read_bytes(),kind=kind)
        if self.path=="/health":
            return self.send({"ok":True})
        if self.path=="/api/state":
            return self.send(snapshot()) if self.authorized() else self.send({"setup_required":setup_required()},401)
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
                d=device(self.headers.get("X-Downloader"))
                d.prepare(h,blob=self.rfile.read(length))
                return self.send(snapshot())
            if not (0<length<=8192 and self.headers.get("X-QB-Loop")=="1" and self.headers.get_content_type()=="application/json"):
                return self.send({},403)
            data=json.loads(self.rfile.read(length))
            if self.path in ("/api/setup","/api/login","/api/password"):
                return self.authenticate(self.path[5:],data)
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
    global running
    qb.ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not admin_file().exists():
        check(not ADMIN or len(ADMIN)>=12,"请设置至少 12 位的 ADMIN_PASSWORD。")
        check(ADMIN or not (qb.CFG.exists() or qb.PENDING.exists()),
              "旧数据卷需要原 ADMIN_PASSWORD。登录后可在网页改密，再移除环境变量。")
    initialize()
    server=ThreadingHTTPServer((os.getenv("BIND","0.0.0.0"),int(os.getenv("PORT","8787"))),Handler)
    running=True
    for d in devices.values():
        d.start()
    server.serve_forever()

if __name__=="__main__":
    main()
