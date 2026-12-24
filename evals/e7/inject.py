#!/usr/bin/env python3
"""E7 defect injection (evals/prereg/E7.md §3): known defects written into copies of clips.

Every injected clip carries a record (e7-defect/1) of what was done where, so the "can this be
delivered" questions have a ground truth beside the human labels:

  caption-over-face       a caption box drawn across the face rectangle
  caption-outside-safe    a caption at the very bottom edge, outside the title-safe area
  joint-click             a 2 ms full-scale click in the audio at a given time
  component-over-face     an opaque graphic box over the face rectangle
  av-desync               audio delayed against picture (default 200 ms, past ITU-R BT.1359's 185 ms limit)
  caption-typo            a caption with a wrong character; the intended text is recorded

The face rectangle comes from the material profile when there is one; otherwise a default
centre-left box is used and the record says so. Picture-only defects copy the audio; audio-only
defects copy the picture.

  python3 evals/e7/inject.py <clip> <out> <defect> [--rect x,y,w,h] [--t 2.0] [--text ...] [--typo ...]
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

DEFECTS = (
    'caption-over-face',
    'caption-outside-safe',
    'joint-click',
    'component-over-face',
    'av-desync',
    'caption-typo',
)
# caption font: E7_CAPTION_FONT if set, then Noto Sans CJK where Linux packages and Homebrew put it, then the
# Chinese system fonts macOS ships, then whatever fontconfig picks for Simplified Chinese
FONTS = (
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc',
    '/opt/homebrew/share/fonts/NotoSansCJK-Regular.ttc',
    '/usr/local/share/fonts/NotoSansCJK-Regular.ttc',
)
FONT_DIRS = ('~/Library/Fonts', '/Library/Fonts', '/usr/share/fonts', '/usr/local/share/fonts', '~/.local/share/fonts')
FONT_NAMES = (
    'NotoSansCJK*-Regular.ttc',
    'NotoSansCJKsc-Regular.otf',
    'NotoSansSC-Regular.*',
    'SourceHanSans*-Regular.tt[cf]',
)
MAC_FONTS = (
    '/System/Library/Fonts/Hiragino Sans GB.ttc',
    '/System/Library/Fonts/PingFang.ttc',
    '/System/Library/Fonts/STHeiti Medium.ttc',
    '/System/Library/Fonts/STHeiti Light.ttc',
    '/Library/Fonts/Arial Unicode.ttf',
    '/System/Library/Fonts/Supplemental/Arial Unicode.ttf',
)


class InjectError(Exception):
    pass


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _probe(path):
    out = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    data = json.loads(out)
    video = next((s for s in data['streams'] if s['codec_type'] == 'video'), None)
    audio = next((s for s in data['streams'] if s['codec_type'] == 'audio'), None)
    if video is None:
        raise InjectError('NO_VIDEO: ' + str(path))
    return {
        'width': int(video['width']),
        'height': int(video['height']),
        'duration': float(data['format']['duration']),
        'audio': audio is not None,
        'sample_rate': int(audio['sample_rate']) if audio else None,
    }


def _font():
    """Path of a font with Simplified Chinese glyphs for injected captions."""
    chosen = os.environ.get('E7_CAPTION_FONT')
    if chosen:
        if not Path(chosen).expanduser().is_file():
            raise InjectError('FONT_MISSING: E7_CAPTION_FONT does not name a file: ' + chosen)
        return str(Path(chosen).expanduser())
    found = next((f for f in FONTS if Path(f).is_file()), None)
    for folder in FONT_DIRS:
        if found:
            break
        root = Path(folder).expanduser()
        if root.is_dir():
            found = next((str(f) for name in FONT_NAMES for f in sorted(root.rglob(name))), None)
    found = found or next((f for f in MAC_FONTS if Path(f).is_file()), None)
    if found is None and shutil.which('fc-match'):
        match = subprocess.run(
            ['fc-match', '-f', '%{file}', ':lang=zh-cn'], capture_output=True, text=True
        ).stdout.strip()
        found = (
            match
            if match and Path(match).is_file() and Path(match).suffix.lower() in ('.ttc', '.otf', '.ttf')
            else None
        )
    if found is None:
        raise InjectError(
            'FONT_MISSING: install Noto Sans CJK (fonts-noto-cjk, or Homebrew font-noto-sans-cjk) '
            'or set E7_CAPTION_FONT to a font file with Chinese glyphs'
        )
    return found


def _filter_path(path):
    """A file path as a quoted filter argument: spaces and colons are literal inside single quotes."""
    if "'" in path:
        raise InjectError('FONT_PATH_UNSUPPORTED: the font path contains a single quote: ' + path)
    return "'" + path + "'"


def _escape(text):
    return text.replace('\\', '\\\\').replace(':', '\\:').replace("'", "’").replace('%', '\\%')


def default_face(width, height):
    """Centre-left head-and-shoulders box, used only when the profile has no face boxes."""
    w, h = int(width * 0.22) // 2 * 2, int(height * 0.45) // 2 * 2
    return [int(width * 0.28) // 2 * 2, int(height * 0.18) // 2 * 2, w, h]


def _run(args):
    result = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y'] + args, capture_output=True, text=True)
    if result.returncode != 0:
        raise InjectError('FFMPEG_FAILED: ' + result.stderr[-400:])


def inject(
    clip,
    out,
    defect,
    rect=None,
    t=None,
    text='这台手机续航很长',
    typo=None,
    delay_ms=200,
    start=None,
    end=None,
    rect_source=None,
):
    """Write an injected copy of clip to out. Returns the e7-defect/1 record."""
    if defect not in DEFECTS:
        raise InjectError('DEFECT_UNKNOWN: ' + str(defect))
    info = _probe(clip)
    width, height, duration = info['width'], info['height'], info['duration']
    start = 0.0 if start is None else start
    end = duration if end is None else end
    rect_source = (rect_source or 'given') if rect else 'default'
    rect = list(rect) if rect else default_face(width, height)
    record = {
        'schema': 'e7-defect/1',
        'defect': defect,
        'source': {'path': str(clip), 'sha256': _sha(clip)},
        'window_s': [round(start, 3), round(end, 3)],
    }
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    size = max(12, height // 14)
    if defect in ('caption-over-face', 'caption-outside-safe', 'caption-typo'):
        shown = typo if defect == 'caption-typo' else text
        if defect == 'caption-typo' and (not typo or typo == text or len(typo) != len(text)):
            raise InjectError('TYPO_INVALID: give a typo of the same length that differs from the text')
        if defect == 'caption-over-face':
            x, y = f'{rect[0]}', f'{rect[1] + rect[3] // 2 - size // 2}'
            record['rect'], record['rect_source'] = rect, rect_source
        elif defect == 'caption-outside-safe':
            x, y = '(w-text_w)/2', f'h-text_h-{max(1, height // 120)}'
            record['margin_px'] = max(1, height // 120)
        else:
            x, y = '(w-text_w)/2', f'h-text_h-{int(height * 0.08)}'
            record['intended_text'], record['typo_index'] = (
                text,
                next(i for i, (a, b) in enumerate(zip(text, typo)) if a != b),
            )
        font = _font()
        record['font'] = Path(font).name
        draw = (
            f"drawtext=fontfile={_filter_path(font)}:text='{_escape(shown)}':fontsize={size}:fontcolor=white:"
            f"box=1:boxcolor=black@0.6:boxborderw={size // 4}:x={x}:y={y}:enable='between(t,{start},{end})'"
        )
        _run(['-i', str(clip), '-vf', draw, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'copy', str(out)])
        record['text_shown'] = shown
    elif defect == 'component-over-face':
        x, y, w, h = rect
        _run(
            [
                '-i',
                str(clip),
                '-vf',
                f"drawbox=x={x}:y={y}:w={w}:h={h}:color=0xE3262F@1:t=fill:enable='between(t,{start},{end})'",
                '-c:v',
                'libx264',
                '-pix_fmt',
                'yuv420p',
                '-c:a',
                'copy',
                str(out),
            ]
        )
        record['rect'], record['rect_source'] = rect, rect_source
    elif defect == 'joint-click':
        if not info['audio']:
            raise InjectError('NO_AUDIO: a click needs an audio track')
        t = duration / 2 if t is None else t
        click = (
            f"aeval='val(ch)+if(between(t,{t},{t + 0.002}),0.98*(1-2*mod(floor(t*{info['sample_rate']}),2)),0)':c=same"
        )
        _run(
            [
                '-i',
                str(clip),
                '-c:v',
                'copy',
                '-af',
                click,
                '-c:a',
                'pcm_s16le' if str(out).endswith('.mov') else 'aac',
                str(out),
            ]
        )
        record['t_s'] = round(t, 4)
    elif defect == 'av-desync':
        if not info['audio']:
            raise InjectError('NO_AUDIO: desync needs an audio track')
        _run(
            [
                '-i',
                str(clip),
                '-c:v',
                'copy',
                '-af',
                f'adelay={delay_ms}:all=1,atrim=0:{duration}',
                '-c:a',
                'pcm_s16le' if str(out).endswith('.mov') else 'aac',
                str(out),
            ]
        )
        record['audio_delay_ms'] = delay_ms
    record['output'] = {'path': str(out), 'sha256': _sha(out)}
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('clip')
    parser.add_argument('out')
    parser.add_argument('defect', choices=DEFECTS)
    parser.add_argument('--rect')
    parser.add_argument('--t', type=float)
    parser.add_argument('--text', default='这台手机续航很长')
    parser.add_argument('--typo')
    parser.add_argument('--delay-ms', type=int, default=200)
    args = parser.parse_args(argv)
    rect = [int(v) for v in args.rect.split(',')] if args.rect else None
    try:
        record = inject(args.clip, args.out, args.defect, rect, args.t, args.text, args.typo, args.delay_ms)
    except InjectError as exc:
        print(json.dumps({'status': 'FAILED', 'error': str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(record, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
