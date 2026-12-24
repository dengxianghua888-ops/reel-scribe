"""Changed-range preview of an unadopted Work candidate (`changed-range-preview/1`).

``work-render`` with ``preview_range`` renders only the output frames of a candidate that differ from
the current Work, plus every new cut, with a margin on both sides. The frames are found by comparing
the two documents frame by frame, not by trusting a list of edited IDs: each output frame is described
by the source frame it shows, its grade, overlays and captions, and matched to the same source frame in
the current Work.

The excerpt is an ordinary WorkDocument made of the candidate's own pieces, rendered by the same steps
as a full render. Before anything is rendered its frame descriptions are compared with the candidate's;
a difference stops the preview. The comparison is made on the plan, not on pixels, and an excerpt is
never a complete candidate preview: it cannot be adopted, gated or delivered in its place.
"""

import copy
from fractions import Fraction
import json
import math

from contract_core import exact_keys, fingerprint, require

SCHEMA = 'changed-range-preview/1'
MAX_MARGIN_FRAMES = 600
MAX_PIECES = 256  # what one color-consistency-check can sample
SAMPLE_RATE = 48000


def check_request(value):
    exact_keys(value, ['margin_frames', 'include_sound'], ['margin_frames', 'include_sound'])
    margin = value['margin_frames']
    require(type(margin) is int and 0 <= margin <= MAX_MARGIN_FRAMES, 'PREVIEW_RANGE_MARGIN_INVALID')
    require(type(value['include_sound']) is bool, 'PREVIEW_RANGE_SOUND_BOOLEAN_REQUIRED')
    return value


# ---------------------------------------------------------------- what each output frame shows


def _nearest(value):
    """Nearest integer, halves away from zero (FFmpeg's AV_ROUND_NEAR_INF)."""
    whole = math.floor(abs(value) + Fraction(1, 2))
    return whole if value >= 0 else -whole


def _constant_rate(norm, clip):
    """(source rate, time base, first timestamp in ticks) of a constant-rate source, else None."""
    media = norm['sources'][clip['source_id']]['media']
    video = next(s for s in media['streams'] if s.get('codec_type') == 'video')
    clock = clip['selected_video_clock']
    try:
        rate, lowest = Fraction(video['avg_frame_rate']), Fraction(video['r_frame_rate'])
        tick = Fraction(video['time_base'])
        origin = _nearest(Fraction(str(video.get('start_time', 0))) / tick)
    except (KeyError, ValueError, ZeroDivisionError):
        return None
    if rate <= 0 or rate != lowest or len(clock['playback_intervals']) != 1:
        return None
    if abs(Fraction(clock['max_observed_frame_duration']) - 1 / rate) > tick:
        return None
    observed = Fraction(clock['playback_intervals'][0][0])
    nearest = origin * tick + _nearest((observed - origin * tick) * rate) / rate
    return (rate, tick, origin) if abs(observed - nearest) <= tick else None


def _source_frames(norm, clip):
    """The source frame ``timeline_render`` shows at each output frame of ``clip``.

    This repeats FFmpeg's own arithmetic: cut times are read in microseconds and rounded to the source's
    time base, ``trim`` keeps the frames between them, ``setpts`` truncates to whole ticks, ``fps`` puts
    each frame at its nearest output frame, and the first of them becomes frame 0. A source without a
    constant rate is described by planned time instead.
    """
    fps, speed = Fraction(norm['fps']), Fraction(clip['speed'])
    grid = _constant_rate(norm, clip)
    if grid is None:
        start = Fraction(str(clip['start']))
        return [('t', round(float(start + k * speed / fps), 3)) for k in range(clip['frames'])]
    rate, tick, origin = grid

    def stamp(index):
        return origin + _nearest(index / rate / tick)

    def cut(seconds):
        return _nearest(Fraction(math.floor(Fraction(str(seconds)) * 10**6), 10**6) / tick)

    begin, finish = cut(clip['start']), cut(clip['end'])
    index = max(0, math.floor((begin - origin) * tick * rate) - 1)
    while stamp(index) < begin:
        index += 1
    zero = Fraction(str(clip['start'])) / tick
    placed = []
    while stamp(index) < finish and len(placed) <= clip['frames'] * (rate * speed / fps + 1) + 2:
        placed.append((_nearest(math.trunc((stamp(index) - zero) / speed) * tick * fps), index))
        index += 1
    if not placed:
        return [('t', round(float(Fraction(str(clip['start'])) + k * speed / fps), 3)) for k in range(clip['frames'])]
    shown, at = [], 0
    for k in range(clip['frames']):
        while at + 1 < len(placed) and placed[at + 1][0] <= k + placed[0][0]:
            at += 1
        shown.append(('f', placed[at][1]))
    return shown


def _frame_milliseconds(frame, fps):
    """The time libass sees for an output frame: ffmpeg truncates a double computed from MP4 ticks."""
    scale = fps.numerator
    while scale < 10000:
        scale *= 2
    ticks = frame * fps.denominator * (scale // fps.numerator)
    return int(ticks * (1.0 / scale) * 1000)


def _visible_frames(cue, fps, total):
    """Half-open output frames that show a burned cue, from the centisecond times in the ASS file."""

    def first_at(seconds):
        wanted = round(seconds * 100) * 10
        frame = max(0, math.floor(Fraction(wanted, 1000) * fps) - 1)
        while _frame_milliseconds(frame, fps) < wanted:
            frame += 1
        return min(frame, total)

    return first_at(cue['start']), first_at(cue['end'])


def _heard(clip, frame, fps):
    """The seconds of source sound under an output frame of ``clip``; the last one may run out before it ends."""
    step = Fraction(clip['speed']) / fps
    start = Fraction(str(clip['start'])) + frame * step
    return start, min(start + step, Fraction(str(clip['end'])))


def describe(document, norm, cues, layers):
    """One row per output frame: clip, source picture, look, overlays, captions and own sound.

    ``sound`` is the level and speed of the clip's own sound, or None when it is silent; ``heard`` is the
    part of the source it comes from, which moves by less than a frame when a cut does.
    """
    fps, total = Fraction(norm['fps']), norm['total_frames']
    color = document.get('color')
    texture = json.dumps(color.get('texture'), sort_keys=True) if color else None
    shape = [norm['fps'], norm['width'], norm['height'], norm['fit']]
    rows = []
    for clip in norm['clips']:
        source_id = clip['source_id']
        look = None
        if color:
            grades = [color['grades'][g] for g in color['order']]
            targeted = [
                {k: v for k, v in grade.items() if k != 'targets'}
                for grade in grades
                if grade['targets'] == '*' or clip['id'] in grade['targets']
            ]
            look = fingerprint([targeted, color['inputs'].get(source_id) if targeted or texture else None, texture])
        sha = norm['sources'][source_id]['sha256']
        streams = norm['sources'][source_id]['media']['streams']
        silent = clip.get('mute') or clip['gain_db'] <= -120 or all(s.get('codec_type') != 'audio' for s in streams)
        sound = None if silent else (clip['gain_db'], clip['speed'])
        for number, shown in enumerate(_source_frames(norm, clip)):
            rows.append(
                {'clip': clip['id'], 'source': (*shape, sha, *shown), 'look': look, 'overlays': (), 'captions': ()}
                | {'sound': sound, 'heard': _heard(clip, number, fps) if sound else None}
            )
    for layer in layers:
        # Layers come in z order, so the order of the entries carries z; the number itself changes nothing.
        fixed = fingerprint([layer['source']['sha256'], layer['rect'], layer['opacity']])
        for frame in range(layer['start_frame'], layer['end_frame']):
            at = layer['source_start_frame'] + frame - layer['start_frame']
            rows[frame]['overlays'] += ((fixed, at),)
    style = document['caption_style']
    for cue in cues:
        key = fingerprint([cue['text'], cue.get('style_override'), style])
        for frame in range(*_visible_frames(cue, fps, total)):
            rows[frame]['captions'] += (key,)
    return rows


# ---------------------------------------------------------------- comparing two documents


def match(base_rows, rows):
    """For each output frame, the frame of the current Work that shows the same source picture, or None."""
    where = {}
    for index, row in enumerate(base_rows):
        where.setdefault(row['source'], []).append(index)
    matched, previous = [], None
    for row in rows:
        found = where.get(row['source'], [])
        if previous is not None and previous + 1 in found:
            choice = previous + 1
        else:
            same_clip = [i for i in found if base_rows[i]['clip'] == row['clip']]
            choice = next(iter(same_clip or found), None)
        matched.append(choice)
        previous = choice
    return matched


def _track_frames(track, fps, total):
    start = Fraction(str(track['output_start']))
    end = start + Fraction(str(track['end'])) - Fraction(str(track['start']))
    return max(0, math.floor(start * fps)), min(total, math.ceil(end * fps))


def changed_frames(base_rows, rows, matched):
    """{output frame: set of reasons} for everything a viewer would see differently."""
    changed = {}

    def flag(frame, reason):
        changed.setdefault(frame, set()).add(reason)

    for frame, (row, old) in enumerate(zip(rows, matched, strict=True)):
        if old is None:
            flag(frame, 'picture')
            continue
        for part in ('look', 'overlays', 'captions'):
            if row[part] != base_rows[old][part]:
                flag(frame, part)
        before = matched[frame - 1] if frame else -1
        if before is not None and old != before + 1:
            flag(frame, 'cut')
            if frame:
                flag(frame - 1, 'cut')
    if matched[-1] is not None and matched[-1] != len(base_rows) - 1:
        flag(len(rows) - 1, 'cut')
    return changed


def _same_sound(row, other):
    """Whether two frames carry the same source sound at the same level, to within half a sample."""
    if row['sound'] != other['sound']:
        return False
    near = Fraction(1, 2 * SAMPLE_RATE)
    return not row['sound'] or all(abs(a - b) <= near for a, b in zip(row['heard'], other['heard'], strict=True))


def changed_sound(base_rows, rows, matched, diff, base_tracks, tracks, fps):
    """Frames with another clip sound under the same picture, and the extent of every changed audio track."""
    changed = {}
    for frame, (row, old) in enumerate(zip(rows, matched, strict=True)):
        if old is not None and not _same_sound(row, base_rows[old]):
            changed.setdefault(frame, set()).add('sound')
    for track_id in diff['audio_tracks']:
        if track_id in tracks:
            for frame in range(*_track_frames(tracks[track_id], fps, len(rows))):
                changed.setdefault(frame, set()).add('sound')
        if track_id in base_tracks:
            first, last = _track_frames(base_tracks[track_id], fps, len(base_rows))
            for frame, old in enumerate(matched):
                if old is not None and first <= old < last:
                    changed.setdefault(frame, set()).add('sound')
    return changed


# ---------------------------------------------------------------- ranges that can be cut exactly


def _cut_start(clip, frame, fps):
    """Source time of an output frame inside a clip."""
    return Fraction(str(clip['start'])) + (frame - clip['output_start_frame']) * Fraction(clip['speed']) / fps


def _earliest_exact_start(norm, first, last):
    """The latest frame at or before ``first`` where a cut shows the same source frames up to ``last``.

    Cutting inside a clip restarts FFmpeg's frame rounding, so a cut can shift a source frame by one when
    the two rates differ. Positions up to one second earlier are tried; after that, and for a source
    without a constant rate, the range starts with the clip.
    """
    clip = next(c for c in norm['clips'] if c['output_start_frame'] <= first < c['output_end_frame'])
    begin, fps = clip['output_start_frame'], Fraction(norm['fps'])
    if first == begin or _constant_rate(norm, clip) is None:
        return begin
    stop = min(last, clip['output_end_frame'])
    whole = _source_frames(norm, {**clip, 'frames': stop - begin})
    for frame in range(first, max(begin, first - math.ceil(fps)), -1):
        piece = {**clip, 'start': _number(_cut_start(clip, frame, fps)), 'frames': stop - frame}
        if _source_frames(norm, piece) == whole[frame - begin :]:
            return frame
    return begin


def _samples(seconds):
    return round(Fraction(str(seconds)) * SAMPLE_RATE)


def _outside_fades(first, last, tracks, fps, total):
    """Grow a range until none of its ends falls inside a fade of an enveloped track."""
    for track in tracks.values():
        if 'envelope' not in track:
            continue
        begin = Fraction(_samples(track['output_start']), SAMPLE_RATE)
        length = _samples(track['end']) - _samples(track['start'])
        finish = begin + Fraction(length, SAMPLE_RATE)
        fade_in = begin + Fraction(track['envelope']['fade_in_samples'], SAMPLE_RATE)
        fade_out = finish - Fraction(track['envelope']['fade_out_samples'], SAMPLE_RATE)
        for a, b in ((begin, fade_in), (fade_out, finish)):
            low, high = max(0, math.floor(a * fps)), min(total, math.ceil(b * fps))
            if a < b and first < high and low < last:
                first, last = min(first, low), max(last, high)
    return first, last


def _joined(spans):
    ranges = []
    for first, last in spans:
        if ranges and first <= ranges[-1][1]:
            ranges[-1][1] = max(ranges[-1][1], last)
        else:
            ranges.append([first, last])
    return ranges


def merge(frames, margin, norm, tracks, known=()):
    """Merged half-open ranges around the flagged frames, moved outward to exact cut positions."""
    fps, total = Fraction(norm['fps']), norm['total_frames']
    spans = [[max(0, f - margin), min(total, f + margin + 1)] for f in sorted(frames)]
    ranges = _joined(sorted([*spans, *known]))
    while True:
        moved = []
        for first, last in ranges:
            first, last = _outside_fades(first, last, tracks, fps, total)
            moved.append([_earliest_exact_start(norm, first, last), last])
        moved = _joined(sorted(moved))
        while len(moved) > 1 and len(_pieces(norm, moved)) > max(MAX_PIECES, len(norm['clips'])):
            gap = min(range(1, len(moved)), key=lambda i: moved[i][0] - moved[i - 1][1])
            moved[gap - 1 : gap + 1] = [[moved[gap - 1][0], moved[gap][1]]]
        if moved == ranges:
            return ranges
        ranges = moved


# ---------------------------------------------------------------- the excerpt document


def _number(value):
    return int(value) if Fraction(value).denominator == 1 else float(value)


def _pieces(norm, ranges):
    """Clip pieces of every range: (piece ID, clip, first output frame, last, first excerpt frame)."""
    pieces, at = [], 0
    for first, last in ranges:
        for clip in norm['clips']:
            low, high = max(first, clip['output_start_frame']), min(last, clip['output_end_frame'])
            if low < high:
                pieces.append((f'{clip["id"]}#{len(pieces)}', clip, low, high, at + low - first))
        at += last - first
    return pieces


def _plan_clip(piece_id, clip, original, low, high, fps):
    speed = Fraction(clip['speed'])
    start = _cut_start(clip, low, fps)
    count = high - low
    if high == clip['output_end_frame']:
        end = Fraction(str(original['end']))
        frames = round((end - start) * fps / speed)  # half a frame rounds to even, so the parity can change
        if frames != count:
            end += Fraction(1, 10**6) * (1 if frames < count else -1)
    else:
        # Almost half a frame more: a source frame that rounds onto the last output frame is kept.
        most = start + (count + Fraction(1, 2)) * speed / fps - Fraction(2, 10**6)
        end = min(Fraction(str(original['end'])), most)
    return {**original, 'id': piece_id, 'start': _number(start), 'end': _number(end)}


def _plan_track(track, first, last, at, fps):
    """The part of a placed audio track heard in one range, or None."""
    begin, source = _samples(track['output_start']), _samples(track['start'])
    length = _samples(track['end']) - source
    window = round(Fraction(first) / fps * SAMPLE_RATE), round(Fraction(last) / fps * SAMPLE_RATE)
    low, high = max(begin, window[0]), min(begin + length, window[1])
    if high <= low:
        return None
    offset = round(Fraction(at) / fps * SAMPLE_RATE) + low - window[0]
    part = {
        'source': track['source'],
        'start': _number(Fraction(source + low - begin, SAMPLE_RATE)),
        'end': _number(Fraction(source + high - begin, SAMPLE_RATE)),
        'anchor_clip_id': None,
        'offset': _number(Fraction(offset, SAMPLE_RATE)),
        'gain_db': track['gain_db'],
    }
    if 'envelope' in track:
        fades = dict(track['envelope'])
        fades['fade_in_samples'] *= low == begin
        fades['fade_out_samples'] *= high == begin + length
        if fades['fade_in_samples'] or fades['fade_out_samples']:
            part['envelope'] = fades
    return part


def _plan_color(color, pieces):
    """Grades for the pieces. Declared protections and limits stay with the full render."""
    grades = {}
    for grade_id, grade in color['grades'].items():
        targets = grade['targets']
        if targets != '*':
            targets = [piece_id for piece_id, clip, *_ in pieces if clip['id'] in targets]
        if targets:
            grades[grade_id] = {**copy.deepcopy(grade), 'targets': targets}
    used = {clip['source_id'] for _, clip, *_ in pieces}
    result = {
        'schema': color['schema'],
        'inputs': {k: v for k, v in color['inputs'].items() if k in used},
        'grades': grades,
        'order': [g for g in color['order'] if g in grades],
    }
    if 'texture' in color:
        result['texture'] = copy.deepcopy(color['texture'])
    return result


def excerpt(document, norm, cues, tracks, layers, ranges):
    """(excerpt WorkDocument, output frame of the candidate for each excerpt frame)."""
    fps, total = Fraction(norm['fps']), norm['total_frames']
    pieces = _pieces(norm, ranges)
    originals = {c['id']: c for c in document['plan']['clips']}
    used = {clip['source_id'] for _, clip, *_ in pieces}
    plan = {
        **{k: v for k, v in document['plan'].items() if k not in ('sources', 'clips')},
        'sources': {k: v for k, v in document['plan']['sources'].items() if k in used},
        'clips': [_plan_clip(name, clip, originals[clip['id']], a, b, fps) for name, clip, a, b, _ in pieces],
        'allow_source_reuse': True,  # neighbouring pieces may share the half frame kept at a cut
    }
    captions, audio, overlays, frames = {}, {}, {}, []
    length = sum(b - a for a, b in ranges)
    anchor = pieces[0][0]
    for number, (first, last) in enumerate(ranges):
        at = len(frames)
        frames.extend(range(first, last))
        for cue in cues:
            shown, hidden = _visible_frames(cue, fps, total)
            low, high = max(first, shown), min(last, hidden)
            if low < high:
                # Between two frames, so centisecond rounding cannot move the cue to another frame.
                start = max(Fraction(0), (at + low - first - Fraction(1, 2)) / fps)
                end = min(length / fps, (at + high - first - Fraction(1, 2)) / fps)
                if at + high - first == length:
                    end = length / fps
                captions[f'{cue["id"]}#{number}'] = {
                    'clip_id': anchor,
                    'start': _number(start),
                    'end': _number(end),
                    'text': cue['text'],
                    **({'style_override': cue['style_override']} if 'style_override' in cue else {}),
                }
        for track_id, track in tracks.items():
            part = _plan_track(track, first, last, at, fps)
            if part is not None:
                audio[f'{track_id}#{number}'] = part
        for depth, layer in enumerate(layers):
            low, high = max(first, layer['start_frame']), min(last, layer['end_frame'])
            if low < high:
                overlays[f'{layer["id"]}#{number}'] = {
                    **{k: layer[k] for k in ('source', 'rect', 'opacity', 'allow_upscale', 'input_color')},
                    'z': depth * len(ranges) + number,  # one z per layer entry, in the candidate's order
                    'source_start_frame': layer['source_start_frame'] + low - layer['start_frame'],
                    'anchor_clip_id': None,
                    'offset_frames': at + low - first,
                    'duration_frames': high - low,
                }
    result = {
        'schema': document['schema'],
        'plan': plan,
        'captions': captions,
        'caption_style': document['caption_style'] if captions else None,
        'audio_tracks': audio,
        'style_bindings': {},
        'notes': {},
        **({'visual_layers': overlays} if overlays else {}),
    }
    if 'color' in document:
        result['color'] = _plan_color(document['color'], pieces)
    return result, frames


def _first_difference(document, frames, rows, tools):
    """The first candidate frame whose source picture the excerpt would not repeat, or None."""
    from overlay_ops import work_layers
    from work_ops import validate_document

    norm, cues, _ = validate_document(document, tools)
    require(norm['total_frames'] == len(frames), 'PREVIEW_RANGE_MAPPING_MISMATCH: frame count')
    own = describe(document, norm, cues, work_layers(document, norm, tools))
    for row, frame in zip(own, frames, strict=True):
        if row['source'] != rows[frame]['source']:
            return frame
        for part in ('look', 'overlays', 'captions'):
            require(row[part] == rows[frame][part], 'PREVIEW_RANGE_MAPPING_MISMATCH: %s at frame %d' % (part, frame))
        require(_same_sound(row, rows[frame]), 'PREVIEW_RANGE_MAPPING_MISMATCH: sound at frame %d' % frame)
    return None


def _exact_excerpt(candidate, norm, cues, tracks, layers, ranges, rows, tools):
    """(ranges, excerpt document, frames) where every excerpt frame repeats its candidate frame.

    A cut inside a clip can land on a rounding boundary of the source's timestamps. The range then grows
    to the whole clip, whose own cut points are the candidate's.
    """
    for _ in range(len(norm['clips']) + 1):
        document, frames = excerpt(candidate, norm, cues, tracks, layers, ranges)
        frame = _first_difference(document, frames, rows, tools)
        if frame is None:
            return ranges, document, frames
        clip = next(c for c in norm['clips'] if c['output_start_frame'] <= frame < c['output_end_frame'])
        ranges = merge(range(clip['output_start_frame'], clip['output_end_frame']), 0, norm, tracks, ranges)
    require(False, 'PREVIEW_RANGE_MAPPING_MISMATCH: source picture')


def _approximations(document, norm):
    notes = []
    texture = (document.get('color') or {}).get('texture') or {}
    if (texture.get('effects') or {}).get('grain', {}).get('temporal') == 'per-frame':
        notes.append('film grain is drawn from excerpt frame numbers, so its pattern differs from the full render')
    if any(Fraction(c['speed']) != 1 for c in norm['clips']):
        notes.append('time-stretched sound is processed per excerpt piece and can differ slightly at its ends')
    streams = [s for source in norm['sources'].values() for s in source['media']['streams']]
    if len({s.get('color_transfer') for s in streams if s.get('codec_type') == 'video'}) > 1:
        notes.append('the sources carry different transfer tags; the excerpt is tagged like its own first piece')
    if document.get('color') and any(k in document['color'] for k in ('protections', 'limits')):
        notes.append('declared color protections and limits are not applied here; the full render enforces them')
    return notes


def prepare(base, candidate, diff, spec, tools):
    """(excerpt document, report) for a checked candidate; renders nothing."""
    from overlay_ops import work_layers
    from work_ops import validate_document

    check_request(spec)
    described = []
    for document in (base, candidate):
        norm, cues, tracks = validate_document(document, tools)
        layers = work_layers(document, norm, tools)
        named = dict(zip(document['audio_tracks'], tracks, strict=True))
        described.append((describe(document, norm, cues, layers), norm, cues, named, layers))
    (base_rows, _, _, base_tracks, _), (rows, norm, cues, tracks, layers) = described
    matched = match(base_rows, rows)
    changed = changed_frames(base_rows, rows, matched)
    sound = changed_sound(base_rows, rows, matched, diff, base_tracks, tracks, Fraction(norm['fps']))
    if spec['include_sound']:
        for frame, reasons in sound.items():
            changed.setdefault(frame, set()).update(reasons)
    require(
        changed,
        'PREVIEW_RANGE_EMPTY: '
        + ('only the sound changes; set include_sound' if sound else 'nothing visible or audible changes'),
    )
    ranges = merge(changed, spec['margin_frames'], norm, tracks)
    ranges, document, frames = _exact_excerpt(candidate, norm, cues, tracks, layers, ranges, rows, tools)
    segments, at = [], 0
    for first, last in ranges:
        inside = [f for f in range(first, last) if f in changed]
        segments.append(
            {
                'excerpt_start_frame': at,
                'excerpt_end_frame': at + last - first,
                'candidate_start_frame': first,
                'candidate_end_frame': last,
                'changed_start_frame': inside[0],
                'changed_end_frame': inside[-1] + 1,
                'reasons': sorted(set().union(*(changed[f] for f in inside))),
                'clip_ids': list(dict.fromkeys(rows[f]['clip'] for f in range(first, last))),
            }
        )
        at += last - first
    unchanged = _runs(matched, changed)
    return document, {
        'schema': SCHEMA,
        'request': dict(spec),
        'basis': 'frame-by-frame comparison of the two documents; no pixels or samples were compared',
        'fps': norm['fps'],
        'excerpt_frames': len(frames),
        'candidate_frames': len(rows),
        'changed_frames': len(changed),
        'segments': segments,
        'unchanged': unchanged,
        'sound_changes_outside': not set(sound) <= set(frames),
        'retimed_audio_tracks': _retimed_tracks(unchanged, base_tracks, tracks, Fraction(norm['fps'])),
        'excerpt_document_sha256': fingerprint(document),
        'approximations': _approximations(candidate, norm),
    }


def _retimed_tracks(unchanged, base_tracks, tracks, fps):
    """Audio tracks that are not edited but now sit elsewhere against an unchanged picture."""
    retimed = []
    for track_id in sorted(set(base_tracks) & set(tracks)):
        old, new = Fraction(str(base_tracks[track_id]['output_start'])), Fraction(str(tracks[track_id]['output_start']))
        length = Fraction(str(tracks[track_id]['end'])) - Fraction(str(tracks[track_id]['start']))
        for run in unchanged:
            first, last = run['candidate_start_frame'] / fps, run['candidate_end_frame'] / fps
            shift = (run['candidate_start_frame'] - run['base_start_frame']) / fps
            if first < new + length and new < last and abs(new - old - shift) > Fraction(1, 1000):
                retimed.append(track_id)
                break
    return retimed


def _runs(matched, changed):
    """Runs of frames that equal the current Work, with their position there."""
    runs = []
    for frame, old in enumerate(matched):
        if frame in changed:
            continue
        last = runs[-1] if runs else None
        if (
            last
            and last['candidate_end_frame'] == frame
            and last['base_start_frame'] + frame - last['candidate_start_frame'] == old
        ):
            last['candidate_end_frame'] = frame + 1
        else:
            runs.append({'candidate_start_frame': frame, 'candidate_end_frame': frame + 1, 'base_start_frame': old})
    return runs
