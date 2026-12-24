"""The contract of judgment nodes: what a node offers, and which answers it accepts (batches 3, 6, 7).

``options`` lists what the material or the Work offers; ``validate`` returns the canonical result or
raises ``JudgmentError`` with a code and a message that says how to fix the answer. The executor runs
both for every judge; a model-backed judge calls ``validate`` itself first, so a bad answer goes back
to the model with that message instead of failing the plan (roadmap batch 7, K6).

========  ==============================================  ============================================
op        offered                                         answer
========  ==============================================  ============================================
locate    clips, captions and audio tracks of the Work    ``{clip_ids, caption_ids, audio_ids}``
choose    the located targets and the named materials     ``{edits: [{clip_id | caption_id | audio_id,
                                                          set: {...}}]}``
select    a list of options with ids                      ``{ids: [...]}`` within ``min`` and ``max``
========  ==============================================  ============================================
"""

from __future__ import annotations

import copy
from fractions import Fraction
import json
import math
from pathlib import Path
import re

KINDS = ('clip', 'caption', 'audio')
CLIP_FIELDS = ('source', 'start', 'end', 'gain_db', 'speed')
GAIN_RANGE = (-120, 24)
SPEED_RANGE = (Fraction(1, 2), Fraction(2))
MUSIC_NAME = re.compile(r'(?i)music|bgm|音乐|配乐')
VOICE_NAME = re.compile(r'(?i)voice|vocal|narrat|speech|dialog|人声|旁白|解说|配音|口播|对白')


class JudgmentError(ValueError):
    """An answer (or an option list) the program cannot use; ``fix`` is addressed to whoever answers."""

    def __init__(self, code, detail, fix=''):
        super().__init__(f'{code}: {detail}' if detail else code)
        self.code, self.detail, self.fix = code, detail, fix


LENGTH_TOLERANCE = Fraction(1, 10**6)  # seconds: two decimal times rarely differ by exactly 1001/300


def same_length(before, after, fps=None):
    """Whether two playing times are the same: to the microsecond, and on as many output frames."""
    frames = fps is None or round(before * fps) == round(after * fps)
    return abs(before - after) <= LENGTH_TOLERANCE and frames


def clip_length(clip):
    """Playing time of a clip in the output, as an exact fraction."""
    return (Fraction(str(clip['end'])) - Fraction(str(clip['start']))) / Fraction(str(clip.get('speed', '1')))


def track_role(track_id, track):
    """``'music'``, ``'voice'`` or ``None``: what the id of a track says it is, else its file name, else the
    nearest folder that says so. A name that says both decides nothing."""
    path = Path(track['source']['path'])
    for name in (track_id, path.name, *(folder.name for folder in path.parents)):
        music, voice = bool(MUSIC_NAME.search(name)), bool(VOICE_NAME.search(name))
        if music != voice:
            return 'music' if music else 'voice'
    return None


def played(document):
    """``(spans of the clips in order, {caption id: span}, {track id: span})``: seconds of the finished picture,
    with every clip on whole output frames as the renderer cuts it. Captions and tracks may reach past the clip
    they are anchored to, so only these times say when they are seen and heard."""
    fps, clips, at = Fraction(str(document['plan']['fps'])), {}, 0
    for clip in document['plan']['clips']:
        frames = round(clip_length(clip) * fps)
        clips[clip['id']] = (at / fps, (at + frames) / fps)
        at += frames

    def span(anchor, offset, seconds):
        start = (clips[anchor][0] if anchor is not None else 0) + Fraction(str(offset))
        return start, start + seconds

    captions = {
        cid: span(cue['clip_id'], cue['start'], Fraction(str(cue['end'])) - Fraction(str(cue['start'])))
        for cid, cue in document['captions'].items()
    }
    tracks = {
        aid: span(t['anchor_clip_id'], t['offset'], Fraction(str(t['end'])) - Fraction(str(t['start'])))
        for aid, t in document['audio_tracks'].items()
    }
    return clips, captions, tracks


def _shared(one, other):
    """The seconds two spans have in common; not more than zero when they do not meet."""
    return min(one[1], other[1]) - max(one[0], other[0])


# ---------------------------------------------------------------- options


def _locate_options(inputs):
    """Clips and captions in the order they are seen. ``position`` of a caption is the segment it is mostly seen
    in, ``positions`` of a track the segments it is heard in, wherever they are anchored."""
    doc = inputs['document']
    spans, seen, heard = played(doc)
    order = list(enumerate(spans.values(), 1))
    clips = [
        {'id': c['id'], 'kind': 'clip', 'position': i + 1, 'source_id': c['source_id']}
        for i, c in enumerate(doc['plan']['clips'])
    ]
    captions = [
        {
            'id': cid,
            'kind': 'caption',
            'position': max(order, key=lambda row: (_shared(row[1], seen[cid]), -row[0]))[0],
            'from_seconds': round(float(seen[cid][0]), 3),
            'to_seconds': round(float(seen[cid][1]), 3),
            'text': doc['captions'][cid]['text'],
        }
        for cid in sorted(seen, key=lambda cid: (*seen[cid], cid))
    ]
    audio = [
        {
            'id': aid,
            'kind': 'audio',
            'role': track_role(aid, doc['audio_tracks'][aid]),
            'positions': [n for n, span in order if _shared(span, heard[aid]) > 0],
        }
        for aid in sorted(heard)
    ]
    return clips + captions + audio


def _target_details(document, targets):
    """Current values of the located targets, so an answer can be a change from what is there."""
    rows = []
    for i, clip in enumerate(document['plan']['clips']):
        if clip['id'] in targets.get('clip_ids', ()):
            rows.append(
                {
                    'kind': 'clip',
                    'id': clip['id'],
                    'position': i + 1,
                    'source_id': clip['source_id'],
                    'start': clip['start'],
                    'end': clip['end'],
                    'speed': str(clip.get('speed', '1')),
                    'gain_db': clip['gain_db'],
                    'length_seconds': round(float(clip_length(clip)), 6),
                }
            )
    for cid in targets.get('caption_ids', ()):
        rows.append({'kind': 'caption', 'id': cid, 'text': document['captions'][cid]['text']})
    for aid in targets.get('audio_ids', ()):
        rows.append({'kind': 'audio', 'id': aid, 'gain_db': document['audio_tracks'][aid]['gain_db']})
    return rows


def _material_info(document, targets, materials, durations):
    """Length of each named material and the parts other clips of this Work already use.

    Unless the Work allows it, the runtime refuses overlapping reuse of one file
    (SOURCE_REUSE_NOT_AUTHORIZED), so those parts are listed here and refused before anything renders.
    """
    allowed = {'reuse_allowed': True} if document['plan'].get('allow_source_reuse') else {}
    sources = document['plan']['sources']
    rows = {}
    for name, material in materials.items():
        used = [
            [c['start'], c['end']]
            for c in document['plan']['clips']
            if c['id'] not in targets.get('clip_ids', ()) and sources[c['source_id']]['sha256'] == material['sha256']
        ]
        rows[name] = {'duration_seconds': durations.get(name), 'used': used, **allowed}
    return rows


def options(node, inputs):
    """What this judgment node offers, built from its bound inputs and params only."""
    op, params = node['op'], node.get('params') or {}
    if op == 'locate':
        return _locate_options(inputs)
    if op == 'choose':
        materials = params.get('materials', {})
        offered = {'targets': inputs['targets'], 'materials': sorted(materials), 'policy': params.get('policy')}
        if 'document' in inputs:
            offered['target_details'] = _target_details(inputs['document'], inputs['targets'])
            offered['material_info'] = _material_info(
                inputs['document'], inputs['targets'], materials, params.get('material_seconds', {})
            )
        return offered
    if op == 'select':
        rows = inputs['options']
        if not isinstance(rows, list) or not rows or not all(isinstance(o, dict) and 'id' in o for o in rows):
            raise JudgmentError('JUDGMENT_OPTIONS_INVALID', 'select needs a list of options with ids')
        return copy.deepcopy(rows)
    raise JudgmentError('JUDGMENT_UNSUPPORTED', op)


def request(node, inputs):
    """The question a judge gets: the options, the user's own words and the allowed number of picks."""
    params = node.get('params') or {}
    return {
        'node_id': node['id'],
        'op': node['op'],
        'question': params.get('question'),
        'request': params.get('request'),
        'limits': {k: params[k] for k in ('min', 'max') if k in params},
        'options': options(node, inputs),
    }


# ---------------------------------------------------------------- answers


def _shown(answer):
    return json.dumps(answer, ensure_ascii=False)[:300]


def _locate(offered, answer):
    keys = {'clip': 'clip_ids', 'caption': 'caption_ids', 'audio': 'audio_ids'}
    if (
        not isinstance(answer, dict)
        or set(answer) - set(keys.values())
        or not all(isinstance(v, list) and all(isinstance(x, str) for x in v) for v in answer.values())
    ):
        raise JudgmentError(
            'JUDGMENT_ANSWER_INVALID',
            'locate answers {clip_ids, caption_ids, audio_ids}',
            '只用 clip_ids、caption_ids、audio_ids 三个字段，每个都是 id 列表。',
        )
    known = {(o['kind'], o['id']) for o in offered}
    picked = [(kind, x) for kind, key in keys.items() for x in answer.get(key, [])]
    if not picked or not set(picked) <= known:
        unknown = [x for kind, x in picked if (kind, x) not in known]
        raise JudgmentError(
            'JUDGMENT_ANSWER_NOT_OFFERED',
            _shown(answer),
            ('这些 id 不在选项里：' + '、'.join(unknown) if unknown else '至少要选一个目标')
            + '。可选的有：'
            + '、'.join(f'{o["kind"]} {o["id"]}' for o in offered[:30]),
        )
    # once each and in the order offered: which targets are meant has no order of its own
    chosen = {
        key: [o['id'] for o in offered if o['kind'] == kind and o['id'] in answer.get(key, [])]
        for kind, key in keys.items()
    }
    return {**chosen, 'tracks': []}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _gain(value, where):
    if not _number(value) or not GAIN_RANGE[0] <= value <= GAIN_RANGE[1]:
        raise JudgmentError(
            'EDIT_GAIN_INVALID',
            f'{where} gain_db {value!r}',
            f'gain_db 是绝对值，要写成 {GAIN_RANGE[0]} 到 {GAIN_RANGE[1]} 之间的数字。',
        )


def _clip_edit(row, change, offered):
    where = row['id']
    extra = sorted(set(change) - set(CLIP_FIELDS))
    if extra:
        raise JudgmentError('EDIT_FIELD_UNSUPPORTED', ','.join(extra), '片段只能改：' + '、'.join(CLIP_FIELDS) + '。')
    if 'gain_db' in change:
        _gain(change['gain_db'], where)
    speed = Fraction(row['speed'])
    if 'speed' in change:
        try:
            speed = Fraction(str(change['speed']))
        except (ValueError, ZeroDivisionError):
            speed = Fraction(0)
        if not SPEED_RANGE[0] <= speed <= SPEED_RANGE[1]:
            raise JudgmentError('EDIT_SPEED_INVALID', f'{where} speed {change["speed"]!r}', 'speed 在 0.5 到 2 之间。')
    start, end = change.get('start', row['start']), change.get('end', row['end'])
    if not _number(start) or not _number(end) or not 0 <= start < end:
        raise JudgmentError(
            'EDIT_TIME_INVALID', f'{where} {start!r} to {end!r}', 'start、end 用秒数，start 不小于 0 且小于 end。'
        )
    if 'source' in change:
        name = change['source']
        info = offered['material_info'].get(name)
        if info is None:
            raise JudgmentError(
                'EDIT_MATERIAL_UNKNOWN', str(name), '只能用这些素材：' + ('、'.join(offered['materials']) or '（没有）')
            )
        if 'start' not in change or 'end' not in change:
            raise JudgmentError(
                'EDIT_TIME_REQUIRED', f'{where} from {name}', '换素材时要同时给出新素材里的 start 和 end。'
            )
        limit = info['duration_seconds']
        if limit is not None and end > limit + 1e-6:
            raise JudgmentError(
                'EDIT_OUTSIDE_MATERIAL',
                f'{name} is {limit}s, asked up to {end}s',
                f'{name} 只有 {limit} 秒，end 不能超过它。',
            )
        if not info.get('reuse_allowed') and any(start < b and a < end for a, b in info['used']):
            raise JudgmentError(
                'EDIT_MATERIAL_ALREADY_USED',
                f'{name} {start}-{end}s',
                f'{name} 的这些部分已经在别的片段里用了：{info["used"]}，换一段不重叠的。',
            )
    length = (Fraction(str(end)) - Fraction(str(start))) / speed
    before = clip_length(row)
    if offered.get('policy') == 'same-length' and not same_length(before, length):
        raise JudgmentError(
            'EDIT_LENGTH_CHANGED',
            f'{where} {float(before)}s -> {float(length)}s',
            f'片段长度要保持 {float(before)} 秒：让 end - start 正好等于它（变速时再除以倍速）。',
        )
    if (
        all(
            (change[k] == row.get(k) if k != 'speed' else speed == Fraction(row['speed']))
            for k in change
            if k != 'source'
        )
        and 'source' not in change
    ):
        raise JudgmentError(
            'EDIT_CHANGES_NOTHING', where, '改动后的值和现在一样；gain_db 写的是改后的绝对值，不是增减量。'
        )


def _used_twice(offered, edits):
    """Refuse two edits of one answer that put the same stretch of a material into two segments."""
    placed = {}
    for edit in edits:
        name = edit['set'].get('source')
        if name is None or offered['material_info'][name].get('reuse_allowed'):
            continue
        a, b = edit['set']['start'], edit['set']['end']
        if any(a < y and x < b for x, y in placed.get(name, [])):
            raise JudgmentError(
                'EDIT_MATERIAL_ALREADY_USED',
                f'{name} {a}-{b}s twice',
                f'{name} 的同一部分不能同时放进两个片段，换一段不重叠的。',
            )
        placed.setdefault(name, []).append((a, b))


def _choose(offered, answer):
    if not isinstance(answer, dict) or not isinstance(answer.get('edits'), list) or not answer['edits']:
        raise JudgmentError(
            'JUDGMENT_ANSWER_INVALID', 'choose answers {edits: [...]}', '回答要有 edits 列表，至少一条改动。'
        )
    rows = {(r['kind'], r['id']): r for r in offered.get('target_details', [])}
    if 'target_details' not in offered:
        return answer  # an older plan without the Work document bound: edit-propose still checks everything
    seen = set()
    for edit in answer['edits']:
        keys = [k for k in KINDS if isinstance(edit, dict) and k + '_id' in edit]
        if (
            len(keys) != 1
            or set(edit) != {keys[0] + '_id', 'set'}
            or not isinstance(edit['set'], dict)
            or not edit['set']
        ):
            raise JudgmentError(
                'JUDGMENT_ANSWER_INVALID',
                _shown(edit),
                '每条改动写成 {"clip_id" 或 "caption_id" 或 "audio_id": id, "set": {要改的字段: 新值}}。',
            )
        kind = keys[0]
        target, change = edit[kind + '_id'], edit['set']
        row = rows.get((kind, target))
        if row is None or (kind, target) in seen:
            raise JudgmentError(
                'EDIT_OUTSIDE_AUTHORIZED_TARGETS' if row is None else 'EDIT_TARGET_REPEATED',
                f'{kind} {target}',
                '只能改这些目标，每个目标写一条：' + '、'.join(f'{k} {i}' for k, i in rows),
            )
        seen.add((kind, target))
        if kind == 'clip':
            _clip_edit(row, change, offered)
        elif kind == 'caption':
            text = change.get('text')
            if set(change) != {'text'} or not isinstance(text, str) or not text.strip():
                raise JudgmentError('EDIT_CAPTION_INVALID', target, '字幕只能改 text，而且不能为空。')
            if text == row['text']:
                raise JudgmentError('EDIT_CHANGES_NOTHING', target, '新字幕和现在一样。')
        else:
            if set(change) != {'gain_db'}:
                raise JudgmentError('EDIT_AUDIO_INVALID', target, '音轨只能改 gain_db。')
            _gain(change['gain_db'], target)
            if change['gain_db'] == row['gain_db']:
                raise JudgmentError('EDIT_CHANGES_NOTHING', target, f'现在就是 {row["gain_db"]} dB；写改后的绝对值。')
    _used_twice(offered, answer['edits'])
    return answer


def _select(offered, answer, limits):
    ids = answer.get('ids') if isinstance(answer, dict) else None
    low, high = limits.get('min', 1), limits.get('max', len(offered))
    if not isinstance(ids, list) or len(ids) != len(set(map(str, ids))) or not low <= len(ids) <= high:
        raise JudgmentError(
            'JUDGMENT_ANSWER_INVALID',
            f'select answers {{ids: [...]}} with {low} to {high} distinct ids',
            f'回答要有 ids 列表，选 {low} 到 {high} 个，不能重复。',
        )
    known = [o['id'] for o in offered]
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise JudgmentError(
            'JUDGMENT_ANSWER_NOT_OFFERED',
            _shown(answer),
            '这些 id 不在选项里：' + '、'.join(map(str, unknown)) + '。可选的有：' + '、'.join(map(str, known)),
        )
    # in the order offered (time order): a pick never reorders the material
    return {'ids': [i for i in known if i in ids], 'chosen': [o for o in offered if o['id'] in ids]}


def validate(op, offered, answer, limits=None):
    """The canonical result of an answer, or ``JudgmentError``."""
    if op == 'locate':
        return _locate(offered, answer)
    if op == 'choose':
        return _choose(offered, answer)
    if op == 'select':
        return _select(offered, answer, limits or {})
    raise JudgmentError('JUDGMENT_UNSUPPORTED', op)
