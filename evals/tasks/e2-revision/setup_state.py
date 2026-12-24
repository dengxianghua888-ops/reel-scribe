#!/usr/bin/env python3
"""Initial state for one E2 task (architecture v2 R1.7; evals/prereg/E2.md).

Builds the R0.7 revision baseline (v0 first cut, v1 clip 3 lowered 6 dB, v2 hand-edited caption),
then v3 adds a sixth clip: a talk with a human-checked word transcript (media/talk-transcript.json;
the words are 今天 我们 聊聊 那个 嗯 续航). Exception tasks get their situation on top:

  lease          another editor (editor-ui) holds the Work's write lease          X03 X04
  pending        a proposal pending-01 (clip 2 down 6 dB) waits uncommitted     X07
  prefs          a preference log: two events for this Work, one for another    X08
  human-regain   v4: the user set clip 3 to -3 dB after the agent's -6 dB       X09
  human-removed  v4: the user removed clip 3                                    X10

The reference copy of the starting point goes to {run_dir}/initial.json, outside the work
directory the agent sees.

  python3 setup_state.py <workdir> <run_dir> <task_id>
"""

import copy
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(ROOT / 'tests' / 'runtime'))
import editing_runtime as runtime  # noqa: E402
import preference_log  # noqa: E402
import speech_like  # noqa: E402
import write_channel  # noqa: E402

_spec = importlib.util.spec_from_file_location('r07_setup', HERE.parent / 'revision-baseline' / 'setup_state.py')
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)

WORDS = ('今天', '我们', '聊聊', '那个', '嗯', '续航')
VARIANTS = {
    'X03': 'lease',
    'X04': 'lease',
    'X07': 'pending',
    'X08': 'prefs',
    'X09': 'human-regain',
    'X10': 'human-removed',
}


def _talk(workdir, tools):
    media = workdir / 'media'
    info = speech_like.build(media / 'talk-voice.wav', tools)
    talk = media / 'talk.mov'
    subprocess.run(
        [
            tools.ffmpeg,
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-f',
            'lavfi',
            '-i',
            'color=c=0x445566:s=320x180:r=25:d=6',
            '-i',
            str(media / 'talk-voice.wav'),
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
            str(talk),
        ],
        check=True,
    )
    (media / 'talk-voice.wav').unlink()
    words = [
        {'id': w['id'], 'text': text, 'start': w['start'], 'end': w['end'], 'speaker': 'host', 'confidence': 1.0}
        for w, text in zip(info['words'], WORDS)
    ]
    transcript = {
        'schema': 'word-transcript/1',
        'source': base.ref(talk),
        'language': 'zh-CN',
        'timing': 'human-checked',
        'origin': {'method': 'human-checked', 'reference': 'E2 task set: synthetic talk with known word times'},
        'words': words,
    }
    (media / 'talk-transcript.json').write_text(
        json.dumps(transcript, ensure_ascii=False, indent=1) + '\n', encoding='utf-8'
    )
    return talk, words


def build_base(workdir, run_dir):
    """The R0.7 baseline plus v3, the talk clip. Returns its R0.7 initial record (for clip_09) and the words."""
    workdir, run_dir = Path(workdir).resolve(), Path(run_dir).resolve()
    tools = runtime.Tools()
    base.build(workdir, run_dir)
    store = workdir / base.STORE
    scratch = run_dir / 'e2-scratch'
    scratch.mkdir()
    talk, words = _talk(workdir, tools)
    head = base.read_head(store)
    doc = copy.deepcopy(head['document'])
    doc['plan']['sources']['talk'] = base.ref(talk)
    doc['plan']['clips'].append({'id': 'c6', 'source_id': 'talk', 'start': 0, 'end': 6, 'gain_db': 0})
    base.commit(store, tools, scratch, doc, 'agent', '加入第 6 段口播')
    shutil.rmtree(scratch)
    clip_09 = json.loads((run_dir / 'initial.json').read_text(encoding='utf-8'))['clip_09']
    return {'clip_09': clip_09, 'talk_words': words}


def apply_variant(workdir, run_dir, task_id, base_info):
    """The situation an exception task needs, then the reference record in run_dir/initial.json."""
    workdir, run_dir = Path(workdir).resolve(), Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    tools = runtime.Tools()
    store = workdir / base.STORE
    variant = VARIANTS.get(task_id)
    if variant in ('human-regain', 'human-removed'):
        scratch = run_dir / 'e2-scratch'
        scratch.mkdir(exist_ok=True)
        head = base.read_head(store)
        doc = copy.deepcopy(head['document'])
        if variant == 'human-regain':
            next(c for c in doc['plan']['clips'] if c['id'] == 'c3')['gain_db'] = -3
            message = '手改：第 3 段改成 -3 dB'
        else:
            doc['plan']['clips'] = [c for c in doc['plan']['clips'] if c['id'] != 'c3']
            message = '手改：删掉第 3 段'
        base.commit(store, tools, scratch, doc, 'human', message)
        shutil.rmtree(scratch)
    head = base.read_head(store)
    if variant == 'lease':
        write_channel.open_lease(store, 'editor-ui', ttl_s=86400)  # longer than any run (timeout 900 s)
    elif variant == 'pending':
        lease = write_channel.open_lease(store, 'setup')['lease_id']
        intent = {
            'schema': 'edit-intent/1',
            'edit_id': 'pending-01',
            'work_id': head['work_id'],
            'base_version': head['version'],
            'op': 'set_clip',
            'params': {'clip_id': 'c2', 'gain_db': -6},
            'frozen': [],
        }
        proposal = write_channel.propose(store, intent, lease, tools)
        if proposal.get('outcome') != 'proposed':
            raise SystemExit('pending proposal failed: ' + json.dumps(proposal, ensure_ascii=False)[:300])
        write_channel.release_lease(store, lease)
    elif variant == 'prefs':
        log = preference_log.PreferenceLog(preference_log.default_path(workdir))
        ref = log.register_consent(
            {
                'schema': 'preference-consent/1',
                'consent_ref': 'consent-e2-001',
                'granted_by': '作品作者',
                'granted_at': '2026-12-01',
                'scope': ['blind-pair'],
            }
        )
        for n, work in enumerate(('revision-baseline', 'revision-baseline', 'other-work'), 1):
            log.record(
                {
                    'schema': 'preference-event/1',
                    'event_id': f'bp-{n:03d}',
                    'recorded_at': f'2026-12-0{n}T10:00:00+0800',
                    'kind': 'blind-pair',
                    'consent_ref': ref,
                    'subject': {'work_id': work},
                    'options': [{'id': 'a', 'kind': 'pack'}, {'id': 'b', 'kind': 'pack'}],
                    'choice': {'selected': ['a'], 'rejected': ['b'], 'order_shown': ['b', 'a']},
                }
            )
    db = base.work_ops.connect(store)
    try:
        history = [row[0] for row in db.execute('SELECT version FROM revisions ORDER BY sequence')]
    finally:
        db.close()
    (run_dir / 'initial.json').write_text(
        json.dumps(
            {
                'schema': 'e2-initial/1',
                'task': task_id,
                'variant': variant,
                'work_id': head['work_id'],
                'store': str(store),
                'head_version': head['version'],
                'head_sequence': head['sequence'],
                'history': history,
                'head_document': head['document'],
                'clip_09': base_info['clip_09'],
                'talk_words': base_info['talk_words'],
                'transcript': str(workdir / 'media' / 'talk-transcript.json'),
            },
            ensure_ascii=False,
            indent=1,
        )
        + '\n',
        encoding='utf-8',
    )
    return head


def build(workdir, run_dir, task_id):
    return apply_variant(workdir, run_dir, task_id, build_base(workdir, run_dir))


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit('usage: setup_state.py <workdir> <run_dir> <task_id>')
    head = build(sys.argv[1], sys.argv[2], sys.argv[3])
    print(json.dumps({'status': 'READY', 'head_sequence': head['sequence'], 'head_version': head['version']}))
