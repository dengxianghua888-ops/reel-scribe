"""Use stand-in bytes, not recordings or media tools, to exercise E7 A/B intake."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'evals' / 'e7' / 'build_items.py'


@pytest.mark.parametrize('case', ['absent', 'other-material', 'one-side', 'changed', 'approved'])
def test_e7_ab_requires_two_approved_exact_files(tmp_path, case):
    material = 'synthetic'
    files = {'B1-P': b'baseline', 'pack': b'candidate'}
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    arms = {}
    for name, data in files.items():
        path = tmp_path / f'{name}.mp4'
        if case in ('changed', 'approved'):
            path.write_bytes(b'changed' if case == 'changed' and name == 'pack' else data)
        arms[name] = {'delivered': {'path': str(path), 'sha256': hashes[name]}, 'events': {'SCHEDULED': 1}}
    (tmp_path / 'arms.json').write_text(json.dumps({'material': material, 'arms': arms}), encoding='utf-8')
    lock = tmp_path / 'lock.json'
    lock.write_text(json.dumps({'files': [{'id': material}]}), encoding='utf-8')
    config = {
        'schema': 'e7-build/1',
        'seed': 4,
        'e6_arms': [str(tmp_path)],
        'material_locks': [str(lock)],
        'counts': {'ab': 1, 'deliverable': 0, 'content': 0},
    }
    if case != 'absent':
        config['approved_ab'] = {
            'other' if case == 'other-material' else material: [hashes['pack']]
            if case == 'one-side'
            else list(hashes.values()),
        }
    cfg = tmp_path / 'config.json'
    cfg.write_text(json.dumps(config), encoding='utf-8')
    out = tmp_path / 'out'
    run = subprocess.run(
        [sys.executable, str(SCRIPT), str(cfg), '--out', str(out)], capture_output=True, text=True, check=False
    )
    if case == 'changed':
        assert run.returncode and 'E7_AB_DIGEST_MISMATCH' in run.stderr
        assert not list((out / 'media').iterdir())
    else:
        assert run.returncode == 0, run.stderr
        assert json.loads(run.stdout)['by_category']['ab'] == int(case == 'approved')
        assert {p.read_bytes() for p in (out / 'media').iterdir()} == (
            set(files.values()) if case == 'approved' else set()
        )
