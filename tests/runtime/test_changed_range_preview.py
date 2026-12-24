"""Changed-range preview: frame numbers are read back from the pixels of real synthetic renders.

Every source frame carries its own number as black and white blocks, so the excerpt, the full candidate
render and the current Work's render can be compared frame by frame. No creative or listening claim.
"""

import array
import copy
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synthetic_media as sm
import change_preview
import editing_runtime as rt

W, H, BLOCK = 96, 64, 16


def numbered_video(path, frames, rate, tone=440):
    """Twelve blocks spell the frame number; the lower half stays grey for captions."""
    picture = bytearray()
    for index in range(frames):
        for row in range(2):
            line = b''.join(bytes([235 if index >> (row * 6 + b) & 1 else 16]) * BLOCK for b in range(6))
            picture += line * BLOCK
        picture += bytes([128]) * (W * (H - 2 * BLOCK))
    tags = ['-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv']
    seconds = float(frames / Fraction(rate))
    command = [sm.tools().binary('ffmpeg'), '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray']
    command += ['-s', f'{W}x{H}', '-r', rate, '-i', '-', '-f', 'lavfi']
    command += ['-i', f'sine=frequency={tone}:sample_rate=48000:duration={seconds}', '-c:v', 'libx264', '-crf', '10']
    command += ['-pix_fmt', 'yuv420p', '-g', '12', '-c:a', 'pcm_s16le', '-shortest', *tags, str(path)]
    subprocess.run(command, input=bytes(picture), check=True, timeout=60)
    return Path(path)


def decoded(path):
    raw = subprocess.check_output(
        [sm.tools().binary('ffmpeg'), '-v', 'error', '-i', str(path), '-f', 'rawvideo', '-pix_fmt', 'gray', '-']
    )
    return [raw[i : i + W * H] for i in range(0, len(raw), W * H)]


def number_of(frame):
    centre = [((b // 6) * BLOCK + 8) * W + (b % 6) * BLOCK + 8 for b in range(12)]
    return sum((frame[at] > 126) << b for b, at in enumerate(centre))


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def captioned(frame):
    lower = frame[W * (2 * BLOCK + 2) :]
    return max(lower) - min(lower) > 60


def samples(path):
    raw = subprocess.check_output(
        [sm.tools().binary('ffmpeg'), '-v', 'error', '-i', str(path), '-ac', '1', '-ar', '48000', '-f', 's16le', '-']
    )
    return array.array('h', raw)


def clip(clip_id, source_id, start, end, **extra):
    return {'id': clip_id, 'source_id': source_id, 'start': start, 'end': end, 'gain_db': -6, **extra}


def work(sources, clips, fps='30', **extra):
    return {
        'schema': 'work-document/1',
        'plan': {
            'schema': 'execution-plan/1',
            'fps': fps,
            'width': W,
            'height': H,
            'fit': 'contain',
            'sources': {name: sm.ref(path) for name, path in sources.items()},
            'clips': clips,
        },
        'captions': {},
        'caption_style': None,
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {},
        **extra,
    }


def scope_for(base, candidate):
    def ids(field):
        return sorted(set(base.get(field, {})) | set(candidate.get(field, {})))

    return {
        'clip_ids': list(dict.fromkeys(c['id'] for d in (base, candidate) for c in d['plan']['clips'])),
        'source_ids': [],
        'caption_ids': ids('captions'),
        'audio_ids': ids('audio_tracks'),
        'visual_ids': ids('visual_layers'),
        'grade_ids': sorted({g for d in (base, candidate) for g in d.get('color', {}).get('grades', {})}),
        'color_texture': True,
        'style_keys': [],
        'note_keys': [],
        'output_fields': [],
        'caption_style': True,
        'freeze_positions': [],
        'freeze_duration': False,
    }


class Case:
    def __init__(self, root, base, candidate):
        self.root, self.tools, self.base, self.candidate = root, sm.tools(), base, candidate
        init = self.run(
            'init',
            operation='work-version',
            action='init',
            work_id='numbered',
            document=base,
            message='synthetic',
            author='agent',
        )
        assert init['status'] == 'SUCCEEDED', init.get('error')
        self.version = init['result']['version']
        bundle = {
            'schema': 'work-candidate/1',
            'base_version': self.version,
            'base_document_sha256': init['result']['document_sha256'],
            'document': candidate,
            'scope': scope_for(base, candidate),
        }
        self.ref = sm.write_json(root / 'candidate.json', bundle)

    def run(self, name, **request):
        return rt.run({'store': str(self.root / 'work.sqlite'), **request}, self.root / name, self.tools)

    def render(self, name, **extra):
        backend = {'kind': 'ffmpeg-atempo'}
        return self.run(name, operation='work-render', expected_version=self.version, audio_backend=backend, **extra)

    def excerpt(self, margin=3, sound=False, name='excerpt'):
        spec = {'margin_frames': margin, 'include_sound': sound}
        return self.render(name, preview_candidate=self.ref, preview_range=spec)

    def compare(self, **options):
        """Render all three; every excerpt frame repeats the full candidate, every kept frame the current Work."""
        receipts = [self.render('base'), self.render('full', preview_candidate=self.ref), self.excerpt(**options)]
        for receipt in receipts:
            assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
        base, full, part = (decoded(r['result']['video']['path']) for r in receipts)
        report = receipts[2]['result']['changed_range']
        assert len(part) == report['excerpt_frames'] and len(full) == report['candidate_frames']

        def same(a, b):
            assert (number_of(a), captioned(a)) == (number_of(b), captioned(b))

        covered = set()
        for s in report['segments']:
            for k in range(s['excerpt_end_frame'] - s['excerpt_start_frame']):
                same(part[s['excerpt_start_frame'] + k], full[s['candidate_start_frame'] + k])
                covered.add(s['candidate_start_frame'] + k)
        for r in report['unchanged']:
            for k in range(r['candidate_end_frame'] - r['candidate_start_frame']):
                same(full[r['candidate_start_frame'] + k], base[r['base_start_frame'] + k])
                covered.add(r['candidate_start_frame'] + k)
        assert covered == set(range(len(full)))
        return receipts, report


@pytest.fixture(scope='module')
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp('numbered')
    return {
        'a': numbered_video(root / 'a.mov', 180, '30', 440),
        'b': numbered_video(root / 'b.mkv', 180, '30', 660),  # Matroska rounds timestamps to milliseconds
        'film': numbered_video(root / 'film.mkv', 144, '24000/1001', 550),
    }


def style(font):
    return {
        'font': sm.ref(font),
        'font_family': 'Noto Sans CJK SC',
        'font_size': 18,
        'margin_v': 6,
        'color_rgb': 'FFFFFF',
    }


def test_a_trimmed_shot_shows_only_the_new_cut(tmp_path, media):
    base = work(media, [clip('one', 'a', 0, 2), clip('two', 'b', 0, 2), clip('three', 'a', 3, 5)])
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][1]['end'] = 1
    case = Case(tmp_path, base, candidate)
    (_, full, part), report = case.compare(margin=5)
    assert report['segments'] == [
        {
            'excerpt_start_frame': 0,
            'excerpt_end_frame': 12,
            'candidate_start_frame': 84,
            'candidate_end_frame': 96,
            'changed_start_frame': 89,
            'changed_end_frame': 91,
            'reasons': ['cut'],
            'clip_ids': ['two', 'three'],
        }
    ]
    result = part['result']
    assert result['preview_status'] == 'CHANGED_RANGE_PREVIEW_NOT_COMMITTED'
    assert result['candidate_document_sha256'] == full['result']['document_sha256']
    assert result['document_sha256'] == report['excerpt_document_sha256'] != result['candidate_document_sha256']
    assert result['adoption_authorized_by_preview'] is False and 'render_reuse' not in result
    head = case.run('read', operation='work-version', action='read')
    assert head['result']['version'] == case.version


def test_captions_and_a_retimed_film_rate_source_stay_frame_exact(tmp_path, media, cjk_font):
    captions = {
        'first': {'clip_id': 'one', 'start': 0.1, 'end': 0.6, 'text': '第一句'},
        'second': {'clip_id': 'two', 'start': 0.2, 'end': 0.9, 'text': '第二句'},
    }
    clips = [clip('one', 'film', 0.3137, 2.1, speed='5/4'), clip('two', 'b', 0.04, 1.6), clip('three', 'film', 3, 4)]
    base = work(media, clips, fps='30000/1001', captions=captions, caption_style=style(cjk_font))
    candidate = copy.deepcopy(base)
    candidate['captions']['second'] = {**captions['second'], 'text': '改过', 'end': 1.1}
    candidate['plan']['clips'][2]['end'] = 3.6
    _, report = Case(tmp_path, base, candidate).compare(margin=2)
    assert [s['reasons'] for s in report['segments']] == [['captions'], ['cut']]
    assert report['excerpt_frames'] < report['candidate_frames'] / 1.5


def test_a_cut_on_a_rounding_boundary_falls_back_to_the_whole_clip(tmp_path, media, monkeypatch):
    base = work(media, [clip('one', 'film', 0.1, 3.1), clip('two', 'a', 0, 1)])
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][1]['start'] = 0.2
    monkeypatch.setattr(change_preview, '_earliest_exact_start', lambda norm, first, last: first)
    _, report = Case(tmp_path, base, candidate).compare(margin=21)
    assert report['segments'][0]['candidate_start_frame'] == 0


def test_an_inexact_cut_moves_to_the_nearest_exact_one(tmp_path, media):
    base = work(media, [clip('one', 'film', 0.1, 3.1), clip('two', 'a', 0, 1)])
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][1]['start'] = 0.2
    _, report = Case(tmp_path, base, candidate).compare(margin=21)
    wanted = 90 - 1 - 21
    assert wanted - 5 < report['segments'][0]['candidate_start_frame'] < wanted


def test_overlays_grades_texture_and_faded_music_are_cut_with_the_picture(tmp_path, media):
    layer = {
        'source': sm.ref(media['a']),
        'source_start_frame': 60,
        'anchor_clip_id': 'one',
        'offset_frames': 10,
        'duration_frames': 100,
        'rect': [0, 32, 48, 32],
        'opacity': 1,
        'z': 3,
        'allow_upscale': False,
        'input_color': 'bt709-sdr-limited',
    }
    grade = {'interpretation': 'bt709-sdr-display', 'lut_size': 17}
    declared = {'space': 'bt709-sdr', 'range': 'limited', 'basis': 'caller-declared'}
    grain = {'amount': 0.01, 'size_px': 0, 'mode': 'luma', 'midtone_weighted': False, 'temporal': 'per-frame'}
    color = {
        'schema': 'work-color/1',
        'inputs': {'a': declared, 'b': declared},
        'grades': {
            'one': {**grade, 'targets': ['one'], 'ops': [{'type': 'exposure', 'stops': 0.2}]},
            'two': {**grade, 'targets': ['two'], 'ops': [{'type': 'exposure', 'stops': 0.1}]},
        },
        'order': ['one', 'two'],
        'texture': {'effects': {'grain': {**grain, 'seed': 7}}},
        'limits': {'max_flicker_increase': 50},
    }
    fades = {'sample_rate': 48000, 'fade_in_samples': 24000, 'fade_out_samples': 24000, 'curve': 'tri'}
    song = sm.wav(tmp_path / 'song.wav', 6)  # a fade needs a sample-exact clock, which Matroska lacks
    music = {'source': sm.ref(song), 'start': 2, 'end': 5, 'anchor_clip_id': None, 'offset': 0.5, 'gain_db': 0}
    base = work(
        media,
        [clip('one', 'a', 0, 2, mute=True), clip('two', 'b', 0, 2, mute=True)],
        visual_layers={'badge': layer, 'later': {**layer, 'z': 1, 'rect': [48, 32, 48, 32]}},
        audio_tracks={'music': {**music, 'envelope': fades}},
        color=color,
    )
    candidate = copy.deepcopy(base)
    candidate['color']['grades']['two']['ops'][0]['stops'] = 0.4
    case = Case(tmp_path, base, candidate)
    full, part = case.render('full', preview_candidate=case.ref), case.excerpt(margin=4)
    for receipt in (full, part):
        assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    report = part['result']['changed_range']
    (segment,) = report['segments']
    assert segment['reasons'] == ['look'] and segment['candidate_start_frame'] == 56
    assert len(report['approximations']) == 2 and report['retimed_audio_tracks'] == []
    assert len(read(tmp_path / 'excerpt/output-visual-layers.json')['layers']) == 2
    whole, cut = decoded(full['result']['video']['path']), decoded(part['result']['video']['path'])
    for k, frame in enumerate(cut):
        assert sum(abs(a - b) for a, b in zip(frame, whole[56 + k], strict=True)) / len(frame) < 3
    # The excerpt's music sits on the same picture, fade included (AAC keeps it close, not identical).
    offset = round(56 / 30 * 48000)
    heard, expected = samples(part['result']['video']['path']), samples(full['result']['video']['path'])[offset:]
    middle = range(4800, min(len(heard), len(expected)) - 4800, 7)
    error = sum(abs(heard[i] - expected[i]) for i in middle) / len(middle)
    assert error < 0.05 * max(map(abs, expected))


def test_an_ungraded_piece_needs_no_colour_step_and_shifted_music_is_named(tmp_path, media):
    declared = {'space': 'bt709-sdr', 'range': 'limited', 'basis': 'caller-declared'}
    ops = [{'type': 'exposure', 'stops': 0.2}]
    grade = {'targets': ['one'], 'interpretation': 'bt709-sdr-display', 'ops': ops, 'lut_size': 17}
    color = {'schema': 'work-color/1', 'inputs': {'a': declared}, 'grades': {'warm': grade}, 'order': ['warm']}
    song = sm.ref(sm.wav(tmp_path / 'song.wav', 6))
    bed = {'source': song, 'start': 0, 'end': 3, 'anchor_clip_id': None, 'offset': 0, 'gain_db': -6}
    clips = [clip('one', 'a', 0, 1), clip('two', 'b', 0, 1), clip('three', 'b', 2, 3)]
    base = work(media, clips, color=color, audio_tracks={'bed': bed, 'tag': {**bed, 'end': 0.5}})
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][1]['end'] = 0.5
    candidate['audio_tracks']['bed']['end'] = 2.5
    (_, full, part), report = Case(tmp_path, base, candidate).compare(margin=2)
    assert full['result']['color_check'] and 'color_check' not in part['result']
    assert report['segments'][0]['clip_ids'] == ['two', 'three']
    # The bed keeps its place while the last shot moves up; the short tag at the start is untouched.
    assert report['retimed_audio_tracks'] == ['bed'] and report['sound_changes_outside'] is True


def test_very_scattered_changes_are_joined_until_the_checks_can_take_them(monkeypatch):
    clips = [{'id': 'one', 'output_start_frame': 0, 'output_end_frame': 1000}]
    norm = {'fps': '25', 'total_frames': 1000, 'clips': clips}
    monkeypatch.setattr(change_preview, 'MAX_PIECES', 3)
    monkeypatch.setattr(change_preview, '_earliest_exact_start', lambda norm, first, last: first)
    assert change_preview.merge([10, 100, 130, 500, 900], 1, norm, {}) == [[9, 132], [499, 502], [899, 902]]


def test_diagnosis_reads_the_candidate_of_a_ranged_preview(tmp_path, media, cjk_font):
    import dependency_discovery

    captions = {'only': {'clip_id': 'one', 'start': 0, 'end': 0.5, 'text': '字幕'}}
    base = work(media, [clip('one', 'a', 0, 1)], captions=captions, caption_style=style(cjk_font))
    candidate = copy.deepcopy(base)
    candidate['captions']['only']['text'] = '改过'
    case = Case(tmp_path, base, candidate)
    request = {
        'operation': 'work-render',
        'store': str(tmp_path / 'work.sqlite'),
        'expected_version': case.version,
        'preview_candidate': case.ref,
        'preview_range': {'margin_frames': 3, 'include_sound': False},
    }
    tools = sm.tools()
    report = dependency_discovery.inspect(
        sm.ROOT, ffmpeg=tools.binary('ffmpeg'), ffprobe=tools.binary('ffprobe'), request=request
    )
    row = report['atomic']['work-render']
    assert row['status'] == 'DECLARED_DEPENDENCIES_PRESENT_NOT_EXECUTED' and 'font' in row['requirements']


def test_a_range_never_ends_inside_a_fade():
    track = {
        'output_start': 1.0,
        'start': 0,
        'end': 4,
        'envelope': {'fade_in_samples': 48000, 'fade_out_samples': 24000},
    }
    fps = Fraction(25)
    assert change_preview._outside_fades(30, 40, {'m': track}, fps, 200) == (25, 50)
    assert change_preview._outside_fades(60, 114, {'m': track}, fps, 200) == (60, 125)
    assert change_preview._outside_fades(60, 90, {'m': track}, fps, 200) == (60, 90)


def test_sound_only_edits_need_the_sound_switch(tmp_path, media):
    base = work(media, [clip('one', 'a', 0, 1), clip('two', 'b', 0, 1), clip('three', 'a', 2, 3)])
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][1]['gain_db'] = -20
    case = Case(tmp_path, base, candidate)
    refused = case.excerpt(margin=0, name='picture')
    assert refused['status'] == 'FAILED' and refused['error'].startswith('PREVIEW_RANGE_EMPTY: only the sound')
    heard = case.excerpt(margin=0, sound=True, name='sound')
    (segment,) = heard['result']['changed_range']['segments']
    assert (segment['candidate_start_frame'], segment['candidate_end_frame']) == (30, 60)
    assert segment['reasons'] == ['sound']


def test_a_cut_moved_within_one_frame_changes_only_the_sound(tmp_path, media):
    base = work(media, [clip('one', 'a', 0, 1), clip('two', 'a', 2.005, 3.005), clip('three', 'b', 2, 3)])
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][1].update(start=2.012, end=3.012)
    case = Case(tmp_path, base, candidate)
    refused = case.excerpt(margin=0, name='picture')
    assert refused['status'] == 'FAILED' and refused['error'].startswith('PREVIEW_RANGE_EMPTY: only the sound')
    receipts, report = case.compare(margin=0, sound=True)
    (segment,) = report['segments']
    assert (segment['candidate_start_frame'], segment['candidate_end_frame']) == (30, 60)
    assert segment['reasons'] == ['sound'] and segment['clip_ids'] == ['two']
    before, after, part = (samples(r['result']['video']['path']) for r in receipts)
    window = slice(48000 + 4800, 48000 + 4800 + 9600)
    assert before[window] != after[window]  # the renders do sound different there
    inside = slice(4800, 4800 + 9600)
    assert max(abs(x - y) for x, y in zip(part[inside], after[window], strict=True)) < 1200


@pytest.mark.parametrize(
    'change, reasons',
    [
        ({'end': 1.99}, ['sound']),  # the last frame stays, with silence at its end
        ({'start': 0.5}, ['cut']),  # 15 whole frames later: the sound stays with its picture
        ({'start': 0.51}, ['cut', 'sound']),
        ({'mute': True}, ['sound']),
    ],
)
def test_what_a_clip_sounds_like_is_compared_frame_by_frame(tmp_path, media, change, reasons):
    base = work(media, [clip('one', 'a', 0, 2), clip('two', 'b', 0, 1)])
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][0].update(change)
    receipt = Case(tmp_path, base, candidate).excerpt(margin=0, sound=True)
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    found = sorted(set().union(*(s['reasons'] for s in receipt['result']['changed_range']['segments'])))
    assert found == reasons


@pytest.mark.parametrize(
    'spec, code',
    [
        ({'margin_frames': -1, 'include_sound': False}, 'PREVIEW_RANGE_MARGIN_INVALID'),
        ({'margin_frames': 601, 'include_sound': False}, 'PREVIEW_RANGE_MARGIN_INVALID'),
        ({'margin_frames': True, 'include_sound': False}, 'PREVIEW_RANGE_MARGIN_INVALID'),
        ({'margin_frames': 3, 'include_sound': 1}, 'PREVIEW_RANGE_SOUND_BOOLEAN_REQUIRED'),
        ({'margin_frames': 3}, 'MISSING_FIELDS: include_sound'),
        ({'margin_frames': 3, 'include_sound': False, 'scale': 2}, 'UNKNOWN_FIELDS: scale'),
    ],
)
def test_the_request_is_explicit(spec, code):
    with pytest.raises(ValueError, match=code):
        change_preview.check_request(spec)


def test_a_range_needs_a_candidate(tmp_path, media):
    base = work(media, [clip('one', 'a', 0, 1)])
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][0]['end'] = 0.5
    case = Case(tmp_path, base, candidate)
    refused = case.render('head', preview_range={'margin_frames': 3, 'include_sound': False})
    assert refused['status'] == 'FAILED' and refused['error'] == 'PREVIEW_RANGE_REQUIRES_CANDIDATE'


def test_an_excerpt_is_never_adopted_as_the_full_render(tmp_path, media):
    import render_reuse

    base = work(media, [clip('one', 'a', 0, 1), clip('two', 'b', 0, 1)])
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][1]['end'] = 0.5
    case = Case(tmp_path, base, candidate)
    assert case.excerpt()['status'] == 'SUCCEEDED'
    donor = case.root / 'excerpt' / 'receipt.json'
    with render_reuse.provider(lambda signature: {'path': str(donor), 'sha256': rt.sha256(donor)}):
        full = case.render('full', preview_candidate=case.ref)
    assert full['status'] == 'SUCCEEDED' and 'render_reuse' not in full['result']
    assert (case.root / 'full' / 'render-reuse-declined.json').is_file()
