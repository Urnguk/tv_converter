import dataclasses
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from tv_converter.core import *
from test_core import media


class Version13Tests(unittest.TestCase):
    def setUp(self):
        self.tracks = [Track(0, 'video', 'mpeg4'), Track(1, 'audio', 'mp3', 'und', channels=2)]
        self.media = media(self.tracks, '/input/film.avi')
        self.selection = Selection((1,), (), 1, None)
        self.tools = Tools('ffmpeg', 'ffprobe', 'mkvmerge')

    def test_windows_omits_unix_only_charset_arguments(self):
        with patch('tv_converter.core.sys.platform', 'win32'):
            self.assertEqual(mkvmerge_command(self.tools), ['mkvmerge'])
            runner = Mock()
            identify('film.avi', self.tools, runner)
            runner.json.assert_called_once_with(['mkvmerge', '-J', 'film.avi'])

    def test_avi_output_is_mkv(self):
        with tempfile.TemporaryDirectory() as output:
            plans = make_plans([self.media], output, {'und'}, set())
            self.assertEqual(plans[0].output.name, 'film.mkv')

    def test_mixed_container_names_cannot_clobber_each_other(self):
        mkv = dataclasses.replace(self.media, path=Path('/input/film.mkv'))
        with tempfile.TemporaryDirectory() as output:
            plans = make_plans([self.media, mkv], output, {'und'}, set())
            self.assertEqual({p.output.name for p in plans}, {'film.avi.mkv', 'film.mkv.mkv'})

    def test_secondary_filename_collision_is_rejected(self):
        others = [dataclasses.replace(self.media, path=Path('/input/' + n))
                  for n in ('film.mkv', 'film.avi.mkv')]
        with tempfile.TemporaryDirectory() as output:
            with self.assertRaisesRegex(ConversionError, 'same MKV name'):
                make_plans([self.media, *others], output, {'und'}, set())

    def test_formats_and_bitrates(self):
        for codec, bitrate in [('aac', 384000), ('eac3', 768000), ('ac3', 448000)]:
            with self.subTest(codec=codec):
                plan = Plan(self.media, self.selection, Path('/out/film.mkv'),
                            audio_options=AudioOptions(codec, bitrate))
                cmd = ffmpeg_command(plan, self.tools, 'audio.mka')
                self.assertEqual(cmd[cmd.index('-c:a')+1], codec)
                self.assertIn(f'{bitrate//1000}k', cmd)

    def test_copy_does_not_encode_or_downmix(self):
        plan = Plan(self.media, self.selection, Path('/out/film.mkv'),
                    audio_options=AudioOptions('copy', None))
        cmd = ffmpeg_command(plan, self.tools, 'audio.mka')
        self.assertEqual(cmd[cmd.index('-c:a')+1], 'copy')
        self.assertNotIn('-b:a', cmd)
        self.assertNotIn('-ar', cmd)
        self.assertFalse(any(c.startswith('-ac:') for c in cmd))

    def test_copy_cannot_change_channels(self):
        with self.assertRaises(ConversionError):
            AudioOptions('copy', None, 'stereo').validate()

    def test_invalid_codec_or_bitrate_rejected(self):
        for options in [AudioOptions('unknown'), AudioOptions('ac3', 1024000)]:
            with self.assertRaises(ConversionError):
                options.validate()

    def test_downmix_warning_and_command_agree(self):
        m = dataclasses.replace(self.media, tracks=(self.tracks[0],
                               dataclasses.replace(self.tracks[1], channels=8)))
        with tempfile.TemporaryDirectory() as output:
            plan = make_plans([m], output, {'und'}, set(),
                              audio_options=AudioOptions('ac3', 640000))[0]
            self.assertTrue(plan.warnings)
            cmd = ffmpeg_command(plan, self.tools, 'audio.mka')
            self.assertEqual(cmd[cmd.index('-ac:a:0')+1], '6')
            aac = make_plans([m], output, {'und'}, set(),
                             audio_options=AudioOptions('aac', 512000))[0]
            self.assertFalse(aac.warnings)

    def test_stereo_selection(self):
        options = AudioOptions('aac', 256000, 'stereo')
        self.assertEqual(options.output_channels(6), 2)
        self.assertEqual(options.output_channels(1), 2)


if __name__ == '__main__':
    unittest.main()
