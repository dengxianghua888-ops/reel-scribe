"""Provider-free checks for declared drama plans, never media or aesthetic QA.

The input is a candidate, not an instruction to an editor. These pure functions
do not adopt it, mutate it, load a model, inspect media or certify prose meaning.
Unknown semantics remain review work. Character names are never identity keys.
"""

import copy
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
import math
import re


CONTENT_SCHEMAS = {'drama-content/0.1-design', 'drama-content/0.1'}
VARIANT_SCHEMAS = {'drama-variant/0.1-design', 'drama-variant/0.1'}
TABLES = {
    'background': 'background_id',
    'entities': 'entity_id',
    'propositions': 'proposition_id',
    'events': 'event_id',
    'snapshots': 'snapshot_id',
    'scenes': 'scene_id',
    'beats': 'beat_id',
    'shots': 'shot_id',
    'dialogues': 'dialogue_id',
    'assets': 'asset_id',
}
BASIS_KINDS = {'authored', 'observed', 'inferred', 'unknown'}
ATTITUDES = {'believes_true', 'believes_false', 'unknown'}


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _number(value, minimum=0):
    return type(value) in (int, float) and math.isfinite(value) and value >= minimum


def _finding(rule, refs, field, result, evidence, impact=None):
    return {
        'rule_id': rule,
        'object_refs': list(dict.fromkeys(str(x) for x in refs)),
        'field': field,
        'method': 'semantic-declaration' if result == 'UNCERTAIN' else 'structure',
        'result': result,
        'evidence': evidence,
        'impact': impact or ('revise_declared_plan' if result == 'FAIL' else 'requires_review'),
    }


def _report(findings, **extra):
    return {
        'schema': 'drama-validation-report/0.1',
        'status': 'FAIL'
        if any(f['result'] == 'FAIL' for f in findings)
        else 'UNCERTAIN'
        if any(f['result'] == 'UNCERTAIN' for f in findings)
        else 'PASS',
        'findings': findings,
        'semantic_review': 'NOT_RUN',
        'media_review': 'NOT_RUN',
        'host_adoption': 'NOT_RUN',
        **extra,
    }


_SHAPE_SPECS = {
    'entities': {'kind': 'str', 'name': 'str', 'invariants': 'list', 'variants': 'list'},
    'propositions': {'text': 'str', 'story_layer': 'str', 'basis': 'dict'},
    'events': {'scene_id': 'str', 'description': 'str', 'causes': 'list', 'effects': 'list'},
    'snapshots': {
        'story_position': 'number',
        'story_layer': 'str',
        'authority': 'str',
        'entity_state': 'dict',
        'knowledge': 'list',
        'foreshadow': 'list',
    },
    'scenes': {
        'location_id': 'str',
        'story_position': 'number',
        'reveal_position': 'number',
        'story_layer': 'str',
        'purpose': 'str',
        'pre_state': 'str',
        'post_state': 'str',
        'context_refs': 'list',
        'candidate_dependencies': 'list',
        'delta': 'list',
        'estimated_duration_sec': 'number',
    },
    'beats': {'scene_id': 'str', 'required': 'bool', 'event_refs': 'list'},
    'shots': {
        'scene_id': 'str',
        'beat_refs': 'list',
        'dialogue_refs': 'list',
        'asset_refs': 'list',
        'visible_characters': 'list',
        'purpose': 'str',
        'start': 'str',
        'action': 'str',
        'end': 'str',
        'audio_owner': 'str',
        'estimated_duration_sec': 'number',
    },
    'dialogues': {'speaker_id': 'str', 'text': 'str', 'shot_refs': 'list', 'estimated_speech_sec': 'number'},
    'assets': {
        'kind': 'str',
        'status': 'str',
        'entity_or_shot_refs': 'list',
        'control_scope': 'list',
        'version': 'str',
    },
    'background': {'text': 'str', 'basis': 'dict'},
}


_REFERENCE_LISTS = (
    'causes',
    'background_refs',
    'context_refs',
    'candidate_dependencies',
    'event_refs',
    'beat_refs',
    'dialogue_refs',
    'asset_refs',
    'shot_refs',
    'visible_characters',
    'entity_or_shot_refs',
    'control_scope',
)


def _shape_fields(fail, obj, path, spec):
    """Report each field of ``spec`` that ``obj`` lacks or holds with another kind."""
    if not isinstance(obj, dict):
        fail(path, 'object')
        return
    for key, kind in spec.items():
        val = obj.get(key)
        if kind == 'str' and (not isinstance(val, str) or not val):
            fail(path + '.' + key, 'nonempty string')
        elif kind == 'list' and not isinstance(val, list):
            fail(path + '.' + key, 'array')
        elif kind == 'dict' and not isinstance(val, dict):
            fail(path + '.' + key, 'object')
        elif kind == 'number' and not _number(val):
            fail(path + '.' + key, 'finite nonnegative number')
        elif kind == 'bool' and type(val) is not bool:
            fail(path + '.' + key, 'boolean')


def _shape_snapshot(fail, path, row):
    """Entity state, knowledge and foreshadow rows nested in one snapshot."""
    for eid, state in row.get('entity_state', {}).items() if isinstance(row.get('entity_state'), dict) else []:
        if not isinstance(state, dict):
            fail(path + '.entity_state.' + str(eid), 'object')
        else:
            for key in ('custodian', 'location_id', 'variant_id'):
                if key in state and not isinstance(state[key], str):
                    fail(path + '.entity_state.' + str(eid) + '.' + key, 'string')
    for j, item in enumerate(row.get('knowledge', []) if isinstance(row.get('knowledge'), list) else []):
        _shape_fields(
            fail,
            item,
            path + '.knowledge[%d]' % j,
            {
                'holder_id': 'str',
                'proposition_id': 'str',
                'attitude': 'str',
                'basis_kind': 'str',
                'basis_event_refs': 'list',
            },
        )
        if (
            isinstance(item, dict)
            and isinstance(item.get('basis_event_refs'), list)
            and not all(isinstance(x, str) for x in item['basis_event_refs'])
        ):
            fail(path + '.knowledge.basis_event_refs', 'array of strings')
    for j, item in enumerate(row.get('foreshadow', []) if isinstance(row.get('foreshadow'), list) else []):
        _shape_fields(
            fail, item, path + '.foreshadow[%d]' % j, {'foreshadow_id': 'str', 'status': 'str', 'event_refs': 'list'}
        )
        if (
            isinstance(item, dict)
            and isinstance(item.get('event_refs'), list)
            and not all(isinstance(x, str) for x in item['event_refs'])
        ):
            fail(path + '.foreshadow.event_refs', 'array of strings')


def _shape_scene(fail, path, row):
    """Delta rows nested in one scene."""
    for j, delta in enumerate(row.get('delta', []) if isinstance(row.get('delta'), list) else []):
        _shape_fields(
            fail, delta, path + '.delta[%d]' % j, {'target': 'str', 'event_refs': 'list', 'story_layer': 'str'}
        )
        if isinstance(delta, dict) and ('before' not in delta or 'after' not in delta):
            fail(path + '.delta[%d]' % j, 'before and after values')
        if (
            isinstance(delta, dict)
            and isinstance(delta.get('event_refs'), list)
            and not all(isinstance(x, str) for x in delta['event_refs'])
        ):
            fail(path + '.delta.event_refs', 'array of strings')


def _shape_row(fail, table, path, row):
    """Nested arrays of one table row; the row itself is an object."""
    for key in _REFERENCE_LISTS:
        if key in row and (not isinstance(row[key], list) or not all(isinstance(x, str) and x for x in row[key])):
            fail(path + '.' + key, 'array of nonempty strings')
    if table == 'entities':
        for j, variant in enumerate(row.get('variants', []) if isinstance(row.get('variants'), list) else []):
            _shape_fields(fail, variant, path + '.variants[%d]' % j, {'variant_id': 'str'})
    if table == 'snapshots':
        _shape_snapshot(fail, path, row)
    if table == 'scenes':
        _shape_scene(fail, path, row)


def _shape(content):
    """Validate container shape before traversing. No malformed input tracebacks."""
    findings = []

    def fail(path, expected):
        findings.append(_finding('SHAPE', [], path, 'FAIL', 'Expected ' + expected))

    if not isinstance(content, dict):
        fail('$', 'object')
        return findings
    _shape_fields(
        fail,
        content,
        '$',
        {
            'schema': 'str',
            'content_revision': 'str',
            'authority': 'str',
            'work_binding': 'dict',
            'task': 'dict',
            'style_ref': 'dict',
        },
    )
    _shape_fields(
        fail,
        content.get('task'),
        'task',
        {'mode': 'str', 'title': 'str', 'constraints': 'list', 'preserve': 'list', 'target_duration_sec': 'number'},
    )
    _shape_fields(fail, content.get('style_ref'), 'style_ref', {'profile_id': 'str', 'version': 'str', 'path': 'str'})
    _shape_fields(fail, content.get('work_binding'), 'work_binding', {'authority_kind': 'str'})
    for table, id_key in TABLES.items():
        rows = content.get(table)
        if not isinstance(rows, list):
            fail(table, 'array')
            continue
        for i, row in enumerate(rows):
            path = '%s[%d]' % (table, i)
            _shape_fields(fail, row, path, {id_key: 'str', **_SHAPE_SPECS[table]})
            if not isinstance(row, dict):
                continue
            _shape_row(fail, table, path, row)
    return findings


def _state_value(snapshot, target):
    owner, _, field = target.partition('.')
    if owner in snapshot['entity_state'] and field in snapshot['entity_state'][owner]:
        return True, snapshot['entity_state'][owner][field]
    for item in snapshot['knowledge']:
        if item['holder_id'] == owner and item['proposition_id'] == field:
            return True, item['attitude']
    for item in snapshot['foreshadow']:
        if item['foreshadow_id'] == owner and field in item:
            return True, item[field]
    return False, None


def _binding_shape(binding):
    return (
        isinstance(binding, dict)
        and isinstance(binding.get('path'), str)
        and bool(binding['path'])
        and isinstance(binding.get('sha256'), str)
        and bool(re.fullmatch(r'[0-9a-f]{64}', binding['sha256']))
        and type(binding.get('size_bytes')) is int
        and binding['size_bytes'] >= 0
    )


def _causal_cycle(events):
    """Return a declared causal cycle without recursive traversal limits."""
    try:
        tuple(TopologicalSorter({eid: event.get('causes', []) for eid, event in events.items()}).static_order())
    except CycleError as exc:
        return exc.args[1]
    return []


class _Check:
    """State shared by the rules of one validation pass.

    Rules run in table order. They emit findings through ``add`` and ``ref``
    and publish what later rules read (indexed tables, cursors, totals) as
    attributes. Report order is rule order, so reordering a table changes reports.
    """

    def __init__(self, content, findings, **shared):
        self.content = content
        self.findings = findings
        vars(self).update(shared)

    def add(self, rule, refs, field, evidence, result='FAIL'):
        self.findings.append(_finding(rule, refs, field, result, evidence))

    def ref(self, value, pool, owner, field, kind=None):
        """Report a reference that does not resolve in ``pool`` or has another kind."""
        if not isinstance(value, str) or value not in pool:
            self.add('DANGLING_REFERENCE', [owner, value], field, 'Reference does not resolve in expected object table')
            return False
        if kind and pool[value].get('kind') != kind:
            self.add('REFERENCE_KIND', [owner, value], field, 'Expected ' + kind)
            return False
        return True


def _content_header(ck):
    """Schema, non-empty plan and work-binding claims."""
    if ck.content['schema'] not in CONTENT_SCHEMAS:
        ck.add('SCHEMA', [], 'schema', 'Unsupported content schema')
    for table in ('scenes', 'shots'):
        if not ck.content[table]:
            ck.add('EMPTY_PLAN', [], table, 'A complete drama plan requires scenes and shots')
    if ck.content['work_binding'].get('authority_kind') == 'unbound_design' and any(
        ck.content['work_binding'].get(k) is not None for k in ('work_id', 'revision_id', 'adoption_receipt')
    ):
        ck.add('WORK_BINDING_CONTRADICTION', [], 'work_binding', 'Unbound design cannot claim actual work adoption')


def _content_tables(ck):
    """Index each typed table by stable ID; object and variant IDs are unique."""
    ck.tables, ck.ids = {}, set()
    for table, id_key in TABLES.items():
        ck.tables[table] = {}
        for row in ck.content[table]:
            ident = row[id_key]
            if ident in ck.ids:
                ck.add('DUPLICATE_ID', [ident], table, 'Stable IDs must be unique across typed objects')
            ck.ids.add(ident)
            ck.tables[table][ident] = row
    ck.entities = ck.tables['entities']
    ck.scenes = ck.tables['scenes']
    ck.snapshots = ck.tables['snapshots']
    ck.events = ck.tables['events']
    ck.shots = ck.tables['shots']
    ck.assets = ck.tables['assets']
    ck.propositions = ck.tables['propositions']
    ck.beats = ck.tables['beats']
    ck.dialogues = ck.tables['dialogues']
    ck.variants = {}
    for eid, ent in ck.entities.items():
        if ent['kind'] not in {'character', 'location', 'prop'}:
            ck.add('ENTITY_KIND', [eid], 'kind', 'Unsupported entity kind')
        for variant in ent['variants']:
            vid = variant['variant_id']
            if vid in ck.ids or vid in ck.variants:
                ck.add('DUPLICATE_ID', [vid], 'variants', 'Duplicate variant ID')
            ck.variants[vid] = eid
    ck.foreshadow_ids = {f['foreshadow_id'] for s in ck.snapshots.values() for f in s['foreshadow']}
    ck.all_refs = ck.ids | set(ck.variants) | ck.foreshadow_ids


def _content_basis(ck):
    """Background, proposition and event bases; observed claims are byte-bound."""
    for table in ('background', 'propositions', 'events'):
        for obj in ck.tables[table].values():
            basis = obj.get('basis')
            if basis is not None and (not isinstance(basis, dict) or basis.get('kind') not in BASIS_KINDS):
                ck.add(
                    'BASIS_KIND',
                    [obj[TABLES[table]]],
                    'basis',
                    'Explicit authored/observed/inferred/unknown basis required',
                )
            elif isinstance(basis, dict):
                if basis.get('reference') is not None:
                    ck.ref(basis['reference'], ck.all_refs, obj[TABLES[table]], 'basis.reference')
                if basis.get('kind') == 'observed' and not _binding_shape(basis.get('actual_binding')):
                    ck.add(
                        'OBSERVATION_UNBOUND',
                        [obj[TABLES[table]]],
                        'basis',
                        'Observed media claim lacks byte-bound evidence',
                        'UNCERTAIN',
                    )


def _content_events(ck):
    """Proposition truth values, event references and causal cycles."""
    for pid, prop in ck.propositions.items():
        if prop.get('truth') not in (True, False, 'unknown') or type(prop.get('truth')) not in (bool, str):
            ck.add('TRUTH_VALUE', [pid], 'truth', 'Use boolean true/false or unknown, separately from holder attitude')
        if prop.get('valid_from_event') is not None:
            ck.ref(prop['valid_from_event'], ck.events, pid, 'valid_from_event')
    for eid, event in ck.events.items():
        ck.ref(event['scene_id'], ck.scenes, eid, 'scene_id')
        for causal in event['causes']:
            ck.ref(causal, ck.events, eid, 'causes')
        for bg in event.get('background_refs', []):
            ck.ref(bg, ck.tables['background'], eid, 'background_refs')
    # Cycles cannot be resolved by a forward-only context closure. Narrative
    # nonlinear presentation is expressed by reveal_position, not causal loops.
    cycle = _causal_cycle(ck.events)
    if cycle:
        ck.add('CAUSAL_CYCLE', cycle, 'events.causes', 'Causal dependency cycle')


def _content_beats_assets(ck):
    """Beat references, asset status and asset bindings."""
    for bid, beat in ck.beats.items():
        ck.ref(beat['scene_id'], ck.scenes, bid, 'scene_id')
        for event in beat['event_refs']:
            ck.ref(event, ck.events, bid, 'event_refs')
    for aid, asset in ck.assets.items():
        for target in asset['entity_or_shot_refs']:
            ck.ref(target, ck.all_refs, aid, 'entity_or_shot_refs')
        if asset['status'] not in {'planned', 'reference_available', 'take_candidate', 'selected'}:
            ck.add('ASSET_STATUS', [aid], 'status', 'Unsupported asset status')
        binding = asset.get('actual_binding')
        if asset['status'] == 'planned' and binding is not None:
            ck.add('PLANNED_BINDING', [aid], 'actual_binding', 'Planned requirements cannot claim actual media binding')
        if asset['status'] != 'planned' and not _binding_shape(binding):
            ck.add(
                'ASSET_BINDING_REQUIRED',
                [aid],
                'actual_binding',
                'Actual asset needs path, sha256 and size_bytes; a path string is insufficient',
            )


def _shot_references(ck, sid, shot):
    """Scene, beat, dialogue, asset, character and location references of one shot."""
    ck.ref(shot['scene_id'], ck.scenes, sid, 'scene_id')
    for bid in shot['beat_refs']:
        if ck.ref(bid, ck.beats, sid, 'beat_refs'):
            ck.covered.add(bid)
            if ck.beats[bid]['scene_id'] != shot['scene_id']:
                ck.add('BEAT_SCENE', [sid, bid], 'beat_refs', 'Beat belongs to a different scene')
    for did in shot['dialogue_refs']:
        if ck.ref(did, ck.dialogues, sid, 'dialogue_refs'):
            ck.dialogue_uses[did].add(sid)
    for aid in shot['asset_refs']:
        ck.ref(aid, ck.assets, sid, 'asset_refs')
    for cid in shot.get('visible_characters', []):
        ck.ref(cid, ck.entities, sid, 'visible_characters', 'character')
    for field in ('location_id', 'end_location_id'):
        if field in shot:
            ck.ref(shot[field], ck.entities, sid, field, 'location')


def _shot_timing(ck, sid, shot):
    """Positive duration, contiguous planned range and byte-bound actual duration."""
    if not _number(shot['estimated_duration_sec'], 1e-12):
        ck.add('DURATION_POSITIVE', [sid], 'estimated_duration_sec', 'Shot duration must be positive')
    ranges = shot.get('planned_range_sec')
    if ranges is not None and (
        not isinstance(ranges, list)
        or len(ranges) != 2
        or not all(_number(x) for x in ranges)
        or abs(ranges[1] - ranges[0] - shot['estimated_duration_sec']) > 1e-6
    ):
        ck.add('SHOT_RANGE', [sid], 'planned_range_sec', 'Range must match estimated shot duration')
    elif ranges is not None and abs(ranges[0] - ck.planned_cursor) > 1e-6:
        ck.add(
            'SHOT_RANGE_ORDER',
            [sid],
            'planned_range_sec',
            {
                'expected_start': ck.planned_cursor,
                'declared_start': ranges[0],
                'reason': 'A complete ordered shot plan cannot overlap or silently leave an uncovered gap',
            },
        )
    ck.planned_cursor += shot['estimated_duration_sec']
    actual = shot.get('actual_duration_sec')
    media = [
        a
        for a in ck.assets.values()
        if a['kind'] == 'shot_take' and sid in a['entity_or_shot_refs'] and _binding_shape(a.get('actual_binding'))
    ]
    if actual is not None and (not _number(actual, 1e-12) or not (media or _binding_shape(shot.get('actual_binding')))):
        ck.add(
            'MEASUREMENT_UNBOUND',
            [sid],
            'actual_duration_sec',
            'Actual duration requires a byte-bound take and valid duration',
        )


def _shot_reference_bindings(ck, sid, shot):
    """Reference bindings stay within the asset's control scope and owner."""
    bindings = shot.get('reference_bindings', [])
    if not isinstance(bindings, list):
        ck.add('REFERENCE_BINDING_SHAPE', [sid], 'reference_bindings', 'Expected list')
        bindings = []
    for binding in bindings:
        if not isinstance(binding, dict):
            ck.add('REFERENCE_BINDING_SHAPE', [sid], 'reference_bindings', 'Expected object')
            continue
        aid, eid = binding.get('asset_id'), binding.get('entity_id')
        if ck.ref(aid, ck.assets, sid, 'reference_bindings.asset_id') and ck.ref(
            eid, ck.entities, sid, 'reference_bindings.entity_id'
        ):
            scope = binding.get('control_scope', [])
            if not isinstance(scope, list) or not all(isinstance(x, str) for x in scope):
                ck.add('REFERENCE_BINDING_SHAPE', [sid, aid], 'control_scope', 'Expected string list')
                continue
            if not set(scope).issubset(ck.assets[aid]['control_scope']):
                ck.add(
                    'REFERENCE_CONTROL_SCOPE',
                    [sid, aid],
                    'control_scope',
                    'Binding requests undeclared control dimensions',
                )
            if (
                set(scope) & {'identity', 'costume', 'prop_identity', 'voice_identity'}
                and eid not in ck.assets[aid]['entity_or_shot_refs']
            ):
                ck.add(
                    'REFERENCE_IDENTITY_MISMATCH',
                    [sid, eid, aid],
                    'reference_bindings',
                    'Declared controlled entity differs from reference owner',
                )


def _content_shots(ck):
    """Per-shot checks in plan order; collects beat coverage and dialogue use."""
    ck.covered = set()
    ck.dialogue_uses = {did: set() for did in ck.dialogues}
    ck.planned_cursor = 0
    for sid, shot in ck.shots.items():
        _shot_references(ck, sid, shot)
        _shot_timing(ck, sid, shot)
        _shot_reference_bindings(ck, sid, shot)


def _content_coverage(ck):
    """Required beats have shots; dialogue and shot references agree."""
    for bid, beat in ck.beats.items():
        if beat['required'] and bid not in ck.covered:
            ck.add('REQUIRED_BEAT_UNCOVERED', [bid], 'beat_refs', 'Required beat has no shot coverage')
    for did, dialogue in ck.dialogues.items():
        ck.ref(dialogue['speaker_id'], ck.entities, did, 'speaker_id', 'character')
        for sid in dialogue['shot_refs']:
            ck.ref(sid, ck.shots, did, 'shot_refs')
        if set(dialogue['shot_refs']) != ck.dialogue_uses[did]:
            ck.add('DIALOGUE_BACKREFERENCE', [did], 'shot_refs', 'Dialogue and shot references must agree')
        measured = dialogue.get('measured_speech_sec')
        media = [
            a
            for a in ck.assets.values()
            if a['kind'] == 'dialogue_audio'
            and did in a['entity_or_shot_refs']
            and _binding_shape(a.get('actual_binding'))
        ]
        if measured is not None and (not _number(measured) or not media):
            ck.add(
                'MEASUREMENT_UNBOUND', [did], 'measured_speech_sec', 'Measured speech needs byte-bound dialogue audio'
            )


def _content_speech_capacity(ck):
    """Fully contained dialogue fits its shot budget (review only)."""
    for sid, shot in ck.shots.items():
        # Only fully contained lines can be summed without double-counting split lines.
        contained = [
            ck.dialogues[d]
            for d in shot['dialogue_refs']
            if d in ck.dialogues and ck.dialogues[d]['shot_refs'] == [sid]
        ]
        speech = sum(d['estimated_speech_sec'] for d in contained)
        if speech > shot['estimated_duration_sec'] + 1e-6:
            ck.add(
                'SPEECH_PLAN_CAPACITY',
                [sid] + [d['dialogue_id'] for d in contained],
                'estimated_speech_sec',
                {
                    'estimated_speech_sec': speech,
                    'shot_budget_sec': shot['estimated_duration_sec'],
                    'action': 'Reconsider duration, wording or performance; do not silently truncate or speed up.',
                },
                'UNCERTAIN',
            )


def _scene_references(ck, sid, scene):
    """Location, context and candidate references; True when both states resolve."""
    ck.ref(scene['location_id'], ck.entities, sid, 'location_id', 'location')
    for target in scene['context_refs']:
        ck.ref(target, ck.all_refs, sid, 'context_refs')
    for target in scene['candidate_dependencies']:
        if (
            ck.ref(target, ck.scenes, sid, 'candidate_dependencies')
            and ck.scenes[target]['reveal_position'] >= scene['reveal_position']
        ):
            ck.add(
                'CANDIDATE_DEPENDENCY_ORDER',
                [sid, target],
                'candidate_dependencies',
                'Candidate dependencies must precede this scene',
            )
    pre_ok = ck.ref(scene['pre_state'], ck.snapshots, sid, 'pre_state')
    post_ok = ck.ref(scene['post_state'], ck.snapshots, sid, 'post_state')
    return pre_ok and post_ok


def _scene_state_order(ck, sid, scene, pre, post):
    """State layer and story position, and the producer of a candidate pre-state."""
    if pre['story_layer'] != scene['story_layer'] or post['story_layer'] != scene['story_layer']:
        ck.add(
            'SCENE_STATE_LAYER',
            [sid, pre['snapshot_id'], post['snapshot_id']],
            'story_layer',
            'Scene state must use its own narrative layer',
        )
    if pre['story_position'] >= scene['story_position'] or post['story_position'] != scene['story_position']:
        ck.add(
            'SCENE_STATE_POSITION',
            [sid, pre['snapshot_id'], post['snapshot_id']],
            'story_position',
            {
                'pre': pre['story_position'],
                'scene': scene['story_position'],
                'post': post['story_position'],
                'convention': 'Pre-state precedes the scene; post-state marks this scene story position',
            },
        )
    if pre['authority'] == 'candidate_dependency':
        producers = {
            s['scene_id'] for s in ck.scenes.values() if s['post_state'] == pre['snapshot_id'] and s['scene_id'] != sid
        }
        if len(producers) != 1 or not producers.issubset(scene['candidate_dependencies']):
            ck.add(
                'CANDIDATE_PRESTATE_DEPENDENCY',
                [sid, pre['snapshot_id']] + sorted(producers),
                'candidate_dependencies',
                'A candidate pre-state needs one declared producing scene in this candidate chain',
            )


def _scene_deltas(ck, sid, scene, pre, post):
    """Each declared delta matches both snapshots; returns the targets it covers."""
    targets = set()
    for delta in scene['delta']:
        target = delta['target']
        if target in targets:
            ck.add('DUPLICATE_DELTA', [sid, target], 'delta', 'A field must have one scene-level net delta')
        targets.add(target)
        if delta['story_layer'] != scene['story_layer']:
            ck.add(
                'DELTA_LAYER',
                [sid, target],
                'delta.story_layer',
                'Delta cannot silently update another narrative layer',
            )
        for event in delta['event_refs']:
            ck.ref(event, ck.events, sid, 'delta.event_refs')
        for label, snapshot in (('before', pre), ('after', post)):
            found, value = _state_value(snapshot, target)
            if not found or value != delta[label]:
                ck.add(
                    'STATE_DELTA_MISMATCH',
                    [sid, snapshot['snapshot_id'], target.split('.')[0]] + delta['event_refs'],
                    'delta.' + label,
                    {'target': target, 'declared': delta[label], 'snapshot_value': value, 'field_present': found},
                )
    return targets


def _scene_undeclared_changes(ck, sid, pre, post, targets):
    """Shared entity fields that change without a scene delta."""
    for eid in set(pre['entity_state']) & set(post['entity_state']):
        before_fields, after_fields = pre['entity_state'][eid], post['entity_state'][eid]
        for field in set(before_fields) & set(after_fields):
            target = eid + '.' + field
            if before_fields[field] != after_fields[field] and target not in targets:
                ck.add(
                    'STATE_CHANGE_WITHOUT_DELTA',
                    [sid, eid, pre['snapshot_id'], post['snapshot_id']],
                    'delta',
                    {
                        'target': target,
                        'before': before_fields[field],
                        'after': after_fields[field],
                        'reason': 'A changed physical field shared by both snapshots needs an explicit scene delta',
                    },
                )
        if set(before_fields) != set(after_fields):
            ck.add(
                'STATE_FIELD_COVERAGE_CHANGED',
                [sid, eid],
                'entity_state',
                {
                    'added': sorted(set(after_fields) - set(before_fields)),
                    'removed': sorted(set(before_fields) - set(after_fields)),
                    'reason': 'New or omitted state fields do not establish a known before/after change',
                },
                'UNCERTAIN',
            )


def _content_scenes(ck):
    """Per-scene references, state transitions and duration budget."""
    for sid, scene in ck.scenes.items():
        if _scene_references(ck, sid, scene):
            pre, post = ck.snapshots[scene['pre_state']], ck.snapshots[scene['post_state']]
            _scene_state_order(ck, sid, scene, pre, post)
            targets = _scene_deltas(ck, sid, scene, pre, post)
            _scene_undeclared_changes(ck, sid, pre, post, targets)
        actual_sum = sum(s['estimated_duration_sec'] for s in ck.shots.values() if s['scene_id'] == sid)
        if abs(actual_sum - scene['estimated_duration_sec']) > 1e-6:
            ck.add(
                'SCENE_DURATION',
                [sid],
                'estimated_duration_sec',
                {'shot_total': actual_sum, 'scene_total': scene['estimated_duration_sec']},
            )


def _content_total(ck):
    """Planned shot total against the task target (review only)."""
    ck.total = sum(s['estimated_duration_sec'] for s in ck.shots.values())
    if abs(ck.total - ck.content['task']['target_duration_sec']) > 1e-6:
        ck.add(
            'TOTAL_DURATION_PLAN',
            [],
            'task.target_duration_sec',
            {'shot_total': ck.total, 'target': ck.content['task']['target_duration_sec']},
            'UNCERTAIN',
        )


def _snapshot_knowledge(ck, sid, snapshot, knowledge, seen_knowledge):
    """One knowledge row: holder, proposition, attitude, evidence timing and witness."""
    holder, pid = knowledge['holder_id'], knowledge['proposition_id']
    key = (holder, pid)
    if key in seen_knowledge:
        ck.add('DUPLICATE_KNOWLEDGE', [sid, holder, pid], 'knowledge', 'One attitude per holder/proposition/snapshot')
    seen_knowledge.add(key)
    if holder != 'AUDIENCE':
        ck.ref(holder, ck.entities, sid, 'knowledge.holder_id', 'character')
    ck.ref(pid, ck.propositions, sid, 'knowledge.proposition_id')
    if knowledge['attitude'] not in ATTITUDES:
        ck.add('ATTITUDE', [sid, holder, pid], 'knowledge.attitude', 'Invalid attitude')
    if knowledge['basis_kind'] not in BASIS_KINDS:
        ck.add('BASIS_KIND', [sid, holder, pid], 'knowledge.basis_kind', 'Invalid basis kind')
    for eid in knowledge['basis_event_refs']:
        if not ck.ref(eid, ck.events, sid, 'knowledge.basis_event_refs'):
            continue
        event_scene = ck.scenes.get(ck.events[eid]['scene_id'])
        if (
            event_scene
            and event_scene['story_layer'] == snapshot['story_layer']
            and event_scene['story_position'] > snapshot['story_position']
        ):
            ck.add(
                'FUTURE_EVENT_AS_EVIDENCE',
                [sid, holder, pid, eid],
                'knowledge.basis_event_refs',
                'A future event cannot be evidence already available at this snapshot',
            )
        if knowledge['basis_kind'] == 'observed' and holder != 'AUDIENCE':
            associated = {b['beat_id'] for b in ck.beats.values() if eid in b['event_refs']}
            visible = {
                c
                for sh in ck.shots.values()
                if associated.intersection(sh['beat_refs'])
                for c in sh.get('visible_characters', [])
            }
            # Visibility in a shot that also covers the event does not
            # establish who witnessed its particular instant.
            if holder not in visible or not _binding_shape(knowledge.get('observation_evidence')):
                ck.add(
                    'WITNESS_NOT_ESTABLISHED',
                    [sid, holder, pid, eid],
                    'knowledge.basis_event_refs',
                    'Declared direct observation is not established by shot visibility; inspect background, offscreen access and source evidence.',
                    'UNCERTAIN',
                )
    certainty = knowledge.get('certainty')
    if holder == 'AUDIENCE' and certainty in ('certain', 'proven') and knowledge['attitude'] != 'unknown':
        if knowledge['basis_kind'] in {'inferred', 'unknown'} or not knowledge.get('certainty_evidence'):
            ck.add(
                'AUDIENCE_CERTAINTY_UNSUPPORTED',
                [sid, holder, pid],
                'knowledge.certainty',
                'A declared certainty needs explicit evidence and semantic adjudication; author truth alone is insufficient.',
                'UNCERTAIN',
            )


def _content_snapshots(ck):
    """Snapshot authority, entity state, knowledge and foreshadow references."""
    for sid, snapshot in ck.snapshots.items():
        if snapshot['authority'] not in {'fixture_assumed', 'candidate_dependency', 'bound_revision'}:
            ck.add('SNAPSHOT_AUTHORITY', [sid], 'authority', 'Unknown authority kind')
        if snapshot['authority'] == 'bound_revision' and not all(
            ck.content['work_binding'].get(k) for k in ('work_id', 'revision_id', 'adoption_receipt')
        ):
            ck.add(
                'UNBOUND_AUTHORITY', [sid], 'authority', 'Bound revision requires explicit work and adoption provenance'
            )
        for eid, state in snapshot['entity_state'].items():
            ck.ref(eid, ck.entities, sid, 'entity_state')
            if 'custodian' in state:
                ck.ref(state['custodian'], ck.entities, sid, 'entity_state.custodian', 'character')
            if 'location_id' in state:
                ck.ref(state['location_id'], ck.entities, sid, 'entity_state.location_id', 'location')
            if 'variant_id' in state and (
                state['variant_id'] not in ck.variants or ck.variants[state['variant_id']] != eid
            ):
                ck.add(
                    'VARIANT_OWNER',
                    [sid, eid, state['variant_id']],
                    'entity_state.variant_id',
                    'Variant belongs to another or missing entity',
                )
        seen_knowledge = set()
        for knowledge in snapshot['knowledge']:
            _snapshot_knowledge(ck, sid, snapshot, knowledge, seen_knowledge)
        for f in snapshot['foreshadow']:
            for eid in f['event_refs']:
                ck.ref(eid, ck.events, sid, 'foreshadow.event_refs')


# Order is significant: later rules read what earlier rules index, and the
# report lists findings in rule order.
CONTENT_RULES = (
    _content_header,
    _content_tables,
    _content_basis,
    _content_events,
    _content_beats_assets,
    _content_shots,
    _content_coverage,
    _content_speech_capacity,
    _content_scenes,
    _content_total,
    _content_snapshots,
)


def validate_content(content):
    """Check declared identity, references, state, chronology and planning budgets.

    An actual binding is checked for shape only. Its bytes and media must be
    checked at the adoption/media boundary. PASS never promotes review_scope.
    """
    findings = _shape(content)
    if findings:
        return _report(findings)
    ck = _Check(content, findings)
    try:
        _canonical(content)
    except (ValueError, TypeError):
        ck.add('JSON_VALUE', [], '$', 'Input must contain finite JSON values')
        return _report(findings)
    for rule in CONTENT_RULES:
        rule(ck)
    return _report(
        findings,
        counts={table: len(content[table]) for table in TABLES},
        estimated_duration_sec=ck.total,
        binding_validation='SHAPE_ONLY',
        limitations=[
            'No free-text causal or character-intent adjudication',
            'No image, voice, performance or aesthetic inspection',
            'No media bytes verified; no adoption performed',
        ],
    )


def _scene_context_inputs(content, scene_id):
    """Select declared scene inputs once for assembly and impact analysis.

    Internal helper: container/reference validation remains the caller's job.
    Referenced entities are context, never proof of actual media consumption.
    """
    scene = {s['scene_id']: s for s in content['scenes']}[scene_id]
    pre = {s['snapshot_id']: s for s in content['snapshots']}[scene['pre_state']]
    selected_shots = [s for s in content['shots'] if s['scene_id'] == scene_id]
    shot_ids = {s['shot_id'] for s in selected_shots}
    selected_dialogues = [d for d in content['dialogues'] if shot_ids.intersection(d['shot_refs'])]
    asset_ids = {aid for s in selected_shots for aid in s['asset_refs']}
    selected_assets = [a for a in content['assets'] if a['asset_id'] in asset_ids]
    objects = {
        r[TABLES[table]]: r for table in ('background', 'entities', 'propositions', 'events') for r in content[table]
    }
    supported = set(objects) | {f['foreshadow_id'] for f in pre['foreshadow']}
    unsupported = [(scene_id, ref) for ref in scene['context_refs'] if ref not in supported]
    refs = set(scene['context_refs']) | set(pre['entity_state']) | {scene['location_id']}
    refs.update(c for s in selected_shots for c in s['visible_characters'])
    refs.update(d['speaker_id'] for d in selected_dialogues)
    refs.update(r for a in selected_assets for r in a['entity_or_shot_refs'])
    refs.update(v['location_id'] for v in pre['entity_state'].values() if 'location_id' in v)
    refs.update(k['proposition_id'] for k in pre['knowledge'])
    required_events = {e for k in pre['knowledge'] for e in k['basis_event_refs']}
    required_events.update(e for f in pre['foreshadow'] for e in f['event_refs'])
    required_events.update(e['event_id'] for e in content['events'] if e['scene_id'] == scene_id)
    events = {e['event_id']: e for e in content['events']}
    pending = list(refs | required_events)
    visited = set()
    while pending:
        ident = pending.pop()
        if ident in visited:
            continue
        visited.add(ident)
        obj = objects.get(ident)
        if obj is None:
            continue
        refs.add(ident)
        if ident in events:
            required_events.add(ident)
        required = []
        if isinstance(obj.get('basis'), dict) and obj['basis'].get('reference') is not None:
            required.append(obj['basis']['reference'])
        if ident in events:
            required.extend(obj['causes'])
            required.extend(obj.get('background_refs', []))
        for target in required:
            if target not in supported:
                unsupported.append((ident, target))
            elif target not in visited:
                pending.append(target)
    return {
        'refs': refs,
        'required_events': required_events,
        'unsupported': unsupported,
        'shots': selected_shots,
        'dialogues': selected_dialogues,
        'assets': selected_assets,
    }


def assemble_context(content, scene_id, budget_chars, source_sha256=None, resources=None):
    """Assemble one scene with complete hard context; never silently trim it.

    Unicode codepoints in canonical compact JSON are the budget unit, not tokens.
    A rejected payload is still returned intact for inspection, with sendable=False.
    The caller-supplied byte hash is provenance, not verified by this pure function.
    """
    validation = validate_content(content)
    if validation['status'] == 'FAIL':
        return {**validation, 'sendable': False, 'payload': None}
    findings = copy.deepcopy(validation['findings'])
    if type(budget_chars) is not int or budget_chars < 0:
        return _report(
            [_finding('CONTEXT_BUDGET', [], 'budget_chars', 'FAIL', 'Nonnegative integer required')],
            sendable=False,
            payload=None,
        )
    scenes = {s['scene_id']: s for s in content['scenes']}
    if scene_id not in scenes:
        return _report(
            [_finding('CONTEXT_SCENE', [scene_id], 'scene_id', 'FAIL', 'Unknown scene')], sendable=False, payload=None
        )
    if source_sha256 is not None and (
        not isinstance(source_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', source_sha256)
    ):
        return _report(
            [_finding('SOURCE_SHA256', [], 'source_sha256', 'FAIL', 'Expected SHA256 hex')],
            sendable=False,
            payload=None,
        )
    scene = scenes[scene_id]
    snapshots = {s['snapshot_id']: s for s in content['snapshots']}
    pre = snapshots[scene['pre_state']]
    inputs = _scene_context_inputs(content, scene_id)
    refs = inputs['refs']
    required_events = inputs['required_events']
    selected_shots = inputs['shots']
    selected_assets = inputs['assets']
    events = {e['event_id']: e for e in content['events']}
    for ident, target in inputs['unsupported']:
        findings.append(
            _finding(
                'CONTEXT_REFERENCE_UNSUPPORTED',
                [scene_id, ident, target],
                'context_refs' if ident == scene_id else 'basis.reference',
                'FAIL',
                'Required context reference is unsupported; no partially assembled context was emitted.',
            )
        )
    if any(f['result'] == 'FAIL' for f in findings):
        return _report(
            findings,
            scene_id=scene_id,
            sendable=False,
            ready_for_generation=False,
            payload=None,
            unsupported_required_refs=sorted({target for _, target in inputs['unsupported']}),
            excluded=[],
        )
    prior = [scenes[x] for x in scene['candidate_dependencies']]
    payload = {
        'task': content['task'],
        'work_binding': content['work_binding'],
        'scene': scene,
        'pre_state': pre,
        'planned_post_state': snapshots[scene['post_state']],
        'candidate_dependencies': [
            {'scene_id': s['scene_id'], 'pre_state': s['pre_state'], 'post_state': s['post_state'], 'delta': s['delta']}
            for s in prior
        ],
        'background': [x for x in content['background'] if x['background_id'] in refs],
        'entities': [x for x in content['entities'] if x['entity_id'] in refs],
        'propositions': [x for x in content['propositions'] if x['proposition_id'] in refs],
        'events': [x for x in content['events'] if x['event_id'] in required_events],
        'event_availability': [
            {
                'event_id': eid,
                'availability': 'future_authored_plan_not_current_evidence'
                if scenes[events[eid]['scene_id']]['story_layer'] == pre['story_layer']
                and scenes[events[eid]['scene_id']]['story_position'] > pre['story_position']
                else 'declared_story_context_not_verified_media',
            }
            for eid in sorted(required_events)
        ],
        'beats': [x for x in content['beats'] if x['scene_id'] == scene_id],
        'shots': selected_shots,
        'dialogues': inputs['dialogues'],
        'assets': selected_assets,
        'style_ref': content['style_ref'],
    }
    style_path = content['style_ref'].get('path')
    resources = resources if isinstance(resources, dict) else {}
    style_text = resources.get(style_path) if isinstance(style_path, str) else None
    missing_resources = []
    if not isinstance(style_text, str) or not style_text.strip():
        missing_resources.append(style_path)
        findings.append(
            _finding(
                'CONTEXT_RESOURCE_REQUIRED',
                [scene_id],
                'style_ref.path',
                'UNCERTAIN',
                'Load the referenced style mechanisms as UTF8 text before generation; a path is not the document.',
            )
        )
    else:
        payload['style_document'] = {
            'path': style_path,
            'text': style_text,
            'encoding': 'utf-8',
            'sha256': hashlib.sha256(style_text.encode('utf-8')).hexdigest(),
            'size_bytes': len(style_text.encode('utf-8')),
        }
    payload = copy.deepcopy(payload)
    encoded = _canonical(payload)
    measured = len(encoded)
    if measured > budget_chars:
        findings.append(
            _finding(
                'CONTEXT_BUDGET_EXCEEDED',
                [scene_id],
                'budget_chars',
                'FAIL',
                {
                    'required_chars': measured,
                    'budget_chars': budget_chars,
                    'excess_chars': measured - budget_chars,
                    'action': 'Increase the budget or explicitly split the scene; required context was not removed.',
                },
            )
        )
    kept = {
        r[TABLES[k]]
        for k in TABLES
        if k in payload and isinstance(payload[k], list)
        for r in payload[k]
        if TABLES[k] in r
    }
    excluded = [
        {'object_ref': r[TABLES[k]], 'reason': 'Outside this scene and its declared prerequisite closure'}
        for k in TABLES
        for r in content[k]
        if r[TABLES[k]] not in kept and r[TABLES[k]] not in {scene_id, scene['pre_state'], scene['post_state']}
    ]
    return _report(
        findings,
        schema='drama-context-receipt/0.1',
        scene_id=scene_id,
        source={
            'content_revision': content['content_revision'],
            'sha256': source_sha256,
            'sha256_kind': 'caller_supplied_file_bytes_unverified' if source_sha256 else 'not_provided',
            'canonical_content_sha256': hashlib.sha256(_canonical(content).encode('utf-8')).hexdigest(),
        },
        authority=pre['authority'],
        payload=payload,
        sendable=not findings,
        budget={
            'unit': 'unicode_codepoints_compact_sorted_json',
            'limit': budget_chars,
            'actual': measured,
            'truncated': False,
        },
        excluded=excluded,
        required_refs=sorted(kept | {scene_id, scene['pre_state'], scene['post_state']}),
        source_validation=validation['status'],
        ready_for_generation=not findings,
        needs_external_resources=missing_resources,
        generation_readiness_reason='Declared required context assembled; creative quality remains unreviewed'
        if not findings
        else 'Resolve reported context or source issues',
        external_resources=[
            {
                'path': style_path,
                'status': 'LOADED_UTF8_TEXT' if not missing_resources else 'REFERENCE_ONLY_NOT_LOADED',
                'purpose': 'Style mechanisms for creative generation',
            }
        ],
    )


def _variant_base(ck):
    """The variant is rebased on this content revision."""
    if ck.variant.get('base_content_revision') != ck.content['content_revision']:
        ck.add('VARIANT_BASE_CONFLICT', [], 'base_content_revision', 'Variant must be rebased on this content revision')


def _variant_shape(ck):
    """Edit, leaf and boundary containers; True stops before indexing them."""
    ck.edit = ck.variant.get('edit')
    ck.leaves = ck.variant.get('leaf_shots')
    ck.states = ck.variant.get('boundary_states')
    if (
        not isinstance(ck.edit, dict)
        or not isinstance(ck.leaves, list)
        or not ck.leaves
        or not isinstance(ck.states, list)
    ):
        ck.add(
            'VARIANT_SHAPE',
            [],
            'edit/leaf_shots/boundary_states',
            'Expected edit object, nonempty leaf list and boundary state list',
        )
        return True
    if not isinstance(ck.edit.get('replaces_shot_ref'), str):
        ck.add('VARIANT_SHAPE', [], 'edit.replaces_shot_ref', 'Expected source ID string')
        return True
    required = (
        'shot_id',
        'scene_id',
        'location_id',
        'story_layer',
        'boundary_state_ref',
        'estimated_duration_sec',
        'reveal_range_sec',
        'beat_refs',
        'dialogue_refs',
        'asset_refs',
    )
    for leaf in ck.leaves:
        if not isinstance(leaf, dict) or any(k not in leaf for k in required):
            ck.add('VARIANT_LEAF_SHAPE', [], 'leaf_shots', 'Missing leaf fields')
            return True
        if not all(isinstance(leaf[k], str) for k in required[:5]) or not _number(
            leaf['estimated_duration_sec'], 1e-12
        ):
            ck.add('VARIANT_LEAF_SHAPE', [], 'leaf_shots', 'Invalid leaf identifiers or duration')
            return True
        for key in ('beat_refs', 'dialogue_refs', 'asset_refs'):
            if not isinstance(leaf[key], list) or not all(isinstance(x, str) for x in leaf[key]):
                ck.add('VARIANT_LEAF_SHAPE', [], key, 'Expected string list')
                return True
    if any(
        not isinstance(s, dict)
        or not isinstance(s.get('snapshot_id'), str)
        or not isinstance(s.get('entity_state'), dict)
        for s in ck.states
    ):
        ck.add('BOUNDARY_SHAPE', [], 'boundary_states', 'Expected identified state objects')
        return True


def _variant_source(ck):
    """Source shot, single counting, leaf IDs and boundary IDs."""
    shots = {s['shot_id']: s for s in ck.content['shots']}
    ck.source = shots.get(ck.edit.get('replaces_shot_ref'))
    if ck.source is None:
        ck.add('VARIANT_SOURCE', [], 'edit.replaces_shot_ref', 'Missing source shot')
        return True
    ck.source_id = ck.source['shot_id']
    ck.scene = next(s for s in ck.content['scenes'] if s['scene_id'] == ck.source['scene_id'])
    if (
        ck.edit.get('composition') != 'replace_with_leaf_shots'
        or ck.edit.get('count_source_group_duration') is not False
        or ck.edit.get('source_group_id') != ck.source_id
    ):
        ck.add(
            'VARIANT_DOUBLE_COUNT',
            [ck.source_id],
            'edit',
            'Replace source with leaves; never count the source group again',
        )
    ck.leaf_ids = [s['shot_id'] for s in ck.leaves]
    if len(set(ck.leaf_ids)) != len(ck.leaf_ids) or set(ck.leaf_ids) & set(shots):
        ck.add(
            'VARIANT_DUPLICATE_ID',
            ck.leaf_ids,
            'leaf_shots.shot_id',
            'Leaf IDs must be unique and separate from source IDs',
        )
    ck.boundary = {s['snapshot_id']: s for s in ck.states}
    if len(ck.boundary) != len(ck.states):
        ck.add('BOUNDARY_DUPLICATE', [], 'boundary_states', 'Duplicate boundary ID')


def _variant_extensions(ck):
    """New beats, events and assets carry distinct, globally new IDs."""
    ck.new_beats = ck.variant.get('new_beats', [])
    ck.new_events = ck.variant.get('new_events', [])
    ck.new_assets = ck.variant.get('new_assets', [])
    for key, rows, id_key in (
        ('new_beats', ck.new_beats, 'beat_id'),
        ('new_events', ck.new_events, 'event_id'),
        ('new_assets', ck.new_assets, 'asset_id'),
    ):
        if not isinstance(rows, list) or any(
            not isinstance(x, dict) or not isinstance(x.get(id_key), str) for x in rows
        ):
            ck.add('VARIANT_EXTENSION_SHAPE', [], key, 'Expected identified objects')
            return True
        known = {
            x[id_key] for x in ck.content[{'new_beats': 'beats', 'new_events': 'events', 'new_assets': 'assets'}[key]]
        }
        added = [x[id_key] for x in rows]
        if len(set(added)) != len(added) or set(added) & known:
            ck.add('VARIANT_DUPLICATE_ID', added, key, 'New IDs overlap or repeat')
    global_base_ids = {row[id_key] for table, id_key in TABLES.items() for row in ck.content[table]}
    global_base_ids.update(v['variant_id'] for e in ck.content['entities'] for v in e['variants'])
    global_base_ids.update(f['foreshadow_id'] for s in ck.content['snapshots'] for f in s['foreshadow'])
    extension_ids = (
        ck.leaf_ids
        + [s['snapshot_id'] for s in ck.states]
        + [b['beat_id'] for b in ck.new_beats]
        + [e['event_id'] for e in ck.new_events]
        + [a['asset_id'] for a in ck.new_assets]
    )
    if len(set(extension_ids)) != len(extension_ids) or global_base_ids.intersection(extension_ids):
        ck.add(
            'VARIANT_GLOBAL_ID_COLLISION',
            sorted(set(extension_ids)),
            'variant',
            'Every new leaf, boundary, beat, event and asset needs a globally distinct stable ID',
        )
    ck.global_refs = global_base_ids | set(extension_ids)


def _variant_new_events(ck):
    """New beats and events stay in the source scene, declare a basis and add no cycle."""
    for beat in ck.new_beats:
        if not isinstance(beat.get('event_refs'), list) or not all(isinstance(x, str) for x in beat['event_refs']):
            ck.add('VARIANT_EXTENSION_SHAPE', [beat['beat_id']], 'event_refs', 'Expected event ID list')
            return True
        if beat.get('scene_id') != ck.source['scene_id']:
            ck.add(
                'VARIANT_SCENE',
                [beat['beat_id'], str(beat.get('scene_id'))],
                'new_beats.scene_id',
                'New local-insert beat must belong to the source scene',
            )
    for event in ck.new_events:
        eid = event['event_id']
        causes = event.get('causes', [])
        if not isinstance(causes, list) or not all(isinstance(x, str) for x in causes):
            ck.add('VARIANT_EXTENSION_SHAPE', [eid], 'new_events.causes', 'Expected event ID list')
            return True
        if event.get('scene_id') != ck.source['scene_id']:
            ck.add(
                'VARIANT_SCENE',
                [eid, str(event.get('scene_id'))],
                'new_events.scene_id',
                'New local-insert event must belong to the source scene',
            )
        basis = event.get('basis')
        if not isinstance(basis, dict) or basis.get('kind') not in BASIS_KINDS:
            ck.add(
                'BASIS_KIND',
                [eid],
                'new_events.basis',
                'New event needs explicit authored/observed/inferred/unknown basis',
            )
        elif basis.get('reference') is not None:
            value = basis['reference']
            if not isinstance(value, str) or value not in ck.global_refs:
                ck.add(
                    'DANGLING_REFERENCE', [eid, str(value)], 'new_events.basis.reference', 'Unresolved new event source'
                )
        if not isinstance(event.get('story_layer'), str) or not event['story_layer']:
            ck.add(
                'VARIANT_EXTENSION_SHAPE', [eid], 'new_events.story_layer', 'New event must declare its narrative layer'
            )
    combined_events = {e['event_id']: e for e in ck.content['events'] + ck.new_events}
    for event in ck.new_events:
        for cause in event.get('causes', []):
            if cause not in combined_events:
                ck.add('DANGLING_REFERENCE', [event['event_id'], cause], 'new_events.causes', 'Unresolved causal event')
    cycle = _causal_cycle(combined_events)
    if cycle:
        ck.add('CAUSAL_CYCLE', cycle, 'new_events.causes', 'Causal dependency cycle')


def _variant_new_assets(ck):
    """New assets declare a known status and matching binding."""
    for asset in ck.new_assets:
        status = asset.get('status')
        binding = asset.get('actual_binding')
        if status not in ('planned', 'reference_available', 'take_candidate', 'selected') or (
            status != 'planned' and not _binding_shape(binding)
        ):
            ck.add(
                'ASSET_BINDING_REQUIRED',
                [asset['asset_id']],
                'actual_binding',
                'Actual asset requires byte binding; unknown status rejected',
            )
        if status == 'planned' and binding is not None:
            ck.add(
                'PLANNED_BINDING', [asset['asset_id']], 'actual_binding', 'Planned asset cannot claim actual binding'
            )


def _variant_leaves(ck):
    """Leaf scene, location, references, boundary layer and measured duration."""
    beat_ids = {b['beat_id'] for b in ck.content['beats'] + ck.new_beats}
    asset_ids = {a['asset_id'] for a in ck.content['assets'] + ck.new_assets}
    ck.event_ids = {e['event_id'] for e in ck.content['events'] + ck.new_events}
    dialogue_ids = {d['dialogue_id'] for d in ck.content['dialogues']}
    locations = {e['entity_id'] for e in ck.content['entities'] if e['kind'] == 'location'}
    for leaf in ck.leaves:
        lid = leaf['shot_id']
        state = ck.boundary.get(leaf['boundary_state_ref'])
        if leaf['scene_id'] != ck.source['scene_id']:
            ck.add('VARIANT_SCENE', [lid], 'scene_id', 'A local replacement stays in its source scene')
        if leaf['location_id'] not in locations:
            ck.add('DANGLING_REFERENCE', [lid, leaf['location_id']], 'location_id', 'Unknown location')
        for key, pool in (('beat_refs', beat_ids), ('asset_refs', asset_ids), ('dialogue_refs', dialogue_ids)):
            for ref in leaf[key]:
                if ref not in pool:
                    ck.add('DANGLING_REFERENCE', [lid, ref], key, 'Unresolved variant reference')
        if (
            state is None
            or state.get('story_layer') != leaf['story_layer']
            or state.get('story_position') != leaf.get('story_position')
        ):
            ck.add(
                'BOUNDARY_LAYER',
                [lid, leaf['boundary_state_ref']],
                'boundary_state_ref',
                'Boundary must describe the leaf temporal layer and position',
            )
        if leaf.get('actual_duration_sec') is not None and (
            not _binding_shape(leaf.get('actual_binding')) or not _number(leaf.get('actual_duration_sec'), 1e-12)
        ):
            ck.add('MEASUREMENT_UNBOUND', [lid], 'actual_duration_sec', 'No actual leaf media binding')


def _variant_boundaries(ck):
    """Partial boundary states reference known entities of the right kind."""
    for state in ck.states:
        if state.get('state_scope') != 'partial':
            ck.add(
                'BOUNDARY_SCOPE',
                [state['snapshot_id']],
                'state_scope',
                'This local-insert contract supports explicitly partial boundaries only',
            )
        entity_map = {e['entity_id']: e for e in ck.content['entities']}
        variant_owners = {v['variant_id']: e['entity_id'] for e in ck.content['entities'] for v in e['variants']}
        for eid, fields in state['entity_state'].items():
            if eid not in entity_map:
                ck.add('DANGLING_REFERENCE', [state['snapshot_id'], eid], 'entity_state', 'Unknown entity')
            if not isinstance(fields, dict):
                ck.add('BOUNDARY_SHAPE', [state['snapshot_id'], eid], 'entity_state', 'Expected object fields')
                continue
            for field, kind in (('custodian', 'character'), ('location_id', 'location')):
                if field in fields:
                    value = fields[field]
                    if not isinstance(value, str) or value not in entity_map or entity_map[value]['kind'] != kind:
                        ck.add(
                            'BOUNDARY_ENTITY_REFERENCE',
                            [state['snapshot_id'], eid, str(value)],
                            'entity_state.' + field,
                            'Boundary references must resolve to the declared entity kind',
                        )
            if 'variant_id' in fields:
                value = fields['variant_id']
                if not isinstance(value, str) or variant_owners.get(value) != eid:
                    ck.add(
                        'VARIANT_OWNER',
                        [state['snapshot_id'], eid, str(value)],
                        'entity_state.variant_id',
                        'Boundary variant must belong to this entity',
                    )


def _variant_ranges(ck):
    """Contiguous leaf ranges that keep the source range, duration and count."""
    ranges = [s['reveal_range_sec'] for s in ck.leaves]
    valid_ranges = all(isinstance(x, list) and len(x) == 2 and all(_number(y) for y in x) for x in ranges)
    if not valid_ranges:
        ck.add('VARIANT_RANGE', ck.leaf_ids, 'reveal_range_sec', 'Expected finite range pairs')
    else:
        for leaf, rng in zip(ck.leaves, ranges, strict=True):
            if abs(rng[1] - rng[0] - leaf['estimated_duration_sec']) > 1e-6:
                ck.add('VARIANT_RANGE', [leaf['shot_id']], 'reveal_range_sec', 'Range and duration differ')
        if any(abs(a[1] - b[0]) > 1e-6 for a, b in zip(ranges, ranges[1:], strict=False)):
            ck.add('VARIANT_RANGE', ck.leaf_ids, 'reveal_range_sec', 'Leaves must be contiguous')
        if ck.source.get('planned_range_sec') and [ranges[0][0], ranges[-1][1]] != ck.source['planned_range_sec']:
            ck.add('VARIANT_RANGE', [ck.source_id], 'reveal_range_sec', 'Replacement must preserve source range')
    ck.duration = sum(s['estimated_duration_sec'] for s in ck.leaves)
    if abs(ck.duration - ck.source['estimated_duration_sec']) > 1e-6:
        ck.add(
            'VARIANT_DURATION',
            [ck.source_id],
            'leaf_shots',
            'Replacement changes source duration; explicit broader pacing revision required',
        )
    ck.active_count = len(ck.content['shots']) - 1 + len(ck.leaves)
    if ck.edit.get('active_leaf_count') != ck.active_count:
        ck.add(
            'VARIANT_LEAF_COUNT',
            [ck.source_id],
            'edit.active_leaf_count',
            {'actual': ck.active_count, 'declared': ck.edit.get('active_leaf_count')},
        )


def _variant_current_base(ck):
    """Current-layer leaves agree with the main pre-state plus fully prior deltas."""
    ck.main_layer = ck.source.get('story_layer', ck.scene['story_layer'])
    ck.current_leaves = [l for l in ck.leaves if l['story_layer'] == ck.main_layer]
    # Cross-check unchanged/current fields against the main plan. A field whose
    # changing event spans the source shot is intentionally not inferred from
    # prose. A later explicit handoff, however, cannot have occurred already.
    pre = next(s for s in ck.content['snapshots'] if s['snapshot_id'] == ck.scene['pre_state'])
    source_index = next(i for i, s in enumerate(ck.content['shots']) if s['shot_id'] == ck.source_id)
    event_positions = {}
    for event in ck.content['events']:
        event_beats = {b['beat_id'] for b in ck.content['beats'] if event['event_id'] in b['event_refs']}
        event_positions[event['event_id']] = [
            i for i, s in enumerate(ck.content['shots']) if event_beats.intersection(s['beat_refs'])
        ]
    for leaf in ck.current_leaves:
        state = ck.boundary.get(leaf['boundary_state_ref'], {})
        for eid, fields in state.get('entity_state', {}).items():
            if not isinstance(fields, dict):
                continue
            for field, value in fields.items():
                target = eid + '.' + field
                found, expected = _state_value(pre, target)
                ambiguous = False
                for delta in ck.scene['delta']:
                    if delta['target'] != target:
                        continue
                    positions = [p for e in delta['event_refs'] for p in event_positions.get(e, [])]
                    if not positions or min(positions) <= source_index <= max(positions):
                        ambiguous = True
                    elif max(positions) < source_index:
                        expected = delta['after']
                        found = True
                if found and not ambiguous and value != expected:
                    ck.add(
                        'BOUNDARY_CURRENT_BASE_MISMATCH',
                        [leaf['shot_id'], eid],
                        'boundary_state_ref',
                        {
                            'target': target,
                            'expected': expected,
                            'declared': value,
                            'basis': 'Main pre-state plus only fully prior declared events',
                        },
                    )


def _variant_recall(ck):
    """Recalled material cannot write present physical state."""
    # A no-present-delta insert must return to the same named partial state.
    if ck.current_leaves:
        before = ck.boundary.get(ck.current_leaves[0]['boundary_state_ref'], {}).get('entity_state', {})
        for leaf in ck.current_leaves[1:]:
            after = ck.boundary.get(leaf['boundary_state_ref'], {}).get('entity_state', {})
            if after != before:
                ck.add(
                    'RECALL_CONTAMINATES_CURRENT_STATE',
                    [leaf['shot_id']] + sorted(set(before) | set(after)),
                    'boundary_state_ref',
                    'Returning from another narrative layer cannot change present physical state without an explicit present event',
                )
    for event in ck.new_events:
        if event.get('story_layer') != ck.main_layer and event.get('current_physical_delta'):
            ck.add(
                'RECALL_CONTAMINATES_CURRENT_STATE',
                [event['event_id']],
                'current_physical_delta',
                'A recalled event cannot write present physical state',
            )


def _variant_beats(ck):
    """New beat references and required-beat coverage after replacement."""
    for beat in ck.new_beats:
        for ref in beat.get('event_refs', []):
            if ref not in ck.event_ids:
                ck.add('DANGLING_REFERENCE', [beat['beat_id'], ref], 'event_refs', 'Unknown event')
        if beat.get('required') and not any(beat['beat_id'] in l['beat_refs'] for l in ck.leaves):
            ck.add('REQUIRED_BEAT_UNCOVERED', [beat['beat_id']], 'beat_refs', 'New required beat has no leaf')
    active_beats = {b for s in ck.content['shots'] if s['shot_id'] != ck.source_id for b in s['beat_refs']} | {
        b for s in ck.leaves for b in s['beat_refs']
    }
    for beat in ck.content['beats']:
        if beat['required'] and beat['beat_id'] not in active_beats:
            ck.add('REQUIRED_BEAT_UNCOVERED', [beat['beat_id']], 'beat_refs', 'Replacement removed required beat')


def _variant_dialogues(ck):
    """Every source line is rebound exactly once and fits its leaf."""
    rebindings = ck.variant.get('dialogue_rebindings', [])
    if not isinstance(rebindings, list) or any(not isinstance(r, dict) for r in rebindings):
        ck.add('DIALOGUE_REBINDING_SHAPE', [], 'dialogue_rebindings', 'Expected objects')
        return True
    dialogues = {d['dialogue_id']: d for d in ck.content['dialogues']}
    seen = set()
    for rebinding in rebindings:
        did = rebinding.get('dialogue_id')
        if not isinstance(did, str):
            ck.add('DIALOGUE_REBINDING_SHAPE', [], 'dialogue_id', 'Expected string')
            continue
        d = dialogues.get(did)
        if did in seen or d is None:
            ck.add('DIALOGUE_REBINDING_ID', [did], 'dialogue_id', 'Duplicate or unknown dialogue')
            continue
        seen.add(did)
        target_shots = [l['shot_id'] for l in ck.leaves if did in l['dialogue_refs']]
        if (
            rebinding.get('from_shot_refs') != [ck.source_id]
            or rebinding.get('to_shot_refs') != target_shots
            or not target_shots
        ):
            ck.add(
                'DIALOGUE_REBINDING_TARGET',
                [did],
                'to_shot_refs',
                'Rebinding must replace the parent and exactly match leaf dialogue references',
            )
        if rebinding.get('speaker_id') != d['speaker_id'] or rebinding.get('text_unchanged') is not True:
            ck.add(
                'DIALOGUE_IDENTITY_CHANGED',
                [did],
                'speaker_id/text_unchanged',
                'This local insert preserves dialogue and voice owner',
            )
    expected = set(ck.source['dialogue_refs'])
    if seen != expected or {did for l in ck.leaves for did in l['dialogue_refs']} != expected:
        ck.add(
            'DIALOGUE_REBINDING_COVERAGE',
            [ck.source_id],
            'dialogue_rebindings',
            'Every source dialogue must be rebound exactly; no undeclared new line',
        )
    for leaf in ck.leaves:
        speech = sum(dialogues[d]['estimated_speech_sec'] for d in leaf['dialogue_refs'] if d in dialogues)
        if speech > leaf['estimated_duration_sec'] + 1e-6:
            ck.add(
                'SPEECH_PLAN_CAPACITY',
                [leaf['shot_id']],
                'estimated_speech_sec',
                {'speech': speech, 'budget': leaf['estimated_duration_sec']},
                'UNCERTAIN',
            )


# Order is significant as for CONTENT_RULES. A rule returns True when the
# variant is too malformed for later rules; the report then stops there.
VARIANT_RULES = (
    _variant_base,
    _variant_shape,
    _variant_source,
    _variant_extensions,
    _variant_new_events,
    _variant_new_assets,
    _variant_leaves,
    _variant_boundaries,
    _variant_ranges,
    _variant_current_base,
    _variant_recall,
    _variant_beats,
    _variant_dialogues,
)


def validate_variant(content, variant):
    """Validate a local leaf replacement without rewriting the current world."""
    base = validate_content(content)
    if base['status'] == 'FAIL':
        return base
    findings = copy.deepcopy(base['findings'])
    if (
        not isinstance(variant, dict)
        or not isinstance(variant.get('schema'), str)
        or variant.get('schema') not in VARIANT_SCHEMAS
    ):
        return _report([_finding('VARIANT_SCHEMA', [], 'schema', 'FAIL', 'Unsupported variant schema')])
    ck = _Check(content, findings, variant=variant)
    for rule in VARIANT_RULES:
        if rule(ck):
            return _report(findings)
    return _report(
        findings,
        active_leaf_count=ck.active_count,
        estimated_duration_sec=base['estimated_duration_sec'] - ck.source['estimated_duration_sec'] + ck.duration,
        source_group_counted=False,
        state_coverage='NAMED_PARTIAL_FIELDS_ONLY',
        content_revision=content['content_revision'],
    )
