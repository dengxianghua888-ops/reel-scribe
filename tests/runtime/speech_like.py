"""A deterministic speech-like test signal for the cut-point atoms (R1.8).

Not speech: voiced "syllables" (140 Hz harmonics under a raised-cosine envelope, peak -12 dBFS),
two per word with a 30 ms dip between them, over room tone (low-passed noise at about -60 dBFS).
Pauses between words are 60, 180, 350 and 600 ms; the 350 and 600 ms pauses carry a breath
(band-limited noise at about -36 dBFS). One stretch is exact digital silence, as a deletion
filled with zeros would leave. Everything comes from a seed, so the golden values are stable.

Real speech golden samples come from zh-cut-truth (public corpora, annotated); see
docs/multi-style/12-open-evaluation.md R1.
"""

import subprocess

RATE = 48000
SYLLABLE_MS, DIP_MS = 180, 30
PAUSES_MS = [60, 180, 350, 600, 180]
BREATH_IN = {2, 3}  # indexes of pauses with a breath
HOLE = (5.2, 5.5)  # seconds of digital silence after the last word


def build(path, tools, seed=7):
    """Write the signal as 48 kHz mono float WAV. Returns {'words': [...], 'pauses': [...], 'hole': [a, b]}."""
    import numpy as np

    rng = np.random.default_rng(seed)
    duration = 6.0
    n = int(RATE * duration)
    noise = rng.standard_normal(n)
    tone = np.zeros(n)
    for i in range(1, n):  # one-pole low-pass: room tone is darker than white noise
        tone[i] = 0.97 * tone[i - 1] + 0.03 * noise[i]
    tone *= 10 ** (-60 / 20) / np.sqrt(np.mean(tone**2))
    signal = tone.copy()
    t = np.arange(int(RATE * SYLLABLE_MS / 1000)) / RATE
    harmonics = sum(np.sin(2 * np.pi * 140 * k * t + k) / k for k in range(1, 9))
    attack, release = int(RATE * 0.02), int(RATE * 0.03)
    envelope = np.ones_like(t)
    envelope[:attack] = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, attack))
    envelope[-release:] = 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, release))
    syllable = harmonics * envelope
    syllable *= 10 ** (-12 / 20) / np.max(np.abs(syllable))
    words, pauses, cursor = [], [], 0.3
    for w in range(len(PAUSES_MS) + 1):
        start = cursor
        for s in range(2):
            a = int(RATE * cursor)
            signal[a : a + len(syllable)] += syllable
            cursor += SYLLABLE_MS / 1000 + (DIP_MS / 1000 if s == 0 else 0)
        words.append({'id': f'w{w + 1}', 'start': round(start, 6), 'end': round(cursor, 6)})
        if w < len(PAUSES_MS):
            gap = PAUSES_MS[w] / 1000
            if w in BREATH_IN:
                length = int(RATE * min(0.25, gap * 0.6))
                burst = rng.standard_normal(length)
                burst = np.convolve(burst, np.ones(6) / 6, mode='same')
                burst *= np.hanning(length) * 10 ** (-36 / 20) / np.sqrt(np.mean(burst**2))
                a = int(RATE * (cursor + (gap - length / RATE) / 2))
                signal[a : a + length] += burst
            pauses.append({'after': f'w{w + 1}', 'before': f'w{w + 2}', 'ms': PAUSES_MS[w], 'breath': w in BREATH_IN})
            cursor += gap
    signal[int(RATE * HOLE[0]) : int(RATE * HOLE[1])] = 0.0
    raw = signal.astype('<f4').tobytes()
    subprocess.run(
        [
            tools.binary('ffmpeg'),
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-f',
            'f32le',
            '-ar',
            str(RATE),
            '-ac',
            '1',
            '-i',
            '-',
            '-c:a',
            'pcm_f32le',
            str(path),
        ],
        input=raw,
        check=True,
        timeout=120,
    )
    return {'words': words, 'pauses': pauses, 'hole': list(HOLE), 'duration': duration}


# ---------------------------------------------------------------- talks from word lists (E5)

CHAR_MS, WORD_DIP_MS, DEFAULT_PAUSE_MS = 160, 20, 90


def _syllables(text):
    """One syllable per CJK character, one per two other characters (digits, Latin)."""
    cjk = sum(1 for ch in text if '一' <= ch <= '鿿')
    other = len(text) - cjk
    return max(1, cjk + (other + 1) // 2)


def layout(words, lead_s=0.3, tail_s=0.4):
    """Word times for a word list [{'id', 'text', 'pause_ms'?}] without building audio. Pure, so task
    texts can quote durations before any media exists."""
    out, cursor = [], lead_s
    for w in words:
        n = _syllables(w['text'])
        length = (n * CHAR_MS + (n - 1) * WORD_DIP_MS) / 1000
        out.append(
            {
                'id': w['id'],
                'text': w['text'],
                'start': round(cursor, 6),
                'end': round(cursor + length, 6),
                'syllables': n,
                'speaker': w.get('speaker', 'host'),
            }
        )
        cursor += length + w.get('pause_ms', DEFAULT_PAUSE_MS) / 1000
    return out, round(out[-1]['end'] + tail_s, 6)


def build_words(path, tools, words, seed=11):
    """A speech-like signal for a word list: same room tone, syllables and breaths as build(); pauses of
    300 ms or more carry a breath. Returns (word times, duration)."""
    import numpy as np

    rng = np.random.default_rng(seed)
    times, duration = layout(words)
    n = int(RATE * duration)
    noise = rng.standard_normal(n)
    tone = np.zeros(n)
    for i in range(1, n):
        tone[i] = 0.97 * tone[i - 1] + 0.03 * noise[i]
    tone *= 10 ** (-60 / 20) / np.sqrt(np.mean(tone**2))
    signal = tone.copy()
    t = np.arange(int(RATE * CHAR_MS / 1000)) / RATE
    attack, release = int(RATE * 0.02), int(RATE * 0.03)
    for k, w in enumerate(times):
        f0 = 140 if w['speaker'] == 'host' else 210
        harmonics = sum(np.sin(2 * np.pi * f0 * h * t + h) / h for h in range(1, 9))
        envelope = np.ones_like(t)
        envelope[:attack] = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, attack))
        envelope[-release:] = 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, release))
        syllable = harmonics * envelope
        syllable *= 10 ** (-12 / 20) / np.max(np.abs(syllable))
        cursor = w['start']
        for _ in range(w['syllables']):
            a = int(RATE * cursor)
            signal[a : a + len(syllable)] += syllable
            cursor += (CHAR_MS + WORD_DIP_MS) / 1000
        if k + 1 < len(times):
            gap = times[k + 1]['start'] - w['end']
            if gap >= 0.3:
                length = int(RATE * min(0.25, gap * 0.6))
                burst = np.convolve(rng.standard_normal(length), np.ones(6) / 6, mode='same')
                burst *= np.hanning(length) * 10 ** (-36 / 20) / np.sqrt(np.mean(burst**2))
                a = int(RATE * (w['end'] + (gap - length / RATE) / 2))
                signal[a : a + length] += burst
    subprocess.run(
        [
            tools.binary('ffmpeg'),
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-f',
            'f32le',
            '-ar',
            str(RATE),
            '-ac',
            '1',
            '-i',
            '-',
            '-c:a',
            'pcm_f32le',
            str(path),
        ],
        input=signal.astype('<f4').tobytes(),
        check=True,
        timeout=120,
    )
    return times, duration
