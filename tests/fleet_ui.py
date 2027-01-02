"""Run the actual dashboard against two local, synthetic WebUI servers."""
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import threading
from contextlib import ExitStack

import app
import test_engine as fake


def run():
    with ExitStack() as stack:
        fixture=fake.Tests()
        fixture.setUp()
        stack.callback(fixture.doCleanups)
        a=fixture.s
        b=fake.HTTPServer(("127.0.0.1",0),fake.Handler)
        stack.callback(b.server_close)
        stack.callback(b.shutdown)
        threading.Thread(target=b.serve_forever,args=(.01,),daemon=True).start()
        b.anonymous=True
        b.version="v5.0.3"
        b.t=dict(fake.base,name="远程备份",completed=5*app.qb.G)
        b.others=[]
        a.t.update(name="开放数据集 · 年度归档",completed=42*app.qb.G,dlspeed=25340000)
        info=fake.info.replace(b"demo",b"next")
        h=hashlib.sha1(info).hexdigest()
        a.others=[dict(fake.base,hash=h,name="影像资料 · 第二卷",content_path="/media/next",completed=18*app.qb.G)]
        a.exports={h:b'd4:info'+info+b'e'}
        app.ADMIN=secrets.token_hex(16)
        app.initialize()
        http=app.ThreadingHTTPServer(("127.0.0.1",0),app.Handler)
        stack.callback(http.server_close)
        stack.callback(http.shutdown)
        threading.Thread(target=http.serve_forever,args=(.01,),daemon=True).start()
        env=dict(os.environ,TEST_ADMIN=app.ADMIN)
        subprocess.run([os.environ.get("NODE_BIN","node"),str(Path(__file__).with_name("fleet.cjs")),
                        str(http.server_port),str(a.server_port),str(b.server_port)],env=env,check=True)
        assert len(app.devices)==1
        assert len(next(iter(app.devices.values())).jobs)==1
        assert not a.calls

if __name__=="__main__":
    run()
