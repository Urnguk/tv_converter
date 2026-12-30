"""Smoke-test a frozen headless server, including authentication and static assets."""
import argparse,json,os
from pathlib import Path
import socket,subprocess,tempfile,time,sys
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import URLError,HTTPError
p=argparse.ArgumentParser();p.add_argument('--dist',type=Path,required=True);a=p.parse_args()
urlopen=build_opener(ProxyHandler({})).open  # Local tests must not use a system/PAC proxy.
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp);password=root/'password';password.write_text('native-server-test-password')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    exe=(a.dist.resolve()/'TVConverterServer.app/Contents/MacOS/TVConverterServer' if sys.platform=='darwin' else a.dist.resolve()/'TVConverterServer'/('TVConverterServer.exe' if os.name=='nt' else 'TVConverterServer'))
    gui_report=root/'gui.json'
    result=subprocess.run([str(exe),'--self-test-server-gui',str(gui_report)],timeout=30)
    assert result.returncode==0 and json.loads(gui_report.read_text())['gui'], 'Server GUI did not start'
    assert json.loads(gui_report.read_text())['roots'] is None, 'GUI must not require initial folders'
    print('Packaged server GUI starts without folders and binds its GUI-selected port.')
    with (root/'console.log').open('wb') as log:
        process=subprocess.Popen([str(exe),'--headless','--root',str(root),'--state',str(root/'state'),'--port',str(port),'--password-file',str(password)],stdout=log,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+30;base=f'http://127.0.0.1:{port}'
            while True:
                try:
                    with urlopen(base,timeout=1) as r:assert b'TV Converter' in r.read()
                    break
                except URLError:
                    if time.monotonic()>deadline or process.poll() is not None:
                        error=root/'state/startup-error.log'
                        raise RuntimeError(f'Server did not listen on {base}; exit={process.poll()}\n'+(root/'console.log').read_text()+(error.read_text() if error.exists() else ''))
                    time.sleep(.1)
            req=Request(base+'/api/login',data=json.dumps({'password':'native-server-test-password'}).encode(),headers={'Content-Type':'application/json'})
            with urlopen(req) as r:cookie=r.headers['Set-Cookie'].split(';')[0]
            with urlopen(Request(base+'/api/state',headers={'Cookie':cookie})) as r:assert json.load(r)['jobs']==[]
            with urlopen(base+'/app.js') as r:assert b'/api/jobs' in r.read()
            import sys
            sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
            from tv_converter.core import Tools
            tools=Tools.discover()
            source=root/'sample.mkv'
            subprocess.run([tools.ffmpeg,'-v','error','-f','lavfi','-i','testsrc2=size=64x64:rate=10:duration=2',
                '-f','lavfi','-i','sine=duration=2','-c:v','mpeg4','-c:a','ac3',str(source)],check=True)
            def post(path,data):
                req=Request(base+path,data=json.dumps(data).encode(),headers={'Content-Type':'application/json','Cookie':cookie})
                with urlopen(req,timeout=30) as r:return json.load(r)
            media=post('/api/scan',{'path':str(root)})['files'][0]
            audio=[t['index'] for t in media['tracks'] if t['kind']=='audio']
            media.update(audio=audio,subtitles=[],default_audio=audio[0],default_subtitle=None)
            post('/api/jobs',{'files':[media],'output':str(root/'output')})
            deadline=time.monotonic()+30
            while True:
                with urlopen(Request(base+'/api/state',headers={'Cookie':cookie})) as r:job=json.load(r)['jobs'][0]
                if job['state'] in ('complete','failed'):break
                if time.monotonic()>deadline:raise RuntimeError('Conversion timed out')
                time.sleep(.1)
            assert job['state']=='complete',job
            assert (root/'output/sample.mkv').is_file()
            print('Frozen server authentication, assets, scan, queue and real conversion passed.')
        finally:
            process.terminate();process.wait(timeout=15)
