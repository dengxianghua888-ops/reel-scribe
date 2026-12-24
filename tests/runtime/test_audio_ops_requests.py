"""audio-extract and audio-envelope through the shared runtime, on a synthetic 440 Hz tone.

Sample counts, formats and fade positions are checked against the declared
request. Nothing here judges how the audio sounds.
"""

import array
import wave

import pytest

import synthetic_media as sm


@pytest.fixture(scope='module')
def media(tmp_path_factory):
    folder = tmp_path_factory.mktemp('audio')
    return {
        'tone': sm.ref(sm.colour_video(folder / 'tone.mkv', 2, audio='sine')),
        'mute': sm.ref(sm.colour_video(folder / 'mute.mkv', 2)),
    }


@pytest.fixture
def run(tmp_path):
    return sm.Runner(tmp_path, sm.tools())


def samples(path):
    with wave.open(str(path), 'rb') as handle:
        frames = array.array('h', handle.readframes(handle.getnframes()))
        return handle.getframerate(), handle.getnchannels(), frames


def extract(media, **change):
    request = {
        'operation': 'audio-extract',
        'source': media['tone'],
        'start': 0.5,
        'end': 1.5,
        'sample_rate': 16000,
        'channels': 1,
    }
    request.update(change)
    return request


def test_extract_writes_exactly_the_requested_samples(media, run):
    result = run.ok(extract(media))
    assert result['samples'] == 16000 and (result['source_start'], result['source_end']) == (0.5, 1.5)
    rate, channels, frames = samples(run.folder / ('run-%03d' % run.count) / 'audio.wav')
    assert (rate, channels, len(frames)) == (16000, 1, 16000)
    assert max(abs(x) for x in frames) > 1000
    assert result['source_audio_evidence'] == 'NOT_GRANTED_BY_EXTRACTION'


@pytest.mark.parametrize(
    'change, code',
    [
        ({'sample_rate': 22050}, 'SAMPLE_RATE_UNSUPPORTED'),
        ({'channels': 6}, 'CHANNELS_UNSUPPORTED'),
        ({'end': 2.5}, 'SOURCE_RANGE_INVALID'),
    ],
)
def test_extract_rejections(media, run, change, code):
    run.fails(extract(media, **change), code)


def test_extract_needs_an_audio_stream(media, run):
    run.fails(extract(media, source=media['mute']), 'NO_AUDIO')


def envelope(media, **change):
    request = {
        'operation': 'audio-envelope',
        'source': media['tone'],
        'start': 0,
        'end': 1,
        'sample_rate': 48000,
        'channels': 2,
        'gain_db': -6,
        'fade_in': 0.1,
        'fade_out': 0.2,
        'curve': 'tri',
    }
    request.update(change)
    return request


def test_envelope_applies_declared_fades_at_sample_boundaries(media, run):
    result = run.ok(envelope(media))
    assert (result['samples'], result['fade_in_samples'], result['fade_out_samples']) == (48000, 4800, 9600)
    rate, channels, frames = samples(result['audio']['path'])
    assert (rate, channels, len(frames)) == (48000, 2, 96000)
    peak = lambda a, b: max(abs(x) for x in frames[2 * a : 2 * b])
    assert peak(0, 48) < peak(20000, 24000) / 10  # starts near silence
    assert peak(47950, 48000) < peak(20000, 24000) / 10  # ends near silence
    assert result['duration_quantization_seconds'] == 0
    assert result['source_audio_evidence'] == 'NOT_GRANTED_BY_ENVELOPE'


@pytest.mark.parametrize(
    'change, code',
    [
        ({'fade_in': 0.6, 'fade_out': 0.6}, 'FADES_EXCEED_INTERVAL'),
        ({'curve': 'exp'}, 'FADE_CURVE_UNSUPPORTED'),
        ({'gain_db': 30}, 'GAIN_OUT_OF_RANGE'),
        ({'sample_rate': 8000}, 'SAMPLE_RATE_INVALID'),
        ({'fade_in': 0.00001}, 'SUBSAMPLE_FADE'),
    ],
)
def test_envelope_rejections(media, run, change, code):
    run.fails(envelope(media, **change), code)
