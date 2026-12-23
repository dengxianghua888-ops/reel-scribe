#!/usr/bin/env python3
"""design-token-resolve (architecture v2 R1.10): a design-system facet plus a canvas -> concrete tokens.

A design system (style-facet/1, kind design-system; docs/multi-style/06-pack-assembly.md) says what a
frame may look like: colour roles, type levels sized for a 1080-pixel short edge, layout slots per
aspect ratio, motion timings, Chinese typesetting rules. Components never read the facet; they get
the resolved tokens for one canvas:

  colors   role -> #RRGGBB, plus each role's area limit where the system sets one
  type     level -> font id, pixel size scaled to the canvas short edge, weight
  slots    slot -> [x, y, w, h] in even pixels (the overlay compositor needs even rects)
  motion   enter and exit in seconds, easing, allowed motion kinds, longest hold
  cjk      characters per line, kinsoku, keep numbers with units, vertical allowed
  css      the same values as CSS custom properties for component templates

Resolution is deterministic and fails with a named reason, never with a guessed default.
"""

import copy
import hashlib
import json
import math
import re
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FACETS = ROOT / 'styles' / 'facets'
ASPECTS = {'16:9': Fraction(16, 9), '9:16': Fraction(9, 16), '1:1': Fraction(1, 1)}
REQUIRED_COLORS = ('bg', 'ink', 'accent')
LEVELS = ('title', 'value', 'label', 'body')


class TokenError(Exception):
    @property
    def code(self):
        return str(self).split(':')[0]


def load_design_system(design_id, root=ROOT):
    """styles/facets/design-systems/<id>.json; accepts 'ds/<id>@<version>' references from packs."""
    match = re.fullmatch(r'(?:ds/)?([a-z0-9-]+)(?:@([0-9.]+))?', design_id)
    if not match:
        raise TokenError('DESIGN_SYSTEM_REF_INVALID: ' + str(design_id))
    path = Path(root) / 'styles' / 'facets' / 'design-systems' / (match.group(1) + '.json')
    if not path.is_file():
        raise TokenError('DESIGN_SYSTEM_UNKNOWN: ' + match.group(1))
    facet = json.loads(path.read_text(encoding='utf-8'))
    if match.group(2) and facet.get('version') != match.group(2):
        raise TokenError(
            f'DESIGN_SYSTEM_VERSION: {match.group(1)} is {facet.get("version")}, pack asks {match.group(2)}'
        )
    return facet


def aspect_of(width, height):
    ratio = Fraction(width, height)
    for name, value in ASPECTS.items():
        if abs(float(ratio - value)) < 0.01:
            return name
    raise TokenError(f'ASPECT_UNSUPPORTED: {width}x{height}')


def _even(value):
    return int(round(value / 2.0)) * 2


def resolve(facet, width, height):
    """Concrete tokens for one canvas. Raises TokenError naming what is missing or invalid."""
    if facet.get('schema') != 'style-facet/1' or facet.get('kind') != 'design-system':
        raise TokenError('NOT_A_DESIGN_SYSTEM')
    if type(width) is not int or type(height) is not int or width < 16 or height < 16 or width % 2 or height % 2:
        raise TokenError('CANVAS_INVALID: even integer width and height required')
    body = facet['body']
    aspect = aspect_of(width, height)
    scale = Fraction(min(width, height), 1080)
    colors, limits = {}, {}
    for role, spec in body['colors'].items():
        if not re.fullmatch(r'[0-9A-Fa-f]{6}', str(spec.get('rgb', ''))):
            raise TokenError('COLOR_INVALID: ' + role)
        colors[role] = '#' + spec['rgb'].upper()
        if 'max_area_ratio' in spec:
            limits[role] = spec['max_area_ratio']
    missing = [r for r in REQUIRED_COLORS if r not in colors]
    if missing:
        raise TokenError('COLOR_ROLE_MISSING: ' + ', '.join(missing))
    families = body['typography']['families']
    fonts = {}
    for role, family in families.items():
        if not family.get('font_id'):
            raise TokenError(f'FONT_UNBOUND: family {role} has no font_id')
        fonts[role] = family['font_id']
    levels = {}
    for level, spec in body['typography']['levels'].items():
        if spec['family'] not in fonts:
            raise TokenError(f'TYPE_LEVEL_FAMILY_UNKNOWN: {level} -> {spec["family"]}')
        levels[level] = {
            'font_id': fonts[spec['family']],
            'family': spec['family'],
            'px': max(1, math.ceil(spec['min_px'] * scale)),
            'weight': spec.get('weight', 400),
        }
    absent = [lv for lv in LEVELS if lv not in levels]
    if absent:
        raise TokenError('TYPE_LEVEL_MISSING: ' + ', '.join(absent))
    layout = body['layout'].get(aspect)
    if not layout:
        raise TokenError(f'DESIGN_SYSTEM_ASPECT_MISSING: {facet["id"]} has no {aspect} layout')
    slots = {}
    for name, rect in layout.items():
        x, y, w, h = (_even(rect[k] * (width if k in 'xw' else height)) for k in ('x', 'y', 'w', 'h'))
        w, h = min(w, width - x), min(h, height - y)
        if w < 2 or h < 2:
            raise TokenError('SLOT_EMPTY: ' + name)
        slots[name] = [x, y, w, h]
    motion = body['motion']
    tokens = {
        'schema': 'design-tokens/1',
        'design_system': {
            'id': facet['id'],
            'version': facet['version'],
            'sha256': hashlib.sha256(
                json.dumps(facet, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
            ).hexdigest(),
        },
        'canvas': {'width': width, 'height': height, 'aspect': aspect},
        'scale': float(scale),
        'colors': colors,
        'area_limits': limits,
        'type': levels,
        'fonts': fonts,
        'slots': slots,
        'motion': {
            'enter_s': motion['enter_ms'] / 1000,
            'exit_s': motion['exit_ms'] / 1000,
            'easing': motion['easing'],
            'allowed': list(motion.get('allowed', [])),
            'max_hold_s': motion.get('max_hold_ms', 0) / 1000,
        },
        'cjk': copy.deepcopy(body['typography'].get('cjk', {})),
        'texture': copy.deepcopy(body.get('texture', {})),
        'dos': list(body.get('dos', [])),
        'donts': list(body.get('donts', [])),
    }
    css = [f'--{role}: {value};' for role, value in sorted(colors.items())]
    css += [
        f'--{level}-size: {spec["px"]}px; --{level}-weight: {spec["weight"]}; --{level}-font: "{spec["font_id"]}-{spec["weight"]}";'
        for level, spec in sorted(levels.items())
    ]
    css += [
        f'--enter: {tokens["motion"]["enter_s"]}s; --exit: {tokens["motion"]["exit_s"]}s; --easing: {motion["easing"]};'
    ]
    tokens['css'] = ':root { ' + ' '.join(css) + ' }'
    return tokens
