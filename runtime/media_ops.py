"""Single-source media operations: inspect, frame and audio extraction, technical QC, mix and local TTS.

Imports only kernel modules at module level.
"""

import re
import shutil
import wave
from fractions import Fraction

from contract_core import exact_keys, number, require, sha256, source, span, write_json
from process_core import exec_tool
from media_tools import audio_intersection, windowed_mix_clock


EXTRACT_SAMPLE_RATES = (16000, 24000, 44100, 48000)


def media_inspect(request, directory, tools):
    exact_keys(request, ['operation', 'source'], ['operation', 'source'])
    asset = source(request['source'], hash_required=False)
    return {'asset': asset, 'media': tools.probe(asset['path'])}


def frame_extract(request, directory, tools):
    exact_keys(request, ['operation', 'source', 'times'], ['operation', 'source', 'times'])
    asset = source(request['source'])
    media = tools.probe(asset['path'])
    require(isinstance(request['times'], list) and request['times'], 'TIMES_REQUIRED')
    for i, t in enumerate(request['times']):
        t = number(t, 'time', 0)
        require(t < media['duration'], 'FRAME_TIME_OUT_OF_RANGE')
        output = directory / f'frame-{i:04}.png'
        tools.ff(['-ss', str(t), '-i', asset['path'], '-frames:v', '1', str(output)])
        require(output.is_file(), 'FRAME_NOT_PRODUCED')
    return {
        'source': asset,
        'requested_times': request['times'],
        'time_precision': 'decoder-selected frame at or after requested timestamp',
    }


def audio_extract(request, directory, tools):
    exact_keys(
        request,
        ['operation', 'source', 'start', 'end', 'sample_rate', 'channels'],
        ['operation', 'source', 'start', 'end', 'sample_rate', 'channels'],
    )
    asset = source(request['source'])
    media = tools.probe(asset['path'])
    require(any(s['codec_type'] == 'audio' for s in media['streams']), 'NO_AUDIO')
    a, b = span(request['start'], request['end'], media['duration'])
    audio_clock = windowed_mix_clock(tools, asset['path'], media, b, kind='audio', start=a, playback=True)
    audio_intersection(audio_clock, a, b, require_full=True, playback=True)
    require(
        type(request['sample_rate']) is int and request['sample_rate'] in EXTRACT_SAMPLE_RATES,
        'SAMPLE_RATE_UNSUPPORTED',
    )
    require(type(request['channels']) is int and request['channels'] in [1, 2], 'CHANNELS_UNSUPPORTED')
    output = directory / 'audio.wav'
    filters = f'atrim=start={a}:end={b},asetpts=PTS-{a}/TB,aresample={request["sample_rate"]}:async=1:first_pts=0,atrim=duration={b - a}'
    tools.ff(
        [
            '-copyts',
            '-i',
            asset['path'],
            '-map',
            '0:a:0',
            '-af',
            filters,
            '-ac',
            str(request['channels']),
            '-c:a',
            'pcm_s16le',
            str(output),
        ]
    )
    with wave.open(str(output), 'rb') as wav:
        samples = wav.getnframes()
    require(samples == round((b - a) * request['sample_rate']), 'AUDIO_COVERAGE_INCOMPLETE')
    return {
        'source': asset,
        'source_start': a,
        'source_end': b,
        'selected_audio_clock': audio_clock,
        'samples': samples,
        'source_audio_evidence': 'NOT_GRANTED_BY_EXTRACTION',
    }


def media_qc(request, directory, tools):
    exact_keys(request, ['operation', 'source', 'expected'], ['operation', 'source', 'expected'])
    asset = source(request['source'])
    media = tools.probe(asset['path'])
    expected = request['expected']
    exact_keys(
        expected,
        ['duration', 'duration_tolerance', 'width', 'height', 'audio_required'],
        ['duration', 'duration_tolerance', 'width', 'height', 'audio_required'],
    )
    tolerance = number(expected['duration_tolerance'], 'duration_tolerance', 0)
    number(expected['duration'], 'duration', 0)
    require(type(expected['audio_required']) is bool, 'AUDIO_REQUIRED_BOOLEAN')
    video = next((s for s in media['streams'] if s['codec_type'] == 'video'), {})
    checks = {
        'duration': abs(media['duration'] - expected['duration']) <= tolerance,
        'width': video.get('width') == expected['width'],
        'height': video.get('height') == expected['height'],
        'audio': not expected['audio_required'] or any(s['codec_type'] == 'audio' for s in media['streams']),
    }
    tools.ff(['-i', asset['path'], '-f', 'null', '-'])
    checks['decode'] = True
    write_json(
        directory / 'technical-qc.json',
        {
            'source': asset,
            'checks': checks,
            'technical_status': 'PASSED' if all(checks.values()) else 'FAILED',
            'content_review': 'NOT_RUN',
            'visual_review': 'NOT_RUN',
            'listening_review': 'NOT_RUN',
        },
    )
    require(all(checks.values()), 'TECHNICAL_QC_FAILED: ' + ','.join(k for k, v in checks.items() if not v))
    return {
        'source': asset,
        'checks': checks,
        'delivery_status': 'DEGRADED',
        'reason': 'Technical checks only; no content, final picture or listening review',
    }


def audio_mix(request, directory, tools):
    exact_keys(
        request,
        ['operation', 'source', 'base_gain_db', 'base_gain_windows', 'tracks'],
        ['operation', 'source', 'base_gain_db', 'tracks'],
    )
    asset = source(request['source'])
    media = tools.probe(asset['path'])
    require(any(s['codec_type'] == 'video' for s in media['streams']), 'VIDEO_STREAM_REQUIRED')
    picture_clock = windowed_mix_clock(tools, asset['path'], media, media['duration'], kind='video')
    require(
        len(picture_clock['playback_intervals']) == 1 and Fraction(picture_clock['playback_intervals'][0][0]) == 0,
        'BASE_PICTURE_CLOCK_UNVERIFIED',
    )
    picture_duration = float(Fraction(picture_clock['playback_intervals'][0][1]))
    gain = number(request['base_gain_db'], 'base_gain_db')
    require(-120 <= gain <= 24, 'GAIN_OUT_OF_RANGE')
    require(isinstance(request['tracks'], list) and request['tracks'], 'AUDIO_TRACKS_REQUIRED')
    args = ['-copyts', '-i', asset['path']]
    filters, labels, used = [], [], []
    windows = request.get('base_gain_windows', [])
    require(isinstance(windows, list), 'GAIN_WINDOWS_ARRAY_REQUIRED')
    gain_filter = f'volume={gain}dB'
    previous_end = 0
    for window in windows:
        exact_keys(window, ['start', 'end', 'gain_db'], ['start', 'end', 'gain_db'])
        a, b = span(window['start'], window['end'], picture_duration)
        require(a >= previous_end, 'OVERLAPPING_GAIN_WINDOWS')
        previous_end = b
        window_gain = number(window['gain_db'], 'window_gain_db')
        require(-120 <= window_gain <= 24, 'GAIN_OUT_OF_RANGE')
        # Absolute desired gain in each explicitly selected window, relative to the base setting.
        gain_filter += f",volume={window_gain - gain}dB:enable='gte(t,{a})*lt(t,{b})'"
    base_clock = None
    if any(s['codec_type'] == 'audio' for s in media['streams']):
        base_clock = windowed_mix_clock(tools, asset['path'], media, picture_duration, kind='audio', playback=True)
        audio_intersection(base_clock, 0, picture_duration, playback=True)
        filters.append(
            f'[0:a:0]asetpts=PTS,aresample=48000:async=1:first_pts=0,'
            f'aformat=sample_fmts=fltp:channel_layouts=stereo,{gain_filter},'
            f'apad,atrim=duration={picture_duration}[base]'
        )
    else:
        filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={picture_duration}[base]')
    labels.append('[base]')
    for i, track in enumerate(request['tracks'], 1):
        exact_keys(
            track,
            ['source', 'start', 'end', 'output_start', 'gain_db', 'envelope'],
            ['source', 'start', 'end', 'output_start', 'gain_db'],
        )
        ref = source(track['source'])
        info = tools.probe(ref['path'])
        require(any(s['codec_type'] == 'audio' for s in info['streams']), 'TRACK_AUDIO_REQUIRED')
        a, b = span(track['start'], track['end'], info['duration'])
        track_clock = windowed_mix_clock(tools, ref['path'], info, b, kind='audio', start=a, playback=True)
        audio_intersection(track_clock, a, b, require_full=True, playback=True)
        output_start = number(track['output_start'], 'output_start', 0)
        require(output_start + b - a <= picture_duration + 0.000001, 'AUDIO_EXCEEDS_PICTURE')
        volume = number(track['gain_db'], 'gain_db')
        require(-120 <= volume <= 24, 'GAIN_OUT_OF_RANGE')
        samples = round(output_start * 48000)
        envelope_filter = ''
        if 'envelope' in track:
            from audio_ops import validate_work_envelope, work_envelope_filters, envelope_sample_count

            envelope_sample_count(a)
            envelope_sample_count(b)
            samples = envelope_sample_count(output_start)
            count = validate_work_envelope(
                track['envelope'], Fraction(envelope_sample_count(b) - envelope_sample_count(a), 48000)
            )
            audio_intersection(track_clock, a, b, require_full=True, require_precise=True)
            checked = directory / f'envelope-source-{i}.f32'
            tools.ff(
                [
                    '-copyts',
                    '-i',
                    ref['path'],
                    '-map',
                    '0:a:0',
                    '-af',
                    f'atrim=start={a}:end={b},asetpts=PTS-STARTPTS,aresample=48000',
                    '-ar',
                    '48000',
                    '-ac',
                    '2',
                    '-c:a',
                    'pcm_f32le',
                    '-f',
                    'f32le',
                    str(checked),
                ]
            )
            require(checked.stat().st_size == count * 8, 'ENVELOPE_AUDIO_COVERAGE_INCOMPLETE')
            envelope_filter = work_envelope_filters(track['envelope'], count)
        args += (
            ['-f', 'f32le', '-ar', '48000', '-ac', '2', '-i', str(checked)]
            if 'envelope' in track
            else ['-i', ref['path']]
        )
        if 'envelope' in track:
            filters.append(
                f'[{i}:a:0]asetpts=PTS-STARTPTS,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={volume}dB{envelope_filter},adelay={samples}S:all=1[t{i}]'
            )
        else:
            filters.append(
                f'[{i}:a:0]atrim=start={a}:end={b},asetpts=PTS-{a}/TB,aresample=48000:async=1:first_pts=0,'
                f'aformat=sample_fmts=fltp:channel_layouts=stereo,volume={volume}dB{envelope_filter},adelay={samples}S:all=1[t{i}]'
            )
        labels.append(f'[t{i}]')
        used.append(
            {
                'source': ref,
                'start': a,
                'end': b,
                'output_start_samples': samples,
                'gain_db': volume,
                'audio_clock_basis': track_clock.get('playback_basis', {'status': 'OBSERVED_ONLY'}),
            }
        )
        if 'envelope' in track:
            used[-1].update(
                envelope=dict(track['envelope']),
                envelope_pcm={
                    'path': str(checked),
                    'sha256': sha256(checked),
                    'samples': count,
                    'sample_rate': 48000,
                    'format': 'pcm_f32le',
                    'padding': False,
                },
            )
    filters.append(''.join(labels) + f'amix=inputs={len(labels)}:duration=first:dropout_transition=0:normalize=0[mix]')
    # Copy the picture from its own input instance: when the copied picture and the filtered
    # base audio share one demuxer, FFmpeg 6.1 stops the AAC encoder early and drops the tail.
    picture_input = len(request['tracks']) + 1
    tools.ff(
        args
        + [
            '-i',
            asset['path'],
            '-filter_complex',
            ';'.join(filters),
            '-map',
            f'{picture_input}:v:0',
            '-map',
            '[mix]',
            '-c:v',
            'copy',
            '-c:a',
            'aac',
            '-b:a',
            '192k',
            str(directory / 'mixed.mp4'),
        ]
    )
    return {
        'source': asset,
        'tracks': used,
        'base_gain_windows': windows,
        'picture_clock': picture_clock,
        'base_audio_clock_basis': base_clock.get('playback_basis') if base_clock is not None else None,
        'source_audio_evidence': 'NOT_GRANTED_BY_MIX',
        'gain_window_precision': 'FFmpeg audio frame boundaries',
        'automatic_ducking': False,
        'automatic_limiter': False,
        'audio_review': 'NOT_RUN',
        'note': 'Gains and overlap are caller decisions; no automatic peak or loudness correction',
    }


def tts_macos(request, directory, tools):
    exact_keys(request, ['operation', 'text', 'voice', 'rate'], ['operation', 'text', 'voice', 'rate'])
    text = request['text']
    voice = request['voice']
    rate = request['rate']
    require(isinstance(text, str) and bool(text.strip()), 'TTS_TEXT_REQUIRED')
    require('[[' not in text and ']]' not in text, 'EMBEDDED_SPEECH_COMMANDS_UNSUPPORTED')
    require(type(rate) is int and 80 <= rate <= 400, 'TTS_RATE_OUT_OF_RANGE')
    binary = shutil.which('say')
    require(binary is not None, 'DEPENDENCY_UNAVAILABLE: macOS say')
    inventory = exec_tool([binary, '-v', '?']).stdout
    voices = {m.group(1).strip() for line in inventory.splitlines() if (m := re.match(r'^(.*?)\s{2,}\S+\s*#', line))}
    require(voice in voices, 'VOICE_NOT_INSTALLED')
    (directory / 'narration.txt').write_text(text, encoding='utf-8')
    exec_tool(
        [
            binary,
            '-v',
            voice,
            '-r',
            str(rate),
            '-f',
            str(directory / 'narration.txt'),
            '-o',
            str(directory / 'speech.aiff'),
        ]
    )
    tools.ff(
        [
            '-i',
            str(directory / 'speech.aiff'),
            '-ar',
            '48000',
            '-ac',
            '1',
            '-c:a',
            'pcm_s16le',
            str(directory / 'speech.wav'),
        ]
    )
    info = tools.probe(directory / 'speech.wav')
    return {
        'provider': 'macos-say',
        'provider_binary': binary,
        'provider_sha256': sha256(binary),
        'voice': voice,
        'rate': rate,
        'actual_duration': info['duration'],
        'word_alignment': 'UNAVAILABLE',
        'listening_review': 'NOT_RUN',
        'text_sha256': sha256(directory / 'narration.txt'),
        'note': 'Explicit local system voice provider; no claim of cinematic voice quality or word timestamps',
    }
