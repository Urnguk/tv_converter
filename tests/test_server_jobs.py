import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from tv_converter import server as s
from tv_converter.core import Tools,Media,Track,Cancelled


class ServerQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve();self.media=self.root/'media';self.media.mkdir()
        self.q=s.Queue(self.root/'state',None,Tools('ffmpeg','ffprobe','mkvmerge'),start=False)
        self.items=[]
        for name in ['one','two','three']:
            path=self.media/(name+'.avi');path.write_bytes(b'fake-fixture')
            tracks=(Track(0,'video','mpeg4'),Track(1,'audio','ac3','eng'),Track(2,'audio','ac3','rus'),Track(3,'subtitle','subrip','eng','Full'),Track(4,'subtitle','subrip','eng','SDH'))
            stat=path.stat();m=Media(path,tracks,2,(),{},stat.st_size,stat.st_mtime_ns);self.items.append(m);self.q.media_cache[str(path)]=m
        self.probe=patch.object(s,'probe',side_effect=lambda path,*args:next(m for m in self.items if m.path==path));self.probe.start()
        entries=[{'path':str(m.path),'size':m.size,'modified_ns':str(m.modified_ns),'audio':[1],'subtitles':[],'default_audio':1,'default_subtitle':None} for m in self.items]
        self.ids=self.q.enqueue({'output':str(self.root/'output'),'files':entries})
    def tearDown(self):self.q.close();self.probe.stop();self.temp.cleanup()
    def order(self):return [r[0] for r in self.q.db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY position,created")]
    def test_move_and_run_next_order_survives_restart(self):
        self.q.control('up',[self.ids[2]]);self.assertEqual(self.order(),[self.ids[0],self.ids[2],self.ids[1]])
        self.q.control('next',[self.ids[1]]);self.assertEqual(self.order(),[self.ids[1],self.ids[0],self.ids[2]])
        self.q.close();self.q=s.Queue(self.root/'state',None,self.q.tools,start=False)
        self.assertEqual(self.order(),[self.ids[1],self.ids[0],self.ids[2]])
    def test_edit_changes_only_one_queued_job(self):
        first=self.q.details(self.ids[0]);self.assertIsInstance(first['media']['modified_ns'],str)
        m=self.items[1]
        self.q.edit(self.ids[1],{'files':[{'path':str(m.path),'size':m.size,'modified_ns':str(m.modified_ns),'audio':[2],'subtitles':[4],'default_audio':2,'default_subtitle':4}],'output':str(self.root/'other-output'),'options':{'codec':'aac','bitrate':320000,'channels':'stereo'}})
        changed=self.q.details(self.ids[1]);self.assertEqual(changed['selection']['audio'],[2]);self.assertEqual(changed['audio_options']['codec'],'aac')
        self.assertEqual(self.q.details(self.ids[0]),first)
        self.q.update(self.ids[1],state='running')
        with self.assertRaisesRegex(ValueError,'Only queued'):self.q.edit(self.ids[1],{})
    def test_language_selection_uses_desktop_sdh_preference(self):
        response=self.q.selections({'files':[{'path':str(m.path)} for m in self.items],'audio_languages':['eng'],'subtitle_languages':['eng']})
        self.assertTrue(all(item['audio']==(1,) and item['default_subtitle']==4 for item in response))
    def test_reference_matching_uses_languages_not_position(self):
        response=self.q.selections({'files':[{'path':str(m.path)} for m in self.items],'reference':{'audio':[2],'subtitles':[],'default_audio':2,'default_subtitle':None}})
        self.assertTrue(all(item['audio']==(2,) for item in response))
    def test_switch_cancels_then_restarts_current_job_after_selected(self):
        started=threading.Event();order=[]
        def convert(plan,tools,runner,progress):
            order.append(plan.media.path.stem)
            if len(order)==1:
                started.set()
                if runner.cancel.wait(4):raise Cancelled('Switched')
                raise RuntimeError('Test did not switch')
            return {}
        with patch.object(s,'convert',side_effect=convert):
            self.q.thread.start();self.assertTrue(started.wait(2));self.q.control('switch',[self.ids[1]])
            deadline=time.monotonic()+3
            while time.monotonic()<deadline and any(j['state']!='complete' for j in self.q.jobs()):time.sleep(.01)
            self.assertEqual(order,['one','two','one','three']);self.assertTrue(all(j['state']=='complete' for j in self.q.jobs()))
    def test_run_next_does_not_cancel_current(self):
        self.q.active=self.ids[0];self.q.update(self.ids[0],state='running')
        self.q.control('next',[self.ids[2]])
        self.assertFalse(self.q.cancel.is_set());self.assertEqual(self.order(),[self.ids[2],self.ids[1]])
        self.q.active=None
    def test_invalid_moves_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'Select queued'):self.q.control('next',['missing'])
        with self.assertRaisesRegex(ValueError,'Select one'):self.q.control('switch',self.ids[:2])
    def test_database_close_cannot_race_with_gui_job_reads(self):
        closing=threading.Event();release=threading.Event();read_done=threading.Event();values=[]
        connection=self.q.db
        class Connection:
            def __getattr__(self,name):return getattr(connection,name)
            def close(self):closing.set();release.wait(3);connection.close()
        self.q.db=Connection()
        closer=threading.Thread(target=self.q.close);closer.start();self.assertTrue(closing.wait(2))
        def read():values.append(self.q.jobs());read_done.set()
        reader=threading.Thread(target=read);reader.start()
        try:self.assertFalse(read_done.wait(.05),'GUI read entered a database being closed')
        finally:release.set();closer.join(3);reader.join(3)
        self.assertEqual(values,[[]]);self.assertTrue(self.q.closed)


class QueueMigrationTests(unittest.TestCase):
    def test_original_seven_column_database_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);db=sqlite3.connect(root/'queue.sqlite3')
            db.execute('CREATE TABLE jobs (id TEXT PRIMARY KEY,name TEXT,state TEXT,progress REAL,message TEXT,payload TEXT,created REAL)')
            payload=json.dumps({'output':str(root/'out.mkv'),'media':{'size':12}})
            db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)',('old','old','queued',0,'Waiting',payload,123));db.commit();db.close()
            q=s.Queue(root,None,Tools('ffmpeg','ffprobe','mkvmerge'),start=False)
            try:
                self.assertEqual(q.jobs()[0]['id'],'old');self.assertEqual(q.db.execute('SELECT position FROM jobs').fetchone()[0],123)
            finally:q.close()
