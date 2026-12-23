#!/usr/bin/env python3
"""material-profile-build (docs/multi-style/07-atomic-increments.md §一): aggregate into material-profile/1.

Only aggregates, never judges. Inputs are a Work reference, the source, a word transcript, the
signals from content_signals, the face summary from subject_zones and the user-declared context;
the output follows docs/multi-style/schemas/material-profile.schema.json. Every derived metric
can be recomputed from the profile's own signals plus the transcript:

  numeric_density_per_min   numeric signals with confidence >= 0.8 per minute of the window
  sentence_count            transcript sentences in the window (content_signals.sentences)
  argument_ratio            share of those sentences touching a claim, turn, comparison, example or
                            limitation signal (confidence >= 0.5)
  story_ratio               share touching a story_beat signal
  quote_count, step_count   signals of that type (confidence >= 0.5)
  humor_density_per_min     humor signals per minute
  emotion_arousal_mean/peak over emotion_peak signals that carry fields.arousal
  face_center_ratio, free_side   from subject_zones; absent when faces were too rarely found
  audio.speech_rate_cps     spoken characters (a CJK character or a Latin/digit run counts one)
                            per second of speaking time (pauses of PAUSE_S or more excluded)
  audio.pause_ratio         those pauses over the span from the first word to the last

Metrics that need model observations are left out when no model observed the transcript, so a
missing observation never reads as "zero". Internal (visibility: internal) during the freeze.
"""

import json
import math
import re
from pathlib import Path

import content_signals as cs

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / 'docs' / 'multi-style' / 'schemas' / 'material-profile.schema.json'
ARGUMENT = ('claim', 'turn', 'comparison', 'example', 'limitation')
NUMERIC_MIN = 0.8
OBSERVED_MIN = 0.5
PAUSE_S = 0.3
TIMING = {
    'human-checked': 'manual',
    'manual': 'manual',
    'model-aligned': 'model-aligned',
    'model-observed': 'model-observed',
}
SPOKEN_UNIT = re.compile(r'[㐀-鿿豈-﫿]|[A-Za-z0-9]+')


def _inside(span_ms, window):
    return window[0] * 1000 <= span_ms[0] and span_ms[1] <= window[1] * 1000


def window_words(words, window):
    return [w for w in words if window[0] <= w['start'] and w['end'] <= window[1]]


def speech_measures(words):
    """speech_rate_cps and pause_ratio over the words given (already limited to the window)."""
    if not words:
        return {}
    span = words[-1]['end'] - words[0]['start']
    pauses = sum(g for g in (b['start'] - a['end'] for a, b in zip(words, words[1:], strict=False)) if g >= PAUSE_S)
    units = sum(len(SPOKEN_UNIT.findall(w['text'])) for w in words)
    speaking = span - pauses
    return {
        'speech_rate_cps': round(units / speaking, 3) if speaking > 0 else 0.0,
        'pause_ratio': round(pauses / span, 4) if span > 0 else 0.0,
    }


def noise_floor_db(path, window, ffmpeg='ffmpeg'):
    """5th percentile of 100 ms RMS levels (dBFS) of the first audio stream inside the window."""
    import numpy as np
    from editing_runtime import exec_tool

    raw = exec_tool(
        [
            ffmpeg,
            '-nostdin',
            '-v',
            'error',
            '-ss',
            f'{window[0]:.3f}',
            '-t',
            f'{window[1] - window[0]:.3f}',
            '-i',
            str(path),
            '-map',
            '0:a:0',
            '-ac',
            '1',
            '-ar',
            '16000',
            '-f',
            'f32le',
            '-',
        ],
        timeout=600,
        binary=True,
        failure='NOISE_FLOOR_DECODE_FAILED',
        tail=300,
    ).stdout
    samples = np.frombuffer(raw, dtype='<f4')
    frames = samples[: len(samples) // 1600 * 1600].reshape(-1, 1600)
    if not len(frames):
        return None
    rms = np.sqrt(np.mean(np.square(frames.astype('float64')), axis=1))
    return round(float(20 * math.log10(max(float(np.percentile(rms, 5)), 1e-6))), 1)


def derive(signals, words, window, model_observed, visual_derived=None):
    minutes = (window[1] - window[0]) / 60
    kept = [s for s in signals if s.get('confidence', 0) >= OBSERVED_MIN]
    count = lambda kind: sum(1 for s in kept if s['type'] == kind)  # noqa: E731
    derived = {
        'numeric_density_per_min': round(
            sum(1 for s in signals if s['type'] == 'numeric' and s.get('confidence', 0) >= NUMERIC_MIN) / minutes, 3
        )
        if minutes
        else 0.0
    }
    spans = [(round(words[a]['start'] * 1000), round(words[b]['end'] * 1000)) for a, b in cs.sentences(words)]
    derived['sentence_count'] = len(spans)
    if model_observed:

        def share(kinds):
            ranges = [s['evidence']['source_range_ms'] for s in kept if s['type'] in kinds]
            hit = sum(1 for a, b in spans if any(r[0] < b and a < r[1] for r in ranges))
            return round(hit / len(spans), 4) if spans else 0.0

        derived.update(
            argument_ratio=share(ARGUMENT),
            story_ratio=share(('story_beat',)),
            quote_count=count('quote'),
            step_count=count('step'),
            humor_density_per_min=round(count('humor') / minutes, 3) if minutes else 0.0,
        )
        arousal = [
            s['fields']['arousal'] for s in kept if s['type'] == 'emotion_peak' and 'arousal' in s.get('fields', {})
        ]
        if arousal:
            derived.update(
                emotion_arousal_mean=round(sum(arousal) / len(arousal), 3), emotion_arousal_peak=max(arousal)
            )
    for key in ('face_center_ratio', 'free_side'):
        if visual_derived and key in visual_derived:
            derived[key] = visual_derived[key]
    return derived


def build(
    work,
    source,
    transcript_ref,
    transcript,
    signals,
    window,
    context,
    model_observed,
    visual=None,
    visual_derived=None,
    noise_floor=None,
):
    """material-profile/1 for one source and the part of it the cut uses (window, seconds)."""
    words = window_words(transcript['words'], window)
    inside = [s for s in signals if _inside(s['evidence']['source_range_ms'], window)]
    audio = speech_measures(words)
    if noise_floor is not None:
        audio['noise_floor_db'] = noise_floor
    profile = {
        'schema': 'material-profile/1',
        'work': work,
        'sources': [source],
        'transcript_ref': {**transcript_ref, 'timing': TIMING.get(transcript.get('timing'), 'none')},
        'signals': inside,
        'audio': audio,
        'derived': derive(inside, words, window, model_observed, visual_derived),
        'context': context,
    }
    if visual:
        profile['visual'] = visual
    return profile


def validate(profile, schema_path=SCHEMA):
    """Raise ValueError when the profile breaks the schema (needs jsonschema)."""
    import jsonschema

    schema = json.loads(Path(schema_path).read_text(encoding='utf-8'))
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(profile), key=lambda e: list(e.path))
    if errors:
        raise ValueError(
            'PROFILE_SCHEMA: ' + '; '.join(f'{"/".join(map(str, e.path))}: {e.message}' for e in errors[:5])
        )
    return profile
