import os, json, re, time, hashlib, secrets, urllib.request as request
from urllib.parse import urlencode
from pathlib import Path, PurePosixPath

from datetime import datetime

ROOT = Path(os.environ.get('DATA_DIR','data'))
CFG = ROOT/'settings.json'
PENDING = ROOT/'reset.pending'
G = 1024**3
os.umask(0o077)

def check(value, message):
    if not value:
        raise RuntimeError(message)

def log(*args):
    print(datetime.now().isoformat(timespec='seconds'), *args, flush=True)

class LocalOnly(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError('WebUI 返回重定向，请检查内部 HTTP 端口。')

class Client:
    def __init__(self, cfg):
        self.url = cfg['url']
        self.http = request.build_opener(request.ProxyHandler({}), LocalOnly(), request.HTTPCookieProcessor())
        if cfg['username']:
            result = self.api('auth/login', {'username':cfg['username'], 'password':cfg['password']})
            check(result.strip() == b'Ok.', 'WebUI 登录失败，请核对用户名和密码。')
        self.version = self.api('app/version').decode().strip()
        version = re.match(r'^v?(\d+)\.(\d+)', self.version)
        check(version, '该地址未返回 qB 版本，请检查 WebUI 地址和登录方式。')
        self.major, self.minor = map(int,version.groups())
        check(self.major in (4,5) and (self.major,self.minor)>=(4,3), '需要 qB 4.3 或更高版本。')
        self.can_export = (self.major,self.minor)>=(4,5)
        self.stop = 'stop' if self.major == 5 else 'pause'
        self.start = 'start' if self.major == 5 else 'resume'

    def api(self, method, data=None, torrent=None):
        headers = {'Referer':self.url+'/', 'Origin':self.url}
        if torrent is not None:
            b = secrets.token_hex(16).encode()
            headers['Content-Type'] = 'multipart/form-data; boundary='+b.decode()
            body = b''.join(b'--'+b+b'\r\nContent-Disposition: form-data; name="'+k.encode()+b'"\r\n\r\n'+str(v).encode()+b'\r\n' for k,v in data.items())
            body += b'--'+b+b'\r\nContent-Disposition: form-data; name="torrents"; filename="backup.torrent"\r\nContent-Type: application/x-bittorrent\r\n\r\n'+torrent+b'\r\n--'+b+b'--\r\n'
        else:
            body = None if data is None else urlencode(data).encode()
        with self.http.open(request.Request(self.url+'/api/v2/'+method, body, headers), timeout=15) as response:
            result = response.read()
            check(result.strip() != b'Fails.', 'qB 请求失败 '+method)
            return result

    def info(self, h=None):
        return json.loads(self.api('torrents/info'+('?hashes='+h if h else '')))

    def one(self, h):
        rows = self.info(h)
        if not rows:
            return None
        check(len(rows)==1 and rows[0]['hash']==h, '任务哈希不匹配。')
        return rows[0]

    def action(self, name, h, **options):
        self.api('torrents/'+name, dict(hashes=h, **options))

# Find the raw bencoded info dictionary without re-encoding it.
def verify(blob, h):
    def skip(i):
        c = blob[i:i+1]
        if c == b'i':
            return blob.index(b'e',i+1)+1
        if c in (b'd', b'l'):
            i += 1
            while blob[i:i+1] != b'e':
                i = skip(i)
            return i+1
        j = blob.index(b':',i)
        check(blob[i:j].isdigit(), '种子数据格式错误。')
        return j+1+int(blob[i:j])
    check(blob.startswith(b'd') and blob.endswith(b'e'), '未能导出有效的 .torrent。')
    i, info = 1, None
    while i<len(blob)-1:
        j = skip(i)
        k = skip(j)
        if blob[i:j]==b'4:info':
            check(info is None, '重复的 info 字段。')
            info = blob[j:k]
        i = k
    check(i==len(blob)-1 and info and info.startswith(b'd'), '种子文件不完整。')
    v2 = hashlib.sha256(info).hexdigest()
    check(h in (hashlib.sha1(info).hexdigest(), v2, v2[:40]), '备份种子与目标哈希不一致。')

def backup(h, directory=None):
    check(re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', h), '哈希格式错误。')
    return (directory or ROOT)/(h+'.torrent')

def validate(t, cfg):
    check(t and all(t.get(k)==cfg[k] for k in ('hash','save_path','content_path','total_size')), '任务缺失、路径或大小已变更。')
    check(t['total_size']>cfg['limit'] and t['size']==t['total_size'], '请选择超过阈值且全部文件都勾选的种子。')
    check(t.get('download_path','')==cfg.get('download_path',''), '临时下载路径已更改。')
    check(t['content_path'] and t['save_path'] and PurePosixPath(t['content_path']) != PurePosixPath(t['save_path']), '请给任务使用独立的内容目录或文件。')

def unique(q, cfg):
    path = PurePosixPath(cfg['content_path'])
    for t in q.info():
        if t['hash']==cfg['hash'] or not t.get('content_path'):
            continue
        other = PurePosixPath(t['content_path'])
        check(path!=other and path not in other.parents and other not in path.parents, '另一个任务使用重叠路径，已拒绝操作。')

def wait_for(q,h,predicate,secs=120):
    for _ in range(secs):
        t = q.one(h)
        if predicate(t):
            return t
        time.sleep(1)
    raise RuntimeError('等待 qB 操作超时。')

def stopped(t):
    return t and t['state'] in ('stoppedDL','pausedDL')

ACTIVE = ('downloading','stalledDL','forcedDL','queuedDL')
def cycle(q,cfg,t,notify=log,on_complete=None,directory=None):
    h = cfg['hash']
    path = backup(h,directory)
    marker = path.with_suffix('.pending') if directory is not None else PENDING
    validate(t,cfg)
    check(not marker.exists(),'上次重置未完成，请检查 qB。')
    if t['state'] not in ACTIVE or t['completed']<cfg['limit'] or t['progress']>=1:
        return False
    blob = path.read_bytes()
    verify(blob,h)
    unique(q,cfg)
    notify('达到阈值，正在停止下载')
    q.action(q.stop,h)
    t = wait_for(q,h,stopped)
    validate(t,cfg)
    check(t['completed']>=cfg['limit'] and t['progress']<1,'停止后任务状态已改变。')
    unique(q,cfg)
    opts = dict(savepath=t['save_path'],autoTMM='false',contentLayout='Original',paused='true',stopped='true')
    for k in ('category','tags'):
        if t.get(k):
            opts[k] = t[k]
    if t.get('download_path'):
        opts.update(useDownloadPath='true',downloadPath=t['download_path'])
    for k, param in (('up_limit','upLimit'), ('dl_limit','dlLimit')):
        if t.get(k,0)>0:
            opts[param] = t[k]
    marker.write_text(h)
    notify('正在删除指定任务及数据')
    q.action('delete',h,deleteFiles='true')
    wait_for(q,h,lambda row:row is None)
    time.sleep(8)
    check(q.one(h) is None, '任务已被其他程序添加。')
    notify('正在使用备份重新添加种子')
    q.api('torrents/add',opts,blob)
    t = wait_for(q,h,stopped,600)
    validate(t,cfg)
    check(t['completed']==0,'重新添加后仍有数据，请检查回收站、磁盘和删除权限。')
    q.action(q.start,h)
    restarted = wait_for(q,h,lambda row:row and row['state'] in ACTIVE)
    # Keep the recovery marker until the monitor has persisted the new count.
    if on_complete:
        on_complete(restarted)
    else:
        notify('已重新开始下载')
    marker.unlink()
    return True

