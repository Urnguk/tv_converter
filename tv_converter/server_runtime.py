"""Saved server preferences and lifecycle shared by GUI and headless launches."""
from dataclasses import dataclass, asdict, field
import json
from pathlib import Path
import secrets
import tempfile
import threading
from .core import Tools
from .server import Queue, Server, installation_directory


def private_write(path, text):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as out:
        temporary=Path(out.name)
        try:
            out.write(text);out.flush();temporary.chmod(0o600)
        except BaseException:
            temporary.unlink(missing_ok=True);raise
    try:temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)


@dataclass
class Settings:
    port:int=8686
    lan:bool=True
    start_on_launch:bool=True
    start_on_login:bool=False
    hosts:list[str]=field(default_factory=list)

    def validate(self):
        if type(self.port)!=int or not 1<=self.port<=65535:raise ValueError('Port must be between 1 and 65535.')
        for value in (self.lan,self.start_on_launch,self.start_on_login):
            if type(value)!=bool:raise ValueError('Invalid server setting.')
        if not isinstance(self.hosts,list) or any(not isinstance(h,str) or not h or any(c in h for c in '/: \\') for h in self.hosts):raise ValueError('Enter host names separated by commas.')

    @classmethod
    def load(cls,state):
        path=Path(state)/'app.json'
        if not path.exists():return cls()
        value=cls(**json.loads(path.read_text(encoding='utf-8')));value.validate();return value

    def save(self,state):
        self.validate();private_write(Path(state)/'app.json',json.dumps(asdict(self),indent=2)+'\n')


def password_for(state):
    path=Path(state)/'password.txt'
    if not path.exists():private_write(path,secrets.token_urlsafe(24)+'\n')
    return path.read_text(encoding='utf-8').strip()


class Runtime:
    def __init__(self,state,*,host='127.0.0.1',port=8686,roots=None,password=None,password_file=None,hosts=(),tools=None):
        self.state=Path(state).expanduser().resolve()
        install=installation_directory()
        password_file=Path(password_file).expanduser().resolve() if password_file else self.state/'password.txt'
        if install and any(p==install or p.is_relative_to(install) for p in (self.state,password_file)):
            raise ValueError('Keep server settings outside the application folder.')
        self.state.mkdir(parents=True,exist_ok=True,mode=0o700)
        if password is None:
            password=password_file.read_text().strip() if password_file.exists() else secrets.token_urlsafe(24)
        if len(password)<12:raise ValueError('Use a password of at least 12 characters.')
        self.queue=Queue(self.state,roots,tools or Tools.discover(),start=False)
        try:
            self.http=Server((host,port),self.queue,password,hosts)
            private_write(password_file,password+'\n')
        except BaseException:
            self.queue.close();raise
        self.password_file=password_file;self.error=None;self.done=threading.Event();self.started=False
        self.thread=threading.Thread(target=self._serve,daemon=True)

    @property
    def url(self):return f'http://127.0.0.1:{self.http.server_port}'

    def start(self):
        self.started=True;self.queue.thread.start();self.thread.start()

    def _serve(self):
        try:self.http.serve_forever(poll_interval=.1)
        except Exception as exc:self.error=str(exc)
        finally:
            self.http.server_close()
            try:self.queue.close()
            except Exception as exc:self.error=str(exc)
            self.done.set()

    def request_stop(self):
        self.queue.stopping.set();self.queue.cancel.set();self.queue.wake.set()
        if self.started:threading.Thread(target=self.http.shutdown,daemon=True).start()
        else:self.http.server_close();self.queue.close();self.done.set()

    def stop(self):
        self.request_stop()
        if self.started:self.thread.join(35)
        if not self.done.is_set():raise RuntimeError('The server is still stopping.')


def confirm_startup(runtime,updated_from=None,update_failed=None):
    if updated_from:
        from .self_update import report_ready, cleanup_update
        report_ready(updated_from)
        timer=threading.Timer(10,cleanup_update,args=(updated_from,));timer.daemon=True;timer.start()
    if update_failed:
        report=json.loads(Path(update_failed).read_text())
        runtime.http.update_error='Previous update failed: '+str(report.get('error'))+'\nLog: '+str(report.get('report'))
