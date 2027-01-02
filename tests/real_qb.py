"""Exercise two real local qB instances with shared hashes and independent storage."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

import engine as qb
import app

@contextmanager
def instance(root):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    config=root/'config/qBittorrent/qBittorrent.conf'
    config.parent.mkdir(parents=True)
    config.write_text(r"""[LegalNotice]
Accepted=true
[Preferences]
WebUI\Address=127.0.0.1
WebUI\LocalHostAuth=false
WebUI\Port="""+str(port)+r"""
Connection\UPnP=false
[BitTorrent]
Session\DHTEnabled=false
Session\LSDEnabled=false
Session\PeXEnabled=false
""")
    env=dict(os.environ,HOME=str(root),XDG_CONFIG_HOME=str(root/'config'),
             XDG_DATA_HOME=str(root/'share'),XDG_CACHE_HOME=str(root/'cache'))
    proc=subprocess.Popen(['qbittorrent-nox','--webui-port='+str(port)],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL)
    try:
        for _ in range(30):
            try:
                q=qb.Client(dict(url='http://127.0.0.1:'+str(port),username=''))
                break
            except OSError:
                time.sleep(1)
        else:
            raise RuntimeError('Could not start qB')
        print('qB',q.version,flush=True)
        yield q
    finally:
        proc.terminate()
        proc.wait(timeout=20)

def seed(d,save,name,maximum):
    q=d.client
    save.mkdir(exist_ok=True)
    block=b'a'*1048576
    (save/name).write_bytes(block+b'b'*len(block))
    pieces=hashlib.sha1(block).digest()*2
    info=b'd6:lengthi2097152e4:name8:'+name.encode()+b'12:piece lengthi1048576e6:pieces40:'+pieces+b'7:privatei1ee'
    blob=b'd4:info'+info+b'e'
    h=hashlib.sha1(info).hexdigest()
    q.api('torrents/add',dict(savepath=str(save),paused='false',stopped='false'),blob)
    t=qb.wait_for(q,h,lambda row:row and row['state'] in qb.ACTIVE and row['completed']==len(block),35)
    assert t['content_path']==str(save/name)
    backup=q.api('torrents/export?hash='+h) if q.can_export else blob
    app.save_backup(qb.backup(h,d.directory),h,backup)
    d.jobs[h]=dict(target=dict(t,limit=len(block),max_rounds=maximum),enabled=True,rounds=0)
    return h


def run(root):
    qb.ROOT=root
    qb.PENDING=root/'reset.pending'
    qb.CFG=root/'settings.json'
    app.initialize()
    with instance(root/'a') as first, instance(root/'b') as second:
        a=app.device('default')
        a.client=first
        a.cfg.update(url=first.url,username='',password='')
        key=app.configure(dict(create=True,name='B',url=second.url,auth_mode='none'))
        b=app.device(key)
        h=seed(a,root/'files-a','demo.bin',1)
        other=seed(a,root/'files-a','next.bin',3)
        assert seed(b,root/'files-b','demo.bin',2)==h
        assert a.directory!=b.directory
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda d:d.poll(),[a,b]))
        assert results==[1,1]
        for d in (a,b):
            for key,job in d.jobs.items():
                assert job['rounds']==1 and not d.marker(key).exists()
                assert d.client.one(key)['completed']==0
            assert d.poll()==5
        assert not a.jobs[h]['enabled']
        assert a.jobs[other]['enabled'] and b.jobs[h]['enabled']
        app.initialize()
        assert not app.device('default').jobs[h]['enabled']
        assert app.device(b.id).jobs[h]['rounds']==1
        print('Real multi-downloader reset passed: 2 WebUIs, 3 loops, isolated limits and restart')


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
