#!/usr/bin/env python3
"""Preference events, recorded only with consent (architecture v2 §三.5, work package R1.14).

preference-event/1 (docs/multi-style/schemas, frozen 2026-11-29) covers blind-pair and
direction choices, adopting and reverting edits, user hand edits and drama take selection.
This module is its local log:

  consent    a preference-consent/1 document written by the user, scoped by event kind,
             revocable; without an active consent for a kind, nothing of that kind is written
  derived    adopt and revert come from write receipts; user-edit from revisions authored by
             a human that appear while a session is open. Their event ids are deterministic,
             so a replayed receipt never counts twice
  recorded   blind-pair, direction-choice and take-selection come from the caller
  privacy    features and hashes only: option features hold numbers, booleans and short
             labels; free text is allowed only in reason, purpose, note and scenario and is
             capped; no file paths anywhere; caption text and other content become hashes
  deletion   forget() removes events by consent, Work, kind or id

The log is a SQLite file beside the workspace (EDITING_SKILL_PREFERENCE_LOG to move it).
"""

import json
import os
import re
import sqlite3
import time
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from editing_runtime import fingerprint  # noqa: E402

KINDS = ('blind-pair', 'direction-choice', 'adopt', 'revert', 'user-edit', 'take-selection')
OPTION_KINDS = ('pack', 'direction', 'take', 'version', 'component')
FREE_TEXT = {'reason', 'purpose', 'note', 'scenario', 'chooser'}
MAX_FREE_TEXT, MAX_LABEL, MAX_IDENTIFIER = 200, 64, 160
REVERT_OPS = {'undo_edit', 'restore_version', 'restore_words'}
SHA = re.compile(r'[0-9a-f]{64}')
PATHLIKE = re.compile(r'^(/|~|[A-Za-z]:[\\/])|[\\/][^\\/\s]+[\\/]')


class PreferenceError(Exception):
    @property
    def code(self):
        return str(self).split(':')[0]


def default_path(workspace):
    configured = os.environ.get('EDITING_SKILL_PREFERENCE_LOG')
    return Path(configured) if configured else Path(workspace) / '.reel-scribe' / 'preferences.sqlite3'


def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%S%z')


# ---------------------------------------------------------------- checks


def check_consent(document):
    if not isinstance(document, dict) or document.get('schema') != 'preference-consent/1':
        raise PreferenceError('CONSENT_SCHEMA_UNSUPPORTED')
    if not (
        isinstance(document.get('consent_ref'), str)
        and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{2,127}', document['consent_ref'])
    ):
        raise PreferenceError('CONSENT_REF_INVALID')
    if not (isinstance(document.get('granted_by'), str) and document['granted_by'].strip()):
        raise PreferenceError('CONSENT_GRANTED_BY_REQUIRED')
    if not (isinstance(document.get('granted_at'), str) and re.match(r'\d{4}-\d{2}-\d{2}', document['granted_at'])):
        raise PreferenceError('CONSENT_GRANTED_AT_REQUIRED')
    scope = document.get('scope')
    if not (isinstance(scope, list) and scope and len(set(scope)) == len(scope) and set(scope) <= set(KINDS)):
        raise PreferenceError('CONSENT_SCOPE_INVALID: ' + ', '.join(KINDS))
    extra = set(document) - {
        'schema',
        'consent_ref',
        'granted_by',
        'granted_at',
        'scope',
        'retention_days',
        'purpose',
        'note',
    }
    if extra:
        raise PreferenceError('CONSENT_FIELDS_UNKNOWN: ' + ', '.join(sorted(extra)))
    return document


def _privacy(value, path, in_features=False):
    """Features and hashes only. Raises PreferenceError naming the offending field.

    Feature values are short labels (64 characters); reason, purpose, note and scenario are
    capped free text (200); identifiers such as ids, versions and hashes may be longer (160)
    but are never paths."""
    if isinstance(value, dict):
        for key, item in value.items():
            _privacy(item, path + '.' + str(key), in_features or key == 'features')
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _privacy(item, f'{path}[{i}]', in_features)
    elif isinstance(value, str):
        field = path.rsplit('.', 1)[-1].split('[')[0]
        if PATHLIKE.search(value):
            raise PreferenceError('PRIVACY_PATH: ' + path)
        limit = MAX_LABEL if in_features else MAX_FREE_TEXT if field in FREE_TEXT else MAX_IDENTIFIER
        if len(value) > limit:
            raise PreferenceError(f'PRIVACY_TEXT_TOO_LONG: {path} ({len(value)} > {limit})')


def check_event(event):
    """Structural rules of preference-event/1 plus the privacy rule."""
    if not isinstance(event, dict) or event.get('schema') != 'preference-event/1':
        raise PreferenceError('EVENT_SCHEMA_UNSUPPORTED')
    missing = [k for k in ('event_id', 'recorded_at', 'kind', 'consent_ref', 'options', 'choice') if k not in event]
    if missing:
        raise PreferenceError('EVENT_FIELDS_MISSING: ' + ', '.join(missing))
    if event['kind'] not in KINDS:
        raise PreferenceError('EVENT_KIND_UNKNOWN: ' + str(event['kind']))
    options = event['options']
    if not (
        isinstance(options, list)
        and options
        and all(isinstance(o, dict) and o.get('id') and o.get('kind') in OPTION_KINDS for o in options)
    ):
        raise PreferenceError('EVENT_OPTIONS_INVALID')
    for option in options:
        if 'sha256' in option and not SHA.fullmatch(str(option['sha256'])):
            raise PreferenceError('EVENT_OPTION_SHA256_INVALID: ' + str(option['id']))
    ids = {o['id'] for o in options}
    choice = event['choice']
    if not isinstance(choice, dict):
        raise PreferenceError('EVENT_CHOICE_INVALID')
    named = set(choice.get('selected', [])) | set(choice.get('rejected', [])) | set(choice.get('order_shown', []))
    if not named <= ids:
        raise PreferenceError('EVENT_CHOICE_UNKNOWN_OPTION: ' + ', '.join(sorted(named - ids)))
    if event['kind'] == 'take-selection' and 'take_selection' not in event:
        raise PreferenceError('EVENT_TAKE_SELECTION_REQUIRED')
    for key, value in event.items():
        _privacy(value, key)
    return event


# ---------------------------------------------------------------- log


class PreferenceLog:
    def __init__(self, path):
        self.path = Path(path)

    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=5)
        try:
            db.execute(
                'CREATE TABLE IF NOT EXISTS consents(consent_ref TEXT PRIMARY KEY, document TEXT NOT NULL, '
                'scope TEXT NOT NULL, registered_at TEXT NOT NULL, revoked_at TEXT)'
            )
            db.execute(
                'CREATE TABLE IF NOT EXISTS events(event_id TEXT PRIMARY KEY, kind TEXT NOT NULL, '
                'consent_ref TEXT NOT NULL, work_id TEXT, recorded_at TEXT NOT NULL, sha256 TEXT NOT NULL, '
                'event TEXT NOT NULL)'
            )
        except BaseException:
            db.close()  # a corrupt or locked log must not leave the connection to the garbage collector
            raise
        return db

    def register_consent(self, document):
        check_consent(document)
        text = json.dumps(document, ensure_ascii=False, sort_keys=True)
        db = self._db()
        try:
            row = db.execute('SELECT document FROM consents WHERE consent_ref=?', (document['consent_ref'],)).fetchone()
            if row is not None and row[0] != text:
                raise PreferenceError('CONSENT_REF_CONFLICT: ' + document['consent_ref'])
            if row is None:
                db.execute(
                    'INSERT INTO consents VALUES(?,?,?,?,NULL)',
                    (document['consent_ref'], text, json.dumps(document['scope']), _now()),
                )
                db.commit()
        finally:
            db.close()
        return document['consent_ref']

    def revoke(self, consent_ref):
        db = self._db()
        try:
            changed = db.execute(
                'UPDATE consents SET revoked_at=? WHERE consent_ref=? AND revoked_at IS NULL', (_now(), consent_ref)
            ).rowcount
            db.commit()
        finally:
            db.close()
        if not changed:
            raise PreferenceError('CONSENT_NOT_ACTIVE: ' + str(consent_ref))
        return consent_ref

    def active(self, kind):
        """The consent covering this kind, or None. The latest registered active consent wins."""
        if not self.path.is_file():
            return None
        db = self._db()
        try:
            rows = db.execute(
                'SELECT consent_ref, scope FROM consents WHERE revoked_at IS NULL ORDER BY registered_at DESC'
            ).fetchall()
        finally:
            db.close()
        return next((ref for ref, scope in rows if kind in json.loads(scope)), None)

    def record(self, event):
        """Write one event. Returns {'recorded': bool, ...}; nothing is written without consent."""
        check_event(event)
        db = self._db()
        try:
            row = db.execute(
                'SELECT scope, revoked_at FROM consents WHERE consent_ref=?', (event['consent_ref'],)
            ).fetchone()
            if row is None or row[1] is not None or event['kind'] not in json.loads(row[0]):
                return {'recorded': False, 'event_id': event['event_id'], 'reason': 'NO_CONSENT_FOR_KIND'}
            digest = fingerprint(event)
            existing = db.execute('SELECT sha256 FROM events WHERE event_id=?', (event['event_id'],)).fetchone()
            if existing is not None:
                if existing[0] != digest:
                    raise PreferenceError('EVENT_ID_CONFLICT: ' + event['event_id'])
                return {'recorded': True, 'event_id': event['event_id'], 'replayed': True}
            work_id = (event.get('subject') or {}).get('work_id')
            db.execute(
                'INSERT INTO events VALUES(?,?,?,?,?,?,?)',
                (
                    event['event_id'],
                    event['kind'],
                    event['consent_ref'],
                    work_id,
                    event['recorded_at'],
                    digest,
                    json.dumps(event, ensure_ascii=False),
                ),
            )
            db.commit()
        finally:
            db.close()
        return {'recorded': True, 'event_id': event['event_id']}

    def events(self, kind=None, work_id=None):
        if not self.path.is_file():
            return []
        db = self._db()
        try:
            rows = db.execute(
                'SELECT event FROM events WHERE (? IS NULL OR kind=?) AND (? IS NULL OR work_id=?) ORDER BY rowid',
                (kind, kind, work_id, work_id),
            ).fetchall()
        finally:
            db.close()
        return [json.loads(r[0]) for r in rows]

    def forget(self, consent_ref=None, work_id=None, kind=None, event_ids=None):
        """Delete events matching every given filter; at least one filter is required."""
        if consent_ref is None and work_id is None and kind is None and not event_ids:
            raise PreferenceError('FORGET_FILTER_REQUIRED')
        if not self.path.is_file():
            return 0
        db = self._db()
        try:
            clauses, values = [], []
            for column, value in (('consent_ref', consent_ref), ('work_id', work_id), ('kind', kind)):
                if value is not None:
                    clauses.append(column + '=?')
                    values.append(value)
            if event_ids:
                clauses.append('event_id IN (%s)' % ','.join('?' * len(event_ids)))
                values += list(event_ids)
            deleted = db.execute('DELETE FROM events WHERE ' + ' AND '.join(clauses), values).rowcount
            db.commit()
        finally:
            db.close()
        return deleted

    def status(self):
        if not self.path.is_file():
            return {'consents': [], 'events': {}}
        db = self._db()
        try:
            consents = [
                {'consent_ref': r, 'scope': json.loads(s), 'revoked': v is not None}
                for r, s, v in db.execute('SELECT consent_ref, scope, revoked_at FROM consents ORDER BY registered_at')
            ]
            counts = dict(db.execute('SELECT kind, COUNT(*) FROM events GROUP BY kind').fetchall())
        finally:
            db.close()
        return {'consents': consents, 'events': counts}


# ---------------------------------------------------------------- derived events


def _numbers(params):
    """Numeric and boolean parameters of an intent: the preference signal without content."""
    out = {}
    for key, value in (params or {}).items():
        if isinstance(value, bool) or isinstance(value, (int, float)):
            out[key] = value
        elif isinstance(value, list) and key.endswith('_ids'):
            out[key[:-4] + '_count'] = len(value)
    return out


def from_receipt(receipt, intent, now=None):
    """adopt or revert for a committed edit; adopt with the base kept for a discarded proposal.
    Returns an event without consent_ref, or None when the receipt records no decision."""
    op, edit_id = intent['op'], intent['edit_id']
    diff = receipt['actual_diff']
    features = {
        'op': op,
        **_numbers(intent.get('params')),
        'frozen_refs': len(intent.get('frozen', [])),
        'clips_changed': len(diff['clips']['changed']),
        'clips_added': len(diff['clips']['added']),
        'clips_removed': len(diff['clips']['removed']),
        'clips_shifted': len(diff['clips']['shifted']),
        'captions_changed': len(diff['captions']),
        'audio_tracks_changed': len(diff['audio_tracks']),
    }
    subject = {'work_id': receipt['work_id']}
    if receipt['outcome'] == 'committed':
        kind = 'revert' if op in REVERT_OPS else 'adopt'
        subject['work_version'] = receipt['new_version']
        options = [
            {'id': receipt['new_version'], 'kind': 'version', 'features': features},
            {'id': receipt['base_version'], 'kind': 'version'},
        ]
        choice = {'selected': [receipt['new_version']], 'rejected': [receipt['base_version']]}
        event_id = f'{kind}:{receipt["work_id"]}:{edit_id}'  # edit ids are unique per Work's ledger, not per workspace
    elif receipt['outcome'] == 'rejected' and (receipt.get('rejection') or {}).get('code') == 'DISCARDED':
        kind = 'adopt'
        subject['work_version'] = receipt['base_version']
        candidate = 'candidate:' + edit_id
        options = [
            {'id': candidate, 'kind': 'version', 'features': features},
            {'id': receipt['base_version'], 'kind': 'version'},
        ]
        choice = {'selected': [receipt['base_version']], 'rejected': [candidate]}
        event_id = f'discard:{receipt["work_id"]}:{edit_id}'
    else:
        return None
    return {
        'schema': 'preference-event/1',
        'event_id': event_id,
        'recorded_at': now or _now(),
        'kind': kind,
        'subject': subject,
        'options': options,
        'choice': choice,
    }


def from_user_edit(before, after, work_id, version, previous_version, now=None):
    """user-edit for a revision a person made: which fields moved and by how much, never the text."""

    def pick(doc):
        return (
            {c['id']: c for c in doc['plan']['clips']},
            doc['captions'],
            doc['audio_tracks'],
            doc['caption_style'] or {},
        )

    old_clips, old_caps, old_tracks, old_style = pick(before)
    new_clips, new_caps, new_tracks, new_style = pick(after)
    features = {
        'clips_added': len(set(new_clips) - set(old_clips)),
        'clips_removed': len(set(old_clips) - set(new_clips)),
        'clips_reordered': [c for c in old_clips if c in new_clips] != [c for c in new_clips if c in old_clips],
        'clip_gain_changes': sum(
            1 for c in set(old_clips) & set(new_clips) if old_clips[c].get('gain_db') != new_clips[c].get('gain_db')
        ),
        'clip_range_changes': sum(
            1
            for c in set(old_clips) & set(new_clips)
            if (old_clips[c]['start'], old_clips[c]['end']) != (new_clips[c]['start'], new_clips[c]['end'])
        ),
        'caption_text_changes': sum(
            1 for c in set(old_caps) & set(new_caps) if old_caps[c]['text'] != new_caps[c]['text']
        ),
        'caption_timing_changes': sum(
            1
            for c in set(old_caps) & set(new_caps)
            if (old_caps[c]['start'], old_caps[c]['end']) != (new_caps[c]['start'], new_caps[c]['end'])
        ),
        'captions_added': len(set(new_caps) - set(old_caps)),
        'captions_removed': len(set(old_caps) - set(new_caps)),
        'audio_gain_changes': sum(
            1 for t in set(old_tracks) & set(new_tracks) if old_tracks[t].get('gain_db') != new_tracks[t].get('gain_db')
        ),
    }
    for key in ('font_size', 'margin_v'):
        if old_style.get(key) != new_style.get(key) and isinstance(new_style.get(key), (int, float)):
            features['caption_' + key + '_delta'] = new_style[key] - (old_style.get(key) or 0)
    for tid in sorted(set(old_tracks) & set(new_tracks)):
        delta = (new_tracks[tid].get('gain_db') or 0) - (old_tracks[tid].get('gain_db') or 0)
        if delta:
            features.setdefault('audio_gain_delta_db', delta)
    features = {k: v for k, v in features.items() if v not in (0, False)}
    return {
        'schema': 'preference-event/1',
        'event_id': 'user-edit:' + version,
        'recorded_at': now or _now(),
        'kind': 'user-edit',
        'subject': {'work_id': work_id, 'work_version': version},
        'options': [
            {'id': version, 'kind': 'version', 'sha256': fingerprint(after), 'features': features},
            {'id': previous_version, 'kind': 'version', 'sha256': fingerprint(before)},
        ],
        'choice': {'selected': [version], 'rejected': [previous_version]},
    }
