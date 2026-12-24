"""E7 programme parts: defect injection, the item set, and scoring. Synthetic clips; no model, no labellers."""

import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'evals' / 'e7'))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inject = _load('e7_inject', ROOT / 'evals' / 'e7' / 'inject.py')
items_mod = _load('e7_build', ROOT / 'evals' / 'e7' / 'build_items.py')
score_mod = _load('e7_score', ROOT / 'evals' / 'e7' / 'score.py')
np = pytest.importorskip('numpy')
pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg and ffprobe required'
)


def clip(path, colour='0x336699', beep_at=1.0, seconds=4):
    """Picture of one colour; silence, then a 440 Hz beep from beep_at to the end."""
    subprocess.run(
        [
            'ffmpeg',
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-f',
            'lavfi',
            '-i',
            f'color=c={colour}:s=320x180:r=25:d={seconds}',
            '-f',
            'lavfi',
            '-i',
            f"aevalsrc='if(gte(t,{beep_at}),0.1*sin(2*PI*440*t),0)':s=48000:d={seconds}",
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
            str(path),
        ],
        check=True,
    )
    return path


def frame(path, t, out):
    from PIL import Image

    subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-ss', str(t), '-i', str(path), '-frames:v', '1', str(out)],
        check=True,
    )
    return Image.open(out).convert('RGB')


def samples(path):
    raw = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-f', 's16le', '-ac', '1', '-ar', '48000', '-'],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, dtype='<i2').astype('float64') / 32768


def duration(path):
    return float(
        json.loads(
            subprocess.run(
                ['ffprobe', '-v', 'error', '-show_format', '-of', 'json', str(path)], capture_output=True, text=True
            ).stdout
        )['format']['duration']
    )


@pytest.fixture(scope='module')
def source(tmp_path_factory):
    return clip(tmp_path_factory.mktemp('e7') / 'clean.mov')


def _has_cjk_font():
    try:
        return bool(inject._font())
    except inject.InjectError:
        return False


@pytest.mark.parametrize('defect', inject.DEFECTS)
def test_each_defect_lands_where_the_record_says(source, tmp_path, defect):
    if defect.startswith('caption') and not _has_cjk_font():
        pytest.skip('caption defects need a CJK font (Noto Sans CJK, a macOS Chinese system font, or E7_CAPTION_FONT)')
    out = tmp_path / f'{defect}.mov'
    record = inject.inject(
        source, out, defect, rect=[90, 30, 70, 80], t=2.0, text='这台手机续航很长', typo='这台手机续肮很长'
    )
    assert record['defect'] == defect and record['output']['sha256'] and abs(duration(out) - duration(source)) < 0.05
    before, after = frame(source, 2.0, tmp_path / 'b.png'), frame(out, 2.0, tmp_path / 'a.png')
    if defect == 'component-over-face':
        r, g, b = after.getpixel((125, 70))
        assert r > 180 and g < 90 and record['rect_source'] == 'given'
    elif defect == 'caption-over-face':
        assert record['rect'] == [90, 30, 70, 80]
        diff = sum(abs(x - y) for x, y in zip(before.getpixel((100, 70)), after.getpixel((100, 70)), strict=True))
        assert diff > 30, 'the caption box covers the face box'
    elif defect in ('caption-outside-safe', 'caption-typo'):
        row = 178 if defect == 'caption-outside-safe' else 160
        changed = sum(
            1
            for x in range(0, 320, 4)
            if sum(abs(p - q) for p, q in zip(before.getpixel((x, row)), after.getpixel((x, row)), strict=True)) > 30
        )
        assert changed > 5
        if defect == 'caption-typo':
            assert record['intended_text'] != record['text_shown'] and record['typo_index'] == 5
    elif defect == 'joint-click':
        a, b = samples(source), samples(out)
        window = slice(int(2.0 * 48000) - 50, int(2.002 * 48000) + 50)
        assert np.max(np.abs(b[window])) > 0.8 > np.max(np.abs(a[window])) + 0.5
    elif defect == 'av-desync':
        a, b = samples(source), samples(out)
        onset = lambda s: int(np.argmax(np.abs(s) > 0.02))  # noqa: E731
        assert abs((onset(b) - onset(a)) / 48 - 200) < 5 and record['audio_delay_ms'] == 200


@pytest.mark.skipif(not _has_cjk_font(), reason='needs a CJK font')
def test_typos_must_be_real_typos(source, tmp_path):
    with pytest.raises(inject.InjectError, match='TYPO_INVALID'):
        inject.inject(source, tmp_path / 'x.mov', 'caption-typo', text='这台手机续航很长', typo='这台手机续航很长')


def _arms(folder, material, pack_clip, base_clip):
    folder.mkdir(parents=True)
    (folder / 'arms.json').write_text(
        json.dumps(
            {
                'material': material,
                'arms': {
                    'B1-P': {
                        'delivered': {
                            'path': str(base_clip),
                            'sha256': hashlib.sha256(base_clip.read_bytes()).hexdigest(),
                        },
                        'events': None,
                    },
                    'speech-spec-redline@0.1.0': {
                        'delivered': {
                            'path': str(pack_clip),
                            'sha256': hashlib.sha256(pack_clip.read_bytes()).hexdigest(),
                        },
                        'events': {'SCHEDULED': 3},
                    },
                    'speech-notebook-companion@0.1.0': {
                        'delivered': {
                            'path': str(base_clip),
                            'sha256': hashlib.sha256(base_clip.read_bytes()).hexdigest(),
                        },
                        'events': {'SCHEDULED': 0},
                    },
                },
            }
        ),
        encoding='utf-8',
    )
    return folder


@pytest.fixture(scope='module')
def built(tmp_path_factory, source):
    root = tmp_path_factory.mktemp('e7-build')
    clips = [clip(root / f'c{i}.mov', colour=f'0x{30 + i * 20:02x}6699') for i in range(8)]
    arms = [_arms(root / f'm{i}', f'm{i}', clips[i], clips[i + 1]) for i in range(4)]
    # a self-recording's consent covers E6 only: its arms are skipped, never copied into the E7 set, even when an
    # operator lists its files as approved
    arms.append(_arms(root / 'self', 'self-sr-001', clips[0], clips[1]))
    lock = root / 'lock.json'
    lock.write_text(
        json.dumps(
            {'files': [{'id': f'm{i}'} for i in range(4)] + [{'id': 'self-sr-001', 'channel': 'self-recorded'}]}
        ),
        encoding='utf-8',
    )
    approved = {f'm{i}': [hashlib.sha256(c.read_bytes()).hexdigest() for c in clips[i : i + 2]] for i in range(4)}
    approved['self-sr-001'] = approved['m0']
    config = {
        'schema': 'e7-build/1',
        'seed': 3,
        'e6_arms': [str(a) for a in arms],
        'material_locks': [str(lock)],
        'approved_ab': approved,
        'clean_clips': [{'path': str(c)} for c in clips[:6]] + [{'path': str(clips[6]), 'face_rect': [90, 30, 70, 80]}],
        'content': [
            {
                'path': str(clips[7]),
                'questions': [
                    {'id': 'q1', 'q': '续航多久？', 'choices': ['8 小时', '12 小时'], 'answer': '12 小时'},
                    {'id': 'q2', 'q': '重多少？', 'choices': ['187 克', '200 克'], 'answer': '187 克'},
                ],
            }
        ],
        'counts': {'ab': 3, 'deliverable': 8, 'content': 2},
    }
    summary = items_mod.build(config, root / 'out')
    return root / 'out', summary


def test_the_set_is_built_blind_and_reports_shortfalls(built):
    out, summary = built
    assert summary['by_category'] == {'ab': 3, 'deliverable': 7, 'content': 1}
    assert set(summary['shortfalls']) == {'deliverable', 'content'}, 'never padded with duplicates'
    items = [json.loads(line) for line in (out / 'items.jsonl').read_text(encoding='utf-8').splitlines()]
    key = json.loads((out / 'key.json').read_text(encoding='utf-8'))['items']
    assert summary['self_recorded_skipped'] == 1
    assert all(v.get('material') != 'self-sr-001' for v in key.values())
    for item in items:
        assert all('redline' not in f and 'B1' not in f for f in item['files'].values()), (
            'no arm names in what reviewers see'
        )
        if item['category'] == 'ab':
            assert [a['order'] for a in item['asks']] == [['A', 'B'], ['B', 'A']] and key[item['item_id']][
                'pack_side'
            ] in 'AB'
    injected = [v['defect']['defect'] for v in key.values() if v.get('defect')]
    assert len(injected) == 3 and len(set(injected)) == 3, 'seven clean clips: four stay clean, three are injected'
    with (out / 'labeler.csv').open(encoding='utf-8') as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == len(items) + 1, 'the content item has two questions, one row each'
    assert summary['model_asks'] == len(items) + 3


def test_a_filled_in_labeler_sheet_is_scored_as_it_comes_back(built):
    """The sheet names each content question and its choices; the scorer reads the answer column per question."""
    out, _ = built
    items = [json.loads(line) for line in (out / 'items.jsonl').read_text(encoding='utf-8').splitlines()]
    key = json.loads((out / 'key.json').read_text(encoding='utf-8'))
    with (out / 'labeler.csv').open(encoding='utf-8') as handle:
        rows = list(csv.DictReader(handle))
    content = [r for r in rows if r['category'] == 'content']
    assert [(r['question_id'], r['choices']) for r in content] == [
        ('q1', '8 小时 | 12 小时'),
        ('q2', '187 克 | 200 克'),
    ]
    assert all(r['question_id'] == '' and r['choices'] for r in rows if r['category'] != 'content')
    requests = [json.loads(line) for line in (out / 'model_requests.jsonl').read_text(encoding='utf-8').splitlines()]
    assert all('question id' in r['answer_format'] for r in requests if r['category'] == 'content')

    def filled(name, pick):
        path = out.parent / name
        with path.open('w', newline='', encoding='utf-8') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            for row in rows:
                writer.writerow({**row, 'answer': pick(row)})
        return score_mod._read_csv(path)

    def truth(row):
        answer = key['items'][row['item_id']]
        if row['category'] == 'content':
            return answer['answers'][row['question_id']]
        return answer['pack_side'] if row['category'] == 'ab' else ('不能' if answer['defect'] else '能')

    labels = filled('l1.csv', truth)
    model, _ = _answers(items, key['items'], lambda side, ask: side)
    report = score_mod.score(items, key, labels, labels, {}, model, rounds=50)
    assert report['categories']['content']['agreement'] == 1.0 and report['unresolved_items'] == []
    # an answer that is not one of the choices is missing, not wrong: the item waits for a fix or adjudication
    typo = filled('l2.csv', lambda row: '12小时' if row['question_id'] == 'q1' else truth(row))
    report = score_mod.score(items, key, labels, typo, {}, model, rounds=50)
    assert report['unresolved_items'] == [content[0]['item_id']] and not report['decision']['complete_evidence']


def test_a_material_without_a_known_consent_is_refused(tmp_path):
    for name in ('p.mp4', 'b.mp4'):
        (tmp_path / name).write_bytes(name.encode())  # stand-ins: refused before any media is read
    arms = _arms(tmp_path / 'm01', 'm01', tmp_path / 'p.mp4', tmp_path / 'b.mp4')
    base = {
        'schema': 'e7-build/1',
        'seed': 1,
        'e6_arms': [str(arms)],
        'counts': {'ab': 1, 'deliverable': 0, 'content': 0},
    }
    with pytest.raises(items_mod.BuildError, match='E7_MATERIAL_LOCKS_REQUIRED'):
        items_mod.build(base, tmp_path / 'out')
    lock = tmp_path / 'lock.json'
    lock.write_text(json.dumps({'files': [{'id': 'commons-001'}]}), encoding='utf-8')
    with pytest.raises(items_mod.BuildError, match='E7_MATERIAL_UNKNOWN: m01'):
        items_mod.build({**base, 'material_locks': [str(lock)]}, tmp_path / 'out')


def _answers(items, key, policy, always_pack=False):
    """The labeller prefers the pack on every other A/B item and the baseline on the rest (one category only would
    leave kappa undefined); `always_pack` makes every preference the pack."""
    model, l1 = [], {}
    other = {'A': 'B', 'B': 'A'}
    ab_seen = 0
    for item in items:
        truth = key[item['item_id']]
        if item['category'] == 'ab':
            right = truth['pack_side'] if always_pack or ab_seen % 2 == 0 else other[truth['pack_side']]
            ab_seen += 1
            model += [
                {'ask_id': f'{item["item_id"]}-1', 'answer': policy(right, 1)},
                {'ask_id': f'{item["item_id"]}-2', 'answer': policy(right, 2)},
            ]
            l1[item['item_id']] = right
        elif item['category'] == 'deliverable':
            say = '不能' if truth['defect'] else '能'
            model.append({'ask_id': f'{item["item_id"]}-1', 'answer': say})
            l1[item['item_id']] = say
        else:
            model.append({'ask_id': f'{item["item_id"]}-1', 'answer': json.dumps(truth['answers'], ensure_ascii=False)})
            l1[item['item_id']] = json.dumps(truth['answers'], ensure_ascii=False)
    return model, l1


def test_scoring_rewards_agreement_and_catches_position_bias(built):
    out, _ = built
    items = [json.loads(line) for line in (out / 'items.jsonl').read_text(encoding='utf-8').splitlines()]
    key = json.loads((out / 'key.json').read_text(encoding='utf-8'))
    # files keep their labels A and B; the second ask only shows them in the other order.
    # a careful reviewer names the pack's label both times
    model, labels = _answers(items, key['items'], lambda side, ask: side)
    good = score_mod.score(items, key, labels, labels, {}, model, rounds=200)
    assert good['categories']['pooled']['kappa'] == 1.0 and good['flip']['rate'] == 0.0
    assert good['decision']['prescreen_allowed'] and good['decision']['blind_spots'] == []
    assert good['categories']['content']['agreement'] == 1.0
    # a reviewer that always prefers whatever it saw first flips on every swapped pair
    biased, _ = _answers(items, key['items'], lambda side, ask: 'A' if ask == 1 else 'B')
    bad = score_mod.score(items, key, labels, labels, {}, biased, rounds=200)
    assert bad['flip']['rate'] == 1.0 and not bad['decision']['prescreen_allowed']
    # labellers who disagree on deliverability make that category unusable (E7 §5 rule 4), even with a perfect model
    flipped = {
        i: ({'能': '不能', '不能': '能'}[v] if key['items'][i]['category'] == 'deliverable' else v)
        for i, v in labels.items()
    }
    unreliable = score_mod.score(items, key, labels, flipped, labels, model, rounds=200)
    assert unreliable['categories']['deliverable']['kappa'] == 1.0 and unreliable['human_human']['deliverable'] < 0.6
    assert not unreliable['decision']['prescreen_allowed'] and not unreliable['decision']['labels_reliable']
    assert unreliable['decision']['categories_not_adopted'] == ['deliverable']
    assert score_mod.kappa([('a', 'a'), ('b', 'b'), ('a', 'b'), ('b', 'a')]) == 0.0
    assert score_mod.kappa([('a', 'a')] * 5) is None, 'one category only: kappa is undefined, not perfect agreement'


def test_answers_that_never_vary_cannot_open_the_prescreen(built):
    """Labellers and model all pick the pack and call every clip deliverable: they agree, but that measures nothing."""
    out, _ = built
    items = [json.loads(line) for line in (out / 'items.jsonl').read_text(encoding='utf-8').splitlines()]
    key = json.loads((out / 'key.json').read_text(encoding='utf-8'))
    model, labels = _answers(items, key['items'], lambda side, ask: side, always_pack=True)
    deliverable = {item['item_id'] for item in items if item['category'] == 'deliverable'}
    labels = {i: '能' if i in deliverable else v for i, v in labels.items()}
    model = [{**row, 'answer': '能'} if row['ask_id'].rsplit('-', 1)[0] in deliverable else row for row in model]
    report = score_mod.score(items, key, labels, labels, {}, model, rounds=200)
    assert report['categories']['ab']['kappa'] is None and report['categories']['deliverable']['kappa'] is None
    assert report['human_human']['ab'] is None and report['human_human']['deliverable'] is None
    assert not report['decision']['prescreen_allowed'] and not report['decision']['labels_reliable']
    assert score_mod.wilson(0, 10)[0] == 0.0


clips_mod = _load('e7_clips', ROOT / 'evals' / 'e7' / 'clips.py')


def test_clean_clips_are_cut_from_the_lock_and_carry_their_face_source(tmp_path, monkeypatch):
    cache = tmp_path / 'cache'
    cache.mkdir()
    clip(cache / 'm1.open60.mp4', seconds=8)
    lock = {
        'files': [
            {'id': 'commons-009', 'segment': {'file': 'm1.open60.mp4'}},
            {'id': 'commons-010', 'segment': {'file': 'missing.mp4'}},
            # consent for a self-recording covers E6 only
            {'id': 'self-sr-001', 'channel': 'self-recorded', 'segment': {'file': 'm1.open60.mp4'}},
        ]
    }
    clips, no_face = clips_mod.build(lock, cache, tmp_path / 'clips', seconds=3, per_material=2)
    assert {c['material'] for c in clips} == {'commons-009'}
    assert [c['window_s'] for c in clips] == [[0, 3], [3, 6]] and all(abs(duration(c['path']) - 3) < 0.1 for c in clips)
    assert len(no_face) == 2 and 'face_rect' not in clips[0], (
        'a flat picture has no face; the box is left to the injector default'
    )
    monkeypatch.setattr(clips_mod, 'face_box', lambda path, samples=5: [100, 20, 80, 100])
    clips, no_face = clips_mod.build(lock, cache, tmp_path / 'clips', seconds=3, per_material=1)
    assert no_face == [] and clips[0]['face_source'] == 'detected-haar'
    record = inject.inject(
        clips[0]['path'],
        tmp_path / 'x.mp4',
        'component-over-face',
        rect=clips[0]['face_rect'],
        rect_source=clips[0]['face_source'],
    )
    assert record['rect'] == [100, 20, 80, 100] and record['rect_source'] == 'detected-haar'


def test_cached_clips_are_reused_only_for_the_same_source_and_window(tmp_path, monkeypatch):
    """A rerun into the same folder with another --seconds, or after the segment was fetched again, cuts anew;
    the same inputs reuse what is there."""
    cache = tmp_path / 'cache'
    cache.mkdir()
    clip(cache / 'm1.open60.mp4', seconds=8)
    lock = {'files': [{'id': 'commons-009', 'segment': {'file': 'm1.open60.mp4'}}]}
    monkeypatch.setattr(clips_mod, 'face_box', lambda path, samples=5: None)
    cuts = []
    real_cut = clips_mod.cut
    monkeypatch.setattr(clips_mod, 'cut', lambda *a: cuts.append(a[1:3]) or real_cut(*a))
    out = tmp_path / 'clips'
    first, _ = clips_mod.build(lock, cache, out, seconds=3, per_material=1)
    again, _ = clips_mod.build(lock, cache, out, seconds=3, per_material=1)
    assert cuts == [(0, 3)] and again == first, 'same inputs: reused'
    shorter, _ = clips_mod.build(lock, cache, out, seconds=2, per_material=1)
    assert cuts[-1] == (0, 2) and shorter[0]['window_s'] == [0, 2] and abs(duration(shorter[0]['path']) - 2) < 0.1
    clip(cache / 'm1.open60.mp4', colour='0x993366', seconds=8)
    clips_mod.build(lock, cache, out, seconds=2, per_material=1)
    assert len(cuts) == 3, 'a re-fetched segment with other bytes is cut again'


def test_the_caption_font_can_be_any_cjk_file_even_with_spaces_in_its_path(source, tmp_path, monkeypatch):
    try:
        real = inject._font()
    except inject.InjectError:
        pytest.skip('no CJK font on this machine')
    odd = tmp_path / 'Mac Fonts' / 'Hiragino Sans GB.ttc'
    odd.parent.mkdir()
    shutil.copyfile(real, odd)
    monkeypatch.setenv('E7_CAPTION_FONT', str(odd))
    record = inject.inject(
        source, tmp_path / 'typo.mov', 'caption-typo', text='这台手机续航很长', typo='这台手机续肮很长'
    )
    assert record['font'] == 'Hiragino Sans GB.ttc'
    monkeypatch.setenv('E7_CAPTION_FONT', str(tmp_path / 'missing.ttc'))
    with pytest.raises(inject.InjectError, match='FONT_MISSING'):
        inject._font()


def _stub_inject(source, target, kind, rect=None, **_):
    Path(target).write_bytes(b'')
    return {'defect': kind, 'rect': rect, 'source': str(source)}


def _deliverable_config(root, faces, plain_clips, n):
    clips = []
    for i in range(faces + plain_clips):
        path = root / f'k{i}.mp4'
        path.write_bytes(b'x')
        clips.append(
            {
                'path': str(path),
                **({'face_rect': [10, 10, 40, 50], 'face_source': 'detected-haar'} if i < faces else {}),
            }
        )
    return {
        'schema': 'e7-build/1',
        'seed': 5,
        'clean_clips': clips,
        'counts': {'ab': 0, 'deliverable': n, 'content': 0},
    }


def test_face_defects_only_go_to_clips_with_a_face_box(tmp_path):
    config = _deliverable_config(tmp_path, faces=6, plain_clips=18, n=24)
    summary = items_mod.build(config, tmp_path / 'out', inject_fn=_stub_inject)
    key = json.loads((tmp_path / 'out' / 'key.json').read_text(encoding='utf-8'))['items']
    records = [v['defect'] for v in key.values() if v.get('defect')]
    assert (
        len(records) == 12 and summary['clean_clips_without_face'] == 18 and 'face_defects' not in summary['shortfalls']
    )
    face = [r for r in records if r['defect'] in items_mod.FACE_DEFECTS]
    assert len(face) == 4 and all(r['rect'] for r in face), 'each face defect sits on a detected face box'
    assert sorted({r['defect'] for r in records}) == sorted(inject.DEFECTS), 'all six kinds still appear'


def test_too_few_face_clips_turns_face_defects_into_other_kinds(tmp_path):
    config = _deliverable_config(tmp_path, faces=1, plain_clips=23, n=24)
    summary = items_mod.build(config, tmp_path / 'out', inject_fn=_stub_inject)
    key = json.loads((tmp_path / 'out' / 'key.json').read_text(encoding='utf-8'))['items']
    records = [v['defect'] for v in key.values() if v.get('defect')]
    face = [r for r in records if r['defect'] in items_mod.FACE_DEFECTS]
    assert len(records) == 12 and len(face) == 1 and face[0]['rect'], 'the count stays; only one face defect has a face'
    assert summary['shortfalls']['face_defects'].startswith(
        '1 clean clips with a face box, 4 face defects wanted; 3 became'
    )
    others = [r['defect'] for r in records if r['defect'] not in items_mod.FACE_DEFECTS]
    assert max(others.count(k) for k in set(others)) - min(others.count(k) for k in set(others)) <= 1, (
        'still as even as possible'
    )
