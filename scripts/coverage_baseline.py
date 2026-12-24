#!/usr/bin/env python3
"""R1.16: line coverage of the CI test command, counting subprocesses and the packaging tests' relocated copies.

  python3 scripts/coverage_baseline.py run --out DIR [-- PYTEST ARGS]
  python3 scripts/coverage_baseline.py compare CURRENT.json [--baseline PATH] [--strict]
  python3 scripts/coverage_baseline.py adopt JOB.log [--baseline PATH]

run creates DIR (it must not exist), makes a virtual environment there that sees the installed packages, and puts
a .pth hook in it. Every Python process started with that interpreter is measured, including `python -I` children
and children whose environment was cut down to PATH. pytest runs with it; the default arguments are the test
directories of the runtime-and-packages job in CI. Measured files outside the repository are counted against the
repository file they copy: the packaging tests run scripts from relocated copies. A copy that still exists must
match the repository file byte for byte; a copy deleted before the end of the run is matched by its path only and
counted separately. Writes DIR/coverage.json (schema coverage-baseline/1) and returns pytest's exit code.

compare lists the modules whose percentage fell below the baseline. It only reports and exits 0; CI records the
numbers and does not gate on them. --strict exits 1 when a stage-1 module (STAGE_1) fell.

adopt takes the record that the CI job coverage-record prints into its log (gh api .../actions/jobs/ID/logs) and
writes it as the baseline. The baseline comes from CI: CI skips the tests that need optional renderers, so a local
record measures more and would flag drops on every CI run.
"""

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = 'coverage-baseline/1'
SOURCES = ('runtime', 'evals', 'scripts', 'tools')
SKIP_PARTS = {'tests', 'node_modules', '__pycache__', '.venv'}
CI_TESTS = (
    'tests/runtime',
    'tests/packaging',
    'tests/drama',
    'tests/editor_adapters',
    'tests/media_import',
    'tests/benchmark',
    'tests/evaluation_cases',
)
# Modules stage 1 changes (09 chapter R1.16): write channel, tool groups, work operations, style compile and routing.
STAGE_1 = (
    'runtime/write_channel.py',
    'runtime/tool_groups.py',
    'runtime/work_ops.py',
    'runtime/editing_runtime.py',
    'runtime/style_pack_compile.py',
    'runtime/style_route.py',
    'runtime/style_apply.py',
)
BASELINE = ROOT / 'docs' / 'architecture-v2' / 'reports' / 'coverage-baseline.json'
HOOK = 'zz_coverage_baseline.pth'
QUIET = 'no-data-collected, module-not-measured, module-not-imported, already-imported, couldnt-parse, include-ignored'


def source_files(root=ROOT):
    """Repository-relative paths of the measured Python files."""
    for top in SOURCES:
        for path in sorted((Path(root) / top).rglob('*.py')):
            relative = path.relative_to(root)
            if not SKIP_PARTS.intersection(relative.parts):
                yield relative.as_posix()


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fold(measured, root=ROOT):
    """Map measured files ({path: lines}) onto repository files; returns ({relative path: lines}, counts)."""
    root = Path(root).resolve()
    canonical = set(source_files(root))
    folded, counts = (
        {},
        {
            'repository': 0,
            'copies_verified': 0,
            'copies_deleted_unverified': 0,
            'copies_modified_skipped': 0,
            'other_files': 0,
        },
    )
    for name, lines in measured.items():
        path = Path(name)
        try:
            relative = path.resolve().relative_to(root).as_posix()
        except ValueError:
            relative = None
        if relative is not None:
            kind = 'repository' if relative in canonical else 'other_files'
        else:
            parts = path.parts
            relative = next(
                ('/'.join(parts[i:]) for i in range(1, len(parts)) if '/'.join(parts[i:]) in canonical), None
            )
            if relative is None:
                kind = 'other_files'
            elif not path.is_file():
                kind = 'copies_deleted_unverified'
            elif _digest(path) == _digest(root / relative):
                kind = 'copies_verified'
            else:
                kind = 'copies_modified_skipped'
        counts[kind] += 1
        if kind in ('repository', 'copies_verified', 'copies_deleted_unverified'):
            folded.setdefault(relative, set()).update(lines)
    return folded, counts


def _row(statements, missing):
    return {
        'statements': statements,
        'missing': missing,
        'percent': round(100.0 * (statements - missing) / statements, 1) if statements else 100.0,
    }


def report(folded, data_file, root=ROOT):
    """Per-module and per-directory statements, missed statements and percent."""
    import coverage
    from coverage.exceptions import CoverageException

    data = coverage.CoverageData(basename=str(data_file))
    data.add_lines({str(Path(root) / relative): sorted(lines) for relative, lines in folded.items()})
    data.write()
    cov = coverage.Coverage(data_file=str(data_file), config_file=False)
    cov.load()
    modules, unparsed = {}, []
    for relative in source_files(root):
        try:
            _, statements, _, missing, _ = cov.analysis2(str(Path(root) / relative))
        except CoverageException:
            unparsed.append(relative)
            continue
        modules[relative] = _row(len(statements), len(missing))
    totals = {}
    for group in ('all',) + SOURCES:
        rows = [row for relative, row in modules.items() if group == 'all' or relative.startswith(group + '/')]
        totals[group] = _row(sum(r['statements'] for r in rows), sum(r['missing'] for r in rows))
    return {'totals': totals, 'modules': modules, 'unparsed': unparsed}


def _hooked_python(out, rc):
    environment = out / 'venv'
    subprocess.run(
        [sys.executable, '-m', 'venv', '--system-site-packages', '--without-pip', str(environment)], check=True
    )
    python = environment / 'bin' / 'python'
    site = subprocess.run(
        [str(python), '-c', 'import sysconfig; print(sysconfig.get_paths()["purelib"])'],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    # .pth lines that start with "import" run at every interpreter start, also under -I. The environment's own
    # site-packages is read before the shared one that holds coverage, so the hook puts that directory on the path
    # first; the setdefault covers children whose environment was reduced to PATH.
    import coverage

    shared = str(Path(coverage.__file__).resolve().parents[1])
    Path(site, HOOK).write_text(
        f'import os, sys; {shared!r} in sys.path or sys.path.append({shared!r}); '
        f'os.environ.setdefault("COVERAGE_PROCESS_START", {str(rc)!r}); '
        'import coverage; coverage.process_startup()\n',
        encoding='utf-8',
    )
    return python


def run(out, pytest_args):
    import coverage

    out = Path(out).resolve()
    out.mkdir(parents=True)
    rc = out / 'coveragerc'
    rc.write_text(
        '[run]\nparallel = True\n'
        f'data_file = {out / "data" / ".coverage"}\n'
        'omit =\n    */tests/*\n    */conftest.py\n    */node_modules/*\n    */site-packages/*\n'
        f'disable_warnings = {QUIET}\n',
        encoding='utf-8',
    )
    (out / 'data').mkdir()
    python = _hooked_python(out, rc)
    env = dict(
        os.environ, COVERAGE_PROCESS_START=str(rc), PATH=str(python.parent) + os.pathsep + os.environ.get('PATH', '')
    )
    args = list(pytest_args) or ['-q', *CI_TESTS]
    started = time.monotonic()
    exit_code = subprocess.run([str(python), '-m', 'pytest', *args], cwd=ROOT, env=env).returncode
    seconds = round(time.monotonic() - started)
    # combine() picks up the files named after its own data file, here data/.coverage.<host>.<pid>...
    combined = coverage.Coverage(data_file=str(out / 'data' / '.coverage'), config_file=False)
    combined.combine([str(out / 'data')], keep=True)
    data = combined.get_data()
    folded, counts = fold({name: data.lines(name) or [] for name in data.measured_files()})
    commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    result = {
        'schema': SCHEMA,
        'commit': commit or None,
        'measured_at': datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
        'python': platform.python_version(),
        'coverage': coverage.__version__,
        'platform': platform.system(),
        'pytest_args': args,
        'pytest_exit_code': exit_code,
        'seconds': seconds,
        'measured_files': counts,
        **report(folded, out / 'folded.coverage'),
    }
    (out / 'coverage.json').write_text(json.dumps(result, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(
        json.dumps(
            {
                'out': str(out / 'coverage.json'),
                'pytest_exit_code': exit_code,
                'totals': result['totals'],
                'measured_files': counts,
            },
            indent=1,
        )
    )
    return exit_code


def compare(current, baseline):
    """Drops below the baseline, per module, and the change of each total."""
    drops = []
    for relative, before in sorted(baseline['modules'].items()):
        now = current['modules'].get(relative)
        if now is not None and now['percent'] < before['percent']:
            drops.append(
                {
                    'module': relative,
                    'baseline': before['percent'],
                    'now': now['percent'],
                    'stage_1': relative in STAGE_1,
                }
            )
    totals = {
        group: {'baseline': baseline['totals'][group]['percent'], 'now': row['percent']}
        for group, row in current['totals'].items()
        if group in baseline['totals']
    }
    return {
        'baseline_commit': baseline.get('commit'),
        'commit': current.get('commit'),
        'totals': totals,
        'stage_1': {m: current['modules'].get(m, {}).get('percent') for m in STAGE_1},
        'drops': drops,
        'new_modules': sorted(set(current['modules']) - set(baseline['modules'])),
    }


def record_from_log(text):
    """The coverage.json that coverage-record prints between ::group::coverage.json and ::endgroup::."""
    lines = [re.sub(r'^\d{4}-\d\d-\d\dT[\d:.]+Z ', '', line) for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line.endswith('[group]coverage.json')), None)
    if start is None:
        raise ValueError('RECORD_NOT_IN_LOG: no coverage.json group in this log')
    end = next(i for i in range(start + 1, len(lines)) if lines[i].endswith('[endgroup]'))
    record = json.loads('\n'.join(lines[start + 1 : end]))
    if record.get('schema') != SCHEMA or record.get('pytest_exit_code') != 0:
        raise ValueError('RECORD_NOT_USABLE: wrong schema or failing tests')
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('run')
    p.add_argument('--out', required=True, help='new directory for the environment, data and coverage.json')
    p.add_argument('pytest_args', nargs=argparse.REMAINDER, help='after --: pytest arguments')
    p = sub.add_parser('compare')
    p.add_argument('current')
    p.add_argument('--baseline', default=str(BASELINE))
    p.add_argument('--strict', action='store_true', help='exit 1 when a stage-1 module fell below the baseline')
    p = sub.add_parser('adopt')
    p.add_argument('log', help='log of a coverage-record CI job')
    p.add_argument('--baseline', default=str(BASELINE))
    args = parser.parse_args(argv)
    if args.command == 'adopt':
        record = record_from_log(Path(args.log).read_text(encoding='utf-8', errors='replace'))
        Path(args.baseline).write_text(json.dumps(record, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        print(json.dumps({'baseline': args.baseline, 'commit': record['commit'], 'totals': record['totals']}, indent=1))
        return 0
    if args.command == 'run':
        return run(args.out, [a for a in args.pytest_args if a != '--'])
    result = compare(
        json.loads(Path(args.current).read_text(encoding='utf-8')),
        json.loads(Path(args.baseline).read_text(encoding='utf-8')),
    )
    print(json.dumps(result, ensure_ascii=False, indent=1))
    if os.environ.get('GITHUB_ACTIONS') == 'true':
        for drop in result['drops']:
            if drop['stage_1']:
                print(
                    f"::warning file={drop['module']}::coverage {drop['now']}% is below the baseline "
                    f"{drop['baseline']}% (R1.16, recorded only)"
                )
    return 1 if args.strict and any(d['stage_1'] for d in result['drops']) else 0


if __name__ == '__main__':
    sys.exit(main())
