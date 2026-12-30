"""Headless, single-user LAN server. Uses the same conversion engine as the desktop app."""
from __future__ import annotations
import argparse
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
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
                   Selection, AudioOptions, SUPPORTED_INPUTS, probe, convert, make_plans,
                   simple_selection, advanced_selection, LANGUAGES, AUDIO_BITRATES, PreservedOutput)


def state_directory():
    import sys
    if os.name == 'nt':return Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData/Local'))/'TVConverter/server'
    if sys.platform == 'darwin':return Path.home()/'Library/Application Support/TVConverter/server'
    return Path(os.environ.get('XDG_STATE_HOME',Path.home()/'.local/state'))/'tv_converter/server'


def installation_directory():
    if not getattr(sys,'frozen',False):return None
    executable=Path(sys.executable).resolve()
    if sys.platform=='darwin':
        for parent in executable.parents:
            if parent.suffix=='.app':
                return parent.parent if parent.parent.name=='TVConverterServer' else parent
    return executable.parent


def filesystem_roots():
    if os.name=='nt':
        import ctypes
        drives=ctypes.windll.kernel32.GetLogicalDrives()
        return [f'{chr(65+i)}:\\' for i in range(26) if drives & (1<<i)]
    return list(dict.fromkeys(str(p) for p in (Path.home(),Path('/Volumes'),Path('/mnt'),Path('/media'),Path('/')) if p.is_dir()))


class Queue:
    def __init__(self, state, roots, tools, *, start=True):
        self.state=Path(state);self.state.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.install=installation_directory()
        self.roots=None if roots is None else [Path(p).expanduser().resolve(strict=True) for p in roots]
        if self.roots is not None and (not self.roots or any(not p.is_dir() for p in self.roots)):raise ValueError('Choose existing media roots.')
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
        self.cancel=threading.Event();self.active=None;self.switch_active=None;self.media_cache={};self.closed=False
        self.db=sqlite3.connect(self.state/'queue.sqlite3',check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, name TEXT, state TEXT, progress REAL, message TEXT, payload TEXT, created REAL)')
        if 'position' not in [r[1] for r in self.db.execute('PRAGMA table_info(jobs)')]:
            self.db.execute('ALTER TABLE jobs ADD COLUMN position REAL NOT NULL DEFAULT 0')
            self.db.execute('UPDATE jobs SET position=created')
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
        if p==self.state.resolve() or p.is_relative_to(self.state.resolve()):raise PermissionError('Choose media outside the server settings folder.')
        if self.roots is not None and not any(p==root or p.is_relative_to(root) for root in self.roots):raise PermissionError('Path is outside the configured media roots.')
        if directory and not p.is_dir():raise ValueError('Folder does not exist.')
        return p

    def browse(self, value=None):
        if not value:return {'roots':[str(p) for p in self.roots] if self.roots is not None else filesystem_roots()}
        p=self.path(value,directory=True)
        directories=[];files=[]
        for c in p.iterdir():
            try:
                checked=self.path(c)
                if checked.is_dir():directories.append({'name':c.name,'path':str(checked)})
                elif checked.is_file():files.append({'name':c.name,'size':checked.stat().st_size})
            except (OSError,PermissionError):pass
        parent=str(p.parent) if p.parent!=p and (self.roots is None or any(p.parent==r or p.parent.is_relative_to(r) for r in self.roots)) else None
        return {'path':str(p),'parent':parent,'directories':sorted(directories,key=lambda c:c['name'].casefold()),'files':sorted(files,key=lambda c:c['name'].casefold())}

    def scan(self, value):
        p=self.path(value,directory=True)
        result=[]
        for f in sorted(p.iterdir()):
            if f.suffix.lower() in SUPPORTED_INPUTS and f.is_file():
                f=self.path(f)
                try:
                    m=probe(f,self.tools,Runner())
                    self.media_cache[str(f)]=m
                    result.append({'path':str(f),'name':f.name,'size':m.size,'modified_ns':str(m.modified_ns),
                        'duration':m.duration,'tracks':[dict(asdict(t),label=t.label) for t in m.tracks if t.kind in ('audio','subtitle')]})
                except ConversionError as exc:result.append({'path':str(f),'name':f.name,'error':str(exc)})
        return result

    def selections(self, payload):
        entries=payload['files']
        if not isinstance(entries,list) or not 0<len(entries)<=500:raise ValueError('Select 1–500 files.')
        result=[];reference=None
        for entry in entries:
            source=self.path(entry['path'])
            m=self.media_cache.get(str(source))
            if m is None:m=probe(source,self.tools,Runner())
            if reference is None:reference=m
            try:
                if 'reference' in payload:
                    s=Selection(**{k:tuple(v) if k in ('audio','subtitles') else v for k,v in payload['reference'].items()})
                    s=advanced_selection(reference,s,m)
                    warnings=[]
                else:
                    s,warnings=simple_selection(m,payload.get('audio_languages',[]),payload.get('subtitle_languages',[]))
                result.append({'path':str(source),**asdict(s),'warnings':warnings})
            except ConversionError as exc:result.append({'path':str(source),'audio':[],'subtitles':[],'default_audio':None,'default_subtitle':None,'error':str(exc)})
        return result

    @staticmethod
    def encoded_plan(plan):
        data=asdict(plan);data['media']['path']=str(plan.media.path);data['output']=str(plan.output)
        return json.dumps(data)

    def enqueue(self, payload):
        output=self.path(payload['output'])
        output.mkdir(parents=True,exist_ok=True)
        options=AudioOptions(**payload.get('options',{}));options.validate()
        entries=payload['files']
        if not isinstance(entries,list) or not 0<len(entries)<=500:raise ValueError('Select 1–500 files.')
        media=[];overrides={}
        for entry in entries:
            source=self.path(entry['path'])
            m=probe(source,self.tools,Runner())
            if (m.size,m.modified_ns)!=(entry['size'],int(entry['modified_ns'])):raise ValueError('A source changed since scanning. Scan again.')
            audio=tuple(entry['audio']);subs=tuple(entry.get('subtitles',[]))
            selection=Selection(audio,subs,entry.get('default_audio',audio[0] if audio else None),entry.get('default_subtitle'))
            media.append(m);overrides[str(m.path)]=selection
        if 'audio_languages' in payload:
            plans=make_plans(media,output,payload['audio_languages'],payload.get('subtitle_languages',[]),audio_options=options)
        else:
            plans=make_plans(media,output,reference_selection=overrides[str(media[0].path)],overrides=overrides,audio_options=options)
        destinations=[str(p.output).casefold() for p in plans]
        if len(set(destinations))!=len(destinations):raise ValueError('Input filenames would produce the same output name.')
        with self.lock:
            if self.closed:raise ValueError('Server is stopped.')
            existing=[json.loads(r[0])['output'].casefold() for r in self.db.execute("SELECT payload FROM jobs WHERE state IN ('queued','running')")]
            if any(p in existing for p in destinations):raise ValueError('An output is already queued.')
            ids=[]
            for plan in plans:
                identifier=secrets.token_hex(12)
                position=self.db.execute('SELECT COALESCE(MAX(position),0)+1 FROM jobs').fetchone()[0]
                self.db.execute('INSERT INTO jobs (id,name,state,progress,message,payload,created,position) VALUES (?,?,?,?,?,?,?,?)',(identifier,plan.media.path.name,'queued',0,'Waiting',self.encoded_plan(plan),time.time(),position))
                ids.append(identifier)
            self.db.commit();self.wake.set()
        return ids

    def jobs(self):
        with self.lock:
            if self.closed:return []
            rows=self.db.execute("SELECT id,name,state,progress,message,created,payload FROM jobs ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,position,created").fetchall()
            return [dict((k,r[k]) for k in ('id','name','state','progress','message','created'))|{'output':json.loads(r['payload'])['output'],'size':json.loads(r['payload'])['media']['size']} for r in rows]

    def update(self, identifier, **values):
        with self.lock:
            if self.closed:raise ValueError('Server is stopped.')
            self.db.execute('UPDATE jobs SET '+','.join(k+'=?' for k in values)+' WHERE id=?',(*values.values(),identifier));self.db.commit()

    def details(self, identifier):
        with self.lock:
            if self.closed:raise ValueError('Server is stopped.')
            row=self.db.execute('SELECT payload FROM jobs WHERE id=?',(identifier,)).fetchone()
            if not row:raise ValueError('Job not found.')
            data=json.loads(row[0]);data['media']['modified_ns']=str(data['media']['modified_ns']);return data

    def edit(self, identifier, payload):
        with self.lock:
            if self.closed:raise ValueError('Server is stopped.')
            row=self.db.execute('SELECT state,payload FROM jobs WHERE id=?',(identifier,)).fetchone()
            if not row or row[0]!='queued':raise ValueError('Only queued jobs can be edited. Pause the queue first.')
            old=json.loads(row[1]);entry=payload['files'][0]
            if len(payload['files'])!=1 or str(self.path(entry['path']))!=old['media']['path']:raise ValueError('Editing keeps the original source file.')
            m=probe(self.path(entry['path']),self.tools,Runner())
            if (m.size,m.modified_ns)!=(entry['size'],int(entry['modified_ns'])):raise ValueError('Source changed; scan and add it again.')
            output=self.path(payload['output']);output.mkdir(parents=True,exist_ok=True)
            selection=Selection(tuple(entry['audio']),tuple(entry.get('subtitles',[])),entry.get('default_audio'),entry.get('default_subtitle'))
            plan=make_plans([m],output,reference_selection=selection,audio_options=AudioOptions(**payload['options']))[0]
            for other in self.db.execute("SELECT payload FROM jobs WHERE id!=? AND state IN ('queued','running')",(identifier,)):
                if json.loads(other[0])['output'].casefold()==str(plan.output).casefold():raise ValueError('Output is already queued.')
            self.update(identifier,payload=self.encoded_plan(plan),message='Settings updated')

    def control(self, action, ids=()):
        with self.lock:
            if self.closed:raise ValueError('Server is stopped.')
            if action in ('pause','resume'):
                self.paused=action=='pause'
                self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('paused','1' if self.paused else '0'))
            elif action=='cancel':
                for identifier in ids:
                    if identifier==self.active:self.switch_active=None;self.cancel.set()
                    self.db.execute("UPDATE jobs SET state='cancelled',message='Cancelled' WHERE id=? AND state='queued'",(identifier,))
            elif action=='clear':
                self.db.execute("DELETE FROM jobs WHERE state NOT IN ('queued','running')")
            elif action=='retry':
                rows=[self.db.execute('SELECT state,payload FROM jobs WHERE id=?',(identifier,)).fetchone() for identifier in ids]
                if not rows or any(not row or row[0] not in ('failed','cancelled','interrupted') for row in rows):raise ValueError('Select failed, cancelled or interrupted jobs to retry.')
                for row in rows:
                    if self.path(json.loads(row[1])['output']).exists():raise ValueError('Output already exists. Inspect it before retrying; existing files are never overwritten.')
                for identifier in ids:self.db.execute("UPDATE jobs SET state='queued',progress=0,message='Waiting to retry' WHERE id=?",(identifier,))
            elif action in ('up','down','next','switch'):
                queued=[r[0] for r in self.db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY position,created")]
                chosen=set(ids)
                if not chosen or not chosen.issubset(queued):raise ValueError('Select queued jobs.')
                if action in ('next','switch'):
                    if len(chosen)!=1:raise ValueError('Select one queued job.')
                    queued=[ids[0]]+[i for i in queued if i!=ids[0]]
                    if action=='switch':
                        if self.active:
                            self.switch_active=self.active;queued.insert(1,self.active);self.cancel.set()
                        self.paused=False;self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('paused','0'))
                else:
                    order=range(1,len(queued)) if action=='up' else range(len(queued)-2,-1,-1)
                    for n in order:
                        other=n-1 if action=='up' else n+1
                        if queued[n] in chosen and queued[other] not in chosen:queued[n],queued[other]=queued[other],queued[n]
                for position,identifier in enumerate(queued):self.db.execute('UPDATE jobs SET position=? WHERE id=?',(position,identifier))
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
                row=None if self.paused else self.db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY position,created LIMIT 1").fetchone()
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
                switched=isinstance(exc,Cancelled) and identifier==self.switch_active
                if switched and not isinstance(exc,PreservedOutput):
                    self.update(identifier,state='queued',progress=0,message='Switched jobs; this conversion will restart when its turn returns.')
                else:self.update(identifier,state='interrupted' if switched else ('cancelled' if isinstance(exc,Cancelled) else 'failed'),message=message)
            finally:
                with self.lock:self.active=None;self.switch_active=None

    def close(self):
        self.stopping.set();self.cancel.set();self.wake.set()
        if self.thread.is_alive():self.thread.join(30)
        if self.thread.is_alive():raise RuntimeError('Conversion worker has not stopped yet.')
        with self.lock:
            if not self.closed:
                self.db.close();self.instance_file.close();self.closed=True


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
            if path=='/api/options':return self.send(200,{'languages':LANGUAGES,'bitrates':AUDIO_BITRATES})
            if path=='/api/job':return self.send(200,self.server.queue.details(query.get('id',[''])[0]))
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
            if q.stopping.is_set():return self.send(503,{'error':'Server is stopping.'})
            if path=='/api/logout':
                from http.cookies import SimpleCookie
                token=SimpleCookie(self.headers.get('Cookie',''))['tv_session'].value
                with self.server.sessions_lock:self.server.sessions.pop(token,None)
                self.send_response(200);self.send_header('Set-Cookie','tv_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0');self.send_header('Content-Length','2');self.end_headers();self.wfile.write(b'{}');return
            if path=='/api/scan':return self.send(200,{'files':q.scan(data['path'])})
            if path=='/api/mkdir':
                name=data['name']
                if not isinstance(name,str) or not name.strip() or name in ('.','..') or any(c in name for c in '/\\\0'):raise ValueError('Enter a folder name without path separators.')
                folder=q.path(q.path(data['path'],directory=True)/name);folder.mkdir();return self.send(200,{'path':str(folder)})
            if path=='/api/selection':return self.send(200,{'files':q.selections(data)})
            if path in ('/api/jobs','/api/job') and self.server.updating:raise ValueError('Server is updating.')
            if path=='/api/jobs':return self.send(200,{'ids':q.enqueue(data)})
            if path=='/api/job':q.edit(data['id'],data);return self.send(200,{})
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
    def server_bind(self):
        # HTTPServer's unused reverse-DNS lookup can stall macOS startup.
        # Host validation uses the explicit IP/name allowlist instead.
        TCPServer.server_bind(self)
        self.server_name,self.server_port=self.server_address[:2]
    def __init__(self,address,queue,password,hosts=()):
        super().__init__(address,Handler)
        self.queue=queue;self.password=password;self.sessions={};self.attempts={};self.sessions_lock=threading.Lock()
        self.update_lock=threading.Lock();self.updating=False;self.pending_install=None;self.update_error=None
        self.hosts={'localhost'} | {h.casefold() for h in hosts}


def main(argv=None):
    p=argparse.ArgumentParser(description='TV Converter server — control conversions in your browser')
    p.add_argument('--version',action='version',version=__version__)
    p.add_argument('--host',default='127.0.0.1');p.add_argument('--port',type=int,default=8686)
    p.add_argument('--root',action='append',help='Optional allowed media folders; otherwise browse accessible folders')
    p.add_argument('--state',type=Path,default=state_directory());p.add_argument('--password-file',type=Path)
    p.add_argument('--allow-host',action='append',default=[],help='Additional LAN hostname for browser access')
    p.add_argument('--updated-from',help=argparse.SUPPRESS)
    p.add_argument('--update-failed',help=argparse.SUPPRESS)
    a=p.parse_args(argv)
    from .server_runtime import Runtime,confirm_startup
    runtime=Runtime(a.state,host=a.host,port=a.port,roots=a.root,password_file=a.password_file,hosts=a.allow_host)
    runtime.start()
    try:
        if sys.stdout:
            print(f'TV Converter {__version__}: http://{a.host}:{runtime.http.server_port}',flush=True)
            print(f'Password file: {runtime.password_file}',flush=True)
        confirm_startup(runtime,a.updated_from,a.update_failed)
        try:
            while not runtime.done.wait(.2):pass
        except KeyboardInterrupt:pass
    finally:runtime.stop()
    if runtime.http.pending_install:
        from .self_update import spawn_helper
        spawn_helper(runtime.http.pending_install)
    return 0

if __name__=='__main__':raise SystemExit(main())
