"""R1.16: relocated copies count against the repository file they copy; the comparison reports drops."""

import json
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import coverage_baseline  # noqa: E402


def test_copies_fold_onto_the_repository_file_only_when_identical(tmp_path):
    runtime = 'runtime/dependency_discovery.py'
    verified = tmp_path / 'bundle' / runtime
    verified.parent.mkdir(parents=True)
    verified.write_bytes((ROOT / runtime).read_bytes())
    modified = tmp_path / 'edited' / runtime
    modified.parent.mkdir(parents=True)
    modified.write_bytes((ROOT / runtime).read_bytes() + b'\n# changed\n')
    deleted = tmp_path / 'gone' / 'scripts' / 'install_doctor.py'
    folded, counts = coverage_baseline.fold(
        {
            str(ROOT / runtime): [1, 2],
            str(verified): [3],
            str(modified): [4],
            str(deleted): [5],
            str(ROOT / 'tests' / 'packaging' / 'test_counts.py'): [1],
            str(tmp_path / 'elsewhere' / 'unrelated.py'): [1],
        }
    )
    assert folded == {runtime: {1, 2, 3}, 'scripts/install_doctor.py': {5}}
    assert counts == {
        'repository': 1,
        'copies_verified': 1,
        'copies_deleted_unverified': 1,
        'copies_modified_skipped': 1,
        'other_files': 2,
    }


def test_measured_files_cover_the_four_source_directories_without_tests():
    files = list(coverage_baseline.source_files())
    assert {'runtime/write_channel.py', 'scripts/coverage_baseline.py', 'evals/harness/run.py'} <= set(files)
    assert not [f for f in files if '/tests/' in f or 'node_modules' in f]
    assert set(coverage_baseline.STAGE_1) <= set(files)


def _report(**percent):
    modules = {name: {'statements': 100, 'missing': 100 - value, 'percent': value} for name, value in percent.items()}
    return {'commit': 'x', 'totals': {'all': {'statements': 1, 'missing': 0, 'percent': 50.0}}, 'modules': modules}


def test_compare_lists_drops_and_only_strict_mode_fails_on_stage_1(tmp_path):
    baseline = _report(**{'runtime/write_channel.py': 88.0, 'runtime/asr_ops.py': 63.0, 'runtime/gone.py': 10.0})
    current = _report(**{'runtime/write_channel.py': 87.9, 'runtime/asr_ops.py': 50.0, 'runtime/new_ops.py': 0.0})
    result = coverage_baseline.compare(current, baseline)
    assert result['drops'] == [
        {'module': 'runtime/asr_ops.py', 'baseline': 63.0, 'now': 50.0, 'stage_1': False},
        {'module': 'runtime/write_channel.py', 'baseline': 88.0, 'now': 87.9, 'stage_1': True},
    ]
    assert result['new_modules'] == ['runtime/new_ops.py']
    paths = []
    for name, data in (('current', current), ('baseline', baseline)):
        paths.append(tmp_path / (name + '.json'))
        paths[-1].write_text(json.dumps(data), encoding='utf-8')
    assert coverage_baseline.main(['compare', str(paths[0]), '--baseline', str(paths[1])]) == 0
    assert coverage_baseline.main(['compare', str(paths[0]), '--baseline', str(paths[1]), '--strict']) == 1


def test_adopt_reads_the_record_from_a_ci_job_log(tmp_path):
    record = {
        'schema': coverage_baseline.SCHEMA,
        'commit': 'abc',
        'pytest_exit_code': 0,
        'totals': {'all': {'statements': 2, 'missing': 1, 'percent': 50.0}},
        'modules': {},
    }
    body = json.dumps(record, indent=1).splitlines()
    log = '\n'.join(
        [
            '2026-12-08T14:25:06.8390676Z {"drops": []}',
            '2026-12-08T14:25:06.8400000Z ##[group]coverage.json',
            *(f'2026-12-08T14:25:06.84{i:05d}Z {line}' for i, line in enumerate(body)),
            '2026-12-08T14:25:06.8500000Z ##[endgroup]',
        ]
    )
    (tmp_path / 'job.log').write_text(log, encoding='utf-8')
    target = tmp_path / 'baseline.json'
    assert coverage_baseline.main(['adopt', str(tmp_path / 'job.log'), '--baseline', str(target)]) == 0
    assert json.loads(target.read_text(encoding='utf-8')) == record
    with pytest.raises(ValueError, match='RECORD_NOT_IN_LOG'):
        coverage_baseline.record_from_log('2026-12-08T14:25:06.8390676Z nothing here')
    failing = log.replace('"pytest_exit_code": 0', '"pytest_exit_code": 1')
    with pytest.raises(ValueError, match='RECORD_NOT_USABLE'):
        coverage_baseline.record_from_log(failing)


def test_the_recorded_baseline_is_well_formed():
    baseline = json.loads(coverage_baseline.BASELINE.read_text(encoding='utf-8'))
    assert baseline['schema'] == coverage_baseline.SCHEMA and baseline['pytest_exit_code'] == 0
    assert set(coverage_baseline.STAGE_1) <= set(baseline['modules'])
    assert {'all', *coverage_baseline.SOURCES} == set(baseline['totals'])


@pytest.mark.skipif(os.environ.get('COVERAGE_PROCESS_START') is not None, reason='already inside a measured run')
def test_isolated_children_and_relocated_copies_are_measured(tmp_path):
    pytest.importorskip('coverage')
    probe = tmp_path / 'probe'
    probe.mkdir()
    (probe / 'test_probe.py').write_text(
        'import shutil, subprocess, sys\n'
        'from pathlib import Path\n'
        f'ROOT = Path({str(ROOT)!r})\n'
        'def test_probe(tmp_path):\n'
        '    copy = tmp_path / "relocated" / "scripts"\n'
        '    copy.mkdir(parents=True)\n'
        '    shutil.copy(ROOT / "scripts" / "check_counts.py", copy)\n'
        '    subprocess.run([sys.executable, "-I", str(copy / "check_counts.py")], env={"PATH": "/usr/bin:/bin"},\n'
        '                   cwd=ROOT, check=False, capture_output=True)\n',
        encoding='utf-8',
    )
    out = tmp_path / 'out'
    assert coverage_baseline.main(['run', '--out', str(out), '--', '-q', '-p', 'no:cacheprovider', str(probe)]) == 0
    result = json.loads((out / 'coverage.json').read_text(encoding='utf-8'))
    assert result['measured_files']['copies_verified'] >= 1
    # The relocated copy finds no registry next to it and stops early; what counts is that its lines were measured.
    assert result['modules']['scripts/check_counts.py']['percent'] > 0
