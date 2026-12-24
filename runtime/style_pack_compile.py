#!/usr/bin/env python3
"""style-pack-compile v0 (architecture v2 R1.10): style pack + material profile + edit map -> style-plan/1.

Covers the packaging layer of docs/multi-style/06-pack-assembly.md section 4: steps 1 (resolve
facets), 3 (remap signals to output time), 4 (match binding rules), 5 (schedule by priority and
density), 6 (solve placement) and the caption bookkeeping of step 7. Deterministic: the same inputs
give byte-identical plans (`dumps`), and `stale` names every input that changed since.

Not here, and recorded instead of guessed:
  - the method facet (step 2) runs upstream; its result arrives as the edit map, the kept source
    ranges in output order, each with its source's digest (`edit_map_from_document` reads one from a Work document);
  - rhythm, caption-style, look and sound facets are not built in stage 1: each is a `degrades`
    entry, and the plan carries no grade layers, captions or sound events for them;
  - the plan is not applied: rendering each event (`render_jobs`, component_render alpha=True),
    compositing (visual-layer-render) and proposing the result through the write channel come after.

v0 rules, all from the packs in styles/packs/:
  - `where` supports `length_chars <op> N`, `part_of(<type>)` and `not part_of(<type>)`, joined by
    `and`; anything else refuses the pack (PACK_RULE_UNSUPPORTED) before compiling;
  - props map `$signal.text`, `$signal.fields.<name>`, `$group.spec_pairs` and `$group.position`
    (the spec pairs between the same chapter boundaries, ordered by fields.index); a reference to a
    missing field leaves the prop to its default;
  - at most one component on screen at a time; `min_gap_ms` is measured start to start between events
    of the same rule; with exit `on-topic-change` or `next-trigger` an event ends where the next
    trigger of its rule begins, so a table lighting its next row hands over without overlapping;
  - `<slot>-opposite` means the side away from the face; rules that avoid the face and have no
    face boxes (none in the profile, or the canvas reframes the source) may use full-screen slots only.
"""

import copy
import hashlib
import json
import re
from fractions import Fraction
from pathlib import Path

import component_render as cr
from design_tokens import ROOT, TokenError, load_design_system, resolve

SCHEMA = 'style-plan/1'
UNBUILT = {
    'rhythm': '节奏刻面未建：不调整剪辑节奏',
    'caption_style': '字幕刻面未建：只记录强调词与让位区间，不出字幕轨',
    'look': '影调刻面未建：不生成调色层',
    'sound': '声音刻面未建：不放音效与音乐',
}
WHERE = re.compile(r'^(?:length_chars\s*(<=|<|>=|>|==)\s*(\d+)|(not\s+)?part_of\((\w+)\))$')
MAX_CONCURRENT = 1


class PackError(Exception):
    @property
    def code(self):
        return str(self).split(':')[0]


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _sha(value):
    return hashlib.sha256((value if isinstance(value, bytes) else _canonical(value).encode('utf-8'))).hexdigest()


def dumps(plan):
    return _canonical(plan) + '\n'


# ---------------------------------------------------------------- packs and facets


def load_pack(ref, root=ROOT):
    """styles/packs/<id>.json, with `extends` merged: facets by key (the skin wins), rules, checks and
    slots from the skin when it has them. Returns (merged pack, {ref: sha256 of each file read})."""
    pack, digests = _merged(ref, root)
    if pack.get('abstract'):
        raise PackError('PACK_ABSTRACT: ' + pack['id'] + ' is a base pack; compile a pack that extends it')
    for rule in pack.get('binding_rules', []):
        for clause in _clauses(rule['on'].get('where', '')):
            if not WHERE.match(clause):
                raise PackError(f'PACK_RULE_UNSUPPORTED: {rule["id"]}: where "{clause}"')
        if rule['do']['component'] not in pack['facets'].get('components', []):
            raise PackError(f'PACK_RULE_COMPONENT: {rule["id"]} uses {rule["do"]["component"]}, not in the pack')
    return pack, digests


def _merged(ref, root):
    match = re.fullmatch(r'([a-z0-9-]+)(?:@([0-9.]+))?', ref)
    if not match:
        raise PackError('PACK_REF_INVALID: ' + str(ref))
    path = Path(root) / 'styles' / 'packs' / (match.group(1) + '.json')
    if not path.is_file():
        raise PackError('PACK_UNKNOWN: ' + match.group(1))
    pack = json.loads(path.read_text(encoding='utf-8'))
    if match.group(2) and pack.get('version') != match.group(2):
        raise PackError(f'PACK_VERSION: {match.group(1)} is {pack.get("version")}, asked {match.group(2)}')
    digests = {f'{pack["id"]}@{pack["version"]}': _sha(pack)}
    if pack.get('extends'):
        parent, parent_digests = _merged(pack['extends'], root)
        digests.update(parent_digests)
        merged = copy.deepcopy(parent)
        merged.update({k: v for k, v in pack.items() if k != 'facets'})
        merged['facets'] = {**parent.get('facets', {}), **pack.get('facets', {})}
        merged['checks'] = sorted(set(parent.get('checks', [])) | set(pack.get('checks', [])))
        if not pack.get('abstract'):
            merged.pop('abstract', None)
        pack = merged
    return pack, digests


def _clauses(where):
    return [c.strip() for c in re.split(r'\s+and\s+', where.strip())] if where.strip() else []


def _component_digest(ref, root):
    facet, template = cr.load_component(ref, root)
    return facet, _sha(_canonical(facet).encode('utf-8') + b'\0' + template.read_bytes())


# ---------------------------------------------------------------- edit map


def edit_map_from_document(document):
    """Kept source ranges in output order from a Work document: clips play back to back. Each range names the
    digest of the media it cuts from, so a plan compiled for other bytes under the same source id is stale.
    With the Work's frame rate, each clip lasts a whole number of output frames, rounded as the renderer rounds
    it (editing_runtime.normalize_plan), so output positions follow the rendered picture."""
    sources = document['plan'].get('sources', {})
    fps = Fraction(str(document['plan']['fps'])) if document['plan'].get('fps') is not None else None
    out, cursor = [], Fraction(0)
    for clip in document['plan']['clips']:
        start, end = Fraction(str(clip['start'])), Fraction(str(clip['end']))
        out.append(
            {
                'source_id': clip['source_id'],
                'source_sha256': sources.get(clip['source_id'], {}).get('sha256'),
                'source_range_ms': [round(start * 1000), round(end * 1000)],
                'output_start_ms': round(cursor * 1000),
            }
        )
        cursor += (end - start) if fps is None else Fraction(round((end - start) * fps)) / fps
    return out


def source_mismatches(profile, edit_map):
    """Source ids the profile describes as other bytes than the edit map cuts from. Signals are placed by source id
    and time, so a profile of another recording under the same id (E6 names every source talk) would put that
    recording's claims on this footage. Compared only where both sides know the byte hash."""
    known = {s.get('source_id'): (s.get('identity') or {}).get('sha256') for s in profile.get('sources', [])}
    return sorted(
        {
            seg['source_id']
            for seg in edit_map
            if known.get(seg['source_id'])
            and seg.get('source_sha256')
            and seg['source_sha256'] != known[seg['source_id']]
        }
    )


def _remap(signal, edit_map):
    """(output range, None) or (None, reason). A signal must lie inside one kept range."""
    evidence = signal.get('evidence', {})
    span = evidence.get('source_range_ms')
    if not span:
        return None, 'SIGNAL_NO_RANGE'
    a, b = span
    touched = False
    for seg in edit_map:
        if seg['source_id'] != evidence.get('source_id'):
            continue
        s0, s1 = seg['source_range_ms']
        if s0 <= a and b <= s1:
            return [seg['output_start_ms'] + a - s0, seg['output_start_ms'] + b - s0], None
        touched = touched or (a < s1 and s0 < b)
    return None, 'SIGNAL_CROSSES_CUT' if touched else 'SIGNAL_CUT'


# ---------------------------------------------------------------- matching


def _length(text):
    return len(re.sub(r'\s', '', text or ''))


def _overlaps(one, two):
    return one[0] < two[1] and two[0] < one[1]


def _where_ok(rule, signal, signals):
    for clause in _clauses(rule['on'].get('where', '')):
        m = WHERE.match(clause)
        if m.group(1):
            n, op = int(m.group(2)), m.group(1)
            value = _length(signal.get('text'))
            if not {'<=': value <= n, '<': value < n, '>=': value >= n, '>': value > n, '==': value == n}[op]:
                return False
        else:
            span = signal['evidence'].get('source_range_ms', [0, 0])
            inside = any(
                s['type'] == m.group(4)
                and s['id'] != signal['id']
                and s['evidence'].get('source_id') == signal['evidence'].get('source_id')
                and _overlaps(span, s['evidence'].get('source_range_ms', [0, 0]))
                for s in signals
            )
            if inside == bool(m.group(3)):
                return False
    return True


def _groups(signals):
    """chapter index for each signal id: signals before the first chapter boundary are chapter 0."""
    bounds = sorted(
        s['evidence']['source_range_ms'][0]
        for s in signals
        if s['type'] == 'chapter_boundary' and s['evidence'].get('source_range_ms')
    )
    return {s['id']: sum(1 for b in bounds if b <= s['evidence'].get('source_range_ms', [0])[0]) for s in signals}


def _resolve_props(template, signal, group_pairs):
    def lookup(value):
        if isinstance(value, dict):
            return {k: v for k, v in ((k, lookup(v)) for k, v in value.items()) if v is not None}
        if isinstance(value, list):
            return [lookup(v) for v in value]
        if not (isinstance(value, str) and value.startswith('$')):
            return value
        if value == '$group.spec_pairs':
            return [
                {k: str(p['fields'][k]) for k in ('label', 'value', 'unit') if p.get('fields', {}).get(k) is not None}
                for p in group_pairs
            ]
        if value == '$group.position':
            ids = [p['id'] for p in group_pairs]
            return ids.index(signal['id']) if signal['id'] in ids else None
        if value.startswith('$signal.'):
            node = signal
            for part in value[len('$signal.') :].split('.'):
                node = node.get(part) if isinstance(node, dict) else None
            return str(node) if isinstance(node, (int, float)) and not isinstance(node, bool) else node
        raise PackError('PACK_PROP_REFERENCE: ' + value)

    return lookup(template)


# ---------------------------------------------------------------- placement


def _intersects(r1, r2):
    return r1[0] < r2[0] + r2[2] and r2[0] < r1[0] + r1[2] and r1[1] < r2[1] + r2[3] and r2[1] < r1[1] + r1[3]


def face_boxes(profile, width, height):
    """Face boxes scaled to the canvas, or None when there are none or the canvas reframes the source."""
    sources = {s['source_id']: s.get('spec', {}) for s in profile.get('sources', [])}
    boxes = []
    for track in profile.get('visual', {}).get('subject_tracks', []):
        if track.get('kind') != 'face':
            continue
        spec = sources.get(track.get('source_id'), {})
        if not spec.get('width') or Fraction(spec['width'], spec['height']) != Fraction(width, height):
            return None
        k = Fraction(width, spec['width'])
        boxes += [
            [round(b['x'] * k), round(b['y'] * k), round(b['width'] * k), round(b['height'] * k)]
            for b in track['boxes']
        ]
    return boxes or None


def _slot_order(prefer, faces, width):
    order = []
    for name in prefer:
        if name.endswith('-opposite'):
            stem = name[: -len('-opposite')]
            if faces:
                centre = sum(x + w / 2 for x, _, w, _ in faces) / len(faces)
                order += [stem + ('-right' if centre < width / 2 else '-left')]
            else:
                order += [stem + '-right', stem + '-left']
        else:
            order.append(name)
    return list(dict.fromkeys(order))


# ---------------------------------------------------------------- compile


def compile_pack(pack_ref, profile, edit_map, width, height, work=None, caption_band=None, root=ROOT):
    """Compile one pack for one canvas. Returns style-plan/1. Refuses (PackError) on a bad pack,
    unresolvable facets or a component the design system cannot show; event-level problems become
    FALLBACK or DROPPED events with a reason, never silent omissions."""
    pack, pack_digests = load_pack(pack_ref, root)
    facets = pack['facets']
    try:
        tokens = resolve(load_design_system(facets['design_system'], root), width, height)
    except TokenError as exc:
        raise PackError(str(exc)) from exc
    digests = dict(pack_digests)
    digests[facets['design_system']] = tokens['design_system']['sha256']
    components = {}
    for ref in facets.get('components', []):
        try:
            facet, digest = _component_digest(ref, root)
        except cr.ComponentError as exc:
            raise PackError(str(exc)) from exc
        motion = facet['body'].get('motion')
        if motion and tokens['motion']['allowed'] and motion not in tokens['motion']['allowed']:
            raise PackError(
                f'MOTION_NOT_ALLOWED: {ref} uses {motion}; {tokens["design_system"]["id"]} allows '
                f'{tokens["motion"]["allowed"]}'
            )
        components[ref], digests[ref] = facet, digest
    degrades = [
        {'facet': kind, 'missing': facets[kind], 'fallback': UNBUILT[kind]}
        for kind in sorted(UNBUILT)
        if facets.get(kind)
    ]
    mismatched = source_mismatches(profile, edit_map)
    if mismatched:
        raise PackError(
            'PROFILE_SOURCE_MISMATCH: ' + ', '.join(mismatched) + ': the profile describes other bytes '
            'than the Work cuts from; build the profile again from this media'
        )
    signals = sorted(profile.get('signals', []), key=lambda s: s['id'])
    timeline = {}
    for signal in signals:
        timeline[signal['id']] = _remap(signal, edit_map)
    total_ms = max(
        [seg['output_start_ms'] + seg['source_range_ms'][1] - seg['source_range_ms'][0] for seg in edit_map] or [0]
    )
    chapters = _groups(signals)
    boundaries = sorted(r[0] for sid, (r, _) in timeline.items() if r and _type(signals, sid) == 'chapter_boundary')
    faces = face_boxes(profile, width, height)
    if faces is None and any('face' in r.get('placement', {}).get('avoid', []) for r in pack.get('binding_rules', [])):
        degrades.append(
            {
                'facet': 'placement',
                'missing': 'face boxes for this canvas',
                'fallback': 'rules that avoid the face use full-screen slots only',
            }
        )
    if caption_band is None and any(
        'caption-band' in r.get('placement', {}).get('avoid', []) for r in pack.get('binding_rules', [])
    ):
        degrades.append(
            {
                'facet': 'placement',
                'missing': 'caption band',
                'fallback': 'caption-band avoidance not checked; declare caption_band to check it',
            }
        )
    enter_ms, exit_ms = round(tokens['motion']['enter_s'] * 1000), round(tokens['motion']['exit_s'] * 1000)
    max_hold = round(tokens['motion']['max_hold_s'] * 1000) or None

    candidates, voided = [], []
    for rule in pack.get('binding_rules', []):
        component = components[rule['do']['component']]
        for signal in signals:
            if signal['type'] != rule['on']['signal'] or signal.get('confidence', 0) < rule['on'].get(
                'min_confidence', 0
            ):
                continue
            if not _where_ok(rule, signal, signals):
                continue
            out, why = timeline[signal['id']]
            if out is None:
                voided.append({'rule_id': rule['id'], 'signal_id': signal['id'], 'reason': why})
                continue
            pairs = sorted(
                (
                    s
                    for s in signals
                    if s['type'] == 'spec_pair'
                    and chapters[s['id']] == chapters[signal['id']]
                    and timeline[s['id']][0] is not None
                    and s.get('confidence', 0) >= rule['on'].get('min_confidence', 0)
                ),
                key=lambda s: (s.get('fields', {}).get('index', 0), s['id']),
            )
            props = _resolve_props(rule['do'].get('props', {}), signal, pairs)
            timing = rule.get('timing', {})
            lead = timing.get('lead_ms', 0)
            start = max(0, out[0] - lead)
            exit_kind = timing.get('exit', 'end-of-sentence')
            # the next trigger of this rule takes over where it starts, so a table can light its next row; the next
            # one in output time, since signal ids need not be chronological (an edit map can reorder them)
            later = [
                timeline[s['id']][0][0]
                for s in signals
                if s['type'] == signal['type'] and timeline[s['id']][0] and timeline[s['id']][0][0] > out[0]
            ]
            following = min(later) - lead if later else None
            if exit_kind == 'on-topic-change':
                until = min([b for b in boundaries if b > out[1]][:1] + ([following] if following else []) + [total_ms])
                hold = until - start - enter_ms - exit_ms
            elif exit_kind == 'next-trigger':
                hold = (following if following else out[1] + exit_ms) - start - enter_ms - exit_ms
            else:
                hold = out[1] - start - enter_ms
            min_hold = max(timing.get('min_hold_ms', 0), component['body'].get('timing', {}).get('min_hold_ms', 0))
            hold = max(min_hold, hold)
            if max_hold:
                hold = min(hold, max_hold)
            hold = min(hold, total_ms - start - enter_ms - exit_ms)
            candidates.append(
                {
                    'rule': rule,
                    'signal': signal,
                    'props': props,
                    'hold': hold,
                    'min_hold': min_hold,
                    'range': [start, start + enter_ms + hold + exit_ms],
                    'source': signal['evidence'].get('source_range_ms'),
                }
            )

    candidates.sort(key=lambda c: (c['range'][0], c['rule']['id'], c['signal']['id']))
    for n, c in enumerate(candidates, 1):
        c['event_id'] = f'ev-{n:03d}'
    scheduled = []
    for c in sorted(candidates, key=lambda c: (-c['rule']['priority'], c['range'][0], c['event_id'])):
        rule, ref = c['rule'], c['rule']['do']['component']
        body = components[ref]['body']
        c['reason'], c['slot'] = None, None
        _, problems = cr.check_props(body['props'], c['props'])
        if problems:
            c['reason'] = 'PROPS_INVALID: ' + '; '.join(problems)
        elif c['hold'] < c['min_hold']:
            c['reason'] = f'NO_ROOM: hold {c["hold"]} ms before the end, needs {c["min_hold"]} ms'
        if c['reason'] is None:
            busy = [s for s in scheduled if _overlaps(s['range'], c['range'])]
            if len(busy) >= MAX_CONCURRENT:
                c['reason'] = 'CONCURRENT: on screen with ' + ', '.join(s['event_id'] for s in busy)
        if c['reason'] is None:
            same = [s for s in scheduled if s['rule']['id'] == rule['id']]
            density = rule.get('density', {})
            gap = density.get('min_gap_ms', 0)
            near = [s for s in same if abs(s['range'][0] - c['range'][0]) < gap]  # start to start
            starts = sorted([s['range'][0] for s in same] + [c['range'][0]])
            per_min = density.get('max_per_min')
            if near:
                c['reason'] = f'MIN_GAP: within {gap} ms of ' + ', '.join(s['event_id'] for s in near)
            elif per_min is not None and any(sum(1 for t in starts if w <= t < w + 60000) > per_min for w in starts):
                c['reason'] = f'DENSITY: more than {per_min} per minute for {rule["id"]}'
            elif density.get('max_total') is not None and len(same) >= density['max_total']:
                c['reason'] = f'MAX_TOTAL: {density["max_total"]}'
        if c['reason'] is None:
            avoid = set(rule.get('placement', {}).get('avoid', []))
            allowed = [s for s in body['placement']['slots'] if s in tokens['slots']]
            order = _slot_order(rule.get('placement', {}).get('prefer', []), faces, width) + allowed
            blocked = []
            for slot in dict.fromkeys(s for s in order if s in allowed):
                rect = tokens['slots'][slot]
                if 'face' in avoid and faces is None and slot != 'fullscreen':
                    blocked.append(slot + ' (face unknown)')
                elif 'face' in avoid and faces and any(_intersects(rect, f) for f in faces):
                    blocked.append(slot + ' (face)')
                elif 'caption-band' in avoid and caption_band and _intersects(rect, caption_band):
                    blocked.append(slot + ' (caption band)')
                else:
                    c['slot'] = slot
                    break
            if c['slot'] is None:
                c['reason'] = 'NO_SLOT: ' + (
                    '; '.join(blocked) if blocked else 'no slot shared by rule, component and canvas'
                )
        if c['reason'] is None:
            scheduled.append(c)

    events, emphasis, suppressed, protections = [], [], [], set()
    instances = {}
    for c in candidates:
        rule, signal = c['rule'], c['signal']
        instances[rule['id']] = instances.get(rule['id'], 0) + (1 if c['reason'] is None else 0)
        event = {
            'event_id': c['event_id'],
            'rule_id': rule['id'],
            'signal_id': signal['id'],
            'component': rule['do']['component'],
            'instance_id': f'inst-{rule["id"]}-{instances[rule["id"]]}' if c['reason'] is None else '',
            'anchor_word_ids': list(signal['evidence'].get('word_ids', [])),
            'source_range_ms': list(c['source'] or []),
            'output_range_ms': c['range'],
            'props': c['props'],
            'placement': {},
            'z': 10,
            'status': 'SCHEDULED',
        }
        if signal.get('protected'):
            protections.add(signal['id'])
        if c['reason'] is None:
            event['placement'] = {
                'slot': c['slot'],
                'rect_px': dict(zip(('x', 'y', 'width', 'height'), tokens['slots'][c['slot']], strict=True)),
            }
            if c['slot'] == 'fullscreen':
                suppressed.append(list(c['range']))
        else:
            fallback = rule.get('fallback', 'drop')
            event['status'] = 'DROPPED' if fallback == 'drop' else 'FALLBACK'
            event['reason'] = c['reason'] + ('' if fallback == 'drop' else '; fallback ' + fallback)
            if fallback == 'caption-emphasis':
                emphasis += event['anchor_word_ids']
        events.append(event)
    windows = [0] * max(1, -(-total_ms // 10000))
    for c in scheduled:
        windows[min(len(windows) - 1, c['range'][0] // 10000)] += 1
    signature_rule = pack.get('signature', {}).get('rule')
    plan = {
        'schema': SCHEMA,
        'work': work or {'work_id': '', 'base_version': '', 'expected_document_sha256': ''},
        'pack': f'{pack["id"]}@{pack["version"]}',
        'pack_sha256': _sha(pack),
        'facet_digests': digests,
        'edit_map_sha256': _sha(edit_map),
        'profile_sha256': _sha(profile),
        'resolved_tokens_sha256': _sha({k: v for k, v in tokens.items() if k != 'css'}),
        'aspect': tokens['canvas']['aspect'],
        'canvas': {'width': width, 'height': height},
        'output_duration_ms': total_ms,
        'events': events,
        'voided_signals': voided,
        'captions': {
            'style': facets.get('caption_style', ''),
            'emphasis_word_ids': list(dict.fromkeys(emphasis)),
            'suppressed_ranges_ms': suppressed,
            'caption_band_px': caption_band,
        },
        'look': {},
        'sound': {},
        'signature_occurrences': sum(1 for c in scheduled if c['rule']['id'] == signature_rule),
        'intensity_profile': windows,
        'degrades': degrades,
        'protections_read': sorted(protections),
        'status': 'CANDIDATE_COMPILED',
        'render': 'NOT_RUN',
        'style_effect': 'NOT_VERIFIED',
        'applied_to_work': False,
    }
    return plan


def _type(signals, sid):
    return next(s['type'] for s in signals if s['id'] == sid)


def stale_facets(digests, canvas, root=ROOT):
    """Facet references whose digest differs from the recorded one (packs, design systems, components)."""
    changed = []
    for ref, digest in sorted(digests.items()):
        try:
            if ref.startswith('ds/'):
                now = resolve(load_design_system(ref, root), canvas['width'], canvas['height'])['design_system'][
                    'sha256'
                ]
            elif ref.startswith('cmp/'):
                now = _component_digest(ref, root)[1]
            else:
                now = _merged(ref, root)[1].get(ref)
        except (TokenError, cr.ComponentError, PackError) as exc:
            now = str(exc)
        if now != digest:
            changed.append(ref)
    return changed


def stale(plan, profile, edit_map, root=ROOT):
    """Inputs that changed since the plan was compiled; empty when the plan still holds."""
    changed = []
    if _sha(profile) != plan['profile_sha256']:
        changed.append('profile')
    if _sha(edit_map) != plan['edit_map_sha256']:
        changed.append('edit map')
    return changed + stale_facets(plan['facet_digests'], plan['canvas'], root)


def render_jobs(plan):
    """One component render per scheduled event: the arguments for component_render.render(alpha=True)
    and where the layer starts on the output timeline."""
    design = next(ref for ref in plan['facet_digests'] if ref.startswith('ds/'))
    return [
        {
            'event_id': e['event_id'],
            'instance_id': e['instance_id'],
            'component_id': e['component'],
            'props': e['props'],
            'design_system': design,
            'width': plan['canvas']['width'],
            'height': plan['canvas']['height'],
            'slot': e['placement']['slot'],
            'start_ms': e['output_range_ms'][0],
            'duration_s': (e['output_range_ms'][1] - e['output_range_ms'][0]) / 1000,
        }
        for e in plan['events']
        if e['status'] == 'SCHEDULED'
    ]
