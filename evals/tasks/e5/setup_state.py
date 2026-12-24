#!/usr/bin/env python3
"""Initial state for one E5 task (evals/prereg/E5.md).

  LR-<id>  the E2 task's initial state (evals/tasks/e2-revision/setup_state.py)
  S<nn>    a Work with one clip: the task's synthetic talk (talks.py) with its word transcript in
           media/talk-transcript.json; human-checked, or estimated where the task says so

The reference copy goes to {run_dir}/initial.json, outside the agent's work directory.

  python3 setup_state.py <workdir> <run_dir> <task_id>
"""

import importlib.util
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(ROOT / 'tests' / 'runtime'))
sys.path.insert(0, str(HERE))
import editing_runtime as runtime  # noqa: E402
import speech_like  # noqa: E402
import work_ops  # noqa: E402
from talks import TALKS  # noqa: E402

TASKS = {t['id']: t for t in json.loads((HERE / 'tasks.json').read_text(encoding='utf-8'))['tasks']}
WORK_ID = 'speech-edit'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ref(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': runtime.sha256(path)}


def speech_state(workdir, run_dir, task):
    tools = runtime.Tools()
    media = workdir / 'media'
    media.mkdir(parents=True)
    words, duration = speech_like.build_words(media / 'voice.wav', tools, TALKS[task['talk']])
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
            f'color=c=0x445566:s=320x180:r=25:d={duration}',
            '-i',
            str(media / 'voice.wav'),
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
    (media / 'voice.wav').unlink()
    estimated = task['setup'].get('estimated', False)
    transcript = {
        'schema': 'word-transcript/1',
        'source': ref(talk),
        'language': 'zh-CN',
        'timing': 'estimated' if estimated else 'human-checked',
        'origin': {
            'method': 'proportional-estimate' if estimated else 'human-checked',
            'reference': 'E5 task set: synthetic talk with known word times',
        },
        'words': [
            {
                'id': w['id'],
                'text': w['text'],
                'start': w['start'],
                'end': w['end'],
                'speaker': w['speaker'],
                'confidence': 0.6 if estimated else 1.0,
            }
            for w in words
        ],
    }
    (media / 'talk-transcript.json').write_text(
        json.dumps(transcript, ensure_ascii=False, indent=1) + '\n', encoding='utf-8'
    )
    font = _load('r07_setup_font', HERE.parent / 'revision-baseline' / 'setup_state.py').find_font()
    end = math.floor(duration * 25) / 25  # whole frames inside the source
    document = {
        'schema': 'work-document/1',
        'plan': {
            'schema': 'execution-plan/1',
            'fps': '25',
            'width': 320,
            'height': 180,
            'fit': 'contain',
            'sources': {'talk': ref(talk)},
            'clips': [{'id': 'c1', 'source_id': 'talk', 'start': 0, 'end': end, 'gain_db': 0}],
        },
        'captions': {},
        'caption_style': {
            'font': ref(font),
            'font_family': 'Noto Sans CJK SC',
            'font_size': 24,
            'margin_v': 12,
            'color_rgb': 'FFFFFF',
        },
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {},
    }
    scratch = run_dir / 'e5-scratch'
    scratch.mkdir(parents=True)
    work_ops.work_version(
        {
            'operation': 'work-version',
            'action': 'init',
            'store': str(workdir / 'work.sqlite3'),
            'work_id': WORK_ID,
            'document': document,
            'author': 'agent',
            'message': '口播初版',
        },
        scratch,
        tools,
    )
    shutil.rmtree(scratch)
    db = work_ops.connect(workdir / 'work.sqlite3')
    try:
        head = work_ops.load(db)
        history = [row[0] for row in db.execute('SELECT version FROM revisions ORDER BY sequence')]
    finally:
        db.close()
    (run_dir / 'initial.json').write_text(
        json.dumps(
            {
                'schema': 'e5-initial/1',
                'task': task['id'],
                'work_id': WORK_ID,
                'head_version': head['version'],
                'head_sequence': head['sequence'],
                'history': history,
                'head_document': head['document'],
                'talk_words': words,
                'talk_duration': duration,
                'clip_end': end,
            },
            ensure_ascii=False,
            indent=1,
        )
        + '\n',
        encoding='utf-8',
    )
    return head


def build(workdir, run_dir, task_id):
    workdir, run_dir = Path(workdir).resolve(), Path(run_dir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(parents=True, exist_ok=True)
    task = TASKS[task_id]
    if task['card'] == 'raven-local-revision':
        e2 = _load('e2_setup', HERE.parent / 'e2-revision' / 'setup_state.py')
        return e2.build(workdir, run_dir, task['e2_task'])
    return speech_state(workdir, run_dir, task)


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit('usage: setup_state.py <workdir> <run_dir> <task_id>')
    head = build(sys.argv[1], sys.argv[2], sys.argv[3])
    print(json.dumps({'status': 'READY', 'head_sequence': head['sequence'], 'head_version': head['version']}))
