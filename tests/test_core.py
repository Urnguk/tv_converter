import dataclasses
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from tv_converter.core import *


def media(tracks, path='/episodes/ep.mkv'):
    return Media(Path(path),tuple(tracks),60,(),{},100,0)

class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.main=Track(1,'audio','aac','eng','Main',6,'5.1',('original',))
        self.comment=Track(2,'audio','aac','eng','Commentary',2,'stereo',('comment',))
        self.sub=Track(3,'subtitle','subrip','eng','Full')
        self.source=media([self.main,self.comment,self.sub])
        self.selection=Selection((1,),(3,),1,3)

    def test_reordered_indices_and_changed_codec(self):
        target=media([dataclasses.replace(self.comment,index=1),dataclasses.replace(self.sub,index=2),
                      dataclasses.replace(self.main,index=9,codec='eac3')],'/episodes/ep2.mkv')
        self.assertEqual(advanced_selection(self.source,self.selection,target),Selection((9,),(2,),9,2))

    def test_unchecked_reference_episode_still_guides_advanced_matching(self):
        target=media([dataclasses.replace(self.main,index=9),dataclasses.replace(self.sub,index=7)],
                     '/episodes/ep2.mkv')
        with tempfile.TemporaryDirectory() as tmp:
            plan=make_plans([target],tmp,reference_selection=self.selection,
                            reference_media=self.source)[0]
        self.assertEqual(plan.selection,Selection((9,),(7,),9,7))

    def test_ambiguous_duplicate_never_uses_order(self):
        target=media([self.main,dataclasses.replace(self.main,index=9),self.sub],'/episodes/ep2.mkv')
        with self.assertRaisesRegex(ConversionError,'ambiguous'):
            advanced_selection(self.source,self.selection,target)

    def test_missing_audio_blocked(self):
        with self.assertRaisesRegex(ConversionError,'audio language missing'):
            simple_selection(media([dataclasses.replace(self.main,lang='jpn')]),{'eng'},set())

    def test_missing_subtitle_warns_in_simple(self):
        selection,warnings=simple_selection(media([self.main]),{'eng'},{'eng'})
        self.assertEqual(selection.audio,(1,)); self.assertTrue(warnings)

    def test_default_unselected_rejected(self):
        with self.assertRaisesRegex(ConversionError,'must be selected'):
            validate_selection(self.source,Selection((1,),(),2,None))

    def test_english_sdh_subtitle_default_without_source_flag(self):
        forced = dataclasses.replace(self.sub, index=8, title='Forced')
        sdh = dataclasses.replace(self.sub, index=9, title='SDH', flags=('hearing_impaired',))
        selection, _ = simple_selection(media([self.main, forced, sdh, self.sub]), {'eng'}, {'eng'})
        self.assertEqual(selection.default_subtitle, sdh.index)

    def test_existing_sdh_default_preserved(self):
        preferred = dataclasses.replace(self.sub, index=9, title='SDH', flags=('default','hearing_impaired'))
        selection, _ = simple_selection(media([self.main, self.sub, preferred]), {'eng'}, {'eng'})
        self.assertEqual(selection.default_subtitle, preferred.index)

    def test_sdh_preferred_over_source_regular_default(self):
        regular = dataclasses.replace(self.sub, flags=('default',))
        sdh = dataclasses.replace(self.sub, index=9, title='SDH')
        selection, _ = simple_selection(media([self.main, regular, sdh]), {'eng'}, {'eng'})
        self.assertEqual(selection.default_subtitle, sdh.index)

    def test_regular_subtitle_preferred_over_forced_without_sdh(self):
        forced = dataclasses.replace(self.sub, index=8, title='Forced', flags=('default','forced'))
        selection, _ = simple_selection(media([self.main, forced, self.sub]), {'eng'}, {'eng'})
        self.assertEqual(selection.default_subtitle, self.sub.index)

    def test_advanced_can_clear_automatic_default(self):
        selection = Selection((1,), (3,), 1, None)
        self.assertIsNone(advanced_selection(self.source, selection, self.source).default_subtitle)

    def test_only_sdh_can_be_default(self):
        sdh = dataclasses.replace(self.sub, flags=('hearing_impaired',))
        selection, _ = simple_selection(media([self.main, sdh]), {'eng'}, {'eng'})
        self.assertEqual(selection.default_subtitle, sdh.index)

    def test_no_subtitles_means_no_default(self):
        selection, _ = simple_selection(self.source, {'eng'}, set())
        self.assertIsNone(selection.default_subtitle)

    def test_non_english_subtitle_default_when_english_not_selected(self):
        japanese = dataclasses.replace(self.sub, index=9, lang='jpn')
        selection, _ = simple_selection(media([self.main,self.sub,japanese]), {'eng'}, {'jpn'})
        self.assertEqual(selection.default_subtitle, japanese.index)

    def test_anime_japanese_audio_russian_sdh_default(self):
        japanese = dataclasses.replace(self.main, index=6, lang='jpn')
        russian = dataclasses.replace(self.sub, index=7, lang='rus')
        russian_sdh = dataclasses.replace(russian, index=8, title='SDH', flags=('hearing_impaired',))
        english_sdh = dataclasses.replace(self.sub, index=9, title='SDH', flags=('default','hearing_impaired'))
        source = media([self.main, japanese, russian, russian_sdh, english_sdh])
        selection, warnings = simple_selection(source, {'jpn'}, {'rus'})
        self.assertEqual(selection, Selection((6,), (7,8), 6, 8))
        self.assertFalse(warnings)

    def test_cover_not_video(self):
        cover=Track.from_probe({'index':7,'codec_type':'video','codec_name':'png',
                                'disposition':{'attached_pic':1}})
        self.assertEqual(cover.kind,'cover')

    def test_audio_video_interleave_gap_detected(self):
        packets=[{'stream_index':i,'pts_time':str(t)} for i,t in
                 [(0,0),(1,0),(0,20),(1,1),(0,21),(1,20),(1,21)]]
        self.assertGreater(audio_video_separation(packets,0,[1]),5)

    def test_interleaved_audio_with_shorter_duration_allowed(self):
        packets=[{'stream_index':i,'pts_time':str(t)} for i,t in
                 [(0,0),(1,0),(0,1),(1,1),(0,2),(1,2),(0,20)]]
        self.assertLessEqual(audio_video_separation(packets,0,[1]),1)

    def test_dts_only_avi_video_packets_are_not_a_storage_gap(self):
        packets = []
        for n in range(13):
            video = {'stream_index':0, 'dts_time':str(n)}
            if n in (0, 12):
                video['pts_time'] = str(n)
            packets.extend((video, {'stream_index':1, 'pts_time':str(n)}))
        self.assertLessEqual(audio_video_separation(packets, 0, [1]), 1)

    def test_bad_interleave_is_still_rejected_with_dts_only_video(self):
        packets = [{'stream_index':i, 'dts_time':str(t)} for i,t in
                   [(0,0),(1,0),(0,20),(1,1),(0,21),(1,20),(1,21)]]
        self.assertGreater(audio_video_separation(packets, 0, [1]), 5)

    def test_packet_bounds_fall_back_to_dts_for_missing_pts(self):
        packets = [{'stream_index':0, 'dts_time':'0', 'duration_time':'1'},
                   {'stream_index':0, 'pts_time':'N/A', 'dts_time':'12', 'duration_time':'1'}]
        self.assertEqual(packet_bounds(packets, {0}), {0:(0,13)})

    def test_long_unselected_track_does_not_affect_duration(self):
        source = {0: (0, 2881.546), 7: (0, 3076.512), 9: (0, 2881.504)}
        verify_track_durations(source, {0: (0, 2881.546), 1: (0, 2881.536)}, [(0,0),(9,1)])

    def test_truncated_selected_audio_rejected_even_with_complete_video(self):
        with self.assertRaisesRegex(ConversionError, 'selected track 9'):
            verify_track_durations({0:(0,3600),9:(0,3600)},
                                   {0:(0,3600),1:(0,3500)}, [(0,0),(9,1)])

    def test_mux_timestamp_shift_and_short_audio_allowed(self):
        verify_track_durations({0:(10,3610),9:(12,3500)},
                               {0:(0,3600),1:(2,3490.032)}, [(0,0),(9,1)])

    def test_missing_audio_packets_rejected(self):
        with self.assertRaisesRegex(ConversionError, 'timestamps are missing'):
            verify_track_durations({0:(0,60),9:(0,60)}, {0:(0,60)}, [(0,0),(9,1)])

    def test_packet_bounds_ignore_unselected_and_include_last_packet_duration(self):
        packets = [{'stream_index':i,'pts_time':str(t),'duration_time':str(d)}
                   for i,t,d in [(0,1,.04),(7,3000,1),(0,0,.04),(0,2,.04)]]
        self.assertEqual(packet_bounds(packets, {0}), {0:(0,2.04)})

    def test_existing_output_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp,'ep.mkv').write_bytes(b'keep')
            with self.assertRaisesRegex(ConversionError,'already exists'):
                make_plans([self.source],tmp,{'eng'},set())
            self.assertEqual(Path(tmp,'ep.mkv').read_bytes(),b'keep')

    def test_command_dispositions_and_cover_exclusion(self):
        m=media([Track(0,'video','h264'),self.main,self.sub,Track(4,'cover','png')])
        cmd=ffmpeg_command(Plan(m,self.selection,Path('/out/ep.mkv')),Tools('ffmpeg','ffprobe','mkvmerge'),'temp.mkv')
        self.assertNotIn('0:4',cmd)
        self.assertIn('default+original',cmd)
        self.assertNotIn('-cues_to_front',cmd)
        self.assertIn('640k',cmd)
        self.assertIn('language=eng',cmd)
        self.assertIn('title=Main',cmd)

    def test_audio_intermediate_excludes_video_subtitles_and_chapters(self):
        m=media([Track(0,'video','hevc'),self.main,self.sub])
        cmd=ffmpeg_command(Plan(m,self.selection,Path('/out/ep.mkv')),
                           Tools('ffmpeg','ffprobe','mkvmerge'),'audio.mka')
        self.assertEqual([cmd[i+1] for i,x in enumerate(cmd) if x=='-map'], ['0:1'])
        self.assertEqual(cmd[cmd.index('-map_chapters')+1], '-1')

    def test_remux_maps_track_ids_and_preserves_requested_defaults(self):
        m=media([Track(0,'video','hevc'),self.main,self.sub,Track(4,'cover','png')])
        source={'tracks':[{'id':7,'type':'video'}, {'id':20,'type':'audio'},
                          {'id':31,'type':'subtitles'}]}
        audio={'tracks':[{'id':8,'type':'audio'}]}
        plan=Plan(m,self.selection,Path('/out/ep.mkv'))
        cmd=remux_command(plan,Tools('ffmpeg','ffprobe','mkvmerge'),'audio.mka','ready.mkv',source,audio)
        self.assertEqual(cmd[cmd.index('--track-order')+1], '0:7,1:8,0:31')
        self.assertIn('31:none',cmd)
        self.assertIn('31:1',cmd)
        self.assertIn('8:1',cmd)
        self.assertEqual(cmd.count(str(m.path)),1)
        self.assertEqual(cmd.count('audio.mka'),1)
        cleared=dataclasses.replace(plan,selection=Selection((1,),(3,),None,None))
        cmd=remux_command(cleared,Tools('f','p','m'),'audio.mka','ready.mkv',source,audio)
        self.assertIn('31:0',cmd);self.assertIn('8:0',cmd)

    def test_remux_without_subtitles_excludes_source_subtitles(self):
        m=media([Track(0,'video','hevc'),self.main,self.sub])
        plan=Plan(m,Selection((1,),(),1,None),Path('/out/ep.mkv'))
        source={'tracks':[{'id':0,'type':'video'},{'id':1,'type':'audio'},
                          {'id':2,'type':'subtitles'}]}
        cmd=remux_command(plan,Tools('f','p','m'),'audio.mka','ready.mkv',source,
                          {'tracks':[{'id':0,'type':'audio'}]})
        self.assertIn('--no-subtitles',cmd[:cmd.index(str(m.path))])
        self.assertNotIn('--cues',cmd)

    def test_cancel_silent_child_promptly(self):
        cancel=threading.Event();timer=threading.Timer(.2,cancel.set);timer.start();start=time.monotonic()
        try:
            with self.assertRaises(Cancelled):
                Runner(cancel).run([sys.executable,'-c','import time; time.sleep(30)'])
        finally:timer.cancel()
        self.assertLess(time.monotonic()-start,4)

    @unittest.skipUnless(sys.platform == 'darwin', 'Finder locale regression is macOS-specific')
    def test_finder_locale_is_utf8_only_for_child_process(self):
        with patch.dict(os.environ, {'LANG':'C', 'LC_ALL':'C', 'LC_CTYPE':'C'}):
            result=Runner().json([sys.executable,'-c',
                'import os,json; print(json.dumps(dict(locale=os.environ["LC_ALL"])))'])
            self.assertEqual(result['locale'],'en_US.UTF-8')
            self.assertEqual(os.environ['LC_ALL'],'C')

if __name__=='__main__':unittest.main()
