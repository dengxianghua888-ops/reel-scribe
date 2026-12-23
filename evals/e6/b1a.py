#!/usr/bin/env python3
"""E6 B1-A: the same task without style packs or method cards (architecture v2 R1.10).

B1-A answers "is a style pack better than the model's own judgment?" (05 chapter): same model,
same tools, same material, only the task. For each material this writes a task-spec/1 and one
prompt, and for all materials one eval-run-manifest/1 for evals/harness/run.py. The host
command is yours; it must load evals/variants/no-pack/ as the entry instead of the plugin's,
so no scenario card, method card or style pack is in reach. The arm's environment says so
(EDITING_SKILL_VARIANT=no-pack), runs the drilldown tier and hides the style-card and guide
retrieval tools (EDITING_SKILL_HIDE_TOOLS; E6 decision D1). Components stay reachable directly:
invoke style_components, then edit_apply add_component (decision D2).

materials.json: [{"id", "initial_state": dir with the Work store, "store": its path inside that dir,
                  "brief": the user's words, "aspect"}]; work id, head version, document digest and the
                  clip range to freeze are read from the store.

Each run gets its own Work (host.setup, `b1a.py setup`): the harness copies the initial state, but the Work
inside names its media by absolute paths under the preparation folder, which the grouped tools refuse as
outside the run's workspace. Setup re-creates the Work in the run's work directory with every such path moved
to the copy there, rewrites the prompt to the new version and records the binding in <run_dir>/work-binding.json.

  python3 evals/e6/b1a.py materials.json --out runs/E6/b1a \
      --host-command '["claude","-p","@{prompt_file}","--output-format","json"]' --fixed '{"model":"..."}'
"""

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'evals' / 'harness'))
sys.path.insert(0, str(ROOT / 'runtime'))
import run as harness  # noqa: E402
import editing_runtime as runtime  # noqa: E402
import work_ops  # noqa: E402
import write_channel  # noqa: E402

HIDDEN = 'style_search,style_card,guide_search'  # E6 D1: retrieval of style cards and scenario/method cards
PROMPT = """{brief}

这条口播已经剪好：本地作品 {store}（作品 {work_id}，版本 {version_short}）。请为它做发布用的包装——字幕样式、图形、影调由你判断，目标画幅 {aspect}。
不要改动剪辑：片段、顺序、时长与原声都保持不变。完成后经写入通道提交，并导出成片。
"""


def read_work(material):
    head = write_channel._read(Path(material['initial_state']) / material['store'])
    clips = [c['id'] for c in head['document']['plan']['clips']]
    return {
        'work_id': head['work_id'],
        'version': head['version'],
        'document_sha256': head['document_sha256'],
        'clips': f'clips:{clips[0]}..{clips[-1]}',
    }


def task_spec(material, work):
    return {
        'schema': 'task-spec/1',
        'task_id': 'e6-b1a-' + material['id'],
        'request': material['brief'],
        'delivery_mode': {'value': 'render', 'source': 'context'},
        'scenario': {'id': 'adhoc', 'status': 'adhoc', 'selected_by': 'explicit-request'},
        'production_route': {'route': 'EDIT', 'rework_unit': '包装（字幕样式、图形、影调）'},
        'frozen': [
            {'target': work['clips'], 'phrase': '不要改动剪辑：片段、顺序、时长', 'source': 'context'},
            {'target': 'duration', 'phrase': '时长保持不变', 'source': 'context'},
        ],
        'negations': [],
        'style_intent': [{'phrase': material['brief'], 'source': 'utterance'}],
        'budget': {'per_batch_confirmation': True},
        'state_authority': 'local-work',
        'work': {k: work[k] for k in ('work_id', 'version', 'document_sha256')},
        'cards': [],
        'missing': [],
    }


def build(materials, out, host_command, fixed, repeats=1, timeout_s=3600):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tasks = []
    for material in materials:
        work = read_work(material)
        spec = task_spec(material, work)
        (out / f'{spec["task_id"]}.task.json').write_text(
            json.dumps(spec, ensure_ascii=False, indent=1) + '\n', encoding='utf-8'
        )
        prompt = PROMPT.format(
            brief=material['brief'],
            store=material['store'],
            work_id=work['work_id'],
            version_short=work['version'][:12],
            aspect=material['aspect'],
        )
        tasks.append(
            {
                'id': spec['task_id'],
                'prompt': prompt,
                'initial_state': str(Path(material['initial_state']).resolve()),
                'store': material['store'],
                'tree_sha256': harness.tree_sha256(material['initial_state']),
            }
        )
    manifest = {
        'schema': 'eval-run-manifest/1',
        'experiment': 'E6',
        'prereg': 'evals/prereg/E6.md',
        'repeats': repeats,
        'fixed': {**fixed, 'cards': 'none', 'style_packs': 'none', 'entry': 'evals/variants/no-pack/SKILL.md'},
        'host': {
            'command': host_command,
            'timeout_s': timeout_s,
            'env': {},
            'setup': [
                'python3',
                str(Path(__file__).resolve()),
                'setup',
                '{manifest_dir}/manifest.json',
                '{task}',
                '{workdir}',
                '{run_dir}',
                '{prompt_file}',
            ],
        },
        'arms': [
            {
                'id': 'B1-A',
                'env': {
                    'EDITING_SKILL_VARIANT': 'no-pack',
                    'EDITING_SKILL_TOOL_EXPOSURE': 'drilldown',
                    'EDITING_SKILL_HIDE_TOOLS': HIDDEN,
                },
            }
        ],
        'tasks': tasks,
    }
    path = out / 'manifest.json'
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    harness.load_manifest(path)  # the harness accepts it
    return manifest


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _relocate(node, origin, workdir, moved):
    """Copy of a Work document with every absolute path under origin moved under workdir (same bytes required)."""
    if isinstance(node, list):
        return [_relocate(item, origin, workdir, moved) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _relocate(value, origin, workdir, moved) for key, value in node.items()}
    path = node.get('path')
    if isinstance(path, str) and Path(path).is_absolute() and origin in Path(path).parents:
        target = workdir / Path(path).relative_to(origin)
        if not target.is_file() or ('sha256' in node and _sha256(target) != node['sha256']):
            raise SystemExit(f'B1A_SETUP_MEDIA_MISSING: {target}')
        out['path'] = str(target)
        moved.append(str(Path(path).relative_to(origin)))
    return out


def setup_run(manifest_path, task_id, workdir, run_dir, prompt_file, tools=None):
    """host.setup for one B1-A run: re-create the copied Work with its media paths in this run's work directory."""
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    task = next(t for t in manifest['tasks'] if t['id'] == task_id)
    origin, workdir, run_dir = (Path(p).resolve() for p in (task['initial_state'], workdir, run_dir))
    store = workdir / task['store']
    head = write_channel._read(store)
    moved = []
    document = _relocate(head['document'], origin, workdir, moved)
    for stale in store.parent.glob(store.name + '*'):  # the store, its -wal/-shm and any .channel ledger
        if stale.is_dir():
            shutil.rmtree(stale)
        else:
            stale.unlink()
    scratch = run_dir / 'b1a-setup'
    scratch.mkdir()
    work_ops.work_version(
        {
            'operation': 'work-version',
            'action': 'init',
            'store': str(store),
            'work_id': head['work_id'],
            'document': document,
            'author': 'agent',
            'message': 'E6 B1-A 本次运行的作品副本（素材指向运行目录）',
        },
        scratch,
        tools or runtime.Tools(),
    )
    shutil.rmtree(scratch)
    new = write_channel._read(store)
    prompt = Path(prompt_file).read_text(encoding='utf-8')
    Path(prompt_file).write_text(prompt.replace(head['version'][:12], new['version'][:12]), encoding='utf-8')
    binding = {
        'schema': 'e6-b1a-run/1',
        'task': task_id,
        'work_id': new['work_id'],
        'prepared_version': head['version'],
        'version': new['version'],
        'document_sha256': new['document_sha256'],
        'relocated': sorted(set(moved)),
    }
    (run_dir / 'work-binding.json').write_text(
        json.dumps(binding, ensure_ascii=False, indent=1) + '\n', encoding='utf-8'
    )
    return binding


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ['setup']:
        print(json.dumps(setup_run(*argv[1:6]), ensure_ascii=False))
        return 0
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('materials')
    parser.add_argument('--out', required=True)
    parser.add_argument('--host-command', required=True, help='JSON argv list with harness placeholders')
    parser.add_argument('--fixed', default='{}', help='JSON: model, reasoning effort, toolset versions ...')
    parser.add_argument('--repeats', type=int, default=1)
    args = parser.parse_args(argv)
    materials = json.loads(Path(args.materials).read_text(encoding='utf-8'))
    manifest = build(materials, args.out, json.loads(args.host_command), json.loads(args.fixed), args.repeats)
    print(
        json.dumps({'status': 'OK', 'tasks': len(manifest['tasks']), 'manifest': str(Path(args.out) / 'manifest.json')})
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
