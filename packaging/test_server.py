"""Smoke-test a frozen headless server, including authentication and static assets."""
import argparse,json,os
from pathlib import Path
import socket,subprocess,tempfile,time
from urllib.request import Request,urlopen
from urllib.error import URLError,HTTPError
p=argparse.ArgumentParser();p.add_argument('--dist',type=Path,required=True);a=p.parse_args()
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp);password=root/'password';password.write_text('native-server-test-password')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    exe=a.dist.resolve()/'TVConverterServer'/('TVConverterServer.exe' if os.name=='nt' else 'TVConverterServer')
    with (root/'console.log').open('wb') as log:
        process=subprocess.Popen([str(exe),'--root',str(root),'--state',str(root/'state'),'--port',str(port),'--password-file',str(password)],stdout=log,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+30;base=f'http://127.0.0.1:{port}'
            while True:
                try:
                    with urlopen(base,timeout=1) as r:assert b'TV Converter' in r.read()
                    break
                except URLError:
                    if time.monotonic()>deadline or process.poll() is not None:raise RuntimeError((root/'console.log').read_text())
                    time.sleep(.1)
            req=Request(base+'/api/login',data=json.dumps({'password':'native-server-test-password'}).encode(),headers={'Content-Type':'application/json'})
            with urlopen(req) as r:cookie=r.headers['Set-Cookie'].split(';')[0]
            with urlopen(Request(base+'/api/state',headers={'Cookie':cookie})) as r:assert json.load(r)['jobs']==[]
            with urlopen(base+'/app.js') as r:assert b'/api/jobs' in r.read()
            print('Frozen server startup, authentication, queue API and assets passed.')
        finally:
            process.terminate();process.wait(timeout=15)
