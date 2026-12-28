#!/usr/bin/env python3
"""Tool groups v1 (architecture v2 §四 of chapter 03, work package R1.3).

Model-visible typed operations grouped by task: work_*, edit_*, render_*, review_*,
media_*, transcript_*, style_*. The runtime holds the mechanics (V2, chapter 03 §四.1):
absolute paths, file hashes, the version the model last read, run directories and the
write lease. The model names Works by work_id, files by workspace-relative path, and
objects by their ids in the Work document. Every write goes through the write channel
(runtime/write_channel.py) as an edit-intent/1.

Exposure tiers (07 P13), chosen once per MCP server process:
  atomic     the legacy surface: diagnose_installation, list_skills, run_operation
  composite  the listed group tools only (at most 20); unlisted operations unreachable
  drilldown  the listed group tools plus describe and invoke, which reach every operation,
             including run_operation as a direct request

  python3 runtime/tool_groups.py --surface drilldown   # tool count and definition size
"""

import copy
import json
import math
import os
import secrets
import shutil
import sqlite3
import sys
import time
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import card_index  # noqa: E402
from caption_style import presentation_text  # noqa: E402
from media_tools import clock_observation_scope, display_size  # noqa: E402
import editing_runtime as runtime  # noqa: E402
import preference_log as prefs  # noqa: E402
import review_gates  # noqa: E402
import store_core  # noqa: E402
import write_channel as channel  # noqa: E402

TIERS = ('atomic', 'composite', 'drilldown')
HIDE_ENV = 'EDITING_SKILL_HIDE_TOOLS'  # evaluation arms only (E6 B1-A): group tools that must not exist for this run


def hidden():
    """Group tools hidden for this process: not listed, not described, not callable, not even through invoke.
    Those named in EDITING_SKILL_HIDE_TOOLS, and those this installation cannot run (the Codex plugin ships no
    component templates, so the component catalogue is withheld there; style edit ops are refused by the channel)."""
    named = {name.strip() for name in os.environ.get(HIDE_ENV, '').split(',') if name.strip()}
    return named | (set() if channel.style_ops_available(HERE.parent) else {'style_components'})


def default_tier(root=HERE.parent):
    """The default exposure from contracts/tool-surface.json (atomic until the stage-1 gate, M1)."""
    try:
        tier = json.loads((Path(root) / 'contracts' / 'tool-surface.json').read_text(encoding='utf-8'))[
            'default_exposure'
        ]
    except (OSError, ValueError, KeyError):
        return 'atomic'
    return tier if tier in TIERS else 'atomic'


DEFAULT_TIER = default_tier()
MAX_LISTED = 20
STORE_SUFFIXES = ('.sqlite3', '.sqlite', '.db')
SCAN_DEPTH = 3
SCENARIO_STATUS = card_index.SCENARIO_STATUS  # chapter 03 §三; one table for the index and list_skills


class ToolError(Exception):
    """An actionable refusal: a code, what went wrong, and what to do next."""

    def __init__(self, code, message, hint=None):
        super().__init__(f'{code}: {message}')
        self.code, self.message, self.hint = code, message, hint

    def payload(self):
        return {
            'status': 'FAILED',
            'error': self.code,
            'message': self.message,
            **({'hint': self.hint} if self.hint else {}),
        }


# ---------------------------------------------------------------- session


class Session:
    """Mechanical state the model never handles: paths, hashes, versions, leases, run dirs."""

    def __init__(self, workspace=None, runs_root=None, tools=None, holder=None):
        root = workspace or os.environ.get('EDITING_SKILL_WORKSPACE') or os.getcwd()
        self.workspace = Path(root).resolve()
        runs = runs_root or os.environ.get('EDITING_SKILL_WORK_ROOT')
        self.runs_root = Path(runs).resolve() if runs else self.workspace / '.reel-scribe' / 'runs'
        self.tools = tools or runtime.Tools()
        self.holder = holder or f'tool-groups:{os.getpid()}'
        self.leases = {}  # store -> write-lease/1
        self.seen = {}  # store -> version the model last read or wrote
        self.renders = {}  # (store, version) -> rendered video path
        self.render_bindings = {}  # resolved video or exported copy -> its render-binding, plus 'of'
        self.calls = []  # (tool, seconds, ok) for E0/E2 call counts
        self.prefs = prefs.PreferenceLog(prefs.default_path(self.workspace))
        self.observed = {}  # store -> last sequence checked for hand edits
        self.clock_observations = {}  # decoded scans of source windows, reused by the next edit

    def observe(self, event):
        """Record a derived preference event when the user consented to its kind; never blocks an edit. It runs
        after a commit, so a corrupt, locked or unwritable preference store is reported and the edit result stands."""
        if event is None:
            return None
        try:
            consent = self.prefs.active(event['kind'])
            if consent is None:
                return None
            return self.prefs.record({**event, 'consent_ref': consent})
        except prefs.PreferenceError as exc:
            return {'recorded': False, 'event_id': event['event_id'], 'reason': exc.code}
        except (sqlite3.Error, OSError) as exc:
            return {
                'recorded': False,
                'event_id': event['event_id'],
                'reason': 'PREFERENCE_STORE_UNAVAILABLE: ' + type(exc).__name__,
            }

    # paths -------------------------------------------------------
    def path(self, raw, must_exist=True, name='path'):
        if not isinstance(raw, str) or not raw.strip():
            raise ToolError('PATH_REQUIRED', name + ' must be a workspace-relative path')
        path = Path(raw)
        path = (path if path.is_absolute() else self.workspace / path).resolve()
        if path != self.workspace and self.workspace not in path.parents:
            raise ToolError('PATH_OUTSIDE_WORKSPACE', raw, 'use a path inside ' + str(self.workspace))
        if must_exist and not path.exists():
            raise ToolError('FILE_NOT_FOUND', raw)
        return path

    def show(self, path):
        path = Path(path)
        try:
            return str(path.resolve().relative_to(self.workspace))
        except ValueError:
            return str(path)

    def ref(self, raw, name='path'):
        path = self.path(raw, name=name)
        if not path.is_file():
            raise ToolError('FILE_NOT_FOUND', raw)
        return {'path': str(path), 'sha256': runtime.sha256(path)}

    def run_dir(self, label):
        self.runs_root.mkdir(parents=True, exist_ok=True)
        return self.runs_root / f'{label}-{time.strftime("%Y%m%dT%H%M%S")}-{secrets.token_hex(3)}'

    # works -------------------------------------------------------
    def works(self):
        found, stack, examined = [], [(self.workspace, 0)], 0
        while stack and examined < 500:
            folder, depth = stack.pop()
            try:
                entries = sorted(folder.iterdir())
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith('.') or entry.name.endswith('.channel') or entry.name == 'node_modules':
                    continue
                if entry.is_dir() and depth < SCAN_DEPTH:
                    stack.append((entry, depth + 1))
                elif entry.is_file() and entry.suffix in STORE_SUFFIXES:
                    examined += 1
                    work_id = _work_id(entry)
                    if work_id:
                        found.append({'work_id': work_id, 'store': entry})
        return sorted(found, key=lambda w: str(w['store']))

    def store(self, work=None):
        found = self.works()
        if work is None:
            if len(found) == 1:
                return found[0]['store']
            if not found:
                raise ToolError(
                    'NO_WORK_FOUND',
                    'no Work store under the workspace',
                    'create one with work-version init, or set EDITING_SKILL_WORKSPACE',
                )
            raise ToolError(
                'WORK_AMBIGUOUS',
                ', '.join(f"{w['work_id']} ({self.show(w['store'])})" for w in found),
                'pass work= one of these work_ids or store paths',
            )
        matches = [w['store'] for w in found if w['work_id'] == work or self.show(w['store']) == work]
        if len(matches) != 1:
            raise ToolError('WORK_UNKNOWN', str(work), 'call work_list to see the Works in this workspace')
        return matches[0]

    def lease(self, store):
        lease = self.leases.get(store)
        if lease is not None and lease['expires_at'] - time.time() > 120:
            return lease['lease_id']
        try:
            lease = (
                channel.renew_lease(store, lease['lease_id'])
                if lease is not None
                else channel.open_lease(store, self.holder)
            )
        except channel.ChannelError as exc:
            if lease is not None and exc.code == 'LEASE_NOT_ACTIVE':
                self.leases.pop(store, None)
                return self.lease(store)
            raise ToolError(exc.code, str(exc), 'another writer holds this Work; wait for it to finish') from exc
        self.leases[store] = lease
        return lease['lease_id']

    def base_version(self, store, explicit=None):
        if explicit is not None:
            return explicit
        if store not in self.seen:
            raise ToolError(
                'READ_FIRST',
                'this session has not read the Work yet',
                'call work_read, check the clips and captions you will change, then edit',
            )
        return self.seen[store]

    def close(self):
        for store, lease in list(self.leases.items()):
            try:
                channel.release_lease(store, lease['lease_id'])
            except channel.ChannelError:
                pass
        self.leases.clear()


def _work_id(path):
    try:
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
        try:
            if store_core.version_of(db) not in channel.work_ops.READABLE:
                return None
            row = db.execute("SELECT value FROM metadata WHERE key='work_id'").fetchone()
            return row[0] if row else None
        finally:
            db.close()
    except sqlite3.Error:
        return None


def _f(value):
    return Fraction(str(value))


def _s(value):
    return round(float(value), 3)


def _run(session, request, label, cancel_event=None, progress=None):
    directory = session.run_dir(label)
    cancel = runtime.RUN_CANCELLATION.set(cancel_event)
    report = runtime.RUN_PROGRESS.set(progress)
    try:
        receipt = runtime.run(request, directory, session.tools)
    finally:
        runtime.RUN_CANCELLATION.reset(cancel)
        runtime.RUN_PROGRESS.reset(report)
    if receipt['status'] != 'SUCCEEDED':
        error = receipt.get('error', 'UNKNOWN')
        raise ToolError(error.split(':')[0], error, 'see ' + session.show(directory / 'receipt.json'))
    return receipt, directory


def _read(store, sequence=None):
    try:
        return channel.read_revision(store, sequence)
    except channel.ChannelError as exc:
        raise ToolError(exc.code, str(exc)) from exc


# ---------------------------------------------------------------- summaries


def summarize(doc, session):
    """What the model needs to plan an edit, in seconds and ids; no hashes or absolute paths. Each clip lasts a
    whole number of output frames, rounded as the renderer rounds it (editing_runtime.normalize_plan), so positions
    and the duration are what the render will have."""
    sources = doc['plan']['sources']
    fps = _f(doc['plan']['fps'])
    clips, position = [], Fraction(0)
    starts = {}
    for clip in doc['plan']['clips']:
        speed = _f(clip.get('speed', 1))
        length = Fraction(round((_f(clip['end']) - _f(clip['start'])) * fps / speed)) / fps
        starts[clip['id']] = position
        clips.append(
            {
                'id': clip['id'],
                'source': session.show(sources[clip['source_id']]['path']),
                'source_id': clip['source_id'],
                'source_in': _s(_f(clip['start'])),
                'source_out': _s(_f(clip['end'])),
                'timeline_start': _s(position),
                'timeline_end': _s(position + length),
                'gain_db': clip['gain_db'],
                **({'mute': True} if clip.get('mute') else {}),
                **({'speed': clip['speed']} if 'speed' in clip else {}),
            }
        )
        position += length
    captions = [
        {
            'id': cid,
            'clip_id': cue['clip_id'],
            'start_in_clip': cue['start'],
            'end_in_clip': cue['end'],
            'timeline_start': _s(starts.get(cue['clip_id'], 0) + _f(cue['start'])),
            'timeline_end': _s(starts.get(cue['clip_id'], 0) + _f(cue['end'])),
            'text': cue['text'],
        }
        for cid, cue in doc['captions'].items()
    ]
    captions.sort(key=lambda c: c['timeline_start'])
    tracks = [
        {
            'id': aid,
            'source': session.show(t['source']['path']),
            'source_in': t['start'],
            'source_out': t['end'],
            'anchor_clip_id': t['anchor_clip_id'],
            'offset': t['offset'],
            'gain_db': t['gain_db'],
            **({'envelope': t['envelope']} if 'envelope' in t else {}),
        }
        for aid, t in doc['audio_tracks'].items()
    ]
    style = doc['caption_style']
    return {
        'duration_s': _s(position),
        'fps': doc['plan']['fps'],
        'size': [doc['plan']['width'], doc['plan']['height']],
        'clips': clips,
        'captions': captions,
        'audio_tracks': tracks,
        'caption_style': None
        if style is None
        else {k: style[k] for k in ('font_family', 'font_size', 'margin_v', 'color_rgb')},
        'notes': doc['notes'],
        'style_bindings': sorted(doc['style_bindings']),
        'also_present': sorted(
            k
            for k in doc
            if k not in ('schema', 'plan', 'captions', 'caption_style', 'audio_tracks', 'style_bindings', 'notes')
        ),
    }


def diff_documents(before, after):
    """Field-level differences between two Work documents, by object id."""

    def fields(a, b, prefix):
        return channel._paths(a, b, prefix)

    old = {c['id']: c for c in before['plan']['clips']}
    new = {c['id']: c for c in after['plan']['clips']}
    kept_old = [c for c in old if c in new]
    kept_new = [c for c in new if c in old]
    clips = {
        'added': [c for c in new if c not in old],
        'removed': [c for c in old if c not in new],
        'reordered': kept_old != kept_new,
        'changed': {
            cid: [p.split('.', 2)[2] for p in fields(old[cid], new[cid], 'clips.' + cid)]
            for cid in kept_old
            if old[cid] != new[cid]
        },
    }
    out = {'clips': clips}
    for key in ('captions', 'audio_tracks', 'notes', 'style_bindings'):
        out[key] = fields(before[key], after[key], key)
    out['caption_style'] = fields(before['caption_style'] or {}, after['caption_style'] or {}, 'caption_style')
    out['sources'] = fields(before['plan']['sources'], after['plan']['sources'], 'sources')
    out['other'] = sorted(
        {
            p.split(':')[0].split('.')[1]
            for p in fields(
                {
                    k: v
                    for k, v in before.items()
                    if k not in ('plan', 'captions', 'audio_tracks', 'notes', 'style_bindings', 'caption_style')
                },
                {
                    k: v
                    for k, v in after.items()
                    if k not in ('plan', 'captions', 'audio_tracks', 'notes', 'style_bindings', 'caption_style')
                },
                'doc',
            )
        }
        | {
            'plan.' + k
            for k in set(before['plan']) | set(after['plan'])
            if k not in ('clips', 'sources') and before['plan'].get(k) != after['plan'].get(k)
        }
    )
    return out


def _receipt_view(receipt):
    """The receipt plus a status line the model can act on (V4: not verified means not done)."""
    outcome, readback = receipt['outcome'], receipt['readback']['status']
    if outcome == 'rejected':
        status, next_step = 'REJECTED', '按 rejection.relaxable 调整后用新的 edit_id 重提，或向用户说明冲突'
    elif readback == 'verified':
        status, next_step = (
            ('COMMITTED' if outcome == 'committed' else 'REPLAYED'),
            '可以向用户报告已完成；要听看效果用 render_preview',
        )
    else:
        status = 'COMMITTED_UNVERIFIED' if readback == 'unverified' else 'COMMITTED_CONTRADICTED'
        next_step = '不要报告完成：先 work_read 核对，再告诉用户读回结果'
    return {'status': status, 'next': next_step, 'receipt': receipt}


def _proposal_view(result, session):
    if result['outcome'] != 'proposed':
        return _receipt_view(result['receipt'])
    keep = ('edit_id', 'base_version', 'predicted_diff', 'frames', 'invalidated')
    checks = [c for c in result['checks'] if c['status'] != 'pass' or c['name'].startswith('frozen:')]
    return {
        'status': 'PROPOSED',
        'next': 'edit_commit 提交，或 edit_discard 丢弃；提交前可用 render_preview 看候选',
        **{k: result[k] for k in keep},
        'checks': checks,
    }


# ---------------------------------------------------------------- operations

OPS = {}


def op(name, group, summary, schema, *, listed, access, backends=(), example=None, required=()):
    def register(handler):
        OPS[name] = {
            'name': name,
            'group': group,
            'summary': summary,
            'listed': listed,
            'access': access,
            'backends': list(backends),
            'example': example,
            'handler': handler,
            'schema': {
                'type': 'object',
                'properties': schema,
                'required': list(required),
                'additionalProperties': False,
            },
        }
        return handler

    return register


WORK = {'type': 'string', 'description': 'work_id or store path; optional when the workspace has one Work'}
EDIT_ID = {
    'type': 'string',
    'description': 'Your id for this edit (8-128 chars). Retrying with the same id never writes twice; generated when omitted.',
}
FROZEN = {
    'type': 'array',
    'items': {'type': 'string'},
    'description': 'Objects the user said not to touch, e.g. "audio_tracks.music", "captions", "clips:c1..c4", '
    '"positions:c3..c5" (timeline times), "duration", "caption_style", "notes"',
}
NOTE = {'type': 'string', 'description': 'One line for the revision history'}
INTENT_OPS = sorted(channel.PARAMS)


@op(
    'work_list',
    'work',
    'List the Works (local SQLite stores) in the workspace.',
    {},
    listed=False,
    access='read',
    backends=['work-version'],
)
def work_list(session, args, **_):
    return {'works': [{'work_id': w['work_id'], 'store': session.show(w['store'])} for w in session.works()]}


@op(
    'work_read',
    'work',
    'Read the current version of a Work: clips, captions, audio tracks and notes with ids and '
    'timeline seconds. Read before editing; edits are based on the version you last read.',
    {'work': WORK, 'full': {'type': 'boolean', 'description': 'Also return the raw Work document'}},
    listed=True,
    access='read',
    backends=['work-version'],
)
def work_read(session, args, **_):
    store = session.store(args.get('work'))
    head = _read(store)
    session.seen[store] = head['version']
    noted = _hand_edits(session, store, head)
    return {
        'work_id': head['work_id'],
        'store': session.show(store),
        'sequence': head['sequence'],
        'version': head['version'],
        **summarize(head['document'], session),
        **({'document': head['document']} if args.get('full') else {}),
        **({'preference_events': noted} if noted else {}),
    }


def _hand_edits(session, store, head):
    """user-edit events for revisions a person made since this session last looked (no backfill)."""
    last = session.observed.get(store)
    session.observed[store] = head['sequence']
    if last is None or head['sequence'] <= last:
        return []
    try:
        if session.prefs.active('user-edit') is None:
            return []
    except (prefs.PreferenceError, sqlite3.Error, OSError) as exc:
        # As in observe(): the optional preference store never blocks the read it rides on; say so and go on.
        return [{'recorded': False, 'reason': 'PREFERENCE_STORE_UNAVAILABLE: ' + type(exc).__name__}]
    db = sqlite3.connect(store.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    try:
        rows = db.execute(
            "SELECT sequence, version FROM revisions WHERE sequence>? AND author='human' AND action='commit' "
            'ORDER BY sequence',
            (last,),
        ).fetchall()
    finally:
        db.close()
    noted = []
    for sequence, version in rows:
        before, after = _read(store, sequence - 1), _read(store, sequence)
        result = session.observe(
            prefs.from_user_edit(before['document'], after['document'], head['work_id'], version, before['version'])
        )
        if result:
            noted.append(result)
    return noted


@op(
    'work_history',
    'work',
    'List the revisions of a Work, oldest first: sequence, author, action and message.',
    {'work': WORK, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200}},
    listed=True,
    access='read',
    backends=['work-version'],
)
def work_history(session, args, **_):
    store = session.store(args.get('work'))
    try:
        db = sqlite3.connect(store.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
        try:
            head = int(dict(db.execute('SELECT key, value FROM metadata'))['head'])
            rows = db.execute(
                'SELECT sequence, version, action, author, message FROM revisions ORDER BY sequence'
            ).fetchall()
        finally:
            db.close()
    except sqlite3.Error as exc:
        raise ToolError('WORK_BUSY', str(exc), 'retry in a moment') from exc
    limit = args.get('limit', 50)
    return {
        'head_sequence': head,
        'revisions': [
            {
                'sequence': s,
                'version': v[:12],
                'action': a,
                'author': au,
                'message': m,
                **({'head': True} if s == head else {}),
            }
            for s, v, a, au, m in rows
        ][-limit:],
    }


@op(
    'work_diff',
    'work',
    'What changed between two revisions of a Work, field by field.',
    {
        'work': WORK,
        'from_sequence': {'type': 'integer', 'minimum': 0},
        'to_sequence': {'type': 'integer', 'minimum': 0, 'description': 'Defaults to the current version'},
    },
    listed=True,
    access='read',
    backends=['work-version', 'revision-impact-inspect'],
    required=['from_sequence'],
)
def work_diff(session, args, **_):
    store = session.store(args.get('work'))
    before = _read(store, args['from_sequence'])
    after = _read(store, args.get('to_sequence'))
    return {
        'from_sequence': before['sequence'],
        'to_sequence': after['sequence'],
        'changes': diff_documents(before['document'], after['document']),
    }


def _not_cancelled(cancel_event, edit_id):
    """The last point a cancel can still stop a write: after it the Work changes and is read back."""
    if cancel_event is not None and cancel_event.is_set():
        raise ToolError(
            'CANCELLED_BEFORE_COMMIT',
            f'cancelled before commit; the Work is unchanged (edit {edit_id})',
            'the proposal is kept: commit it later with edit_commit and the same edit_id, or leave it',
        )


def _observe(session, store, receipt):
    """A verified commit is the newest version this session has seen. A replayed receipt is history: its version may
    be older than what the session has read or written since, so it never moves the session's base back."""
    if receipt['outcome'] == 'committed' and receipt['readback']['status'] == 'verified':
        session.seen[store] = receipt['new_version']


def _submit(session, store, intent, commit, preview=False, **run):
    lease = session.lease(store)
    with clock_observation_scope(session.clock_observations):
        result = channel.propose(store, intent, lease, session.tools)
    if result['outcome'] != 'proposed' or not commit:
        view = _proposal_view(result, session)
        if preview and result['outcome'] == 'proposed':
            view['preview'] = _render(session, store, result, **run)
        return view
    _not_cancelled(run.get('cancel_event'), intent['edit_id'])
    with clock_observation_scope(session.clock_observations):
        receipt = channel.commit(store, intent['edit_id'], lease, session.tools)
    _observe(session, store, receipt)
    return _with_preference(session, _receipt_view(receipt), receipt, intent)


def _with_preference(session, view, receipt, intent):
    noted = session.observe(prefs.from_receipt(receipt, intent)) if intent is not None else None
    return {**view, **({'preference_event': noted} if noted else {})}


def _intent(session, store, op_name, params, args):
    head_work = _work_id(store)
    base = args.get('base_version')
    if args.get('edit_id') and base is None:
        # A retry of a recorded edit keeps the version it was first based on, so the same request replays its
        # receipt; the channel still compares op, params and the rest of the intent with what it recorded.
        earlier = channel.stored_intent(store, args['edit_id'])
        if earlier is not None:
            base = earlier['base_version']
    intent = {
        'schema': 'edit-intent/1',
        'edit_id': args.get('edit_id') or 'tg-' + secrets.token_hex(8),
        'work_id': head_work,
        'base_version': session.base_version(store, base),
        'op': op_name,
        'params': params,
        'frozen': list(args.get('frozen', [])),
    }
    if args.get('note'):
        intent['note'] = args['note']
    return intent


def _fill_sources(session, params):
    """Accept workspace-relative paths for source, transcript, style-plan and evidence files; the runtime fills the hashes."""
    params = copy.deepcopy(params)
    if not isinstance(params, dict):
        return params
    path_of = lambda value: value['path'] if isinstance(value, dict) else value  # noqa: E731
    source = params.get('source')
    if isinstance(source, dict) and 'file' in source:
        source['file'] = session.ref(path_of(source['file']), 'params.source.file')
    for key in ('transcript', 'style_plan'):
        if key in params:
            params[key] = session.ref(path_of(params[key]), 'params.' + key)
    evidence = params.get('boundary_evidence')
    if isinstance(evidence, dict) and 'artifact' in evidence:
        evidence['artifact'] = session.ref(path_of(evidence['artifact']), 'params.boundary_evidence.artifact')
    return params


@op(
    'work_undo_edit',
    'work',
    'Undo one earlier revision field by field (find its sequence with work_history). '
    'Later changes are kept; fields changed again since then are reported as conflicts instead of overwritten.',
    {
        'work': WORK,
        'sequence': {'type': 'integer', 'minimum': 1},
        'frozen': FROZEN,
        'note': NOTE,
        'edit_id': EDIT_ID,
        'commit': {'type': 'boolean', 'description': 'false: propose only (default true)'},
    },
    listed=True,
    access='write',
    backends=['write_channel undo_edit', 'work-version commit'],
    required=['sequence'],
    example={'sequence': 1, 'frozen': ['captions'], 'note': '撤掉第 3 段的压低'},
)
def work_undo_edit(session, args, **run):
    store = session.store(args.get('work'))
    intent = _intent(session, store, 'undo_edit', {'sequence': args['sequence']}, args)
    return _submit(session, store, intent, args.get('commit', True), **run)


INTENT_PARAMS_HELP = (
    'params by op: set_clip {clip_id, gain_db?, mute?}; trim_clip {clip_id, start?, end?} (source seconds); '
    'replace_same_length {target_clip_id, source:{file: path | source_id, start, end}, audio_policy: take-new|mute}; '
    'insert {source, after_clip_id|null, audio_policy}; remove {clip_ids, ripple: true}; reorder {clip_ids in new order}; '
    'mix_audio {track_id, gain_db?, envelope?}; edit_caption {caption_id, text?, start?, end?}; '
    'set_caption_style {font_size?, margin_v?, color_rgb?}; undo_edit {sequence}; restore_version {sequence} (whole earlier version); '
    'trim_words {transcript: path, word_ids, protected_word_ids?, boundary_evidence?}; restore_words {transcript: path, word_ids}; '
    'apply_style_plan {style_plan: path}; set_component_props {instance_id, props}; '
    'add_component {component, design_system, props, slot, start, duration} (see style_components); remove_component {instance_id}; '
    'remove_ranges {ranges: [{source_id, start, end}] source seconds inside pauses, transcript?}'
)
EDIT_ARGS = {
    'work': WORK,
    'op': {'type': 'string', 'enum': INTENT_OPS},
    'params': {'type': 'object', 'description': INTENT_PARAMS_HELP},
    'frozen': FROZEN,
    'note': NOTE,
    'edit_id': EDIT_ID,
    'base_version': {'type': 'string', 'description': 'Defaults to the version you last read'},
}


@op(
    'edit_propose',
    'edit',
    'Compile an edit into a candidate without changing the Work: checks frozen objects, '
    'predicts what moves, and can render a preview. Commit it with edit_commit.',
    {**EDIT_ARGS, 'preview': {'type': 'boolean', 'description': 'Also render the candidate to a preview video'}},
    listed=True,
    access='propose',
    backends=['write_channel propose', 'timeline-revise', 'work-render'],
    required=['op', 'params'],
    example={
        'op': 'set_clip',
        'params': {'clip_id': 'c2', 'gain_db': -3},
        'frozen': ['clips:c1,c3,c4,c5', 'captions', 'audio_tracks'],
    },
)
def edit_propose(session, args, **run):
    store = session.store(args.get('work'))
    intent = _intent(session, store, args['op'], _fill_sources(session, args['params']), args)
    return _submit(session, store, intent, commit=False, preview=args.get('preview', False), **run)


@op(
    'edit_commit',
    'edit',
    'Commit a proposed edit and read it back. Report "done" only when status is COMMITTED.',
    {'work': WORK, 'edit_id': {'type': 'string'}},
    listed=True,
    access='write',
    backends=['write_channel commit', 'work-version commit'],
    required=['edit_id'],
)
def edit_commit(session, args, cancel_event=None, **_):
    store = session.store(args.get('work'))
    _not_cancelled(cancel_event, args['edit_id'])
    try:
        with clock_observation_scope(session.clock_observations):
            receipt = channel.commit(store, args['edit_id'], session.lease(store), session.tools)
    except channel.ChannelError as exc:
        raise ToolError(exc.code, str(exc), 'propose the edit first with edit_propose') from exc
    _observe(session, store, receipt)
    return _with_preference(session, _receipt_view(receipt), receipt, channel.stored_intent(store, args['edit_id']))


@op(
    'edit_apply',
    'edit',
    'Propose and commit one edit in a single call, then read it back.',
    EDIT_ARGS,
    listed=True,
    access='write',
    backends=['write_channel submit', 'timeline-revise', 'work-version commit'],
    required=['op', 'params'],
    example={
        'op': 'edit_caption',
        'params': {'caption_id': 'cap2', 'text': '三点之前提交'},
        'frozen': ['captions.cap1', 'captions.cap5', 'clips:c1..c5'],
    },
)
def edit_apply(session, args, **run):
    store = session.store(args.get('work'))
    intent = _intent(session, store, args['op'], _fill_sources(session, args['params']), args)
    return _submit(session, store, intent, commit=True, **run)


@op(
    'edit_replace_same_length',
    'edit',
    'Replace one clip with a same-length range from another file or source, '
    'keeping everything else in place. Captions on the clip stay at the same times.',
    {
        'work': WORK,
        'clip_id': {'type': 'string'},
        'file': {'type': 'string', 'description': 'Workspace-relative media path'},
        'source_id': {'type': 'string', 'description': 'Instead of file: a source already in the Work'},
        'start': {'type': 'number', 'minimum': 0},
        'end': {'type': 'number', 'exclusiveMinimum': 0},
        'audio_policy': {'type': 'string', 'enum': ['take-new', 'mute'], 'description': 'Default take-new'},
        'frozen': FROZEN,
        'note': NOTE,
        'edit_id': EDIT_ID,
        'commit': {'type': 'boolean', 'description': 'false: propose only'},
    },
    listed=True,
    access='write',
    backends=['write_channel replace_same_length', 'timeline-revise', 'work-version commit'],
    required=['clip_id', 'start', 'end'],
    example={
        'clip_id': 'c2',
        'file': 'media/clip_09.mp4',
        'start': 2,
        'end': 4,
        'frozen': ['audio_tracks', 'captions'],
    },
)
def edit_replace_same_length(session, args, **run):
    store = session.store(args.get('work'))
    if ('file' in args) == ('source_id' in args):
        raise ToolError('SOURCE_REQUIRED', 'give exactly one of file or source_id')
    source = {'file': session.ref(args['file'], 'file')} if 'file' in args else {'source_id': args['source_id']}
    params = {
        'target_clip_id': args['clip_id'],
        'source': {**source, 'start': args['start'], 'end': args['end']},
        'audio_policy': args.get('audio_policy', 'take-new'),
    }
    return _submit(
        session, store, _intent(session, store, 'replace_same_length', params, args), args.get('commit', True), **run
    )


@op(
    'edit_discard',
    'edit',
    'Drop a proposal that was not committed.',
    {'work': WORK, 'edit_id': {'type': 'string'}},
    listed=False,
    access='propose',
    backends=['write_channel discard'],
    required=['edit_id'],
)
def edit_discard(session, args, **_):
    store = session.store(args.get('work'))
    try:
        receipt = channel.discard(store, args['edit_id'], session.lease(store))
    except channel.ChannelError as exc:
        raise ToolError(exc.code, str(exc)) from exc
    return _with_preference(session, _receipt_view(receipt), receipt, channel.stored_intent(store, args['edit_id']))


def _render(session, store, proposal=None, changed_only=False, **run):
    head = _read(store)
    request = {'operation': 'work-render', 'store': str(store), 'expected_version': head['version']}
    if proposal is not None:
        if proposal['base_version'] != head['version']:
            raise ToolError(
                'WORK_VERSION_CONFLICT', 'the Work moved on since this proposal', 'read again and propose anew'
            )
        request['preview_candidate'] = proposal['candidate']
    if changed_only:
        second = math.ceil(Fraction(str(head['document']['plan']['fps'])))
        request['preview_range'] = {'margin_frames': min(second, 600), 'include_sound': True}
    receipt, directory = _run(session, request, 'render', **run)
    binding = json.loads((directory / 'render-binding.json').read_text(encoding='utf-8'))
    video = binding['video']['path']
    if proposal is None:
        session.renders[(store, head['version'])] = video
    of = 'candidate ' + proposal['edit_id'] if proposal else 'current version'
    if changed_only:
        of = 'changed parts of ' + of
    session.render_bindings[str(Path(video).resolve())] = {**binding, 'of': of}
    return {
        'file': session.show(video),
        'of': of,
        **(_changed_parts(binding['changed_range']) if changed_only else {}),
        'version': head['version'][:12],
        'technical_status': binding['technical_status'],
        'not_reviewed': ['content', 'listening'],
        'receipt': session.show(directory / 'receipt.json'),
        '_video': video,
    }


def _changed_parts(report):
    """Where each part of a changed-only preview sits in the whole candidate, in seconds."""
    fps = Fraction(str(report['fps']))

    def seconds(segment, name):
        return [round(float(segment[f'{name}_{end}_frame'] / fps), 3) for end in ('start', 'end')]

    parts = [
        {
            'in_preview_s': seconds(segment, 'excerpt'),
            'in_candidate_s': seconds(segment, 'candidate'),
            'reasons': segment['reasons'],
            'clips': segment['clip_ids'],
        }
        for segment in report['segments']
    ]
    notes = {key: report[key] for key in ('retimed_audio_tracks', 'approximations') if report[key]}
    return {'changed_parts': parts, 'whole_candidate_s': round(float(report['candidate_frames'] / fps), 3), **notes}


@op(
    'render_preview',
    'render',
    'Render the current version, or a proposed edit before committing, to a preview video.',
    {
        'work': WORK,
        'edit_id': {'type': 'string', 'description': 'Render this proposal instead of the current version'},
        'changed_only': {
            'type': 'boolean',
            'description': 'With edit_id: only what differs from the current version, a second either side. '
            'Quicker on a long film; never the preview to check or accept',
        },
    },
    listed=True,
    access='render',
    backends=['work-render'],
)
def render_preview(session, args, **run):
    store = session.store(args.get('work'))
    proposal = None
    if args.get('changed_only') and not args.get('edit_id'):
        raise ToolError('CHANGED_ONLY_NEEDS_PROPOSAL', 'changed_only', 'name the edit_id of an open proposal')
    if args.get('edit_id'):
        proposal = channel.open_proposal(store, args['edit_id'])
        if proposal is None:
            raise ToolError(
                'EDIT_NOT_PROPOSED',
                args['edit_id'],
                'only open proposals can be previewed; committed edits are the current version',
            )
    return _render(session, store, proposal, changed_only=bool(args.get('changed_only')), **run)


@op(
    'render_export',
    'render',
    'Render the current version and copy it to a new file in the workspace.',
    {'work': WORK, 'output': {'type': 'string', 'description': 'New workspace-relative .mp4 path'}},
    listed=False,
    access='render',
    backends=['work-render'],
    required=['output'],
)
def render_export(session, args, **run):
    store = session.store(args.get('work'))
    output = session.path(args['output'], must_exist=False, name='output')
    if output.exists() or output.suffix.lower() != '.mp4':
        raise ToolError('OUTPUT_INVALID', args['output'], 'choose a new .mp4 path')
    rendered = _render(session, store, **run)
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(rendered['_video'], output)
    session.render_bindings[str(output.resolve())] = session.render_bindings[str(Path(rendered['_video']).resolve())]
    return {**rendered, 'exported': session.show(output)}


def _streams(media):
    video = next((s for s in media['streams'] if s.get('codec_type') == 'video'), None)
    audio = next((s for s in media['streams'] if s.get('codec_type') == 'audio'), None)
    return video, audio


def presented(document, captions):
    """Captions as the gates must read them, i.e. as rendered: each cue's explicit line breaks applied, and its own
    margin_v when its style_override sets one."""
    overrides = {cid: cue.get('style_override') or {} for cid, cue in document['captions'].items()}
    return [
        {
            **c,
            'text': presentation_text(c['text'], overrides[c['id']]),
            **({'margin_v': overrides[c['id']]['margin_v']} if 'margin_v' in overrides[c['id']] else {}),
        }
        for c in captions
    ]


def _render_binding(session, path):
    """The render-binding work-render wrote for this video: recorded for this session's renders and exports, else
    found beside a render's own output (<run>/<stage>/<file>.mp4 under <run>/render-binding.json)."""
    key = str(Path(path).resolve())
    if key in session.render_bindings:
        return session.render_bindings[key]
    for folder in list(Path(key).parents)[:2]:
        near = folder / 'render-binding.json'
        if near.is_file():
            try:
                binding = json.loads(near.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if isinstance(binding.get('video'), dict) and str(Path(str(binding['video'].get('path'))).resolve()) == key:
                return binding
    return None


def _reviewed_document(session, head, path, purpose):
    """(document, of): the document the file was rendered from, so captions, typography and duration are checked
    against the video under review. A candidate preview is checked against its own candidate, never the head."""
    binding = _render_binding(session, path)
    if binding is None:
        return head['document'], 'current version (not a render made through these tools: its document is not bound)'
    if binding.get('work_id') != head['work_id']:
        raise ToolError('RENDER_OF_ANOTHER_WORK', session.show(path), 'check a render of this Work')
    if runtime.sha256(path) != binding['video']['sha256']:
        raise ToolError('RENDER_CHANGED', session.show(path) + ' is not the video that was rendered', 'render again')
    if 'changed_range' in binding:
        raise ToolError(
            'PARTIAL_PREVIEW_NOT_CHECKABLE',
            'this preview holds only the changed parts',
            'render the whole proposal, or commit and render the current version, then check that',
        )
    if 'preview_candidate' in binding:
        if purpose == 'release':
            raise ToolError(
                'CANDIDATE_NOT_RELEASABLE',
                'a proposal preview is not the committed Work',
                'commit the edit, render the current version, then check that for release',
            )
        try:
            ref = runtime.source({k: binding['preview_candidate'][k] for k in ('path', 'sha256')})
            document = json.loads(Path(ref['path']).read_text(encoding='utf-8'))['document']
        except (runtime.ContractError, OSError, ValueError, KeyError) as exc:
            raise ToolError('RENDER_DOCUMENT_UNAVAILABLE', str(exc)[:300], 'render the proposal again') from exc
        of = binding.get('of') or 'candidate (not committed)'
    elif binding['version'] != head['version']:
        raise ToolError(
            'RENDER_STALE',
            f"rendered from version {binding['version'][:12]}; the Work is now at {head['version'][:12]}",
            'render the current version again',
        )
    else:
        document, of = head['document'], 'current version'
    if runtime.fingerprint(document) != binding['document_sha256']:
        raise ToolError(
            'RENDER_DOCUMENT_UNAVAILABLE', 'the bound document no longer matches the render', 'render again'
        )
    return document, of


@op(
    'review_check',
    'review',
    'Program gates on a render: B0 (technical, caption timing, loudness), Chinese caption '
    'typography, and compliance for a release. Technical failures always block; the rest block only a release. '
    'Not a content or listening review.',
    {
        'work': WORK,
        'file': {'type': 'string', 'description': 'Rendered file; defaults to your last render of the current version'},
        'purpose': {'type': 'string', 'enum': list(review_gates.PURPOSES), 'description': 'Default preview'},
        'handoff': {'type': 'string', 'description': 'Workspace-relative drama-post-handoff/1; required for a release'},
        'signoff': {'type': 'string', 'description': "compliance-signoff/1 written by the project's compliance owner"},
        'audience': {'type': 'string', 'enum': ['adult', 'children']},
        'loudness': {'type': 'string', 'enum': sorted(review_gates.LOUDNESS)},
    },
    listed=True,
    access='read',
    backends=['media-qc', 'runtime/review_gates.py'],
)
def review_check(session, args, **run):
    store = session.store(args.get('work'))
    head = _read(store)
    if args.get('file'):
        path = session.path(args['file'])
    elif (store, head['version']) in session.renders:
        path = Path(session.renders[(store, head['version'])])
    else:
        raise ToolError('RENDER_FIRST', 'no render of the current version in this session', 'call render_preview first')
    purpose = args.get('purpose', 'preview')
    document, of = _reviewed_document(session, head, path, purpose)
    summary = summarize(document, session)
    plan = document['plan']
    expected = {'duration': summary['duration_s'], 'width': plan['width'], 'height': plan['height'], 'fps': plan['fps']}
    captions = summary['captions']
    shown = presented(document, captions)
    b0 = review_gates.b0_media(
        session.tools, path, expected, purpose, args.get('loudness', 'streaming')
    ) + review_gates.b0_captions(
        shown, document['caption_style'], (plan['width'], plan['height']), plan['fps'], args.get('audience', 'adult')
    )
    gates = [
        review_gates.gate('B0', b0, purpose),
        review_gates.gate('typography', review_gates.typography(shown), purpose),
    ]
    if purpose == 'release' or args.get('handoff'):
        if not args.get('handoff'):
            rows = [
                review_gates.check(
                    'handoff', False, '发布需要交接文件（drama-post-handoff/1）里的生成内容声明与交付清单'
                )
            ]
        else:
            try:
                handoff = json.loads(session.path(args['handoff']).read_text(encoding='utf-8'))
                signoff = review_gates.load_signoff(session.path(args['signoff'])) if args.get('signoff') else None
            except (OSError, ValueError) as exc:
                raise ToolError(str(exc).split(':')[0], str(exc), 'check the handoff and sign-off files') from exc
            rows = review_gates.compliance(handoff, captions, signoff)
        gates.append(review_gates.gate('compliance', rows, purpose))
    blocking = {'technical'} | ({'delivery'} if purpose == 'release' else set())
    failed = [(g['gate'], c) for g in gates for c in g['checks'] if c['status'] == 'fail']
    line = lambda g, c: f"{g}/{c['name']}" + (f": {c['detail']}" if c.get('detail') else '')  # noqa: E731
    return {
        'status': 'FAILED' if any(g['status'] == 'FAILED' for g in gates) else 'PASSED',
        'purpose': purpose,
        'file': session.show(path),
        'of': of,
        'gates': gates,
        'failures': [line(g, c) for g, c in failed if c['severity'] in blocking],
        'advisories': [line(g, c) for g, c in failed if c['severity'] not in blocking],
        'not_run': sorted({f"{g['gate']}/{c['name']}" for g in gates for c in g['checks'] if c['status'] == 'not-run'}),
        'not_reviewed': ['content', 'picture', 'listening'],
    }


@op(
    'media_inspect',
    'media',
    'Duration, picture size, frame rate and audio streams of a media file.',
    {'path': {'type': 'string'}},
    listed=True,
    access='read',
    backends=['media-inspect'],
    required=['path'],
)
def media_inspect(session, args, **run):
    path = session.path(args['path'])
    media = session.tools.probe(str(path))
    video, audio = _streams(media)
    width, height = display_size(video) if video and video.get('width') else (None, None)
    return {
        'path': session.show(path),
        'duration_s': _s(media['duration']),
        'video': None
        if video is None
        else {
            'codec': video.get('codec_name'),
            'width': width,
            'height': height,
            'fps': video.get('avg_frame_rate'),
        },
        'audio': None
        if audio is None
        else {
            'codec': audio.get('codec_name'),
            'channels': audio.get('channels'),
            'sample_rate': audio.get('sample_rate'),
        },
        'streams': len(media['streams']),
    }


@op(
    'media_frames',
    'media',
    'Extract still frames at given seconds so you can look at the picture.',
    {
        'path': {'type': 'string'},
        'times': {'type': 'array', 'items': {'type': 'number', 'minimum': 0}, 'minItems': 1, 'maxItems': 12},
    },
    listed=True,
    access='read',
    backends=['frame-extract'],
    required=['path', 'times'],
)
def media_frames(session, args, **run):
    ref = session.ref(args['path'])
    receipt, directory = _run(
        session, {'operation': 'frame-extract', 'source': ref, 'times': args['times']}, 'frames', **run
    )
    return {
        'frames': [
            {'time': t, 'image': session.show(directory / f'frame-{i:04}.png')} for i, t in enumerate(args['times'])
        ],
        'precision': 'decoded frame at or after each time',
    }


@op(
    'media_audio_slice',
    'media',
    'Cut a WAV slice from a media file (for listening or transcription).',
    {
        'path': {'type': 'string'},
        'start': {'type': 'number', 'minimum': 0},
        'end': {'type': 'number', 'exclusiveMinimum': 0},
        'sample_rate': {'type': 'integer', 'enum': [16000, 24000, 44100, 48000]},
        'channels': {'type': 'integer', 'enum': [1, 2]},
    },
    listed=False,
    access='read',
    backends=['audio-extract'],
    required=['path', 'start', 'end'],
)
def media_audio_slice(session, args, **run):
    request = {
        'operation': 'audio-extract',
        'source': session.ref(args['path']),
        'start': args['start'],
        'end': args['end'],
        'sample_rate': args.get('sample_rate', 16000),
        'channels': args.get('channels', 1),
    }
    receipt, directory = _run(session, request, 'audio', **run)
    return {'wav': session.show(directory / 'audio.wav'), 'seconds': _s(args['end'] - args['start'])}


@op(
    'transcript_import',
    'transcript',
    'Validate a transcript JSON file against its media and summarize it.',
    {'path': {'type': 'string', 'description': 'Workspace-relative transcript JSON'}},
    listed=False,
    access='read',
    backends=['transcript-import'],
    required=['path'],
)
def transcript_import(session, args, **run):
    path = session.path(args['path'])
    try:
        transcript = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ToolError('TRANSCRIPT_UNREADABLE', str(exc)) from exc
    receipt, directory = _run(
        session, {'operation': 'transcript-import', 'transcript': transcript}, 'transcript', **run
    )
    result = receipt.get('result', {})
    return {
        'word_count': result.get('word_count'),
        'duration_s': result.get('duration'),
        'timing': result.get('timing'),
        'revision': result.get('revision'),
        'recognition_accuracy': 'NOT_VERIFIED',
    }


@op(
    'transcript_words',
    'transcript',
    'List the words of a word transcript with ids and source seconds, and whether '
    'each is in the current timeline. Use the ids for trim_words and restore_words.',
    {
        'path': {'type': 'string', 'description': 'Workspace-relative word-transcript/1 JSON'},
        'work': WORK,
        'start': {'type': 'number', 'minimum': 0},
        'end': {'type': 'number', 'exclusiveMinimum': 0},
        'contains': {'type': 'string', 'description': 'Only words whose text contains this'},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 1000},
    },
    listed=True,
    access='read',
    backends=['transcript-import'],
    required=['path'],
)
def transcript_words(session, args, **_):
    path = session.path(args['path'])
    try:
        transcript = json.loads(path.read_text(encoding='utf-8'))
        words, source = transcript['words'], transcript['source']
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ToolError('TRANSCRIPT_UNREADABLE', str(exc)) from exc
    spans = []
    works = session.works()
    if works and (args.get('work') or len(works) == 1):
        document = _read(session.store(args.get('work')))['document']
        spans = [
            (_f(c['start']), _f(c['end']))
            for c in document['plan']['clips']
            if document['plan']['sources'][c['source_id']]['sha256'] == source.get('sha256')
        ]
    rows = []
    for word in words:
        if 'start' in args and word['end'] <= args['start'] or 'end' in args and word['start'] >= args['end']:
            continue
        if args.get('contains') and args['contains'] not in word['text']:
            continue
        rows.append(
            {
                'id': word['id'],
                'text': word['text'],
                'start': word['start'],
                'end': word['end'],
                'in_timeline': any(a <= _f(word['start']) and _f(word['end']) <= b for a, b in spans)
                if spans
                else None,
            }
        )
    limit = args.get('limit', 200)
    return {
        'timing': transcript.get('timing'),
        'source': session.show(source.get('path', '')),
        'total': len(rows),
        'words': rows[:limit],
        **({'note': 'estimated times cannot be cut points'} if transcript.get('timing') == 'estimated' else {}),
    }


def _catalogs(root):
    for path in sorted((root / 'styles').glob('*/catalog.json')):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        for card in data.get('styles', []):
            yield path.parent.name, card


@op(
    'style_search',
    'style',
    'Search the style cards (direction descriptions, not effects) by words, family or scope.',
    {
        'query': {'type': 'string'},
        'family': {'type': 'string'},
        'scope': {'type': 'string'},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 30},
    },
    listed=True,
    access='read',
    backends=['styles/*/catalog.json'],
)
def style_search(session, args, **_):
    words = [w for w in str(args.get('query', '')).split() if w]
    rows = []
    for scope, card in _catalogs(HERE.parent):
        if args.get('scope') and scope != args['scope']:
            continue
        if args.get('family') and card.get('family') != args['family']:
            continue
        text = json.dumps(card, ensure_ascii=False)
        if all(w in text for w in words):
            rows.append(
                {
                    'scope': scope,
                    'id': card.get('id'),
                    'name': card.get('name'),
                    'family': card.get('family'),
                    'fit': card.get('fit'),
                    'status': card.get('status'),
                }
            )
    limit = args.get('limit', 10)
    return {
        'total': len(rows),
        'cards': rows[:limit],
        'note': 'Cards describe a direction; status shows how far each was validated.',
    }


@op(
    'style_card',
    'style',
    'The full text of one style card.',
    {'scope': {'type': 'string'}, 'id': {'type': 'string'}},
    listed=False,
    access='read',
    backends=['styles/*/catalog.json'],
    required=['scope', 'id'],
)
def style_card(session, args, **_):
    for scope, card in _catalogs(HERE.parent):
        if scope == args['scope'] and card.get('id') == args['id']:
            return {'scope': scope, 'card': card}
    raise ToolError('STYLE_CARD_UNKNOWN', f"{args['scope']}/{args['id']}", 'use style_search to find card ids')


@op(
    'style_components',
    'style',
    'Components you can add directly with edit_apply add_component: property tables, '
    'slots and motion, and the design systems that can show them, for the given aspect.',
    {'aspect': {'type': 'string', 'enum': ['16:9', '9:16', '1:1']}},
    listed=False,
    access='read',
    backends=['styles/facets/components', 'styles/facets/design-systems'],
)
def style_components(session, args, **_):
    import style_apply

    return style_apply.catalogue(args.get('aspect'), HERE.parent)


@op(
    'guide_search',
    'guide',
    'Find scenario and method cards for a request: 3-7 candidates with only the lines that '
    'matched. Open a card in full (its entry) only when the task needs judgment or several steps.',
    {
        'query': {'type': 'string', 'description': "The user's request, plus the key objects"},
        'k': {'type': 'integer', 'minimum': card_index.K_MIN, 'maximum': card_index.K_MAX},
    },
    listed=True,
    access='read',
    backends=['registry/skills.json', 'registry/router.md'],
    required=['query'],
)
def guide_search(session, args, **_):
    try:
        return card_index.search(args['query'], HERE.parent, k=args.get('k', 5))
    except ValueError as exc:
        raise ToolError(str(exc).split(':')[0], str(exc)) from exc


@op(
    'prefs_status',
    'prefs',
    'Preference log: consents (kinds, revoked or not) and event counts.',
    {},
    listed=False,
    access='read',
    backends=['runtime/preference_log.py'],
)
def prefs_status(session, args, **_):
    return {'log': session.show(session.prefs.path), **session.prefs.status()}


@op(
    'prefs_consent',
    'prefs',
    "Register the user's preference-consent/1 file. Only the user writes it; never write it yourself.",
    {'file': {'type': 'string', 'description': 'Workspace-relative preference-consent/1 JSON written by the user'}},
    listed=False,
    access='write',
    backends=['runtime/preference_log.py'],
    required=['file'],
)
def prefs_consent(session, args, **_):
    try:
        ref = session.prefs.register_consent(json.loads(session.path(args['file']).read_text(encoding='utf-8')))
    except (OSError, ValueError) as exc:
        raise ToolError(getattr(exc, 'code', 'CONSENT_UNREADABLE'), str(exc)) from exc
    return {'consent_ref': ref, **session.prefs.status()}


@op(
    'prefs_revoke',
    'prefs',
    'Stop recording under a consent, when the user asks.',
    {'consent_ref': {'type': 'string'}},
    listed=False,
    access='write',
    backends=['runtime/preference_log.py'],
    required=['consent_ref'],
)
def prefs_revoke(session, args, **_):
    try:
        session.prefs.revoke(args['consent_ref'])
    except prefs.PreferenceError as exc:
        raise ToolError(exc.code, str(exc)) from exc
    return session.prefs.status()


@op(
    'prefs_record',
    'prefs',
    'Record a blind-pair, direction-choice or take-selection preference-event/1. Adopt, revert '
    'and user-edit events are derived from receipts and revisions and cannot be recorded by hand.',
    {
        'event': {
            'type': 'object',
            'description': 'preference-event/1; consent_ref and recorded_at are filled when omitted',
        }
    },
    listed=False,
    access='write',
    backends=['runtime/preference_log.py'],
    required=['event'],
)
def prefs_record(session, args, **_):
    event = dict(args['event'])
    if event.get('kind') not in ('blind-pair', 'direction-choice', 'take-selection'):
        raise ToolError(
            'EVENT_KIND_DERIVED', str(event.get('kind')), 'adopt, revert and user-edit come from receipts and revisions'
        )
    event.setdefault('recorded_at', prefs._now())
    if 'consent_ref' not in event:
        event['consent_ref'] = session.prefs.active(event['kind']) or ''
    try:
        return session.prefs.record(event)
    except prefs.PreferenceError as exc:
        raise ToolError(exc.code, str(exc)) from exc


@op(
    'prefs_forget',
    'prefs',
    'Delete preference events by consent, Work, kind or ids, when the user asks.',
    {
        'consent_ref': {'type': 'string'},
        'work_id': {'type': 'string'},
        'kind': {'type': 'string', 'enum': list(prefs.KINDS)},
        'event_ids': {'type': 'array', 'items': {'type': 'string'}},
    },
    listed=False,
    access='write',
    backends=['runtime/preference_log.py'],
)
def prefs_forget(session, args, **_):
    try:
        deleted = session.prefs.forget(
            args.get('consent_ref'), args.get('work_id'), args.get('kind'), args.get('event_ids')
        )
    except prefs.PreferenceError as exc:
        raise ToolError(exc.code, str(exc)) from exc
    return {'deleted': deleted, **session.prefs.status()}


# ---------------------------------------------------------------- registry view


def list_skills(root, tier='drilldown'):
    """Registry entries with visibility: atoms are internal units behind the tool groups;
    workflows are scenario cards whose status follows chapter 03 §三. reached_through
    names the tools of this tier that reach an atom."""
    registry = json.loads((Path(root) / 'registry' / 'skills.json').read_text(encoding='utf-8'))
    backed = {}
    gone = hidden()
    for spec in OPS.values():
        if spec['name'] in gone:
            continue
        if tier == 'drilldown' or (tier == 'composite' and spec['listed']):
            for backend in spec['backends']:
                backed.setdefault(backend, []).append(spec['name'] if spec['listed'] else 'invoke ' + spec['name'])
    direct = {'atomic': ['run_operation'], 'composite': [], 'drilldown': ['invoke run_operation (direct request)']}[
        tier
    ]
    entries = []
    for row in registry['entries']:
        item = {k: row.get(k) for k in ('id', 'layer', 'entry', 'status')}
        if row.get('layer') == 'atomic':
            item['visibility'] = 'internal'
            item['reached_through'] = direct if tier == 'atomic' else sorted(backed.get(row['id'], [])) or direct
        else:
            item['visibility'] = 'visible'
            if row.get('layer') == 'complex':
                item['scenario_status'] = SCENARIO_STATUS.get(row['id'], 'dormant')
        entries.append(item)
    return {
        'schema': registry.get('schema'),
        'exposure': tier,
        'entries': entries,
        'limit': 'Static registry listing; no installation, route or capability execution claim.',
    }


# ---------------------------------------------------------------- MCP surface


def _annotations(access, keyed=False):
    """MCP hints. A read is idempotent. A write or proposal is idempotent only when the caller must name it with a
    stable edit_id (edit_commit, edit_discard): the channel replays a recorded edit_id, but a call that omits it
    gets a fresh one, so repeating edit_apply insert or add_component would add the content twice."""
    return {
        'readOnlyHint': access == 'read',
        'destructiveHint': False,
        'idempotentHint': access == 'read' or (keyed and access in ('write', 'propose')),
        'openWorldHint': False,
    }


def _spec(spec):
    keyed = 'edit_id' in spec['schema'].get('required', [])
    return {
        'name': spec['name'],
        'description': spec['summary'],
        'annotations': _annotations(spec['access'], keyed),
        'inputSchema': spec['schema'],
    }


DESCRIBE = {
    'name': 'describe',
    'description': 'Drill down: with no arguments, every operation by group; with tool, '
    'its full parameters, an example and its backends. Unlisted operations run through invoke.',
    'annotations': _annotations('read'),
    'inputSchema': {
        'type': 'object',
        'properties': {'tool': {'type': 'string', 'description': 'Operation or group name'}},
        'additionalProperties': False,
    },
}
INVOKE = {
    'name': 'invoke',
    'description': 'Run any operation listed by describe, including unlisted ones, with its arguments object.',
    'annotations': {'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': False, 'openWorldHint': True},
    'inputSchema': {
        'type': 'object',
        'properties': {'tool': {'type': 'string'}, 'arguments': {'type': 'object'}},
        'required': ['tool'],
        'additionalProperties': False,
    },
}
DIRECT = {
    'name': 'run_operation',
    'group': 'direct',
    'listed': False,
    'access': 'direct',
    'summary': 'Direct request (直接请求): one raw editing_runtime request. The caller supplies hashes, versions and '
    'paths; writes bypass the write channel and are refused while a lease is held.',
    'backends': ['editing_runtime.run'],
    'example': None,
    'schema': {
        'type': 'object',
        'properties': {'request': {'type': 'object'}},
        'required': ['request'],
        'additionalProperties': False,
    },
}


def listed_specs(tier):
    """Group tools a tier lists, base tools excluded (the MCP server adds those)."""
    if tier not in TIERS:
        raise ValueError('TOOL_EXPOSURE_UNKNOWN: ' + str(tier))
    if tier == 'atomic':
        return []
    gone = hidden()
    specs = [_spec(s) for s in OPS.values() if s['listed'] and s['name'] not in gone]
    return specs + ([DESCRIBE, INVOKE] if tier == 'drilldown' else [])


def describe(tool=None):
    gone = hidden()
    if tool in gone:
        raise ToolError('TOOL_UNKNOWN', str(tool), 'call describe with no arguments for the list')
    if tool is None:
        groups = {}
        for spec in [s for s in OPS.values() if s['name'] not in gone] + [DIRECT]:
            groups.setdefault(spec['group'], []).append(
                {'tool': spec['name'], 'listed': spec['listed'], 'access': spec['access'], 'summary': spec['summary']}
            )
        return {
            'groups': groups,
            'tiers': list(TIERS),
            'rules': [
                'Name Works by work_id and files by workspace-relative path; the runtime holds hashes and versions.',
                'Read before editing: edits are based on the version you last read.',
                'Every write is an edit intent with an edit_id; retrying the same id never writes twice.',
                'Report done only for status COMMITTED (readback verified).',
            ],
        }
    if tool == 'run_operation':
        spec = DIRECT
    elif tool in OPS:
        spec = OPS[tool]
    else:
        members = [s for s in OPS.values() if s['group'] == tool and s['name'] not in gone]
        if not members:
            raise ToolError('TOOL_UNKNOWN', str(tool), 'call describe with no arguments for the list')
        return {
            'group': tool,
            'tools': [
                {'tool': s['name'], 'listed': s['listed'], 'summary': s['summary'], 'input': s['schema']}
                for s in members
            ],
        }
    return {
        'tool': spec['name'],
        'group': spec['group'],
        'listed': spec['listed'],
        'access': spec['access'],
        'summary': spec['summary'],
        'input': spec['schema'],
        'example': spec['example'],
        'backends': spec['backends'],
    }


def call(session, tier, name, arguments, cancel_event=None, progress=None):
    """Dispatch one group tool call for the given tier. Returns a JSON-able dict; raises ToolError."""
    if not isinstance(arguments, dict):
        raise ToolError('TOOL_ARGUMENTS_OBJECT_REQUIRED', 'arguments must be an object')
    started = time.monotonic()
    ok = False
    try:
        gone = hidden()
        if name in gone or (name == 'invoke' and arguments.get('tool') in gone):
            raise ToolError(
                'TOOL_NOT_EXPOSED',
                f'{arguments.get("tool") if name == "invoke" else name} is not available in this run',
            )
        if name == 'describe' and tier == 'drilldown':
            _check(DESCRIBE['inputSchema'], arguments)
            result = describe(arguments.get('tool'))
        elif name == 'invoke' and tier == 'drilldown':
            _check(INVOKE['inputSchema'], arguments)
            target, inner = arguments['tool'], arguments.get('arguments', {})
            if target == 'run_operation':
                result = _direct(session, inner, cancel_event, progress)
            elif target in OPS:
                result = _dispatch(session, target, inner, cancel_event, progress)
            else:
                raise ToolError('TOOL_UNKNOWN', str(target), 'call describe for the operations')
        elif name in OPS and OPS[name]['listed'] and tier in ('composite', 'drilldown'):
            result = _dispatch(session, name, arguments, cancel_event, progress)
        else:
            raise ToolError(
                'TOOL_NOT_EXPOSED',
                f'{name} is not available in the {tier} tier',
                'call describe' if tier == 'drilldown' else None,
            )
        ok = True
        return result
    finally:
        session.calls.append((name, round(time.monotonic() - started, 3), ok))


def _check(schema, arguments):
    """Required keys, unknown keys and basic JSON types; deeper rules belong to the operation."""
    props = schema['properties']
    missing = [k for k in schema.get('required', []) if k not in arguments]
    unknown = sorted(set(arguments) - set(props))
    if missing or unknown:
        raise ToolError(
            'ARGUMENTS_INVALID',
            ('missing ' + ', '.join(missing) if missing else '')
            + ('; ' if missing and unknown else '')
            + ('unknown ' + ', '.join(unknown) if unknown else ''),
            'call describe with this tool name for its parameters',
        )
    types = {'string': str, 'object': dict, 'array': list, 'boolean': bool}
    for key, value in arguments.items():
        kind = props[key].get('type')
        if kind in types and not isinstance(value, types[kind]):
            raise ToolError('ARGUMENTS_INVALID', f'{key} must be {kind}')
        if kind in ('number', 'integer') and (type(value) not in ((int,) if kind == 'integer' else (int, float))):
            raise ToolError('ARGUMENTS_INVALID', f'{key} must be {kind}')
        if 'enum' in props[key] and value not in props[key]['enum']:
            raise ToolError('ARGUMENTS_INVALID', f'{key} must be one of {props[key]["enum"]}')


def _dispatch(session, name, arguments, cancel_event, progress):
    spec = OPS[name]
    _check(spec['schema'], arguments)
    # Bound for the whole handler, not only the runtime.run calls inside it: the write channel's propose and
    # commit run tools too, and a cancel must reach them (and stop a write before its commit, _not_cancelled).
    cancel = runtime.RUN_CANCELLATION.set(cancel_event)
    report = runtime.RUN_PROGRESS.set(progress)
    try:
        return _public(spec['handler'](session, arguments, cancel_event=cancel_event, progress=progress))
    except channel.ChannelError as exc:
        raise ToolError(exc.code, str(exc)) from exc
    except runtime.ContractError as exc:
        raise ToolError(str(exc).split(':')[0], str(exc)) from exc
    finally:
        runtime.RUN_CANCELLATION.reset(cancel)
        runtime.RUN_PROGRESS.reset(report)


def _public(value):
    """Drop runtime-only keys (leading underscore) before a result reaches the model."""
    if isinstance(value, dict):
        return {k: _public(v) for k, v in value.items() if not k.startswith('_')}
    if isinstance(value, list):
        return [_public(v) for v in value]
    return value


def _direct(session, arguments, cancel_event, progress):
    """Same contract as the legacy run_operation tool: the receipt comes back, failed or not."""
    _check(DIRECT['schema'], arguments)
    directory = session.run_dir('direct')
    cancel = runtime.RUN_CANCELLATION.set(cancel_event)
    report = runtime.RUN_PROGRESS.set(progress)
    try:
        receipt = runtime.run(arguments['request'], directory, session.tools)
    except runtime.ContractError as exc:
        raise ToolError(str(exc).split(':')[0], str(exc)) from exc
    finally:
        runtime.RUN_CANCELLATION.reset(cancel)
        runtime.RUN_PROGRESS.reset(report)
    return {
        'status': receipt['status'],
        'receipt': receipt,
        'receipt_path': session.show(directory / 'receipt.json'),
        'limit': 'Direct request: the caller is responsible for hashes and versions.',
    }


def surface(tier):
    """Tool count and definition size a tier puts in front of the model (07 P13, recorded by E0/E2)."""
    specs = listed_specs(tier)
    base = 3 if tier == 'atomic' else 2  # atomic: diagnose, list_skills, run_operation; others drop run_operation
    text = json.dumps(specs, ensure_ascii=False, separators=(',', ':'))
    return {
        'tier': tier,
        'group_tools': len(specs),
        'base_tools': base,
        'tools': len(specs) + base,
        'group_definition_bytes': len(text.encode('utf-8')),
    }


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 2 and argv[0] == '--surface':
        print(json.dumps(surface(argv[1]), ensure_ascii=False))
        return 0
    print('usage: tool_groups.py --surface atomic|composite|drilldown', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
