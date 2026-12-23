"""R1.8: a breath-policy plan applied to a Work through the write channel's remove_ranges.

One 6-second source carrying the speech-like signal (tests/runtime/speech_like.py), one clip, two
captions on words, a human-checked word transcript. The tight-explainer plan's ranges are removed;
the captions stay on their words, the Work gets shorter by exactly what was removed.
"""

import json
from fractions import Fraction
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(ROOT / 'tests' / 'runtime'))
import cut_points as cp  # noqa: E402
import editing_runtime as runtime  # noqa: E402
import speech_like  # noqa: E402
import work_ops  # noqa: E402
import write_channel as channel  # noqa: E402

pytest.importorskip('numpy')
pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg and ffprobe required'
)
TOOLS = runtime.Tools()


def ref(path):
    return {'path': str(Path(path).resolve()), 'sha256': runtime.sha256(path)}


@pytest.fixture
def work(tmp_path):
    info = speech_like.build(tmp_path / 'voice.wav', TOOLS)
    source = tmp_path / 'talk.mov'
    subprocess.run(
        [
            TOOLS.binary('ffmpeg'),
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-f',
            'lavfi',
            '-i',
            'color=c=0x445566:s=320x180:r=25:d=6',
            '-i',
            str(tmp_path / 'voice.wav'),
            '-map',
            '0:v',
            '-map',
            '1:a',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-c:a',
            'pcm_s16le',
            '-shortest',
            str(source),
        ],
        check=True,
    )
    words = {w['id']: w for w in info['words']}
    transcript = {
        'schema': 'word-transcript/1',
        'source': ref(source),
        'language': 'zh',
        'timing': 'human-checked',
        'origin': {'method': 'synthetic', 'reference': 'tests/runtime/speech_like.py'},
        'words': [
            {
                'id': w['id'],
                'text': '词' + w['id'][1:],
                'start': w['start'],
                'end': w['end'],
                'speaker': 'a',
                'confidence': 1.0,
            }
            for w in info['words']
        ],
    }
    (tmp_path / 'transcript.json').write_text(json.dumps(transcript, ensure_ascii=False), encoding='utf-8')
    doc = {
        'schema': 'work-document/1',
        'plan': {
            'schema': 'execution-plan/1',
            'fps': '25',
            'width': 320,
            'height': 180,
            'fit': 'contain',
            'sources': {'s1': ref(source)},
            'clips': [{'id': 'c1', 'source_id': 's1', 'start': 0, 'end': 6, 'gain_db': 0}],
        },
        'captions': {
            'cap4': {'clip_id': 'c1', 'start': words['w4']['start'], 'end': words['w4']['end'], 'text': '第四个词'},
            'cap6': {'clip_id': 'c1', 'start': words['w6']['start'], 'end': words['w6']['end'], 'text': '第六个词'},
        },
        'caption_style': None,
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {},
    }
    doc['caption_style'] = {
        'font': ref(_font()),
        'font_family': 'Noto Sans CJK SC',
        'font_size': 16,
        'margin_v': 10,
        'color_rgb': 'FFFFFF',
    }
    store = tmp_path / 'work.sqlite3'
    (tmp_path / 'init').mkdir()
    work_ops.work_version(
        {
            'operation': 'work-version',
            'action': 'init',
            'store': str(store),
            'work_id': 'breath-demo',
            'document': doc,
            'author': 'agent',
            'message': 'init',
        },
        tmp_path / 'init',
        TOOLS,
    )
    head = channel._read(store)
    return store, head, info, source, tmp_path / 'transcript.json'


def _font():
    for path in (
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
        '/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc',
    ):
        if Path(path).is_file():
            return path
    pytest.skip('fonts-noto-cjk required')


def intent(head, params, edit_id):
    return {
        'schema': 'edit-intent/1',
        'edit_id': edit_id,
        'work_id': head['work_id'],
        'base_version': head['version'],
        'op': 'remove_ranges',
        'params': params,
        'frozen': [],
    }


def test_a_breath_plan_shortens_pauses_and_keeps_captions_on_their_words(work):
    store, head, info, source, transcript = work
    plan = cp.breath_plan(source, info['words'], 'tight-explainer', TOOLS)
    ranges = [{'source_id': 's1', 'start': a, 'end': b} for p in plan['pauses'] for a, b in p.get('remove', [])]
    assert len(ranges) == 4
    lease = channel.open_lease(store, 'test')['lease_id']
    tref = {'path': transcript.name, 'sha256': runtime.sha256(transcript)}
    receipt = channel.submit(
        store, intent(head, {'ranges': ranges, 'transcript': tref}, 'breath-cut-0001'), lease, TOOLS
    )
    assert (receipt['outcome'], receipt['readback']['status']) == ('committed', 'verified'), receipt
    doc = channel._read(store)['document']
    clips = doc['plan']['clips']
    assert [c['id'] for c in clips] == ['c1', 'c1-2', 'c1-3', 'c1-4', 'c1-5']
    removed = sum(Fraction(str(r['end'])) - Fraction(str(r['start'])) for r in ranges)
    length = sum(Fraction(str(c['end'])) - Fraction(str(c['start'])) for c in clips)
    assert length == 6 - removed
    # each caption sits on its word: output start = word start minus what was removed before it
    starts, cursor = {}, Fraction(0)
    for c in clips:
        starts[c['id']] = cursor
        cursor += Fraction(str(c['end'])) - Fraction(str(c['start']))
    words = {w['id']: w for w in info['words']}
    for cap, word in (('cap4', 'w4'), ('cap6', 'w6')):
        cue = doc['captions'][cap]
        before = sum(
            Fraction(str(r['end'])) - Fraction(str(r['start'])) for r in ranges if r['end'] <= words[word]['start']
        )
        assert starts[cue['clip_id']] + Fraction(str(cue['start'])) == Fraction(str(words[word]['start'])) - before
    assert any(c['name'] == 'boundary-evidence' and c['status'] == 'not-run' for c in receipt['checks'])


def test_ranges_that_touch_words_or_leave_slivers_are_refused(work):
    store, head, info, source, transcript = work
    lease = channel.open_lease(store, 'test')['lease_id']
    tref = {'path': transcript.name, 'sha256': runtime.sha256(transcript)}
    w = {x['id']: x for x in info['words']}
    cases = [
        ([{'source_id': 's1', 'start': w['w2']['end'] - 0.05, 'end': w['w2']['end'] + 0.05}], 'RANGE_CUTS_WORD'),
        ([{'source_id': 's1', 'start': 5.9, 'end': 6.5}], 'RANGE_CROSSES_CLIP_BOUNDARY'),
        ([{'source_id': 's1', 'start': 0.01, 'end': 0.1}], 'JOIN_TOO_TIGHT'),
        (
            [{'source_id': 's1', 'start': 2.5, 'end': 2.7}, {'source_id': 's1', 'start': 2.6, 'end': 2.9}],
            'RANGES_OVERLAP',
        ),
        ([{'source_id': 's9', 'start': 1, 'end': 2}], 'RANGE_NOT_IN_TIMELINE'),
        ([{'source_id': 's1', 'start': 3, 'end': 2}], 'RANGE_INVALID'),
    ]
    for n, (ranges, code) in enumerate(cases):
        receipt = channel.submit(
            store, intent(head, {'ranges': ranges, 'transcript': tref}, f'breath-bad-{n:04d}'), lease, TOOLS
        )
        assert receipt['outcome'] == 'rejected' and receipt['rejection']['code'] == code, (
            ranges,
            receipt.get('rejection'),
        )
    assert channel._read(store)['version'] == head['version'], 'refusals leave the Work alone'


def test_boundary_evidence_passes_only_for_the_record_file_it_names(work):
    """A pass says the review record is the file named (path and digest); a missing or changed record is refused,
    through the channel as through the tool groups, for remove_ranges and trim_words alike."""
    store, head, info, source, transcript = work
    lease = channel.open_lease(store, 'test')['lease_id']
    tref = {'path': transcript.name, 'sha256': runtime.sha256(transcript)}
    w = {x['id']: x for x in info['words']}
    gap = [{'source_id': 's1', 'start': w['w2']['end'] + 0.05, 'end': w['w3']['start'] - 0.05}]
    record = transcript.parent / 'review.txt'
    record.write_text('waveform looked at around the join\n', encoding='utf-8')
    good = {'path': record.name, 'sha256': runtime.sha256(record)}
    cases = [
        ({'path': '/no/such/review.wav', 'sha256': '0' * 64}, 'BOUNDARY_EVIDENCE_MISSING'),
        ({**good, 'sha256': '0' * 64}, 'BOUNDARY_EVIDENCE_HASH_MISMATCH'),
        ({'path': record.name}, 'INTENT_INVALID'),
    ]
    for n, (artifact, code) in enumerate(cases):
        evidence = {'method': 'waveform-review', 'artifact': artifact}
        for op, params in (
            ('remove_ranges', {'ranges': gap, 'transcript': tref}),
            ('trim_words', {'word_ids': ['w3'], 'transcript': tref}),
        ):
            bad = {**intent(head, {**params, 'boundary_evidence': evidence}, f'evidence-bad-{op}-{n}'), 'op': op}
            receipt = channel.submit(store, bad, lease, TOOLS)
            assert receipt['outcome'] == 'rejected' and receipt['rejection']['code'] == code, (
                op,
                artifact,
                receipt.get('rejection'),
            )
    assert channel._read(store)['version'] == head['version']
    done = channel.submit(
        store,
        intent(
            head,
            {'ranges': gap, 'transcript': tref, 'boundary_evidence': {'method': 'waveform-review', 'artifact': good}},
            'evidence-good-0001',
        ),
        lease,
        TOOLS,
    )
    assert done['outcome'] == 'committed', done
    assert {
        'name': 'boundary-evidence',
        'status': 'pass',
        'detail': 'waveform-review；只核对了记录文件身份，未代替听检',
    } in done['checks']
