#!/usr/bin/env python3
"""Cut-point repair (architecture v2 R1.8; docs/multi-style/12-open-evaluation.md R1).

Three internal atoms for spoken-word cuts:

  cut-point-snap   move a candidate cut to the lowest-energy point within +-40 ms, then to the
                   nearest zero crossing within +-1 ms; never into or across a protected span
                   (protected words, numbers, negations); a cut inside one is refused;
  breath-policy    per rhythm, decide what to do with each pause between kept words: shorten to
                   about 120 ms (tight-explainer), keep 250-400 ms (companion), leave alone
                   (formal). Pauses are never lengthened. The result is a plan of source ranges to
                   remove, with both ends snapped inside the pause; the write channel's
                   remove_ranges applies it (captions and anchored sound re-anchored);
  room-tone-fill   fill digital silence left by deletions with the source's own room tone: the
                   quietest stretch that is not digital silence, looped with crossfades and faded at
                   the edges, so a cut does not drop into a vacuum.

Internal: plain runtime functions. During the stage-0 freeze they are not in registry/skills.json,
the router pool or run_operation's dispatch; they get a tool-group entry after the stage-1 gate.
Measurements are energy and sample values only; whether a joint is audible is a listening test
(ABX, chapter 12), reported here as NOT_RUN.
"""

import json
import math
from pathlib import Path

WINDOW_MS = 40
FRAME_MS = 10  # energy is measured over a 10 ms frame centred on each candidate point
HOP_MS = 1
ZERO_CROSS_MS = 1
DIGITAL_SILENCE = 1e-5  # about -100 dBFS
BREATH_SNAP_MS = 10  # breath cuts snap within +-10 ms so the kept pause stays near its target
POLICIES = {
    'tight-explainer': {'mode': 'shorten', 'max_ms': 120},
    'companion': {'mode': 'keep-range', 'min_ms': 250, 'max_ms': 400},
    'formal': {'mode': 'untouched'},
}
RHYTHMS = {  # rhythm facet -> breath policy (packs name rhythm facets; see styles/packs/)
    'rhythm/tight-explainer@0.1.0': 'tight-explainer',
    'rhythm/fast-claim-first@0.1.0': 'tight-explainer',
    'rhythm/unhurried@0.1.0': 'companion',
    'rhythm/natural-explainer@0.1.0': 'companion',
}


class CutPointError(Exception):
    @property
    def code(self):
        return str(self).split(':')[0]


def _np():
    try:
        import numpy as np
    except ImportError as exc:
        raise CutPointError('NUMPY_REQUIRED: pip install numpy') from exc
    return np


def load_audio(path, tools, rate=None):
    """(samples as float32 array of shape (n, channels), rate). Decoded by FFmpeg at the file's own rate."""
    np = _np()
    media = tools.probe(str(path))
    audio = next((s for s in media['streams'] if s['codec_type'] == 'audio'), None)
    if audio is None:
        raise CutPointError('NO_AUDIO: ' + str(path))
    rate = rate or int(audio['sample_rate'])
    channels = int(audio.get('channels', 1))
    from editing_runtime import exec_tool

    raw = exec_tool(
        [
            tools.binary('ffmpeg'),
            '-nostdin',
            '-v',
            'error',
            '-i',
            str(path),
            '-map',
            '0:a:0',
            '-f',
            'f32le',
            '-ac',
            str(channels),
            '-ar',
            str(rate),
            '-',
        ],
        timeout=600,
        binary=True,
        check=False,
    )
    if raw.returncode != 0:
        raise CutPointError('AUDIO_DECODE_FAILED: ' + raw.stderr[-300:])
    return np.frombuffer(raw.stdout, dtype='<f4').reshape(-1, channels), rate


def _db(value):
    return round(20 * math.log10(value), 2) if value > 0 else float('-inf')


class _Energy:
    """Frame RMS of the channel mean at any sample, from a cumulative sum of squares."""

    def __init__(self, samples, rate):
        np = _np()
        mono = samples.mean(axis=1).astype('float64')
        self.mono, self.rate, self.n = mono, rate, len(mono)
        self.cumsum = np.concatenate([[0.0], np.cumsum(mono * mono)])
        self.half = max(1, round(rate * FRAME_MS / 2000))

    def rms(self, index):
        a, b = max(0, index - self.half), min(self.n, index + self.half)
        return math.sqrt(max(0.0, (self.cumsum[b] - self.cumsum[a]) / max(1, b - a)))


def _bounds(t, protected, window_s, duration):
    """Search interval around t that stays between the protected spans on either side."""
    lo = max(0.0, t - window_s, *[b for a, b in protected if b <= t])
    hi = min(duration, t + window_s, *[a for a, b in protected if a >= t])
    return lo, hi


def _snap_one(energy, t, protected, window_ms):
    rate = energy.rate
    for a, b in protected:
        if a < t < b:
            return {'requested': t, 'status': 'REFUSED', 'reason': 'CUT_INSIDE_PROTECTED', 'span': [a, b]}
    lo, hi = _bounds(t, protected, window_ms / 1000, energy.n / rate)
    start, stop, hop = math.ceil(lo * rate), math.floor(hi * rate), max(1, round(rate * HOP_MS / 1000))
    origin = min(max(round(t * rate), 0), energy.n - 1)
    candidates = list(range(start, stop + 1, hop)) or [origin]
    best = min(candidates, key=lambda i: (round(energy.rms(i), 12), abs(i - origin), i))
    reach = max(1, round(rate * ZERO_CROSS_MS / 1000))
    mono = energy.mono
    crossings = [
        k
        for k in range(max(start + 1, best - reach), min(stop, best + reach) + 1)
        if k < energy.n and (mono[k - 1] <= 0 < mono[k] or mono[k - 1] >= 0 > mono[k] or mono[k] == 0)
    ]
    method = 'energy-valley'
    if crossings:
        best = min(crossings, key=lambda k: (abs(k - best), k))
        method = 'energy-valley+zero-crossing'
    return {
        'requested': t,
        'status': 'SNAPPED' if best != origin else 'UNCHANGED',
        'snapped': best / rate,
        'sample': best,
        'shift_ms': round((best - origin) * 1000 / rate, 3),
        'method': method,
        'energy_db': {'requested': _db(energy.rms(origin)), 'snapped': _db(energy.rms(best))},
        'search_s': [round(lo, 6), round(hi, 6)],
    }


def snap_cuts(path, cuts, tools, protected=(), window_ms=WINDOW_MS):
    """cut-point-snap. cuts: [{'id', 't'}] in source seconds; protected: [[start, end], ...] seconds."""
    samples, rate = load_audio(path, tools)
    energy = _Energy(samples, rate)
    spans = sorted((float(a), float(b)) for a, b in protected)
    results = [{'id': c['id'], **_snap_one(energy, float(c['t']), spans, window_ms)} for c in cuts]
    return {
        'schema': 'cut-point-snap/1',
        'rate': rate,
        'window_ms': window_ms,
        'protected': [list(s) for s in spans],
        'cuts': results,
        'audibility': 'NOT_RUN',
        'limits': [
            'Lowest frame energy within the window, then the nearest zero crossing within 1 ms; no model.',
            'Protected spans are never entered or crossed; a cut inside one is refused, not moved out.',
        ],
    }


# ---------------------------------------------------------------- breath-policy


def resolve_policy(policy):
    if isinstance(policy, str):
        policy = POLICIES.get(RHYTHMS.get(policy, policy))
        if policy is None:
            raise CutPointError('BREATH_POLICY_UNKNOWN')
    if policy.get('mode') not in ('shorten', 'keep-range', 'untouched'):
        raise CutPointError('BREATH_POLICY_INVALID')
    return policy


def _noise_floor(energy):
    """10th percentile of 10 ms block RMS above digital silence: the room tone level."""
    block = max(1, round(energy.rate * FRAME_MS / 1000))
    levels = sorted(energy.rms(i) for i in range(energy.half, energy.n, block))
    levels = [v for v in levels if v > DIGITAL_SILENCE] or [DIGITAL_SILENCE]
    return levels[len(levels) // 10]


def _breath(energy, a, b, floor):
    """(peak RMS, [start, end] of the breath or None) inside a pause; a breath is energy 10 dB over the floor."""
    step = max(1, round(energy.rate * 0.005))
    inner = list(range(round(a * energy.rate) + energy.half, round(b * energy.rate) - energy.half, step))
    levels = [(i, energy.rms(i)) for i in inner]
    peak = max((v for _, v in levels), default=floor)
    loud = [i for i, v in levels if v > floor * (10**0.5)]
    if not loud:
        return peak, None
    return peak, [(loud[0] - energy.half) / energy.rate, (loud[-1] + energy.half) / energy.rate]


BREATH_MARGIN_S = 0.04  # silence kept around a kept breath at the least (20 ms on each side)


def _removals(a, b, keep_ms, breath, keep_breath):
    """Source ranges to remove so a pause [a, b] keeps about keep_ms, never cutting through a breath:
    a kept breath stays whole and only the silence beside it is trimmed; a breath longer than the target
    relaxes the target (the breath plus a little silence) rather than going. Without keep_breath the breath
    goes entirely. Each joint lies inside silence."""
    keep = keep_ms / 1000
    if breath is None:
        return [(a + keep / 2, b - keep / 2)]
    ba, bb = max(a, breath[0]), min(b, breath[1])
    if keep_breath:
        keep = max(keep, (bb - ba) + BREATH_MARGIN_S)
        side = (keep - (bb - ba)) / 2  # silence kept on each side of the breath, half by the word, half by the breath
        cuts = [(a + side / 2, ba - side / 2), (bb + side / 2, b - side / 2)]
        return [(x, y) for x, y in cuts if y - x > 0.002]
    return [(min(a + keep / 2, ba - 0.005), max(b - keep / 2, bb + 0.005))]


def breath_plan(path, words, policy, tools, min_pause_ms=80):
    """breath-policy. words: kept words in order, [{'id', 'start', 'end'}] source seconds.

    Returns a plan: per pause the measured length, whether a breath is in it, the decision and, for
    a shortened pause, the source range to remove (ends snapped within the pause)."""
    policy = resolve_policy(policy)
    samples, rate = load_audio(path, tools)
    energy = _Energy(samples, rate)
    floor = _noise_floor(energy)
    words = sorted(words, key=lambda w: (float(w['start']), w['id']))
    spans = [(float(w['start']), float(w['end'])) for w in words]
    pauses = []
    for left, right in zip(words, words[1:], strict=False):
        a, b = float(left['end']), float(right['start'])
        gap_ms = (b - a) * 1000
        if gap_ms < min_pause_ms:
            continue
        peak, breath = _breath(energy, a, b, floor)
        entry = {
            'after': left['id'],
            'before': right['id'],
            'pause_ms': round(gap_ms, 1),
            'breath': breath is not None,
            'peak_db': _db(peak),
            'decision': 'keep',
        }
        if breath is not None:
            entry['breath_s'] = [round(breath[0], 6), round(breath[1], 6)]
        keep_ms = None
        if policy['mode'] == 'shorten' and gap_ms > policy['max_ms']:
            keep_ms = policy['max_ms']
        elif policy['mode'] == 'keep-range':
            if gap_ms > policy['max_ms']:
                keep_ms = policy['max_ms']
            elif gap_ms < policy['min_ms']:
                entry['note'] = f'below {policy["min_ms"]} ms: kept, never lengthened'
        if keep_ms is not None:
            keep_breath = policy['mode'] == 'keep-range'
            guard = spans + ([tuple(breath)] if breath is not None and keep_breath else [])
            removals = []
            for x, y in _removals(a, b, keep_ms, breath, keep_breath):
                start, end = _snap_one(energy, x, guard, BREATH_SNAP_MS), _snap_one(energy, y, guard, BREATH_SNAP_MS)
                if (
                    start.get('snapped') is not None
                    and end.get('snapped') is not None
                    and end['snapped'] > start['snapped']
                ):
                    removals.append([round(start['snapped'], 6), round(end['snapped'], 6)])
            if removals:
                entry.update(
                    decision='shorten',
                    remove=removals,
                    breath_kept=breath is not None and keep_breath,
                    result_ms=round(gap_ms - sum(y - x for x, y in removals) * 1000, 1),
                )
                if breath is not None and keep_breath and (breath[1] - breath[0] + BREATH_MARGIN_S) * 1000 > keep_ms:
                    entry['note'] = (
                        f'breath longer than the {keep_ms} ms target: kept whole, only the silence around it trimmed'
                    )
        pauses.append(entry)
    return {
        'schema': 'breath-plan/1',
        'policy': policy,
        'rate': rate,
        'noise_floor_db': _db(floor),
        'pauses': pauses,
        'applied': False,
        'audibility': 'NOT_RUN',
        'limits': [
            'A plan of source ranges to remove; applying it is a timeline edit by the caller.',
            'Pauses are never lengthened; a breath is energy 10 dB over the room tone, not a classifier.',
            'A breath is kept whole (keep-range) or removed whole (shorten), never cut through.',
        ],
    }


# ---------------------------------------------------------------- room-tone-fill


def _silent_runs(samples, rate, min_ms=20):
    np = _np()
    quiet = np.all(np.abs(samples) < DIGITAL_SILENCE, axis=1).astype('int8')
    edges = np.diff(np.concatenate([[0], quiet, [0]]))
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    return [(int(a), int(b)) for a, b in zip(starts, ends, strict=True) if (b - a) * 1000 / rate >= min_ms]


def _tone_region(samples, rate, avoid, length_ms=400):
    """Quietest stretch of length_ms with no block at digital silence and outside the holes."""
    energy = _Energy(samples, rate)
    block = max(1, round(rate * FRAME_MS / 1000))
    count = max(1, round(length_ms / FRAME_MS))
    levels = [energy.rms(i) for i in range(energy.half, energy.n - energy.half, block)]
    best = None
    for j in range(0, len(levels) - count + 1):
        a = j * block
        b = a + count * block
        if any(a < h1 and h0 < b for h0, h1 in avoid) or min(levels[j : j + count]) <= DIGITAL_SILENCE:
            continue
        mean = sum(levels[j : j + count]) / count
        if best is None or mean < best[0]:
            best = (mean, a, b)
    if best is None:
        raise CutPointError('ROOM_TONE_NOT_FOUND: no stretch of room tone without digital silence')
    return best[1], best[2], best[0]


def room_tone_fill(path, output, tools, holes=None, tone_from=None, crossfade_ms=20, edge_ms=10):
    """room-tone-fill. holes: [[start, end], ...] seconds; default: every digital-silence run of 20 ms
    or more. tone_from: [start, end] seconds of room tone; default: the quietest 400 ms that is not
    digital silence. Writes output (WAV float, or the source container with picture copied)."""
    np = _np()
    samples, rate = load_audio(path, tools)
    filled = samples.copy()
    runs = [(round(a * rate), round(b * rate)) for a, b in holes] if holes else _silent_runs(samples, rate)
    if tone_from:
        t0, t1 = round(tone_from[0] * rate), round(tone_from[1] * rate)
        level = float(np.sqrt(np.mean(samples[t0:t1].astype('float64') ** 2)))
    else:
        t0, t1, level = _tone_region(samples, rate, runs)
    tone = samples[t0:t1].astype('float64')
    if len(tone) < 2 * round(rate * crossfade_ms / 1000):
        raise CutPointError('ROOM_TONE_TOO_SHORT')
    fade = round(rate * crossfade_ms / 1000)
    edge = round(rate * edge_ms / 1000)
    report = []
    for index, (a, b) in enumerate(runs):
        need = b - a
        # loop the tone with a crossfade, starting at a different offset for each hole
        offset = (index * 7919 * fade) % (len(tone) - fade)
        piece = tone[offset:]
        while len(piece) < need + fade:
            ramp = np.linspace(0, 1, fade)[:, None]
            joint = piece[-fade:] * (1 - ramp) + tone[:fade] * ramp
            piece = np.concatenate([piece[:-fade], joint, tone[fade:]])
        piece = piece[:need].copy()
        e = min(edge, need // 2)
        if e:
            ramp = np.linspace(0, 1, e)[:, None]
            piece[:e] *= ramp
            piece[-e:] *= ramp[::-1]
        filled[a:b] = (filled[a:b].astype('float64') + piece).astype('float32')
        report.append({'start': round(a / rate, 6), 'end': round(b / rate, 6), 'ms': round(need * 1000 / rate, 1)})
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    channels = filled.shape[1]
    media = tools.probe(str(path))
    has_video = any(s['codec_type'] == 'video' for s in media['streams'])
    if has_video:
        cmd = [
            tools.binary('ffmpeg'),
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-i',
            str(path),
            '-f',
            'f32le',
            '-ar',
            str(rate),
            '-ac',
            str(channels),
            '-i',
            '-',
            '-map',
            '0:v:0',
            '-map',
            '1:a:0',
            '-c:v',
            'copy',
            '-c:a',
            'aac',
            '-b:a',
            '192k',
            '-shortest',
            str(output),
        ]
    else:
        cmd = [
            tools.binary('ffmpeg'),
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-f',
            'f32le',
            '-ar',
            str(rate),
            '-ac',
            str(channels),
            '-i',
            '-',
            '-c:a',
            'pcm_f32le',
            str(output),
        ]
    from editing_runtime import exec_tool

    run = exec_tool(cmd, timeout=600, binary=True, input=filled.astype('<f4').tobytes(), check=False)
    if run.returncode != 0:
        raise CutPointError('ROOM_TONE_WRITE_FAILED: ' + run.stderr[-300:])
    return {
        'schema': 'room-tone-fill/1',
        'rate': rate,
        'channels': channels,
        'tone': {'start': round(t0 / rate, 6), 'end': round(t1 / rate, 6), 'rms_db': _db(level)},
        'holes': report,
        'output': str(output),
        'picture': 'copied' if has_video else 'none',
        'audibility': 'NOT_RUN',
        'limits': [
            'Fills digital silence only; a hole with real sound in it is summed with the tone, not replaced.',
            'Room tone is the source\'s own quietest stretch; a source without one is refused.',
        ],
    }


def dumps(report):
    return json.dumps(report, ensure_ascii=False, sort_keys=True, indent=1)
