#!/usr/bin/env python3
"""Write channel for local Works (architecture v2 §三.3–§三.4, work package R1.2).

The model's only write path. An edit-intent/1 is compiled into a timeline-revise candidate
with the narrowest scope its operation needs, checked against the task's frozen objects, and
committed with compare-and-set on its base version. Every attempt ends in a write-receipt/1.

  lease    one active writer per Work (V1). Channel calls need it, and while it is active
           work-version refuses mutating writes that do not carry it.
  propose  validate the intent, compile it, check frozen objects, build the candidate.
  commit   CAS commit on the base version, then read the revision back (V4):
             verified       the stored revision is the candidate and the intent's
                            postconditions hold on it
             contradiction  the revision was read and differs from what was committed
             unverified     the revision could not be read; do not report "done"
  replay   the same edit_id with the same intent returns the original receipt with outcome
           "replayed"; the same edit_id with another intent is refused (V3).

The ledger lives beside the store in <store>.channel/ (ledger.sqlite3 and one folder per
edit); the Work SQLite schema is unchanged. The lease coordinates cooperating writers; the
version check inside work-version is what makes a stale write impossible.

Compiled operations: set_clip, trim_clip, replace_same_length, insert, remove, reorder,
mix_audio, edit_caption, set_caption_style, undo_edit (a field-level three-way revert of one
earlier edit that keeps every later change), restore_version (the whole document of an
earlier revision, checked against the frozen objects like any edit), and the word-level
trim_words and restore_words against a word-transcript/1 of the clips' source, remove_ranges
(explicit source ranges inside pauses, e.g. a breath-policy plan), and the style
operations apply_style_plan (a style-plan/1 rendered into transparent layers that replace the
Work's style layers), set_component_props (one component instance re-rendered with changed
props), add_component (one component chosen directly, no pack) and remove_component
(runtime/style_apply.py). The others in edit-intent/1 are refused with OP_NOT_YET_COMPILED.

Frozen references: captions, audio_tracks, notes, style_bindings, caption_style (whole maps);
captions.<id>, audio_tracks.<id>, notes.<key>, style_bindings.<key>, sources.<id>;
clips:<a>..<b> or clips:<a>,<b> (content, and the relative order they have in the head, whatever order the
reference lists them in); positions:<clips> (timeline start and end in seconds); duration (total length).

  python3 runtime/write_channel.py request.json   # operation: edit.lease | edit.renew | edit.release |
                                                  # edit.propose | edit.commit | edit.submit | edit.discard
"""

import copy
import json
import math
import re
import secrets
import sqlite3
import sys
import time
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import editing_runtime as runtime  # noqa: E402
from media_tools import clock_observation_scope  # noqa: E402
import speech_ops  # noqa: E402
import work_ops  # noqa: E402

DEFAULT_TTL_S = 900
EDIT_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{7,127}')
VERSION = re.compile(r'[0-9a-f]{64}')
TOP_REQUIRED = ('schema', 'edit_id', 'work_id', 'base_version', 'op', 'params', 'frozen')
TOP_OPTIONAL = ('task_id', 'note')
PARAMS = {  # op: (required, optional, at least one of)
    'set_clip': (('clip_id',), ('gain_db', 'mute'), ('gain_db', 'mute')),
    'trim_clip': (('clip_id',), ('start', 'end'), ('start', 'end')),
    'replace_same_length': (('target_clip_id', 'source', 'audio_policy'), (), ()),
    'insert': (('source', 'after_clip_id', 'audio_policy'), (), ()),
    'remove': (('clip_ids', 'ripple'), (), ()),
    'reorder': (('clip_ids',), (), ()),
    'mix_audio': (('track_id',), ('gain_db', 'envelope'), ('gain_db', 'envelope')),
    'edit_caption': (('caption_id',), ('text', 'start', 'end'), ('text', 'start', 'end')),
    'undo_edit': (('sequence',), (), ()),
    'set_caption_style': ((), ('font_size', 'margin_v', 'color_rgb'), ('font_size', 'margin_v', 'color_rgb')),
    'restore_version': (('sequence',), (), ()),
    'adopt_generation': (('task_id', 'result_sha256', 'source_frames', 'target_clip_id'), ('reuse_review',), ()),
    'apply_style_plan': (('style_plan',), (), ()),
    'regrade_layer': (('layer_id', 'params'), (), ()),
    'restore_words': (('transcript', 'word_ids'), (), ()),
    'set_component_props': (('instance_id', 'props'), (), ()),
    'remove_ranges': (('ranges',), ('transcript', 'boundary_evidence'), ()),
    'add_component': (('component', 'design_system', 'props', 'slot', 'start', 'duration'), (), ()),
    'remove_component': (('instance_id',), (), ()),
    'trim_words': (('transcript', 'word_ids'), ('protected_word_ids', 'boundary_evidence'), ()),
}
NOT_YET = {
    'adopt_generation': '生成结果的采用走 generation-task 账本与复用复核，写入通道暂不编译',
    'regrade_layer': '调色层修改尚未接入写入通道',
}
MAPS = ('captions', 'audio_tracks', 'notes', 'style_bindings')
STYLE_OPS = ('apply_style_plan', 'set_component_props', 'add_component', 'remove_component')
EMPTY_DIFF = {
    'clips': {'changed': [], 'shifted': [], 'added': [], 'removed': []},
    'captions': [],
    'audio_tracks': [],
    'components': [],
}
_MISSING = object()


class ChannelError(Exception):
    """Lease, ledger or store problems. No receipt: nothing about the intent was decided."""

    @property
    def code(self):
        return str(self).split(':')[0]


class Rejection(Exception):
    """A decision about the intent itself; recorded with its receipt and replayed as such."""

    def __init__(self, code, conflicts=(), relaxable=(), checks=()):
        super().__init__(code)
        self.code = code
        self.conflicts = [str(c) for c in conflicts]
        self.relaxable = [str(r) for r in relaxable]
        self.checks = list(checks)


# ---------------------------------------------------------------- ledger and lease


def channel_dir(store):
    # One ledger per database file: a symlink or other alias of the store must reach the same leases and edits,
    # as work_ops.connect() reaches the same database.
    store = Path(store).resolve()
    return store.parent / (store.name + '.channel')


def _open_ledger(store):
    folder = channel_dir(store)
    folder.mkdir(exist_ok=True)
    db = sqlite3.connect(str(folder / 'ledger.sqlite3'), timeout=5, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute(
            'CREATE TABLE IF NOT EXISTS leases(lease_id TEXT PRIMARY KEY, holder TEXT NOT NULL, '
            'acquired_at REAL NOT NULL, expires_at REAL NOT NULL, released_at REAL)'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS edits(edit_id TEXT PRIMARY KEY, intent_digest TEXT NOT NULL, '
            'intent TEXT NOT NULL, state TEXT NOT NULL, proposal TEXT, receipt TEXT, '
            'updated_at REAL NOT NULL)'
        )
    except BaseException:
        db.close()  # a busy or corrupt ledger raises here; close before LEDGER_BUSY or the raw error
        raise
    return db


@contextmanager
def _txn(store):
    try:
        db = _open_ledger(store)
    except sqlite3.OperationalError as exc:
        raise ChannelError('LEDGER_BUSY: ' + str(exc)) from exc
    try:
        db.execute('BEGIN IMMEDIATE')
        yield db
        db.execute('COMMIT')
    except sqlite3.OperationalError as exc:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise ChannelError('LEDGER_BUSY: ' + str(exc)) from exc
    except BaseException:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise
    finally:
        db.close()


def _now(now):
    return time.time() if now is None else float(now)


def _active(db, now):
    row = db.execute(
        'SELECT * FROM leases WHERE released_at IS NULL AND expires_at > ? ORDER BY acquired_at DESC LIMIT 1', (now,)
    ).fetchone()
    return dict(row) if row else None


def _store(store):
    path = Path(store)
    if not (path.is_absolute() and path.is_file()):
        raise ChannelError('WORK_STORE_NOT_FOUND: ' + str(store))
    return path


def _require_lease(db, lease_id, now):
    if not isinstance(lease_id, str) or not lease_id:
        raise ChannelError('LEASE_REQUIRED')
    active = _active(db, now)
    if active is None or active['lease_id'] != lease_id:
        holder = (' (held by ' + active['holder'] + ')') if active else ''
        raise ChannelError('LEASE_NOT_ACTIVE' + holder)
    return active


def _lease_view(store, row):
    return {
        'schema': 'write-lease/1',
        'store': str(store),
        'lease_id': row['lease_id'],
        'holder': row['holder'],
        'acquired_at': row['acquired_at'],
        'expires_at': row['expires_at'],
    }


def open_lease(store, holder, ttl_s=DEFAULT_TTL_S, now=None):
    """Take the Work's single write lease. Fails with LEASE_HELD while another lease is active."""
    store = _store(store)
    if not isinstance(holder, str) or not holder.strip():
        raise ChannelError('LEASE_HOLDER_REQUIRED')
    if type(ttl_s) not in (int, float) or not 1 <= ttl_s <= 86400:
        raise ChannelError('LEASE_TTL_INVALID')
    now = _now(now)
    with _txn(store) as db:
        active = _active(db, now)
        if active is not None:
            raise ChannelError('LEASE_HELD: ' + active['holder'])
        row = {
            'lease_id': secrets.token_hex(16),
            'holder': holder.strip(),
            'acquired_at': now,
            'expires_at': now + ttl_s,
        }
        db.execute(
            'INSERT INTO leases VALUES(?,?,?,?,NULL)',
            (row['lease_id'], row['holder'], row['acquired_at'], row['expires_at']),
        )
    return _lease_view(store, row)


def renew_lease(store, lease_id, ttl_s=DEFAULT_TTL_S, now=None):
    store = _store(store)
    if type(ttl_s) not in (int, float) or not 1 <= ttl_s <= 86400:
        raise ChannelError('LEASE_TTL_INVALID')
    now = _now(now)
    with _txn(store) as db:
        row = _require_lease(db, lease_id, now)
        row['expires_at'] = now + ttl_s
        db.execute('UPDATE leases SET expires_at=? WHERE lease_id=?', (row['expires_at'], lease_id))
    return _lease_view(store, row)


def release_lease(store, lease_id, now=None):
    store = _store(store)
    now = _now(now)
    with _txn(store) as db:
        _require_lease(db, lease_id, now)
        db.execute('UPDATE leases SET released_at=? WHERE lease_id=?', (now, lease_id))
    return {'schema': 'write-lease/1', 'store': str(store), 'lease_id': lease_id, 'released_at': now}


def lease_gate(store, lease_id, now=None):
    """Called by work-version before a mutating write.

    No active lease: plain writes pass (local tools and the GUI keep working), and a write
    that names a lease is refused because that lease is not active. Active lease: only a
    write carrying that lease passes."""
    path = channel_dir(store) / 'ledger.sqlite3'
    active = None
    if path.is_file():
        try:
            db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
            db.row_factory = sqlite3.Row
            try:
                active = _active(db, _now(now))
            finally:
                db.close()
        except sqlite3.OperationalError as exc:
            if 'no such table' not in str(exc):
                raise runtime.ContractError('WORK_LEASE_UNREADABLE: ' + str(exc)) from exc
    if active is None:
        if lease_id is not None:
            raise runtime.ContractError('WORK_LEASE_NOT_ACTIVE')
        return
    if lease_id != active['lease_id']:
        raise runtime.ContractError('WORK_LEASE_HELD: ' + active['holder'])


# ---------------------------------------------------------------- reading the Work


def _read(store, sequence=None):
    try:
        db = work_ops.connect(str(store))
        try:
            return work_ops.load(db, sequence)
        finally:
            db.close()
    except sqlite3.OperationalError as exc:
        raise ChannelError('WORK_BUSY: ' + str(exc)) from exc
    except runtime.ContractError as exc:
        raise ChannelError(str(exc)) from exc


def read_revision(store, sequence):
    """Default readback: the stored revision at that sequence, hash-checked by load()."""
    return _read(store, sequence)


def _landed(store, candidate):
    """A revision committed from this edit's own candidate, if one exists (recovery after a crash).

    Matched on the whole candidate reference: two edits that ask for the same change on the same base write
    identical candidate bytes, but each under its own edit folder, so the hash alone would take another
    edit's revision for this one."""
    want = (str(Path(candidate['path']).resolve()), candidate['sha256'])
    try:
        db = work_ops.connect(str(store))
        try:
            rows = db.execute(
                "SELECT sequence, version, extra FROM revisions WHERE action='commit' ORDER BY sequence"
            ).fetchall()
        finally:
            db.close()
    except sqlite3.OperationalError as exc:
        raise ChannelError('WORK_BUSY: ' + str(exc)) from exc
    for row in rows:
        landed = json.loads(row['extra']).get('candidate') or {}
        if isinstance(landed.get('path'), str) and (str(Path(landed['path']).resolve()), landed.get('sha256')) == want:
            return row['sequence'], row['version']
    return None


def _revision_action(store, sequence):
    try:
        db = work_ops.connect(str(store))
        try:
            row = db.execute('SELECT action FROM revisions WHERE sequence=?', (sequence,)).fetchone()
        finally:
            db.close()
    except sqlite3.OperationalError as exc:
        raise ChannelError('WORK_BUSY: ' + str(exc)) from exc
    return row['action'] if row else None


# ---------------------------------------------------------------- intent validation


def _number(value, name, low=None, high=None):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise Rejection('INTENT_INVALID', ['params.' + name + ' 必须是数'])
    if (low is not None and value < low) or (high is not None and value > high):
        raise Rejection('INTENT_INVALID', [f'params.{name} 超出范围 [{low}, {high}]'])
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise Rejection('INTENT_INVALID', ['params.' + name + ' 必须是非空字符串'])
    return value


def _ids(value, name, minimum):
    if (
        not isinstance(value, list)
        or len(value) < minimum
        or len(set(map(str, value))) != len(value)
        or not all(isinstance(x, str) and x for x in value)
    ):
        raise Rejection('INTENT_INVALID', [f'params.{name} 必须是至少 {minimum} 个不重复编号的列表'])
    return value


def _usable(intent):
    """Fields a receipt needs. Without them nothing can be recorded, so this raises."""
    if not isinstance(intent, dict):
        raise ChannelError('INTENT_INVALID: edit-intent/1 must be an object')
    if not (isinstance(intent.get('edit_id'), str) and EDIT_ID.fullmatch(intent['edit_id'])):
        raise ChannelError('INTENT_INVALID: edit_id')
    if not (isinstance(intent.get('base_version'), str) and VERSION.fullmatch(intent['base_version'])):
        raise ChannelError('INTENT_INVALID: base_version')
    if not (isinstance(intent.get('work_id'), str) and intent['work_id']):
        raise ChannelError('INTENT_INVALID: work_id')
    try:
        return runtime.fingerprint(intent)
    except (TypeError, ValueError) as exc:
        raise ChannelError('INTENT_INVALID: not canonical JSON: ' + str(exc)) from exc


def check_intent(intent):
    """Structural rules of edit-intent/1 (mirrors contracts/schemas/edit-intent.schema.json)."""
    problems = []
    keys = set(intent)
    problems += ['缺少 ' + k for k in TOP_REQUIRED if k not in keys]
    problems += ['多余字段 ' + k for k in sorted(keys - set(TOP_REQUIRED) - set(TOP_OPTIONAL))]
    if intent.get('schema') != 'edit-intent/1':
        problems.append('schema 必须是 edit-intent/1')
    if intent.get('op') not in PARAMS:
        problems.append('op 未知：' + str(intent.get('op')))
    frozen = intent.get('frozen')
    if not (isinstance(frozen, list) and all(isinstance(x, str) and x for x in frozen)):
        problems.append('frozen 必须是冻结对象引用的列表')
    for field in TOP_OPTIONAL:
        if field in intent and not isinstance(intent[field], str):
            problems.append(field + ' 必须是字符串')
    params = intent.get('params')
    if not isinstance(params, dict):
        problems.append('params 必须是对象')
    elif intent.get('op') in PARAMS:
        required, optional, one_of = PARAMS[intent['op']]
        problems += ['params 缺少 ' + k for k in required if k not in params]
        problems += ['params 多余字段 ' + k for k in sorted(set(params) - set(required) - set(optional))]
        if one_of and not any(k in params for k in one_of):
            problems.append('params 至少要有 ' + '、'.join(one_of) + ' 之一')
        source = params.get('source')
        if intent['op'] in ('replace_same_length', 'insert') and source is not None:
            if not isinstance(source, dict) or set(source) - {'source_id', 'file', 'start', 'end'}:
                problems.append('params.source 只能含 source_id 或 file、start、end')
            elif ('source_id' in source) == ('file' in source):
                problems.append('params.source 需要 source_id 与 file 二者之一')
        if 'audio_policy' in params and params['audio_policy'] not in ('keep-original', 'take-new', 'mute'):
            problems.append('params.audio_policy 未知')
    if problems:
        raise Rejection('INTENT_INVALID', problems, ['按 edit-intent/1 修正后用新的 edit_id 重提'])


# ---------------------------------------------------------------- frozen objects


def _paths(a, b, prefix):
    if a is _MISSING and b is _MISSING:
        return []
    if a is _MISSING:
        return [prefix + ':added']
    if b is _MISSING:
        return [prefix + ':removed']
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            out += _paths(a.get(key, _MISSING), b.get(key, _MISSING), prefix + '.' + key)
        return out
    return [] if a == b else [prefix]


def _source_digest(doc, clip):
    ref = doc['plan']['sources'].get(clip.get('source_id'))
    return ref.get('sha256') if isinstance(ref, dict) else None


def _clip_set(body, order):
    if '..' in body:
        first, _, last = body.partition('..')
        if first not in order or last not in order or order.index(first) > order.index(last):
            return None
        return order[order.index(first) : order.index(last) + 1]
    ids = [x.strip() for x in body.split(',')]
    # The reference only picks the protected clips; their order is the head's (c2,c1 freezes c1 then c2 as they stand).
    return [x for x in order if x in ids] if all(x in order for x in ids) else None


def timeline_spans(doc, rendered=False):
    """{clip id: (start, end)} in timeline seconds as exact fractions, and the total length. With rendered=True each
    clip lasts the whole number of output frames the renderer gives it (editing_runtime.normalize_plan)."""
    fps = _f(doc['plan']['fps']) if rendered and doc['plan'].get('fps') is not None else None
    spans, position = {}, Fraction(0)
    for clip in doc['plan']['clips']:
        length = (_f(clip['end']) - _f(clip['start'])) / _f(clip.get('speed', 1))
        if fps is not None:
            length = Fraction(round(length * fps)) / fps
        spans[clip['id']] = (position, position + length)
        position += length
    return spans, position


def frozen_conflicts(head, candidate, refs):
    """Per-reference checks and field-level conflicts. Frozen means the object itself is
    unchanged; clips may move along the timeline but keep content and relative order."""
    order = [c['id'] for c in head['plan']['clips']]
    before = {c['id']: c for c in head['plan']['clips']}
    after = {c['id']: c for c in candidate['plan']['clips']}
    after_order = [c['id'] for c in candidate['plan']['clips']]
    old_spans, old_total = timeline_spans(head)
    new_spans, new_total = timeline_spans(candidate)
    # Frozen timing holds both in exact source time and in rendered frames: cuts with the same summed length can
    # round to a different number of frames, and the picture after them moves.
    old_frames, old_rendered = timeline_spans(head, rendered=True)
    new_frames, new_rendered = timeline_spans(candidate, rendered=True)
    checks, conflicts, unknown = [], [], []
    for ref in refs:
        found = []
        position_ref = re.fullmatch(r'positions:(.+)', ref)
        clip_ref = re.fullmatch(r'clips[:.](.+)', ref)
        if ref == 'duration':
            if old_total != new_total:
                found = [f'duration:{_out(old_total)}->{_out(new_total)}']
            elif old_rendered != new_rendered:
                found = [f'duration:{_out(old_rendered)}->{_out(new_rendered)}']
            checks.append(
                {
                    'name': 'frozen:' + ref,
                    'status': 'fail' if found else 'pass',
                    **({'detail': '、'.join(found)} if found else {}),
                }
            )
            conflicts += found
            continue
        if position_ref:
            ids = _clip_set(position_ref.group(1), order)
            if ids is None:
                unknown.append(ref)
                continue
            found = [
                f'positions.{cid}'
                for cid in ids
                if new_spans.get(cid) != old_spans[cid] or new_frames.get(cid) != old_frames[cid]
            ]
            checks.append(
                {
                    'name': 'frozen:' + ref,
                    'status': 'fail' if found else 'pass',
                    **({'detail': '、'.join(found)} if found else {}),
                }
            )
            conflicts += found
            continue
        entry_ref = re.fullmatch(r'(captions|audio_tracks|notes|style_bindings|sources)\.(.+)', ref)
        if ref in MAPS or ref == 'caption_style':
            found = _paths(head[ref], candidate[ref], ref)
        elif clip_ref:
            ids = _clip_set(clip_ref.group(1), order)
            if ids is None:
                unknown.append(ref)
                continue
            for cid in ids:
                found += _paths(before[cid], after.get(cid, _MISSING), 'clips.' + cid)
                # The same source_id can name other bytes in an earlier version (restore_version): compare what the
                # clip actually shows and plays, by digest, not only the record (a moved path with the same bytes is fine).
                if cid in after and _source_digest(head, before[cid]) != _source_digest(candidate, after[cid]):
                    found.append(f'clips.{cid}.source')
            kept = [cid for cid in after_order if cid in ids]
            if kept != [cid for cid in ids if cid in after]:
                found.append('clips:order')
        elif entry_ref:
            field, key = entry_ref.groups()
            pool_a = head['plan']['sources'] if field == 'sources' else head[field]
            pool_b = candidate['plan']['sources'] if field == 'sources' else candidate[field]
            if key not in pool_a:
                unknown.append(ref)
                continue
            found = _paths(pool_a[key], pool_b.get(key, _MISSING), ref)
        else:
            unknown.append(ref)
            continue
        checks.append(
            {
                'name': 'frozen:' + ref,
                'status': 'fail' if found else 'pass',
                **({'detail': '、'.join(found)} if found else {}),
            }
        )
        conflicts += found
    return checks, conflicts, unknown


# ---------------------------------------------------------------- compiling intents


def _f(value):
    return Fraction(str(value))


def _out(value):
    return int(value) if value.denominator == 1 else float(value)


def _index(doc, cid):
    for i, clip in enumerate(doc['plan']['clips']):
        if clip['id'] == cid:
            return i
    raise Rejection('CLIP_UNKNOWN', ['clips.' + str(cid)], ['重读作品，使用现有的片段编号'])


def _source(doc, src, store):
    """Source id for an intent's source reference; adds a new source entry for a new file."""
    sources = doc['plan']['sources']
    if 'source_id' in src:
        if src['source_id'] not in sources:
            raise Rejection('SOURCE_UNKNOWN', ['sources.' + str(src['source_id'])], ['重读作品，使用现有的素材编号'])
        return src['source_id']
    ref = src['file']
    if not (
        isinstance(ref, dict)
        and set(ref) == {'path', 'sha256'}
        and isinstance(ref['path'], str)
        and isinstance(ref['sha256'], str)
        and VERSION.fullmatch(ref['sha256'])
    ):
        raise Rejection('INTENT_INVALID', ['params.source.file 需要 path 与 sha256'])
    path = Path(ref['path'])
    path = path if path.is_absolute() else Path(store).parent / path
    if not path.is_file():
        raise Rejection('SOURCE_FILE_MISSING', [ref['path']], ['核对素材路径'])
    if runtime.sha256(path) != ref['sha256']:
        raise Rejection('SOURCE_HASH_MISMATCH', [ref['path']], ['重新计算素材的 SHA-256 后重提'])
    for sid, existing in sources.items():
        if existing.get('sha256') == ref['sha256']:
            return sid
    stem = re.sub(r'[^A-Za-z0-9_-]', '-', path.stem)[:60] or 'source'
    sid, n = stem, 2
    while sid in sources:
        sid, n = f'{stem}-{n}', n + 1
    sources[sid] = {'path': str(path.resolve()), 'sha256': ref['sha256']}
    return sid


def _range(src):
    start = _f(_number(src.get('start'), 'source.start', 0))
    end = _f(_number(src.get('end'), 'source.end', 0))
    if not start < end:
        raise Rejection('SOURCE_RANGE_INVALID', ['params.source'], ['入点必须早于出点'])
    return start, end


def _audio_policy(clip, policy):
    if policy == 'keep-original':
        raise Rejection(
            'OP_PARAM_UNSUPPORTED',
            ['params.audio_policy=keep-original'],
            ['改用 take-new（用新素材的声音）或 mute', '保留原声需要把声音拆到独立音轨，写入通道尚未支持'],
        )
    if policy == 'mute':
        clip['mute'] = True
    else:
        clip.pop('mute', None)


def _anchored(doc, clip_ids):
    caps = [f'captions.{k}' for k, cue in doc['captions'].items() if cue['clip_id'] in clip_ids]
    audio = [f'audio_tracks.{k}' for k, t in doc['audio_tracks'].items() if t['anchor_clip_id'] in clip_ids]
    visual = [
        f'visual_layers.{k}'
        for k, layer in doc.get('visual_layers', {}).items()
        if layer.get('anchor_clip_id') in clip_ids
    ]
    return caps + audio + visual


def _fps(doc):
    return _f(doc['plan']['fps'])


# ---------------------------------------------------------------- word-level edits


def _load_transcript(store, ref, tools):
    """A word-transcript/1 file named by the intent, checked by hash and by transcript-import's rules."""
    if not (
        isinstance(ref, dict)
        and set(ref) == {'path', 'sha256'}
        and isinstance(ref['path'], str)
        and isinstance(ref['sha256'], str)
        and VERSION.fullmatch(ref['sha256'])
    ):
        raise Rejection('INTENT_INVALID', ['params.transcript 需要 path 与 sha256'])
    path = Path(ref['path'])
    path = path if path.is_absolute() else Path(store).parent / path
    if not path.is_file():
        raise Rejection('TRANSCRIPT_FILE_MISSING', [ref['path']], ['核对转写文件路径'])
    if runtime.sha256(path) != ref['sha256']:
        raise Rejection('TRANSCRIPT_HASH_MISMATCH', [ref['path']], ['转写文件已变化，重新读取后重提'])
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
        speech_ops.validate_transcript(document, tools)
    except (ValueError, OSError, runtime.ContractError) as exc:
        raise Rejection('TRANSCRIPT_INVALID', [str(exc)[:200]], ['按 word-transcript/1 修正转写']) from exc
    if document['timing'] == 'estimated':
        raise Rejection(
            'ESTIMATED_WORD_TIMES_NOT_EDIT_BOUNDARIES',
            ['timing=estimated'],
            ['先做对齐（model-aligned）或人工核对（human-checked）', '改为整句、整段的修改（remove、trim_clip）'],
        )
    return document


BOUNDARY_METHODS = ('waveform-review', 'listening-review', 'alignment-review')


def _boundary_check(store, evidence):
    """The boundary-evidence check of a cut. Without evidence it is not run. With evidence, the review record must be
    the file it names (path, relative to the store's folder or absolute, and SHA-256); it then passes on that identity
    only, never in place of listening to the join."""
    if evidence is None:
        return {'name': 'boundary-evidence', 'status': 'not-run', 'detail': '接点没有波形或听检记录；交付前需听检'}
    artifact = evidence.get('artifact') if isinstance(evidence, dict) else None
    if not (
        isinstance(evidence, dict)
        and set(evidence) == {'method', 'artifact'}
        and evidence['method'] in BOUNDARY_METHODS
        and isinstance(artifact, dict)
        and set(artifact) == {'path', 'sha256'}
        and isinstance(artifact['path'], str)
        and isinstance(artifact['sha256'], str)
        and VERSION.fullmatch(artifact['sha256'])
    ):
        raise Rejection('INTENT_INVALID', ['params.boundary_evidence 需要 method 与 artifact{path, sha256}'])
    path = Path(artifact['path'])
    if not path.is_absolute() and store is not None:
        path = Path(store).parent / path
    if not path.is_file():
        raise Rejection(
            'BOUNDARY_EVIDENCE_MISSING',
            [artifact['path']],
            ['核对波形或听检记录的路径', '去掉 boundary_evidence，接点按未听检处理'],
        )
    if runtime.sha256(path) != artifact['sha256']:
        raise Rejection('BOUNDARY_EVIDENCE_HASH_MISMATCH', [artifact['path']], ['记录文件已变化，重新读取后重提'])
    return {
        'name': 'boundary-evidence',
        'status': 'pass',
        'detail': evidence['method'] + '；只核对了记录文件身份，未代替听检',
    }


def _word_setup(doc, p, transcript):
    words = transcript['words']
    by_id = {w['id']: w for w in words}
    ids = _ids(p['word_ids'], 'word_ids', 1)
    unknown = [w for w in ids if w not in by_id]
    if unknown:
        raise Rejection('WORD_UNKNOWN', unknown, ['用 transcript_words 查看词编号'])
    sha = transcript['source']['sha256']
    sources = doc['plan']['sources']
    same = lambda clip: sources[clip['source_id']]['sha256'] == sha  # noqa: E731
    return words, by_id, ids, same


def _contains(clip, word):
    return _f(clip['start']) <= _f(word['start']) and _f(word['end']) <= _f(clip['end'])


def _covered(doc, transcript, word):
    sha = transcript['source']['sha256']
    sources = doc['plan']['sources']
    return any(sources[c['source_id']]['sha256'] == sha and _contains(c, word) for c in doc['plan']['clips'])


def _trim_words(doc, p, transcript, digest, store=None):
    """Cut each run of removed words out of its clip, midway in the pauses on both sides.

    A cut needs one frame of room between it and every kept word on each side, so frame
    rounding can neither clip a kept word nor leave a sliver of a removed one. Captions and
    anchored sound keep their picture: their times are re-anchored to the part they now
    start in; caption text is not rewritten."""
    words, by_id, ids, same = _word_setup(doc, p, transcript)
    protected = p.get('protected_word_ids', [])
    if protected:
        _ids(protected, 'protected_word_ids', 1)
        unknown = [w for w in protected if w not in by_id]
        if unknown:
            raise Rejection('WORD_UNKNOWN', unknown, ['用 transcript_words 查看词编号'])
    hit = sorted(set(protected) & set(ids))
    if hit:
        raise Rejection('PROTECTED_WORD_DELETED', hit, ['从删词清单中去掉这些词', '请用户解除对这些词的保护'])
    frame = 1 / Fraction(str(doc['plan']['fps']))
    clips = doc['plan']['clips']
    order = [c['id'] for c in clips]
    holders = {}
    for wid in ids:
        word = by_id[wid]
        inside = [i for i, c in enumerate(clips) if same(c) and _contains(c, word)]
        if not inside:
            crossing = [
                c['id']
                for c in clips
                if same(c) and _f(c['start']) < _f(word['end']) and _f(word['start']) < _f(c['end'])
            ]
            raise Rejection(
                'WORD_CROSSES_CLIP_BOUNDARY' if crossing else 'WORD_NOT_IN_TIMELINE',
                [wid] + crossing,
                ['用 transcript_words 确认这个词在时间线里', '整段的修改用 trim_clip'],
            )
        if len(inside) > 1:
            raise Rejection('WORD_IN_SEVERAL_CLIPS', [wid] + [clips[i]['id'] for i in inside], ['先确定要删哪一处'])
        holders.setdefault(inside[0], []).append(wid)
    tight, extra_checks, kept = [], [], []
    rebuilt = {}
    for index, removed in sorted(holders.items()):
        clip = clips[index]
        if _f(clip.get('speed', 1)) != 1:
            raise Rejection('SPEED_CLIP_WORD_EDIT_UNSUPPORTED', ['clips.' + clip['id']], ['先把速度改回 1，或整段修改'])
        start, end = _f(clip['start']), _f(clip['end'])
        # Words already cut by the clip edge still have audio in this clip.
        local = [w for w in words if start < _f(w['end']) and _f(w['start']) < end]
        kept_words = [w for w in local if w['id'] not in removed]
        kept += [w['id'] for w in kept_words if _contains(clip, w)]
        cuts, i = [], 0
        while i < len(local):
            if local[i]['id'] not in removed:
                i += 1
                continue
            j = i
            while j + 1 < len(local) and local[j + 1]['id'] in removed:
                j += 1
            before = local[i - 1] if i > 0 else None
            after = local[j + 1] if j + 1 < len(local) else None
            first_w, last_w = local[i], local[j]
            if before is not None and _f(first_w['start']) - _f(before['end']) < 2 * frame:
                tight.append(before['id'] + '|' + first_w['id'])
            if after is not None and _f(after['start']) - _f(last_w['end']) < 2 * frame:
                tight.append(last_w['id'] + '|' + after['id'])
            cut_a = (_f(before['end']) + _f(first_w['start'])) / 2 if before is not None else start
            cut_b = (_f(last_w['end']) + _f(after['start'])) / 2 if after is not None else end
            cuts.append((cut_a, cut_b))
            i = j + 1
        parts, cursor = [], start
        for a, b in cuts:
            parts.append((cursor, a))
            cursor = b
        parts.append((cursor, end))
        parts = [(a, b) for a, b in parts if b - a >= frame]
        for word in kept_words:
            audible_start = max(start, _f(word['start']))
            audible_end = min(end, _f(word['end']))
            if not any(a <= audible_start and audible_end <= b for a, b in parts):
                tight.append(word['id'])
        if not parts and not kept_words:
            raise Rejection('USE_REMOVE', ['clips.' + clip['id']], ['这段里的词全部要删时，用 remove 删掉整段'])
        rebuilt[index] = (clip, parts)
    if tight:
        raise Rejection(
            'JOIN_TOO_TIGHT', tight, ['连同相邻的词一起删，让切点落在更长的停顿里', '保留这个词', '换一遍 take']
        )
    renamed = _cut_clips(doc, rebuilt, order, {by_id[w]['text'].strip() for w in ids}, extra_checks)
    extra_checks.append(_boundary_check(store, p.get('boundary_evidence')))
    footprint = sorted({cid for ids_here, *_ in renamed.values() for cid in ids_here})
    first = min(order.index(cid) for cid in renamed)
    times = [{'id': w['id'], 'start': w['start'], 'end': w['end']} for w in words if w['id'] in set(ids) | set(kept)]
    return (
        footprint,
        first,
        {
            'word_edit': {'source_sha256': transcript['source']['sha256'], 'removed': ids, 'kept': kept},
            'word_times': times,
            'checks': extra_checks,
        },
    )


def _retarget_color(doc, parts_of, extra_checks):
    """Point explicit color targets (grades and protections) at what is left of each clip: every kept part of a
    split clip, nothing of a removed one. A grade names whole clips, so without this the parts after a cut would
    silently lose it. parts_of: {old clip id: [new clip ids]}. Refuses when a target list would be left empty."""
    color, moved = doc.get('color') or {}, []
    for kind in ('grades', 'protections'):
        for key, spec in sorted((color.get(kind) or {}).items()):
            targets = spec.get('targets')
            if not isinstance(targets, list) or not any(t in parts_of for t in targets):
                continue
            new = list(dict.fromkeys(n for t in targets for n in parts_of.get(t, [t])))
            if not new:
                raise Rejection(
                    'COLOR_TARGETS_REMOVED',
                    [f'color.{kind}.{key}'],
                    ['这条调色或色彩保护只作用在要删的片段上：先改它的目标，或请用户确认'],
                )
            if new != targets:
                spec['targets'] = new
                moved.append(f'color.{kind}.{key}: ' + '、'.join(new))
    if moved:
        extra_checks.append({'name': 'color-targets', 'status': 'pass', 'detail': '；'.join(moved)})


def _cut_clips(doc, rebuilt, order, removed_text, extra_checks):
    """Replace each rebuilt clip by its kept parts; re-anchor captions, anchored sound and visual layers to
    the part they now start in, and shorten a caption or visual layer wherever a cut falls inside its span, also
    in a clip after its anchor. rebuilt: {clip index: (clip, [(source start, source end), ...])}; a clip with no
    parts is removed whole."""
    clips = doc['plan']['clips']
    new_clips, renamed = [], {}
    used_ids = set(order)
    for index, clip in enumerate(clips):
        if index not in rebuilt:
            new_clips.append(clip)
            continue
        clip, parts = rebuilt[index]
        ids_here = []
        for k, (a, b) in enumerate(parts):
            part_id, n = clip['id'] if k == 0 else f"{clip['id']}-{k + 1}", k + 1
            while k > 0 and part_id in used_ids:
                n += 1
                part_id = f"{clip['id']}-{n}"
            used_ids.add(part_id)
            ids_here.append(part_id)
            new_clips.append({**clip, 'id': part_id, 'start': _out(a), 'end': _out(b)})
        renamed[clip['id']] = (ids_here, parts, _f(clip['start']), _f(clip['end']))
    _retarget_color(doc, {old: ids_here for old, (ids_here, *_) in renamed.items()}, extra_checks)
    old_spans, _ = timeline_spans(doc, rendered=True)
    doc['plan']['clips'] = new_clips
    fps = _fps(doc)
    new_spans, _ = timeline_spans(doc, rendered=True)
    moved = _timeline_map(clips, renamed, old_spans, new_spans)
    for cid, cue in doc['captions'].items():
        if cue['clip_id'] in renamed:
            part_ids, parts, start, end = renamed[cue['clip_id']]
            a, b = start + _f(cue['start']), start + _f(cue['end'])
            if b > end:
                raise Rejection('CAPTION_SPANS_CLIPS', ['captions.' + cid], ['先把这条字幕改短，让它落在一段里'])
            placed = _place(parts, a, b, fps)
            if placed is None:
                raise Rejection(
                    'CAPTION_IN_REMOVED_REGION',
                    ['captions.' + cid],
                    ['这条字幕只覆盖被删的词：先用 edit_caption 移到保留的部分，或请用户确认删除字幕'],
                )
            k, rel_a, rel_b = placed
            cue.update(clip_id=part_ids[k], start=_out(rel_a), end=_out(rel_b))
        elif cue['clip_id'] in old_spans:
            # A caption on a clip that is not cut may still run on into one that is: like a visual layer, it keeps
            # its anchor, and both ends stay on the picture they covered (a cut inside it shortens it).
            old_base, new_base = old_spans[cue['clip_id']][0], new_spans[cue['clip_id']][0]
            a, b = _f(cue['start']), _f(cue['end'])
            (new_a, kept), new_b = moved(old_base + a, start=True), moved(old_base + b)[0]
            if not kept or new_b <= new_a:
                raise Rejection(
                    'CAPTION_IN_REMOVED_REGION',
                    ['captions.' + cid],
                    ['这条字幕开始处的画面被删了：先用 edit_caption 移到保留的部分，或请用户确认删除字幕'],
                )
            if (new_a - new_base, new_b - new_base) == (a, b):
                continue
            cue.update(start=_out(new_a - new_base), end=_out(new_b - new_base))
        else:
            continue
        stale = sorted(t for t in removed_text if t and t in cue['text'])
        if stale:
            extra_checks.append(
                {
                    'name': 'caption-text:' + cid,
                    'status': 'not-run',
                    'detail': '字幕仍含被删的词：' + '、'.join(stale) + '；需要时用 edit_caption 改字',
                }
            )
    for aid, track in doc['audio_tracks'].items():
        anchor, offset = track['anchor_clip_id'], _f(track['offset'])
        if anchor not in old_spans:
            continue
        old_a, old_b = old_spans[anchor]
        if anchor not in renamed or offset < 0 or offset >= old_b - old_a:
            # Sound may start outside its anchor clip (a negative offset, or one at or past the clip's end) on another
            # clip's picture, which a cut there moves or removes: it keeps that picture, re-anchored to the first
            # kept part when its own clip was cut, or the cut is refused. Sound inside an uncut clip maps to itself.
            new_anchor = renamed[anchor][0][0] if anchor in renamed else anchor
            old_t, new_offset = old_spans[anchor][0] + offset, offset
            if old_t >= 0:  # before the timeline starts there is no picture to cut
                new_t, kept = moved(old_t, start=True)
                if not kept:
                    raise Rejection(
                        'AUDIO_ANCHOR_IN_REMOVED_REGION', ['audio_tracks.' + aid], ['先把这条声音改挂到保留的部分']
                    )
                new_offset = new_t - new_spans[new_anchor][0]
            if (new_anchor, new_offset) != (anchor, offset):
                track.update(anchor_clip_id=new_anchor, offset=_out(new_offset))
            continue
        part_ids, parts, start, end = renamed[anchor]
        anchor_time = start + offset
        placed = _place(parts, anchor_time, None)
        # Caption intervals may be shortened to surviving picture; an audio point may not
        # silently jump to the next retained frame when its original picture was deleted.
        if placed is None or (start <= anchor_time < end and not any(a <= anchor_time < b for a, b in parts)):
            raise Rejection('AUDIO_ANCHOR_IN_REMOVED_REGION', ['audio_tracks.' + aid], ['先把这条声音改挂到保留的部分'])
        k, rel_a, _ = placed
        track.update(anchor_clip_id=part_ids[k], offset=_out(rel_a))
    for lid, layer in doc.get('visual_layers', {}).items():
        anchor = layer.get('anchor_clip_id')
        if anchor not in old_spans:
            continue
        # The layer on the old timeline: it may run past its anchor into later clips, cut or not.
        old_a = old_spans[anchor][0] + Fraction(layer['offset_frames']) / fps
        old_b = old_a + Fraction(layer['duration_frames']) / fps
        if anchor in renamed:
            part_ids, parts, start, end = renamed[anchor]
            a = start + Fraction(layer['offset_frames']) / fps
            if not start <= a < end:
                raise Rejection(
                    'VISUAL_LAYER_OUTSIDE_ANCHOR',
                    ['visual_layers.' + lid],
                    ['先把这个图层改挂到它开始所在的片段，再删'],
                )
            placed = _place(parts, a, None)
            if placed is None or not any(x <= a < y for x, y in parts):
                raise Rejection(
                    'VISUAL_LAYER_IN_REMOVED_REGION',
                    ['visual_layers.' + lid],
                    ['这个图层开始处的画面被删了：先把它移到保留的部分，或请用户确认删除它'],
                )
            k, rel_a, _ = placed
            new_anchor, new_a = part_ids[k], new_spans[part_ids[k]][0] + rel_a
        else:
            new_a, kept = moved(old_a, start=True)
            if not kept:
                raise Rejection(
                    'VISUAL_LAYER_IN_REMOVED_REGION',
                    ['visual_layers.' + lid],
                    ['这个图层开始处的画面被删了：先把它移到保留的部分，或请用户确认删除它'],
                )
            new_anchor = anchor
        # Like a caption, the layer stays on the picture it covered: a cut anywhere inside its span, in the anchor
        # or in a later clip, shortens it, and its end lands on the same picture as before.
        frames = round((moved(old_b)[0] - new_a) * fps)
        rel_a = new_a - new_spans[new_anchor][0]
        if frames < 1:
            raise Rejection(
                'VISUAL_LAYER_IN_REMOVED_REGION',
                ['visual_layers.' + lid],
                ['这个图层盖着的画面几乎都被删了：先删除或移动它'],
            )
        if frames != layer['duration_frames']:
            extra_checks.append(
                {
                    'name': 'visual-layer-shortened:' + lid,
                    'status': 'not-run',
                    'detail': f"图层跨过删掉的区间，从 {layer['duration_frames']} 帧缩短为 {frames} 帧；"
                    '组件的出场动画可能被截掉，需要时重新应用风格计划',
                }
            )
        layer.update(anchor_clip_id=new_anchor, offset_frames=round(rel_a * fps), duration_frames=frames)
    return renamed


def _timeline_map(old_clips, renamed, old_spans, new_spans):
    """Old timeline seconds -> (new timeline seconds, kept) through the clips cut here, in rendered frames
    (timeline_spans(rendered=True)). A moment inside a removed range maps to the cut, with kept False."""
    pieces = []  # (old start, old end, new start, new length): the old timeline that survives, in order
    for clip in old_clips:
        old_start, old_end = old_spans[clip['id']]
        if clip['id'] not in renamed:
            pieces.append((old_start, old_end, new_spans[clip['id']][0], old_end - old_start))
            continue
        part_ids, parts, start, _ = renamed[clip['id']]
        speed = _f(clip.get('speed', 1))
        for part_id, (a, b) in zip(part_ids, parts, strict=True):
            new_start, new_end = new_spans[part_id]
            pieces.append(
                (old_start + (a - start) / speed, old_start + (b - start) / speed, new_start, new_end - new_start)
            )
    return _piecewise(pieces)


def _piecewise(pieces):
    """moved(t, start) -> (new t, kept) for (old start, old end, new start, new length) pieces of a timeline, in order:
    a moment in a piece keeps its distance from the piece start; one between pieces maps to the end of the piece
    before it, kept False. An end exactly where a removed stretch begins is kept (its last picture survives); a
    start there is not (its first picture is gone). An end exactly where a piece begins belongs to the piece before
    it (its last picture is the one before that point), so it stays there when the pieces move apart."""

    def moved(t, start=False):
        before = [p for p in pieces if (p[0] <= t if start else p[0] < t)]
        if not before:
            return Fraction(0), False
        old_start, old_end, new_start, length = before[-1]
        if t < old_end:
            return new_start + min(t - old_start, length), True
        return new_start + length, t == old_end and not start

    return moved


def _place(parts, a, b, fps=None):
    """Map a source interval inside one clip onto its kept parts: (part index, start, end) with
    start relative to that part and end on the joined timeline; None when nothing remains. With fps, each
    part before the end lasts the whole number of output frames the renderer gives it (normalize_plan), so
    an end in a later part lands on the same picture as before the cut."""
    lengths = [y - x for x, y in parts]
    if fps is not None:
        lengths = [Fraction(round(length * fps)) / fps for length in lengths]
    start_k = next((k for k, (x, y) in enumerate(parts) if a < y), None)
    if start_k is None:
        return None
    a = max(a, parts[start_k][0])
    if b is None:
        return start_k, a - parts[start_k][0], None
    end_k = next((k for k in range(len(parts) - 1, -1, -1) if b > parts[k][0]), None)
    if end_k is None or end_k < start_k:
        return None
    b = min(b, parts[end_k][1])
    offset = sum(lengths[start_k:end_k]) + (b - parts[end_k][0])
    rel_a = a - parts[start_k][0]
    if offset <= rel_a:
        return None
    return start_k, rel_a, offset


def _remove_ranges(doc, p, transcript, store=None):
    """Cut explicit source ranges out of their clips (e.g. a breath-policy plan). Each range lies inside
    one clip of its source and leaves at least a frame on each side; with a transcript, a range may
    not touch any word. Captions and anchored sound are re-anchored as for trim_words."""
    ranges = p['ranges']
    if not (
        isinstance(ranges, list)
        and ranges
        and all(isinstance(r, dict) and set(r) == {'source_id', 'start', 'end'} for r in ranges)
    ):
        raise Rejection('INTENT_INVALID', ['params.ranges 是 [{source_id, start, end}]（源秒），至少一项'])
    frame = 1 / Fraction(str(doc['plan']['fps']))
    clips = doc['plan']['clips']
    order = [c['id'] for c in clips]
    words = transcript['words'] if transcript else []
    if transcript:
        sha = transcript['source']['sha256']
        sources = doc['plan']['sources']
        wrong = [
            r['source_id'] for r in ranges if r['source_id'] in sources and sources[r['source_id']].get('sha256') != sha
        ]
        if wrong:  # an unknown source id is reported below as not in the timeline
            raise Rejection('TRANSCRIPT_SOURCE_MISMATCH', wrong, ['转写稿要对应这些区间的素材'])
    holders = {}
    for r in ranges:
        a, b = _f(_number(r['start'], 'start', 0)), _f(_number(r['end'], 'end', 0))
        if not a < b:
            raise Rejection('RANGE_INVALID', [f"{r['source_id']} {r['start']}–{r['end']}"], ['开始必须早于结束'])
        inside = [
            i
            for i, c in enumerate(clips)
            if c['source_id'] == r['source_id'] and _f(c['start']) <= a and b <= _f(c['end'])
        ]
        if len(inside) != 1:
            crossing = [
                c['id'] for c in clips if c['source_id'] == r['source_id'] and _f(c['start']) < b and a < _f(c['end'])
            ]
            raise Rejection(
                'RANGE_CROSSES_CLIP_BOUNDARY' if crossing else 'RANGE_NOT_IN_TIMELINE',
                [f"{r['source_id']} {r['start']}–{r['end']}"] + crossing,
                ['每个区间要落在同一段里'],
            )
        touched = [w['id'] for w in words if _f(w['start']) < b and a < _f(w['end'])]
        if touched:
            raise Rejection('RANGE_CUTS_WORD', touched, ['区间只能落在停顿里；删词用 trim_words'])
        holders.setdefault(inside[0], []).append((a, b))
    rebuilt = {}
    for index, cuts in sorted(holders.items()):
        clip = clips[index]
        if _f(clip.get('speed', 1)) != 1:
            raise Rejection('SPEED_CLIP_WORD_EDIT_UNSUPPORTED', ['clips.' + clip['id']], ['先把速度改回 1'])
        cuts.sort()
        if any(y > x2 for (_, y), (x2, _) in zip(cuts, cuts[1:], strict=False)):
            raise Rejection('RANGES_OVERLAP', ['clips.' + clip['id']], ['合并重叠的区间'])
        parts, cursor = [], _f(clip['start'])
        for a, b in cuts:
            parts.append((cursor, a))
            cursor = b
        parts.append((cursor, _f(clip['end'])))
        if any(y - x < frame for x, y in parts):
            raise Rejection('JOIN_TOO_TIGHT', ['clips.' + clip['id']], ['区间两侧各要留至少一帧'])
        rebuilt[index] = (clip, parts)
    checks = []
    renamed = _cut_clips(doc, rebuilt, order, set(), checks)
    checks.append(_boundary_check(store, p.get('boundary_evidence')))
    footprint = sorted({cid for ids_here, *_ in renamed.values() for cid in ids_here})
    first = min(order.index(cid) for cid in renamed)
    removed = [{'source_id': r['source_id'], 'start': r['start'], 'end': r['end']} for r in ranges]
    return footprint, first, {'ranges_removed': removed, 'checks': checks}


def _restore_words(doc, p, transcript):
    """Rejoin the two parts a word cut split, when every removed word between them is restored."""
    words, by_id, ids, same = _word_setup(doc, p, transcript)
    if all(_covered(doc, transcript, by_id[w]) for w in ids):
        raise Rejection('NO_CHANGE', ids, ['这些词已在时间线里'])
    clips = doc['plan']['clips']
    order = [c['id'] for c in clips]
    pairs = {}
    for wid in ids:
        word = by_id[wid]
        if _covered(doc, transcript, word):
            raise Rejection('WORD_NOT_REMOVED', [wid], ['只列出被删掉的词'])
        found = [
            i
            for i in range(len(clips) - 1)
            if same(clips[i])
            and same(clips[i + 1])
            and _f(clips[i]['end']) <= _f(word['start'])
            and _f(word['end']) <= _f(clips[i + 1]['start'])
            and _f(clips[i].get('speed', 1)) == 1
            and _f(clips[i + 1].get('speed', 1)) == 1
        ]
        if not found:
            raise Rejection('RESTORE_LOCATION_UNKNOWN', [wid], ['这个词不在两段相邻片段的切口里：用 insert 放回这段'])
        pairs.setdefault(found[0], []).append(wid)
    restored, into, color_moves = [], {}, []
    old_spans, _ = timeline_spans(doc, rendered=True)
    original = {c['id']: _f(c['start']) for c in clips}
    for index in sorted(pairs, reverse=True):
        left, right = clips[index], clips[index + 1]
        gap = [w['id'] for w in words if _f(left['end']) <= _f(w['start']) and _f(w['end']) <= _f(right['start'])]
        missing = [w for w in gap if w not in pairs[index]]
        if missing:
            raise Rejection(
                'RESTORE_PARTIAL_GAP_UNSUPPORTED',
                missing,
                ['把同一切口里的词一起恢复：' + '、'.join(gap), '恢复后再删掉不要的词'],
            )
        if left.get('gain_db') != right.get('gain_db') or bool(left.get('mute')) != bool(right.get('mute')):
            raise Rejection(
                'RESTORE_PARTS_DIFFER',
                ['clips.' + left['id'], 'clips.' + right['id']],
                ['先把两段的音量与静音设成一致'],
            )
        for kind in ('grades', 'protections'):  # a grade names whole clips: the joined clip is graded as one
            for key, spec in sorted(((doc.get('color') or {}).get(kind) or {}).items()):
                if isinstance(spec.get('targets'), list) and (left['id'] in spec['targets']) != (
                    right['id'] in spec['targets']
                ):
                    raise Rejection(
                        'RESTORE_PARTS_DIFFER', [f'color.{kind}.{key}'], ['先让两段的调色与色彩保护目标一致']
                    )
        _retarget_color(doc, {right['id']: [left['id']]}, color_moves)
        left['end'] = right['end']
        into[right['id']] = left['id']
        del clips[index + 1]
        restored += gap
    _rejoin_overlays(doc, order, into, original, old_spans)
    touched = sorted({order[i] for i in pairs} | {order[i + 1] for i in pairs})
    checks = [
        {'name': 'caption-text', 'status': 'not-run', 'detail': '字幕文字不会自动补回恢复的词；需要时用 edit_caption'}
    ]
    checks += color_moves
    times = [{'id': w['id'], 'start': w['start'], 'end': w['end']} for w in words if w['id'] in set(restored)]
    return (
        touched,
        min(pairs),
        {
            'word_edit': {'source_sha256': transcript['source']['sha256'], 'restored': sorted(restored), 'kept': []},
            'word_times': times,
            'checks': checks,
        },
    )


def _move_overlays(doc, old_spans, new_spans, moved, target=None):
    """Move every caption and visual layer through moved(), old timeline -> new (rendered frames), so both ends stay
    on the picture they covered, and every anchored sound so it starts on the same picture, wherever that is (also
    outside its anchor clip); target maps an anchor that no longer exists to the clip that took it over. Returns
    the ids whose start or end picture is gone (moved says not kept); then nothing is changed."""
    target = target or (lambda cid: cid)
    fps, lost, updates = _fps(doc), [], []

    def remap(anchor, a, b):
        base, new_anchor = old_spans[anchor][0], target(anchor)
        (na, keep_a), (nb, keep_b) = moved(base + a, start=True), moved(base + b)
        return new_anchor, na - new_spans[new_anchor][0], nb - new_spans[new_anchor][0], keep_a and keep_b

    for cid, cue in doc['captions'].items():
        if cue['clip_id'] in old_spans:
            anchor, a, b, kept = remap(cue['clip_id'], _f(cue['start']), _f(cue['end']))
            if not kept:
                lost.append('captions.' + cid)
            elif (anchor, a, b) != (cue['clip_id'], _f(cue['start']), _f(cue['end'])):
                updates.append((cue, {'clip_id': anchor, 'start': _out(a), 'end': _out(b)}))
    for lid, layer in doc.get('visual_layers', {}).items():
        if layer.get('anchor_clip_id') in old_spans:
            a = Fraction(layer['offset_frames']) / fps
            anchor, a, b, kept = remap(layer['anchor_clip_id'], a, a + Fraction(layer['duration_frames']) / fps)
            if not kept:
                lost.append('visual_layers.' + lid)
            else:
                updates.append(
                    (
                        layer,
                        {
                            'anchor_clip_id': anchor,
                            'offset_frames': round(a * fps),
                            'duration_frames': round((b - a) * fps),
                        },
                    )
                )
    for aid, track in doc['audio_tracks'].items():
        if track['anchor_clip_id'] not in old_spans:
            continue
        anchor, offset = target(track['anchor_clip_id']), _f(track['offset'])
        old_t = old_spans[track['anchor_clip_id']][0] + offset
        if old_t >= 0:  # before the timeline starts there is no picture to follow
            new_t, kept = moved(old_t, start=True)
            if not kept:
                lost.append('audio_tracks.' + aid)
                continue
            offset = new_t - new_spans[anchor][0]
        if (anchor, offset) != (track['anchor_clip_id'], _f(track['offset'])):
            updates.append((track, {'anchor_clip_id': anchor, 'offset': _out(offset)}))
    if not lost:
        for item, fields in updates:
            item.update(fields)
    return lost


def _rejoin_overlays(doc, order, into, original, old_spans):
    """After restore_words merged clips (into: right part id -> the part it joined), move captions, visual layers and
    anchored sound so they stay on the picture they covered: one anchored to a right part moves onto the joined
    clip, an end that ran past a join on the cut timeline moves past the restored gap with it, and sound that
    started before a right part (a negative offset) keeps starting on the picture it started on."""

    def target(cid):
        while cid in into:
            cid = into[cid]
        return cid

    new_spans, _ = timeline_spans(doc, rendered=True)
    moved = _piecewise(
        [
            (a, b, new_spans[target(cid)][0] + original[cid] - original[target(cid)], b - a)
            for cid in order
            for a, b in [old_spans[cid]]
        ]
    )
    _move_overlays(doc, old_spans, new_spans, moved, target)  # nothing is removed by a restore, so nothing is lost


def _refuse_split(doc, old_spans, code, relax):
    """insert and reorder move whole clips, and everything anchored moves with its clip. A caption, visual layer or
    sound that reaches past its anchor clip onto a neighbour would then sit on other picture when that neighbour no
    longer follows (or precedes) the anchor the same way: refuse instead of silently moving it there."""
    new_spans, _ = timeline_spans(doc, rendered=True)
    moved = _piecewise([(a, b, new_spans[cid][0], b - a) for cid, (a, b) in old_spans.items()])
    trial = copy.deepcopy(doc)
    lost = _move_overlays(trial, old_spans, new_spans, moved)
    split = lost + [
        f'{field}.{key}'
        for field in ('captions', 'visual_layers', 'audio_tracks')
        for key, item in (trial.get(field) or {}).items()
        if item != doc[field][key]
    ]
    if split:
        raise Rejection(code, sorted(set(split)), relax)


def _undo(doc, before, after, sequence):
    """Revert one earlier edit (before -> after) on the head copy `doc`, field by field.

    A field is reverted only while the head still holds the edit's value; a head that already
    holds the earlier value counts as done; any third value is a conflict, because a later
    edit changed it again. Structural edits (clips added, removed or reordered; captions or
    tracks added or removed) and fields outside clips, captions, audio tracks, caption style
    and notes are refused."""
    problems = []
    if [c['id'] for c in before['plan']['clips']] != [c['id'] for c in after['plan']['clips']]:
        problems.append('clips:membership-or-order')
    for field in ('captions', 'audio_tracks', 'notes'):
        if field != 'notes' and set(before[field]) != set(after[field]):
            problems.append(field + ':membership')
    if (before['caption_style'] is None) != (after['caption_style'] is None):
        problems.append('caption_style:presence')
    for key in sorted(set(before) | set(after)):
        if key not in ('schema', 'plan', 'captions', 'audio_tracks', 'caption_style', 'notes') and before.get(
            key, _MISSING
        ) != after.get(key, _MISSING):
            problems.append(key)
    for key in sorted(set(before['plan']) | set(after['plan'])):
        if key not in ('clips', 'sources') and before['plan'].get(key, _MISSING) != after['plan'].get(key, _MISSING):
            problems.append('plan.' + key)
    if problems:
        raise Rejection(
            'UNDO_SCOPE_UNSUPPORTED',
            problems,
            ['删词的撤销用 restore_words', '用 restore_version 恢复整版（会覆盖之后的修改）', '写一个明确的反向意图'],
        )
    changes = []
    old_clips = {c['id']: c for c in before['plan']['clips']}
    new_clips = {c['id']: c for c in after['plan']['clips']}
    pairs = [('clips', cid, old_clips[cid], new_clips[cid]) for cid in old_clips]
    pairs += [
        (field, oid, before[field][oid], after[field][oid])
        for field in ('captions', 'audio_tracks')
        for oid in sorted(before[field])
    ]
    pairs += [
        ('caption_style', None, before['caption_style'] or {}, after['caption_style'] or {}),
        ('notes', None, before['notes'], after['notes']),
    ]
    for kind, oid, old_obj, new_obj in pairs:
        for field in sorted(set(old_obj) | set(new_obj)):
            old, new = old_obj.get(field, _MISSING), new_obj.get(field, _MISSING)
            if old != new and not (kind == 'clips' and field == 'id'):
                changes.append((kind, oid, field, old, new))
    clips = {c['id']: c for c in doc['plan']['clips']}
    reverted, conflicts = [], []
    for kind, oid, field, old, new in changes:
        label = '.'.join(x for x in (kind, oid, field) if x is not None)
        obj = (
            clips.get(oid)
            if kind == 'clips'
            else doc['caption_style']
            if kind == 'caption_style'
            else doc['notes']
            if kind == 'notes'
            else doc[kind].get(oid)
        )
        if obj is None:
            conflicts.append(label + ':removed-later')
            continue
        current = obj.get(field, _MISSING)
        if current == old:
            continue
        if current != new:
            conflicts.append(label)
            continue
        if old is _MISSING:
            del obj[field]
        else:
            obj[field] = copy.deepcopy(old)
        reverted.append({'path': [kind, oid, field], **({'absent': True} if old is _MISSING else {'value': old})})
    if conflicts:
        raise Rejection(
            'UNDO_CONFLICT',
            conflicts,
            ['只撤销之后没有再被改动的部分', '先用 work_diff 看之后的修改，再写明确的反向意图'],
        )
    if not reverted:
        raise Rejection('NO_CHANGE', [f'sequence={sequence}'], ['这次修改已经被撤销或改回'])
    for row in reverted:
        if row['path'][0] == 'clips' and row['path'][2] == 'source_id' and 'value' in row:
            if row['value'] not in doc['plan']['sources']:
                doc['plan']['sources'][row['value']] = copy.deepcopy(before['plan']['sources'][row['value']])
    return reverted


def compile_intent(intent, head_doc, store, digest, history=None, transcript=None, materials=None):
    """Apply the intent to a copy of the head document.

    Returns (candidate, footprint clip ids, freeze plan, extra) where the freeze plan names the
    clips whose frame positions must not move and whether total duration must hold, and extra
    carries what readback needs (the inserted clip id, the reverted fields)."""
    op, p = intent['op'], intent['params']
    if op in NOT_YET:
        raise Rejection('OP_NOT_YET_COMPILED', ['op=' + op], [NOT_YET[op]])
    doc = copy.deepcopy(head_doc)
    clips = doc['plan']['clips']
    order = [c['id'] for c in clips]
    keep_length = op in ('set_clip', 'replace_same_length', 'mix_audio', 'edit_caption', 'reorder', 'set_caption_style')
    footprint, first, last, extra = [], None, None, {}
    if op == 'remove_ranges':
        footprint, first, range_extra = _remove_ranges(doc, p, transcript, store)
        keep_length = False
        extra.update(range_extra)
    elif op in ('trim_words', 'restore_words'):
        work = _trim_words if op == 'trim_words' else _restore_words
        footprint, first, word_extra = (
            work(doc, p, transcript, digest, store) if op == 'trim_words' else work(doc, p, transcript)
        )
        keep_length = False
        extra.update(word_extra)
    elif op in STYLE_OPS:
        layers = doc.setdefault('visual_layers', {})
        for lid in materials['removed']:
            del layers[lid]
        layers.update(copy.deepcopy(materials['layers']))
        if not layers:
            doc.pop('visual_layers')
        if materials['note'] is None:
            doc['notes'].pop('style_plan', None)
        else:
            doc['notes']['style_plan'] = copy.deepcopy(materials['note'])
        keep_length = True
        extra.update(
            style_layers={lid: layer['source']['sha256'] for lid, layer in materials['layers'].items()},
            style_removed=list(materials['removed']),
            style_plan_sha256=(materials['note'] or {}).get('plan_sha256'),
        )
        if op == 'set_component_props':
            extra['component_props'] = materials['note']['instances'][intent['params']['instance_id']]['props']
        if op == 'add_component':
            extra['instance_id'] = materials['instance_id']
    elif op == 'restore_version':
        doc = copy.deepcopy(history[1])
        footprint = sorted({c['id'] for c in head_doc['plan']['clips'] + doc['plan']['clips']})
        keep_length, first = False, 0
        extra['restored_document_sha256'] = runtime.fingerprint(doc)
    elif op == 'set_caption_style':
        style = doc['caption_style']
        if style is None:
            raise Rejection('CAPTION_STYLE_MISSING', ['caption_style'], ['作品还没有字幕样式，先加字幕'])
        if 'font_size' in p:
            if type(p['font_size']) is not int or not 8 <= p['font_size'] <= 300:
                raise Rejection('INTENT_INVALID', ['params.font_size 必须是 8–300 的整数'])
            style['font_size'] = p['font_size']
        if 'margin_v' in p:
            if type(p['margin_v']) is not int or p['margin_v'] < 0:
                raise Rejection('INTENT_INVALID', ['params.margin_v 必须是非负整数'])
            style['margin_v'] = p['margin_v']
        if 'color_rgb' in p:
            if not (isinstance(p['color_rgb'], str) and re.fullmatch('[0-9A-Fa-f]{6}', p['color_rgb'])):
                raise Rejection('INTENT_INVALID', ['params.color_rgb 必须是 6 位十六进制，如 FFFFFF'])
            style['color_rgb'] = p['color_rgb'].upper()
    elif op == 'undo_edit':
        reverted = _undo(doc, history[0], history[1], p['sequence'])
        extra['undo_paths'] = reverted
        footprint = sorted({r['path'][1] for r in reverted if r['path'][0] == 'clips'}, key=order.index)
        keep_length = not any(r['path'][0] == 'clips' and r['path'][2] in ('start', 'end', 'speed') for r in reverted)
        first = order.index(footprint[0]) if footprint else None
    elif op == 'set_clip':
        i = _index(doc, p['clip_id'])
        if 'gain_db' in p:
            clips[i]['gain_db'] = _number(p['gain_db'], 'gain_db', -120, 24)
        if 'mute' in p:
            if type(p['mute']) is not bool:
                raise Rejection('INTENT_INVALID', ['params.mute 必须是布尔值'])
            if p['mute']:
                clips[i]['mute'] = True
            else:
                clips[i].pop('mute', None)
        footprint, first = [p['clip_id']], i
    elif op == 'trim_clip':
        i = _index(doc, p['clip_id'])
        clip = clips[i]
        speed = _f(clip.get('speed', 1))
        s0, e0 = _f(clip['start']), _f(clip['end'])
        s1 = _f(_number(p['start'], 'start', 0)) if 'start' in p else s0
        e1 = _f(_number(p['end'], 'end', 0)) if 'end' in p else e0
        if not s1 < e1:
            raise Rejection('TRIM_RANGE_INVALID', ['clips.' + clip['id']], ['入点必须早于出点'])
        old_spans, _ = timeline_spans(doc, rendered=True)
        clip['start'], clip['end'] = _out(s1), _out(e1)
        new_spans, _ = timeline_spans(doc, rendered=True)
        # Keep captions, anchored sound and visual layers on the picture they were placed on, wherever they are
        # anchored: an end that runs into this clip from an earlier one, or sound anchored elsewhere that starts on
        # this clip, moves with the picture too; sound that starts on another clip's picture stays there.
        kept_a, kept_b = max(s0, s1), min(e0, e1)
        moved = _piecewise(
            [
                (a, b, new_spans[cid][0], b - a)
                if cid != clip['id']
                else (
                    a + (kept_a - s0) / speed,
                    a + (kept_b - s0) / speed,
                    new_spans[cid][0] + (kept_a - s1) / speed,
                    (kept_b - kept_a) / speed,
                )
                for cid, (a, b) in old_spans.items()
            ]
        )
        lost = _move_overlays(doc, old_spans, new_spans, moved)
        if lost:
            raise Rejection(
                'TRIM_UNCOVERS_ANCHORED',
                lost,
                ['少裁一些，保留这些字幕、声音或图层所在的画面', '先把它们改短或改挂到别的片段'],
            )
        footprint, first = [clip['id']], i
    elif op == 'replace_same_length':
        i = _index(doc, p['target_clip_id'])
        clip = clips[i]
        start, end = _range(p['source'])
        if (end - start) != _f(clip['end']) - _f(clip['start']):
            raise Rejection(
                'LENGTH_CHANGED',
                ['clips.' + clip['id']],
                [
                    f'把源区间改为 {_out(_f(clip["end"]) - _f(clip["start"]))} 秒长',
                    '要改变长度请用 trim_clip、insert 或 remove',
                ],
            )
        clip['source_id'] = _source(doc, p['source'], store)
        clip['start'], clip['end'] = _out(start), _out(end)
        _audio_policy(clip, p['audio_policy'])
        footprint, first = [clip['id']], i
    elif op == 'insert':
        after = p['after_clip_id']
        i = -1 if after is None else _index(doc, after)
        start, end = _range(p['source'])
        new_id, n = 'i' + digest[:10], 2
        while new_id in order:
            new_id, n = f'i{digest[:10]}-{n}', n + 1
        clip = {
            'id': new_id,
            'source_id': _source(doc, p['source'], store),
            'start': _out(start),
            'end': _out(end),
            'gain_db': 0,
        }
        _audio_policy(clip, p['audio_policy'])
        old_spans, _ = timeline_spans(doc, rendered=True)
        clips.insert(i + 1, clip)
        _refuse_split(
            doc, old_spans, 'INSERT_SPLITS_ANCHORED', ['插在别处，或先把这些字幕、声音或图层改短、改挂到插入点一侧']
        )
        footprint, first = [new_id], i + 1
        extra['inserted_clip_id'] = new_id
    elif op == 'remove':
        ids = _ids(p['clip_ids'], 'clip_ids', 1)
        if p['ripple'] is not True:
            raise Rejection(
                'OP_PARAM_UNSUPPORTED',
                ['params.ripple=false'],
                ['ripple: true（后面的片段前移）', '留空需要黑场片段，写入通道尚未支持'],
            )
        indices = [_index(doc, cid) for cid in ids]
        if len(ids) == len(clips):
            raise Rejection('WOULD_EMPTY_TIMELINE', ['clips'], ['至少保留一个片段'])
        hanging = _anchored(doc, set(ids))
        if hanging:
            raise Rejection(
                'ANCHORED_TO_REMOVED', hanging, ['先删除或改挂这些字幕、声音与图层', '只删除没有挂载内容的片段']
            )
        # A whole clip removed is a cut with nothing kept: captions and layers on other clips that ran on into it
        # end where it began, on the same picture as before, instead of running on over the clip that moves up.
        checks = []
        _cut_clips(doc, {i: (clips[i], []) for i in indices}, [c['id'] for c in clips], set(), checks)
        if checks:
            extra['checks'] = checks
        footprint, first = list(ids), min(indices)
    elif op == 'reorder':
        ids = _ids(p['clip_ids'], 'clip_ids', 2)
        positions = sorted(_index(doc, cid) for cid in ids)
        by_id = {c['id']: c for c in clips}
        new = list(clips)
        for pos, cid in zip(positions, ids, strict=True):
            new[pos] = by_id[cid]
        old_spans, _ = timeline_spans(doc, rendered=True)
        doc['plan']['clips'] = new
        _refuse_split(
            doc,
            old_spans,
            'REORDER_SPLITS_ANCHORED',
            ['先把这些字幕、声音或图层改短或改挂，让它们只落在自己挂的片段里'],
        )
        footprint, first, last = list(ids), positions[0], positions[-1]
    elif op == 'mix_audio':
        track = doc['audio_tracks'].get(p['track_id'])
        if track is None:
            raise Rejection(
                'AUDIO_TRACK_UNKNOWN', ['audio_tracks.' + str(p['track_id'])], ['重读作品，使用现有的音轨编号']
            )
        if 'gain_db' in p:
            track['gain_db'] = _number(p['gain_db'], 'gain_db', -120, 24)
        if 'envelope' in p:
            if not isinstance(p['envelope'], dict):
                raise Rejection('INTENT_INVALID', ['params.envelope 必须是对象'])
            track['envelope'] = copy.deepcopy(p['envelope'])
    elif op == 'edit_caption':
        cue = doc['captions'].get(p['caption_id'])
        if cue is None:
            raise Rejection('CAPTION_UNKNOWN', ['captions.' + str(p['caption_id'])], ['重读作品，使用现有的字幕编号'])
        if 'text' in p:
            cue['text'] = _text(p['text'], 'text')
            override = cue.get('style_override') or {}
            if 'line_breaks' in override and cue['text'] != head_doc['captions'][p['caption_id']]['text']:
                # explicit breaks are offsets into the old text (bound by its digest): they no longer apply, so the
                # cue goes back to automatic wrapping; the rest of its per-cue style stays
                del override['line_breaks']
                if override:
                    cue['style_override'] = override
                else:
                    cue.pop('style_override')
                extra['line_breaks_dropped'] = [p['caption_id']]
        for key in ('start', 'end'):
            if key in p:
                cue[key] = _number(p[key], key, 0)
        if not _f(cue['start']) < _f(cue['end']):
            raise Rejection('CAPTION_RANGE_INVALID', ['captions.' + p['caption_id']], ['字幕开始必须早于结束'])
    if runtime.fingerprint(doc) == runtime.fingerprint(head_doc):
        raise Rejection('NO_CHANGE', ['op=' + op], ['意图与当前版本相同，无需写入'])
    if keep_length:
        frozen_positions = [
            cid for k, cid in enumerate(order) if cid not in footprint and (last is None or k < first or k > last)
        ]
    else:
        frozen_positions = order[:first]
    return doc, footprint, {'freeze_positions': frozen_positions, 'freeze_duration': keep_length}, extra


def postconditions(intent, doc, proposal):
    """What must be true of a stored revision for this intent to count as applied."""
    op, p = intent['op'], intent['params']
    clips = {c['id']: c for c in doc['plan']['clips']}
    order = [c['id'] for c in doc['plan']['clips']]
    same = lambda a, b: _f(a) == _f(b)  # noqa: E731
    out = []
    if op == 'set_clip':
        clip = clips.get(p['clip_id'])
        out.append(('clip ' + p['clip_id'] + ' present', clip is not None))
        if clip is not None and 'gain_db' in p:
            out.append(('gain_db', same(clip['gain_db'], p['gain_db'])))
        if clip is not None and 'mute' in p:
            out.append(('mute', bool(clip.get('mute', False)) == p['mute']))
    elif op == 'trim_clip':
        clip = clips.get(p['clip_id'])
        out.append(('clip ' + p['clip_id'] + ' present', clip is not None))
        for key in ('start', 'end'):
            if clip is not None and key in p:
                out.append((key, same(clip[key], p[key])))
    elif op in ('replace_same_length', 'insert'):
        cid = p['target_clip_id'] if op == 'replace_same_length' else proposal['inserted_clip_id']
        clip = clips.get(cid)
        out.append(('clip ' + cid + ' present', clip is not None))
        if clip is not None:
            src = doc['plan']['sources'].get(clip['source_id'], {})
            want = p['source']
            out.append(
                (
                    'source',
                    clip['source_id'] == want['source_id']
                    if 'source_id' in want
                    else src.get('sha256') == want['file']['sha256'],
                )
            )
            out.append(('range', same(clip['start'], want['start']) and same(clip['end'], want['end'])))
            out.append(('audio_policy', bool(clip.get('mute', False)) == (p['audio_policy'] == 'mute')))
        if op == 'insert' and clip is not None:
            position = order.index(cid)
            out.append(
                (
                    'position',
                    (position == 0)
                    if p['after_clip_id'] is None
                    else position > 0 and order[position - 1] == p['after_clip_id'],
                )
            )
    elif op == 'remove':
        out.append(('removed', not any(cid in clips for cid in p['clip_ids'])))
    elif op == 'reorder':
        out.append(('order', [cid for cid in order if cid in p['clip_ids']] == p['clip_ids']))
    elif op == 'mix_audio':
        track = doc['audio_tracks'].get(p['track_id'])
        out.append(('track ' + p['track_id'] + ' present', track is not None))
        if track is not None and 'gain_db' in p:
            out.append(('gain_db', same(track['gain_db'], p['gain_db'])))
        if track is not None and 'envelope' in p:
            out.append(('envelope', track.get('envelope') == p['envelope']))
    elif op in ('trim_words', 'restore_words'):
        edit = proposal['word_edit']
        sources = doc['plan']['sources']
        spans = [
            (_f(c['start']), _f(c['end']))
            for c in doc['plan']['clips']
            if sources[c['source_id']]['sha256'] == edit['source_sha256']
        ]
        words = {w['id']: w for w in proposal['word_times']}
        inside = lambda w: any(a <= _f(w['start']) and _f(w['end']) <= b for a, b in spans)  # noqa: E731
        touches = lambda w: any(a < _f(w['end']) and _f(w['start']) < b for a, b in spans)  # noqa: E731
        for wid in edit.get('removed', []):
            out.append(('removed ' + wid, not touches(words[wid])))
        for wid in edit.get('restored', []) + edit['kept']:
            out.append(('in timeline ' + wid, inside(words[wid])))
    elif op in STYLE_OPS:
        layers = doc.get('visual_layers', {})
        for lid, sha in sorted(proposal['style_layers'].items()):
            out.append((lid + ' source', layers.get(lid, {}).get('source', {}).get('sha256') == sha))
        note = doc['notes'].get('style_plan') or {}
        out.append(('notes.style_plan', note.get('plan_sha256') == proposal['style_plan_sha256']))
        # A recompiled plan reuses instance ids: a layer both removed and re-added is a replacement, checked above.
        for lid in proposal.get('style_removed', []):
            if lid not in proposal['style_layers']:
                out.append((lid + ' removed', lid not in layers))
        if op == 'apply_style_plan':
            out.append(
                (
                    'style layers',
                    sorted(lid for lid in layers if lid.startswith('style.')) == sorted(proposal['style_layers']),
                )
            )
        elif op == 'set_component_props':
            instance = note.get('instances', {}).get(p['instance_id'], {})
            out.append(('props of ' + p['instance_id'], instance.get('props') == proposal['component_props']))
        elif op == 'add_component':
            out.append(('instance ' + proposal['instance_id'], proposal['instance_id'] in note.get('instances', {})))
        else:
            out.append(('instance ' + p['instance_id'] + ' gone', p['instance_id'] not in note.get('instances', {})))
    elif op == 'remove_ranges':
        for r in proposal['ranges_removed']:
            a, b = _f(r['start']), _f(r['end'])
            out.append(
                (
                    f"{r['source_id']} {r['start']}–{r['end']} removed",
                    not any(
                        c['source_id'] == r['source_id'] and _f(c['start']) < b and a < _f(c['end'])
                        for c in doc['plan']['clips']
                    ),
                )
            )
    elif op == 'restore_version':
        out.append(
            (
                'document equals revision %d' % p['sequence'],
                runtime.fingerprint(doc) == proposal['restored_document_sha256'],
            )
        )
    elif op == 'set_caption_style':
        style = doc['caption_style'] or {}
        for key in ('font_size', 'margin_v'):
            if key in p:
                out.append((key, style.get(key) == p[key]))
        if 'color_rgb' in p:
            out.append(('color_rgb', str(style.get('color_rgb', '')).upper() == p['color_rgb'].upper()))
    elif op == 'undo_edit':
        for row in proposal['undo_paths']:
            kind, oid, field = row['path']
            obj = (
                clips.get(oid)
                if kind == 'clips'
                else doc['caption_style']
                if kind == 'caption_style'
                else doc['notes']
                if kind == 'notes'
                else doc[kind].get(oid)
            )
            current = _MISSING if obj is None else obj.get(field, _MISSING)
            name = '.'.join(x for x in (kind, oid, field) if x is not None)
            out.append((name, current is _MISSING if row.get('absent') else current == row['value']))
    elif op == 'edit_caption':
        cue = doc['captions'].get(p['caption_id'])
        out.append(('caption ' + p['caption_id'] + ' present', cue is not None))
        for key in ('text', 'start', 'end'):
            if cue is not None and key in p:
                out.append((key, cue[key] == p[key] if key == 'text' else same(cue[key], p[key])))
    return out


def _all_ids(head, cand):
    def keys(field):
        return sorted(set(head.get(field, {})) | set(cand.get(field, {})))

    grades = sorted(set((head.get('color') or {}).get('grades', {})) | set((cand.get('color') or {}).get('grades', {})))
    return {
        'clip_ids': sorted({c['id'] for c in head['plan']['clips'] + cand['plan']['clips']}),
        'source_ids': sorted(set(head['plan']['sources']) | set(cand['plan']['sources'])),
        'caption_ids': keys('captions'),
        'audio_ids': keys('audio_tracks'),
        'style_keys': keys('style_bindings'),
        'note_keys': keys('notes'),
        'output_fields': ['fps', 'width', 'height', 'fit', 'allow_source_reuse'],
        'caption_style': True,
        'freeze_positions': [],
        'freeze_duration': False,
        'visual_ids': keys('visual_layers'),
        'grade_ids': grades,
        'color_inputs': True,
        'color_checks': True,
        'color_texture': True,
    }


def _contract(code_from, exc, relaxable):
    code = str(exc).split(':')[0].strip() or code_from
    return Rejection(code, [str(exc)], relaxable)


def _diff_view(diff):
    old, new = set(diff['old_order']), set(diff['new_order'])
    added, removed = sorted(new - old), sorted(old - new)
    return {
        'clips': {
            'changed': sorted(set(diff['changed_clip_ids']) - set(added) - set(removed)),
            'shifted': sorted(diff['shifted_clip_ids']),
            'added': added,
            'removed': removed,
        },
        'captions': sorted(diff['captions']),
        'audio_tracks': sorted(diff['audio_tracks']),
        'components': sorted(lid for lid in diff['visual_layers'] if lid.startswith('style.')),
    }


def style_ops_available(root=None):
    """Style ops need runtime/style_apply.py with its modules and the component templates in styles/facets. A source
    checkout has them; the Codex plugin does not (it carries no HTML resources), so there they are refused, not crashed."""
    here = Path(__file__).resolve().parent
    return (here / 'style_apply.py').is_file() and (Path(root or here.parent) / 'styles' / 'facets').is_dir()


def _style_materials(store, intent, doc, tools):
    """Rendered layers and notes.style_plan for a style op (runtime/style_apply.py). Raises Rejection."""
    if not style_ops_available():
        raise Rejection(
            'STYLE_OPS_NOT_INSTALLED',
            ['runtime/style_apply.py', 'styles/facets'],
            ['风格组件操作需要完整的源码检出；这个安装（如 Codex 插件包）不含组件模板'],
        )
    import style_apply

    try:
        norm = runtime.normalize_plan(doc['plan'], tools)
        cache = channel_dir(store) / 'style-layers'
        p = intent['params']
        if intent['op'] == 'apply_style_plan':
            plan, plan_sha = style_apply.load_plan(p['style_plan'], store)
            return style_apply.apply_plan(plan, plan_sha, doc, norm, tools, cache)
        if intent['op'] == 'add_component':
            return style_apply.add_instance(p, doc, norm, tools, cache)
        if intent['op'] == 'remove_component':
            return style_apply.remove_instance(p['instance_id'], doc)
        return style_apply.change_instance(p['instance_id'], p['props'], doc, norm, tools, cache)
    except style_apply.StyleApplyError as exc:
        raise Rejection(exc.code, exc.conflicts, exc.remedies) from exc


def _build(store, intent, digest, head, tools, folder):
    """Compile, check and write the candidate. Raises Rejection."""
    check_intent(intent)
    if intent['work_id'] != head['work_id']:
        raise Rejection('WORK_ID_MISMATCH', ['work_id=' + intent['work_id']], ['核对作品编号：' + head['work_id']])
    if intent['base_version'] != head['version']:
        raise Rejection(
            'WORK_VERSION_CONFLICT', ['head=' + head['version']], ['重读作品，基于新版本用新的 edit_id 重提']
        )
    history = None
    if intent['op'] == 'undo_edit':
        sequence = intent['params']['sequence']
        if type(sequence) is not int or not 1 <= sequence <= head['sequence']:
            raise Rejection('UNDO_TARGET_UNKNOWN', [f'sequence={sequence}'], ['用 work_history 查看可撤销的版本'])
        action = _revision_action(store, sequence)
        if action != 'commit':
            raise Rejection(
                'UNDO_TARGET_NOT_AN_EDIT',
                [f'sequence={sequence} action={action}'],
                ['只能撤销普通提交；恢复、保护登记与样式卡重定位不在此列'],
            )
        history = (_read(store, sequence - 1)['document'], _read(store, sequence)['document'])
    elif intent['op'] == 'restore_version':
        sequence = intent['params']['sequence']
        if type(sequence) is not int or not 1 <= sequence < head['sequence']:
            raise Rejection('RESTORE_TARGET_UNKNOWN', [f'sequence={sequence}'], ['用 work_history 查看可恢复的版本'])
        history = (None, _read(store, sequence)['document'])
    transcript = None
    if intent['op'] in ('trim_words', 'restore_words') or (
        intent['op'] == 'remove_ranges' and 'transcript' in intent['params']
    ):
        transcript = _load_transcript(store, intent['params']['transcript'], tools)
    materials = _style_materials(store, intent, head['document'], tools) if intent['op'] in STYLE_OPS else None
    candidate, footprint, freeze, extra = compile_intent(
        intent, head['document'], store, digest, history, transcript, materials
    )
    word_checks = extra.pop('checks', [])
    checks, conflicts, unknown = frozen_conflicts(head['document'], candidate, intent['frozen'])
    if unknown:
        raise Rejection('FROZEN_REF_UNKNOWN', unknown, ['核对任务单的冻结对象，引用必须指向作品中现有的对象'], checks)
    if conflicts:
        targets = sorted({'.'.join(c.split(':')[0].split('.')[:2]) for c in conflicts})
        raise Rejection(
            'FROZEN_TARGET_CHANGED',
            conflicts,
            ['移除对 ' + '、'.join(targets) + ' 的改动', '请用户解除对应的冻结'],
            checks,
        )
    try:
        dry = work_ops.revision_diff(head['document'], candidate, _all_ids(head['document'], candidate), tools)
    except runtime.ContractError as exc:
        if intent['op'] == 'edit_caption' and str(exc).startswith(('SOURCE_RANGE_INVALID', 'OVERLAPPING_CAPTIONS')):
            # The shared span check names source ranges; for a caption edit it means the cue's time.
            raise Rejection(
                'CAPTION_RANGE_INVALID',
                ['captions.' + intent['params']['caption_id'], str(exc)],
                ['字幕时间必须落在作品时长内且不与其他字幕重叠'],
            ) from exc
        raise _contract('CANDIDATE_INVALID', exc, ['按报错修正意图后用新的 edit_id 重提']) from exc
    caption_ids = sorted(set(dry['captions']) | set(dry['caption_revalidation_declared']))
    audio_ids = sorted(set(dry['audio_tracks']) | set(dry['audio_revalidation_declared']))
    visual_ids = sorted(set(dry['visual_layers']) | set(dry['visual_revalidation_declared']))
    grade_ids = sorted(set(dry['color_grades']) | set(dry['color_revalidation_declared']))
    wide = intent['op'] == 'restore_version'  # a whole earlier document: open exactly what differs
    # An undo opens the notes it put back (the three-way check in _undo has already run).
    undone_notes = sorted({row['path'][2] for row in extra.get('undo_paths', []) if row['path'][0] == 'notes'})
    scope = {
        'clip_ids': sorted(footprint),
        'source_ids': sorted(dry['sources']),
        'caption_ids': caption_ids,
        'audio_ids': audio_ids,
        'style_keys': sorted(dry['style_bindings']) if wide else [],
        'note_keys': sorted(dry['notes']) if wide else (['style_plan'] if intent['op'] in STYLE_OPS else undone_notes),
        'output_fields': sorted(dry['output_fields']) if wide else [],
        'caption_style': dry['caption_style_changed'],
        **freeze,
        **({'visual_ids': visual_ids} if visual_ids else {}),
        **({'grade_ids': grade_ids} if grade_ids else {}),
        **(
            {
                k: True
                for k, flag in (
                    ('color_inputs', 'color_inputs_changed'),
                    ('color_checks', 'color_checks_changed'),
                    ('color_texture', 'color_texture_changed'),
                )
                if wide and dry.get(flag)
            }
        ),
    }
    if dry.get('color_checks_changed') and any(c['name'] == 'color-targets' for c in word_checks):
        scope['color_checks'] = True  # protections followed the clips they name through a cut (_retarget_color)
    folder.mkdir(parents=True, exist_ok=True)
    revise = folder / ('revise-' + secrets.token_hex(4))
    revise.mkdir()
    try:
        diff = work_ops.timeline_revise(
            {
                'operation': 'timeline-revise',
                'base_version': head['version'],
                'document': head['document'],
                'expected_document_sha256': head['document_sha256'],
                'candidate': candidate,
                'scope': scope,
            },
            revise,
            tools,
        )
    except runtime.ContractError as exc:
        raise _contract('SCOPE_REJECTED', exc, ['意图的连带影响超出了最小范围，拆成更小的修改']) from exc
    checks = [{'name': 'intent', 'status': 'pass'}, {'name': 'base_version', 'status': 'pass'}] + checks
    checks.append(
        {
            'name': 'scope',
            'status': 'pass',
            'detail': json.dumps(
                {k: v for k, v in scope.items() if v not in ([], False)}, ensure_ascii=False, sort_keys=True
            ),
        }
    )
    if freeze['freeze_duration']:
        checks.append({'name': 'duration', 'status': 'pass', 'detail': f'{dry["old_frames"]} 帧不变'})
    checks += word_checks
    for kind, ids, changed in (
        ('captions', dry['caption_revalidation_declared'], dry['captions']),
        ('audio_tracks', dry['audio_revalidation_declared'], dry['audio_tracks']),
        ('visual_layers', dry['visual_revalidation_declared'], dry['visual_layers']),
    ):
        for rid in sorted(set(ids) - set(changed)):
            checks.append(
                {
                    'name': f'revalidate:{kind}.{rid}',
                    'status': 'not-run',
                    'detail': '内容未改，覆盖的画面变了；需看预览复核',
                }
            )
    path = revise / 'candidate.json'
    proposal = {
        'schema': 'edit-proposal/1',
        'outcome': 'proposed',
        'edit_id': intent['edit_id'],
        'work_id': intent['work_id'],
        'intent_digest': digest,
        'base_version': head['version'],
        'base_sequence': head['sequence'],
        'candidate': {'path': str(path), 'sha256': runtime.sha256(path)},
        'document_sha256': diff['document_sha256'],
        'scope': scope,
        'predicted_diff': _diff_view(diff),
        'frames': {'before': diff['old_frames'], 'after': diff['new_frames']},
        'checks': checks,
        'invalidated': diff['invalidated'],
    }
    proposal.update(extra)
    runtime.write_json(folder / 'proposal.json', proposal)
    return proposal


# ---------------------------------------------------------------- receipts


def _receipt(intent, digest, outcome, new_version, diff, readback, checks, started, rejection=None):
    receipt = {
        'schema': 'write-receipt/1',
        'edit_id': intent['edit_id'],
        'work_id': intent['work_id'],
        'base_version': intent['base_version'],
        'new_version': new_version,
        'intent_digest': digest,
        'outcome': outcome,
        'actual_diff': diff,
        'readback': readback,
        'checks': checks,
        'cost': {'duration_s': round(time.monotonic() - started, 3), 'tokens': 'NOT_RECORDED'},
    }
    if rejection is not None:
        receipt['rejection'] = rejection
    return receipt


def _rejected(store, intent, digest, rejection, head_version, started, candidate=None):
    """A rejected receipt. Readback confirms nothing was written: the head is unchanged, or,
    for a refused commit, no revision carries this edit's candidate."""
    try:
        if candidate is not None:
            readback = (
                {'status': 'verified', 'method': 'work-version 读回：没有任何版本来自本次候选，本次未写入'}
                if _landed(store, candidate) is None
                else {
                    'status': 'contradiction',
                    'method': 'work-version 读回',
                    'detail': '提交被拒，但作品中有版本来自本次候选',
                }
            )
        else:
            now = _read(store)
            readback = (
                {
                    'status': 'verified',
                    'method': 'work-version 读回：拒绝后作品头仍为 ' + head_version[:12] + '，本次未写入',
                }
                if now['version'] == head_version
                else {
                    'status': 'unverified',
                    'method': 'work-version 读回',
                    'detail': '作品头在处理期间变为 ' + now['version'][:12] + '，不是本次写入',
                }
            )
    except ChannelError as exc:
        readback = {'status': 'unverified', 'method': 'work-version 读回', 'detail': '读回失败：' + str(exc)}
    return _receipt(
        intent,
        digest,
        'rejected',
        None,
        copy.deepcopy(EMPTY_DIFF),
        readback,
        rejection.checks,
        started,
        {'code': rejection.code, 'conflicts': rejection.conflicts, 'relaxable': rejection.relaxable},
    )


def _readback(store, intent, proposal, sequence, version, reader):
    method = f'读回第 {sequence} 版：版本号、文档哈希与意图后置条件'
    try:
        state = reader(store, sequence)
        problems = []
        if state['version'] != version:
            problems.append('版本号不是本次提交的版本')
        if runtime.fingerprint(state['document']) != proposal['document_sha256']:
            problems.append('文档与提交的候选不一致')
        failed = [name for name, ok in postconditions(intent, state['document'], proposal) if not ok]
        problems += ['后置条件不成立：' + name for name in failed]
    except Exception as exc:  # any failure to read leaves the write unconfirmed, never confirmed
        return {'status': 'unverified', 'method': method, 'detail': '读回失败：' + repr(exc)[:300]}
    if problems:
        return {'status': 'contradiction', 'method': method, 'detail': '；'.join(problems)}
    return {'status': 'verified', 'method': method}


def _replay(row):
    receipt = json.loads(row['receipt'])
    if receipt['outcome'] == 'committed':
        receipt['outcome'] = 'replayed'
    return receipt


def _key(edit_id):
    return runtime.fingerprint(edit_id)[:20]


def _existing(store, row, intent, digest, started):
    if row['intent_digest'] != digest:
        head = _read(store)
        return {
            'outcome': 'rejected',
            'receipt': _rejected(
                store,
                intent,
                digest,
                Rejection(
                    'EDIT_ID_INTENT_MISMATCH',
                    ['edit_id=' + intent['edit_id']],
                    ['同一 edit_id 只能对应同一意图；换一个新的 edit_id'],
                ),
                head['version'],
                started,
            ),
        }
    if row['state'] == 'committed':
        return {'outcome': 'replayed', 'receipt': _replay(row)}
    if row['state'] == 'rejected':
        return {'outcome': 'rejected', 'receipt': json.loads(row['receipt'])}
    return json.loads(row['proposal'])


# ---------------------------------------------------------------- public operations


def stored_intent(store, edit_id):
    """The edit-intent/1 recorded for an edit_id, or None."""
    path = channel_dir(store) / 'ledger.sqlite3'
    if not path.is_file():
        return None
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    try:
        row = db.execute('SELECT intent FROM edits WHERE edit_id=?', (edit_id,)).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        db.close()
    return json.loads(row[0]) if row else None


def open_proposal(store, edit_id):
    """The edit-proposal/1 of an edit that is proposed and not yet committed, or None."""
    path = channel_dir(store) / 'ledger.sqlite3'
    if not path.is_file():
        return None
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    try:
        row = db.execute('SELECT state, proposal FROM edits WHERE edit_id=?', (edit_id,)).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        db.close()
    return json.loads(row[1]) if row and row[0] == 'proposed' else None


@clock_observation_scope()  # the head and the candidate are validated several times over the same windows
def propose(store, intent, lease_id, tools, now=None):
    """Compile an intent under the lease. Returns an edit-proposal/1 (outcome "proposed") or
    {"outcome": "rejected" | "replayed", "receipt": write-receipt/1}."""
    started = time.monotonic()
    store = _store(store)
    digest = _usable(intent)
    with _txn(store) as db:
        _require_lease(db, lease_id, _now(now))
        row = db.execute('SELECT * FROM edits WHERE edit_id=?', (intent['edit_id'],)).fetchone()
    if row is not None:
        return _existing(store, row, intent, digest, started)
    head = _read(store)
    folder = channel_dir(store) / 'edits' / _key(intent['edit_id'])
    try:
        result, state = _build(store, intent, digest, head, tools, folder), 'proposed'
    except Rejection as rejection:
        result, state = (
            {'outcome': 'rejected', 'receipt': _rejected(store, intent, digest, rejection, head['version'], started)},
            'rejected',
        )
    with _txn(store) as db:
        _require_lease(db, lease_id, _now(now))
        row = db.execute('SELECT * FROM edits WHERE edit_id=?', (intent['edit_id'],)).fetchone()
        if row is not None:
            return _existing(store, row, intent, digest, started)
        db.execute(
            'INSERT INTO edits VALUES(?,?,?,?,?,?,?)',
            (
                intent['edit_id'],
                digest,
                work_ops.canonical(intent),
                state,
                work_ops.canonical(result) if state == 'proposed' else None,
                work_ops.canonical(result['receipt']) if state == 'rejected' else None,
                time.time(),
            ),
        )
    return result


@clock_observation_scope()
def commit(store, edit_id, lease_id, tools, author='agent', reader=None, now=None):
    """Commit a proposed edit under the lease and read it back. Returns write-receipt/1."""
    started = time.monotonic()
    store = _store(store)
    if author not in ('agent', 'human'):
        raise ChannelError('AUTHOR_REQUIRED')
    with _txn(store) as db:
        _require_lease(db, lease_id, _now(now))
        row = db.execute('SELECT * FROM edits WHERE edit_id=?', (edit_id,)).fetchone()
        if row is None:
            raise ChannelError('EDIT_NOT_PROPOSED: ' + str(edit_id))
        if row['state'] == 'committed':
            return _replay(row)
        if row['state'] == 'rejected':
            return json.loads(row['receipt'])
        resumed = row['state'] == 'committing'
        db.execute("UPDATE edits SET state='committing', updated_at=? WHERE edit_id=?", (time.time(), edit_id))
    intent, proposal, digest = json.loads(row['intent']), json.loads(row['proposal']), row['intent_digest']
    landed = _landed(store, proposal['candidate']) if resumed else None
    if landed is None:
        folder = channel_dir(store) / 'edits' / _key(edit_id) / ('commit-' + secrets.token_hex(4))
        folder.mkdir(parents=True)
        message = (intent.get('note') or intent['op']).strip() + f'（edit {edit_id}）'
        try:
            state = work_ops.work_version(
                {
                    'operation': 'work-version',
                    'action': 'commit',
                    'store': str(store),
                    'expected_version': intent['base_version'],
                    'candidate': proposal['candidate'],
                    'message': message,
                    'author': author,
                    'write_lease': lease_id,
                },
                folder,
                tools,
            )
            landed = state['sequence'], state['version']
        except runtime.ContractError as exc:
            code = str(exc).split(':')[0]
            if code in (
                'WORK_BUSY',
                'WORK_LEASE_HELD',
                'WORK_LEASE_NOT_ACTIVE',
                'WORK_LEASE_UNREADABLE',
            ) or code.startswith('WORK_STORE'):
                with _txn(store) as db:  # a concurrent call may have finished it meanwhile: leave that as it is
                    db.execute(
                        "UPDATE edits SET state='proposed', updated_at=? WHERE edit_id=? AND state='committing'",
                        (time.time(), edit_id),
                    )
                raise ChannelError(str(exc)) from exc
            # An overlapping call for the same edit (a client retry) may have landed this very candidate: then the
            # version moved under us because of the edit itself, and it is committed, not rejected.
            landed = _landed(store, proposal['candidate'])
            if landed is None:
                relax = (
                    ['重读作品，基于新版本用新的 edit_id 重提']
                    if code in ('WORK_VERSION_CONFLICT', 'CANDIDATE_BASE_CONFLICT')
                    else ['按报错修正意图后用新的 edit_id 重提']
                )
                receipt = _rejected(
                    store,
                    intent,
                    digest,
                    Rejection(code, [str(exc)], relax, proposal['checks']),
                    proposal['base_version'],
                    started,
                    candidate=proposal['candidate'],
                )
                with _txn(store) as db:
                    settled = _settled(db, edit_id)
                    if settled is None:
                        db.execute(
                            "UPDATE edits SET state='rejected', receipt=?, updated_at=? WHERE edit_id=?",
                            (work_ops.canonical(receipt), time.time(), edit_id),
                        )
                return receipt if settled is None else settled
    sequence, version = landed
    readback = _readback(store, intent, proposal, sequence, version, reader or read_revision)
    checks = proposal['checks'] + [
        {
            'name': 'readback',
            'status': 'pass' if readback['status'] == 'verified' else 'fail',
            **({'detail': readback['detail']} if 'detail' in readback else {}),
        }
    ]
    receipt = _receipt(intent, digest, 'committed', version, proposal['predicted_diff'], readback, checks, started)
    with _txn(store) as db:
        row = db.execute('SELECT * FROM edits WHERE edit_id=?', (edit_id,)).fetchone()
        if row['state'] == 'committed':  # an overlapping call recorded it first: one receipt per edit
            return _replay(row)
        db.execute(
            "UPDATE edits SET state='committed', receipt=?, updated_at=? WHERE edit_id=?",
            (work_ops.canonical(receipt), time.time(), edit_id),
        )
    runtime.write_json(channel_dir(store) / 'edits' / _key(edit_id) / 'receipt.json', receipt)
    return receipt


def _settled(db, edit_id):
    """The final receipt an overlapping call already recorded for this edit, or None while it is still open."""
    row = db.execute('SELECT * FROM edits WHERE edit_id=?', (edit_id,)).fetchone()
    if row['state'] == 'committed':
        return _replay(row)
    return json.loads(row['receipt']) if row['state'] == 'rejected' else None


def discard(store, edit_id, lease_id, now=None):
    """Drop a proposal that was not committed. Recorded as a rejection, so the edit_id stays spent."""
    started = time.monotonic()
    store = _store(store)
    with _txn(store) as db:
        _require_lease(db, lease_id, _now(now))
        row = db.execute('SELECT * FROM edits WHERE edit_id=?', (edit_id,)).fetchone()
        if row is None:
            raise ChannelError('EDIT_NOT_PROPOSED: ' + str(edit_id))
        if row['state'] in ('committed', 'committing'):
            raise ChannelError('EDIT_ALREADY_COMMITTED: 已提交的修改用 undo_edit 撤销')
        if row['state'] == 'rejected':
            return json.loads(row['receipt'])
        intent, proposal = json.loads(row['intent']), json.loads(row['proposal'])
        landed = _landed(store, proposal['candidate'])
        readback = (
            {'status': 'verified', 'method': 'work-version 读回：没有任何版本来自本次候选，作品未改动'}
            if landed is None
            else {
                'status': 'contradiction',
                'method': 'work-version 读回',
                'detail': '候选已丢弃，但作品中有版本来自它',
            }
        )
        receipt = _receipt(
            intent,
            row['intent_digest'],
            'rejected',
            None,
            copy.deepcopy(EMPTY_DIFF),
            readback,
            proposal['checks'],
            started,
            {'code': 'DISCARDED', 'conflicts': [], 'relaxable': ['需要时用新的 edit_id 重新提议']},
        )
        db.execute(
            "UPDATE edits SET state='rejected', receipt=?, updated_at=? WHERE edit_id=?",
            (work_ops.canonical(receipt), time.time(), edit_id),
        )
    return receipt


@clock_observation_scope()
def submit(store, intent, lease_id, tools, author='agent', reader=None, now=None):
    """propose, then commit when the proposal stands. Returns write-receipt/1."""
    result = propose(store, intent, lease_id, tools, now=now)
    if result['outcome'] != 'proposed':
        return result['receipt']
    return commit(store, intent['edit_id'], lease_id, tools, author=author, reader=reader, now=now)


def handle(request, tools=None):
    """JSON entry for hosts and the CLI (R1.3 wraps these as edit.* tools)."""
    if not isinstance(request, dict):
        raise ChannelError('REQUEST_INVALID')
    op = request.get('operation')
    tools = tools or runtime.Tools()
    if op == 'edit.lease':
        return open_lease(request.get('store', ''), request.get('holder'), request.get('ttl_s', DEFAULT_TTL_S))
    if op == 'edit.renew':
        return renew_lease(request.get('store', ''), request.get('lease_id'), request.get('ttl_s', DEFAULT_TTL_S))
    if op == 'edit.release':
        return release_lease(request.get('store', ''), request.get('lease_id'))
    if op == 'edit.propose':
        return propose(request.get('store', ''), request.get('intent'), request.get('lease_id'), tools)
    if op == 'edit.commit':
        return commit(
            request.get('store', ''),
            request.get('edit_id'),
            request.get('lease_id'),
            tools,
            author=request.get('author', 'agent'),
        )
    if op == 'edit.submit':
        return submit(
            request.get('store', ''),
            request.get('intent'),
            request.get('lease_id'),
            tools,
            author=request.get('author', 'agent'),
        )
    if op == 'edit.discard':
        return discard(request.get('store', ''), request.get('edit_id'), request.get('lease_id'))
    raise ChannelError('OPERATION_UNSUPPORTED: ' + str(op))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print('usage: write_channel.py <request.json | ->', file=sys.stderr)
        return 2
    text = sys.stdin.read() if argv[0] == '-' else Path(argv[0]).read_text(encoding='utf-8')
    try:
        result = handle(json.loads(text))
    except ChannelError as exc:
        print(json.dumps({'status': 'FAILED', 'error': str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
