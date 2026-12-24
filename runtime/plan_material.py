"""Executor nodes that turn material into options and chosen options into a Work document (batch 6).

The talk-cleanup, highlights and captions templates (``harness/plan/compile.py``) put one judgment
between two mechanical steps: a node here lists what the material offers (phrases, signal events,
caption placements), the agent picks from that list (``select``), and another node here builds the
document from the pick. Nothing here decides content: every number comes from the node's params
(the template's stated policy) or from the material, and a rule-derived list (``suggested``,
``must_keep``) is offered to the agent and handed to A5 independently of what the agent picks.
"""

from fractions import Fraction
import json
import math
from pathlib import Path
import re
import shutil

from contract_core import ContractError, sha256
from process_core import exec_tool
from word_text import joiner, width


class MaterialError(ContractError):
    pass


def _ref(value, what):
    if not isinstance(value, dict) or not isinstance(value.get('path'), str) or 'sha256' not in value:
        raise MaterialError(what + '_REF_REQUIRED')
    path = Path(value['path'])
    if not path.is_file() or sha256(path) != value['sha256']:
        raise MaterialError(what + '_CHANGED_OR_MISSING: ' + str(path))
    return path


def json_read(node, inputs):
    """A JSON material file, read only if it still has the hash the plan named.

    ``about`` names the media file the JSON must describe: a transcript carries its own ``source``, and
    the document is built from that, so a transcript of another video would put that video in the cut.
    The hash says whether it is the same media. The path it was written with may be gone since, so the
    data goes on with the path of ``about``; the file itself is not changed.
    """
    path = _ref(node['params']['file'], 'MATERIAL')
    data = json.loads(path.read_text(encoding='utf-8'))
    about = node['params'].get('about')
    if about is not None:
        found = data.get('source') if isinstance(data, dict) else None
        found = found if isinstance(found, dict) else {}
        if found.get('sha256') != about['sha256']:
            raise MaterialError(
                f'TRANSCRIPT_OF_ANOTHER_SOURCE: {path.name} describes {found.get("path")}, not {about["path"]}'
            )
        data = {**data, 'source': {**found, 'path': about['path']}}
    return {'data': data, 'sha256': node['params']['file']['sha256']}


# ---------------------------------------------------------------- speech


def phrases(words, gap):
    """Split a word list where the silence between two words is at least ``gap`` seconds."""
    groups, current = [], []
    for word in words:
        if current and word['start'] - current[-1]['end'] >= gap:
            groups.append(current)
            current = []
        current.append(word)
    return groups + ([current] if current else [])


def speech_options(node, inputs):
    """Phrases of a transcript, each marked filler-only or an earlier take of the next spoken phrase.

    ``suggested`` applies the stated rule (drop fillers; of adjacent phrases that start alike keep the
    last); ``must_keep`` and ``expected_text`` are that rule's result, for A5.
    """
    params, transcript = node['params'], inputs['transcript']
    fillers, join = set(params['fillers']), joiner(transcript['words'], transcript.get('language', ''))
    groups = {f'p{n + 1}': g for n, g in enumerate(phrases(transcript['words'], float(params['phrase_gap'])))}
    options = []
    for option_id, group in groups.items():
        options.append(
            {
                'id': option_id,
                'word_ids': [w['id'] for w in group],
                'text': join(group),
                'first_word': group[0]['text'],
                'start': group[0]['start'],
                'end': group[-1]['end'],
                'filler_only': all(w['text'] in fillers for w in group),
                'earlier_take': False,
            }
        )
    spoken = [o for o in options if not o['filler_only']]
    for this, following in zip(spoken, spoken[1:] + [None], strict=True):
        this['earlier_take'] = following is not None and following['first_word'] == this['first_word']
    suggested = [o for o in spoken if not o['earlier_take']]
    return {
        'options': options,
        'suggested': [o['id'] for o in suggested],
        'must_keep': [{'id': f'rule-{n + 1}', 'word_ids': o['word_ids']} for n, o in enumerate(suggested)],
        'expected_text': join([w for o in suggested for w in groups[o['id']]]),
        'transcripts': {params['source_id']: transcript},
    }


def _speech_span(words, first, last, duration, fps, pad, margin, taken=0.0):
    """``(start, end)`` around ``words[first..last]``: whole frames, no neighbouring word, every chosen word whole.

    Padding keeps clear of a neighbouring word; the ends of the source are no neighbours, so padding may reach them.
    ``taken`` is where the segment before this one ends: two phrases a short pause apart share that pause.
    """
    head, tail = words[first]['start'], words[last]['end']
    floor = max(words[first - 1]['end'], taken) if first else 0.0
    ceiling = words[last + 1]['start'] if last + 1 < len(words) else duration
    a = max(head - pad, words[first - 1]['end'] + 0.03, taken) if first else max(head - pad, 0.0)
    a = min(max(round(a, 3), floor), head)
    b = max(min(tail + pad, ceiling - margin if last + 1 < len(words) else duration), tail)
    frames = math.ceil((b - a) * fps - 1e-6)
    if a + frames / fps > ceiling:
        # The last frame does not fit: use one fewer, or start up to a frame earlier when that would cut the word.
        frames = math.ceil((tail - a) * fps - 1e-6)
        if a + frames / fps > ceiling:
            frames = min(frames, math.floor((ceiling - floor) * fps + 1e-6))
            a = ceiling - frames / fps
            a = floor if a > head else max(floor, a)  # no whole number of frames fits: the word goes first
    return a, min(max(round(a + frames / fps, 4), tail), ceiling)


def _off_frame(length, fps):
    return abs(length * fps - round(length * fps)) > 0.02


def speech_cut(node, inputs):
    """Frame-aligned segments around each chosen phrase that never reach a neighbouring word."""
    params, words, duration = node['params'], inputs['transcript']['words'], float(inputs['duration'])
    fps, pad, margin = float(Fraction(str(params['fps']))), float(params['pad']), float(params['margin'])
    index = {w['id']: i for i, w in enumerate(words)}
    segments = []
    for n, option in enumerate(inputs['chosen']):
        first, last = index[option['word_ids'][0]], index[option['word_ids'][-1]]
        taken = segments[-1]['end'] if segments else 0.0
        start, end = _speech_span(words, first, last, duration, fps, pad, margin, taken)
        less = round(taken - 1 / fps, 4)
        if segments and start == taken and _off_frame(end - start, fps) and less >= words[first - 1]['end']:
            segments[-1]['end'] = less  # the pause before has a frame to spare, the end of the source has none
            start, end = _speech_span(words, first, last, duration, fps, pad, margin, less)
        segments.append(
            {
                'id': f'k{n + 1}',
                'word_ids': list(option['word_ids']),
                'start': start,
                'end': end,
                'gain_db': 0,
                'boundary_evidence': {'method': 'alignment-review', 'artifact': params['evidence']},
            }
        )
    if not segments:
        raise MaterialError('SPEECH_NOTHING_CHOSEN')
    return {'segments': segments, 'protected_word_ids': [w for s in segments for w in s['word_ids']]}


# ---------------------------------------------------------------- highlights


def highlight_options(node, inputs):
    """Candidate moments from a ``media-signal-scan``: white frames and loud windows, merged by time.

    ``peaks`` are the times that count as a highlight: all of them, or only the kinds in ``wanted``
    (``loud``, ``flash``) when the request names what does. ``required`` are those the cut may not miss whatever
    is chosen: the kinds in ``every``. A moment of nothing but the kinds in ``unwanted`` is not offered.
    ``highlight-cut`` settles which times the cut has to hold.
    """
    params, scan = node['params'], inputs['scan']
    flashes = [r['time'] for r in scan['video']['frames'] if r['mean_luma'] >= params['flash_luma']]
    loud, run = [], []
    for w in scan['audio']['windows'] + [None]:
        if w is not None and w['rms_dbfs'] is not None and w['rms_dbfs'] >= params['loud_dbfs']:
            run.append(w)
        elif run:
            top = max(run, key=lambda x: x['rms_dbfs'])
            loud.append(round((top['start'] + top['end']) / 2, 3))
            run = []
    flash_set, loud_set = {round(t, 3) for t in flashes}, set(loud)
    clusters = []
    for t in sorted(flash_set | loud_set):
        if clusters and t - clusters[-1][-1] <= params['merge_seconds']:
            clusters[-1].append(t)
        else:
            clusters.append([t])
    options = [
        {
            'id': f'e{n + 1}',
            'first': c[0],
            'last': c[-1],
            'candidates': c,
            'flash': any(t in flash_set for t in c),
            'loud': any(t in loud_set for t in c),
        }
        for n, c in enumerate(clusters)
    ]
    kinds = {'flash': flash_set, 'loud': loud_set}
    unwanted, found = params.get('unwanted', ()), len(options)
    options = [o for o in options if any(o[k] for k in kinds if k not in unwanted)]
    if found and not options:
        raise MaterialError('HIGHLIGHT_ONLY_UNWANTED_MOMENTS')

    def times(names):
        chosen = set().union(*(kinds[k] for k in names))
        return [t for o in options for t in o['candidates'] if t in chosen]

    return {
        'options': options,
        'peaks': times(params.get('wanted') or kinds),
        'required': times(params.get('every', ())),
    }


def _whole_frames(duration, fps):
    return math.floor(duration * fps + 1e-6)


def _at(frame, fps, duration):
    """The time of a frame boundary; rounding never carries it past the end of the source."""
    return min(round(frame / fps, 4), duration)


def _in_order(values):
    """The nearest whole numbers that never decrease: neighbours out of order take their average."""
    pools = []
    for value in values:
        pools.append([value, 1])
        while len(pools) > 1 and pools[-2][0] * pools[-1][1] > pools[-1][0] * pools[-2][1]:
            total, count = pools.pop()
            pools[-1][0] += total
            pools[-1][1] += count
    return [round(total / count) for total, count in pools for _ in range(count)]


def highlight_cut(node, inputs):
    """One window per chosen moment, starting ``lead_seconds`` before it; together they are the target long.

    Windows are equal to within a frame. Moments closer together than a window share one longer segment that
    starts early enough to hold all of them, because the same stretch of a source may be used only once.

    A window shorter than twice the lead holds its moment in the middle instead of ending before it.

    ``peaks`` in the result are the times the finished cut has to hold: those of the chosen moments, as far as
    a window reaches when a moment goes on for longer than that, and the ``required`` ones (the request wants all
    of a kind) of the moments that were not chosen.
    """
    params, chosen = node['params'], inputs['chosen']
    if not chosen:
        raise MaterialError('HIGHLIGHT_NOTHING_CHOSEN')
    fps = float(Fraction(str(params['output']['fps'])))
    duration, target = float(params['duration']), float(params['target_seconds'])
    if target > duration:
        raise MaterialError('HIGHLIGHT_TARGET_LONGER_THAN_SOURCE')
    whole = _whole_frames(duration, fps)
    total, count = min(round(target * fps), whole), len(chosen)
    if total < count:
        raise MaterialError('HIGHLIGHT_WINDOWS_TOO_SHORT')
    offsets = [total * n // count for n in range(count + 1)]  # where each window starts within the finished cut
    peaks, wanted = set(inputs['peaks']), []
    needed = set(inputs.get('required', ())) - {t for option in chosen for t in option['candidates']}
    for n, option in enumerate(chosen):
        lead = min(params['lead_seconds'] * fps, (offsets[n + 1] - offsets[n]) / 2)
        # what makes it a highlight: the kinds the words name, or whatever it was chosen for without them
        named = peaks & set(option['candidates']) or set(option['candidates'])
        wanted.append(round(min(named) * fps - lead) - offsets[n])
        reach = min(named) + max(0, offsets[n + 1] - offsets[n] - lead - 1) / fps
        needed |= {t for t in named if t <= reach}
    spans = []
    for n, shift in enumerate(_in_order(wanted)):
        shift = min(max(0, shift), whole - total)
        a, b = shift + offsets[n], shift + offsets[n + 1]
        if spans and spans[-1][1] == a:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    spans = [[_at(a, fps, duration), _at(b, fps, duration)] for a, b in spans]
    plan = {
        'schema': 'execution-plan/1',
        **params['output'],
        'sources': {params['source_id']: params['source']},
        'clips': [
            {'id': f'h{n + 1}', 'source_id': params['source_id'], 'start': a, 'end': b, 'gain_db': 0}
            for n, (a, b) in enumerate(spans)
        ],
    }
    return {'plan': plan, 'segments': spans, 'peaks': sorted(needed)}


# ---------------------------------------------------------------- captions


def font_family(path):
    """The first family name of face 0, which is the face caption renders use."""
    query = shutil.which('fc-query')
    if query is None:
        raise MaterialError('CAPTION_FONT_QUERY_UNAVAILABLE')
    out = exec_tool([query, '--index=0', '--format=%{family}', str(path)]).stdout.strip()
    family = out.split(',')[0].strip()
    if not family or not re.fullmatch(r'[\w \-]+', family):
        raise MaterialError('CAPTION_FONT_FAMILY_UNREADABLE: ' + out[:80])
    return family


def caption_cues(words, gap, max_chars, max_cps, join=None):
    """One cue per phrase; a phrase too long to read is split at a word boundary where time moves on.

    ``max_chars`` and ``max_cps`` count full-width characters; ``join`` puts words together as they are shown.
    """
    cues, join = [], join or joiner(words)
    for phrase in phrases(words, gap):
        parts, current = [], []
        for word in phrase:
            size = width(join([*current, word]))
            span = word['end'] - (current[0]['start'] if current else word['start'])
            later = current and round(word['start'], 3) > round(current[0]['start'], 3)
            if later and (size > max_chars or size / max(span, 1e-3) > max_cps):
                parts.append(current)
                current = []
            current.append(word)
        parts.append(current)
        cues.extend(parts)
    return cues


def caption_options(node, inputs):
    """Cues from the transcript's words, a whole-source clip, and the placements to choose from."""
    params, transcript = node['params'], inputs['transcript']
    duration, fps = float(inputs['duration']), float(Fraction(str(params['output']['fps'])))
    whole = _whole_frames(duration, fps)
    # The picture holds whole frames only, so speech in the last part of a frame belongs to the last frame.
    shown, last = math.floor(whole / fps * 1000) / 1000, max(0, whole - 1) / fps
    words = [{**w, 'start': min(w['start'], last), 'end': min(w['end'], shown)} for w in transcript['words']]
    join = joiner(words, transcript.get('language', ''))
    groups = caption_cues(words, float(params['phrase_gap']), params['max_chars'], params['max_cps'], join)
    captions = {}
    for n, group in enumerate(groups):
        following = groups[n + 1][0]['start'] if n + 1 < len(groups) else shown
        spoken = min(group[-1]['end'], following)  # the gap comes out of the hold, never out of the words
        captions[f'cue-{n + 1:02d}'] = {
            'clip_id': 'all',
            'start': round(group[0]['start'], 3),
            'end': round(max(spoken, min(spoken + params['hold_seconds'], following - params['gap_seconds'])), 3),
            'text': join(group),
        }
    font = params['font']
    _ref(font, 'CAPTION_FONT')
    plan = {
        'schema': 'execution-plan/1',
        **params['output'],
        'sources': {params['source_id']: transcript['source']},
        'clips': [
            {
                'id': 'all',
                'source_id': params['source_id'],
                'start': 0,
                'end': _at(whole, fps, duration),
                'gain_db': 0,
            }
        ],
    }
    style = {
        'font': font,
        'font_family': font_family(font['path']),
        'font_size': params['font_size'],
        'margin_v': params['placements'][0]['margin_v'],
        'color_rgb': params['color_rgb'],
        **({'outline_px': params['outline_px']} if 'outline_px' in params else {}),
    }
    return {'captions': captions, 'plan': plan, 'caption_style': style, 'placements': params['placements']}


# ---------------------------------------------------------------- document


def document_assemble(node, inputs):
    """A new Work document from a plan, optional captions and an optional chosen caption placement."""
    style = inputs.get('caption_style')
    if style is not None and inputs.get('placement'):
        style = {**style, 'margin_v': inputs['placement'][0]['margin_v']}
    document = {
        'schema': 'work-document/1',
        'plan': inputs['plan'],
        'captions': inputs.get('captions') or {},
        'caption_style': style,
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {},
    }
    return {
        'document': document,
        'clip_ids': sorted(c['id'] for c in document['plan']['clips']),
        'caption_ids': sorted(document['captions']),
        'audio_ids': [],
    }


NODES = {
    'json-read': json_read,
    'speech-options': speech_options,
    'speech-cut': speech_cut,
    'highlight-options': highlight_options,
    'highlight-cut': highlight_cut,
    'caption-options': caption_options,
    'document-assemble': document_assemble,
}
EFFECTS = {'json-read': 'read', **{op: 'run-dir' for op in NODES if op != 'json-read'}}
