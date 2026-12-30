"""Resolved FFmpeg/ffprobe tools and decoded media-clock observations.

Imports only kernel modules plus the tool-identity and Vorbis clock helpers.
"""

import copy
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import shutil
from fractions import Fraction

from contract_core import ContractError, require, sha256
from process_core import ACTIVE_BINDING, CLOCK_OBSERVATIONS, exec_tool

# Observations a session keeps between edits; a clip needs two (picture and sound).
CLOCK_OBSERVATION_LIMIT = 4096


class Tools:
    def __init__(self, ffmpeg=None, ffprobe=None):
        self.ffmpeg = ffmpeg or os.environ.get('EDITING_FFMPEG') or shutil.which('ffmpeg')
        self.ffprobe = ffprobe or os.environ.get('EDITING_FFPROBE') or shutil.which('ffprobe')
        self._identity_lock = {}
        self._tool_blocked = {}

    def binary(self, name, full=False):
        """Resolved executable after checking its chain identity against the one locked for this run.

        Calls during a run compare file state and rehash only on change (``tool_identity``);
        ``full=True`` hashes every file of the chain, as the run's start and end checks do.
        """
        path = getattr(self, name)
        require(path and Path(path).is_file(), 'DEPENDENCY_UNAVAILABLE: ' + name)
        require(
            name not in self._tool_blocked,
            'TOOL_IDENTITY_UNAVAILABLE: ' + name + ': ' + self._tool_blocked.get(name, ''),
        )
        resolved = str(Path(path).resolve())
        from tool_identity import inspect_tool

        identity = inspect_tool(resolved, run_version=False, trust_unchanged=not full)
        require(
            identity['status'] == 'RESOLVED_EXECUTABLE_CHAIN',
            'TOOL_IDENTITY_UNRESOLVED: ' + name + ': ' + identity.get('error', 'unknown'),
        )
        locked = self._identity_lock.get(name)
        require(locked is None or locked == identity['identity_sha256'], 'TOOL_IDENTITY_CHANGED: ' + name)
        if locked is None:
            self._identity_lock[name] = identity['identity_sha256']
        return resolved

    def doctor(self):
        result = {}
        for name in ['ffmpeg', 'ffprobe']:
            try:
                configured = getattr(self, name)
                require(configured and Path(configured).is_file(), 'DEPENDENCY_UNAVAILABLE: ' + name)
                path = str(Path(configured).resolve())
                from tool_identity import inspect_tool

                identity = inspect_tool(path)
                result[name] = {
                    'path': path,
                    'version': identity['version'],
                    'sha256': sha256(path),
                    'identity': identity,
                }
                if identity['status'] != 'RESOLVED_EXECUTABLE_CHAIN':
                    result[name]['error'] = identity.get('error', 'TOOL_IDENTITY_UNRESOLVED')
                elif identity['version_probe'] != 'SUCCEEDED':
                    result[name]['error'] = 'TOOL_VERSION_UNAVAILABLE'
                elif name in self._identity_lock and self._identity_lock[name] != identity['identity_sha256']:
                    result[name]['error'] = 'TOOL_IDENTITY_CHANGED'
                else:
                    self._identity_lock[name] = identity['identity_sha256']
                    self._tool_blocked.pop(name, None)
                if 'error' in result[name]:
                    self._tool_blocked[name] = result[name]['error']
            except (ContractError, OSError) as exc:
                result[name] = {'error': str(exc)}
                self._tool_blocked[name] = str(exc)
        return result

    def probe(self, path):
        binary = self.binary('ffprobe')
        result = exec_tool([binary, '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)])
        self.binary('ffprobe')
        data = json.loads(result.stdout)
        duration = float(data.get('format', {}).get('duration', 0))
        require(math.isfinite(duration) and duration > 0, 'MEDIA_DURATION_UNAVAILABLE')
        return {'duration': duration, 'streams': data.get('streams', []), 'format': data.get('format', {})}

    def selected_video_clock(self, path, media, requested_start, requested_end):
        """Observe the frames rendered by v:0, rather than using format.duration.

        This deliberately fails closed on missing frame durations or excessive
        observations. A seek near the request avoids scanning earlier hours.
        """
        videos = [s for s in media['streams'] if s.get('codec_type') == 'video']
        require(videos, 'VIDEO_STREAM_REQUIRED')
        index = videos[0]['index']  # FFmpeg [i:v:0] and ffprobe v:0.
        time_base = Fraction(videos[0]['time_base'])
        try:
            nominal_frame_duration = 1 / Fraction(videos[0]['avg_frame_rate'])
        except (KeyError, ValueError, ZeroDivisionError):
            nominal_frame_duration = None
        binary = self.binary('ffprobe')
        seek_start = max(0, float(requested_start) - 5)
        seek_end = float(requested_end) + 2
        result = exec_tool(
            [
                binary,
                '-v',
                'error',
                '-threads',
                '0',  # ffprobe decodes on one thread by default; every frame and timestamp stays the same
                '-select_streams',
                'v:0',
                '-read_intervals',
                str(seek_start) + '%' + str(seek_end),
                '-show_frames',
                '-show_entries',
                'frame=media_type,stream_index,best_effort_timestamp,pkt_duration,duration',
                '-of',
                'json',
                str(path),
            ],
            timeout=60,
        )
        self.binary('ffprobe')
        frames = json.loads(result.stdout).get('frames', [])
        require(frames and len(frames) <= 50000, 'SOURCE_VIDEO_OBSERVATION_UNAVAILABLE')
        intervals = []
        playback_intervals = []
        previous_start = None
        max_frame_duration = Fraction(0)
        segment_anchor = None
        segment_grid_valid = True
        for frame in frames:
            require(
                frame.get('media_type') == 'video' and frame.get('stream_index') == index,
                'SOURCE_VIDEO_SELECTOR_MISMATCH',
            )
            stamp = frame.get('best_effort_timestamp')
            # FFmpeg 7 names decoded AVFrame duration `duration`; older
            # versions expose `pkt_duration`. Never infer missing evidence.
            duration = frame.get('duration', frame.get('pkt_duration'))
            if 'duration' in frame and 'pkt_duration' in frame:
                require(
                    type(frame['pkt_duration']) is int and frame['pkt_duration'] == duration,
                    'SOURCE_VIDEO_FRAME_DURATION_CONFLICT',
                )
            require(type(stamp) is int and type(duration) is int, 'SOURCE_VIDEO_FRAME_DURATION_UNVERIFIED')
            start, length = stamp * time_base, duration * time_base
            require(length > 0, 'SOURCE_VIDEO_FRAME_DURATION_UNVERIFIED')
            max_frame_duration = max(max_frame_duration, length)
            require(previous_start is None or start > previous_start, 'SOURCE_TIME_DISCONTINUOUS')
            previous_start = start
            end = start + length
            if intervals and start <= intervals[-1][1]:
                intervals[-1][1] = max(intervals[-1][1], end)
            else:
                intervals.append([start, end])
            # A held frame can span multiple nominal steps. Bridge rounding only
            # when every start and presentation length in this local prefix is
            # consistent with that grid, never merely the current endpoint.
            length_steps = round(length / nominal_frame_duration) if nominal_frame_duration is not None else 0
            length_on_grid = (
                nominal_frame_duration is not None
                and length_steps >= 1
                and abs(length - length_steps * nominal_frame_duration) <= time_base
            )
            start_on_grid = (
                segment_anchor is not None
                and nominal_frame_duration is not None
                and abs(
                    start
                    - (
                        segment_anchor
                        + round((start - segment_anchor) / nominal_frame_duration) * nominal_frame_duration
                    )
                )
                <= time_base
            )
            quantized_neighbor = (
                playback_intervals
                and segment_grid_valid
                and start_on_grid
                and length_on_grid
                and 0 < start - playback_intervals[-1][1] <= time_base
                and start - playback_intervals[-1][1] < nominal_frame_duration / 2
            )
            if playback_intervals and (start <= playback_intervals[-1][1] or quantized_neighbor):
                require(start >= playback_intervals[-1][0], 'SOURCE_TIME_DISCONTINUOUS')
                playback_intervals[-1][1] = max(playback_intervals[-1][1], end)
                segment_grid_valid = segment_grid_valid and start_on_grid and length_on_grid
            else:
                playback_intervals.append([start, end])
                segment_anchor = start
                segment_grid_valid = length_on_grid
        return {
            'clock_policy_version': 'selected-video-frames/1',
            'stream_index': index,
            'stream_selector': 'v:0',
            'time_base': str(time_base),
            'observation_window': [str(seek_start), str(seek_end)],
            'quantization_continuity': 'playback only: at most one tick and less than half a nominal frame when integer PTS matches local CFR grid; explicit frame-duration gaps remain absent from source evidence',
            'observed_intervals': [[str(a), str(b)] for a, b in intervals],
            'playback_intervals': [[str(a), str(b)] for a, b in playback_intervals],
            'max_observed_frame_duration': str(max_frame_duration),
            'observation': 'selected decoded video frames and per-frame presentation duration',
            'not_semantic_evidence': True,
        }

    def selected_audio_clock(self, path, media, requested_start, requested_end, *, allow_empty=False, playback=False):
        """Observe a:0; optionally add ordinary-only complete-block playback ranges."""
        from vorbis_group_clock import supported, read_block_headers, playback_clock

        streams = [s for s in media['streams'] if s.get('codec_type') == 'audio']
        require(streams, 'NO_AUDIO')
        selected = streams[0]
        index = selected['index']
        rate = selected.get('sample_rate')
        require(rate and int(rate) > 0, 'SOURCE_AUDIO_SAMPLE_RATE_UNVERIFIED')
        time_base = Fraction(selected['time_base'])
        binary = self.binary('ffprobe')
        seek_start = max(0, float(requested_start) - 5)
        seek_end = float(requested_end) + 2
        group_playback = playback and supported(
            media.get('format', {}).get('format_name'), selected.get('codec_name'), time_base
        )
        fields = 'frame=media_type,stream_index,best_effort_timestamp,nb_samples'
        modes = ['-show_frames']
        if group_playback:
            modes += ['-show_packets']
            fields += (
                ',pkt_pos,pkt_size,pkt_dts,pkt_duration,sample_rate:'
                + 'packet=codec_type,stream_index,pts,dts,duration,size,pos'
            )
        result = exec_tool(
            [binary, '-v', 'error', '-select_streams', 'a:0', '-read_intervals', str(seek_start) + '%' + str(seek_end)]
            + modes
            + ['-show_entries', fields, '-of', 'json', str(path)],
            timeout=60,
        )
        self.binary('ffprobe')
        observation = json.loads(result.stdout)
        if group_playback:
            require(
                isinstance(observation, dict) and isinstance(observation.get('packets_and_frames'), list),
                'SOURCE_AUDIO_OBSERVATION_UNAVAILABLE',
            )
            rows = observation['packets_and_frames']
            require(
                len(rows) <= 100000 and all(isinstance(x, dict) and x.get('type') in ('packet', 'frame') for x in rows),
                'SOURCE_AUDIO_OBSERVATION_UNAVAILABLE',
            )
            frames = [x for x in rows if x['type'] == 'frame']
        else:
            require(
                isinstance(observation, dict) and isinstance(observation.get('frames'), list),
                'SOURCE_AUDIO_OBSERVATION_UNAVAILABLE',
            )
            frames = observation['frames']
        require(len(frames) <= 50000 and (frames or allow_empty), 'SOURCE_AUDIO_OBSERVATION_UNAVAILABLE')
        intervals = []
        previous_start = None
        segment_anchor = None
        segment_samples = 0
        for frame in frames:
            require(
                frame.get('media_type') == 'audio' and frame.get('stream_index') == index,
                'SOURCE_AUDIO_SELECTOR_MISMATCH',
            )
            stamp, samples = frame.get('best_effort_timestamp'), frame.get('nb_samples')
            require(type(stamp) is int and type(samples) is int and samples > 0, 'SOURCE_AUDIO_FRAME_CLOCK_UNVERIFIED')
            start = stamp * time_base
            require(start >= 0 and (previous_start is None or start > previous_start), 'SOURCE_TIME_ORIGIN_UNVERIFIED')
            previous_start = start
            end = start + Fraction(samples, int(rate))
            quantized_neighbor = (
                intervals
                and 0 < start - intervals[-1][1] <= time_base
                and stamp == round((segment_anchor + Fraction(segment_samples, int(rate))) / time_base)
            )
            if intervals and (start <= intervals[-1][1] or quantized_neighbor):
                intervals[-1][1] = max(intervals[-1][1], end)
                segment_samples += samples
            else:
                intervals.append([start, end])
                segment_anchor = start
                segment_samples = samples
        precision = 'SAMPLE_RESOLVING' if time_base <= Fraction(1, int(rate)) else 'COARSE_UNPROVEN'
        clock = {
            'clock_policy_version': 'selected-audio-samples/1',
            'stream_index': index,
            'stream_selector': 'a:0',
            'sample_rate': int(rate),
            'time_base': str(time_base),
            'source_time_precision': precision,
            'observation_window': [str(seek_start), str(seek_end)],
            'quantization_continuity': 'one tick only when integer PTS matches accumulated decoded sample count',
            'observed_intervals': [[str(a), str(b)] for a, b in intervals],
            'observation': 'selected decoded audio frame PTS and sample count; packet priming alone does not extend coverage',
        }
        clock['playback_intervals'] = [list(x) for x in clock['observed_intervals']]
        clock['playback_barriers'] = []
        clock['playback_basis'] = {
            'status': 'OBSERVED_ONLY',
            'ordinary_only': True,
            'reason': 'group playback not requested or unsupported container/codec/time base',
        }
        if group_playback:
            positions = [x.get('pos') for x in observation['packets_and_frames'] if x['type'] == 'packet']
            blocks, header_errors = read_block_headers(path, positions)
            clock.update(
                playback_clock(
                    clock['observed_intervals'],
                    observation,
                    blocks,
                    stream_index=index,
                    sample_rate=int(rate),
                    time_base=time_base,
                    codec_name=selected.get('codec_name'),
                    format_name=media.get('format', {}).get('format_name'),
                )
            )
            clock['playback_basis']['header_read_errors'] = header_errors
        return clock

    def ff(self, args, cwd=None, timeout=300, env=None):
        binary = self.binary('ffmpeg')
        result = exec_tool(
            [binary, '-nostdin', '-hide_banner', '-v', 'error', '-n'] + args,
            cwd=cwd,
            timeout=timeout,
            **({'env': env} if env is not None else {}),
        )
        self.binary('ffmpeg')
        return result

    def ff_bytes(self, args, timeout=600, failure='TOOL_FAILED'):
        """Decode to stdout: raw frames or samples as bytes, through the same execution path as ff()."""
        binary = self.binary('ffmpeg')
        result = exec_tool([binary, '-nostdin', '-v', 'error'] + args, timeout=timeout, binary=True, failure=failure)
        self.binary('ffmpeg')
        return result.stdout


def display_size(stream):
    """``(width, height)`` a video stream is shown at, which is what FFmpeg decodes to.

    A phone held upright records a lying picture and a note to turn it. ffprobe reports the picture as
    stored; every FFmpeg filter and output already gets it turned.
    """
    width, height = int(stream['width']), int(stream['height'])
    turns = [row['rotation'] for row in stream.get('side_data_list', []) if 'rotation' in row]
    turn = float(turns[0] if turns else stream.get('tags', {}).get('rotate', 0))
    return (height, width) if abs(turn % 180 - 90) < 1 else (width, height)


def canvas_filter(width, height, fit):
    """The filters that put a picture of any shape on the canvas: with bars (``contain``) or cropped (``cover``)."""
    if fit == 'contain':
        return f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2'
    return f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}'


def require_video_coverage(clock, start, end, *, playback=False):
    a, b = Fraction(str(start)), Fraction(str(end))
    key = 'playback_intervals' if playback else 'observed_intervals'
    require(
        any(Fraction(str(x)) <= a and b <= Fraction(str(y)) for x, y in clock[key]), 'SOURCE_VIDEO_RANGE_UNVERIFIED'
    )


def audio_intersection(clock, start, end, *, require_full=False, require_precise=False, playback=False):
    a, b = Fraction(str(start)), Fraction(str(end))
    require(not (playback and require_precise), 'PRECISE_PLAYBACK_CLOCK_FORBIDDEN')
    if require_precise:
        require(clock['source_time_precision'] == 'SAMPLE_RESOLVING', 'SOURCE_AUDIO_CLOCK_PRECISION_UNVERIFIED')
    if playback:
        for barrier in clock.get('playback_barriers', []):
            left, right = map(Fraction, barrier['interval'])
            require(not (a < right and b > left if left < right else a < left < b), 'SOURCE_AUDIO_DISCONTINUOUS')
    ranges = clock.get('playback_intervals', clock['observed_intervals']) if playback else clock['observed_intervals']
    hits = [(Fraction(x), Fraction(y)) for x, y in ranges if Fraction(x) < b and Fraction(y) > a]
    require(len(hits) <= 1, 'SOURCE_AUDIO_DISCONTINUOUS')
    if require_full:
        # FFprobe may round a sample-exact container duration to six decimals.
        # Only the right endpoint gets this sub-sample allowance; gaps stay gaps.
        endpoint_rounding = (
            Fraction(0) if require_precise else min(Fraction(1, 2000000), Fraction(1, 2 * clock['sample_rate']))
        )
        require(bool(hits) and hits[0][0] <= a and b <= hits[0][1] + endpoint_rounding, 'SOURCE_AUDIO_RANGE_UNVERIFIED')
    return bool(hits)


@contextmanager
def clock_observation_scope(kept=None):
    """Let everything inside reuse one decoded scan per source window (see ``windowed_mix_clock``).

    ``run()`` opens its own scope. Work done outside it, such as an edit that validates the head and the candidate
    several times, opens one here. A scope inside another joins it. ``kept`` is a dict the caller holds on to, so
    the next edit of a session starts from what this one saw; the oldest entries go when it grows past the limit.
    """
    if CLOCK_OBSERVATIONS.get() is not None:
        yield
        return
    observations = {} if kept is None else kept
    token = CLOCK_OBSERVATIONS.set(observations)
    try:
        yield
    finally:
        CLOCK_OBSERVATIONS.reset(token)
        while len(observations) > CLOCK_OBSERVATION_LIMIT:
            del observations[next(iter(observations))]


def _file_state(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def windowed_mix_clock(
    tools, path, media, end, *, kind, start=0, window_seconds=240, allow_no_audio=False, playback=False, identity=None
):
    """Reuse an identical observation within one run or observation scope when the
    caller supplies the content SHA it has just verified for ``path``.

    The entry also binds the active source-consumption binding and tool
    instance, so observations never cross a consumption boundary, nested run or
    another ffprobe. Entries hold strong references to both objects and are
    compared by identity, so a recycled ``id()`` cannot alias a different one.
    Results are deep copies; a changed file fails its SHA check upstream.
    An entry also holds the file state seen before and after the scan, so a file
    swapped between its SHA check and the scan never answers for the first one.
    """
    cache = CLOCK_OBSERVATIONS.get()
    key = state = None
    if cache is not None and identity is not None:
        binding, owner = ACTIVE_BINDING.get(), getattr(tools, 'tools', tools)
        key = (
            identity,
            str(path),
            kind,
            str(start),
            str(end),
            window_seconds,
            allow_no_audio,
            playback,
            id(binding),
            id(owner),
        )
        state = _file_state(path)
        entry = cache.get(key)
        if entry is not None and entry[0] is binding and entry[1] is owner and entry[3] == state:
            return copy.deepcopy(entry[2])
    result = _windowed_mix_clock(
        tools,
        path,
        media,
        end,
        kind=kind,
        start=start,
        window_seconds=window_seconds,
        allow_no_audio=allow_no_audio,
        playback=playback,
    )
    if state is not None and state == _file_state(path):
        cache[key] = (binding, owner, copy.deepcopy(result), state)
    return result


def _windowed_mix_clock(
    tools, path, media, end, *, kind, start=0, window_seconds=240, allow_no_audio=False, playback=False
):
    """Observe a complete mix input in bounded, overlapping presentation windows.

    Source selectors retain their per-call frame cap. The overlapping decoded
    intervals, rather than requested window endpoints, are stitched. Missing
    frames at a seam therefore remain a real gap and fail the caller's clock
    check instead of being invented as continuous media.
    """
    require(kind in ('video', 'audio'), 'CLOCK_KIND_UNSUPPORTED')
    require(kind == 'audio' or not allow_no_audio, 'CLOCK_KIND_UNSUPPORTED')
    require(kind == 'audio' or not playback, 'CLOCK_KIND_UNSUPPORTED')
    require(0 <= start < end and window_seconds > 0, 'CLOCK_WINDOW_INVALID')
    selector = tools.selected_video_clock if kind == 'video' else tools.selected_audio_clock
    windows = []
    cursor = float(start)
    while cursor < end:
        stop = min(end, cursor + window_seconds)
        if kind == 'audio':
            # Keep default observed calls compatible with existing selector implementations.
            kwargs = {'allow_empty': True, **({'playback': True} if playback else {})}
            windows.append(selector(path, media, cursor, stop, **kwargs))
        else:
            windows.append(selector(path, media, cursor, stop))
        cursor = stop
    first = windows[0]
    for clock in windows[1:]:
        require(
            all(clock[k] == first[k] for k in ('stream_index', 'stream_selector', 'time_base')),
            'SOURCE_CLOCK_WINDOW_SELECTOR_CHANGED',
        )
        if kind == 'audio':
            require(
                clock['sample_rate'] == first['sample_rate']
                and clock['source_time_precision'] == first['source_time_precision'],
                'SOURCE_CLOCK_WINDOW_SELECTOR_CHANGED',
            )

    def merge_intervals(key):
        ranges = sorted(
            (Fraction(a), Fraction(b))
            for clock in windows
            for a, b in (
                clock.get('playback_intervals', clock['observed_intervals'])
                if key == 'playback_intervals'
                else clock[key]
            )
        )
        require(
            ranges or (kind == 'audio' and allow_no_audio),
            'BASE_PICTURE_CLOCK_UNVERIFIED' if kind == 'video' else 'SOURCE_AUDIO_DISCONTINUOUS',
        )
        merged = []
        for a, b in ranges:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        return [[str(a), str(b)] for a, b in merged]

    # Playback may bridge a verified one-tick CFR rounding gap. Strict source
    # evidence uses only observed intervals and must retain that gap.
    if kind == 'video':
        intervals = {
            'observed_intervals': merge_intervals('observed_intervals'),
            'playback_intervals': merge_intervals('playback_intervals'),
            'max_observed_frame_duration': str(max(Fraction(c['max_observed_frame_duration']) for c in windows)),
        }
    else:
        observed = merge_intervals('observed_intervals')
        from vorbis_group_clock import merge_window_playback

        intervals = {'observed_intervals': observed, **merge_window_playback(windows, observed)}
    return {
        **first,
        **intervals,
        'window_count': len(windows),
        'window_seconds': window_seconds,
        'window_observations': [clock['observation_window'] for clock in windows],
        'aggregation': 'overlapping decoded intervals only; playback bridges never enter strict observed evidence',
    }
