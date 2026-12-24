#!/usr/bin/env python3
"""E6 supplement channel 2 (evals/resources.md §四, R0.17): self-recorded talks, made with a signed recording consent.

The organiser collects the original files and fills intake.csv, one row per person. This script cuts the same
60-second opening every E6 unit gets and appends the file to the material lock, where `select_materials.py verify`, `units`
and the review flow treat it like any other opening. Recording guide: evals/materials/self-recording.md.

The lock and other self-recording materials must stay outside Git checkouts. A person is known only by the consent code on their signed form (SR-001);
the lock keeps that code, the SHA-256 and duration of the original, the opening's hash and the coverage tags. The
original file name and folder are not written anywhere, because file names often carry names. Each consent code
may have one recording; every recording is its own source, so the one-organisation cap never groups them. A
recording that failed `select_materials.py verify` may be replaced by a new one under the same code (it keeps its rank);
`withdraw` removes a person's entry and deletes the opening and any derived folders named on the command line.
The consent covers E6 only; evals/e7/clips.py skips these entries.

  python3 evals/materials/self_recorded.py template --out ~/eval-media/self/intake.csv
  python3 evals/materials/self_recorded.py intake --dir ~/eval-media/self --sheet ~/eval-media/self/intake.csv \
      --cache ~/eval-media --lock ~/eval-media/private-materials.lock.json
  python3 evals/materials/self_recorded.py withdraw --consent-ref SR-007 --cache ~/eval-media \
      --lock ~/eval-media/private-materials.lock.json --derived ~/eval-media/e6 ~/eval-media/runs/E6
"""

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch import encode_opening  # noqa: E402

CONSENT_REF = re.compile(r'^SR-\d{3}$')
COLUMNS = ('file', 'consent_ref', 'script', 'gender', 'age', 'topic', 'recording')
VALUES = {
    'script': ('观点主张', '讲解陪伴', '参数测评'),  # the three outlines of self-recording.md
    'gender': ('女', '男', '其他', '未说明'),
    'age': ('18-29', '30-44', '45-59', '60+'),  # adults only: resources.md §四 excludes minors
    'topic': ('知识', '测评', '教程', '观点'),
    'recording': ('安静室内', '嘈杂', '外景'),
}
MIN_WIDTH = 1280
CHANNEL = 'self-recorded'
REPO_ROOT = Path(__file__).resolve().parents[2]


class IntakeError(Exception):
    pass


def private_path(value, role):
    """Reject checkout paths before opening a private input or creating an output."""
    try:
        given = Path(value).expanduser()
        path = given.resolve()
    except (OSError, RuntimeError, ValueError):
        raise IntakeError(f'PRIVATE_PATH_UNRESOLVED: {role}') from None
    if REPO_ROOT in (path, *path.parents) or any(
        marker.is_file() or (marker / 'HEAD').is_file()
        for marker in (ancestor / '.git' for ancestor in (path, *path.parents))
    ):
        raise IntakeError(f'PRIVATE_PATH_IN_REPOSITORY: {role}; use a directory outside Git checkouts')
    if given.is_symlink():
        raise IntakeError(f'PRIVATE_PATH_SYMLINK: {role}; specify the actual path')
    return path


def template(out):
    out = private_path(out, '--out')
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with out.open('x', encoding='utf-8-sig', newline='') as handle:
            csv.writer(handle).writerow(COLUMNS)
    except FileExistsError:
        raise IntakeError('INTAKE_TEMPLATE_EXISTS: --out; choose a new path') from None
    return {'template': str(out), 'columns': list(COLUMNS), 'values': VALUES}


def read_sheet(path):
    """Rows of intake.csv, checked: known columns only, a consent code per row, values from VALUES."""
    try:
        with Path(path).expanduser().open(encoding='utf-8-sig', newline='') as handle:
            reader = csv.reader(handle, strict=True)
            columns = next(reader, [])
            extra = [column for column in columns if column not in COLUMNS]
            if extra:
                raise IntakeError('INTAKE_UNKNOWN_COLUMN: expected the template columns (no names or contacts)')
            missing = [column for column in COLUMNS if column not in columns]
            if missing:
                raise IntakeError('INTAKE_COLUMN_MISSING: ' + ', '.join(missing))
            if len(set(columns)) != len(columns):
                raise IntakeError('INTAKE_DUPLICATE_COLUMN: each template column must appear once')
            rows = []
            for cells in reader:
                if not cells:
                    continue
                if len(cells) != len(columns):
                    raise IntakeError(f'INTAKE_ROW_WIDTH: line {reader.line_num}; expected {len(columns)} cells')
                rows.append(dict(zip(columns, (cell.strip() for cell in cells), strict=True)))
    except (csv.Error, UnicodeError):
        raise IntakeError('INTAKE_CSV_INVALID: use valid UTF-8 CSV and check quotation marks') from None
    seen = set()
    for row in rows:
        ref = row['consent_ref']
        if not CONSENT_REF.match(ref):
            raise IntakeError(f'INTAKE_CONSENT_REF_INVALID: {ref!r} (the code on the signed form, like SR-001)')
        if ref in seen:
            raise IntakeError(f'INTAKE_DUPLICATE_CONSENT: {ref} appears twice; one recording per person')
        seen.add(ref)
        for key, allowed in VALUES.items():
            if row[key] not in allowed:
                raise IntakeError(f'INTAKE_VALUE_INVALID: {ref}: {key}={row[key]!r} (use {" / ".join(allowed)})')
    return rows


def probe(path):
    out = subprocess.run(
        [
            'ffprobe',
            '-v',
            'error',
            '-show_entries',
            'stream=codec_type,width,height:format=duration',
            '-of',
            'json',
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        raise IntakeError(f'INTAKE_NOT_MEDIA: {path.name}')
    data = json.loads(out.stdout)
    video = next((s for s in data.get('streams', []) if s.get('codec_type') == 'video'), None)
    audio = any(s.get('codec_type') == 'audio' for s in data.get('streams', []))
    return video, audio, float(data.get('format', {}).get('duration') or 0)


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def intake(lock, folder, rows, cache, seconds=60.0, tag='E6-R0.11'):
    """Append one lock entry per row. Rows already in the lock with the same original are skipped. A consent code
    already used for another recording is refused, unless that recording failed verification: then the new one
    replaces it in place."""
    folder, cache = private_path(folder, '--dir'), private_path(cache, '--cache')
    cache.mkdir(parents=True, exist_ok=True)
    known = {f['licence'].get('consent_ref'): f for f in lock['files'] if f.get('channel') == CHANNEL}
    rank = max((f['shortlist']['rank'] for f in lock['files']), default=0)
    added, skipped, replaced = [], [], []
    for row in sorted(rows, key=lambda r: r['consent_ref']):
        ref, source = row['consent_ref'], folder / row['file']
        if not source.is_file() or source.parent != folder:
            raise IntakeError(f'INTAKE_FILE_MISSING: {ref}: the file named in the sheet is not in --dir')
        source = private_path(source, 'original recording')
        original = _sha(source)
        previous = known.get(ref)
        if previous is not None and previous['source_sha256'] == original:
            skipped.append(ref)
            continue
        if previous is not None and previous.get('verified', {}).get('ok') is not False:
            raise IntakeError(
                f'INTAKE_DUPLICATE_CONSENT: {ref} already has another recording in the lock '
                '(only a recording that failed verification can be replaced)'
            )
        video, audio, duration = probe(source)
        if video is None or not audio:
            raise IntakeError(f'INTAKE_STREAMS: {ref}: needs both picture and sound')
        if int(video.get('width') or 0) < MIN_WIDTH or int(video.get('width') or 0) < int(video.get('height') or 0):
            raise IntakeError(
                f'INTAKE_FRAME: {ref}: {video.get("width")}x{video.get("height")}; record landscape, '
                f'at least {MIN_WIDTH} px wide'
            )
        if duration < seconds:
            raise IntakeError(f'INTAKE_TOO_SHORT: {ref}: {duration:.1f} s; the opening needs {seconds:g} s')
        uid = 'self-' + ref.lower()
        out = private_path(cache / f'{uid}.open{int(seconds)}.mp4', 'opening')
        encode_opening(source, out, seconds)
        if previous is None:
            rank += 1
        entry = {
            # the code leads the title: select.recording() strips trailing numbers when it groups re-uploads
            'id': uid,
            'title': f'{ref} 自录口播',
            'page': None,
            'url': None,
            'channel': CHANNEL,
            'licence': {
                'allowed': True,
                'short': 'recording consent',
                'author': 'self-recorded ' + ref,
                'consent_ref': ref,
                'reason': 'evals/resources.md §三 录制同意书',
            },
            'use': [tag],
            'source_sha256': original,
            'source_duration_s': round(duration, 3),
            'shortlist': {
                'tag': tag,
                'rank': previous['shortlist']['rank'] if previous else rank,
                'review': 'pending',
                'channel': CHANNEL,
                'script': row['script'],
                'tags': {k: row[k] for k in ('gender', 'age', 'topic', 'recording')},
                'review_items': ['consent form on file', 'gender', 'age', 'topic', 'recording'],
            },
            'segment': {'start': 0, 'end': seconds, 'file': out.name, 'sha256': _sha(out)},
            'notice': f'{ref} 自录口播，经录制者书面同意仅用于内部评测，不公开发布；截取开头 {seconds:g} 秒并重新编码',
        }
        if previous is None:
            lock['files'].append(entry)
            added.append(uid)
        else:
            lock['files'][lock['files'].index(previous)] = entry
            replaced.append(uid)
    by_script = {}
    for item in lock['files']:
        if item.get('channel') == CHANNEL:
            by_script[item['shortlist']['script']] = by_script.get(item['shortlist']['script'], 0) + 1
    return {
        'added': added,
        'replaced_failed': replaced,
        'already_in_lock': skipped,
        'self_recorded_total': len(known) + len(added),
        'by_script': by_script,
    }


B1A_PREFIX = 'e6-b1a-'  # evals/e6/b1a.py names its task (and so the harness run folder) e6-b1a-<material id>
LISTING_SUFFIXES = ('.json', '.jsonl', '.sh', '.csv', '.txt')


def _named_for(folder, material):
    """Everything under folder named for the material, at any depth: its prepare and arms.py folders (<id>), the
    harness run folders of its B1-A task (runs/e6-b1a-<id>/B1-A/r<n>/work) and the B1-A task spec. Symbolic links
    are matched by name but not followed."""
    dirs, files = {material, B1A_PREFIX + material}, {B1A_PREFIX + material + '.task.json'}
    found = []
    for root, subdirs, names in os.walk(folder):
        here = Path(root)
        for name in list(subdirs):
            if name in dirs:
                found.append(here / name)
                subdirs.remove(name)
        found.extend(here / name for name in names if name in files or name in dirs)
    return found


def _listings_naming(folder, material):
    """Batch listings that still name the material (prepared.json, materials.json, arms.sh, manifest.json,
    runs.jsonl ...): they cover several materials, so they are rebuilt without it rather than edited here."""
    out = []
    for root, _, names in os.walk(folder):
        for name in names:
            path = Path(root) / name
            if path.suffix in LISTING_SUFFIXES and not path.is_symlink():
                try:
                    if material in path.read_text(encoding='utf-8', errors='replace'):
                        out.append(str(path))
                except OSError:
                    out.append(str(path))
    return sorted(out)


def withdraw(lock, ref, cache, derived=()):
    """A person withdrew consent: drop their lock entry, delete the opening, and delete what each derived directory
    (prepare output, E6 runs, B1-A batch) holds for that material: folders named by its id or by its B1-A task
    (e6-b1a-<id>) at any depth, and the B1-A task spec. Batch listings that still name it are reported for
    rebuilding. The original recording and the signed form stay with the organiser."""
    entry = next(
        (f for f in lock['files'] if f.get('channel') == CHANNEL and f['licence'].get('consent_ref') == ref), None
    )
    if entry is None:
        raise IntakeError(f'WITHDRAW_UNKNOWN: {ref} is not in the lock')
    opening = private_path(private_path(cache, '--cache') / entry['segment']['file'], 'opening')
    folders = [private_path(folder, '--derived') for folder in derived]
    targets = [target for folder in folders if folder.is_dir() for target in _named_for(folder, entry['id'])]
    lock['files'].remove(entry)
    deleted = []
    if opening.is_file():
        opening.unlink()
        deleted.append(opening.name)
    for target in targets:
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
        deleted.append(str(target))
    listings = [path for folder in folders if folder.is_dir() for path in _listings_naming(folder, entry['id'])]
    still = 'the organiser deletes the original recording; rerun select_materials.py units against the private lock'
    if listings:
        still += '; rebuild the listed batch files without this material (prepare.py, b1a.py, the harness summary)'
    return {'withdrawn': entry['id'], 'deleted': deleted, 'still_naming_it': listings, 'still_to_do': still}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    t = sub.add_parser('template', help='write an empty intake.csv with the allowed columns')
    t.add_argument('--out', required=True)
    i = sub.add_parser('intake')
    i.add_argument('--dir', required=True, help='folder with the original recordings')
    i.add_argument('--sheet', required=True, help='intake.csv filled by the organiser')
    i.add_argument('--cache', required=True, help='where the openings go (same cache as the other openings)')
    i.add_argument('--lock', required=True)
    i.add_argument('--seconds', type=float, default=60)
    i.add_argument('--tag', default='E6-R0.11')
    w = sub.add_parser('withdraw', help='remove a person who withdrew consent')
    w.add_argument('--consent-ref', required=True)
    w.add_argument('--cache', required=True)
    w.add_argument('--lock', required=True)
    w.add_argument('--derived', nargs='*', default=[], help='folders holding per-material outputs named by id')
    args = parser.parse_args(argv)
    try:
        if args.command == 'template':
            report = template(args.out)
        else:
            path = private_path(args.lock, '--lock')
            cache = private_path(args.cache, '--cache')
            if args.command == 'intake':
                folder = private_path(args.dir, '--dir')
                sheet = private_path(args.sheet, '--sheet')
                lock = json.loads(path.read_text(encoding='utf-8'))
                report = intake(lock, folder, read_sheet(sheet), cache, args.seconds, args.tag)
            else:
                derived = [private_path(folder, '--derived') for folder in args.derived]
                lock = json.loads(path.read_text(encoding='utf-8'))
                report = withdraw(lock, args.consent_ref, cache, derived)
            path.write_text(json.dumps(lock, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    except IntakeError as exc:
        print(json.dumps({'status': 'STOPPED', 'error': str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({'status': 'OK', **report}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
