"""Caption mapping onto a normalized plan, ASS generation and caption burn.

Imports only kernel modules at module level; caption style, font binding and
source binding are reached inside the functions that need them.
"""

import copy
from pathlib import Path
import re
import shutil
from fractions import Fraction

from contract_core import exact_keys, fingerprint, number, require, sha256, source, span, write_json
from media_tools import display_size
from timeline_render import normalize_plan


def map_captions(request, directory, tools):
    exact_keys(
        request, ['operation', 'plan', 'cues', 'boundary_policy'], ['operation', 'plan', 'cues', 'boundary_policy']
    )
    require(request['boundary_policy'] in ['reject-partial', 'clip'], 'BOUNDARY_POLICY_REQUIRED')
    normalized = normalize_plan(request['plan'], tools)
    require(isinstance(request['cues'], list), 'CUES_ARRAY_REQUIRED')
    ids, mapped = set(), []
    for cue in request['cues']:
        exact_keys(
            cue,
            ['id', 'source_id', 'start', 'end', 'text', 'style_override'],
            ['id', 'source_id', 'start', 'end', 'text'],
        )
        require(isinstance(cue['id'], str) and cue['id'] and cue['id'] not in ids, 'CUE_ID_DUPLICATE_OR_EMPTY')
        ids.add(cue['id'])
        if 'style_override' in cue:
            from caption_style import validate_override

            validate_override(cue['style_override'], normalized['height'], cue['text'])
        require(isinstance(cue['text'], str) and cue['text'].strip(), 'CUE_TEXT_REQUIRED')
        require(cue['source_id'] in normalized['sources'], 'CUE_SOURCE_UNKNOWN')
        a, b = span(cue['start'], cue['end'], normalized['sources'][cue['source_id']]['media']['duration'])
        for clip in normalized['clips']:
            if cue['source_id'] != clip['source_id']:
                continue
            left, right = max(a, clip['start']), min(b, clip['effective_source_end'])
            if left >= right:
                continue
            partial = left > a or right < b
            require(not partial or request['boundary_policy'] == 'clip', 'PARTIAL_CUE: ' + cue['id'])
            speed = float(Fraction(clip['speed']))
            start = clip['output_start'] + (left - clip['start']) / speed
            end = min(clip['output_end'], clip['output_start'] + (right - clip['start']) / speed)
            require(start < end, 'CUE_LOST_TO_FRAME_QUANTIZATION')
            mapped.append(
                {
                    'id': cue['id'],
                    'clip_id': clip['id'],
                    'start': start,
                    'end': end,
                    'text': cue['text'],
                    'partial': partial,
                }
            )
            if 'style_override' in cue:
                mapped[-1]['style_override'] = copy.deepcopy(cue['style_override'])
    mapped.sort(key=lambda c: (c['start'], c['end']))
    write_json(
        directory / 'captions.json',
        {'schema': 'output-captions/1', 'plan_sha256': fingerprint(request['plan']), 'cues': mapped},
    )

    def timestamp(seconds):
        milliseconds = round(seconds * 1000)
        hours, milliseconds = divmod(milliseconds, 3600000)
        minutes, milliseconds = divmod(milliseconds, 60000)
        seconds, milliseconds = divmod(milliseconds, 1000)
        return f'{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}'

    with (directory / 'captions.srt').open('x', encoding='utf-8') as stream:
        for i, cue in enumerate(mapped, 1):
            require(round(cue['end'] * 1000) > round(cue['start'] * 1000), 'CUE_TOO_SHORT_FOR_SRT')
            stream.write(f'{i}\n{timestamp(cue["start"])} --> {timestamp(cue["end"])}\n{cue["text"]}\n\n')
    result = {
        'mapped_cues': len(mapped),
        'partial_cues': sum(x['partial'] for x in mapped),
        'text_modified': False,
        'semantic_accuracy': 'UNVERIFIED',
    }
    if any('style_override' in cue for cue in mapped):
        result['local_presentation'] = (
            'Preserved in captions.json only; SRT cannot represent style overrides; effective style requires downstream global style'
        )
    return result


def caption_ass(request, width, height, duration, *, layout_padding=0):
    """Canonical static ASS; padding preserves the original layout rectangle."""
    family = request['font_family']
    size = number(request['font_size'], 'font_size', 1)
    margin = number(request['margin_v'], 'margin_v', 0)
    rgb = request['color_rgb']
    require(isinstance(family, str) and bool(re.fullmatch(r'[\w \-]+', family)), 'FONT_FAMILY_INVALID')
    require(size <= height and margin < height, 'CAPTION_GEOMETRY_INVALID')
    require(isinstance(rgb, str) and bool(re.fullmatch('[0-9A-Fa-f]{6}', rgb)), 'COLOR_RGB_INVALID')
    require(isinstance(request['cues'], list) and request['cues'], 'CUES_REQUIRED')
    require(type(layout_padding) is int and layout_padding >= 0, 'CAPTION_PADDING_INVALID')
    outline = request.get('outline_px', 1)  # absent: the 1 px outline every earlier caption used
    require(type(outline) is int and 0 <= outline <= 20, 'OUTLINE_INVALID')
    ass = (
        '[Script Info]\nScriptType: v4.00+\nPlayResX: '
        + str(width + 2 * layout_padding)
        + '\nPlayResY: '
        + str(height + 2 * layout_padding)
        + '\nWrapStyle: 0\n'
    )
    ass += '[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n'
    ass += f'Style: Default,{family},{size},&H00{rgb[4:6]}{rgb[2:4]}{rgb[0:2]},&H00000000,1,{outline},0,2,{20 + layout_padding},{20 + layout_padding},{margin + layout_padding},1\n'
    local_names = {}
    for index, cue in enumerate(request['cues']):
        exact_keys(cue, ['start', 'end', 'text', 'style_override'], ['start', 'end', 'text'])
        if 'style_override' in cue:
            from caption_style import effective_style

            style = effective_style(
                {k: request[k] for k in ['font_family', 'font_size', 'margin_v', 'color_rgb']},
                cue['style_override'],
                height,
            )
            local_size = number(style['font_size'], 'font_size', 1)
            local_margin = number(style['margin_v'], 'margin_v', 0)
            local_rgb = style['color_rgb']
            require(local_size <= height and local_margin < height, 'CAPTION_GEOMETRY_INVALID')
            name = f'Cue{index:04d}'
            local_names[index] = name
            ass += f'Style: {name},{family},{local_size},&H00{local_rgb[4:6]}{local_rgb[2:4]}{local_rgb[0:2]},&H00000000,1,{outline},0,2,{20 + layout_padding},{20 + layout_padding},{local_margin + layout_padding},1\n'
    ass += '[Events]\nFormat: Layer, Start, End, Style, Text\n'
    previous_end = 0

    def ts(value):
        centis = round(value * 100)
        hours, centis = divmod(centis, 360000)
        mins, centis = divmod(centis, 6000)
        secs, centis = divmod(centis, 100)
        return f'{hours}:{mins:02}:{secs:02}.{centis:02}'

    for index, cue in enumerate(request['cues']):
        exact_keys(cue, ['start', 'end', 'text', 'style_override'], ['start', 'end', 'text'])
        a, b = span(cue['start'], cue['end'], duration)
        require(a >= previous_end, 'OVERLAPPING_CAPTIONS')
        previous_end = b
        require(round(b * 100) > round(a * 100), 'CUE_TOO_SHORT_FOR_ASS')
        require(isinstance(cue['text'], str) and cue['text'].strip(), 'CUE_TEXT_REQUIRED')
        # ASS override syntax must not be accepted through ordinary text.
        require(not any(x in cue['text'] for x in ['{', '}', '\\', '\r']), 'ASS_CONTROL_CHARACTERS_UNSUPPORTED')
        from caption_style import presentation_text

        text = presentation_text(cue['text'], cue.get('style_override')).replace('\n', r'\N')
        ass += f'Dialogue: 0,{ts(a)},{ts(b)},{local_names.get(index, "Default")},{text}\n'
    return ass


def caption_burn(request, directory, tools):
    exact_keys(
        request,
        ['operation', 'source', 'font', 'font_family', 'font_size', 'margin_v', 'color_rgb', 'outline_px', 'cues'],
        ['operation', 'source', 'font', 'font_family', 'font_size', 'margin_v', 'color_rgb', 'cues'],
    )
    asset = source(request['source'])
    font = source(request['font'])
    media = tools.probe(asset['path'])
    video = next((s for s in media['streams'] if s['codec_type'] == 'video'), None)
    require(video is not None, 'VIDEO_STREAM_REQUIRED')
    family = request['font_family']
    require(isinstance(family, str) and bool(re.fullmatch(r'[\w \-]+', family)), 'FONT_FAMILY_INVALID')
    size = number(request['font_size'], 'font_size', 1)
    margin = number(request['margin_v'], 'margin_v', 0)
    width, height = display_size(video)
    require(size <= height and margin < height, 'CAPTION_GEOMETRY_INVALID')
    rgb = request['color_rgb']
    require(isinstance(rgb, str) and bool(re.fullmatch('[0-9A-Fa-f]{6}', rgb)), 'COLOR_RGB_INVALID')
    require(isinstance(request['cues'], list) and request['cues'], 'CUES_REQUIRED')
    (directory / 'fonts').mkdir()
    suffix = Path(font['path']).suffix.lower()
    require(suffix in ['.ttf', '.otf', '.ttc'], 'FONT_FORMAT_UNSUPPORTED')
    from source_binding import execution_path

    shutil.copyfile(execution_path(font['path']), directory / 'fonts' / ('specified' + suffix))
    ass = caption_ass(request, width, height, media['duration'])
    (directory / 'captions.ass').write_text(ass, encoding='utf-8')
    strict = any('line_breaks' in c.get('style_override', {}) for c in request['cues'])
    binding = None
    if strict:
        from caption_font_binding import prepare, verify

        require(sha256(directory / 'fonts' / ('specified' + suffix)) == font['sha256'], 'CAPTION_FONT_CHANGED')
        binding = prepare(directory / 'fonts' / ('specified' + suffix), directory / 'font-binding', family)
    rendered = tools.ff(
        (['-loglevel', 'verbose'] if strict else [])
        + [
            '-i',
            asset['path'],
            '-vf',
            'ass=captions.ass:fontsdir=fonts',
            '-map',
            '0:v:0',
            '-map',
            '0:a?',
            '-c:v',
            'libx264',
            '-crf',
            '18',
            '-preset',
            'medium',
            '-c:a',
            'copy',
            'captioned.mp4',
        ],
        cwd=directory,
        **({'env': binding['env']} if strict else {}),
    )
    font_check = verify(rendered.stderr, binding, 'burn') if strict else None
    return {
        'source': asset,
        'font': font,
        'font_family': family,
        'cue_count': len(request['cues']),
        'visual_review': 'NOT_RUN',
        'font_fallback_verified': strict,
        'font_binding': font_check,
        'note': 'Burn performed; glyph/fallback and composition must be inspected on actual output',
    }
