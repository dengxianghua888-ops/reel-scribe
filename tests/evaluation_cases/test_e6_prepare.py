"""evals/e6/prepare.py: an opening, its transcript and observations become a Work, a profile and a pack assignment."""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import random

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(ROOT / 'tests' / 'runtime'))
sys.path.insert(0, str(ROOT / 'evals' / 'e6'))
import content_signals as cs  # noqa: E402
import editing_runtime as runtime  # noqa: E402
import speech_like  # noqa: E402
import style_pack_compile as spc  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prepare = _load('e6_prepare', ROOT / 'evals' / 'e6' / 'prepare.py')
b1a = _load('e6_b1a', ROOT / 'evals' / 'e6' / 'b1a.py')

pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg and ffprobe required'
)

SENTENCES = [
    ['这款', '手机', '重量', '是', '187', '克'],
    ['屏幕', '6.7', '英寸'],
    ['电池', '容量', '5000', '毫安时'],
    ['续航', '从', '8', '小时', '提升', '到', '12', '小时'],
    ['但是', '我', '觉得', '它', '太', '重', '了'],
    ['其实', '轻', '才', '是', '好', '手机'],
    ['价格', '是', '3999', '元'],
    ['这', '是', '我', '的', '结论'],
]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture(scope='module')
def opening(tmp_path_factory):
    pytest.importorskip('numpy')
    tools = runtime.Tools()
    base = tmp_path_factory.mktemp('e6prep')
    cache, out = base / 'cache', base / 'out'
    cache.mkdir()
    spec, n = [], 0
    for sentence in SENTENCES:
        for k, text in enumerate(sentence):
            n += 1
            spec.append({'id': f'w{n:03d}', 'text': text, **({'pause_ms': 600} if k == len(sentence) - 1 else {})})
    words, duration = speech_like.build_words(base / 'voice.wav', tools, spec)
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
            f'color=c=0x445566:s=640x360:r=25:d={duration + 1.5}',
            '-i',
            str(base / 'voice.wav'),
            '-map',
            '0:v',
            '-map',
            '1:a',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-c:a',
            'aac',
            '-af',
            'apad',
            '-t',
            f'{duration + 1.5}',
            str(cache / 'open.mp4'),
        ],
        check=True,
    )
    ends = {s[-1] for s in SENTENCES}
    transcript = {
        'schema': 'word-transcript/1',
        'language': 'zh',
        'timing': 'model-aligned',
        'words': [
            {
                'id': w['id'],
                'text': w['text']
                + (
                    '。'
                    if w['text'] in ends
                    and i + 1 < len(words)
                    and words[i + 1]['start'] - w['end'] > 0.5
                    or i == len(words) - 1
                    else ''
                ),
                'start': w['start'],
                'end': w['end'],
                'speaker': 'unknown',
                'confidence': 0.9,
            }
            for i, w in enumerate(words)
        ],
    }
    folder = out / 'c1'
    (folder / 'asr').mkdir(parents=True)
    path = folder / 'asr' / 'transcript.json'
    path.write_text(json.dumps(transcript, ensure_ascii=False), encoding='utf-8')
    ids = {w['text']: w['id'] for w in reversed(transcript['words'])}  # first occurrence of each text
    by_sentence, cursor = [], 0
    for sentence in SENTENCES:
        by_sentence.append([w['id'] for w in transcript['words'][cursor : cursor + len(sentence)]])
        cursor += len(sentence)
    observations = {
        'schema': 'content-observations/1',
        'transcript_sha256': sha(path),
        'model_identity': 'test-model 1',
        'observations': [
            {'type': 'turn', 'word_ids': [ids['但是']], 'confidence': 0.8},
            {'type': 'claim', 'word_ids': by_sentence[4][1:], 'confidence': 0.8},
            {'type': 'turn', 'word_ids': [ids['其实']], 'confidence': 0.8},
            {'type': 'claim', 'word_ids': by_sentence[5][1:], 'confidence': 0.85},
            {'type': 'claim', 'word_ids': by_sentence[7], 'confidence': 0.7},
        ],
    }
    (folder / 'observations.json').write_text(json.dumps(observations, ensure_ascii=False), encoding='utf-8')
    entry = {
        'id': 'c1',
        'title': 'File:测试口播.webm',
        'notice': '“测试口播” by 测试, CC BY 3.0',
        'segment': {'file': 'open.mp4', 'sha256': sha(cache / 'open.mp4')},
        'e6': {'unit': 1, 'review': 'ok'},
    }
    return {'tools': tools, 'cache': cache, 'out': out, 'entry': entry, 'transcript': transcript, 'duration': duration}


@pytest.fixture(scope='module')
def prepared(opening):
    original = prepare.MIN_CUT_S
    prepare.MIN_CUT_S = 5.0  # the synthetic opening is about 20 s
    try:
        record = prepare.prepare(
            opening['entry'],
            opening['cache'],
            opening['out'],
            opening['tools'],
            prepare.arms.load_definition(),
            detector=lambda gray: [(40, 60, 70, 90)],
            allow_font_substitute=True,
        )
    finally:
        prepare.MIN_CUT_S = original
    return record


def test_the_cut_runs_from_the_first_word_to_a_sentence_end(opening, prepared):
    words = opening['transcript']['words']
    start, end = prepared['cut']['window']
    assert prepared['cut']['end'] == 'sentence'
    assert words[0]['start'] - 0.3 <= start <= words[0]['start'] and words[-1]['end'] <= end <= words[-1]['end'] + 0.4
    assert abs(start * 25 - round(start * 25)) < 1e-6 and abs(end * 25 - round(end * 25)) < 1e-6, 'whole frames'


def test_the_work_has_one_clip_and_sentence_captions(opening, prepared):
    head = prepare.write_channel._read(prepared['work']['store'])
    doc = head['document']
    assert head['version'] == prepared['work']['version'] and head['work_id'] == 'e6-c1'
    assert [c['id'] for c in doc['plan']['clips']] == ['c1']
    cues = sorted(doc['captions'].values(), key=lambda c: c['start'])
    assert len(cues) == prepared['cut']['captions'] >= len(SENTENCES)
    assert all(a['end'] <= b['start'] for a, b in zip(cues, cues[1:], strict=False))
    assert cues[0]['text'] == '这款手机重量是187克' and not any(c['text'][-1] in '。，' for c in cues)
    assert Path(doc['plan']['sources']['talk']['path']).parent == Path(prepared['work']['store']).parent / 'media'


def test_the_profile_carries_rules_observations_faces_and_follows_the_schema(prepared):
    profile = json.loads(Path(prepared['profile']).read_text(encoding='utf-8'))
    jsonschema = pytest.importorskip('jsonschema')
    assert jsonschema
    prepare.validate_profile(profile)
    with pytest.raises(ValueError, match='PROFILE_SCHEMA'):
        prepare.validate_profile(dict(profile, derived={**profile['derived'], 'free_side': 'up'}))
    assert prepared['signals'] == {'numeric': 6, 'spec_pair': 5, 'turn': 2, 'claim': 3}
    assert [p['fields']['label'] for p in profile['signals'] if p['type'] == 'spec_pair'] == [
        '重量',
        '屏幕',
        '容量',
        '续航',
        '价格',
    ]
    assert (
        prepared['model_observations']['model_identity'] == 'test-model 1'
        and not prepared['model_observations']['issues']
    )
    assert profile['derived']['free_side'] == 'right' and profile['visual']['subject_tracks'][0]['kind'] == 'face'
    assert profile['derived']['argument_ratio'] == round(3 / 8, 4)
    assert profile['work']['version'] == prepared['work']['version'] and profile['context']['goal'] == prepare.GOAL
    assert 0.08 <= profile['audio']['pause_ratio'] and profile['audio']['speech_rate_cps'] > 3


def test_packs_are_assigned_by_eligibility_and_fit_and_the_compiler_schedules_events(prepared):
    packs = prepared['packs']
    assert prepared['assigned'] == ['speech-bold-statement@0.1.0', 'speech-spec-redline@0.1.0']
    assert packs['speech-notebook-companion@0.1.0']['fit'] < 0.35, 'too many figures for hand-written notes'
    profile = json.loads(Path(prepared['profile']).read_text(encoding='utf-8'))
    doc = prepare.write_channel._read(prepared['work']['store'])['document']
    plan = spc.compile_pack('speech-spec-redline@0.1.0', profile, spc.edit_map_from_document(doc), 640, 360, root=ROOT)
    assert sum(1 for e in plan['events'] if e['status'] == 'SCHEDULED') >= 3


def test_summary_writes_b1a_materials_and_arms_lines(opening, prepared):
    per_pack = prepare.summary([prepared], opening['out'])
    assert per_pack == {'speech-bold-statement@0.1.0': 1, 'speech-spec-redline@0.1.0': 1}
    materials = json.loads((opening['out'] / 'materials.json').read_text(encoding='utf-8'))
    assert materials[0]['brief'] == prepare.BRIEF and materials[0]['aspect'] == '16:9'
    work = b1a.read_work(materials[0])
    assert work['version'] == prepared['work']['version'] and work['clips'] == 'clips:c1..c1'
    line = (opening['out'] / 'arms.sh').read_text(encoding='utf-8').splitlines()[-1]
    assert (
        '--packs speech-bold-statement@0.1.0,speech-spec-redline@0.1.0' in line
        and f'--version {work["version"]}' in line
    )
    public = json.dumps(prepare.public_summary([prepared]), ensure_ascii=False)
    assert str(opening['out']) not in public and '这款' not in public, 'no local paths, no transcript text'
    assert json.loads(public)['per_pack'] == per_pack
    assert json.loads(public)['captions_passed'] == 1 and json.loads(public)['caption_failures'] == {}


def test_the_summary_says_which_captions_break_the_release_rules_without_quoting_them(prepared):
    """Checked on the shared captions of every material, with no render; what goes public names cues, never their text."""
    doc = prepare.write_channel._read(prepared['work']['store'])['document']
    assert prepared['caption_checks'] == prepare.arms.caption_checks(doc)
    first = sorted(doc['captions'])[0]
    doc['captions'][first]['text'] = '（这款手机重量是一百八十七克而且说得飞快一口气不停（'
    checks = prepare.arms.caption_checks(doc)
    assert {'caption-reading-speed', 'caption-line-length'} <= set(checks['B0']['failed'])
    assert '手机' in str(checks['typography']['failed']) or '不停' in str(checks['typography']['failed'])
    public = prepare.public_summary([prepared, {**prepared, 'id': 'c2', 'caption_checks': checks}])
    assert public['captions_passed'] == 1 and public['caption_failures']['caption-reading-speed'] == 1
    row = public['materials'][1]['caption_checks']
    assert first in row['B0']['caption-reading-speed'] and row['typography'] == sorted(checks['typography']['failed'])
    text = json.dumps(public, ensure_ascii=False)
    assert '手机' not in text and '不停' not in text


def test_the_codex_answer_script_passes_the_prompt_and_keeps_the_events(tmp_path):
    fake = tmp_path / 'codex'
    fake.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" > "$SEEN"\nwhile [ "$1" != --output-last-message ]; do shift; done\n'
        'cat > "$2"\necho \'{"type":"turn.completed","usage":{"input_tokens":7}}\'\necho note >&2\n',
        encoding='utf-8',
    )
    fake.chmod(0o755)
    logs = tmp_path / 'observe log'
    env = {**os.environ, 'SEEN': str(tmp_path / 'seen'), 'EVAL_CODEX_BIN': str(fake), 'E6_OBSERVE_LOG': str(logs)}
    command = ['sh', str(ROOT / 'evals' / 'e6' / 'observe_codex.sh')]
    env.update(E6_MODEL='some-model', E6_EFFORT='medium')
    for text in ('问题一', '问题二'):
        done = subprocess.run(command, input=text, env=env, capture_output=True, text=True)
        assert (done.returncode, done.stdout, done.stderr) == (0, text, '')
    seen = (tmp_path / 'seen').read_text(encoding='utf-8').split('\n')
    assert seen[seen.index('--model') + 1] == 'some-model' and seen[seen.index('--effort') + 1] == 'medium'
    assert len(list(logs.glob('call-*/events.jsonl'))) == 2
    env.pop('E6_MODEL')
    refused = subprocess.run(command, input='x', env=env, capture_output=True, text=True)
    assert refused.returncode != 0 and 'E6_MODEL' in refused.stderr


def test_arms_lines_keep_paths_with_spaces_whole(tmp_path):
    """Each path reaches arms.py as one argument, and $E6_RUNS is still expanded by the shell."""
    folder = tmp_path / 'e6 review' / 'c 1'
    record = {
        'id': 'c1',
        'assigned': ['speech-spec-redline@0.1.0'],
        'review': 'ok',
        'aspect': '16:9',
        'work': {'store': str(folder / 'work.sqlite3'), 'version': 'v1'},
        'profile': str(folder / 'profile.json'),
    }
    prepare.summary([record], tmp_path / 'e6 review')
    stub = tmp_path / 'bin' / 'python3'
    stub.parent.mkdir()
    stub.write_text('#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done\n', encoding='utf-8')
    stub.chmod(0o755)
    env = {
        **os.environ,
        'PATH': f'{stub.parent}{os.pathsep}{os.environ["PATH"]}',
        'E6_RUNS': str(tmp_path / 'runs dir'),
    }
    args = subprocess.run(
        ['sh', str(tmp_path / 'e6 review' / 'arms.sh')], env=env, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    assert args == [
        'evals/e6/arms.py',
        '--store',
        str(folder / 'work.sqlite3'),
        '--version',
        'v1',
        '--profile',
        str(folder / 'profile.json'),
        '--material',
        'c1',
        '--out',
        str(tmp_path / 'runs dir' / 'c1'),
        '--packs',
        'speech-spec-redline@0.1.0',
    ]


def test_the_arms_line_builds_every_arm_on_the_prepared_work(prepared, tmp_path, monkeypatch):
    """What arms.sh runs, from a working folder with a relative --out: B1-P equals the prepared head (prepare.py already
    uses the baseline captions), so it is rendered as the head; the pack arm is rendered as a candidate."""
    style_tests = _load('e6_prepare_style_tests', ROOT / 'tests' / 'runtime' / 'test_style_apply.py')
    arms = prepare.arms
    if not style_tests._font_available():
        pytest.skip('fonts-noto-cjk is required (CI installs it)')
    profile = json.loads(Path(prepared['profile']).read_text(encoding='utf-8'))
    monkeypatch.setattr(arms.style_apply, 'RENDERER', style_tests.fake_renderer([]))
    monkeypatch.chdir(tmp_path)
    manifest = arms.build(
        prepared['work']['store'],
        prepared['work']['version'],
        profile,
        'c1',
        'runs/E6/c1',
        runtime.Tools(),
        packs=['speech-spec-redline@0.1.0'],
        seed=1,
        allow_font_substitute=True,
    )
    out = tmp_path / 'runs' / 'E6' / 'c1'
    head = prepare.write_channel._read(prepared['work']['store'])['document']
    b1p = json.loads((out / 'B1-P' / 'candidate.json').read_text(encoding='utf-8'))['document']
    assert b1p == head, 'prepare.py built the Work with the baseline captions and no style layers'
    assert sorted(manifest['arms']) == ['B1-P', 'speech-spec-redline@0.1.0']
    requests = {
        arm: json.loads((out / arms.arm_folder(arm) / 'render' / 'request.json').read_text(encoding='utf-8'))
        for arm in ('B1-P', 'speech-spec-redline@0.1.0')
    }
    assert 'preview_candidate' not in requests['B1-P'] and 'preview_candidate' in requests['speech-spec-redline@0.1.0']
    assert all(
        Path(a['delivered']['path']).is_file() and Path(a['delivered']['path']).is_absolute()
        for a in manifest['arms'].values()
    )
    for made in manifest['arms'].values():  # what decide.py reads for the technical gate
        assert made['same_cut'] and made['release_checks']['B0'] == {'status': 'PASSED', 'failed': {}, 'not_run': []}


def _speech(rng, rate, seconds=40):
    """Made-up words at ``rate`` characters a second, with commas and pauses where people make them."""
    at, words = 0.4, []
    while at < seconds:
        left = rng.randint(12, 38)
        while left > 0:
            size = min(left, rng.choice((1, 2, 2, 2, 3)))
            left -= size
            comma, took = left > 0 and rng.random() < 0.14, size / rate * rng.uniform(0.8, 1.2)
            mark = '，' if comma else '' if left else '。'
            words.append({'text': '字' * size + mark, 'start': round(at, 3), 'end': round(at + took, 3)})
            at += took + (rng.uniform(0.05, 0.35) if comma else 0 if left else rng.uniform(0.2, 0.7))
    return words


@pytest.mark.parametrize('size', ((1920, 1080), (1080, 1920)))
@pytest.mark.parametrize('rate', (3, 4.5, 6))
def test_the_shared_captions_pass_the_release_gate_at_ordinary_speed(size, rate):
    """They are on every version: a rule they broke would hold back every pack, whatever the viewers say."""
    for seed in range(20):
        words = _speech(random.Random(seed), rate)
        start, end, _ = prepare.cut_window(words, words[-1]['end'] + 1.5)
        cues = prepare.caption_cues(words, start, end, portrait=size[1] > size[0])
        shown = [
            {'id': k, 'timeline_start': c['start'], 'timeline_end': c['end'], 'text': c['text']}
            for k, c in cues.items()
        ]
        rows = prepare.review_gates.b0_captions(shown, None, size, prepare.FPS)
        assert not [r for r in rows if r['status'] == 'fail'], seed
        said = sum(prepare.review_gates.count_chars(w['text']) for w in words if w['end'] <= end)
        assert sum(prepare.review_gates.count_chars(c['text']) for c in shown) == said, 'no word is lost'


def test_units_order_and_review_filter():
    lock = {
        'files': [
            {'id': 'a', 'e6': {'unit': 2, 'review': 'ok'}},
            {'id': 'b', 'e6': {'skip': 'verify failed'}},
            {'id': 'c', 'e6': {'unit': 1, 'review': 'pending'}},
        ]
    }
    assert [f['id'] for f in prepare.units(lock)] == ['c', 'a']
    assert [f['id'] for f in prepare.units(lock, reviewed_only=True)] == ['a']


def test_a_relative_output_folder_still_builds_the_work(opening, tmp_path, monkeypatch):
    """`build --out runs/e6` hands a relative folder down; the Work store must be absolute before the Work is made,
    or work_version refuses it with ABSOLUTE_STORE_PATH_REQUIRED and the whole batch stops."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(prepare, 'MIN_CUT_S', 5.0)  # the synthetic opening is about 20 s
    head, cut = prepare.build_work(
        opening['entry'],
        opening['cache'] / 'open.mp4',
        opening['transcript']['words'],
        Path('runs') / 'e6' / 'c1',
        opening['tools'],
        prepare.arms.load_definition(),
        True,
    )
    folder = (tmp_path / 'runs' / 'e6' / 'c1').resolve()
    assert head['work_id'] == 'e6-c1' and (folder / 'state' / 'work.sqlite3').is_file()
    assert Path(head['document']['plan']['sources']['talk']['path']) == folder / 'state' / 'media' / 'talk.mp4'
    assert not (folder / 'work-init').exists(), 'the scratch folder is removed after init'


def test_a_changed_opening_is_refused(opening, tmp_path):
    entry = dict(opening['entry'], segment={'file': 'open.mp4', 'sha256': '0' * 64})
    with pytest.raises(prepare.PrepareError, match='MEDIA_CHANGED'):
        prepare.media_path(entry, opening['cache'])


def test_a_saved_transcript_is_reused_only_for_the_same_media_and_locks(opening, tmp_path, monkeypatch):
    media = opening['cache'] / 'open.mp4'
    model, environment = tmp_path / 'model.lock.json', tmp_path / 'env.lock.json'
    model.write_text('{"schema": "local-asr-model/1"}', encoding='utf-8')
    environment.write_text('{"schema": "asr-environment/1"}', encoding='utf-8')
    asr = tmp_path / 'out' / 'c1' / 'asr'
    asr.mkdir(parents=True)
    shutil.copyfile(opening['out'] / 'c1' / 'asr' / 'transcript.json', asr / 'transcript.json')
    prepare.write(
        asr / 'asr-result.json',
        {
            'state': 'MODEL_TRANSCRIPT_READY',
            'transcript': {'path': str(asr / 'transcript.json'), 'sha256': sha(asr / 'transcript.json')},
        },
    )
    prepare.write(
        asr / 'input-binding.json',
        {'source': prepare.ref(media), 'model_lock': prepare.ref(model), 'environment_lock': prepare.ref(environment)},
    )
    runs = []
    monkeypatch.setattr(
        prepare.runtime,
        'run',
        lambda request, folder, tools: runs.append(folder) or {'status': 'FAILED', 'error': 'stub'},
    )

    def again():
        return prepare.transcribe(
            opening['entry'], opening['cache'], tmp_path / 'out', model, environment, opening['tools']
        )

    assert again() == {'id': 'c1', 'state': 'MODEL_TRANSCRIPT_READY', 'resumed': True} and not runs
    model.write_text('{"schema": "local-asr-model/1", "revision": "other"}', encoding='utf-8')
    assert again()['state'] == 'FAILED' and len(runs) == 1, 'another model lock is a new transcription'
    assert (tmp_path / 'out' / 'c1' / 'asr.failed-1' / 'transcript.json').is_file()
    stale = tmp_path / 'out' / 'c1' / 'asr.failed-1'
    shutil.rmtree(asr, ignore_errors=True)
    stale.rename(asr)
    prepare.write(
        asr / 'input-binding.json',
        {'source': prepare.ref(media), 'model_lock': prepare.ref(model), 'environment_lock': prepare.ref(environment)},
    )
    (asr / 'transcript.json').write_text('{}', encoding='utf-8')
    assert again()['state'] == 'FAILED' and len(runs) == 2, 'a transcript that changed after the run is not reused'


def test_observe_runs_a_host_and_keeps_only_a_valid_answer(opening, tmp_path):
    folder = tmp_path / 'c1'
    shutil.copytree(opening['out'] / 'c1' / 'asr', folder / 'asr')
    transcript = json.loads((folder / 'asr' / 'transcript.json').read_text(encoding='utf-8'))
    first = transcript['words'][0]['id']
    answer = {
        'schema': 'content-observations/1',
        'transcript_sha256': sha(folder / 'asr' / 'transcript.json'),
        'model_identity': 'stub-host',
        'observations': [{'type': 'chapter_boundary', 'word_ids': [first], 'confidence': 0.6}],
    }
    host = tmp_path / 'host.py'
    host.write_text(
        'import json, sys\nsys.stdin.read()\nprint(json.dumps({"result": "```json\\n" + json.dumps(%s) + "\\n```"}))\n'
        % json.dumps(answer, ensure_ascii=False),
        encoding='utf-8',
    )
    report = prepare.observe(folder, [sys.executable, str(host)])
    assert report == {'kept': 1, 'issues': [], 'model_identity': 'stub-host'}
    assert json.loads((folder / 'observations.json').read_text(encoding='utf-8'))['model_identity'] == 'stub-host'
    assert '[' + first + ']' in (folder / 'observe.prompt.md').read_text(encoding='utf-8')
    host.write_text('print("no json here")\n', encoding='utf-8')
    (folder / 'observations.json').unlink()
    with pytest.raises(cs.SignalError, match='OBSERVATIONS_NOT_FOUND'):
        prepare.observe(folder, [sys.executable, str(host)])
    assert not (folder / 'observations.json').exists()


def test_observations_for_an_older_transcript_are_asked_again(opening, tmp_path, capsys):
    """A transcript redone after a lock change keeps the folder's old observations.json: observe replaces it instead
    of skipping, and build refuses that one material (OBSERVATIONS_STALE) without stopping the batch."""
    out = tmp_path / 'out'
    shutil.copytree(opening['out'] / 'c1' / 'asr', out / 'c1' / 'asr')
    transcript = out / 'c1' / 'asr' / 'transcript.json'
    first = json.loads(transcript.read_text(encoding='utf-8'))['words'][0]['id']
    old = {
        'schema': 'content-observations/1',
        'transcript_sha256': '0' * 64,
        'model_identity': 'old-host',
        'observations': [],
    }
    (out / 'c1' / 'observations.json').write_text(json.dumps(old), encoding='utf-8')
    assert not prepare.observations_current(out / 'c1')
    with pytest.raises(prepare.PrepareError, match='OBSERVATIONS_STALE'):
        prepare.prepare(
            opening['entry'],
            opening['cache'],
            out,
            opening['tools'],
            prepare.arms.load_definition(),
            detector=lambda gray: [],
            allow_font_substitute=True,
        )
    lock = tmp_path / 'lock.json'
    lock.write_text(json.dumps({'files': [opening['entry']]}), encoding='utf-8')
    answer = {
        'schema': 'content-observations/1',
        'transcript_sha256': sha(transcript),
        'model_identity': 'new-host',
        'observations': [{'type': 'chapter_boundary', 'word_ids': [first], 'confidence': 0.6}],
    }
    host = tmp_path / 'host.py'
    host.write_text(
        'import json, sys\nsys.stdin.read()\nprint(json.dumps(%s))\n' % json.dumps(answer, ensure_ascii=False),
        encoding='utf-8',
    )
    assert (
        prepare.main(
            [
                'observe',
                '--lock',
                str(lock),
                '--out',
                str(out),
                '--host-command',
                json.dumps([sys.executable, str(host)]),
            ]
        )
        == 0
    )
    assert json.loads((out / 'c1' / 'observations.json').read_text(encoding='utf-8'))['model_identity'] == 'new-host'
    assert prepare.observations_current(out / 'c1')
    capsys.readouterr()
    assert (
        prepare.main(
            [
                'observe',
                '--lock',
                str(lock),
                '--out',
                str(out),
                '--host-command',
                json.dumps([sys.executable, '-c', 'raise SystemExit(3)']),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out.splitlines()[-1])['report'] == [], (
        'a current answer is kept, the host not run'
    )


def test_the_medium_face_is_found_in_user_font_folders(tmp_path):
    arms = prepare.arms
    (tmp_path / 'fonts').mkdir()
    (tmp_path / 'fonts' / 'NotoSansCJKsc-Medium.otf').write_bytes(b'not a real font')
    definition = dict(arms.load_definition())
    definition['captions'] = dict(definition['captions'], font_files=[str(tmp_path / 'missing.ttc')])
    font, family, deviation = arms.baseline_font(definition, dirs=[str(tmp_path / 'fonts')])
    assert (
        font['path'].endswith('NotoSansCJKsc-Medium.otf') and family == 'Noto Sans CJK SC Medium' and deviation is None
    )
