import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from tv_converter import server as s
from tv_converter.core import Tools

class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve()
        self.media=self.root/'media';self.media.mkdir()
        self.q=s.Queue(self.root/'state',[self.media],Tools('ffmpeg','ffprobe','mkvmerge'),start=False)
        self.http=s.Server(('127.0.0.1',0),self.q,'correct-password')
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.cookie=''
    def tearDown(self):
        self.http.shutdown();self.http.server_close();self.thread.join();self.q.close();self.temp.cleanup()
    def request(self,path,data=None,origin=None,host=None):
        c=http.client.HTTPConnection('127.0.0.1',self.http.server_port)
        headers={'Cookie':self.cookie}
        if data is not None:headers['Content-Type']='application/json'
        if origin:headers['Origin']=origin
        if host:headers['Host']=host
        c.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),headers)
        r=c.getresponse();body=r.read();cookie=r.getheader('Set-Cookie')
        if cookie:self.cookie=cookie.split(';')[0]
        status=r.status;c.close();return status,body
    def login(self):self.assertEqual(self.request('/api/login',{'password':'correct-password'})[0],200)
    def test_listening_does_not_depend_on_reverse_dns(self):
        with patch('socket.getfqdn',side_effect=AssertionError('Reverse lookup must not block startup')):
            server=s.Server(('127.0.0.1',0),self.q,'correct-password')
            try:self.assertGreater(server.server_port,0);self.assertEqual(server.server_name,'127.0.0.1')
            finally:server.server_close()
    def test_auth_csrf_and_paths(self):
        self.assertEqual(self.request('/api/state')[0],401)
        self.assertEqual(self.request('/api/login',{'password':'wrong'})[0],401)
        self.login()
        self.assertEqual(self.request('/api/state')[0],200)
        self.assertEqual(self.request('/api/control',{'action':'pause'},origin='https://evil.example')[0],403)
        self.assertEqual(self.request('/api/state',host='attacker.example')[0],403)
        with self.assertRaises(PermissionError):self.q.path(self.root)
        self.assertEqual(self.request('/api/browse?path=/etc')[0],400)
        self.assertEqual(self.request('/api/log?id=../../etc/passwd')[0],400)
    def test_static_assets_and_logout(self):
        for path in ['/','/style.css','/app.js']:self.assertEqual(self.request(path)[0],200)
        self.login();self.assertEqual(self.request('/api/logout',{})[0],200)
        self.assertEqual(self.request('/api/state')[0],401)
    def test_queue_state_survives_restart(self):
        self.q.control('pause')
        self.q.db.execute("INSERT INTO jobs (id,name,state,progress,message,payload,created) VALUES ('abc','source','running',.5,'old','{}',1)");self.q.db.commit()
        self.q.close()
        self.q=s.Queue(self.root/'state',[self.media],Tools('ffmpeg','ffprobe','mkvmerge'),start=False)
        self.http.queue=self.q
        self.assertTrue(self.q.paused)
        self.assertEqual(self.q.db.execute('SELECT state FROM jobs').fetchone()[0],'interrupted')
    def test_symlink_cannot_escape_roots(self):
        link=self.media/'outside'
        try:link.symlink_to(self.root,target_is_directory=True)
        except OSError:self.skipTest('Symlinks unavailable')
        with self.assertRaises(PermissionError):self.q.path(link)
        self.assertEqual(self.q.browse(str(self.media))['directories'],[])

    @unittest.skipUnless(__import__('os').environ.get('TV_CONVERTER_TOOLS'),'Media tools needed')
    def test_real_http_scan_queue_and_conversion(self):
        import subprocess
        tools=Tools.discover()
        source=self.media/'sample.mkv'
        subprocess.run([tools.ffmpeg,'-v','error','-f','lavfi','-i','testsrc2=size=64x64:rate=10:duration=2',
                        '-f','lavfi','-i','sine=duration=2','-c:v','mpeg4','-c:a','ac3',str(source)],check=True)
        self.q.close();self.q=s.Queue(self.root/'state',[self.media],tools);self.http.queue=self.q
        self.login()
        code,body=self.request('/api/scan',{'path':str(self.media)})
        self.assertEqual(code,200)
        media=json.loads(body)['files'][0]
        self.assertIsInstance(media['modified_ns'],str)
        audio=[t['index'] for t in media['tracks'] if t['kind']=='audio']
        media.update(audio=audio,subtitles=[],default_audio=audio[0],default_subtitle=None)
        code,body=self.request('/api/jobs',{'files':[media],'output':str(self.media/'output'),
            'options':{'codec':'ac3','bitrate':640000,'channels':'auto'}})
        self.assertEqual(code,200,body)
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            job=self.q.jobs()[0]
            if job['state'] in ('complete','failed'):break
            time.sleep(.02)
        self.assertEqual(job['state'],'complete',job)
        self.assertTrue((self.media/'output/sample.mkv').is_file())
        self.assertIn('COMMAND',self.q.log(job['id']))

    def test_second_server_cannot_share_queue(self):
        with self.assertRaisesRegex(ValueError,'Another server'):
            s.Queue(self.root/'state',[self.media],Tools('ffmpeg','ffprobe','mkvmerge'),start=False)

    def test_update_check_uses_server_packages(self):
        from tv_converter.updates import Update
        self.login()
        with patch('tv_converter.updates.check_for_update',return_value=Update('1.4','https://github.com/release','server.zip',12,'a'*64)) as check:
            status,body=self.request('/api/update-check',{})
        self.assertEqual(status,200,body)
        check.assert_called_once_with(s.__version__,profile='server')
        self.assertEqual(json.loads(body)['update']['asset_name'],'server.zip')
        self.assertFalse(json.loads(body)['installable'])
        self.assertEqual(self.request('/api/update-install',{})[0],400)

    def test_media_in_installation_folder_is_rejected(self):
        self.q.install=self.media/'application'
        self.q.install.mkdir()
        with self.assertRaisesRegex(PermissionError,'outside the application'):
            self.q.path(self.q.install/'film.mkv')
        self.assertEqual(self.q.browse(str(self.media))['directories'],[])
