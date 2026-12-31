#!/usr/bin/env python3
"""E6 material preparation: from an R0.11 opening to a Work, a material profile and the pack assignment.

For every E6 unit in the material lock (evals/materials/select_materials.py units) this builds what arms.py
and b1a.py take as input. Steps, each resumable and run on the machine that holds the media:

  locks       ASR model and environment locks (local-asr-model/1, asr-environment/1) for the
              speech-transcribe-local atom: a faster-whisper model directory and this Python
  transcribe  word transcript of each opening with speech-transcribe-local (model-aligned timing;
              nobody has listened to it)
  prompts     the content-observation prompt for each transcript (content_signals.observation_prompt)
  observe     optional: run a host command on each prompt and keep its validated answer; or put a
              content-observations/1 answer at <out>/<id>/observations.json by hand
  build       per material: the cut (one clip from just before the first word to the last sentence
              end that fits), sentence captions, a Work store in <out>/<id>/state, rule signals plus
              the model's observations, face boxes and free side, audio measures, the
              material-profile/1, style-route over all packs, and the assignment the prereg asks
              for (eligible or eligible-degraded, fit >= 0.35), and the release gate's caption checks on
              the shared captions; then prepared.json, materials.json for b1a.py and arms.sh with one
              arms.py line per material

  python3 evals/e6/prepare.py locks --model-dir ~/models/faster-whisper-large-v3 --repo Systran/faster-whisper-large-v3 \
      --revision <commit> --out ~/eval-media/e6/asr-environment.lock.json
  python3 evals/e6/prepare.py transcribe --lock evals/materials/materials.lock.json --cache ~/eval-media --out ~/eval-media/e6 \
      --model-lock ~/models/faster-whisper-large-v3/asr-model.lock.json --environment-lock ~/eval-media/e6/asr-environment.lock.json
  python3 evals/e6/prepare.py prompts --lock evals/materials/materials.lock.json --out ~/eval-media/e6
  python3 evals/e6/prepare.py observe --lock evals/materials/materials.lock.json --out ~/eval-media/e6 --host-command '["claude","-p"]'
  python3 evals/e6/prepare.py build --lock evals/materials/materials.lock.json --cache ~/eval-media --out ~/eval-media/e6

The same brief, goal and aspect are used for every material (BRIEF, GOAL): the openings come with
no user request, and a per-material wording invented here would differ between materials for no
reason the experiment measures.
"""

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(HERE))
import content_signals as cs  # noqa: E402
import editing_runtime as runtime  # noqa: E402
import material_profile as mp  # noqa: E402
import review_gates  # noqa: E402
import style_route  # noqa: E402
import subject_zones  # noqa: E402
import work_ops  # noqa: E402
import write_channel  # noqa: E402
import arms  # noqa: E402

BRIEF = '这是一段口播的开头，帮我做一版适合发布的包装。'
GOAL = 'explain'
FPS = 25
LEAD_S, TAIL_S, GUARD_S, MIN_CUT_S = 0.25, 0.35, 0.3, 30.0
# Caption limits of the release gate (review_gates.b0_captions): characters in a line, seconds on screen, frames between.
CAPTION_CHARS, CAPTION_MIN_S, CAPTION_GAP_FRAMES = {'landscape': 16, 'portrait': 12}, 0.835, 2
CAPTION_PAUSE_S = 0.4
SOFT_BREAK = '，、；：,;:'
ASR_PACKAGES = ('faster-whisper', 'ctranslate2', 'av', 'tokenizers', 'numpy', 'onnxruntime', 'huggingface-hub')
MODEL_FILES = (
    'config.json',
    'model.bin',
    'tokenizer.json',
    'vocabulary.txt',
    'vocabulary.json',
    'preprocessor_config.json',
)


class PrepareError(Exception):
    pass


def _sha(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def ref(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': _sha(path)}


def write(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')


def units(lock, reviewed_only=False, only=None):
    """Lock entries that are E6 units, in unit order."""
    picked = [f for f in lock['files'] if f.get('e6', {}).get('unit')]
    if reviewed_only:
        picked = [f for f in picked if f['e6'].get('review') == 'ok']
    if only:
        picked = [f for f in picked if f['id'] in only]
    return sorted(picked, key=lambda f: f['e6']['unit'])


def media_path(entry, cache):
    path = Path(cache).expanduser() / entry['segment']['file']
    if not path.is_file():
        raise PrepareError(f'MEDIA_MISSING: {entry["id"]}: {path}')
    if entry['segment'].get('sha256') and _sha(path) != entry['segment']['sha256']:
        raise PrepareError(f'MEDIA_CHANGED: {entry["id"]}: {path} does not match the lock')
    return path


# ---------------------------------------------------------------- ASR locks


def model_lock(model_dir, repo, revision):
    """local-asr-model/1 written into the model directory (the atom resolves files next to the lock)."""
    root = Path(model_dir).expanduser().resolve()
    files = [
        {'name': n, 'path': str(root / n), 'sha256': _sha(root / n), 'bytes': (root / n).stat().st_size}
        for n in MODEL_FILES
        if (root / n).is_file()
    ]
    lock = {
        'schema': 'local-asr-model/1',
        'provider': 'faster-whisper',
        'repo': repo,
        'revision': revision,
        'files': files,
    }
    write(root / 'asr-model.lock.json', lock)
    return root / 'asr-model.lock.json'


def environment_lock(out, packages=ASR_PACKAGES):
    """asr-environment/1 for this Python: each package's version and the bytes of its installed files."""
    rows = []
    for name in packages:
        dist = importlib.metadata.distribution(name)
        paths = sorted(
            {
                str(Path(dist.locate_file(f)).resolve())
                for f in dist.files or []
                if Path(dist.locate_file(f)).is_file()
                and Path(f).suffix != '.pyc'
                and '__pycache__' not in Path(f).parts
            }
        )
        rows.append(
            {
                'name': name,
                'version': dist.version,
                'files': [{'path': p, 'sha256': _sha(p), 'bytes': Path(p).stat().st_size} for p in paths],
            }
        )
    write(out, {'schema': 'asr-environment/1', 'python': sys.version, 'packages': rows})
    return Path(out)


# ---------------------------------------------------------------- transcription


def _reusable(asr, media, model_lock_path, environment_lock_path):
    """An earlier transcript is kept only when it is ready, was made from these media bytes and these two
    locks (input-binding.json), and transcript.json still has the bytes asr-result.json recorded."""
    try:
        result = json.loads((asr / 'asr-result.json').read_text(encoding='utf-8'))
        binding = json.loads((asr / 'input-binding.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    if result.get('state') != 'MODEL_TRANSCRIPT_READY':
        return False
    wanted = {'source': media, 'model_lock': model_lock_path, 'environment_lock': environment_lock_path}
    if any((binding.get(key) or {}).get('sha256') != _sha(path) for key, path in wanted.items()):
        return False
    transcript = asr / 'transcript.json'
    return transcript.is_file() and (result.get('transcript') or {}).get('sha256') == _sha(transcript)


def transcribe(entry, cache, out, model_lock_path, environment_lock_path, tools, threads=None):
    folder = Path(out).expanduser() / entry['id']
    asr = folder / 'asr'
    media = media_path(entry, cache)
    if _reusable(asr, media, model_lock_path, environment_lock_path):
        return {'id': entry['id'], 'state': 'MODEL_TRANSCRIPT_READY', 'resumed': True}
    if asr.exists():  # failed, stale or made from other inputs: kept aside, never reused
        k = 1
        while (folder / f'asr.failed-{k}').exists():
            k += 1
        asr.rename(folder / f'asr.failed-{k}')
    probe = tools.probe(str(media))
    audio = next(s['index'] for s in probe['streams'] if s['codec_type'] == 'audio')
    request = {
        'operation': 'speech-transcribe-local',
        'source': ref(media),
        'audio_stream': audio,
        'start': 0,
        'end': math.floor(float(probe['duration']) * 1000) / 1000,
        'model_lock': ref(model_lock_path),
        'environment_lock': ref(environment_lock_path),
        'language': 'zh',
        'beam_size': 5,
        'vad_filter': True,
        'condition_on_previous_text': False,
        'cpu_threads': threads or min(8, os.cpu_count() or 1),
    }
    receipt = runtime.run(request, asr, tools)
    if receipt['status'] != 'SUCCEEDED':
        return {'id': entry['id'], 'state': 'FAILED', 'error': str(receipt.get('error'))[:300]}
    return {
        'id': entry['id'],
        'state': receipt['result']['state'],
        'words': receipt['result']['word_count'],
        'issues': len(receipt['result']['issues']),
    }


def transcript_of(folder):
    path = Path(folder) / 'asr' / 'transcript.json'
    if not path.is_file():
        return None, None
    return json.loads(path.read_text(encoding='utf-8')), path


# ---------------------------------------------------------------- observations


def prompt(folder):
    transcript, path = transcript_of(folder)
    if transcript is None:
        return None
    text = cs.observation_prompt(transcript, _sha(path))
    (Path(folder) / 'observe.prompt.md').write_text(text, encoding='utf-8')
    return Path(folder) / 'observe.prompt.md'


def observations_current(folder):
    """True when observations.json exists and answers the transcript now in the folder (same SHA-256). A transcript
    redone after a media or ASR lock change leaves the old answer bound to the old text: it is not current."""
    folder = Path(folder)
    transcript, path = transcript_of(folder)
    saved = folder / 'observations.json'
    if transcript is None or not saved.is_file():
        return False
    try:
        bound = json.loads(saved.read_text(encoding='utf-8')).get('transcript_sha256')
    except (ValueError, AttributeError):
        return False
    return bound == _sha(path)


def observe(folder, host_command, timeout_s=900):
    """Run the host on the prompt ({prompt_file} or {prompt} in the command, else the prompt on stdin), keep the
    raw answer and, when it validates against the transcript, observations.json."""
    folder = Path(folder)
    transcript, path = transcript_of(folder)
    prompt_file = prompt(folder)
    text = prompt_file.read_text(encoding='utf-8')
    command = [part.replace('{prompt_file}', str(prompt_file)).replace('{prompt}', text) for part in host_command]
    stdin = None if any('{prompt' in part for part in host_command) else text
    done = subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=timeout_s)
    (folder / 'observe.answer.txt').write_text(done.stdout, encoding='utf-8')
    if done.returncode != 0:
        raise PrepareError(f'HOST_FAILED: exit {done.returncode}: {done.stderr[-300:]}')
    answer = cs.parse_answer(done.stdout)
    signals, issues = cs.validate_observations(answer, transcript, _sha(path), 'talk')
    write(folder / 'observations.json', answer)
    return {'kept': len(signals), 'issues': issues, 'model_identity': answer.get('model_identity')}


# ---------------------------------------------------------------- the cut and its captions


def _frame(t):
    return math.floor(t * FPS + 1e-9) / FPS


def validate_profile(profile):
    """Raise ValueError when a material profile breaks its schema (needs jsonschema, which the runtime never imports)."""
    import jsonschema

    schema = json.loads((ROOT / 'docs/multi-style/schemas/material-profile.schema.json').read_text(encoding='utf-8'))
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(profile), key=lambda e: list(e.path))
    if errors:
        raise ValueError(
            'PROFILE_SCHEMA: ' + '; '.join(f'{"/".join(map(str, e.path))}: {e.message}' for e in errors[:5])
        )
    return profile


def cut_window(words, duration):
    """(start, end, how the end was chosen). From just before the first word to the last sentence end that leaves
    at least MIN_CUT_S; the opening was cut at a fixed length, so its last words may stop mid-sentence."""
    usable = [w for w in words if w['end'] <= duration - GUARD_S]
    if not usable:
        raise PrepareError('NO_WORDS_IN_OPENING')
    start = _frame(max(0.0, usable[0]['start'] - LEAD_S))
    bounds = []
    for _, b in cs.sentences(words):
        word = words[b]
        if word['end'] > duration - GUARD_S:
            continue
        closed = word['text'].strip()[-1:] in cs.SENTENCE_END or b < len(words) - 1 or duration - word['end'] >= 1.0
        if closed:
            bounds.append(word['end'])
    long_enough = [e for e in bounds if e - start >= MIN_CUT_S]
    end, how = (long_enough[-1], 'sentence') if long_enough else (usable[-1]['end'], 'last-word')
    return start, _frame(min(duration, end + TAIL_S)), how


def _in_lines(clause, limit):
    """A clause as groups of words of about the same length, each at most ``limit`` characters where words allow."""
    size = lambda ws: review_gates.count_chars(''.join(w['text'] for w in ws))  # noqa: E731
    total = size(clause)
    for parts in range(max(1, math.ceil(total / limit)), len(clause) + 1):
        groups, done = [[]], 0
        for w in clause:
            here = size([w])
            if groups[-1] and len(groups) < parts and done + here / 2 > total * len(groups) / parts:
                groups.append([])
            groups[-1].append(w)
            done += here
        if all(size(g) <= limit for g in groups):
            return groups
    return [[w] for w in clause]


def caption_cues(words, start, end, portrait=False):
    """One-line cues on clip c1, times relative to the clip start; split at punctuation, pauses and line length.

    They keep the release gate's caption rules (review_gates.b0_captions) unless the speech itself is too fast: every
    arm shows these captions, so one that broke a rule here would hold back every pack for what is not the pack's."""
    clauses, current = [], []
    for w in (w for w in words if start <= w['start'] and w['end'] <= end):
        if current and w['start'] - current[-1]['end'] >= CAPTION_PAUSE_S:
            clauses.append(current)
            current = []
        current.append(w)
        mark = w['text'].strip()[-1:]
        said = review_gates.count_chars(''.join(x['text'] for x in current))
        if mark and (mark in cs.SENTENCE_END or mark in SOFT_BREAK) and said >= 6:
            clauses.append(current)
            current = []
    if current:
        clauses.append(current)
    length, apart = round(end - start, 3), CAPTION_GAP_FRAMES / FPS
    while True:
        cues = []
        for k, clause in enumerate(clauses):
            for group in _in_lines(clause, CAPTION_CHARS['portrait' if portrait else 'landscape']):
                text = re.sub(f'[{re.escape(SOFT_BREAK)}]', ' ', cs.clean(''.join(w['text'] for w in group)))
                text = re.sub(r'\s+', ' ', text).strip()
                if text:
                    cues.append([max(0.0, group[0]['start'] - start), group[-1]['end'] - start + 0.1, text, k])
        for cue, after in zip(cues, cues[1:] + [None], strict=True):
            limit = after[0] - apart if after else length
            cue[1] = min(max(cue[1], cue[0] + CAPTION_MIN_S), limit)
        # too short to read, with speech right after it: split again together with the clause that follows (the last
        # one: that precedes). A clause of three lines or more is short of time because the speech is fast.
        lines = [c[3] for c in cues]
        short = [c[3] for c in cues if c[1] - c[0] < CAPTION_MIN_S - 1e-6 and lines.count(c[3]) <= 2]
        if not short or len(clauses) == 1:
            break
        k = min(short[0], len(clauses) - 2)
        clauses[k : k + 2] = [clauses[k] + clauses[k + 1]]
    return {
        f'cap{k + 1:03d}': {'clip_id': 'c1', 'start': round(a, 3), 'end': math.floor(b * 1000) / 1000, 'text': text}
        for k, (a, b, text, _) in enumerate(cues)
        if b > a
    }


def build_work(entry, media, words, folder, tools, definition, allow_font_substitute):
    """Copy the opening into the state folder and initialise its Work. Returns (head, cut info). The folder may be
    relative (build --out runs/e6): the Work store must be an absolute path, so it is resolved first."""
    state = Path(folder).expanduser().resolve() / 'state'
    if state.exists():
        shutil.rmtree(state)
    (state / 'media').mkdir(parents=True)
    talk = state / 'media' / 'talk.mp4'
    shutil.copyfile(media, talk)
    probe = tools.probe(str(talk))
    video = next(s for s in probe['streams'] if s['codec_type'] == 'video')
    width, height, duration = int(video['width']), int(video['height']), float(probe['duration'])
    start, end, how = cut_window(words, duration)
    font, family, deviation = arms.baseline_font(definition, allow_font_substitute)
    document = {
        'schema': 'work-document/1',
        'plan': {
            'schema': 'execution-plan/1',
            'fps': str(FPS),
            'width': width,
            'height': height,
            'fit': 'contain',
            'sources': {'talk': ref(talk)},
            'clips': [{'id': 'c1', 'source_id': 'talk', 'start': start, 'end': end, 'gain_db': 0}],
        },
        'captions': caption_cues(words, start, end, portrait=height > width),
        'caption_style': arms.baseline_caption_style(definition, width, height, font, family),
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {'material': entry.get('notice') or entry['title']},
    }
    scratch = state.parent / 'work-init'
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    work_ops.work_version(
        {
            'operation': 'work-version',
            'action': 'init',
            'store': str(state / 'work.sqlite3'),
            'work_id': 'e6-' + entry['id'],
            'document': document,
            'author': 'agent',
            'message': 'E6 剪辑结果：首段口播，整句字幕',
        },
        scratch,
        tools,
    )
    shutil.rmtree(scratch)
    head = write_channel._read(state / 'work.sqlite3')
    return head, {
        'window': [start, end],
        'end': how,
        'seconds': round(end - start, 3),
        'width': width,
        'height': height,
        'duration': duration,
        'audio_channels': next((int(s.get('channels', 0)) for s in probe['streams'] if s['codec_type'] == 'audio'), 0),
        'captions': len(document['captions']),
        'font_deviation': deviation,
    }


# ---------------------------------------------------------------- one material


def prepare(
    entry, cache, out, tools, definition, detector=None, interval_s=1.0, allow_font_substitute=False, root=ROOT
):
    folder = Path(out).expanduser().resolve() / entry['id']  # the store and every path written below are absolute
    transcript, transcript_path = transcript_of(folder)
    if transcript is None:
        raise PrepareError(f'TRANSCRIPT_MISSING: {entry["id"]}: run transcribe first')
    if (folder / 'observations.json').is_file() and not observations_current(folder):
        raise PrepareError(
            f'OBSERVATIONS_STALE: {entry["id"]}: observations.json answers another transcript; run observe again'
        )
    media = media_path(entry, cache)
    head, cut = build_work(entry, media, transcript['words'], folder, tools, definition, allow_font_substitute)
    talk = Path(head['document']['plan']['sources']['talk']['path'])
    window = tuple(cut['window'])
    observations = None
    if (folder / 'observations.json').is_file():
        observations = json.loads((folder / 'observations.json').read_text(encoding='utf-8'))
    transcript_sha = _sha(transcript_path)
    signals, report = cs.extract(transcript, transcript_sha, 'talk', observations)
    faces = subject_zones.detect(
        talk,
        'talk',
        interval_s,
        detector=detector,
        window=window,
        **({'detector_name': 'caller-supplied'} if detector else {}),
    )
    source = {
        'source_id': 'talk',
        'kind': 'video',
        'identity': {'sha256': head['document']['plan']['sources']['talk']['sha256']},
        'spec': {
            'duration_ms': round(cut['duration'] * 1000),
            'width': cut['width'],
            'height': cut['height'],
            'fps': str(FPS),
            'audio_channels': cut['audio_channels'],
        },
    }
    aspect = '9:16' if cut['height'] > cut['width'] else '16:9'
    profile = mp.build(
        {'work_id': head['work_id'], 'version': head['version'], 'document_sha256': head['document_sha256']},
        source,
        {'path': str(transcript_path), 'sha256': transcript_sha},
        transcript,
        signals,
        window,
        {'goal': GOAL, 'aspect_ratios': [aspect], 'exclusions': []},
        observations is not None,
        visual=faces['visual'] if faces['visual']['subject_tracks'] else None,
        visual_derived=faces['derived'],
        noise_floor=mp.noise_floor_db(talk, window),
    )
    try:
        validate_profile(profile)
    except ImportError:
        pass
    write(folder / 'profile.json', profile)
    result = style_route.route(
        profile, capabilities=style_route.local_capabilities(profile, root, tools), aspect=aspect, root=root
    )
    write(folder / 'route.json', result)
    packs = {
        e['pack']: {'eligibility': e['eligibility'], 'fit': e.get('scores', {}).get('fit'), 'reasons': e['reasons']}
        for e in result['evaluations']
    }
    assigned = sorted(
        p for p, e in packs.items() if e['eligibility'] in ('eligible', 'eligible-degraded') and (e['fit'] or 0) >= 0.35
    )
    kinds = {}
    for s in profile['signals']:
        kinds.setdefault(s['type'], 0)
        kinds[s['type']] += 1
    record = {
        'id': entry['id'],
        'unit': entry['e6']['unit'],
        'review': entry['e6'].get('review'),
        'title': entry['title'],
        'notice': entry.get('notice'),
        'aspect': aspect,
        'cut': {k: cut[k] for k in ('window', 'end', 'seconds', 'captions')},
        'work': {
            'store': str(folder / 'state' / 'work.sqlite3'),
            'work_id': head['work_id'],
            'version': head['version'],
        },
        'profile': str(folder / 'profile.json'),
        'words': len(mp.window_words(transcript['words'], window)),
        'signals': kinds,
        'rules': {k: report[k] for k in ('numeric', 'spec_pair', 'skipped')},
        'model_observations': report['model'],
        'faces': faces['summary'],
        'derived': profile['derived'],
        'audio': profile['audio'],
        'packs': packs,
        'assigned': assigned,
        'caption_checks': arms.caption_checks(head['document']),
    }
    if cut['font_deviation']:
        record['deviations'] = [cut['font_deviation']]
    write(folder / 'prepared.json', record)
    return record


def summary(records, out):
    """prepared.json, materials.json (b1a.py input) and arms.sh over all prepared materials."""
    out = Path(out).expanduser()
    per_pack = {}
    for r in records:
        for pack in r['assigned']:
            per_pack.setdefault(pack, []).append(r['id'])
    write(
        out / 'prepared.json',
        {
            'schema': 'e6-prepared/1',
            'brief': BRIEF,
            'goal': GOAL,
            'materials': records,
            'per_pack': {p: {'materials': len(ids), 'ids': ids} for p, ids in sorted(per_pack.items())},
            'unassigned': [r['id'] for r in records if not r['assigned']],
            'review_pending': [r['id'] for r in records if r['review'] != 'ok'],
        },
    )
    write(
        out / 'materials.json',
        [
            {
                'id': r['id'],
                'initial_state': str(Path(r['work']['store']).parent),
                'store': 'work.sqlite3',
                'brief': BRIEF,
                'aspect': r['aspect'],
            }
            for r in records
            if r['assigned']
        ],
    )
    lines = ['#!/bin/sh', '# one line per material: B1-P and the packs style-route assigned it (prereg §3)', 'set -e']
    q = lambda value: shlex.quote(str(value))  # noqa: E731  paths may hold spaces; only $E6_RUNS is left to the shell
    for r in records:
        if r['assigned']:
            lines.append(
                f'python3 evals/e6/arms.py --store {q(r["work"]["store"])} --version {q(r["work"]["version"])} '
                f'--profile {q(r["profile"])} --material {q(r["id"])} --out "${{E6_RUNS:-runs/E6}}"/{q(r["id"])} '
                f'--packs {q(",".join(r["assigned"]))}'
            )
    (out / 'arms.sh').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return {r: len(ids) for r, ids in per_pack.items()}


def public_summary(records):
    """What can go into the repository: counts, metrics and assignments, no local paths and no transcript text."""
    rows = []
    for r in records:
        row = {
            k: r[k]
            for k in (
                'id',
                'unit',
                'review',
                'aspect',
                'cut',
                'words',
                'signals',
                'rules',
                'derived',
                'audio',
                'assigned',
            )
        }
        row['work_version'] = r['work']['version']
        row['model_observations'] = {k: r['model_observations'][k] for k in ('observations', 'kept', 'model_identity')}
        row['model_observations']['issues'] = len(r['model_observations']['issues'])
        row['faces'] = {k: v for k, v in r['faces'].items() if k != 'source_size'}
        row['packs'] = {p: {'eligibility': e['eligibility'], 'fit': e['fit']} for p, e in r['packs'].items()}
        # B0 details are cue ids and numbers; typography details quote the caption, so only the names go out
        gates = r['caption_checks']
        row['caption_checks'] = {
            'B0': gates['B0']['failed'],
            'typography': sorted(gates['typography']['failed']),
        }
        rows.append(row)
    per_pack, caption_failures = {}, {}
    for r in records:
        for pack in r['assigned']:
            per_pack[pack] = per_pack.get(pack, 0) + 1
        for gate in r['caption_checks'].values():
            for name in gate['failed']:
                caption_failures[name] = caption_failures.get(name, 0) + 1
    return {
        'schema': 'e6-prepared-summary/1',
        'brief': BRIEF,
        'goal': GOAL,
        'per_pack': dict(sorted(per_pack.items())),
        'unassigned': [r['id'] for r in records if not r['assigned']],
        'review_pending': [r['id'] for r in records if r['review'] != 'ok'],
        'captions_passed': sum(1 for r in records if not any(g['failed'] for g in r['caption_checks'].values())),
        'caption_failures': dict(sorted(caption_failures.items())),
        'materials': rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('locks')
    p.add_argument('--model-dir', required=True)
    p.add_argument('--repo', required=True)
    p.add_argument('--revision', required=True)
    p.add_argument('--out', required=True, help='where to write the environment lock')
    for name in ('transcribe', 'prompts', 'observe', 'build'):
        p = sub.add_parser(name)
        p.add_argument('--lock', required=True)
        p.add_argument('--out', required=True)
        p.add_argument('--only', help='comma-separated material ids')
        p.add_argument('--reviewed-only', action='store_true', help='only units whose people-level review is ok')
        if name in ('transcribe', 'build'):
            p.add_argument('--cache', required=True)
        if name == 'transcribe':
            p.add_argument('--model-lock', required=True)
            p.add_argument('--environment-lock', required=True)
            p.add_argument('--threads', type=int)
        if name == 'observe':
            p.add_argument('--host-command', required=True, help='JSON list; {prompt_file} or {prompt}, else stdin')
            p.add_argument('--timeout', type=int, default=900)
        if name == 'build':
            p.add_argument('--interval', type=float, default=1.0, help='seconds between frames sampled for faces')
            p.add_argument('--allow-font-substitute', action='store_true')
            p.add_argument(
                '--summary-out', help='also write a summary without local paths or transcript text (for the repository)'
            )
    args = parser.parse_args(argv)
    if args.command == 'locks':
        model = model_lock(args.model_dir, args.repo, args.revision)
        env = environment_lock(Path(args.out).expanduser())
        print(json.dumps({'status': 'OK', 'model_lock': str(model), 'environment_lock': str(env)}))
        return 0
    lock = json.loads(Path(args.lock).read_text(encoding='utf-8'))
    picked = units(lock, args.reviewed_only, set(args.only.split(',')) if args.only else None)
    out = Path(args.out).expanduser().resolve()
    report = []
    if args.command == 'transcribe':
        tools = runtime.Tools()
        for entry in picked:
            report.append(
                transcribe(
                    entry,
                    args.cache,
                    out,
                    Path(args.model_lock).expanduser(),
                    Path(args.environment_lock).expanduser(),
                    tools,
                    args.threads,
                )
            )
            print(json.dumps(report[-1], ensure_ascii=False), flush=True)
    elif args.command == 'prompts':
        report = [{'id': e['id'], 'prompt': str(prompt(out / e['id']) or 'no transcript')} for e in picked]
    elif args.command == 'observe':
        for entry in picked:
            if observations_current(out / entry['id']) or transcript_of(out / entry['id'])[0] is None:
                continue  # a stale answer (another transcript) is asked again and replaced
            try:
                report.append(
                    {'id': entry['id'], **observe(out / entry['id'], json.loads(args.host_command), args.timeout)}
                )
            except (PrepareError, cs.SignalError, subprocess.TimeoutExpired) as exc:
                report.append({'id': entry['id'], 'error': str(exc)[:300]})
            print(json.dumps(report[-1], ensure_ascii=False), flush=True)
    else:
        tools, definition = runtime.Tools(), arms.load_definition()
        records = []
        for entry in picked:
            try:
                records.append(
                    prepare(
                        entry,
                        args.cache,
                        out,
                        tools,
                        definition,
                        interval_s=args.interval,
                        allow_font_substitute=args.allow_font_substitute,
                    )
                )
                print(
                    json.dumps(
                        {'id': entry['id'], 'assigned': records[-1]['assigned'], 'signals': records[-1]['signals']},
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            except (PrepareError, arms.ArmError, cs.SignalError) as exc:  # one material fails, the batch goes on
                report.append({'id': entry['id'], 'error': str(exc)[:300]})
                print(json.dumps(report[-1], ensure_ascii=False), flush=True)
        per_pack = summary(records, out)
        if args.summary_out:
            write(args.summary_out, public_summary(records))
        report = {'prepared': len(records), 'failed': report, 'per_pack': per_pack}
    print(json.dumps({'status': 'OK', 'report': report}, ensure_ascii=False)[:4000])
    return 0


if __name__ == '__main__':
    sys.exit(main())
