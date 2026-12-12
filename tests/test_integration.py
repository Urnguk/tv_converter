"""Real media tests. Set TV_CONVERTER_TOOLS to the private tool directory."""
import dataclasses
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from tv_converter.core import *


@unittest.skipUnless(os.environ.get('TV_CONVERTER_TOOLS'), 'Set TV_CONVERTER_TOOLS for real media tests')
class ConversionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.tmp.name)
        cls.tools = Tools.discover()
        d = cls.folder
        (d/'sub.srt').write_text('1\n00:00:01,000 --> 00:00:02,000\nTest\n')
        (d/'chapters.txt').write_text(';FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=6000\ntitle=Opening\n')
        (d/'font.ttf').write_bytes(b'test attachment')
        cls.run_ffmpeg(['-f','lavfi','-i','testsrc2=size=64x64:rate=10:duration=6',
                        '-f','lavfi','-i','sine=duration=6', '-i',str(d/'sub.srt'),
                        '-i',str(d/'chapters.txt'), '-map','0:v','-map','1:a','-map','2:s',
                        '-map_metadata','3','-map_chapters','3', '-c:v','mpeg4','-bf','2',
                        '-c:a','aac','-c:s','srt', '-metadata:s:a','language=eng',
                        '-metadata:s:a','title=Main', '-metadata:s:s','language=eng',
                        '-disposition:s','hearing_impaired', '-attach',str(d/'font.ttf'),
                        '-metadata:s:t','mimetype=application/x-truetype-font',str(d/'source.mkv')])
        cls.run_ffmpeg(['-i',str(d/'source.mkv'), '-map','0:v','-map','0:a',
                        '-c:v','copy','-c:a','libmp3lame',str(d/'source.avi')])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def run_ffmpeg(cls, args):
        subprocess.run([cls.tools.ffmpeg,'-nostdin','-v','error','-n',*args],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_all_audio_formats_with_avi_and_mkv(self):
        for extension in ('avi','mkv'):
            for codec, bitrate in [('ac3',640000),('eac3',768000),('aac',256000),('copy',None)]:
                with self.subTest(container=extension, codec=codec):
                    runner = Runner()
                    m = probe(self.folder/f'source.{extension}',self.tools,runner)
                    audio = m.of_kind('audio')[0]
                    subtitles = tuple(t.index for t in m.of_kind('subtitle'))
                    selection = Selection((audio.index,),subtitles,audio.index,
                                          subtitles[0] if subtitles else None)
                    output = self.folder/f'{extension}-{codec}.mkv'
                    report = convert(Plan(m,selection,output,audio_options=AudioOptions(codec,bitrate)),
                                     self.tools,runner)
                    self.assertTrue(output.is_file())
                    self.assertEqual(report['audio_tracks'],1)
                    self.assertEqual(report['subtitle_tracks'],len(subtitles))
                    if extension == 'mkv':
                        self.assertEqual([(n,size) for n,mime,size in report['attachments']], [('font.ttf',15)])

    def test_copy_preserves_compressed_audio(self):
        # Stream hashes ignore the container and timestamps.
        original = self.folder/'source.avi'
        runner = Runner(); m = probe(original,self.tools,runner)
        audio = m.of_kind('audio')[0]
        output = self.folder/'copy-hash.mkv'
        convert(Plan(m,Selection((audio.index,),(),audio.index,None),output,
                     audio_options=AudioOptions('copy',None)),self.tools,runner)
        def stream_hash(path, spec):
            return runner.run([self.tools.ffmpeg,'-v','error','-i',path,'-map',spec,
                               '-c','copy','-f','hash','-hash','sha256','-']).strip()
        self.assertEqual(stream_hash(original,'0:a:0'),stream_hash(output,'0:a:0'))
        self.assertEqual(stream_hash(original,'0:v:0'),stream_hash(output,'0:v:0'))

    def test_only_second_unlabelled_avi_audio_is_kept(self):
        original = self.folder/'two-audio.avi'
        self.run_ffmpeg(['-f','lavfi','-i','testsrc2=size=64x64:rate=10:duration=2',
                         '-f','lavfi','-i','sine=frequency=440:duration=2',
                         '-f','lavfi','-i','sine=frequency=880:duration=2',
                         '-map','0:v','-map','1:a','-map','2:a',
                         '-c:v','mpeg4','-c:a','ac3',str(original)])
        runner = Runner(); media = probe(original, self.tools, runner)
        first, second = media.of_kind('audio')
        self.assertEqual((first.lang, second.lang), ('und', 'und'))
        output = self.folder/'second-audio.mkv'
        convert(Plan(media, Selection((second.index,), (), second.index, None), output,
                     audio_options=AudioOptions('copy', None)), self.tools, runner)
        self.assertEqual(len(probe(output, self.tools, runner).of_kind('audio')), 1)
        def audio_hash(path, spec):
            return runner.run([self.tools.ffmpeg,'-v','error','-i',path,'-map',spec,
                               '-c','copy','-f','hash','-hash','sha256','-']).strip()
        self.assertEqual(audio_hash(original, '0:a:1'), audio_hash(output, '0:a:0'))
        self.assertNotEqual(audio_hash(original, '0:a:0'), audio_hash(output, '0:a:0'))


if __name__ == '__main__':
    unittest.main()
