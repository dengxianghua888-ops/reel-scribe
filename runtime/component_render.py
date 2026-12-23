#!/usr/bin/env python3
"""Component rendering (architecture v2 R1.10): component facet + props + design tokens -> offline render.

A component (style-facet/1, kind component; styles/facets/components/<id>/) is a template plus a
typed property table. Rendering one:
  1. check the props against the table (types, lengths, ranges, enums; defaults filled in);
  2. resolve the design system for the canvas (runtime/design_tokens.py);
  3. bind fonts from styles/fonts/fonts.json: the right face of the right weight, subset to the
     glyphs this render shows, written into the project; source and subset hashes are recorded;
  4. fill the template's placeholders; props travel as escaped JSON and reach the page through
     textContent only, so prop text can never become markup;
  5. render offline through runtime/html_render.py, which enforces the component rules.
"""

import hashlib
import json
import re
from pathlib import Path

from design_tokens import ROOT, TokenError, load_design_system, resolve
import html_render

PLACEHOLDERS = (
    'WIDTH',
    'HEIGHT',
    'DURATION',
    'CANVAS_BG',
    'FONT_FACES',
    'TOKENS_CSS',
    'SLOT_CSS',
    'PROPS_JSON',
    'TIMING_JSON',
)
ALWAYS_GLYPHS = '0123456789.,:%-+/ ×·…—，。、；：？！（）“”'


class ComponentError(Exception):
    @property
    def code(self):
        return str(self).split(':')[0]


def load_component(component_id, root=ROOT):
    match = re.fullmatch(r'(?:cmp/)?([a-z0-9-]+)(?:@([0-9.]+))?', component_id)
    if not match:
        raise ComponentError('COMPONENT_REF_INVALID: ' + str(component_id))
    folder = Path(root) / 'styles' / 'facets' / 'components' / match.group(1)
    if not (folder / 'component.json').is_file():
        raise ComponentError('COMPONENT_UNKNOWN: ' + match.group(1))
    facet = json.loads((folder / 'component.json').read_text(encoding='utf-8'))
    if match.group(2) and facet.get('version') != match.group(2):
        raise ComponentError(f'COMPONENT_VERSION: {match.group(1)} is {facet.get("version")}, asked {match.group(2)}')
    return facet, folder / 'template.html'


def _type_ok(kind, value):
    return {
        'string': isinstance(value, str),
        'integer': type(value) is int,
        'boolean': type(value) is bool,
        'number': type(value) in (int, float),
    }.get(kind, False)


def check_props(spec, props):
    """(filled props, problems). Unknown props, wrong types, lengths, ranges and enums are problems."""
    filled, problems = {}, []
    if not isinstance(props, dict):
        return {}, ['props must be an object']
    for name in sorted(set(props) - set(spec)):
        problems.append('unknown prop: ' + name)
    for name, rule in spec.items():
        if name not in props:
            if 'default' in rule:
                filled[name] = rule['default']
            else:
                problems.append('missing prop: ' + name)
            continue
        value = props[name]
        kind = rule['type']
        if kind == 'enum':
            if value not in rule['values']:
                problems.append(f'{name} must be one of {rule["values"]}')
        elif kind == 'array':
            if not isinstance(value, list):
                problems.append(name + ' must be an array')
            else:
                for i, item in enumerate(value):
                    if not isinstance(item, dict) or set(item) - set(rule['items']):
                        problems.append(f'{name}[{i}] fields: {sorted(rule["items"])}')
                        continue
                    for field, field_kind in rule['items'].items():
                        if field in item and not _type_ok(field_kind, item[field]):
                            problems.append(f'{name}[{i}].{field} must be {field_kind}')
                if 'max_items' in rule and len(value) > rule['max_items']:
                    problems.append(f'{name} has {len(value)} items, at most {rule["max_items"]}')
        elif not _type_ok(kind, value):
            problems.append(f'{name} must be {kind}')
        elif kind == 'string' and 'max_chars' in rule and len(value) > rule['max_chars']:
            problems.append(f'{name} has {len(value)} characters, at most {rule["max_chars"]}')
        elif kind in ('integer', 'number') and (value < rule.get('min', value) or value > rule.get('max', value)):
            problems.append(f'{name} out of range [{rule.get("min")}, {rule.get("max")}]')
        filled[name] = value
    for name, rule in spec.items():  # cross-field rules, once every value is known
        value = filled.get(name)
        if 'index_of' in rule and isinstance(value, int) and isinstance(filled.get(rule['index_of']), list):
            if not 0 <= value < len(filled[rule['index_of']]):
                problems.append(f'{name} must index {rule["index_of"]} (0..{len(filled[rule["index_of"]]) - 1})')
        if 'ranges_within' in rule and isinstance(value, list) and isinstance(filled.get(rule['ranges_within']), str):
            size = len(filled[rule['ranges_within']])
            for i, item in enumerate(value):
                if isinstance(item, dict) and not (0 <= item.get('start', -1) < item.get('end', -1) <= size):
                    problems.append(f'{name}[{i}] must satisfy 0 <= start < end <= {size}')
    return filled, problems


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def bind_fonts(tokens, glyphs, folder, root=ROOT):
    """Subset each (font, weight) the tokens use to the glyphs shown; write fonts/ into folder.

    Returns (@font-face CSS, records). The face is chosen by name inside a collection (the first
    face of Noto CJK collections is Japanese) and the nearest registered weight is used."""
    try:
        from fontTools import subset
        from fontTools.ttLib import TTCollection, TTFont
    except ImportError as exc:
        raise ComponentError('FONTTOOLS_MISSING: pip install fonttools==4.60.1') from exc
    registry = json.loads((Path(root) / 'styles' / 'fonts' / 'fonts.json').read_text(encoding='utf-8'))['fonts']
    wanted = sorted({(spec['font_id'], spec['weight']) for spec in tokens['type'].values()})
    (Path(folder) / 'fonts').mkdir(parents=True, exist_ok=True)
    css, records = [], []
    for font_id, weight in wanted:
        entry = registry.get(font_id)
        if entry is None:
            raise ComponentError('FONT_UNKNOWN: ' + font_id)
        nearest = min(entry['weights'], key=lambda w: (abs(int(w) - weight), -int(w)))
        source = next((Path(p) for p in entry['weights'][nearest] if Path(p).is_file()), None)
        if source is None:
            raise ComponentError(f'FONT_FILE_MISSING: {font_id} {nearest}: install fonts-noto-cjk')
        if source.suffix.lower() in ('.ttc', '.otc'):
            faces = TTCollection(str(source)).fonts
            matches = [f for f in faces if f['name'].getDebugName(1) == entry['face_name']]
            if not matches:
                raise ComponentError(f'FONT_FACE_MISSING: {entry["face_name"]} in {source.name}')
            font = matches[0]
        else:
            font = TTFont(str(source))
        options = subset.Options()
        options.layout_features = ['*']
        options.notdef_outline = True
        subsetter = subset.Subsetter(options)
        subsetter.populate(text=glyphs)
        subsetter.subset(font)
        name = f'{font_id}-{weight}.otf'
        out = Path(folder) / 'fonts' / name
        font.save(str(out))
        css.append(
            f'@font-face {{ font-family: "{font_id}-{weight}"; src: url("fonts/{name}"); font-weight: {weight}; }}'
        )
        records.append(
            {
                'font_id': font_id,
                'weight': weight,
                'file_weight': int(nearest),
                'license': entry['license'],
                'source': {
                    'path': str(source),
                    'sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                    'face': entry['face_name'],
                },
                'subset_sha256': hashlib.sha256(out.read_bytes()).hexdigest(),
                'glyphs': len(set(glyphs)),
            }
        )
    return '\n'.join(css), records


def _json_for_script(value):
    return json.dumps(value, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')


def build(
    component_id,
    props,
    design_system,
    width,
    height,
    slot,
    duration_s,
    folder,
    canvas_bg='#000000',
    fonts=True,
    root=ROOT,
):
    """Write a renderable project into folder. Returns a manifest of everything that went in.
    fonts=False writes empty font placeholders, for rule checks where fontTools is not installed."""
    facet, template = load_component(component_id, root)
    body = facet['body']
    filled, problems = check_props(body['props'], props)
    if problems:
        raise ComponentError('PROPS_INVALID: ' + '; '.join(problems))
    try:
        tokens = resolve(
            load_design_system(design_system, root) if isinstance(design_system, str) else design_system, width, height
        )
    except TokenError as exc:
        raise ComponentError(str(exc)) from exc
    if body.get('motion') and tokens['motion']['allowed'] and body['motion'] not in tokens['motion']['allowed']:
        raise ComponentError(
            f'MOTION_NOT_ALLOWED: {body["motion"]}; {tokens["design_system"]["id"]} allows '
            f'{tokens["motion"]["allowed"]}'
        )
    allowed = [s for s in body['placement']['slots'] if s in tokens['slots']]
    if slot not in allowed:
        raise ComponentError(f'SLOT_NOT_ALLOWED: {slot}; this component and design system allow {allowed}')
    timing = body['timing']
    hold = duration_s - tokens['motion']['enter_s'] - tokens['motion']['exit_s']
    if hold * 1000 < timing.get('min_hold_ms', 0):
        raise ComponentError(f'DURATION_TOO_SHORT: hold {hold:.2f} s, component needs {timing["min_hold_ms"] / 1000} s')
    if tokens['motion']['max_hold_s'] and hold > tokens['motion']['max_hold_s']:
        raise ComponentError(
            f'DURATION_TOO_LONG: hold {hold:.2f} s, design system allows {tokens["motion"]["max_hold_s"]} s'
        )
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    glyphs = ''.join(sorted(set(''.join(_strings(filled)) + ALWAYS_GLYPHS)))
    if fonts:
        font_css, font_records = bind_fonts(tokens, glyphs, folder, root)
    else:
        (folder / 'fonts').mkdir(exist_ok=True)
        wanted = sorted({(spec['font_id'], spec['weight']) for spec in tokens['type'].values()})
        for font_id, weight in wanted:
            (folder / 'fonts' / f'{font_id}-{weight}.otf').write_bytes(b'')
        font_css = '\n'.join(
            f'@font-face {{ font-family: "{f}-{w}"; src: url("fonts/{f}-{w}.otf"); font-weight: {w}; }}'
            for f, w in wanted
        )
        font_records = []
    x, y, w, h = tokens['slots'][slot]
    values = {
        'WIDTH': str(width),
        'HEIGHT': str(height),
        'DURATION': f'{duration_s:g}',
        'CANVAS_BG': canvas_bg,
        'FONT_FACES': font_css,
        'TOKENS_CSS': tokens['css'],
        'SLOT_CSS': f'left: {x}px; top: {y}px; width: {w}px; height: {h}px;',
        'PROPS_JSON': _json_for_script(filled),
        'TIMING_JSON': _json_for_script(
            {
                'duration_s': duration_s,
                'enter_s': tokens['motion']['enter_s'],
                'exit_s': tokens['motion']['exit_s'],
                'lead_s': timing.get('lead_ms', 0) / 1000,
                'cjk': tokens['cjk'],
                'slot': [x, y, w, h],
            }
        ),
    }
    html = template.read_text(encoding='utf-8')
    for key in PLACEHOLDERS:
        html = html.replace('{{' + key + '}}', values[key])
    left = re.findall(r'\{\{[A-Z_]+\}\}', html)
    if left:
        raise ComponentError('TEMPLATE_PLACEHOLDER_UNKNOWN: ' + ', '.join(sorted(set(left))))
    (folder / 'index.html').write_text(html, encoding='utf-8')
    return {
        'schema': 'component-render/1',
        'component': {'id': facet['id'], 'version': facet['version']},
        'props': filled,
        'props_sha256': hashlib.sha256(_json_for_script(filled).encode('utf-8')).hexdigest(),
        'design_tokens': {k: tokens[k] for k in ('design_system', 'canvas')},
        'slot': {'name': slot, 'rect': [x, y, w, h]},
        'duration_s': duration_s,
        'fonts': font_records,
    }


def render(
    component_id,
    props,
    design_system,
    width,
    height,
    fps,
    slot,
    duration_s,
    output,
    tools,
    workdir,
    canvas_bg='#000000',
    root=ROOT,
    alpha=False,
):
    """Build into workdir and render offline to output. Returns the build manifest plus the render identity.

    alpha=True renders a transparent canvas to MOV (ProRes 4444): a layer for visual-layer-render
    that covers the whole frame, transparent outside the component."""
    manifest = build(
        component_id,
        props,
        design_system,
        width,
        height,
        slot,
        duration_s,
        workdir,
        'transparent' if alpha else canvas_bg,
        True,
        root,
    )
    rendered = html_render.render(workdir, output, fps, tools, container='mov' if alpha else 'mp4')
    return {**manifest, 'fps': fps, **rendered}
