"""Execution-plan normalization, timeline render and timeline patch.

Imports only kernel modules at module level; source binding and the Rubber Band
helper are reached inside the functions that need them.
"""

import array
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
from fractions import Fraction

from contract_core import (
    ContractError,
    OperationCancelled,
    exact_keys,
    fingerprint,
    frame_rate,
    number,
    require,
    sha256,
    source,
    span,
    write_json,
)
from process_core import exec_tool, owned_process
from media_tools import audio_intersection, require_video_coverage, windowed_mix_clock

_SEEK_MARGIN_SECONDS = 5  # the margin the frame scan of a clip uses as well


def normalize_plan(plan, tools):
    exact_keys(
        plan,
        ['schema', 'fps', 'width', 'height', 'fit', 'sources', 'clips', 'allow_source_reuse'],
        ['schema', 'fps', 'width', 'height', 'fit', 'sources', 'clips'],
    )
    require(plan['schema'] == 'execution-plan/1', 'SCHEMA_UNSUPPORTED')
    try:
        fps = Fraction(str(plan['fps']))
    except (ValueError, ZeroDivisionError) as exc:
        raise ContractError('FPS_INVALID') from exc
    require(1 <= fps <= 120, 'FPS_OUT_OF_RANGE')
    for k in ['width', 'height']:
        require(type(plan[k]) is int and 2 <= plan[k] <= 8192 and plan[k] % 2 == 0, 'EVEN_DIMENSION_REQUIRED: ' + k)
    require(plan['fit'] in ['contain', 'cover'], 'FIT_REQUIRED: contain or cover')
    require(isinstance(plan['sources'], dict) and plan['sources'], 'SOURCES_REQUIRED')
    require(isinstance(plan['clips'], list) and plan['clips'], 'CLIPS_REQUIRED')
    require(type(plan.get('allow_source_reuse', False)) is bool, 'REUSE_BOOLEAN_REQUIRED')
    sources = {}
    for sid, ref in plan['sources'].items():
        require(isinstance(sid, str) and sid, 'SOURCE_ID_REQUIRED')
        s = source(ref)
        s['media'] = tools.probe(s['path'])
        require(any(x['codec_type'] == 'video' for x in s['media']['streams']), 'VIDEO_STREAM_REQUIRED: ' + sid)
        sources[sid] = s
    clips, seen, ranges, cursor = [], set(), {}, 0
    for item in plan['clips']:
        exact_keys(
            item,
            ['id', 'source_id', 'start', 'end', 'gain_db', 'mute', 'speed'],
            ['id', 'source_id', 'start', 'end', 'gain_db'],
        )
        require(type(item.get('mute', False)) is bool, 'MUTE_BOOLEAN_REQUIRED')
        raw_speed = item.get('speed', '1')
        require(not isinstance(raw_speed, bool) and isinstance(raw_speed, (int, float, str)), 'SPEED_RATIONAL_REQUIRED')
        try:
            speed = Fraction(str(raw_speed))
        except (ValueError, ZeroDivisionError, OverflowError) as exc:
            raise ContractError('SPEED_RATIONAL_REQUIRED') from exc
        # One atempo stage preserves pitch in this bounded interval. Wider or
        # time-varying speed needs a separately specified audio policy.
        require(Fraction(1, 2) <= speed <= 2, 'SPEED_OUT_OF_RANGE')
        cid = item['id']
        require(isinstance(cid, str) and cid and cid not in seen, 'CLIP_ID_DUPLICATE_OR_EMPTY')
        seen.add(cid)
        sid = item['source_id']
        require(sid in sources, 'UNKNOWN_SOURCE: ' + str(sid))
        a, b = span(item['start'], item['end'], sources[sid]['media']['duration'])
        clock = windowed_mix_clock(
            tools,
            sources[sid]['path'],
            sources[sid]['media'],
            b,
            kind='video',
            start=a,
            identity=sources[sid]['sha256'],
        )
        require_video_coverage(clock, a, b, playback=True)
        gain = number(item['gain_db'], 'gain_db')
        audio_clock = None
        if (
            not item.get('mute', False)
            and gain > -120
            and any(s['codec_type'] == 'audio' for s in sources[sid]['media']['streams'])
        ):
            audio_clock = windowed_mix_clock(
                tools,
                sources[sid]['path'],
                sources[sid]['media'],
                b,
                kind='audio',
                start=a,
                allow_no_audio=True,
                playback=True,
                identity=sources[sid]['sha256'],
            )
            audio_intersection(audio_clock, a, b, playback=True)
        require(-120 <= gain <= 24, 'GAIN_OUT_OF_RANGE')
        # Source IDs and paths are aliases, not permission to reuse identical media.
        identity = sources[sid]['sha256']
        if not plan.get('allow_source_reuse', False):
            require(not any(a < y and b > x for x, y in ranges.get(identity, [])), 'SOURCE_REUSE_NOT_AUTHORIZED')
        ranges.setdefault(identity, []).append((a, b))
        frames = round((Fraction(str(b)) - Fraction(str(a))) * fps / speed)
        require(frames > 0, 'SUBFRAME_CLIP')
        length = float(frames / fps)
        effective_end = min(b, float(Fraction(str(a)) + frames / fps * speed))
        mapped_output_end = min(
            float((cursor + frames) / fps), float(cursor / fps) + (effective_end - a) / float(speed)
        )
        clips.append(
            {
                **item,
                'selected_video_clock': clock,
                **({'selected_audio_clock': audio_clock} if audio_clock is not None else {}),
                'speed': str(speed),
                'frames': frames,
                'output_start_frame': cursor,
                'output_end_frame': cursor + frames,
                'output_start': float(cursor / fps),
                'output_end': float((cursor + frames) / fps),
                'effective_source_end': effective_end,
                'source_to_output_map': {
                    'source_start': a,
                    'source_end': effective_end,
                    'output_start': float(cursor / fps),
                    'output_end': mapped_output_end,
                    'source_seconds_per_output_second': str(speed),
                },
                'quantization_delta_seconds': length - (b - a) / float(speed),
            }
        )
        cursor += frames
    return {
        'schema': 'normalized-plan/1',
        'request_plan_sha256': fingerprint(plan),
        'fps': str(fps),
        'width': plan['width'],
        'height': plan['height'],
        'fit': plan['fit'],
        'sources': sources,
        'clips': clips,
        'total_frames': cursor,
        'duration': float(cursor / fps),
    }


RUBBERBAND_STREAM_SHA256 = '0e5a32ef52c02ad1372b3d91c9ce63cf7c359428c527c6b41c35017864ca8e96'

RUBBERBAND_V4_SHA256 = '44108917c2d7590f55e4cbed00528deb8da33339e3332edc48bdff5331079884'


def exec_rubberband(command, receipt_path, timeout=300):
    """Keep stdout and the terminal reason even on nonzero exit or cancellation."""
    proc = owned_process(command, timeout=timeout)
    write_json(
        receipt_path,
        {
            'argv': command,
            'pid': proc.pid,
            'exit_code': proc.returncode,
            'termination_reason': proc.termination_reason,
            'stdout': proc.stdout,
            'stderr': proc.stderr,
        },
    )
    if proc.termination_reason == 'cancelled':
        raise OperationCancelled('RUBBERBAND_TOOL_CANCELLED: diagnostic saved at ' + str(receipt_path))
    require(proc.termination_reason != 'timeout', 'RUBBERBAND_TOOL_TIMEOUT: diagnostic saved at ' + str(receipt_path))
    require(proc.returncode == 0, 'RUBBERBAND_TOOL_FAILED: diagnostic saved at ' + str(receipt_path))
    return proc


def selected_audio_backend(spec, directory, need_dsp=True):
    if spec is None:
        if not need_dsp:
            return {
                'kind': 'ffmpeg-atempo',
                'dsp_required': False,
                'policy': 'no retimed audible source; identity path, no helper',
            }
        spec = {
            'kind': 'rubberband-r3-stream-v5',
            'helper': {
                'path': str(Path(__file__).parent / 'rubberband-offline-f32-stream-v5'),
                'sha256': RUBBERBAND_STREAM_SHA256,
            },
        }
    exact_keys(spec, ['kind', 'helper', 'stage_timeout_seconds'], ['kind'])
    budget = spec.get('stage_timeout_seconds', 300)
    require(type(budget) is int and 1 <= budget <= 7200, 'AUDIO_STAGE_TIMEOUT_INVALID')
    require(
        spec['kind'] in ('ffmpeg-atempo', 'rubberband-r3-v4', 'rubberband-r3-stream-v5'), 'AUDIO_BACKEND_UNSUPPORTED'
    )
    if spec['kind'] == 'ffmpeg-atempo':
        require('helper' not in spec, 'AUDIO_BACKEND_HELPER_UNEXPECTED')
    else:
        if not need_dsp:
            return {'kind': spec['kind'], 'helper': None, 'dsp_required': False, 'stage_timeout_seconds': budget}
        require('helper' in spec, 'RUBBERBAND_HELPER_REQUIRED')
        helper = source(spec['helper'])
        require(
            helper['sha256']
            == (RUBBERBAND_STREAM_SHA256 if spec['kind'] == 'rubberband-r3-stream-v5' else RUBBERBAND_V4_SHA256),
            'RUBBERBAND_HELPER_IDENTITY_UNSUPPORTED',
        )
        require(os.access(helper['path'], os.X_OK), 'RUBBERBAND_HELPER_NOT_EXECUTABLE')
        described = json.loads(
            exec_rubberband([helper['path'], '--describe'], directory / 'rubberband-describe-execution.json').stdout
        )
        require(sha256(helper['path']) == helper['sha256'], 'RUBBERBAND_HELPER_IDENTITY_CHANGED')
        require(
            described.get('library_source_release') == '4.0.0'
            and described.get('engine_requested') == 3
            and described.get('dsp_executed') is False
            and described.get('input') == 'interleaved f32le',
            'RUBBERBAND_HELPER_DESCRIPTION_MISMATCH',
        )
        require(
            spec['kind'] != 'rubberband-r3-stream-v5' or described.get('io_strategy') == 'two-pass-seekable-f32',
            'RUBBERBAND_STREAM_DESCRIPTION_MISMATCH',
        )
        return {'kind': spec['kind'], 'helper': helper, 'description': described, 'stage_timeout_seconds': budget}
    return {'kind': 'ffmpeg-atempo', 'stage_timeout_seconds': budget}


def analyze_target_pcm(target, frames, gain_db, report):
    """Bind the exact bytes used for peak statistics, then recheck the path."""
    require(target.stat().st_size == frames * 2 * 4, 'RUBBERBAND_TARGET_PCM_LENGTH_MISMATCH')
    digest = hashlib.sha256()
    peak, nonfinite, outside_unit, count = 0.0, 0, 0, 0
    with target.open('rb') as stream:
        while chunk := stream.read(65536 * 4):
            digest.update(chunk)
            values = array.array('f')
            values.frombytes(chunk)
            if sys.byteorder != 'little':
                values.byteswap()
            for value in values:
                count += 1
                if not math.isfinite(value):
                    nonfinite += 1
                else:
                    peak = max(peak, abs(value))
                    outside_unit += abs(value) > 1
    evidence = {
        'path': str(target),
        'sha256': digest.hexdigest(),
        'path_sha256_after_scan': sha256(target),
        'frames': frames,
        'channels': 2,
        'gain_db_applied': gain_db,
        'sample_format': 'f32le',
        'actual_peak': peak,
        'nonfinite_samples': nonfinite,
        'outside_unit_samples': outside_unit,
        'samples': count,
        'expected_samples': frames * 2,
        'scope': 'actual preencode stereo matrix and declared gain; not AAC true-peak/listening QC',
    }
    write_json(report, evidence)
    require(count == frames * 2, 'RUBBERBAND_TARGET_PCM_LENGTH_MISMATCH')
    require(evidence['sha256'] == evidence['path_sha256_after_scan'], 'RUBBERBAND_TARGET_PCM_IDENTITY_CHANGED')
    require(nonfinite == 0, 'RUBBERBAND_TARGET_PCM_NONFINITE')
    require(outside_unit == 0, 'RUBBERBAND_POST_GAIN_PEAK_RISK')
    return evidence


def prepare_rubberband_audio(clip, media, directory, tools, helper, index, fps, timeout=300, streaming=False):
    """Explicit rational f32 branch with separately reported natural DSP and video slot clocks."""
    speed = Fraction(clip['speed'])
    require(Fraction(1, 2) <= speed <= 2, 'RUBBERBAND_V4_SPEED_UNSUPPORTED')
    clock = clip['selected_audio_clock']
    require(
        clock['source_time_precision'] == 'SAMPLE_RESOLVING'
        or (streaming and clock['source_time_precision'] == 'COARSE_UNPROVEN'),
        'RUBBERBAND_SOURCE_CLOCK_UNVERIFIED',
    )
    if clock['source_time_precision'] != 'SAMPLE_RESOLVING':
        audio_intersection(clock, clip['start'], clip['effective_source_end'], playback=True)
    audio_stream = next(s for s in media['media']['streams'] if s['codec_type'] == 'audio')
    channels = audio_stream.get('channels')
    require(type(channels) is int and channels in (1, 2), 'RUBBERBAND_CHANNELS_UNSUPPORTED')
    a, requested_end = Fraction(str(clip['start'])), Fraction(str(clip['end']))
    # Keep the established nearest-video-frame policy and its reported effective
    # source endpoint; this branch grants no source-complete evidence.
    exact_end = min(requested_end, a + Fraction(clip['frames']) / Fraction(fps) * speed)
    b = exact_end
    input_frames = round((b - a) * 48000)
    require(input_frames > 0, 'RUBBERBAND_INPUT_EMPTY')
    require(input_frames < 2**51, 'RUBBERBAND_FRAME_NUMERIC_RANGE')
    require(streaming or input_frames * channels * 4 <= 256 * 1024 * 1024, 'RUBBERBAND_PCM_MEMORY_LIMIT')
    backend_time_ratio = float(1 / speed)
    natural_frames = math.floor(input_frames * backend_time_ratio + 0.5)
    require(input_frames * backend_time_ratio < 2**52, 'RUBBERBAND_TARGET_NUMERIC_RANGE')
    planned_frames = round(Fraction(clip['frames']) * 48000 / Fraction(fps))
    tail_adjustment = planned_frames - natural_frames
    # Any shortening here is only the <=2 sample difference between the two
    # rounding clocks; frame-level shortening already appears in normalized-plan.
    require(
        tail_adjustment >= -2 and tail_adjustment <= math.ceil(24000 / Fraction(fps)) + 2,
        'RUBBERBAND_QUANTIZATION_BOUND_EXCEEDED',
    )
    output_frames = natural_frames
    required_disk = (input_frames * channels + output_frames * channels + planned_frames * 2) * 4 + 1024 * 1024
    require(shutil.disk_usage(directory).free >= required_disk, 'RUBBERBAND_STAGE_DISK_INSUFFICIENT')
    raw = directory / f'clip-{index}-source-clock.f32le'
    stretched = directory / f'clip-{index}-rubberband.f32le'
    # The observed selected-audio clock proves source coverage and absence;
    # apad fills only the missing head/tail of this fixed clip window.
    filt = (
        f'atrim=start={float(a)}:end={float(b)},'
        f'asetpts=PTS-{clip["start"]}/TB,aresample=48000:async=1:first_pts=0,'
        f'apad=whole_len={input_frames},atrim=end_sample={input_frames}'
    )
    tools.ff(
        [
            '-copyts',
            '-i',
            media['path'],
            '-map',
            '0:a:0',
            '-af',
            filt,
            '-ac',
            str(channels),
            '-ar',
            '48000',
            '-c:a',
            'pcm_f32le',
            '-f',
            'f32le',
            str(raw),
        ],
        timeout=timeout,
    )
    require(raw.stat().st_size == input_frames * channels * 4, 'RUBBERBAND_SOURCE_PCM_LENGTH_MISMATCH')
    command = [helper['path'], str(raw), str(stretched), '48000', str(channels), repr(backend_time_ratio)]
    require(sha256(helper['path']) == helper['sha256'], 'RUBBERBAND_HELPER_IDENTITY_CHANGED')
    raw_sha256 = sha256(raw)
    proc = exec_rubberband(command, directory / f'clip-{index}-rubberband-execution.json', timeout=timeout)
    require(sha256(raw) == raw_sha256, 'RUBBERBAND_SOURCE_PCM_IDENTITY_CHANGED')
    require(sha256(helper['path']) == helper['sha256'], 'RUBBERBAND_HELPER_IDENTITY_CHANGED')
    receipt = json.loads(proc.stdout)
    require(
        receipt.get('engine') == 3
        and receipt.get('terminal_available') == -1
        and receipt.get('input_frames') == input_frames
        and receipt.get('actual_frames') == output_frames
        and receipt.get('expected_frames') == output_frames
        and receipt.get('time_ratio') == backend_time_ratio
        and receipt.get('channels') == channels
        and receipt.get('non_finite_samples') == 0
        and receipt.get('helper_padding_applied') is False
        and receipt.get('helper_trimming_applied') is False,
        'RUBBERBAND_OUTPUT_RECEIPT_INVALID',
    )
    peak = receipt.get('peak')
    require(type(peak) in (int, float) and math.isfinite(peak) and peak >= 0, 'RUBBERBAND_OUTPUT_PEAK_INVALID')
    require(stretched.stat().st_size == output_frames * channels * 4, 'RUBBERBAND_OUTPUT_PCM_LENGTH_MISMATCH')
    natural_sha256 = sha256(stretched)
    if streaming:
        require(
            receipt.get('io_strategy') == 'two-pass-seekable-f32'
            and receipt.get('study_frames') == receipt.get('process_frames') == input_frames
            and receipt.get('study_bytes') == receipt.get('process_bytes') == raw.stat().st_size
            and receipt.get('study_sha256') == receipt.get('process_sha256') == raw_sha256
            and receipt.get('output_sha256') == natural_sha256
            and receipt.get('input_device') == raw.stat().st_dev
            and receipt.get('input_inode') == raw.stat().st_ino
            and receipt.get('input_bytes') == raw.stat().st_size,
            'RUBBERBAND_STREAM_CONSUMED_BYTES_INVALID',
        )
    target = directory / f'clip-{index}-target-stereo-gain.f32le'
    target_filter = (
        f'apad=whole_len={planned_frames},atrim=end_sample={planned_frames},'
        f'aformat=sample_fmts=fltp:channel_layouts=stereo,volume={clip["gain_db"]}dB'
    )
    tools.ff(
        [
            '-f',
            'f32le',
            '-ar',
            '48000',
            '-ac',
            str(channels),
            '-i',
            str(stretched),
            '-af',
            target_filter,
            '-ac',
            '2',
            '-ar',
            '48000',
            '-c:a',
            'pcm_f32le',
            '-f',
            'f32le',
            str(target),
        ],
        timeout=timeout,
    )
    require(sha256(stretched) == natural_sha256, 'RUBBERBAND_OUTPUT_PCM_IDENTITY_CHANGED')
    require(target.stat().st_size == planned_frames * 2 * 4, 'RUBBERBAND_TARGET_PCM_LENGTH_MISMATCH')
    target_evidence = analyze_target_pcm(
        target, planned_frames, clip['gain_db'], directory / f'clip-{index}-target-pcm-analysis.json'
    )
    evidence = {
        'helper': helper,
        'target_pcm': target_evidence,
        'source_pcm': {'path': str(raw), 'sha256': raw_sha256, 'frames': input_frames, 'channels': channels},
        'output_pcm': {
            'path': str(stretched),
            'sha256': natural_sha256,
            'frames': output_frames,
            'slot_frames': planned_frames,
        },
        'backend_receipt': receipt,
        'quantization': {
            'ideal_duration_seconds': str((requested_end - a) / speed),
            'effective_source_end': str(exact_end),
            'source_endpoint_delta_seconds': str(exact_end - requested_end),
            'input_sample_rounding_delta': str(Fraction(input_frames) - ((b - a) * 48000)),
            'ideal_rational_output_samples': str(Fraction(input_frames, 1) / speed),
            'backend_time_ratio_binary64': repr(backend_time_ratio),
            'backend_target_delta_samples': str(Fraction(natural_frames) - Fraction(input_frames, 1) / speed),
            'natural_output_samples': natural_frames,
            'video_slot_samples': planned_frames,
            'tail_adjustment_samples': tail_adjustment,
            'tail_policy': 'reported effective-source trim; only post-selection tail silence padding or <=2 sample rounding trim',
        },
        'clock_policy': '48kHz source/video slot round-half-even; backend natural output std::round; bounded and reported slot tail adjustment',
        'source_audio_clock': clock,
        'source_assurance': clock['source_time_precision'],
        'ordinary_coarse_playback_is_not_sample_precision': clock['source_time_precision'] != 'SAMPLE_RESOLVING',
        'stage_timeout_seconds': timeout,
        'required_scratch_disk_bytes': required_disk,
    }
    write_json(directory / f'clip-{index}-rubberband-receipt.json', evidence)
    return target, 2, evidence


def render(plan, directory, tools, audio_backend=None, source_consumption=None):
    from source_binding import consumption_session

    require(isinstance(plan, dict) and isinstance(plan.get('sources'), dict), 'SOURCES_REQUIRED')
    with consumption_session(list(plan['sources'].values()), source_consumption, directory, tools) as (_, bound_tools):
        result = _render_bound(plan, directory, bound_tools, audio_backend)
    binding_path = directory / 'source-binding.json'
    evidence = json.loads(binding_path.read_text(encoding='utf-8'))
    result['source_consumption'] = {
        'schema': evidence['schema'],
        'selection': evidence['selection'],
        'status': evidence['status'],
        'adoptable': evidence['adoptable'],
        'binding': {'path': str(binding_path), 'sha256': sha256(binding_path)},
    }
    return result


def timeline_render(request, directory, tools):
    exact_keys(request, ['operation', 'plan', 'audio_backend', 'source_consumption'], ['operation', 'plan'])
    return render(request['plan'], directory, tools, request.get('audio_backend'), request.get('source_consumption'))


def _video_seek(media, start):
    """Input options that start decoding a clip's picture shortly before it instead of at the file's start.

    The demuxer goes to the keyframe before the seek point and ``trim`` still selects by the source's own
    timestamps, so the frames are the same. Only containers with an index are sought in: MPEG-TS and others
    can land after the point and lose frames.
    """
    names = str(media['media'].get('format', {}).get('format_name', '')).split(',')
    point = start - _SEEK_MARGIN_SECONDS
    if point <= 0 or not {'mp4', 'matroska'} & set(names):
        return []
    return ['-seek_timestamp', '1', '-noaccurate_seek', '-ss', f'{point:.6f}']


def _render_bound(plan, directory, tools, audio_backend=None):
    normalized = normalize_plan(plan, tools)
    need_dsp = any(
        Fraction(c['speed']) != 1
        and 'selected_audio_clock' in c
        and audio_intersection(c['selected_audio_clock'], c['start'], c['effective_source_end'], playback=True)
        for c in normalized['clips']
    )
    backend = selected_audio_backend(audio_backend, directory, need_dsp=need_dsp)
    if not isinstance(audio_backend, dict) or 'stage_timeout_seconds' not in audio_backend:
        backend['stage_timeout_seconds'] = max(300, min(7200, math.ceil(normalized['duration'] * 2)))
    backend['stage_budget_policy'] = (
        'explicit per-stage upper limit'
        if isinstance(audio_backend, dict) and 'stage_timeout_seconds' in audio_backend
        else 'automatic per-stage max300 through7200 based on output duration'
    )
    write_json(directory / 'normalized-plan.json', normalized)
    args, filters, labels, bridge_budgets, backend_receipts = ['-copyts'], [], [], [], []
    width, height, fps = normalized['width'], normalized['height'], normalized['fps']
    next_input_index = 0
    audio_branches = {}  # source ID -> labels of the clips that use its sound
    for i, clip in enumerate(normalized['clips']):
        media = normalized['sources'][clip['source_id']]
        source_input_index = next_input_index
        args += [*_video_seek(media, clip['start']), '-i', media['path']]
        next_input_index += 1
        a, b, length = clip['start'], clip['end'], clip['frames'] / float(Fraction(fps))
        speed = float(Fraction(clip['speed']))
        observed_frame = Fraction(clip['selected_video_clock']['max_observed_frame_duration'])
        bridge_frames = math.ceil(observed_frame * Fraction(fps) / Fraction(clip['speed'])) + 1
        require(bridge_frames <= 120, 'SOURCE_FRAME_QUANTIZATION_UNSUPPORTED')
        bridge_budgets.append(bridge_frames)
        video_clock = f'(PTS-{a}/TB)/{speed}'
        audio_tempo = '' if speed == 1 else f'atempo={speed},'
        geometry = (
            f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2'
            if normalized['fit'] == 'contain'
            else f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}'
        )
        # Bridge only the observed source-frame presentation duration after
        # speed mapping, plus one rounding frame. It never expands source or
        # evidence coverage; exact count is checked after decoding below.
        filters.append(
            f'[{source_input_index}:v:0]trim=start={a}:end={b},setpts={video_clock},{geometry},setsar=1,fps={fps},'
            f'tpad=stop_mode=clone:stop={bridge_frames},trim=end_frame={clip["frames"]},'
            f'setpts=N/({fps}*TB),format=yuv420p[v{i}]'
        )
        if 'selected_audio_clock' in clip and audio_intersection(
            clip['selected_audio_clock'], a, clip['effective_source_end'], playback=True
        ):
            if backend['kind'] in ('rubberband-r3-v4', 'rubberband-r3-stream-v5') and Fraction(clip['speed']) != 1:
                stretched, channels, evidence = prepare_rubberband_audio(
                    clip,
                    media,
                    directory,
                    tools,
                    backend['helper'],
                    i,
                    fps,
                    timeout=backend['stage_timeout_seconds'],
                    streaming=backend['kind'] == 'rubberband-r3-stream-v5',
                )
                backend_receipts.append(evidence)
                raw_input_index = next_input_index
                args += ['-f', 'f32le', '-ar', '48000', '-ac', str(channels), '-i', str(stretched)]
                next_input_index += 1
                filters.append(
                    f'[{raw_input_index}:a:0]atrim=end_sample={evidence["target_pcm"]["frames"]},'
                    f'asetpts=PTS-STARTPTS[a{i}]'
                )
            else:
                branch = f'[s{i}]'
                audio_branches.setdefault(clip['source_id'], []).append(branch)
                filters.append(
                    f'{branch}atrim=start={a}:end={b},asetpts=(PTS-{a}/TB)/{speed},'
                    f'{audio_tempo}aresample=48000:async=1:first_pts=0,'
                    f'aformat=sample_fmts=fltp:channel_layouts=stereo,volume={"0" if clip.get("mute") else str(clip["gain_db"]) + "dB"},'
                    f'apad,atrim=duration={length}[a{i}]'
                )
        else:
            filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={length}[a{i}]')
        labels.append(f'[v{i}][a{i}]')
    for source_id, branches in audio_branches.items():
        # Sound is decoded once per source and from its beginning: after a seek most decoders and
        # millisecond containers give slightly different samples.
        args += ['-vn', '-i', normalized['sources'][source_id]['path']]
        filters.append(f'[{next_input_index}:a:0]asplit={len(branches)}' + ''.join(branches))
        next_input_index += 1
    filters.append(''.join(labels) + f'concat=n={len(labels)}:v=1:a=1[outv][outa]')
    output = directory / 'preview.mp4'
    for evidence in backend_receipts:
        require(
            sha256(evidence['target_pcm']['path']) == evidence['target_pcm']['sha256'],
            'RUBBERBAND_TARGET_PCM_IDENTITY_CHANGED',
        )
    tools.ff(
        args
        + [
            '-filter_complex',
            ';'.join(filters),
            '-map',
            '[outv]',
            '-map',
            '[outa]',
            '-map_chapters',
            '-1',
            '-r',
            fps,
            '-fps_mode',
            'cfr',
            '-c:v',
            'libx264',
            '-crf',
            '18',
            '-preset',
            'medium',
            '-c:a',
            'aac',
            '-b:a',
            '192k',
            '-movflags',
            '+faststart',
            str(output),
        ],
        timeout=backend['stage_timeout_seconds'],
    )
    for evidence in backend_receipts:
        require(
            sha256(evidence['source_pcm']['path']) == evidence['source_pcm']['sha256'],
            'RUBBERBAND_SOURCE_PCM_IDENTITY_CHANGED',
        )
        require(
            sha256(evidence['output_pcm']['path']) == evidence['output_pcm']['sha256'],
            'RUBBERBAND_OUTPUT_PCM_IDENTITY_CHANGED',
        )
        require(
            sha256(evidence['target_pcm']['path']) == evidence['target_pcm']['sha256'],
            'RUBBERBAND_TARGET_PCM_IDENTITY_CHANGED',
        )
        require(
            sha256(evidence['helper']['path']) == evidence['helper']['sha256'], 'RUBBERBAND_HELPER_IDENTITY_CHANGED'
        )
    if backend['kind'] == 'rubberband-r3-v4' and backend['helper'] is not None:
        require(sha256(backend['helper']['path']) == backend['helper']['sha256'], 'RUBBERBAND_HELPER_IDENTITY_CHANGED')
    media = tools.probe(output)
    # concat exposes a microsecond time base. Without an explicit output clock,
    # MP4 can mark the last encoded packet discardable while audio still makes
    # the container duration look correct. Count decoded frames, not nb_frames.
    counted = json.loads(
        exec_tool(
            [
                tools.binary('ffprobe'),
                '-v',
                'error',
                '-threads',
                '0',
                '-select_streams',
                'v:0',
                '-count_frames',
                '-show_entries',
                'stream=nb_read_frames,avg_frame_rate',
                '-of',
                'json',
                str(output),
            ],
            timeout=backend['stage_timeout_seconds'],
        ).stdout
    )
    stream = counted.get('streams', [{}])[0]
    require(str(stream.get('nb_read_frames')) == str(normalized['total_frames']), 'RENDER_FRAME_COUNT_MISMATCH')
    require(
        stream.get('avg_frame_rate') is not None and frame_rate(stream['avg_frame_rate']) == Fraction(fps),
        'RENDER_FRAME_RATE_MISMATCH',
    )
    require(
        abs(media['duration'] - normalized['duration']) <= max(0.1, 2 / float(Fraction(fps))),
        'RENDER_DURATION_MISMATCH',
    )
    return {
        'media': media,
        'normalized_plan': 'normalized-plan.json',
        'decoded_frames': int(stream['nb_read_frames']),
        'verified_fps': stream['avg_frame_rate'],
        'quantization_bridge_frame_budgets': bridge_budgets,
        'verification_scope': 'technical render only; semantic/visual/listening review not performed',
        'source_audio_evidence': 'NOT_GRANTED_BY_RENDER',
        'creative_status': 'UNVERIFIED',
        'audio_speed_policy': (
            'Rubber Band R3 two-pass streaming f32; ordinary source assurance disclosed; listening not verified'
            if backend_receipts and backend['kind'] == 'rubberband-r3-stream-v5'
            else 'Rubber Band R3 v4 f32; listening not verified'
            if backend_receipts
            else 'FFmpeg atempo explicitly selected; listening not verified'
            if need_dsp and backend['kind'] == 'ffmpeg-atempo'
            else 'identity or silence; no pitch/time DSP'
        ),
        'audio_backend': backend,
        'audio_backend_receipts': backend_receipts,
    }


def patch_plan(request, directory, tools):
    exact_keys(
        request,
        ['operation', 'plan', 'expected_revision', 'allowed_clip_ids', 'changes'],
        ['operation', 'plan', 'expected_revision', 'allowed_clip_ids', 'changes'],
    )
    plan = request['plan']
    require(fingerprint(plan) == request['expected_revision'], 'REVISION_CONFLICT')
    normalize_plan(plan, tools)
    require(
        isinstance(request['allowed_clip_ids'], list) and all(isinstance(x, str) for x in request['allowed_clip_ids']),
        'ALLOWED_CLIPS_REQUIRED',
    )
    require(isinstance(request['changes'], list) and request['changes'], 'CHANGES_REQUIRED')
    updated = copy.deepcopy(plan)
    clips = {x['id']: x for x in updated['clips']}
    require(set(request['allowed_clip_ids']) <= set(clips), 'ALLOWED_CLIP_UNKNOWN')
    for change in request['changes']:
        exact_keys(change, ['clip_id', 'set'], ['clip_id', 'set'])
        require(change['clip_id'] in request['allowed_clip_ids'], 'FROZEN_CLIP')
        exact_keys(change['set'], ['start', 'end', 'gain_db', 'speed'])
        require(bool(change['set']), 'EMPTY_CHANGE')
        clips[change['clip_id']].update(change['set'])
    normalize_plan(updated, tools)
    changed = [a['id'] for a, b in zip(plan['clips'], updated['clips'], strict=True) if a != b]
    write_json(directory / 'execution-plan.json', updated)
    return {
        'previous_revision': fingerprint(plan),
        'revision': fingerprint(updated),
        'changed_clip_ids': changed,
        'unchanged_clips': [x['id'] for x in plan['clips'] if x['id'] not in changed],
        'timeline_positions_may_shift': any(set(x['set']) & {'start', 'end', 'speed'} for x in request['changes']),
        'invalidated': ['normalized-plan', 'captions', 'render', 'qc'] if changed else [],
    }
