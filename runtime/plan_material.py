"""Executor nodes that turn material into options and chosen options into a Work document (batch 6).

The talk-cleanup, highlights and captions templates (``harness/plan/compile.py``) put one judgment
between two mechanical steps: a node here lists what the material offers (phrases, signal events,
caption placements), the agent picks from that list (``select``), and another node here builds the
document from the pick. Nothing here decides content: every number comes from the node's params
(the template's stated policy) or from the material, and a rule-derived list (``suggested``,
``must_keep``) is offered to the agent and handed to A5 independently of what the agent picks.
"""

from fractions import Fraction
import itertools
import json
import math
from pathlib import Path
import re
import shutil

from contract_core import ContractError, sha256
from process_core import exec_tool
from word_text import joiner, nothing_but, spoken, width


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


def _spoken_until(words):
    """When the last of the words is over. Speakers may overlap, so that need not be the word that began last."""
    return max(w['end'] for w in words)


def phrases(words, gap):
    """Split a word list where nobody speaks for at least ``gap`` seconds."""
    groups, current, until = [], [], 0.0
    for word in words:
        if current and word['start'] - until >= gap:
            groups.append(current)
            current = []
        until = max(until, word['end']) if current else word['end']
        current.append(word)
    return groups + ([current] if current else [])


def speech_options(node, inputs):
    """Phrases of a transcript, each marked filler-only or an earlier take of the next spoken phrase.

    ``suggested`` applies the stated rule (drop fillers; of adjacent phrases that start alike keep the
    last); ``must_keep`` and ``expected_text`` are that rule's result, for A5. The rule goes by what is said:
    spaces, punctuation and case around a word, or a filler written as two words, make no difference.
    """
    params, transcript = node['params'], inputs['transcript']
    only_fillers, join = nothing_but(params['fillers']), joiner(transcript['words'], transcript.get('language', ''))
    groups = {f'p{n + 1}': g for n, g in enumerate(phrases(transcript['words'], float(params['phrase_gap'])))}
    options = []
    for option_id, group in groups.items():
        options.append(
            {
                'id': option_id,
                'word_ids': [w['id'] for w in group],
                'text': join(group),
                'first_word': next(filter(None, (spoken(w['text']) for w in group)), ''),
                'start': group[0]['start'],
                'end': _spoken_until(group),
                'filler_only': only_fillers(join(group)),
                'earlier_take': False,
            }
        )
    rest = [o for o in options if not o['filler_only']]
    for this, following in zip(rest, rest[1:], strict=False):
        this['earlier_take'] = this['first_word'] != '' and following['first_word'] == this['first_word']
    suggested = [o for o in rest if not o['earlier_take']]
    return {
        'options': options,
        'suggested': [o['id'] for o in suggested],
        'must_keep': [{'id': f'rule-{n + 1}', 'word_ids': o['word_ids']} for n, o in enumerate(suggested)],
        'expected_text': join([w for o in suggested for w in groups[o['id']]]),
        'transcripts': {params['source_id']: transcript},
    }


def _speech_span(words, first, last, before, duration, fps, pad, margin, taken=0.0):
    """``(start, end)`` around ``words[first..last]``: whole frames, no neighbouring word, every chosen word whole.

    ``before`` is when the words ahead of them are over. Padding keeps clear of a neighbouring word; the ends of the source are no neighbours, so padding may reach them.
    ``taken`` is where the segment before this one ends: two phrases a short pause apart share that pause.
    """
    head, tail = words[first]['start'], _spoken_until(words[first : last + 1])
    floor = max(before, taken) if first else 0.0
    ceiling = words[last + 1]['start'] if last + 1 < len(words) else duration
    a = max(head - pad, before + 0.03, taken) if first else max(head - pad, 0.0)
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
    segments, over = [], [0.0, *itertools.accumulate((w['end'] for w in words), max)]
    for n, option in enumerate(inputs['chosen']):
        first, last = index[option['word_ids'][0]], index[option['word_ids'][-1]]
        taken = segments[-1]['end'] if segments else 0.0
        start, end = _speech_span(words, first, last, over[first], duration, fps, pad, margin, taken)
        less = round(taken - 1 / fps, 4)
        if segments and start == taken and _off_frame(end - start, fps) and less >= over[first]:
            segments[-1]['end'] = less  # the pause before has a frame to spare, the end of the source has none
            start, end = _speech_span(words, first, last, over[first], duration, fps, pad, margin, less)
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


def _runs(rows, hit):
    """The stretches of neighbouring ``rows`` for which ``hit`` holds."""
    return [list(run) for held, run in itertools.groupby(rows, hit) if held]


def highlight_options(node, inputs):
    """Candidate moments from a ``media-signal-scan``: white frames and loud windows, merged by time.

    ``peaks`` are the times that count as a highlight: all of them, or only the kinds in ``wanted``
    (``loud``, ``flash``) when the request names what does. ``required`` are those the cut may not miss whatever
    is chosen: the kinds in ``every``. White frames on end are one flash, required where it begins.
    A moment of nothing but the kinds in ``unwanted`` is not offered.
    ``highlight-cut`` settles which times the cut has to hold.
    """
    params, scan = node['params'], inputs['scan']
    flashes = _runs(scan['video']['frames'], lambda r: r['mean_luma'] >= params['flash_luma'])
    loud = _runs(scan['audio']['windows'], lambda w: w['rms_dbfs'] is not None and w['rms_dbfs'] >= params['loud_dbfs'])
    tops = [max(run, key=lambda w: w['rms_dbfs']) for run in loud]
    flash_set = {round(r['time'], 3) for run in flashes for r in run}
    loud_set = {round((w['start'] + w['end']) / 2, 3) for w in tops}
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

    begins = kinds | {'flash': {round(run[0]['time'], 3) for run in flashes}}

    def times(names, of=kinds):
        chosen = set().union(*(of[k] for k in names))
        return [t for o in options for t in o['candidates'] if t in chosen]

    return {
        'options': options,
        'peaks': times(params.get('wanted') or kinds),
        'required': times(params.get('every', ()), begins),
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


def _shares(total, needs):
    """``total`` frames in windows equal to within a frame, except that none gets less than it ``needs``."""
    longer = set()
    while True:
        rest = total - sum(needs[n] for n in longer)
        others = [n for n in range(len(needs)) if n not in longer]
        more = {n for n in others if needs[n] > rest // len(others)}
        if not more:
            break
        longer |= more
    shares = dict(enumerate(needs))
    for k, n in enumerate(others):
        shares[n] = rest * (k + 1) // len(others) - rest * k // len(others)
    return [shares[n] for n in range(len(needs))]


def _stretch(option, peaks, required, fps):
    """The first and the last frame that the window of a chosen moment has to hold, and the times that name it."""
    # what makes it a highlight: the kinds the words name, or whatever it was chosen for without them
    named = peaks & set(option['candidates']) or set(option['candidates'])
    first, wanted = math.floor(min(named) * fps + 1e-6), required & set(option['candidates'])
    # times are rounded to a millisecond, which may put one just before the frame it belongs to
    last = math.floor((max(wanted) + 0.0005) * fps + 1e-6) if wanted else first
    return first, max(first, last), named


def highlight_cut(node, inputs):
    """One window per chosen moment, starting ``lead_seconds`` before it; together they are the target long.

    Windows are equal to within a frame, unless a moment has several times the request does not want to miss
    (``required``): its window is then as long as it takes to hold them. Moments closer together than a window
    share one longer segment that starts early enough to hold all of them, because the same stretch of a source
    may be used only once.

    A window too short for the lead on both sides holds its moment in the middle instead of ending before it.

    ``peaks`` in the result are the times the finished cut has to hold: all the ``required`` ones, whether their
    moment was chosen or not, and those of the chosen moments as far as a window reaches.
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
    peaks, needed = set(inputs['peaks']), set(inputs.get('required', ()))
    stretches = [_stretch(option, peaks, needed, fps) for option in chosen]
    needs = [last - first + 1 for first, last, _ in stretches]
    if total < sum(needs):
        shortest = math.ceil(sum(needs) / fps * 10) / 10
        raise MaterialError(
            f'HIGHLIGHT_REQUIRED_MOMENTS_DO_NOT_FIT: they take at least {shortest:g} seconds, the cut has {target:g}'
        )
    lengths, wanted = _shares(total, needs), []
    offsets = [0, *itertools.accumulate(lengths)]  # where each window starts within the finished cut
    for n, (first, last, named) in enumerate(stretches):
        lead = min(params['lead_seconds'] * fps, (lengths[n] - (last - first)) / 2)
        start = min(max(round(min(named) * fps - lead), last + 1 - lengths[n]), first)
        wanted.append(start - offsets[n])
        needed |= {t for t in named if t <= (start + lengths[n] - 1) / fps}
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
        # The gap comes out of the hold, never out of the words. One caption shows at a time: only the next one,
        # begun because this line is full, ends it while a word of an overlapping speaker is still heard.
        spoken = min(_spoken_until(group), following)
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
