#!/usr/bin/env python3
"""style-route v0 (architecture v2 R1.10): material profile + packs -> style-route-result/1.

Implements docs/multi-style/05-style-routing.md sections 4-7 for the stage-1 packaging packs:

  1. eligibility   route, required capabilities (missing optional ones degrade the pack with its own
                   declared fallback), required signal types, a layout for the target aspect in the
                   design system and a slot there for every component, user exclusions;
  2. scoring       S = 0.40 fit + 0.15 goal + 0.10 intent + 0.10 brand + 0.10 series + 0.10 tier
                       - 0.10 cost - cliche penalty; packs with fit below 0.35 are not candidates;
  3. diversity     maximal marginal relevance: safe = argmax S; signature = argmax 0.6 S + 0.4 Sig
                   - 0.5 sim (S >= 0.55); contrast = argmax 0.5 S - 0.8 sim (S >= 0.45), with
                   sim = 0.6 (1 - |va - vb| / sqrt 7) + 0.4 share of method, design system, caption
                   style and sound;
  4. explanation   which signals the choice rests on (signal ids, source ranges), where the
                   components go, what it costs and how it differs from the other directions.

Deterministic: the same inputs give byte-identical results. Brand, series memory and the cliche
penalty have no inputs yet: they score a neutral 0.5 / 0 and say so in `not_evaluated`. The
result is advice; nothing is compiled or applied.
"""

import json
import math
from pathlib import Path

import style_pack_compile as spc
from design_tokens import ROOT, TokenError, load_design_system

SCHEMA = 'style-route-result/1'
WEIGHTS = {'fit': 0.40, 'goal': 0.15, 'intent': 0.10, 'brand': 0.10, 'series': 0.10, 'tier': 0.10, 'cost': -0.10}
FIT_FLOOR, K, MAX_SIM = 0.35, 3, 0.8
AXES = ('tempo', 'density', 'ornament', 'warmth', 'contrast', 'formality', 'motion')
AXIS_NAMES = {
    'tempo': '节奏',
    'density': '包装密度',
    'ornament': '装饰度',
    'warmth': '温度',
    'contrast': '对比',
    'formality': '正式度',
    'motion': '运动强度',
}
TIER = {'validated': 1.0, 'limited-trial': 0.8, 'previewed': 0.6, 'compiled': 0.4}
COST = {'base': 0.0, 'skin': 0.2, 'mechanism': 0.5, 'generation': 0.8}
SHARED = ('method', 'design_system', 'caption_style', 'sound')


def local_capabilities(profile, root=ROOT, tools=None):
    """What this library can do for the profile now. Signals and face boxes count as extracted when the
    profile already carries them (whoever produced them); component rendering needs the HTML renderer, with the
    FFmpeg the caller's Tools use (configured paths count, not only PATH)."""
    import html_render

    found = {'media-inspect', 'transcript-import', 'speech-plan-compile', 'style-pack-compile', 'work-render'}
    if profile.get('signals'):
        found.add('content-signal-extract')
    if any(t.get('kind') == 'face' for t in profile.get('visual', {}).get('subject_tracks', [])):
        found.add('subject-safe-zone-detect')
    if html_render.available(root, tools):
        found.add('mg-component-render')
    return sorted(found)


def registry(root=ROOT):
    """Every compilable pack under styles/packs/ (base packs excluded), as id@version."""
    refs = []
    for path in sorted((Path(root) / 'styles' / 'packs').glob('*.json')):
        pack = json.loads(path.read_text(encoding='utf-8'))
        if not pack.get('abstract'):
            refs.append(f'{pack["id"]}@{pack["version"]}')
    return refs


# ---------------------------------------------------------------- predicates


def observe(profile, path):
    """(value, evidence) for a predicate path: derived.x, context.x, audio.x, signals.<type> (a count)."""
    head, _, name = path.partition('.')
    if head == 'signals':
        found = [s for s in profile.get('signals', []) if s['type'] == name and s.get('confidence', 0) >= 0.5]
        return len(found), [s['id'] for s in found]
    value = profile.get(head, {}).get(name) if isinstance(profile.get(head), dict) else None
    return value, ([f'{head}.{name}'] if value is not None else [])


def _holds(op, value, target):
    if value is None:
        return False
    try:
        return {
            '>=': lambda: value >= target,
            '<=': lambda: value <= target,
            '>': lambda: value > target,
            '<': lambda: value < target,
            '==': lambda: value == target,
            '!=': lambda: value != target,
            'in': lambda: value in target,
            'not-in': lambda: value not in target,
            'count>=': lambda: value >= target,
        }[op]()
    except (KeyError, TypeError):
        return False


def fit_score(pack, profile):
    """(fit in 0..1, predicate hits). Hit positive weight minus hit anti weight, over all positive weight."""
    fit = pack.get('fit', {})
    positive = fit.get('signals', [])
    total = sum(p['weight'] for p in positive)
    hits, gained = [], 0.0
    for pred in positive + fit.get('anti', []):
        value, evidence = observe(profile, pred['signal'])
        if _holds(pred['op'], value, pred['value']):
            gained += pred['weight']
            hits.append(
                {
                    'signal': pred['signal'],
                    'observed': value,
                    'weight': pred['weight'],
                    'evidence': evidence,
                    **({'why': pred['why']} if pred.get('why') else {}),
                }
            )
    return (round(max(0.0, min(1.0, gained / total)), 4) if total > 0 else 0.0), hits


# ---------------------------------------------------------------- similarity


def vector(pack):
    return [float(pack.get('vector', {}).get(a, 0.5)) for a in AXES]


def similarity(a, b):
    distance = math.sqrt(sum((x - y) ** 2 for x, y in zip(vector(a), vector(b), strict=True)))
    share = sum(1 for k in SHARED if a['facets'].get(k) and a['facets'].get(k) == b['facets'].get(k)) / len(SHARED)
    return round(0.6 * (1 - distance / math.sqrt(len(AXES))) + 0.4 * share, 4)


# ---------------------------------------------------------------- eligibility


def _eligibility(pack, profile, route, capabilities, aspect, exclusions, root):
    reasons, degrades = [], []
    if route not in pack.get('routes', []):
        reasons.append(f'路线 {route} 不在包声明的 {pack.get("routes")} 中')
    needs = pack.get('capability_requirements', {})
    missing = [c for c in needs.get('required', []) if c not in capabilities]
    if missing:
        reasons.append('必需能力不可用：' + '、'.join(missing))
    for optional in needs.get('optional', []):
        if optional['capability'] not in capabilities:
            degrades.append(f'{optional["capability"]} 不可用：{optional["degrade"]}')
    absent = [t for t in pack.get('fit', {}).get('requires_signals', []) if observe(profile, 'signals.' + t)[0] == 0]
    if absent:
        reasons.append('素材里没有所需信号：' + '、'.join(absent))
    try:
        design = load_design_system(pack['facets']['design_system'], root)
    except TokenError as exc:
        reasons.append(str(exc))
        design = None
    if design is not None:
        layout = design['body']['layout'].get(aspect)
        if not layout:
            reasons.append(f'设计系统 {design["id"]} 没有 {aspect} 版位')
        else:
            for ref in pack['facets'].get('components', []):
                slots = spc.cr.load_component(ref, root)[0]['body']['placement']['slots']
                if not any(s in layout for s in slots):
                    degrades.append(f'{ref} 在 {aspect} 没有可用版位，这类事件会降级')
    for kind, ref in sorted(pack['facets'].items()):
        refs = ref if isinstance(ref, list) else [ref]
        hit = [r for r in refs if r in exclusions or kind in exclusions]
        if hit:
            reasons.append('用户排除了 ' + '、'.join(hit))
    state = 'ineligible' if reasons else 'eligible-degraded' if degrades else 'eligible'
    return state, reasons, degrades


# ---------------------------------------------------------------- routing


def _intent_score(pack, intent):
    biases = (intent or {}).get('bias', [])
    if not biases:
        return 0.5
    values = []
    for bias in biases:
        axis, sign = bias[:-1], bias[-1]
        if axis in AXES and sign in '+-':
            v = pack.get('vector', {}).get(axis, 0.5)
            values.append(v if sign == '+' else 1 - v)
    return round(sum(values) / len(values), 4) if values else 0.5


def _face_side(profile):
    boxes = [
        b for t in profile.get('visual', {}).get('subject_tracks', []) if t.get('kind') == 'face' for b in t['boxes']
    ]
    widths = {s['source_id']: s.get('spec', {}).get('width') for s in profile.get('sources', [])}
    sides = []
    for track in profile.get('visual', {}).get('subject_tracks', []):
        width = widths.get(track.get('source_id'))
        if track.get('kind') == 'face' and width:
            sides += ['left' if b['x'] + b['width'] / 2 < width / 2 else 'right' for b in track['boxes']]
    if not boxes or not sides:
        return None
    return max(set(sides), key=lambda s: (sides.count(s), s))


def _span(profile, ids):
    spans = [s['evidence'].get('source_range_ms') for s in profile.get('signals', []) if s['id'] in ids]
    spans = [s for s in spans if s]
    if not spans:
        return ''
    a, b = min(s[0] for s in spans), max(s[1] for s in spans)
    return f'{a // 60000:02d}:{a // 1000 % 60:02d}–{b // 60000:02d}:{b // 1000 % 60:02d}'


def _explain(pack, evaluation, profile, others):
    hits = [h for h in evaluation['predicate_hits'] if h['weight'] > 0]
    parts = []
    for hit in hits:
        if hit['signal'].startswith('signals.'):
            ids = hit['evidence']
            where = _span(profile, ids)
            parts.append(
                f'素材{" " + where + " " if where else ""}有 {hit["observed"]} 处 {hit["signal"][8:]} 信号（{"、".join(ids[:4])}'
                f'{"等" if len(ids) > 4 else ""}）' + (f'：{hit["why"]}' if hit.get('why') else '')
            )
        else:
            parts.append(f'{hit["signal"]} = {hit["observed"]}' + (f'：{hit["why"]}' if hit.get('why') else ''))
    side = _face_side(profile)
    if side:
        parts.append(
            f'人脸多在画面{"左" if side == "left" else "右"}侧，组件放{"右" if side == "left" else "左"}侧不遮脸'
        )
    signature = pack.get('signature', {}).get('device')
    text = f'{pack["name"]}：' + '；'.join(parts or ['没有命中包声明的正信号']) + '。'
    if signature:
        text += f'签名手法：{signature}。'
    cost = '；'.join(evaluation.get('degrades', [])) or '无降级'
    cost += '；无生成镜头' if pack.get('cost_tier') != 'generation' else ''
    diffs = []
    for other in others:
        axis = max(AXES, key=lambda a: abs(pack['vector'].get(a, 0.5) - other['vector'].get(a, 0.5)))
        mine, theirs = pack['vector'].get(axis, 0.5), other['vector'].get(axis, 0.5)
        diffs.append(f'比{other["name"]}{AXIS_NAMES[axis]}{"更高" if mine > theirs else "更低"}（{mine} 对 {theirs}）')
    evidence = sorted({e for h in hits for e in h['evidence']})
    return text, evidence, cost, '；'.join(diffs)


def route(
    profile,
    packs=None,
    route_kind='EDIT',
    capabilities=(),
    aspect='16:9',
    intent=None,
    exclusions=(),
    named=None,
    root=ROOT,
):
    """Recommend up to three directions (or check one named pack). Returns style-route-result/1."""
    refs = list(packs) if packs is not None else registry(root)
    capabilities = sorted(set(capabilities))
    loaded, digests, evaluations = {}, {}, []
    for ref in refs:
        pack, pack_digests = spc.load_pack(ref, root)
        loaded[ref], digests[ref] = pack, spc._sha(pack)
        state, reasons, degrades = _eligibility(pack, profile, route_kind, capabilities, aspect, set(exclusions), root)
        evaluation = {
            'pack': ref,
            'pack_sha256': digests[ref],
            'eligibility': state,
            'reasons': reasons,
            'degrades': degrades,
            'vector': dict(zip(AXES, vector(pack), strict=True)),
        }
        if state != 'ineligible':
            fit, hits = fit_score(pack, profile)
            goals = pack.get('fit', {}).get('goals', [])
            goal = profile.get('context', {}).get('goal')
            scores = {
                'fit': fit,
                'goal': 0.5 if goal is None else (1.0 if goal in goals else 0.0),
                'intent': _intent_score(pack, intent),
                'brand': 0.5,
                'series': 0.5,
                'tier': TIER.get(pack.get('status'), 0.2),
                'cost': COST.get(pack.get('cost_tier'), 0.5),
                'cliche_penalty': 0.0,
                'signature': float(pack.get('signature', {}).get('strength', 0)),
            }
            scores['total'] = round(sum(WEIGHTS[k] * scores[k] for k in WEIGHTS) - scores['cliche_penalty'], 4)
            evaluation.update(scores=scores, predicate_hits=hits)
            if fit < FIT_FLOOR:
                evaluation['reasons'].append(f'适配分 {fit} 低于 {FIT_FLOOR}，不进入候选')
        evaluations.append(evaluation)
    by_ref = {e['pack']: e for e in evaluations}
    candidates = [e for e in evaluations if e['eligibility'] != 'ineligible' and e['scores']['fit'] >= FIT_FLOOR]
    candidates.sort(key=lambda e: (-e['scores']['total'], e['pack']))
    picks = []
    if named is not None:
        if named not in by_ref:
            raise spc.PackError('PACK_UNKNOWN: ' + named)
        picks.append(('named', named))
        if by_ref[named]['eligibility'] == 'ineligible' or by_ref[named].get('scores', {}).get('fit', 0) < 0.5:
            alternative = next((e['pack'] for e in candidates if e['pack'] != named), None)
            if alternative:
                picks.append(('safe', alternative))
    elif candidates:
        picks.append(('safe', candidates[0]['pack']))
        chosen = lambda: [loaded[r] for _, r in picks]  # noqa: E731
        rest = [e for e in candidates[1:] if e['scores']['total'] >= 0.55]
        if rest:
            best = max(
                rest,
                key=lambda e: (
                    round(
                        0.6 * e['scores']['total']
                        + 0.4 * e['scores']['signature']
                        - 0.5 * max(similarity(loaded[e['pack']], p) for p in chosen()),
                        6,
                    ),
                    e['pack'],
                ),
            )
            picks.append(('signature', best['pack']))
        rest = [e for e in candidates if e['pack'] not in [r for _, r in picks] and e['scores']['total'] >= 0.45]
        if rest:
            best = max(
                rest,
                key=lambda e: (
                    round(
                        0.5 * e['scores']['total'] - 0.8 * max(similarity(loaded[e['pack']], p) for p in chosen()), 6
                    ),
                    e['pack'],
                ),
            )
            picks.append(('contrast', best['pack']))
    selected = []
    for role, ref in picks:
        others = [loaded[r] for _, r in picks if r != ref]
        evaluation = by_ref[ref]
        if 'predicate_hits' not in evaluation:
            evaluation = {**evaluation, 'predicate_hits': []}
        text, evidence, cost, diffs = _explain(loaded[ref], evaluation, profile, others)
        entry = {
            'role': role,
            'pack': ref,
            'explanation': text,
            'evidence': evidence,
            'cost': cost,
            'changes_vs_others': diffs,
        }
        if role == 'contrast':
            safe = loaded[picks[0][1]]
            axis = max(AXES, key=lambda a: abs(loaded[ref]['vector'].get(a, 0.5) - safe['vector'].get(a, 0.5)))
            entry['contrast_rationale'] = (
                f'与稳妥方向反着来：{AXIS_NAMES[axis]}从 {safe["vector"].get(axis)} 到 '
                f'{loaded[ref]["vector"].get(axis)}；素材同样支持它'
                f'（适配分 {by_ref[ref]["scores"]["fit"]}），给一个明显不同的选择'
            )
        if role == 'named' and (
            by_ref[ref]['eligibility'] == 'ineligible' or by_ref[ref].get('scores', {}).get('fit', 0) < 0.5
        ):
            entry['explanation'] += ' 注意：' + (
                '；'.join(by_ref[ref]['reasons']) or f'适配分 {by_ref[ref]["scores"]["fit"]} 低于 0.5'
            )
        selected.append(entry)
    pairs = {}
    for i, (_, a) in enumerate(picks):
        for _, b in picks[i + 1 :]:
            pairs[f'{a}|{b}'] = similarity(loaded[a], loaded[b])
    if named is not None:
        status = 'RECOMMENDED' if selected else 'NO_ELIGIBLE_PACK'
    elif not selected:
        status = 'NO_ELIGIBLE_PACK'
    elif len(selected) < K or any(v >= MAX_SIM for v in pairs.values()):
        status = 'NARROW_CHOICE'
    else:
        status = 'RECOMMENDED'
    return {
        'schema': SCHEMA,
        'inputs': {
            'profile_sha256': spc._sha(profile),
            'registry_sha256': spc._sha(digests),
            'intent': intent or {},
            'capabilities': capabilities,
            'route': route_kind,
            'mode': 'named' if named else 'recommend',
            'aspect': aspect,
            'exclusions': sorted(exclusions),
        },
        'params': {'weights': WEIGHTS, 'fit_floor': FIT_FLOOR, 'k': K, 'max_pairwise_similarity': MAX_SIM},
        'evaluations': evaluations,
        'selected': selected,
        'pairwise_similarity': pairs,
        'not_evaluated': [
            'brand（无品牌输入，记 0.5）',
            'series（无风格记忆，记 0.5）',
            'cliche_penalty（俗套检测未建，记 0）',
        ],
        'status': status,
        'preview': 'NOT_RUN',
        'applied_to_work': False,
    }
