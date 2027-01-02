"""Exercise one real reset with an isolated local qB process and generated data."""
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

import engine as qb
import app

def run(root):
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
        qb.ROOT=root
        qb.PENDING=root/'reset.pending'
        save=root/'files'
        save.mkdir()
        block=b'a'*1048576
        (save/'demo.bin').write_bytes(block+b'b'*len(block))
        pieces=hashlib.sha1(block).digest()*2
        info=b'd6:lengthi2097152e4:name8:demo.bin12:piece lengthi1048576e6:pieces40:'+pieces+b'7:privatei1ee'
        blob=b'd4:info'+info+b'e'
        h=hashlib.sha1(info).hexdigest()
        q.api('torrents/add',dict(savepath=str(save),paused='false',stopped='false'),blob)
        try:
            t=qb.wait_for(q,h,lambda row:row and row['state'] in qb.ACTIVE and row['completed']==len(block),35)
            assert t['content_path']==str(save/'demo.bin')
            backup = q.api('torrents/export?hash='+h) if q.can_export else blob
            qb.verify(backup,h)
            qb.backup(h).write_bytes(backup)
            qb.CFG=root/'settings.json'
            app.client=q
            app.cfg.update(url=q.url,username='',password='',target=dict(t,limit=len(block),max_rounds=1),
                           enabled=True,rounds=0)
            assert app.poll()==1
            assert app.cfg['rounds']==1 and not app.cfg['enabled']
            assert not qb.PENDING.exists()
            assert app.poll()==5
            assert q.one(h)['completed']==0
            print('Real torrent reset passed, stopped at one round')
        except Exception:
            print('Current qB task:',q.one(h))
            raise
    finally:
        proc.terminate()
        proc.wait(timeout=20)

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
