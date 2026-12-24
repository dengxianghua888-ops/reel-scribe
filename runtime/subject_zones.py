#!/usr/bin/env python3
"""subject-safe-zone-detect, faces first (docs/multi-style/07-atomic-increments.md §一, P0).

Samples one frame every interval_s, finds the largest frontal face in each (OpenCV's Haar cascade
unless a detector is passed in), and reports:

  subject_tracks   one face track: a box per sampled frame with a face, in source pixels, with the
                   share of sampled frames that had one as its confidence;
  free_regions     per side, the share of frames-with-a-face where at least FREE_MIN of the frame
                   width lies between the speaker and that edge (room for a side panel); the speaker
                   is taken as SHOULDERS face widths centred on the face, for head and shoulders;
  free_side        "left" / "right" / "both" when that side is free in at least SIDE_SHARE of those
                   frames, "none" when neither is; not stated when faces were found in fewer than
                   MIN_FACE_SHARE of the samples (the detector is not reliable enough to say);
  face_center_ratio  share of frames-with-a-face whose face centre is in the middle third.

The cascade misses profiles, small and occluded faces and finds false ones; the boxes are
detections, not ground truth, and do not replace a person checking occlusion on the rendered
frames (07 chapter). Internal (visibility: internal): plain runtime functions during the freeze.
"""

import json

from media_tools import display_size
from process_core import exec_tool

FREE_MIN = 0.3
SHOULDERS = 3.0
SIDE_SHARE = 0.6
MIN_FACE_SHARE = 0.5


def probe(path, ffprobe='ffprobe'):

    out = json.loads(
        exec_tool(
            [
                ffprobe,
                '-v',
                'error',
                '-select_streams',
                'v:0',
                '-show_entries',
                'stream=width,height:stream_tags=rotate:stream_side_data=rotation:format=duration',
                '-of',
                'json',
                str(path),
            ],
            timeout=120,
            failure='PROBE_FAILED',
            tail=300,
        ).stdout
    )
    return (*display_size(out['streams'][0]), float(out['format']['duration']))


def frames(path, interval_s=1.0, width=640, ffmpeg='ffmpeg', ffprobe='ffprobe'):
    """(source width, source height, [(t seconds, gray frame as a numpy array at the scaled size)])."""
    import numpy as np

    src_w, src_h, _ = probe(path, ffprobe)
    w = min(width, src_w) // 2 * 2
    h = round(src_h * w / src_w) // 2 * 2
    raw = exec_tool(
        [
            ffmpeg,
            '-nostdin',
            '-v',
            'error',
            '-i',
            str(path),
            '-vf',
            f'fps=1/{interval_s},scale={w}:{h}',
            '-f',
            'rawvideo',
            '-pix_fmt',
            'gray',
            '-',
        ],
        timeout=1800,
        binary=True,
        failure='FRAME_DECODE_FAILED',
        tail=300,
    ).stdout
    size = w * h
    return (
        src_w,
        src_h,
        [
            (k * interval_s, np.frombuffer(raw[k * size : (k + 1) * size], dtype='uint8').reshape(h, w))
            for k in range(len(raw) // size)
        ],
    )


def haar_detector():
    """A detector(gray) -> [(x, y, w, h)] using OpenCV's frontal-face cascade. Needs opencv-python."""
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError('FACE_DETECTOR_UNAVAILABLE: install opencv-python (4.x ships the Haar cascades)') from exc
    if not hasattr(cv2, 'CascadeClassifier'):  # removed in OpenCV 5
        raise RuntimeError(
            f'FACE_DETECTOR_UNAVAILABLE: OpenCV {cv2.__version__} has no Haar cascade detector; '
            'install opencv-python 4.x ("opencv-python<5")'
        )
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')

    def detect(gray):
        found = cascade.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=6, minSize=(max(24, gray.shape[0] // 12),) * 2
        )
        return [tuple(int(v) for v in f) for f in found]

    return detect


def summarize(boxes, samples, width):
    """Free sides and centre share from face boxes ({x, width}) over `samples` sampled frames."""
    summary = {
        'samples': samples,
        'with_face': len(boxes),
        'face_share': round(len(boxes) / samples, 3) if samples else 0.0,
    }
    if not boxes:
        summary.update(free_side=None, reason='no face found')
        return summary
    body = [
        (b['x'] + b['width'] / 2 - SHOULDERS * b['width'] / 2, b['x'] + b['width'] / 2 + SHOULDERS * b['width'] / 2)
        for b in boxes
    ]
    left = sum(1 for a, _ in body if a / width >= FREE_MIN) / len(boxes)
    right = sum(1 for _, b in body if (width - b) / width >= FREE_MIN) / len(boxes)
    centre = sum(1 for b in boxes if width / 3 <= b['x'] + b['width'] / 2 <= 2 * width / 3) / len(boxes)
    summary.update(left_free_share=round(left, 3), right_free_share=round(right, 3), face_center_ratio=round(centre, 3))
    if summary['face_share'] < MIN_FACE_SHARE:
        summary.update(
            free_side=None, reason=f'faces in {summary["face_share"]:.0%} of samples, below {MIN_FACE_SHARE:.0%}'
        )
    else:
        sides = [s for s, share in (('left', left), ('right', right)) if share >= SIDE_SHARE]
        summary['free_side'] = 'both' if len(sides) == 2 else (sides[0] if sides else 'none')
    return summary


def detect(
    path, source_id, interval_s=1.0, detector=None, detector_name=None, window=None, ffmpeg='ffmpeg', ffprobe='ffprobe'
):
    """{'visual': material-profile visual block, 'derived': free_side and face_center_ratio when known,
    'summary': counts}. window=(start, end) seconds limits the samples to the part the cut uses."""
    if detector is None:
        detector, detector_name = haar_detector(), 'opencv-haar-frontalface-default'
    src_w, src_h, sampled = frames(path, interval_s, ffmpeg=ffmpeg, ffprobe=ffprobe)
    if window:
        sampled = [(t, f) for t, f in sampled if window[0] <= t < window[1]]
    boxes = []
    for t, gray in sampled:
        faces = detector(gray)
        if not faces:
            continue
        x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
        k = src_w / gray.shape[1]
        boxes.append(
            {
                't_ms': round(t * 1000),
                'x': round(x * k),
                'y': round(y * k),
                'width': max(1, round(w * k)),
                'height': max(1, round(h * k)),
            }
        )
    summary = summarize(boxes, len(sampled), src_w)
    visual = {'subject_tracks': [], 'free_regions': []}
    if boxes:
        visual['subject_tracks'].append(
            {
                'source_id': source_id,
                'kind': 'face',
                'confidence': summary['face_share'],
                'range_ms': [boxes[0]['t_ms'], boxes[-1]['t_ms'] + round(interval_s * 1000)],
                'boxes': boxes,
            }
        )
        visual['free_regions'] = [
            {'side': 'left', 'ratio_of_time': summary['left_free_share'], 'basis': 'frames with a face'},
            {'side': 'right', 'ratio_of_time': summary['right_free_share'], 'basis': 'frames with a face'},
        ]
    derived = {}
    if summary.get('free_side'):
        derived['free_side'] = summary['free_side']
    if 'face_center_ratio' in summary:
        derived['face_center_ratio'] = summary['face_center_ratio']
    return {
        'visual': visual,
        'derived': derived,
        'summary': {
            **summary,
            'interval_s': interval_s,
            'source_size': [src_w, src_h],
            'detector': detector_name or 'caller-supplied',
        },
    }
