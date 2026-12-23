#!/usr/bin/env python3
"""Clean E7 clips from real openings: short windows cut from the material lock's segments, each with a face box.

The deliverable category of E7 needs clips that are fine as they are; half of them get a defect
injected by inject.py. Face boxes come from OpenCV's frontal-face Haar cascade on a few frames per
clip (median box, padded to head and shoulders); a clip with no face found keeps no box and is
listed, and build_items.py gives it none of the two face defects. Boxes are
"detected", not ground truth: the labelling sheet shows them for a person to confirm.

Self-recorded openings (`channel: self-recorded`, E6 supplement channel 2) are skipped: their recording consent
covers E6 only (evals/resources.md §三).

  python3 evals/e7/clips.py --lock evals/materials/materials.lock.json --cache ~/eval-media \
      --out ~/eval-media/e7-clips --seconds 12 --per-material 2 --config-out ~/eval-media/e7-clean.json
"""

import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys


def duration(path):
    out = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return float(out.strip())


CUT_SETTINGS = [
    '-c:v',
    'libx264',
    '-pix_fmt',
    'yuv420p',
    '-r',
    '25',
    '-c:a',
    'aac',
    '-ar',
    '48000',
    '-ac',
    '2',
    '-movflags',
    '+faststart',
]


def cut(source, start, seconds, out):
    subprocess.run(
        [
            'ffmpeg',
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-ss',
            f'{start:.3f}',
            '-i',
            str(source),
            '-t',
            f'{seconds:.3f}',
            *CUT_SETTINGS,
            str(out),
        ],
        check=True,
    )
    return out


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def _cached(target, made_from):
    """True when target was cut from these exact inputs: the sidecar <clip>.cut.json records them."""
    stamp = target.with_name(target.name + '.cut.json')
    try:
        return target.is_file() and json.loads(stamp.read_text(encoding='utf-8')) == made_from
    except (OSError, ValueError):
        return False


def _frames(path, times):
    import numpy as np

    probe = json.loads(
        subprocess.run(
            [
                'ffprobe',
                '-v',
                'error',
                '-select_streams',
                'v:0',
                '-show_entries',
                'stream=width,height',
                '-of',
                'json',
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    width, height = probe['streams'][0]['width'], probe['streams'][0]['height']
    for t in times:
        raw = subprocess.run(
            [
                'ffmpeg',
                '-nostdin',
                '-v',
                'error',
                '-ss',
                f'{t:.3f}',
                '-i',
                str(path),
                '-frames:v',
                '1',
                '-f',
                'rawvideo',
                '-pix_fmt',
                'gray',
                '-',
            ],
            capture_output=True,
            check=True,
        ).stdout
        if len(raw) == width * height:
            yield width, height, np.frombuffer(raw, dtype='uint8').reshape(height, width)


def face_box(path, samples=5):
    """[x, y, w, h] head-and-shoulders box around the most common face, or None. Needs opencv (cv2)."""
    try:
        import cv2
    except ImportError:
        return None
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
    total = duration(path)
    times = [total * (k + 0.5) / samples for k in range(samples)]
    found, size = [], None
    for width, height, gray in _frames(path, times):
        size = (width, height)
        faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(max(24, height // 20),) * 2)
        if len(faces):
            found.append(max(faces, key=lambda f: f[2] * f[3]))
    if size is None or len(found) < max(2, samples // 2):
        return None
    x, y, w, h = (int(statistics.median(f[i] for f in found)) for i in range(4))
    width, height = size
    # pad the face to head and shoulders, keep it inside the frame and even-sized for the injector
    left, top = max(0, x - w // 4), max(0, y - h // 4)
    right, bottom = min(width, x + w + w // 4), min(height, y + h + h // 2)
    return [left // 2 * 2, top // 2 * 2, (right - left) // 2 * 2, (bottom - top) // 2 * 2]


def build(lock, cache, out, seconds=12.0, per_material=2):
    """Cut clips and return an e7-build clean_clips list plus a report of clips with no face box."""
    out = Path(out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    cache = Path(cache).expanduser()
    clips, no_face = [], []
    for entry in lock['files']:
        source = cache / entry['segment']['file']
        if entry.get('channel') == 'self-recorded' or not source.is_file():
            continue
        length = duration(source)
        usable = int(length // seconds)
        picks = [k * max(1, usable // per_material) for k in range(min(per_material, usable))]
        source_sha256 = _sha256(source) if picks else None
        for k in picks:
            target = out / f'{entry["id"]}-{k:02d}.mp4'
            # A clip is reused only when it came from the same source bytes, window and encoder settings; a rerun
            # with another --seconds or a re-fetched segment cuts it again rather than describe other footage.
            made_from = {
                'source_sha256': source_sha256,
                'start_s': k * seconds,
                'seconds': seconds,
                'settings': CUT_SETTINGS,
            }
            if not _cached(target, made_from):
                stamp = target.with_name(target.name + '.cut.json')
                stamp.unlink(missing_ok=True)
                cut(source, k * seconds, seconds, target)
                stamp.write_text(json.dumps(made_from) + '\n', encoding='utf-8')
            box = face_box(target)
            clip = {'path': str(target), 'material': entry['id'], 'window_s': [k * seconds, (k + 1) * seconds]}
            if box:
                clip.update(face_rect=box, face_source='detected-haar')
            else:
                no_face.append(target.name)
            clips.append(clip)
    return clips, no_face


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--lock', required=True)
    parser.add_argument('--cache', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--seconds', type=float, default=12.0)
    parser.add_argument('--per-material', type=int, default=2)
    parser.add_argument('--config-out', required=True, help='write an e7-build/1 config with these clean clips')
    args = parser.parse_args(argv)
    lock = json.loads(Path(args.lock).read_text(encoding='utf-8'))
    clips, no_face = build(lock, args.cache, args.out, args.seconds, args.per_material)
    config = {'schema': 'e7-build/1', 'seed': 7, 'e6_arms': [], 'clean_clips': clips, 'content': []}
    Path(args.config_out).expanduser().write_text(
        json.dumps(config, ensure_ascii=False, indent=1) + '\n', encoding='utf-8'
    )
    print(
        json.dumps(
            {'status': 'OK', 'clips': len(clips), 'with_face_box': len(clips) - len(no_face), 'no_face': no_face},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
