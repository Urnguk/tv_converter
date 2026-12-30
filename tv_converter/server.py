"""Headless, single-user LAN server. Uses the same conversion engine as the desktop app."""
from __future__ import annotations
import argparse
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import secrets
import sys
import sqlite3
import threading
import time
from urllib.parse import urlsplit, parse_qs
from . import __version__
from .core import (Tools, Runner, ConversionError, Cancelled, Media, Track, Plan,
                   Selection, AudioOptions, SUPPORTED_INPUTS, probe, convert, make_plans)


def state_directory():
    import sys
    if os.name == 'nt':return Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData/Local'))/'TVConverter/server'
    if sys.platform == 'darwin':return Path.home()/'Library/Application Support/TVConverter/server'
    return Path(os.environ.get('XDG_STATE_HOME',Path.home()/'.local/state'))/'tv_converter/server'


class Queue:
    def __init__(self, state, roots, tools, *, start=True):
        self.state=Path(state);self.state.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.install=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else None
        self.roots=[Path(p).expanduser().resolve(strict=True) for p in roots]
        if not self.roots or any(not p.is_dir() for p in self.roots):raise ValueError('Choose existing media roots.')
        self.instance_file=(self.state/'server.lock').open('a+b')
        try:
            if os.name == 'nt':
                import msvcrt
                self.instance_file.seek(0);self.instance_file.write(b'0');self.instance_file.flush();self.instance_file.seek(0)
                msvcrt.locking(self.instance_file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.instance_file.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.instance_file.close()
            raise ValueError('Another server is already using this state folder.')
        self.tools=tools;self.lock=threading.RLock();self.wake=threading.Event();self.stopping=threading.Event()
        self.cancel=threading.Event();self.active=None
        self.db=sqlite3.connect(self.state/'queue.sqlite3',check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, name TEXT, state TEXT, progress REAL, message TEXT, payload TEXT, created REAL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)')
        self.db.execute("UPDATE jobs SET state='interrupted',message='Server stopped before this job finished; re-add it to retry.' WHERE state='running'")
        self.db.commit()
        self.paused=self.db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()
        self.paused=bool(self.paused and self.paused[0]=='1')
        self.thread=threading.Thread(target=self.run,daemon=True)
        if start:self.thread.start()

    def path(self, value, *, directory=False):
        p=Path(value).expanduser().resolve()
        if self.install is not None and (p==self.install or p.is_relative_to(self.install)):
            raise PermissionError('Keep media files outside the application folder so updates cannot remove them.')
        if not any(p==root or p.is_relative_to(root) for root in self.roots):raise PermissionError('Path is outside the configured media roots.')
        if directory and not p.is_dir():raise ValueError('Folder does not exist.')
        return p

    def browse(self, value=None):
        if not value:return {'roots':[str(p) for p in self.roots]}
        p=self.path(value,directory=True)
        directories=[]
        for c in p.iterdir():
            try:
                checked=self.path(c)
                if checked.is_dir():directories.append({'name':c.name,'path':str(checked)})
            except (OSError,PermissionError):pass
        parent=str(p.parent) if any(p.parent==r or p.parent.is_relative_to(r) for r in self.roots) else None
        return {'path':str(p),'parent':parent,'directories':sorted(directories,key=lambda c:c['name'].casefold())}

    def scan(self, value):
        p=self.path(value,directory=True)
        result=[]
        for f in sorted(p.iterdir()):
            if f.suffix.lower() in SUPPORTED_INPUTS and f.is_file():
                f=self.path(f)
                try:
                    m=probe(f,self.tools,Runner())
                    result.append({'path':str(f),'name':f.name,'size':m.size,'modified_ns':str(m.modified_ns),
                        'duration':m.duration,'tracks':[dict(asdict(t),label=t.label) for t in m.tracks if t.kind in ('audio','subtitle')]})
                except ConversionError as exc:result.append({'path':str(f),'name':f.name,'error':str(exc)})
        return result

    def enqueue(self, payload):
        output=self.path(payload['output'])
        output.mkdir(parents=True,exist_ok=True)
        options=AudioOptions(**payload.get('options',{}));options.validate()
        entries=payload['files']
        if not isinstance(entries,list) or not 0<len(entries)<=500:raise ValueError('Select 1–500 files.')
        plans=[]
        for entry in entries:
            source=self.path(entry['path'])
            m=probe(source,self.tools,Runner())
            if (m.size,m.modified_ns)!=(entry['size'],int(entry['modified_ns'])):raise ValueError('A source changed since scanning. Scan again.')
            audio=tuple(entry['audio']);subs=tuple(entry.get('subtitles',[]))
            selection=Selection(audio,subs,entry.get('default_audio',audio[0] if audio else None),entry.get('default_subtitle'))
            plan=make_plans([m],output,reference_selection=selection,audio_options=options)[0]
            plans.append(plan)
        destinations=[str(p.output).casefold() for p in plans]
        if len(set(destinations))!=len(destinations):raise ValueError('Input filenames would produce the same output name.')
        with self.lock:
            existing=[json.loads(r[0])['output'].casefold() for r in self.db.execute("SELECT payload FROM jobs WHERE state IN ('queued','running')")]
            if any(p in existing for p in destinations):raise ValueError('An output is already queued.')
            ids=[]
            for plan in plans:
                identifier=secrets.token_hex(12);data=asdict(plan);data['media']['path']=str(plan.media.path);data['output']=str(plan.output)
                self.db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)',(identifier,plan.media.path.name,'queued',0,'Waiting',json.dumps(data),time.time()))
                ids.append(identifier)
            self.db.commit();self.wake.set()
        return ids

    def jobs(self):
        with self.lock:
            rows=self.db.execute('SELECT id,name,state,progress,message,created,payload FROM jobs ORDER BY created').fetchall()
            return [dict((k,r[k]) for k in ('id','name','state','progress','message','created'))|{'output':json.loads(r['payload'])['output'],'size':json.loads(r['payload'])['media']['size']} for r in rows]

    def update(self, identifier, **values):
        with self.lock:
            self.db.execute('UPDATE jobs SET '+','.join(k+'=?' for k in values)+' WHERE id=?',(*values.values(),identifier));self.db.commit()

    def control(self, action, ids=()):
        with self.lock:
            if action in ('pause','resume'):
                self.paused=action=='pause'
                self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('paused','1' if self.paused else '0'))
            elif action=='cancel':
                for identifier in ids:
                    if identifier==self.active:self.cancel.set()
                    self.db.execute("UPDATE jobs SET state='cancelled',message='Cancelled' WHERE id=? AND state='queued'",(identifier,))
            elif action=='clear':
                self.db.execute("DELETE FROM jobs WHERE state NOT IN ('queued','running')")
            else:raise ValueError('Unknown queue action.')
            self.db.commit();self.wake.set()

    def log(self, identifier):
        if not isinstance(identifier,str) or len(identifier)!=24 or any(c not in '0123456789abcdef' for c in identifier):raise ValueError('Invalid job ID.')
        p=self.state/(identifier+'.log')
        if not p.exists():return ''
        with p.open('rb') as f:
            f.seek(0,2);f.seek(max(0,f.tell()-65536));return f.read().decode('utf-8',errors='replace')

    def run(self):
        while not self.stopping.is_set():
            with self.lock:
                row=None if self.paused else self.db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
                if row:
                    self.active=row['id'];self.cancel.clear();self.update(self.active,state='running',message='Starting')
            if not row:
                self.wake.wait(.5);self.wake.clear();continue
            identifier=row['id']
            try:
                data=json.loads(row['payload']);m=data['media'];m['path']=self.path(m['path']);m['tracks']=tuple(Track(**t) for t in m['tracks'])
                plan=Plan(Media(**m),Selection(**data['selection']),self.path(data['output']),tuple(data['warnings']),AudioOptions(**data['audio_options']))
                with (self.state/(identifier+'.log')).open('a',encoding='utf-8') as log:
                    def append(line):log.write(line+'\n');log.flush()
                    report=convert(plan,self.tools,Runner(self.cancel,append),lambda f,t:self.update(identifier,progress=f,message=t))
                    append(json.dumps(report))
                self.update(identifier,state='complete',progress=1,message='Complete')
            except Exception as exc:
                message=str(exc)
                with (self.state/(identifier+'.log')).open('a',encoding='utf-8') as log:log.write(message+'\n')
                self.update(identifier,state='cancelled' if isinstance(exc,Cancelled) else 'failed',message=message)
            finally:
                with self.lock:self.active=None

    def close(self):
        self.stopping.set();self.cancel.set();self.wake.set()
        if self.thread.is_alive():self.thread.join(30)
        if self.thread.is_alive():raise RuntimeError('Conversion worker has not stopped yet.')
        self.db.close();self.instance_file.close()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup();self.connection.settimeout(30)
    def log_message(self,*args):pass
    def send(self,status,data,kind='application/json'):
        raw=json.dumps(data).encode() if kind=='application/json' else data
        self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(raw)))
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers();self.wfile.write(raw)
    def host_valid(self):
        host=urlsplit('//'+self.headers.get('Host','')).hostname
        if host in self.server.hosts:return True
        try:return ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
        except (ValueError,TypeError):return False
    def authenticated(self):
        from http.cookies import SimpleCookie
        try:
            cookies=SimpleCookie(self.headers.get('Cookie',''))
            value=cookies['tv_session'].value
        except (KeyError,ValueError):return False
        with self.server.sessions_lock:return self.server.sessions.get(value,0)>time.time()
    def body(self):
        n=int(self.headers.get('Content-Length','0'))
        if not 0<n<=2_000_000:raise ValueError('Invalid request size.')
        value=json.loads(self.rfile.read(n))
        if not isinstance(value,dict):raise ValueError('Expected a JSON object.')
        return value
    def do_GET(self):
        if not self.host_valid():return self.send(403,{'error':'Host not allowed.'})
        path=urlsplit(self.path).path
        if path in ('/','/app.js','/style.css'):
            name={'/':'index.html','/app.js':'app.js','/style.css':'style.css'}[path]
            return self.send(200,(Path(__file__).parent/'web'/name).read_bytes(),{'/':'text/html; charset=utf-8','/app.js':'text/javascript; charset=utf-8','/style.css':'text/css'}[path])
        if not self.authenticated():return self.send(401,{'error':'Sign in first.'})
        try:
            if path=='/api/state':return self.send(200,{'version':__version__,'paused':self.server.queue.paused,'jobs':self.server.queue.jobs(),'updating':self.server.updating,'update_error':self.server.update_error})
            query=parse_qs(urlsplit(self.path).query)
            if path=='/api/browse':return self.send(200,self.server.queue.browse(query.get('path',[None])[0]))
            if path=='/api/log':return self.send(200,{'text':self.server.queue.log(query.get('id',[''])[0])})
            self.send(404,{'error':'Not found.'})
        except (ValueError,OSError) as exc:self.send(400,{'error':str(exc)})
    def do_POST(self):
        if not self.host_valid():return self.send(403,{'error':'Host not allowed.'})
        origin=self.headers.get('Origin')
        if origin and origin not in ('http://'+self.headers.get('Host',''),'https://'+self.headers.get('Host','')):
            return self.send(403,{'error':'Cross-origin request rejected.'})
        if self.headers.get_content_type()!='application/json':return self.send(415,{'error':'Use application/json.'})
        try:
            data=self.body();path=urlsplit(self.path).path
            if path=='/api/login':
                address=self.client_address[0]
                with self.server.sessions_lock:
                    attempts=[t for t in self.server.attempts.get(address,[]) if t>time.time()-60]
                    if len(attempts)>=10:return self.send(429,{'error':'Too many attempts. Wait a minute.'})
                    attempts.append(time.time());self.server.attempts[address]=attempts
                    password=data.get('password','')
                    if not isinstance(password,str) or not secrets.compare_digest(password.encode(),self.server.password.encode()):
                        return self.send(401,{'error':'Incorrect password.'})
                    self.server.sessions={k:v for k,v in self.server.sessions.items() if v>time.time()}
                    token=secrets.token_urlsafe(32);self.server.sessions[token]=time.time()+43200
                self.send_response(200);self.send_header('Set-Cookie','tv_session='+token+'; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200')
                self.send_header('Cache-Control','no-store');self.send_header('Content-Length','2');self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(b'{}');return
            if not self.authenticated():return self.send(401,{'error':'Sign in first.'})
            q=self.server.queue
            if path=='/api/logout':
                from http.cookies import SimpleCookie
                token=SimpleCookie(self.headers.get('Cookie',''))['tv_session'].value
                with self.server.sessions_lock:self.server.sessions.pop(token,None)
                self.send_response(200);self.send_header('Set-Cookie','tv_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0');self.send_header('Content-Length','2');self.end_headers();self.wfile.write(b'{}');return
            if path=='/api/scan':return self.send(200,{'files':q.scan(data['path'])})
            if path=='/api/jobs' and self.server.updating:raise ValueError('Server is updating.')
            if path=='/api/jobs':return self.send(200,{'ids':q.enqueue(data)})
            if path=='/api/update-check':
                from .updates import check_for_update
                update=check_for_update(__version__,profile='server')
                return self.send(200,{'update':asdict(update) if update else None,'installable':bool(getattr(sys,'frozen',False))})
            if path=='/api/update-install':
                with self.server.update_lock:
                    if self.server.updating:raise ValueError('An update is already in progress.')
                    if not q.paused or q.active:raise ValueError('Pause the queue and wait for the current conversion first.')
                    if not getattr(sys,'frozen',False):raise ValueError('Source installations update with Git.')
                    self.server.updating=True
                    try:
                        from .updates import check_for_update
                        from .self_update import prepare_update
                        update=check_for_update(__version__,profile='server')
                        if not update or not update.asset_name:raise ValueError('No newer server package is available for this platform.')
                        self.server.pending_install=prepare_update(update,threading.Event())
                    except Exception:
                        self.server.updating=False
                        raise
                self.send(200,{'message':'Installing and restarting. Reconnect shortly.'})
                threading.Thread(target=self.server.shutdown,daemon=True).start()
                return
            if path=='/api/control':
                if self.server.updating:raise ValueError('Server is updating.')
                q.control(data['action'],data.get('ids',[]));return self.send(200,{})
            self.send(404,{'error':'Not found.'})
        except (ValueError,KeyError,TypeError,OSError,ConversionError) as exc:self.send(400,{'error':str(exc)})


class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,address,queue,password,hosts=()):
        super().__init__(address,Handler)
        self.queue=queue;self.password=password;self.sessions={};self.attempts={};self.sessions_lock=threading.Lock()
        self.update_lock=threading.Lock();self.updating=False;self.pending_install=None;self.update_error=None
        self.hosts={'localhost'} | {h.casefold() for h in hosts}


def main(argv=None):
    p=argparse.ArgumentParser(description='TV Converter server — control conversions in your browser')
    p.add_argument('--version',action='version',version=__version__)
    p.add_argument('--host',default='127.0.0.1');p.add_argument('--port',type=int,default=8686)
    p.add_argument('--root',action='append',required=True,help='Allowed media folder; repeat for multiple drives')
    p.add_argument('--state',type=Path,default=state_directory());p.add_argument('--password-file',type=Path)
    p.add_argument('--allow-host',action='append',default=[],help='Additional LAN hostname for browser access')
    p.add_argument('--updated-from',help=argparse.SUPPRESS)
    p.add_argument('--update-failed',help=argparse.SUPPRESS)
    a=p.parse_args(argv)
    a.state=a.state.expanduser().resolve()
    if a.password_file:a.password_file=a.password_file.expanduser().resolve()
    if getattr(sys,'frozen',False):
        install=Path(sys.executable).resolve().parent
        for location in [a.state, *([a.password_file] if a.password_file else [])]:
            location=location.expanduser().resolve()
            if location==install or location.is_relative_to(install):
                raise SystemExit('Keep server state/password files outside the application folder to preserve them during updates.')
    a.state.mkdir(mode=0o700,parents=True,exist_ok=True)
    password_file=a.password_file or a.state/'password.txt'
    if not password_file.exists():
        password_file.parent.mkdir(parents=True,exist_ok=True)
        with password_file.open('x',encoding='utf-8') as f:f.write(secrets.token_urlsafe(24)+'\n')
        password_file.chmod(0o600)
    password=password_file.read_text().strip()
    if len(password)<12:raise SystemExit('Use a password of at least 12 characters.')
    q=Queue(a.state,a.root,Tools.discover())
    try:
        server=Server((a.host,a.port),q,password,a.allow_host)
        print(f'TV Converter {__version__}: http://{a.host}:{server.server_port}',flush=True)
        print(f'Password file: {password_file}. Use only on a trusted LAN or behind an HTTPS reverse proxy.',flush=True)
        if a.updated_from:
            from .self_update import report_ready, cleanup_update
            report_ready(a.updated_from)
            timer=threading.Timer(10,cleanup_update,args=(a.updated_from,));timer.daemon=True;timer.start()
        if a.update_failed:
            report=json.loads(Path(a.update_failed).read_text())
            server.update_error='Previous update failed: '+str(report.get('error'))+'\nLog: '+str(report.get('report'))
            print(server.update_error,flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:server.server_close()
    finally:q.close()
    if server.pending_install:
        from .self_update import spawn_helper
        spawn_helper(server.pending_install)
    return 0

if __name__=='__main__':raise SystemExit(main())
