"""evals/materials/self_recorded.py: self-recorded talks (E6 supplement channel 2) enter the lock without personal data."""

import csv
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'evals' / 'materials'))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


self_recorded = _load('materials_self_recorded', ROOT / 'evals' / 'materials' / 'self_recorded.py')
select = _load('materials_select_for_self', ROOT / 'evals' / 'materials' / 'select_materials.py')
needs_ffmpeg = pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg required')

ROW = {'script': '观点主张', 'gender': '女', 'age': '30-44', 'topic': '观点', 'recording': '安静室内'}


def _sheet(path, rows, columns=self_recorded.COLUMNS):
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    return path


def _video(path, seconds=62, size='1280x720', audio=True):
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'testsrc=s={size}:r=25:d={seconds}']
    if audio:
        command += ['-f', 'lavfi', '-i', f'sine=f=220:d={seconds}', '-c:a', 'aac']
    subprocess.run(command + ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-shortest', str(path)], check=True)
    return path


def test_the_sheet_takes_known_columns_codes_and_values_only(tmp_path):
    ok = _sheet(tmp_path / 'ok.csv', [{'file': 'a.mp4', 'consent_ref': 'SR-001', **ROW}])
    assert self_recorded.read_sheet(ok)[0]['consent_ref'] == 'SR-001'
    cases = [
        (
            _sheet(
                tmp_path / 'name.csv',
                [{'file': 'a.mp4', 'consent_ref': 'SR-001', 'name': '张三', **ROW}],
                columns=self_recorded.COLUMNS + ('name',),
            ),
            'INTAKE_UNKNOWN_COLUMN',
        ),
        (
            _sheet(tmp_path / 'ref.csv', [{'file': 'a.mp4', 'consent_ref': 'zhangsan', **ROW}]),
            'INTAKE_CONSENT_REF_INVALID',
        ),
        (
            _sheet(
                tmp_path / 'twice.csv',
                [{'file': 'a.mp4', 'consent_ref': 'SR-001', **ROW}, {'file': 'b.mp4', 'consent_ref': 'SR-001', **ROW}],
            ),
            'INTAKE_DUPLICATE_CONSENT',
        ),
        (
            _sheet(tmp_path / 'minor.csv', [{'file': 'a.mp4', 'consent_ref': 'SR-001', **{**ROW, 'age': '15'}}]),
            'INTAKE_VALUE_INVALID',
        ),
        (
            _sheet(tmp_path / 'script.csv', [{'file': 'a.mp4', 'consent_ref': 'SR-001', **{**ROW, 'script': '随便'}}]),
            'INTAKE_VALUE_INVALID',
        ),
    ]
    for path, code in cases:
        with pytest.raises(self_recorded.IntakeError, match=code):
            self_recorded.read_sheet(path)


@needs_ffmpeg
def test_intake_cuts_the_opening_and_keeps_no_file_name(tmp_path):
    folder, cache = tmp_path / 'originals', tmp_path / 'cache'
    folder.mkdir()
    _video(folder / '张三-第一次录制.mp4')
    _video(folder / 'b.mp4')
    lock = {'schema': 'material-lock/1', 'files': [{'id': 'commons-1', 'shortlist': {'rank': 97}, 'licence': {}}]}
    rows = [
        {'file': '张三-第一次录制.mp4', 'consent_ref': 'SR-002', **ROW},
        {'file': 'b.mp4', 'consent_ref': 'SR-001', **{**ROW, 'script': '参数测评', 'topic': '测评'}},
    ]
    report = self_recorded.intake(lock, folder, rows, cache)
    assert report['added'] == ['self-sr-001', 'self-sr-002'] and report['by_script'] == {'参数测评': 1, '观点主张': 1}
    first = lock['files'][1]
    assert first['shortlist']['rank'] == 98 and first['shortlist']['tags']['topic'] == '测评'
    assert first['licence']['consent_ref'] == 'SR-001' and first['channel'] == 'self-recorded'
    assert (cache / first['segment']['file']).is_file() and first['segment']['end'] == 60
    probe = subprocess.run(
        [
            'ffprobe',
            '-v',
            'error',
            '-show_entries',
            'format=duration',
            '-of',
            'csv=p=0',
            str(cache / first['segment']['file']),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert abs(float(probe.stdout) - 60) < 0.2
    text = json.dumps(lock, ensure_ascii=False)
    assert '张三' not in text and 'originals' not in text and str(tmp_path) not in text
    # a second run with the same files changes nothing; another file under a used code is refused
    again = self_recorded.intake(lock, folder, rows, cache)
    assert again['added'] == [] and again['already_in_lock'] == ['SR-001', 'SR-002']
    _video(folder / 'c.mp4', seconds=61)
    with pytest.raises(self_recorded.IntakeError, match='INTAKE_DUPLICATE_CONSENT'):
        self_recorded.intake(lock, folder, [{'file': 'c.mp4', 'consent_ref': 'SR-001', **ROW}], cache)
    # a recording that failed verification may be redone under the same code; it keeps its rank
    lock['files'][1]['verified'] = {'ok': False, 'face_share': 0.3}
    redo = self_recorded.intake(lock, folder, [{'file': 'c.mp4', 'consent_ref': 'SR-001', **ROW}], cache)
    assert redo['replaced_failed'] == ['self-sr-001'] and len(lock['files']) == 3
    assert lock['files'][1]['shortlist']['rank'] == 98 and 'verified' not in lock['files'][1]
    # withdrawal removes the entry, the opening and the derived folder
    derived = tmp_path / 'prepared'
    (derived / 'self-sr-002').mkdir(parents=True)
    b1a = tmp_path / 'runs-E6' / 'b1a'  # b1a.py --out, then run.py --out <that>/runs
    for repeat in ('r1', 'r2'):
        (b1a / 'runs' / 'runs' / 'e6-b1a-self-sr-002' / 'B1-A' / repeat / 'work').mkdir(parents=True)
    (b1a / 'runs' / 'runs' / 'e6-b1a-self-sr-001' / 'B1-A' / 'r1' / 'work').mkdir(parents=True)
    (b1a / 'e6-b1a-self-sr-002.task.json').write_text('{}')
    (b1a / 'e6-b1a-self-sr-001.task.json').write_text('{}')
    (b1a / 'manifest.json').write_text('{"tasks": [{"id": "e6-b1a-self-sr-001"}, {"id": "e6-b1a-self-sr-002"}]}')
    out = self_recorded.withdraw(lock, 'SR-002', cache, [derived, tmp_path / 'runs-E6'])
    assert out['withdrawn'] == 'self-sr-002' and [f['id'] for f in lock['files']] == ['commons-1', 'self-sr-001']
    assert not (cache / 'self-sr-002.open60.mp4').exists() and not (derived / 'self-sr-002').exists()
    assert (
        not (b1a / 'runs' / 'runs' / 'e6-b1a-self-sr-002').exists()
        and not (b1a / 'e6-b1a-self-sr-002.task.json').exists()
    )
    assert (b1a / 'runs' / 'runs' / 'e6-b1a-self-sr-001' / 'B1-A' / 'r1' / 'work').is_dir()
    assert (b1a / 'e6-b1a-self-sr-001.task.json').is_file()
    assert out['still_naming_it'] == [str((b1a / 'manifest.json').resolve())]
    with pytest.raises(self_recorded.IntakeError, match='WITHDRAW_UNKNOWN'):
        self_recorded.withdraw(lock, 'SR-002', cache)


@needs_ffmpeg
@pytest.mark.parametrize(
    'kwargs, code',
    [
        ({'seconds': 30}, 'INTAKE_TOO_SHORT'),
        ({'size': '720x1280'}, 'INTAKE_FRAME'),
        ({'size': '640x360'}, 'INTAKE_FRAME'),
        ({'audio': False}, 'INTAKE_STREAMS'),
    ],
)
def test_intake_refuses_recordings_that_cannot_be_units(tmp_path, kwargs, code):
    folder = tmp_path / 'originals'
    folder.mkdir()
    _video(folder / 'a.mp4', **kwargs)
    with pytest.raises(self_recorded.IntakeError, match=code):
        self_recorded.intake({'files': []}, folder, [{'file': 'a.mp4', 'consent_ref': 'SR-001', **ROW}], tmp_path / 'c')
    with pytest.raises(self_recorded.IntakeError, match='INTAKE_FILE_MISSING'):
        self_recorded.intake(
            {'files': []}, folder, [{'file': '../a.mp4', 'consent_ref': 'SR-001', **ROW}], tmp_path / 'c'
        )


def test_each_person_is_a_separate_unit_and_widens_room_under_the_organisation_cap():
    def item(eid, rank, author, title, channel=None):
        entry = {
            'id': eid,
            'title': title,
            'licence': {'author': author},
            'verified': {'ok': True},
            'shortlist': {'rank': rank, 'review': 'pending'},
        }
        if channel:
            entry['channel'] = channel
        return entry

    lock = {
        'files': [item(f'cns-{k}', k, '中国新闻社', f'专访{"甲乙丙丁戊"[k]}老师') for k in range(5)]
        + [item('voa-1', 5, '美国之音', '美国之音专访')]
    }
    assert select.units(lock)['units'] == 2  # one other source: the organisation may only match it
    lock['files'] += [
        item(f'self-sr-00{k}', 5 + k, f'self-recorded SR-00{k}', f'SR-00{k} 自录口播', 'self-recorded')
        for k in range(1, 4)
    ]
    report = select.units(lock)
    assert report['units'] == 8 and report['by_organisation']['中国新闻社'] == 4
    assert all('unit' in f['e6'] for f in lock['files'] if f['id'].startswith('self-'))


def test_cli_template_creates_blank_utf8_bom_sheet(tmp_path, capsys):
    out = tmp_path / 'new' / 'intake.csv'

    assert self_recorded.main(['template', '--out', str(out)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload['status'] == 'OK'
    assert payload['values']['age'][0] == '18-29'
    assert out.read_bytes() == (','.join(self_recorded.COLUMNS) + '\r\n').encode('utf-8-sig')


def test_cli_template_preserves_filled_sheet(tmp_path, capsys):
    out = _sheet(tmp_path / 'intake.csv', [{'file': 'clip.mp4', 'consent_ref': 'SR-001', **ROW}])
    original = out.read_bytes()

    result = self_recorded.main(['template', '--out', str(out)])
    assert out.read_bytes() == original
    assert result == 1
    assert json.loads(capsys.readouterr().out) == {
        'status': 'STOPPED',
        'error': 'INTAKE_TEMPLATE_EXISTS: --out; choose a new path',
    }


@pytest.mark.parametrize('role', ['--lock', '--dir', '--sheet', '--cache', '--derived', '--out'])
def test_cli_refuses_checkout_paths_before_writing(tmp_path, capsys, monkeypatch, role):
    private = tmp_path / 'private'
    private.mkdir()
    checkout = tmp_path / 'checkout'
    checkout.mkdir()
    (checkout / '.git').write_text('gitdir: private-test-only\n')
    public_lock = checkout / 'public.json'
    original = '{"files": []}\n'
    public_lock.write_text(original)
    alias = private / 'alias.json'
    alias.symlink_to(public_lock)
    lock = private / 'private.json'
    lock.write_text(original)
    source = private / 'fake.mp4'
    source.write_bytes(b'synthetic input')
    sheet = _sheet(private / 'intake.csv', [{'file': source.name, 'consent_ref': 'SR-001', **ROW}])
    monkeypatch.setattr(self_recorded, 'probe', lambda path: ({'width': 1920, 'height': 1080}, True, 65))
    monkeypatch.setattr(
        self_recorded, 'encode_opening', lambda source, out, seconds: out.write_bytes(b'synthetic output')
    )
    paths = {
        '--lock': lock,
        '--dir': private,
        '--sheet': sheet,
        '--cache': private / 'cache',
        '--derived': private / 'runs',
        '--out': private / 'intake.csv',
    }
    paths[role] = alias if role == '--lock' else checkout / 'test-side-effect'
    command = 'withdraw' if role == '--derived' else 'template' if role == '--out' else 'intake'
    opts = {
        'intake': ('--lock', '--dir', '--sheet', '--cache'),
        'withdraw': ('--lock', '--cache', '--derived'),
        'template': ('--out',),
    }[command]
    args = [command, *[value for opt in opts for value in (opt, str(paths[opt]))]]
    if command == 'withdraw':
        args.extend(('--consent-ref', 'SR-001'))
    assert self_recorded.main(args) == 1
    assert json.loads(capsys.readouterr().out)['error'].startswith(f'PRIVATE_PATH_IN_REPOSITORY: {role}')
    assert public_lock.read_text() == lock.read_text() == original
    assert not (private / 'cache').exists()
    assert not (checkout / 'test-side-effect').exists()


def test_cli_private_round_trip_does_not_change_public_lock(tmp_path, monkeypatch):
    checkout = tmp_path / 'repo'
    checkout.mkdir()
    (checkout / '.git').mkdir()
    public = checkout / 'materials.lock.json'
    before = b'{"files": []}\n'
    public.write_bytes(before)
    private = tmp_path / 'private'
    private.mkdir()
    lock = private / 'private-materials.lock.json'
    lock.write_bytes(before)
    source = private / 'fake.mp4'
    source.write_bytes(b'synthetic input')
    sheet = _sheet(private / 'intake.csv', [{'file': source.name, 'consent_ref': 'SR-001', **ROW}])
    monkeypatch.setattr(self_recorded, 'probe', lambda path: ({'width': 1920, 'height': 1080}, True, 65))
    monkeypatch.setattr(
        self_recorded, 'encode_opening', lambda source, out, seconds: out.write_bytes(b'synthetic output')
    )
    cache = private / 'cache'
    args = ['--lock', str(lock), '--cache', str(cache)]
    assert self_recorded.main(['intake', '--dir', str(private), '--sheet', str(sheet), *args]) == 0
    assert len(json.loads(lock.read_text())['files']) == 1
    assert self_recorded.main(['withdraw', '--consent-ref', 'SR-001', *args]) == 0
    assert json.loads(lock.read_text()) == {'files': []}
    assert public.read_bytes() == before
    assert sorted(p.name for p in checkout.iterdir()) == ['.git', public.name]
    assert not list(cache.iterdir())


@pytest.mark.parametrize(
    'problem, expected',
    [
        ('duplicate', 'INTAKE_DUPLICATE_COLUMN'),
        ('wide', 'INTAKE_ROW_WIDTH'),
        ('short', 'INTAKE_ROW_WIDTH'),
        ('quoted', 'INTAKE_CSV_INVALID'),
        ('encoding', 'INTAKE_CSV_INVALID'),
    ],
)
def test_cli_stops_for_malformed_private_sheet_without_side_effects(tmp_path, capsys, monkeypatch, problem, expected):
    folder = tmp_path / 'originals'
    folder.mkdir()
    (folder / 'fake.mp4').write_bytes(b'synthetic input')
    monkeypatch.setattr(self_recorded, 'probe', lambda path: ({'width': 1920, 'height': 1080}, True, 65))
    monkeypatch.setattr(
        self_recorded, 'encode_opening', lambda source, out, seconds: out.write_bytes(b'synthetic output')
    )
    sheet, cache, lock = tmp_path / 'sheet.csv', tmp_path / 'cache', tmp_path / 'lock.json'
    before = b'{"files": []}\n'
    lock.write_bytes(before)
    header = list(self_recorded.COLUMNS)
    row = ['fake.mp4', 'SR-001', *ROW.values()]
    if problem == 'duplicate':
        header.insert(1, 'consent_ref')
        row.insert(1, 'SR-002')
    body = (','.join(header) + '\n' + ','.join(row) + '\n').encode('utf-8')
    if problem == 'wide':
        body = body.rstrip() + b',DONT_LOG_CELL\n'
    elif problem == 'short':
        body = (','.join(header) + '\n' + ','.join(row[:-1]) + '\n').encode('utf-8')
    elif problem == 'quoted':
        body += b'"DONT_LOG_CELL\n'
    elif problem == 'encoding':
        body += b'\xffDONT_LOG_CELL\n'
    sheet.write_bytes(body)

    result = self_recorded.main(
        ['intake', '--dir', str(folder), '--sheet', str(sheet), '--cache', str(cache), '--lock', str(lock)]
    )
    payload = json.loads(capsys.readouterr().out)
    assert result == 1 and payload['status'] == 'STOPPED'
    assert payload['error'].startswith(expected)
    assert 'DONT_LOG_CELL' not in payload['error'] and str(tmp_path) not in payload['error']
    assert lock.read_bytes() == before and not cache.exists()
