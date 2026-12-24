"""A5 content checks (architecture v3 §05 三; roadmap batch 5, M4.3).

Program checks on what a run actually produced: the rendered file, the plan and document that
produced it, the sources they name and, for speech, the source's word transcript. Each check returns
rows ``{'id', 'status', ...measurements}`` where status is ``passed``, ``failed``, ``not_applicable``
or ``not_run`` (always with a reason). They catch defects a program can see:

- speech: a cut inside a word; a must-keep sentence missing; kept text differing from what a
  recogniser hears (only when a same-engine transcript pair is supplied, else ``not_run``);
- picture: a 1–2 frame flash; black frames the plan did not ask for; a colour cast against the
  source at the planned times;
- sound: a pop at a cut; sound out of step with picture; integrated loudness off the profile target;
- captions: overlapping cues, too many characters per second or per line, line-start punctuation,
  glyphs outside the safe area (actual libass coverage through ``caption_layout``);
- revisions: a frozen interval whose sound (per-bin spectral level) or picture (perceptual hash and
  mean level) changed between the base and the candidate render;
- highlights and music: total duration and peak coverage; share of cuts near beats.

None of them says how anything looks or sounds. A passed row means the program found none of the
defects it measures, nothing more.
"""

from __future__ import annotations

import copy
import math
import os
from fractions import Fraction
from pathlib import Path

from color_numerics import ciede2000, lab_from_rgb01, numpy
from contract_core import ContractError
from media_tools import canvas_filter, display_size
from word_text import width

DEFAULTS = {
    'word_interior_margin_seconds': 0.03,
    'flash_min_delta': 9.0,
    'flash_sandwich_ratio': 0.5,
    'flash_max_frames': 2,
    'black_mean_max': 28.0,
    'black_p90_max': 36.0,
    'black_source_margin': 1.0,  # encoding alone moved the mean level by up to 0.12
    'click_window_seconds': 0.005,
    'click_ratio_min': 6.0,
    'click_abs_min': 0.01,
    'click_curvature_ratio_min': 3.5,
    'av_offset_max_seconds': 0.06,
    'av_search_seconds': 0.3,
    'av_min_clip_seconds': 0.8,
    'av_audio_peak_min': 0.6,
    'caption_max_cps': 9.0,
    'caption_max_cpl': 16,
    'caption_safe_margins': [0.05, 0.05, 0.05, 0.05],
    'loudness_tolerance_lu': 1.5,
    'frozen_spectral_tolerance_db': 0.5,
    'frozen_spectral_range_db': 40.0,
    'frozen_phash_max_bits': 6,
    'frozen_luma_tolerance': 2.0,
    'colour_delta_e_max': 2.5,
    'highlight_duration_tolerance_seconds': 0.5,
    'highlight_peak_coverage_min': 1.0,
    'beat_tolerance_seconds': 0.08,
    'beat_share_min': 0.8,
}
NO_LINE_START = set('，。、；：？！…）》」』】〕〉,.;:?!)%')
NO_LINE_END = set('（《「『【〔〈(')
PUNCTUATION = NO_LINE_START | NO_LINE_END | set('“”‘’"\'·—-～~ ')


def _row(check_id, status, **detail):
    return {'id': check_id, 'status': status, **detail}


def thresholds_of(profile_thresholds):
    return {**DEFAULTS, **(profile_thresholds or {})}


# ---------------------------------------------------------------- decoding (cached per file state)

_CACHE: dict = {}
_CACHE_LIMIT = 12


def _cached(path, *parts):
    stat = os.stat(path)
    return (str(Path(path).resolve()), stat.st_size, stat.st_mtime_ns, *parts)


def _remember(key, value):
    if len(_CACHE) >= _CACHE_LIMIT:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = value
    return value


def _joined(spans, gap):
    """``[start, end)`` spans in order, those closer than ``gap`` made one: a tuple of pairs."""
    out = []
    for a, b in sorted((max(0, a), b) for a, b in spans):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return tuple((a, b) for a, b in out if a < b)


def _only_samples(spans):
    """The filters that let only these sample ranges through, end to end.

    ``aselect`` would say it in one filter, but the one in FFmpeg 8.0.1 lets everything through.
    """
    splits, outputs, end = [], [], spans[-1][1]
    for i, (a, b) in enumerate(spans):
        outputs += [f'[x{i}]', f'[k{i}]'] if a else [f'[k{i}]']  # what lies before a range, and the range
        splits += [a, b] if a else [b]
    if len(outputs) == 1:  # one range from the very start
        return f',atrim=end_sample={end}'
    points, unused = '|'.join(map(str, splits[:-1])), [o for o in outputs if o[1] == 'x']
    used = [o for o in outputs if o[1] == 'k']
    return (
        f",atrim=end_sample={end},asegment=samples='{points}'{''.join(outputs)}"
        + ''.join(f';{o}anullsink' for o in unused)
        + f';{"".join(used)}concat=n={len(used)}:v=0:a=1'
    )


def _dealt(data, spans):
    """``[(start, part of data)]``: what was decoded for each span; a source that ends early leaves the rest short."""
    parts, at = [], 0
    for a, b in spans:
        parts.append((a, data[at : at + b - a]))
        at += b - a
    return parts


def _part_with(parts, first):
    """The ``(start, data)`` that holds ``first``."""
    return next(part for part in reversed(parts) if part[0] <= first)


def frames(tools, path, width, height, *, fmt='yuv444p', fps=None, canvas=None, spans=None):
    """Decoded thumbnails, shape (n, planes, height, width) uint8; ``yuv444p`` keeps code values (no matrix).

    ``canvas``: ``(width, height, fit)`` to put the picture on first, as the renderer does.
    ``spans``: frame ranges (from ``_joined``) to keep, as ``[(first frame, thumbnails)]``. The file is still
    read once from its start, so they are the same pictures; what the caller has no use for is never held.
    """
    np = numpy()
    key = _cached(path, 'video', width, height, fmt, str(fps), canvas, spans)
    if key in _CACHE:
        return _CACHE[key]
    chain = f'fps={fps}:start_time=0,' if fps else ''
    if spans is not None:
        picks = '+'.join(f'between(n,{a},{b - 1})' for a, b in spans)
        chain += f"trim=end_frame={spans[-1][1]},select='{picks}',"
    chain += (canvas_filter(*canvas) + ',' if canvas else '') + f'scale={width}:{height}:flags=area,format={fmt}'
    pace = [] if spans is None else ['-fps_mode', 'passthrough']  # no copies to fill the gaps between spans
    raw = tools.ff_bytes(['-i', str(path), '-map', '0:v:0', '-vf', chain, *pace, '-f', 'rawvideo', '-'])
    planes = {'yuv444p': 3, 'gray': 1}[fmt]
    size = planes * width * height
    data = np.frombuffer(raw, np.uint8)[: len(raw) // size * size].reshape(-1, planes, height, width)
    return _remember(key, data if spans is None else _dealt(data, spans))


def sound(tools, path, rate=48000, *, spans=None):
    """Mono float32 samples on the file's own clock: a stream that starts late is padded with silence.

    ``spans``: sample ranges to keep, as ``[(first sample, samples)]``; they may start earlier and end later.
    """
    np = numpy()
    spans = None if spans is None else _joined(spans, rate)
    key = _cached(path, 'audio', rate, spans)
    if key in _CACHE:
        return _CACHE[key]
    chain = f'aresample={rate}:async=1:min_hard_comp=0.001:first_pts=0'
    chain += '' if spans is None else _only_samples(spans)
    raw = tools.ff_bytes(['-i', str(path), '-map', '0:a:0', '-af', chain, '-ac', '1', '-f', 'f32le', '-'])
    data = np.frombuffer(raw, '<f4').astype(np.float64)
    return _remember(key, data if spans is None else _dealt(data, spans))


def has_audio(tools, path):
    return any(s.get('codec_type') == 'audio' for s in tools.probe(str(path))['streams'])


# ---------------------------------------------------------------- plan geometry


def cut_times(norm):
    """Output seconds of every picture cut (start of each clip after the first)."""
    return [float(Fraction(c['output_start_frame']) / Fraction(norm['fps'])) for c in norm['clips'][1:]]


def _planned_source_seconds(norm, clip, output_frame):
    fps = Fraction(norm['fps'])
    mapping = clip['source_to_output_map']
    return Fraction(str(mapping['source_start'])) + (
        Fraction(output_frame - clip['output_start_frame']) / fps
    ) * Fraction(clip['speed'])


def _source_frame(norm, clip, output_frame):
    """Source frame index (at the plan's rate) shown at an output frame of ``clip``.

    The renderer trims at the planned source time and keeps the first frame at or after it, so the
    picture can lead the planned time by up to one frame.
    """
    seconds = _planned_source_seconds(norm, clip, output_frame)
    return int(math.ceil(seconds * Fraction(norm['fps']) - Fraction(1, 1000)))


def _source_shape(norm, clip):
    streams = norm['sources'][clip['source_id']]['media']['streams']
    return display_size(next(s for s in streams if s['codec_type'] == 'video'))


def planned_pictures(tools, norm, clip, width, height, *, fmt='yuv444p', margin=0):
    """``(first, thumbnails)`` of the clip's source at the plan's rate, on the canvas as the renderer puts them there.

    ``first`` is the source frame the thumbnails start at: they hold what the plan shows of this source with
    ``margin`` frames and a little more on either side, not all of a long recording.
    """
    spans = []
    for c in norm['clips']:
        if c['source_id'] == clip['source_id']:
            reach = margin + math.ceil(Fraction(c['speed'])) + 1
            a, b = (_source_frame(norm, c, f) for f in (c['output_start_frame'], c['output_end_frame'] - 1))
            spans.append((a - reach, b + reach + 1))
    spans = _joined(spans, math.ceil(Fraction(norm['fps'])))
    w, h = _source_shape(norm, clip)
    # A source shaped like the canvas gets no bars and loses nothing.
    canvas = None if w * norm['height'] == h * norm['width'] else (norm['width'], norm['height'], norm['fit'])
    path = norm['sources'][clip['source_id']]['path']
    parts = frames(tools, path, width, height, fmt=fmt, fps=str(Fraction(norm['fps'])), canvas=canvas, spans=spans)
    return _part_with(parts, max(0, _source_frame(norm, clip, clip['output_start_frame'])))


def _picture_box(norm, clip, width, height, rows):
    """Thumbnail ``(rows, columns)`` that hold picture: ``rows`` without the bars ``contain`` adds."""
    w, h = _source_shape(norm, clip)
    grow = min(Fraction(norm['width'], w), Fraction(norm['height'], h)) if norm['fit'] == 'contain' else None
    share = (1, 1) if grow is None else (w * grow / norm['width'], h * grow / norm['height'])
    (x0, x1), (y0, y1) = (
        (math.ceil((1 - part) / 2 * size), math.floor((1 + part) / 2 * size))
        for part, size in zip(share, (width, height), strict=True)
    )
    y0, y1 = max(y0, rows[0]), min(y1, rows[1])
    return ((y0, y1), (x0, x1)) if y0 < y1 and x0 < x1 else (rows, (0, width))


def _speed_one(clip):
    return Fraction(clip.get('speed', '1')) == 1


# ---------------------------------------------------------------- speech


def kept_spans(norm, source_id):
    spans = []
    for clip in norm['clips']:
        if clip['source_id'] == source_id and not clip.get('mute'):
            mapping = clip['source_to_output_map']
            spans.append((float(mapping['source_start']), float(mapping['source_end'])))
    return spans


def kept_words(norm, source_id, transcript, margin=0.0):
    """Words of ``transcript`` heard in the output: fully inside one kept source span."""
    spans = kept_spans(norm, source_id)
    return [
        w for w in transcript['words'] if any(a - margin <= w['start'] and w['end'] <= b + margin for a, b in spans)
    ]


def cut_in_word(norm, transcripts, thresholds):
    """No clip edge lies inside a word (more than the margin from both of its edges)."""
    margin = thresholds['word_interior_margin_seconds']
    rows, edges = [], 0
    for clip in norm['clips']:
        transcript = transcripts.get(clip['source_id'])
        if transcript is None:
            continue
        mapping = clip['source_to_output_map']
        for edge, at in (('in', float(mapping['source_start'])), ('out', float(mapping['source_end']))):
            edges += 1
            inside = [w for w in transcript['words'] if w['start'] + margin < at < w['end'] - margin]
            if inside:
                word = inside[0]
                rows.append(
                    _row(
                        f'a5.cut-in-word:{clip["id"]}:{edge}',
                        'failed',
                        source_time=round(at, 4),
                        word=word['id'],
                        word_span=[word['start'], word['end']],
                        depth=round(min(at - word['start'], word['end'] - at), 4),
                    )
                )
    if edges == 0:
        return [_row('a5.cut-in-word', 'not_applicable', reason='no clip comes from a transcribed source')]
    if not rows:
        rows.append(_row('a5.cut-in-word', 'passed', edges=edges, margin=margin))
    return rows


def must_keep(norm, transcripts, items, thresholds):
    """Each must-keep item (word ids or a text) is heard in full, in order."""
    if not items:
        return [_row('a5.must-keep', 'not_applicable', reason='the task names no must-keep sentence')]
    rows = []
    for item in items:
        source_id = item.get('source_id') or next(iter(transcripts), None)
        transcript = transcripts.get(source_id)
        if transcript is None:
            rows.append(_row('a5.must-keep:' + item['id'], 'not_run', reason='no transcript for ' + str(source_id)))
            continue
        heard = kept_words(norm, source_id, transcript)
        heard_ids = {w['id'] for w in heard}
        if item.get('word_ids'):
            missing = [w for w in item['word_ids'] if w not in heard_ids]
            ok = not missing
            detail = {'missing_word_ids': missing}
        else:
            text = ''.join(w['text'] for w in heard)
            ok = _plain(item['text']) in _plain(text)
            detail = {'text': item['text']}
        rows.append(_row('a5.must-keep:' + item['id'], 'passed' if ok else 'failed', **detail))
    return rows


def _plain(text):
    return ''.join(ch for ch in text if ch not in PUNCTUATION and not ch.isspace())


def edit_distance(a, b):
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def kept_text(expected_text, recognized_output, recognized_source, thresholds):
    """Kept text against a recogniser: output and source transcribed by the same engine.

    Comparing the output's recognition with the source's recognition of the kept spans keeps the
    recogniser's own errors out of the verdict. Without both, the check does not run.
    """
    if recognized_output is None or recognized_source is None:
        return [
            _row(
                'a5.kept-text',
                'not_run',
                reason='no same-engine recognition of the output and the source spans was supplied',
            )
        ]
    want, got = _plain(recognized_source), _plain(recognized_output)
    rate = edit_distance(want, got) / max(len(want), 1)
    limit = thresholds.get('kept_text_max_error_rate', 0.05)
    return [
        _row(
            'a5.kept-text',
            'passed' if rate <= limit else 'failed',
            character_error_rate=round(rate, 4),
            limit=limit,
            expected=_plain(expected_text),
        )
    ]


# ---------------------------------------------------------------- picture


def _distance(a, b):
    np = numpy()
    return float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16))))


def _inside(frame, within):
    return within is None or any(a <= frame < b for a, b in within)


def planned_frames(tools, norm, width, height):
    """For each output frame, the thumbnail of the source frame the plan puts there (``None`` if none)."""
    mapped = [None] * int(norm['total_frames'])
    for clip in norm['clips']:
        first, src = planned_pictures(tools, norm, clip, width, height)
        for f in range(clip['output_start_frame'], min(clip['output_end_frame'], len(mapped))):
            index = _source_frame(norm, clip, f) - first
            if 0 <= index < len(src):
                mapped[f] = src[index]
    return mapped


def flash_frames(thumbs, cuts, thresholds, *, within=None, planned=None):
    """Runs of 1–2 frames unlike both neighbours: inside a shot (the neighbours agree) or at a cut.

    ``within``: output frame ranges ``[(start, end), ...]`` to judge; runs with no frame there are not reported.
    ``planned``: the planned source thumbnail per output frame (``planned_frames``). A run inside a shot
    that shows exactly what the plan puts there is in the source (a camera flash), not made by the
    edit, and is counted apart; a run at a cut is reported either way.
    """
    n = len(thumbs)
    from_source = 0
    t_min, ratio, longest = (
        thresholds['flash_min_delta'],
        thresholds['flash_sandwich_ratio'],
        int(thresholds['flash_max_frames']),
    )
    found, i = [], 0
    while i < n:
        hit = None
        for length in range(1, longest + 1):
            run = range(i, i + length)
            before, after = i - 1, i + length
            if after >= n and before < 0:
                break
            neighbours = [x for x in (before, after) if 0 <= x < n]
            gaps = [_distance(thumbs[k], thumbs[x]) for k in run for x in neighbours if k < n]
            if not gaps or min(gaps) < t_min or after > n:
                continue
            at_cut = any(i <= c <= after for c in cuts)
            if len(neighbours) == 2:
                agree = _distance(thumbs[before], thumbs[after]) <= ratio * min(gaps)
            else:
                # First or last frames: the two frames beyond the run must agree with each other.
                x, y = (after, after + 1) if before < 0 else (before, before - 1)
                agree = 0 <= y < n and _distance(thumbs[x], thumbs[y]) <= ratio * min(gaps)
            if agree or at_cut:
                hit = {'start_frame': i, 'frames': length, 'min_delta': round(min(gaps), 2), 'at_cut': at_cut}
                break
        if hit:
            in_source = (
                planned is not None
                and not hit['at_cut']
                and all(
                    k < len(planned) and planned[k] is not None and _distance(thumbs[k], planned[k]) < t_min
                    for k in range(i, i + hit['frames'])
                )
            )
            if in_source:
                from_source += 1
            elif any(_inside(k, within) for k in range(i, i + hit['frames'])):
                found.append(hit)
            i += hit['frames']
        else:
            i += 1
    if found:
        return [_row('a5.flash-frames', 'failed', runs=found[:20], count=len(found), source_flashes=from_source)]
    return [_row('a5.flash-frames', 'passed', frames=n, min_delta=t_min, source_flashes=from_source)]


def _black(thumb, thresholds, margin=0.0):
    np = numpy()
    luma = thumb[0]
    return (
        float(luma.mean()) <= thresholds['black_mean_max'] + margin
        and float(np.percentile(luma, 90)) <= thresholds['black_p90_max'] + margin
    )


def _planned_black(source, clip, index, thresholds):
    """Is the planned frame ``source[index]`` black? One output frame of slack in time, and a little in level."""
    reach = max(1, math.ceil(Fraction(clip['speed'])))
    near = range(max(0, index - reach), min(len(source), index + reach + 1))
    return any(_black(source[k], thresholds, thresholds['black_source_margin']) for k in near)


def black_frames(tools, output, norm, thresholds, *, within=None):
    """Near-black output frames where the planned source frame is not black (``within`` as in ``flash_frames``).

    Every black frame is held against its own planned frame: a black opening in the source explains
    the opening and nothing after it.
    """
    out = frames(tools, output, 64, 36)
    unplanned, planned, clip, first, src = [], 0, None, 0, None
    for f in range(len(out)):
        if not _inside(f, within) or not _black(out[f], thresholds):
            continue
        if clip is None or not clip['output_start_frame'] <= f < clip['output_end_frame']:
            clip = next((c for c in norm['clips'] if c['output_start_frame'] <= f < c['output_end_frame']), None)
            first, src = (0, None) if clip is None else planned_pictures(tools, norm, clip, 64, 36)
        if clip is not None and _planned_black(src, clip, _source_frame(norm, clip, f) - first, thresholds):
            planned += 1
            continue
        name, last = clip['id'] if clip else None, unplanned[-1] if unplanned else None
        if last and last['clip'] == name and last['start_frame'] + last['frames'] == f:
            last['frames'] += 1
        else:
            unplanned.append({'start_frame': f, 'frames': 1, 'clip': name})
    if unplanned:
        return [_row('a5.black-frames', 'failed', runs=unplanned[:20], count=len(unplanned))]
    return [_row('a5.black-frames', 'passed', frames=len(out), planned_black_frames=planned)]


def _lab_from_yuv(np, thumb, region):
    """Median CIELAB of a yuv444p thumbnail region (rows, columns); BT.709 limited range, BT.1886 display."""
    (y0, y1), (x0, x1) = region
    y = (thumb[0, y0:y1, x0:x1].astype(float) - 16) / 219
    u = (thumb[1, y0:y1, x0:x1].astype(float) - 128) / 224
    v = (thumb[2, y0:y1, x0:x1].astype(float) - 128) / 224
    rgb = np.stack([y + 1.5748 * v, y - 0.1873 * u - 0.4681 * v, y + 1.8556 * u], axis=-1).reshape(-1, 3)
    lab, _ = lab_from_rgb01(np.clip(rgb, 0, 1))
    return np.median(lab, axis=0)


def colour_cast(tools, output, norm, thresholds, *, samples=5):
    """Per clip: median CIELAB of output frames against the planned source frames (ΔE2000)."""
    np = numpy()
    out = frames(tools, output, 64, 36)
    rows, worst = [], 0.0
    for clip in norm['clips']:
        if clip['frames'] < 3:
            continue
        first, src = planned_pictures(tools, norm, clip, 64, 36)
        region = _picture_box(norm, clip, 64, 36, (4, 25))  # rows above the caption band
        picks = np.linspace(
            clip['output_start_frame'] + 1, clip['output_end_frame'] - 2, num=min(samples, clip['frames'] - 2)
        )
        deltas = []
        for f in sorted({int(round(x)) for x in picks}):
            s = _source_frame(norm, clip, f) - first
            if f < len(out) and 0 <= s < len(src):
                deltas.append(float(ciede2000(_lab_from_yuv(np, out[f], region), _lab_from_yuv(np, src[s], region))[0]))
        if not deltas:
            continue
        delta = float(np.median(deltas))
        worst = max(worst, delta)
        if delta > thresholds['colour_delta_e_max']:
            rows.append(_row('a5.colour-cast:' + clip['id'], 'failed', median_delta_e2000=round(delta, 3)))
    if not rows:
        rows.append(
            _row(
                'a5.colour-cast',
                'passed',
                max_median_delta_e2000=round(worst, 3),
                limit=thresholds['colour_delta_e_max'],
            )
        )
    return rows


# ---------------------------------------------------------------- sound


def _local_ratio(np, signal, n, win, guard, context):
    """Peak of ``signal`` within ``win`` of sample ``n`` over the 99.5th percentile of its surroundings."""
    a, b = max(0, n - win), min(len(signal), n + win + 1)
    if a >= b:
        return None, None
    peak = float(signal[a:b].max())
    around = np.concatenate([signal[max(0, n - context) : max(0, n - guard)], signal[n + guard : n + context]])
    base = float(np.percentile(around, 99.5)) if around.size else 0.0
    return peak, peak / max(base, 1e-6)


def cut_clicks(samples, rate, cuts, thresholds):
    """A pop at a cut: a jump far above the local slope, or a kink far above the local curvature.

    The slope (first difference) finds loud steps in a pause. Next to speech the voice's own slope
    hides a small step; the curvature (second difference) weighs a broadband click above a voice's
    lower harmonics, so it still stands out. Both need a jump of ``click_abs_min`` at the cut.
    """
    np = numpy()
    if samples is None or not len(samples):
        return [_row('a5.cut-clicks', 'not_applicable', reason='no sound')]
    if not cuts:
        return [_row('a5.cut-clicks', 'not_applicable', reason='no cut')]
    slope = np.abs(np.diff(samples, prepend=samples[:1]))
    curvature = np.abs(np.diff(samples, n=2, prepend=samples[:2]))
    win, guard, context = (int(rate * thresholds['click_window_seconds']), int(rate * 0.01), int(rate * 0.06))
    found, worst, worst_curvature = [], 0.0, 0.0
    for at in cuts:
        n = int(round(at * rate))
        peak, ratio = _local_ratio(np, slope, n, win, guard, context)
        if peak is None:
            continue
        _, bend = _local_ratio(np, curvature, n, win, guard, context)
        audible = peak >= thresholds['click_abs_min']
        worst = max(worst, ratio if audible else 0.0)
        worst_curvature = max(worst_curvature, bend if audible else 0.0)
        if audible and (ratio >= thresholds['click_ratio_min'] or bend >= thresholds['click_curvature_ratio_min']):
            found.append(
                {
                    'cut_seconds': round(at, 4),
                    'jump': round(peak, 4),
                    'ratio': round(ratio, 2),
                    'curvature_ratio': round(bend, 2),
                }
            )
    if found:
        return [_row('a5.cut-clicks', 'failed', clicks=found, count=len(found))]
    return [
        _row(
            'a5.cut-clicks',
            'passed',
            cuts=len(cuts),
            worst_ratio=round(worst, 2),
            worst_curvature_ratio=round(worst_curvature, 2),
        )
    ]


def _envelope(np, samples, rate, step):
    hop = int(rate * step)
    usable = len(samples) // hop * hop
    return np.sqrt(np.mean(samples[:usable].reshape(-1, hop) ** 2, axis=1))


def _best_lag(np, out, src, search):
    """Lag (in steps) of ``out`` inside ``src``, where ``src`` is ``out``'s planned span widened by ``search``."""
    a = out - out.mean()
    norm_a = float(np.sqrt(np.sum(a**2))) or 1.0
    scores = []
    for lag in range(0, len(src) - len(out) + 1):
        b = src[lag : lag + len(out)]
        b = b - b.mean()
        scores.append(float(np.dot(a, b)) / (norm_a * (float(np.sqrt(np.sum(b**2))) or 1.0)))
    best = int(np.argmax(scores))
    return best - search, scores[best]


def av_offset(tools, output, norm, thresholds):
    """Sound against picture: each clip's sound lag and picture lag relative to the planned source span."""
    np = numpy()
    if not has_audio(tools, output):
        return [_row('a5.av-offset', 'not_applicable', reason='output has no sound')]
    fps = Fraction(norm['fps'])
    rate, step = 16000, 0.002
    search = thresholds['av_search_seconds']
    out_audio = sound(tools, output, rate)
    out_pic = frames(tools, output, 32, 18, fmt='gray')
    measured, skipped, heard = [], [], {}  # {source: {clip: (first sample, samples to compare, end)}}
    for clip in norm['clips']:
        length = (clip['output_end_frame'] - clip['output_start_frame']) / float(fps)
        if (
            _speed_one(clip)
            and not clip.get('mute')
            and length >= thresholds['av_min_clip_seconds']
            and has_audio(tools, norm['sources'][clip['source_id']]['path'])
        ):
            o0, o1, s0 = (
                float(clip['source_to_output_map'][k]) for k in ('output_start', 'output_end', 'source_start')
            )
            lo, size = int((s0 - search) * rate), int((o1 - o0 + 2 * search) * rate)
            if lo >= 0:
                end = max(lo + size, int((s0 + (o1 - o0) + search) * rate))
                heard.setdefault(clip['source_id'], {})[clip['id']] = (lo, size, end)
    for clip in norm['clips']:
        wanted = heard.get(clip['source_id'], {})
        if clip['id'] not in wanted:
            skipped.append(clip['id'])
            continue
        lo, size, end = wanted[clip['id']]
        spans = [(a, b) for a, _, b in wanted.values()]
        start, src_audio = _part_with(sound(tools, norm['sources'][clip['source_id']]['path'], rate, spans=spans), lo)
        if end > start + len(src_audio):  # the source ends before the search does
            skipped.append(clip['id'])
            continue
        o0, o1 = (float(clip['source_to_output_map'][k]) for k in ('output_start', 'output_end'))
        pad = int(search / step)
        out_env = _envelope(np, out_audio[int(o0 * rate) : int(o1 * rate)], rate, step)
        src_env = _envelope(np, src_audio[lo - start : lo - start + size], rate, step)
        if len(src_env) < len(out_env) + 1 or float(out_env.std()) == 0:
            skipped.append(clip['id'])
            continue
        lag_a, peak = _best_lag(np, out_env, src_env, pad)
        # Picture lag in frames over the same span.
        search_frames = int(round(search * float(fps)))
        shift, src_pic = planned_pictures(tools, norm, clip, 32, 18, fmt='gray', margin=search_frames)
        first, last = clip['output_start_frame'], clip['output_end_frame']
        base = _source_frame(norm, clip, first)
        costs = {}
        for lag in range(-search_frames, search_frames + 1):
            if base + lag < 0 or base + lag + (last - first) > shift + len(src_pic) or last > len(out_pic):
                continue
            at = base + lag - shift
            shown = src_pic[at : at + (last - first)]
            costs[lag] = float(np.mean(np.abs(out_pic[first:last].astype(np.int16) - shown.astype(np.int16))))
        picture_lag, picture_known = 0, False
        if costs:
            best = min(costs, key=costs.get)
            values = sorted(costs.values())
            picture_known = len(values) > 2 and costs[best] < 0.7 * values[len(values) // 2]
            picture_lag = best if picture_known else 0
        # Positive: the picture shows later source content than the sound (picture leads).
        picture_lead = float(Fraction(base + picture_lag) / fps - _planned_source_seconds(norm, clip, first))
        offset = picture_lead - lag_a * step
        measured.append(
            {
                'clip': clip['id'],
                'sound_lag': round(lag_a * step, 4),
                'picture_lag_frames': picture_lag,
                'picture_lag_known': picture_known,
                'picture_lead': round(picture_lead, 4),
                'peak': round(peak, 3),
                'offset': round(offset, 4),
            }
        )
    reliable = [m for m in measured if m['peak'] >= thresholds['av_audio_peak_min']]
    if not reliable:
        return [
            _row(
                'a5.av-offset', 'not_run', reason='no clip long enough with a measurable sound pattern', skipped=skipped
            )
        ]
    # The renderer's own frame quantisation lets the picture lead by up to one frame; that much is allowed.
    low, high = -thresholds['av_offset_max_seconds'], thresholds['av_offset_max_seconds'] + 1 / float(fps)
    bad = [m for m in reliable if not low <= m['offset'] <= high]
    worst = max(reliable, key=lambda m: abs(m['offset']))['offset']
    return [
        _row(
            'a5.av-offset',
            'failed' if bad else 'passed',
            worst_offset=round(worst, 4),
            allowed=[round(low, 4), round(high, 4)],
            clips=reliable,
            skipped=skipped,
        )
    ]


def integrated_loudness(tools, path, folder):
    """EBU R128 integrated loudness through the pinned FFmpeg (``ebur128`` metadata)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / 'loudness.txt'
    if target.exists():
        target.unlink()
    tools.ff(
        [
            '-i',
            str(path),
            '-map',
            '0:a:0',
            '-af',
            'ebur128=metadata=1,ametadata=mode=print:key=lavfi.r128.I:file=loudness.txt',
            '-f',
            'null',
            '-',
        ],
        cwd=folder,
    )
    values = [
        line.split('=', 1)[1]
        for line in target.read_text(encoding='utf-8').splitlines()
        if line.startswith('lavfi.r128.I=')
    ]
    if not values:
        raise ContractError('LOUDNESS_UNMEASURED')
    return float(values[-1])


def loudness(tools, output, folder, thresholds):
    target = thresholds.get('loudness_target_lufs')
    if target is None:
        return [_row('a5.loudness', 'not_applicable', reason='the acceptance profile sets no loudness target')]
    if not has_audio(tools, output):
        return [_row('a5.loudness', 'failed', reason='no sound to measure', target_lufs=target)]
    value = integrated_loudness(tools, output, folder)
    ok = abs(value - target) <= thresholds['loudness_tolerance_lu']
    return [
        _row(
            'a5.loudness',
            'passed' if ok else 'failed',
            integrated_lufs=round(value, 2),
            target_lufs=target,
            tolerance_lu=thresholds['loudness_tolerance_lu'],
        )
    ]


# ---------------------------------------------------------------- captions


def document_cues(document, norm):
    """Cue windows in output seconds, computed without the document validator (which refuses overlaps)."""
    clips = {c['id']: c for c in norm['clips']}
    cues = []
    for cid, cue in document.get('captions', {}).items():
        clip = clips.get(cue['clip_id'])
        if clip is None:
            continue
        start = clip['output_start'] + float(cue['start'])
        cues.append({'id': cid, 'start': start, 'end': clip['output_start'] + float(cue['end']), 'text': cue['text']})
    return sorted(cues, key=lambda c: (c['start'], c['end']))


def caption_timing(cues, thresholds, *, only=None):
    """Overlap, characters per second and per line, and Chinese line-start/line-end punctuation.

    Characters are full-width ones: two letters or digits count as one.
    """
    if not cues:
        return [_row('a5.caption-timing', 'not_applicable', reason='no captions')]
    rows = []
    for a, b in zip(cues, cues[1:], strict=False):
        if b['start'] < a['end'] - 1e-3 and (only is None or {a['id'], b['id']} & set(only)):
            rows.append(
                _row(
                    f'a5.caption-overlap:{a["id"]}:{b["id"]}', 'failed', overlap_seconds=round(a['end'] - b['start'], 3)
                )
            )
    for cue in cues:
        if only is not None and cue['id'] not in only:
            continue
        lines = cue['text'].replace('\\N', '\n').split('\n')
        chars = width(_plain(cue['text']))
        length = max(cue['end'] - cue['start'], 1e-3)
        cps = chars / length
        if cps > thresholds['caption_max_cps']:
            rows.append(
                _row('a5.caption-cps:' + cue['id'], 'failed', cps=round(cps, 2), limit=thresholds['caption_max_cps'])
            )
        longest = max(width(_plain(line)) for line in lines)
        if longest > thresholds['caption_max_cpl']:
            rows.append(_row('a5.caption-cpl:' + cue['id'], 'failed', cpl=longest, limit=thresholds['caption_max_cpl']))
        bad = [
            line
            for line in lines
            if line.strip() and (line.strip()[0] in NO_LINE_START or line.strip()[-1] in NO_LINE_END)
        ]
        if len(lines) > 1 and bad:
            rows.append(_row('a5.caption-punctuation:' + cue['id'], 'failed', lines=bad))
    if not rows:
        rows.append(_row('a5.caption-timing', 'passed', cues=len(cues) if only is None else len(only)))
    return rows


def safe_area_constraints(width, height, margins, protected=()):
    """``caption-layout/1`` constraints: the band is the safe area, the margins are protected strips.

    ``protected``: regions the request names (``{"id", "rect"}``, a title, a logo). The band shrinks
    vertically to clear each one: a region in the upper half pushes its top down, one in the lower
    half pulls its bottom up. The regions stay protected, so glyphs touching them fail.
    """
    left, top, right, bottom = (int(round(m * s)) for m, s in zip(margins, (width, height, width, height), strict=True))
    upper, lower = top, height - bottom
    for region in protected:
        r = region['rect']
        if r['y'] + r['height'] / 2 < height / 2:
            upper = max(upper, r['y'] + r['height'])
        else:
            lower = min(lower, r['y'])
    band = {'x': left, 'y': upper, 'width': width - left - right, 'height': max(1, lower - upper)}
    strips = []
    for strip_id, rect in (
        ('left', (0, 0, left, height)),
        ('right', (width - right, 0, right, height)),
        ('top', (left, 0, width - left - right, top)),
        ('bottom', (left, height - bottom, width - left - right, bottom)),
    ):
        if rect[2] > 0 and rect[3] > 0:
            strips.append({'id': strip_id, 'rect': dict(zip(('x', 'y', 'width', 'height'), rect, strict=True))})
    strips += [{'id': 'named:' + str(region['id']), 'rect': dict(region['rect'])} for region in protected]
    return {
        'schema': 'caption-layout/1',
        'canvas': {'width': width, 'height': height},
        'subtitle_band': band,
        'protected_regions': strips,
    }


def caption_safe_area(tools, document, folder, thresholds, *, only=None, protected=()):
    """Actual libass glyph coverage of each cue inside the safe area and clear of ``protected`` regions."""
    if not document.get('captions'):
        return [_row('a5.caption-safe-area', 'not_applicable', reason='no captions')]
    from caption_layout import check as layout_check

    doc = copy.deepcopy(document)
    if only is not None:
        doc['captions'] = {k: v for k, v in doc['captions'].items() if k in only}
        if not doc['captions']:
            return [_row('a5.caption-safe-area', 'not_applicable', reason='no caption in scope')]
    width, height = doc['plan']['width'], doc['plan']['height']
    constraints = safe_area_constraints(width, height, thresholds['caption_safe_margins'], protected)
    try:
        result = layout_check(doc, constraints, Path(folder), tools)
    except ContractError as exc:
        code = str(exc).split(':', 1)[0]
        if code in (
            'LAYOUT_GLYPHS_CLIPPED',
            'LAYOUT_CANVAS_EDGE_UNSAFE',
            'LAYOUT_GLYPHS_OUTSIDE_DECLARED_BAND',
            'LAYOUT_ACTUAL_PIXELS_OVERLAP',
        ):
            return [_row('a5.caption-safe-area', 'failed', code=code, band=constraints['subtitle_band'])]
        return [_row('a5.caption-safe-area', 'not_run', reason='layout measurement refused: ' + str(exc))]
    boxes = [o['bbox'] for o in result['observations']]
    return [
        _row(
            'a5.caption-safe-area',
            'passed',
            cues=len(boxes),
            band=constraints['subtitle_band'],
            union_bbox=[
                min(b[0] for b in boxes),
                min(b[1] for b in boxes),
                max(b[2] for b in boxes),
                max(b[3] for b in boxes),
            ],
        )
    ]


# ---------------------------------------------------------------- frozen intervals

_DCT: dict = {}


PHASH_STRUCTURE_FLOOR = 200.0


def phash(gray):
    """64-bit DCT perceptual hash of a 32x32 grey image, or None for a flat image.

    A flat frame has no low-frequency structure, so its hash bits are encoder noise; such frames are
    compared by mean level only.
    """
    np = numpy()
    if 32 not in _DCT:
        n = np.arange(32)
        _DCT[32] = np.cos(np.pi * (2 * n[None, :] + 1) * n[:, None] / 64)
    c = _DCT[32]
    low = (c @ gray.astype(float) @ c.T)[:8, :8].flatten()
    if float(np.max(np.abs(low[1:]))) < PHASH_STRUCTURE_FLOOR:
        return None
    return low[1:] > np.median(low[1:])


def _spectral_levels(np, samples, size=2048):
    hop = size // 2
    if len(samples) < size:
        return None
    window = np.hanning(size)
    count = 1 + (len(samples) - size) // hop
    frames_ = np.stack([samples[i * hop : i * hop + size] * window for i in range(count)])
    power = np.abs(np.fft.rfft(frames_, axis=1)) ** 2 + 1e-20
    return 10 * np.log10(power)


def frozen_sound(base, candidate, thresholds):
    """Median per-bin level change over time; bins within ``range`` dB of the loudest bin count."""
    np = numpy()
    n = min(len(base), len(candidate))
    if n < 4096:
        return None
    a, b = _spectral_levels(np, base[:n]), _spectral_levels(np, candidate[:n])
    level = np.median(a, axis=0)
    keep = level >= level.max() - thresholds['frozen_spectral_range_db']
    change = np.median(b - a, axis=0)[keep]
    return float(np.max(np.abs(change))) if change.size else 0.0


def frozen_interval(tools, base_video, candidate_video, pairs, thresholds, *, fps, compare_sound=True, samples=5):
    """Frozen windows of two renders: spectral sound level and perceptual picture hash per window."""
    np = numpy()
    if not pairs:
        return [_row('a5.frozen-interval', 'not_applicable', reason='no frozen window')]
    rate = 48000
    xa = sound(tools, base_video, rate) if compare_sound else None
    xb = sound(tools, candidate_video, rate) if compare_sound else None
    pa, pb = frames(tools, base_video, 32, 32, fmt='gray'), frames(tools, candidate_video, 32, 32, fmt='gray')
    fps = float(Fraction(str(fps)))
    rows = []
    for clip_id, (a0, a1), (b0, b1) in pairs:
        detail = {}
        ok = True
        if compare_sound:
            change = frozen_sound(
                xa[int(round(a0 * rate)) : int(round(a1 * rate))],
                xb[int(round(b0 * rate)) : int(round(b1 * rate))],
                thresholds,
            )
            detail['spectral_change_db'] = None if change is None else round(change, 3)
            ok &= change is None or change <= thresholds['frozen_spectral_tolerance_db']
        bits, means = 0, 0.0
        for k in np.linspace(0.15, 0.85, samples):
            fa, fb = int((a0 + k * (a1 - a0)) * fps), int((b0 + k * (b1 - b0)) * fps)
            if fa < len(pa) and fb < len(pb):
                ha, hb = phash(pa[fa][0]), phash(pb[fb][0])
                if (ha is None) != (hb is None):
                    bits = max(bits, 64)
                elif ha is not None:
                    bits = max(bits, int(np.sum(ha != hb)))
                means = max(means, abs(float(pa[fa][0].mean()) - float(pb[fb][0].mean())))
        ok &= bits <= thresholds['frozen_phash_max_bits'] and means <= thresholds['frozen_luma_tolerance']
        rows.append(
            _row(
                'a5.frozen-interval:' + clip_id,
                'passed' if ok else 'failed',
                phash_bits=bits,
                mean_level_delta=round(means, 3),
                sound='compared' if compare_sound else 'not compared',
                **detail,
            )
        )
    return rows


# ---------------------------------------------------------------- highlights and music


def highlight_coverage(segments, peaks, target_seconds, thresholds):
    """Total duration within tolerance of the target; every peak candidate inside a chosen segment."""
    total = sum(b - a for a, b in segments)
    rows = [
        _row(
            'a5.highlight-duration',
            'passed' if abs(total - target_seconds) <= thresholds['highlight_duration_tolerance_seconds'] else 'failed',
            total=round(total, 3),
            target=target_seconds,
        )
    ]
    covered = [p for p in peaks if any(a <= p <= b for a, b in segments)]
    share = len(covered) / len(peaks) if peaks else 1.0
    rows.append(
        _row(
            'a5.highlight-peaks',
            'passed' if share >= thresholds['highlight_peak_coverage_min'] else 'failed',
            covered=len(covered),
            peaks=len(peaks),
            share=round(share, 3),
        )
    )
    return rows


def cuts_on_beats(cuts, beats, thresholds):
    if not cuts:
        return [_row('a5.cuts-on-beats', 'not_applicable', reason='no cut')]
    near = [c for c in cuts if any(abs(c - b) <= thresholds['beat_tolerance_seconds'] for b in beats)]
    share = len(near) / len(cuts)
    return [
        _row(
            'a5.cuts-on-beats',
            'passed' if share >= thresholds['beat_share_min'] else 'failed',
            share=round(share, 3),
            cuts=len(cuts),
            limit=thresholds['beat_share_min'],
        )
    ]
