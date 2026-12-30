"""Platform-independent conversion, selection and process control."""
from __future__ import annotations
import collections
from contextlib import contextmanager
import dataclasses
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable

class ConversionError(Exception):
    pass

class Cancelled(ConversionError):
    pass

ALIASES = {'en':'eng', 'ja':'jpn', 'jp':'jpn', 'ru':'rus', 'fr':'fra', 'fre':'fra',
           'de':'deu', 'ger':'deu', 'es':'spa', 'it':'ita', 'zh':'zho', 'chi':'zho',
           'ko':'kor', 'pt':'por', 'uk':'ukr', 'he':'heb', 'nl':'nld', 'dut':'nld'}
LANGUAGES = {'eng':'English', 'jpn':'Japanese', 'rus':'Russian', 'fra':'French',
             'deu':'German', 'spa':'Spanish', 'ita':'Italian', 'zho':'Chinese',
             'kor':'Korean', 'por':'Portuguese', 'ukr':'Ukrainian', 'heb':'Hebrew',
             'nld':'Dutch', 'und':'Unspecified'}

def language(value):
    value = (value or 'und').strip().lower()
    return ALIASES.get(value, value)

def normalized(value):
    return ' '.join((value or '').casefold().split())

@dataclasses.dataclass(frozen=True)
class Track:
    index: int
    kind: str
    codec: str
    lang: str = 'und'
    title: str = ''
    channels: int = 0
    layout: str = ''
    flags: tuple[str, ...] = ()
    tags: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_probe(cls, stream):
        tags = stream.get('tags', {})
        flags = tuple(k for k, v in stream.get('disposition', {}).items() if v)
        kind = stream['codec_type']
        if 'attached_pic' in flags:
            kind = 'cover'
        return cls(stream['index'], kind, stream.get('codec_name', ''),
                   language(tags.get('language')), tags.get('title', ''),
                   stream.get('channels', 0), stream.get('channel_layout', ''),
                   flags, tuple(tags.items()))

    @property
    def identity(self):
        # Never use positional order to disambiguate two semantically identical tracks.
        roles = tuple(sorted(set(self.flags) & {'forced', 'hearing_impaired', 'visual_impaired',
                                                'comment', 'dub', 'original', 'descriptions'}))
        return self.kind, self.lang, normalized(self.title), roles

    @property
    def label(self):
        parts = [LANGUAGES.get(self.lang, self.lang), self.codec.upper()]
        if self.channels:
            parts.append(self.layout or f'{self.channels} channels')
        if self.title:
            parts.append(self.title)
        for flag, title in [('forced','Forced'), ('hearing_impaired','SDH'), ('comment','Commentary')]:
            if flag in self.flags and title.casefold() not in self.title.casefold():
                parts.append(title)
        return ' · '.join(parts)

@dataclasses.dataclass(frozen=True)
class Media:
    path: Path
    tracks: tuple[Track, ...]
    duration: float
    chapters: tuple[dict, ...]
    raw: dict
    size: int
    modified_ns: int

    def of_kind(self, kind):
        return [t for t in self.tracks if t.kind == kind]

@dataclasses.dataclass(frozen=True)
class Selection:
    audio: tuple[int, ...]
    subtitles: tuple[int, ...]
    default_audio: int | None
    default_subtitle: int | None

@dataclasses.dataclass(frozen=True)
class AudioOptions:
    codec: str = 'ac3'
    bitrate: int | None = 640000
    channels: str = 'auto'

    def validate(self):
        if self.codec not in ('ac3', 'eac3', 'aac', 'copy'):
            raise ConversionError('Choose AC-3, E-AC-3, AAC or Copy original audio.')
        if self.channels not in ('auto', 'stereo', '5.1'):
            raise ConversionError('Invalid audio channel setting.')
        if self.codec == 'copy':
            if self.channels != 'auto':
                raise ConversionError('Copy original audio cannot change channels.')
            return
        choices = AUDIO_BITRATES[self.codec]
        if self.bitrate not in choices:
            raise ConversionError('Choose a supported bitrate for this audio format.')

    def output_channels(self, source_channels):
        if self.codec == 'copy':
            return source_channels
        if self.channels == 'stereo':
            return 2
        if self.channels == '5.1':
            return min(source_channels, 6)
        return min(source_channels, 8 if self.codec == 'aac' else 6)


AUDIO_BITRATES = {
    'ac3': (128000, 192000, 256000, 384000, 448000, 640000),
    'eac3': (192000, 256000, 384000, 448000, 640000, 768000, 1024000),
    'aac': (128000, 192000, 256000, 320000, 384000, 512000, 640000),
}
SUPPORTED_INPUTS = {'.mkv', '.avi'}


@dataclasses.dataclass(frozen=True)
class Plan:
    media: Media
    selection: Selection
    output: Path
    warnings: tuple[str, ...] = ()
    audio_options: AudioOptions = dataclasses.field(default_factory=AudioOptions)

class Tools:
    def __init__(self, ffmpeg, ffprobe, mkvmerge):
        self.ffmpeg, self.ffprobe, self.mkvmerge = map(str, (ffmpeg, ffprobe, mkvmerge))

    @classmethod
    def discover(cls):
        frozen = getattr(sys, 'frozen', False)
        base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
        root = base / 'vendor'
        if not frozen and os.environ.get('TV_CONVERTER_TOOLS'):
            root = Path(os.environ['TV_CONVERTER_TOOLS'])
        suffix = '.exe' if os.name == 'nt' else ''
        result = []
        for name in ('ffmpeg', 'ffprobe', 'mkvmerge'):
            found = next((p for p in [root / (name + suffix), root / name / (name + suffix)]
                          if p.is_file()), None)
            if not found and not frozen:
                found = shutil.which(name)
            if not found:
                raise ConversionError(f'Missing {name}. The app needs its private media tools. '
                                      'Please use a complete TV Converter build.')
            result.append(found)
        return cls(*result)

class Runner:
    """No shell interpolation; cancellation works even when a child emits no output."""
    def __init__(self, cancel=None, log: Callable[[str], None] | None = None):
        self.cancel = cancel or threading.Event()
        self.log = log or (lambda _: None)

    def check(self):
        if self.cancel.is_set():
            raise Cancelled('Cancelled. Incomplete output removed.')

    def run(self, args, on_line=None, accepted=(0,)):
        self.check()
        self.log('COMMAND ' + json.dumps([str(a) for a in args], ensure_ascii=False))
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        env = os.environ.copy()
        if sys.platform == 'darwin':
            # Finder does not inherit Terminal's UTF-8 locale. Native tools need
            # it for filesystem paths as well as text; do not change the user's UI locale.
            env['LANG'] = 'en_US.UTF-8'
            env['LC_ALL'] = 'en_US.UTF-8'
        # Frozen Qt modifies loader paths; let independently bundled tools use their own libraries.
        env.pop('QT_PLUGIN_PATH', None)
        proc = subprocess.Popen([str(a) for a in args], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding='utf-8', errors='replace', bufsize=1,
                                creationflags=flags, env=env)
        messages = queue.Queue()
        def reader():
            try:
                for line in proc.stdout:
                    messages.put(line)
            finally:
                messages.put(None)
        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        lines = []
        try:
            ended = False
            while not ended:
                self.check()
                try:
                    line = messages.get(timeout=.1)
                except queue.Empty:
                    continue
                if line is None:
                    ended = True
                else:
                    lines.append(line)
                    if on_line:
                        on_line(line.strip())
            code = proc.wait()
            self.check()
            text = ''.join(lines)
            if code not in accepted:
                self.log(text)
                raise ConversionError(f'{Path(args[0]).name} failed ({code}):\n{text[-4000:]}')
            return text
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            thread.join(timeout=2)
            proc.stdout.close()

    def json(self, args):
        try:
            return json.loads(self.run(args))
        except json.JSONDecodeError as exc:
            raise ConversionError(f'Invalid response from {Path(args[0]).name}: {exc}') from exc


def probe(path, tools, runner):
    path = Path(path).resolve()
    before = path.stat()
    raw = runner.json([tools.ffprobe, '-v', 'error', '-show_streams', '-show_format',
                       '-show_chapters', '-of', 'json', path])
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ConversionError(f'{path.name} changed while scanning. Wait for its download to finish.')
    tracks = tuple(Track.from_probe(s) for s in raw.get('streams', []))
    duration = float(raw.get('format', {}).get('duration', 0))
    if not any(t.kind == 'video' for t in tracks) or duration <= 0:
        raise ConversionError(f'{path.name}: no normal video or usable duration found.')
    return Media(path, tracks, duration, tuple(raw.get('chapters', [])), raw,
                 after.st_size, after.st_mtime_ns)


def default_output(folder):
    folder = Path(folder).resolve()
    return folder.with_name(folder.name + '_converted')


def match_track(reference, target):
    matches = [t for t in target.tracks if t.identity == reference.identity]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        precise = [t for t in matches if (t.codec, t.channels, t.layout) ==
                   (reference.codec, reference.channels, reference.layout)]
        if len(precise) == 1:
            return precise[0]
    reason = 'ambiguous' if matches else 'missing'
    raise ConversionError(f'{target.path.name}: {reason} match for {reference.label}. '
                          'Choose tracks for this episode in Advanced mode.')


def validate_selection(media, selection):
    if not selection.audio:
        raise ConversionError(f'{media.path.name}: select at least one audio track.')
    for kind, ids, default in [('audio', selection.audio, selection.default_audio),
                               ('subtitle', selection.subtitles, selection.default_subtitle)]:
        if len(set(ids)) != len(ids):
            raise ConversionError('Duplicate track selection.')
        available = {t.index for t in media.of_kind(kind)}
        if not set(ids) <= available:
            raise ConversionError(f'{media.path.name}: invalid {kind} selection.')
        if default is not None and default not in ids:
            raise ConversionError(f'{media.path.name}: default {kind} must be selected.')


def simple_selection(media, audio_languages, subtitle_languages):
    audio = [t for t in media.of_kind('audio') if t.lang in audio_languages]
    subs = [t for t in media.of_kind('subtitle') if t.lang in subtitle_languages]
    missing = set(audio_languages) - {t.lang for t in audio}
    if missing:
        raise ConversionError(f'{media.path.name}: selected audio language missing: '
                              + ', '.join(sorted(missing)) + '. Adjust languages or use Advanced mode.')
    if not audio:
        raise ConversionError(f'{media.path.name}: select an available audio language.')
    preferred = next((t for t in audio if 'default' in t.flags), audio[0])
    def subtitle_preference(track):
        title = normalized(track.title)
        forced = 'forced' in track.flags or bool(re.search(r'\b(forced|signs)\b', title))
        sdh = 'hearing_impaired' in track.flags or bool(
            re.search(r'\b(sdh|cc|hearing impaired|closed captions)\b', title))
        # Simple mode is ready-to-watch: prefer English SDH, then full subtitles.
        # An old source default only breaks ties; Advanced mode is fully explicit.
        return track.lang != 'eng', forced, not sdh, 'default' not in track.flags
    sub_default = min(subs, key=subtitle_preference) if subs else None
    warnings = [f'{media.path.name}: no {LANGUAGES.get(l,l)} subtitles.'
                for l in sorted(set(subtitle_languages) - {t.lang for t in subs})]
    return Selection(tuple(t.index for t in audio), tuple(t.index for t in subs),
                     preferred.index, sub_default.index if sub_default else None), warnings


def advanced_selection(reference, selection, target):
    validate_selection(reference, selection)
    if target.path == reference.path:
        return selection
    refs = {t.index:t for t in reference.tracks}
    mappings = {i:match_track(refs[i], target).index for i in (*selection.audio, *selection.subtitles)}
    if len(set(mappings.values())) != len(mappings):
        raise ConversionError(f'{target.path.name}: multiple chosen tracks matched the same track.')
    return Selection(tuple(mappings[i] for i in selection.audio),
                     tuple(mappings[i] for i in selection.subtitles),
                     mappings.get(selection.default_audio), mappings.get(selection.default_subtitle))


def make_plans(media, output, audio_languages=(), subtitle_languages=(), reference_selection=None,
               overrides=None, reference_media=None, audio_options=None):
    if not media:
        raise ConversionError('Scan an input folder first.')
    output = Path(output).expanduser().resolve()
    audio_options = audio_options or AudioOptions()
    audio_options.validate()
    names = collections.Counter(m.path.with_suffix('.mkv').name.casefold() for m in media)
    plans, errors = [], []
    if output == media[0].path.parent:
        raise ConversionError('Choose an output folder separate from the originals.')
    for item in media:
        try:
            warnings = []
            if reference_selection is None:
                selection, warnings = simple_selection(item, audio_languages, subtitle_languages)
            elif overrides and str(item.path) in overrides:
                selection = overrides[str(item.path)]
            else:
                selection = advanced_selection(reference_media or media[0], reference_selection, item)
            validate_selection(item, selection)
            for track in item.of_kind('audio'):
                target_channels = audio_options.output_channels(track.channels)
                if track.index in selection.audio and target_channels < track.channels:
                    warnings.append(f'{item.path.name}: {track.label} will be downmixed to '
                                    f'{target_channels} channels.')
            name = item.path.with_suffix('.mkv').name
            if names[name.casefold()] > 1:
                name = item.path.name + '.mkv'
            destination = output / name
            if destination.exists():
                raise ConversionError(f'{destination.name} already exists in the output folder. '
                                      'Choose another folder; existing files are never overwritten.')
            plans.append(Plan(item, selection, destination, tuple(warnings), audio_options))
        except ConversionError as exc:
            errors.append(str(exc))
    if errors:
        raise ConversionError('\n\n'.join(errors))
    destinations = [p.output.name.casefold() for p in plans]
    if len(set(destinations)) != len(destinations):
        raise ConversionError('Some input filenames produce the same MKV name. '
                              'Rename those inputs or convert them separately.')
    return plans


STALE_TAGS = ('BPS','BPS-eng','DURATION','DURATION-eng','NUMBER_OF_FRAMES','NUMBER_OF_FRAMES-eng',
              'NUMBER_OF_BYTES','NUMBER_OF_BYTES-eng','_STATISTICS_WRITING_APP',
              '_STATISTICS_WRITING_DATE_UTC','_STATISTICS_TAGS','ENCODER')

STALE_TAG_NAMES = frozenset(tag.upper() for tag in STALE_TAGS)


def ffmpeg_command(plan, tools, intermediate):
    m, s = plan.media, plan.selection
    options = plan.audio_options
    options.validate()
    tracks = {t.index:t for t in m.tracks}
    order = list(s.audio)
    cmd = [tools.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'warning', '-n', '-i', str(m.path)]
    for i in order:
        cmd += ['-map', f'0:{i}']
    cmd += ['-map_metadata','-1','-map_chapters','-1','-c:a',options.codec]
    if options.codec != 'copy':
        cmd += ['-b:a', f'{options.bitrate // 1000}k', '-ar', '48000']
    for n, index in enumerate(order):
        track = tracks[index]
        # Disabling automatic global metadata also disables implicit stream tags
        # in FFmpeg; restore retained audio metadata explicitly.
        for key, value in track.tags:
            if key.upper() not in STALE_TAG_NAMES:
                cmd += [f'-metadata:s:{n}', f'{key}={value}']
        cmd += [f'-metadata:s:{n}', f'language={track.lang}',
                f'-metadata:s:{n}', f'title={track.title}']
        for tag in STALE_TAGS:
            cmd += [f'-metadata:s:{n}', f'{tag}=']
        if track.kind in ('audio','subtitle'):
            flags = set(track.flags) - {'default'}
            default = s.default_audio if track.kind == 'audio' else s.default_subtitle
            if index == default:
                flags.add('default')
            cmd += [f'-disposition:{n}', '+'.join(sorted(flags)) or '0']
    for n, index in enumerate(s.audio):
        channels = options.output_channels(tracks[index].channels)
        if options.codec != 'copy' and channels and channels != tracks[index].channels:
            cmd += [f'-ac:a:{n}', str(channels)]
    cmd += ['-progress','pipe:1','-nostats', str(intermediate)]
    return cmd


def mkvmerge_command(tools):
    # Windows argv is already Unicode; the charset options are Unix-only.
    if sys.platform == 'win32':
        return [tools.mkvmerge]
    return [tools.mkvmerge, '--command-line-charset', 'UTF-8', '--output-charset', 'UTF-8']


def remux_command(plan, tools, audio_file, final, source_info, audio_info):
    # FFprobe stream indices and MKVToolNix track IDs are different namespaces.
    # Both readers enumerate normal container streams in order;
    # FFprobe's attachment/cover pseudo-streams are excluded from this mapping.
    kinds = {'video': 'video', 'audio': 'audio', 'subtitles': 'subtitle'}
    source_tracks = [t for t in source_info['tracks'] if t['type'] in kinds]
    probe_tracks = [t for t in plan.media.tracks if t.kind in kinds.values()]
    if ([kinds[t['type']] for t in source_tracks] != [t.kind for t in probe_tracks]):
        raise ConversionError('Could not safely match original container tracks.')
    track_ids = {p.index: t['id'] for p, t in zip(probe_tracks, source_tracks)}
    audio_ids = [t['id'] for t in audio_info['tracks'] if t['type'] == 'audio']
    if len(audio_ids) != len(plan.selection.audio):
        raise ConversionError('Converted audio selection differs from requested tracks.')
    video_ids = [track_ids[t.index] for t in plan.media.of_kind('video')]
    subtitle_ids = [track_ids[i] for i in plan.selection.subtitles]
    order = ([f'0:{i}' for i in video_ids] + [f'1:{i}' for i in audio_ids]
             + [f'0:{i}' for i in subtitle_ids])
    cmd = mkvmerge_command(tools) + ['--gui-mode', '-o', str(final),
           '--track-order', ','.join(order), '--no-audio']
    if subtitle_ids:
        cmd += ['--subtitle-tracks', ','.join(map(str, subtitle_ids))]
        for original, tid in zip(plan.selection.subtitles, subtitle_ids):
            cmd += ['--cues', f'{tid}:none', '--default-track-flag',
                    f'{tid}:{int(original == plan.selection.default_subtitle)}']
    else:
        cmd += ['--no-subtitles']
    # The original supplies video, subtitles, chapters, tags and attachments.
    # Only audio passes through FFmpeg, avoiding its large mixed-track MKV.
    cmd += [str(plan.media.path), '--no-video', '--no-subtitles', '--no-attachments',
            '--no-chapters', '--no-global-tags']
    for original, tid in zip(plan.selection.audio, audio_ids):
        cmd += ['--default-track-flag', f'{tid}:{int(original == plan.selection.default_audio)}']
    cmd += [str(audio_file)]
    return cmd


def ebml_elements(f, start, end):
    pos = start
    while pos < end:
        f.seek(pos)
        first = f.read(1)
        if not first or not first[0]:
            raise ConversionError('Invalid Matroska element.')
        n = 9 - first[0].bit_length()
        if n > 4:
            raise ConversionError('Invalid Matroska element ID.')
        eid = int.from_bytes(first + f.read(n-1),'big')
        first = f.read(1)
        if not first or not first[0]:
            raise ConversionError('Invalid Matroska element length.')
        n = 9 - first[0].bit_length()
        size = int.from_bytes(first + f.read(n-1),'big') & ((1 << (7*n))-1)
        begin = f.tell()
        stop = end if size == (1 << (7*n))-1 else begin + size
        if stop > end or stop <= pos:
            raise ConversionError('Truncated Matroska file.')
        yield eid, begin, stop
        pos = stop


def cue_counts(path, runner):
    counts = collections.Counter()
    with open(path,'rb') as f:
        for eid, a, b in ebml_elements(f, 0, os.fstat(f.fileno()).st_size):
            if eid != 0x18538067:
                continue
            for eid,c,d in ebml_elements(f,a,b):
                runner.check()
                if eid != 0x1C53BB6B:
                    continue
                for eid,e,g in ebml_elements(f,c,d):
                    if eid != 0xBB:
                        continue
                    for eid,h,i in ebml_elements(f,e,g):
                        if eid != 0xB7:
                            continue
                        for eid,j,k in ebml_elements(f,h,i):
                            if eid == 0xF7:
                                f.seek(j)
                                counts[int.from_bytes(f.read(k-j),'big')] += 1
    return dict(counts)


def identify(path, tools, runner):
    # Finder may launch without a UTF-8 locale. MKVToolNix otherwise truncates
    # JSON at the first unrepresentable track name while still returning zero.
    return runner.json(mkvmerge_command(tools) + ['-J', path])


def audio_video_separation(packets, video_index, audio_indices):
    """Measure physical packet-order skew while each pair of tracks is active."""
    relevant = []
    indices = {video_index, *audio_indices}
    for packet in packets:
        if packet['stream_index'] not in indices:
            continue
        # File interleaving follows decode order. MPEG-4 from AVI can have
        # perfectly valid DTS-only packets, including long runs without PTS.
        stamp = packet.get('dts_time')
        if stamp in (None, 'N/A'):
            stamp = packet.get('pts_time')
        if stamp not in (None, 'N/A'):
            relevant.append((packet['stream_index'], float(stamp)))
    ends = {}
    for index, pts in relevant:
        ends[index] = max(ends.get(index, pts), pts)
    latest, worst = {}, 0.0
    for index, pts in relevant:
        latest[index] = pts
        if video_index not in latest:
            continue
        for audio in audio_indices:
            if audio in latest and max(latest[audio], latest[video_index]) <= min(ends[audio], ends[video_index]):
                worst = max(worst, abs(latest[audio] - latest[video_index]))
    return worst


def packet_bounds(packets, indices):
    """Actual timestamp extents, independent of container duration/statistics tags."""
    bounds = {}
    for packet in packets:
        index = packet.get('stream_index')
        if index not in indices:
            continue
        stamp = packet.get('pts_time')
        if stamp in (None, 'N/A'):
            stamp = packet.get('dts_time')
        if stamp in (None, 'N/A'):
            continue
        start = float(stamp)
        duration = packet.get('duration_time')
        end = start + (float(duration) if duration not in (None, 'N/A') else 0)
        previous = bounds.get(index, (start, end))
        bounds[index] = min(previous[0], start), max(previous[1], end)
    return bounds


def source_packet_bounds(path, indices, tools, runner):
    bounds = {}
    def line_received(line):
        fields = dict(part.split('=', 1) for part in line.split('|') if '=' in part)
        if 'stream_index' not in fields:
            return
        fields['stream_index'] = int(fields['stream_index'])
        if fields.get('pts_time') in (None, 'N/A'):
            fields['pts_time'] = fields.get('dts_time', 'N/A')
        for index, (start, end) in packet_bounds([fields], indices).items():
            previous = bounds.get(index, (start, end))
            bounds[index] = min(previous[0], start), max(previous[1], end)
    runner.run([tools.ffprobe, '-v', 'error', '-show_packets', '-show_entries',
                'packet=stream_index,pts_time,dts_time,duration_time', '-of', 'compact=p=0', path],
               line_received)
    return bounds


def verify_track_durations(source_bounds, output_bounds, pairs):
    # Muxers may shift every timestamp together; preserve each retained track's
    # beginning/end relative to the first video, including intentional short audio.
    first_source, first_output = pairs[0]
    if first_source not in source_bounds or first_output not in output_bounds:
        raise ConversionError('Could not verify video duration: packet timestamps are missing.')
    shift = output_bounds[first_output][0] - source_bounds[first_source][0]
    for original, actual in pairs:
        if original not in source_bounds or actual not in output_bounds:
            raise ConversionError(f'Could not verify selected track {original}: packet timestamps are missing.')
        start, end = source_bounds[original]
        out_start, out_end = output_bounds[actual]
        tolerance = max(2, (end - start) * .001)
        if max(abs(out_start - shift - start), abs(out_end - shift - end)) > tolerance:
            raise ConversionError(f'Output duration differs for selected track {original} '
                                  f'(source {end-start:.1f}s, output {out_end-out_start:.1f}s).')


def verify_output(plan, output, tools, runner, original_identification):
    result = probe(output, tools, runner)
    expected_video = plan.media.of_kind('video')
    if len(result.of_kind('video')) != len(expected_video):
        raise ConversionError('Output video track count differs from selection.')
    for original, actual in zip(expected_video, result.of_kind('video')):
        if original.codec != actual.codec:
            raise ConversionError('Output video codec changed unexpectedly.')
    if len(result.of_kind('audio')) != len(plan.selection.audio):
        raise ConversionError('Output audio track count differs from selection.')
    if len(result.of_kind('subtitle')) != len(plan.selection.subtitles):
        raise ConversionError('Output subtitle track count differs from selection.')
    raw_audio = [s for s in result.raw['streams'] if s['codec_type']=='audio']
    audio_refs = {t.index:t for t in plan.media.of_kind('audio')}
    options = plan.audio_options
    for original_index, stream in zip(plan.selection.audio, raw_audio):
        original = audio_refs[original_index]
        expected_codec = original.codec if options.codec == 'copy' else options.codec
        if stream.get('codec_name') != expected_codec:
            raise ConversionError(f'Output audio codec differs from {expected_codec}.')
        if options.codec in ('ac3', 'eac3') and int(stream.get('bit_rate', 0)) != options.bitrate:
            raise ConversionError('Output audio bitrate differs from the requested bitrate.')
        if original.channels and stream.get('channels') != options.output_channels(original.channels):
            raise ConversionError('Output audio channel count differs from the requested setting.')
    if len(result.chapters) != len(plan.media.chapters):
        raise ConversionError('Chapter count changed unexpectedly.')
    id_data = identify(output, tools, runner)
    def attachments(d):
        return sorted((a.get('file_name'), a.get('content_type'), a.get('size'))
                      for a in d.get('attachments', []))
    if attachments(id_data) != attachments(original_identification):
        raise ConversionError('Attachments were not preserved.')
    refs = {t.index:t for t in plan.media.tracks}
    for kind, ids, default in [('audio',plan.selection.audio,plan.selection.default_audio),
                                ('subtitle',plan.selection.subtitles,plan.selection.default_subtitle)]:
        for index, actual in zip(ids,result.of_kind(kind)):
            original = refs[index]
            if (actual.lang,actual.title)!=(original.lang,original.title):
                raise ConversionError('A track language or title changed unexpectedly.')
            if ('default' in actual.flags) != (index == default):
                raise ConversionError('Output default track flags differ from selection.')
            for flag in ('forced','hearing_impaired','comment','original','dub','visual_impaired'):
                if (flag in actual.flags) != (flag in original.flags):
                    raise ConversionError(f'Track flag {flag} changed unexpectedly.')
    cues = cue_counts(output,runner)
    sub_numbers = {t['properties']['number'] for t in id_data['tracks'] if t['type']=='subtitles'}
    video_numbers = {t['properties']['number'] for t in id_data['tracks'] if t['type']=='video'}
    if any(cues.get(n,0) for n in sub_numbers):
        raise ConversionError('Subtitle seek cues were unexpectedly present.')
    if not any(cues.get(n,0) for n in video_numbers):
        raise ConversionError('Video seek cues are missing.')
    packets = runner.json([tools.ffprobe, '-v', 'error', '-show_packets', '-show_entries',
                           'packet=stream_index,pts_time,dts_time,duration_time', '-of', 'json', output])['packets']
    pairs = ([(a.index, b.index) for a, b in zip(expected_video, result.of_kind('video'))]
             + list(zip(plan.selection.audio, [t.index for t in result.of_kind('audio')])))
    source_bounds = source_packet_bounds(plan.media.path, {a for a, _ in pairs}, tools, runner)
    output_bounds = packet_bounds(packets, {b for _, b in pairs})
    verify_track_durations(source_bounds, output_bounds, pairs)
    separation = audio_video_separation(packets, result.of_kind('video')[0].index,
                                        [t.index for t in result.of_kind('audio')])
    if separation > 5:
        raise ConversionError(f'Audio and video are stored too far apart ({separation:.1f} seconds). '
                              'The output was not published because this can cause audio loss after seeking.')
    return {'duration':result.duration,'cue_counts':cues,'attachments':attachments(id_data),
            'max_audio_video_separation_seconds':round(separation,3),
            'audio_tracks':len(raw_audio),'subtitle_tracks':len(sub_numbers)}


class PreservedOutput(ConversionError):
    """A verified output needs manual recovery; leave its staging folder intact."""


@contextmanager
def conversion_workspace(parent):
    folder = Path(tempfile.mkdtemp(prefix='.tv_converter_', dir=parent))
    preserve = False
    try:
        if os.name == 'nt':
            # TemporaryDirectory's private ACL must not leak onto published media.
            result = subprocess.run(['icacls.exe', str(folder), '/reset', '/Q'],
                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:
                raise ConversionError('Cannot inherit output-folder permissions for temporary files.')
        yield folder
    except PreservedOutput:
        preserve = True
        raise
    finally:
        # Preserve completed work on a publication error, including disconnects.
        if not preserve:
            shutil.rmtree(folder, ignore_errors=True)


def _rename_noreplace(source, target):
    """Atomic no-replace rename, including filesystems without hard links."""
    source, target = Path(source), Path(target)
    if sys.platform == 'darwin':
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(os.fsencode(source), os.fsencode(target), 4) != 0:  # RENAME_EXCL
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(target))
    elif os.name == 'nt':
        os.rename(source, target)  # Windows rename never replaces an existing target.
    else:
        import ctypes, errno
        libc = ctypes.CDLL(None, use_errno=True)
        rename = getattr(libc, 'renameat2', None)
        if rename is not None:
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1) == 0:
                return
            code = ctypes.get_errno()
            if code not in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
                raise OSError(code, os.strerror(code), str(target))
        os.link(source, target)  # Safe fallback on older local filesystems.
        source.unlink()


class PreservedCancellation(PreservedOutput, Cancelled):
    pass


def publish_output(source, target, runner=None, progress=lambda f: None):
    """Prefer atomic publication; SMB fallback exclusively creates a new output."""
    import errno
    source, target = Path(source), Path(target)
    try:
        _rename_noreplace(source, target)
        return False
    except OSError as exc:
        if exc.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EINVAL):
            raise
    # No check-then-overwriting rename: CREATE_NEW/O_EXCL protects other writers.
    # On this fallback the name is visible during copying. Keep the verified source
    # on any error/cancellation; never delete a possibly externally-replaced target.
    import hashlib
    digest = hashlib.sha256(); total = max(1, source.stat().st_size); copied = 0
    with source.open('rb') as original:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        try:
            with os.fdopen(fd, 'wb') as output:
                while chunk := original.read(4 * 1024**2):
                    if runner:runner.check()
                    output.write(chunk);digest.update(chunk);copied += len(chunk)
                    progress(.5 * copied / total)
                output.flush()
                try:os.fsync(output.fileno())
                except OSError as exc:
                    if exc.errno not in (errno.ENOTSUP, errno.EINVAL):raise
            if target.stat().st_size != source.stat().st_size:
                raise OSError('Published copy has an unexpected size.')
            actual = hashlib.sha256(); checked = 0
            with target.open('rb') as result:
                while chunk := result.read(4 * 1024**2):
                    if runner:runner.check()
                    actual.update(chunk);checked += len(chunk);progress(.5 + .5 * checked / total)
            if actual.digest() != digest.digest():
                raise OSError('Published copy did not match the verified source.')
        except Exception as exc:
            kind = PreservedCancellation if isinstance(exc, Cancelled) else PreservedOutput
            raise kind(f'Final copy did not finish: {exc}. Verified file preserved at {source}. '
                       f'A partial destination may exist at {target}; inspect it before retrying.') from exc
    source.unlink()
    return True


def convert(plan, tools, runner, progress=lambda fraction, text: None):
    runner.check()
    plan.audio_options.validate()
    stat = plan.media.path.stat()
    if (stat.st_size,stat.st_mtime_ns)!=(plan.media.size,plan.media.modified_ns):
        raise ConversionError('Source changed since scanning. Scan the folder again.')
    plan.output.parent.mkdir(parents=True, exist_ok=True)
    if plan.output.exists():
        raise ConversionError(f'{plan.output.name} already exists; not overwritten.')
    # Room for the verified file plus a publication copy, audio and headroom.
    # Copy can retain high-bitrate lossless audio, so use source size as its bound.
    audio_bytes = (plan.media.size if plan.audio_options.codec == 'copy' else
                   int(plan.media.duration * plan.audio_options.bitrate / 8 * len(plan.selection.audio)))
    needed = plan.media.size + 2 * audio_bytes + 256 * 1024**2
    if shutil.disk_usage(plan.output.parent).free < needed:
        raise ConversionError(f'Not enough temporary disk space; need about {needed/1e9:.1f} GB free.')
    source_id = identify(plan.media.path, tools, runner)
    with conversion_workspace(plan.output.parent) as scratch:
        scratch = Path(scratch)
        intermediate, final = scratch/'audio.mka', scratch/'ready.mkv'
        check_source, check_target = scratch/'publish-test', scratch/'publish-test-done'
        check_source.write_bytes(b'')
        try:
            copying = publish_output(check_source, check_target)
            check_target.unlink()
            if copying and shutil.disk_usage(plan.output.parent).free < needed + plan.media.size:
                raise ConversionError('Not enough free space for the verified file and publication copy on this filesystem.')
        except OSError as exc:
            raise ConversionError(f'This output folder cannot safely publish files: {exc}. No conversion was started.') from exc
        def encode_line(line):
            if line.startswith('out_time_us='):
                try:
                    progress(min(.75, float(line.split('=',1)[1])/1e6/plan.media.duration*.75),
                             'Converting audio')
                except ValueError:
                    pass
            elif not re.match(r'^[a-zA-Z0-9_]+=.*$',line):
                runner.log(line)
        runner.run(ffmpeg_command(plan,tools,intermediate), encode_line)
        info = identify(intermediate, tools, runner)
        cmd = remux_command(plan, tools, intermediate, final, source_id, info)
        mux_messages = []
        def mux_line(line):
            match = re.search(r'(?:#GUI#progress\s+|Progress:\s*)(\d+)%',line)
            if match:
                progress(.75 + int(match[1])*.002, 'Finalizing TV-friendly seek index')
            else:
                mux_messages.append(line)
        runner.run(cmd,mux_line)  # Warnings stop publication and are shown to the user.
        progress(.96,'Checking tracks, attachments and seek index')
        report = verify_output(plan,final,tools,runner,source_id)
        runner.check()
        # Atomic no-clobber publication where available; exclusive copy on SMB/exFAT.
        try:
            publish_output(final,plan.output,runner,lambda f: progress(.97+.02*f,'Publishing and verifying output copy'))
        except FileExistsError as exc:
            raise PreservedOutput(f'{plan.output.name} appeared during conversion; not overwritten. '
                                  f'Completed file preserved at {final}') from exc
        except OSError as exc:
            # Preserve verified work if publication is unsupported or the share disconnects.
            recovery = plan.output.parent / ('.tv_converter_recovery_' + __import__('uuid').uuid4().hex)
            try:
                scratch.rename(recovery)
                location = recovery/'ready.mkv'
            except OSError:
                location = final
            raise PreservedOutput(f'Could not publish the completed file: {exc}. '
                                  f'Recovery file (if the storage remains available): {location}') from exc
        progress(1,'Complete')
        return report
