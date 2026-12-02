#!/usr/bin/env python3
"""Applying a style plan to a Work (architecture v2 R1.10): style-plan/1 -> alpha layers -> visual_layers.

The write channel's apply_style_plan and set_component_props call this to prepare their candidate:

  apply_style_plan     check the plan against the Work (same canvas, same cuts, facets unchanged),
                       render every scheduled event as a transparent layer, and replace the Work's
                       style layers (visual_layers whose id starts with "style.") with the new set;
  set_component_props  re-render one instance with changed props; every other layer stays as it is.

Layers cover the whole frame (the component draws inside its slot, the rest is transparent) and
are anchored to the clip under their first frame, so a later trim before them moves them along.
Renders are content-addressed under <store>.channel/style-layers/: the same component, props,
facets, canvas, rate and length give the same file, which is reused after its hash is checked.
What the Work keeps about each instance (component, props, slot, length, facet digests) is in
notes.style_plan; set_component_props reads it from there.

Not handled: clips with a speed change (the plan's edit map assumes 1x), and captions: the plan's
emphasis words and give-way ranges are recorded in the plan only, since caption styles are not built.
"""
import hashlib
import json
from fractions import Fraction
from pathlib import Path

import component_render as cr
import style_pack_compile as spc

PREFIX = 'style.'


class StyleApplyError(Exception):
    def __init__(self, code, conflicts=(), remedies=()):
        super().__init__(code)
        self.code = code
        self.conflicts = [str(c) for c in conflicts]
        self.remedies = [str(r) for r in remedies]


def _real_renderer(job, fps, output, tools, workdir):
    cr.render(job['component_id'], job['props'], job['design_system'], job['width'], job['height'], fps, job['slot'],
              job['duration_s'], output, tools, workdir, alpha=True)


RENDERER = _real_renderer  # replaced in tests that run without Node


def load_plan(ref, store):
    if not (isinstance(ref, dict) and set(ref) == {'path', 'sha256'} and isinstance(ref['path'], str)):
        raise StyleApplyError('INTENT_INVALID', ['params.style_plan 需要 path 与 sha256'])
    path = Path(ref['path'])
    path = path if path.is_absolute() else Path(store).parent / path
    if not path.is_file():
        raise StyleApplyError('STYLE_PLAN_FILE_MISSING', [ref['path']], ['核对风格计划路径'])
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != ref['sha256']:
        raise StyleApplyError('STYLE_PLAN_HASH_MISMATCH', [ref['path']], ['风格计划已变化，重新读取后重提'])
    try:
        plan = json.loads(data.decode('utf-8'))
    except ValueError as exc:
        raise StyleApplyError('STYLE_PLAN_INVALID', [str(exc)[:200]]) from exc
    if plan.get('schema') != spc.SCHEMA or plan.get('status') != 'CANDIDATE_COMPILED':
        raise StyleApplyError('STYLE_PLAN_INVALID', ['schema=' + str(plan.get('schema')), 'status=' + str(plan.get('status'))],
                              ['用 style_pack_compile 编译出的 style-plan/1'])
    return plan, ref['sha256']


def _facets_unchanged(digests, canvas, root):
    changed = spc.stale_facets(digests, canvas, root)
    if changed:
        raise StyleApplyError('STYLE_FACET_CHANGED', changed, ['刻面在编译后改过：重新编译风格计划再应用'])


def check_plan(plan, doc, norm, root=spc.ROOT):
    if any(Fraction(str(c.get('speed', 1))) != 1 for c in doc['plan']['clips']):
        raise StyleApplyError('STYLE_PLAN_SPEED_UNSUPPORTED', [c['id'] for c in doc['plan']['clips']
                                                                 if Fraction(str(c.get('speed', 1))) != 1],
                              ['变速片段的信号映射尚未支持'])
    canvas = plan.get('canvas', {})
    if [canvas.get('width'), canvas.get('height')] != [norm['width'], norm['height']]:
        raise StyleApplyError('STYLE_PLAN_CANVAS_MISMATCH', [f'plan {canvas}', f'work {norm["width"]}x{norm["height"]}'],
                              ['按作品的输出尺寸重新编译风格计划'])
    if plan['edit_map_sha256'] != spc._sha(spc.edit_map_from_document(doc)):
        raise StyleApplyError('STYLE_PLAN_STALE', ['edit map'], ['作品的剪辑在编译后变了：用当前作品重新编译风格计划'])
    _facets_unchanged(plan['facet_digests'], canvas, root)


def _job_digest(job, fps, digests):
    used = {ref: digests[ref] for ref in (job['component_id'], job['design_system'])}
    return spc._sha({'job': {k: job[k] for k in ('component_id', 'props', 'design_system', 'width', 'height', 'slot', 'duration_s')},
                     'fps': str(fps), 'facets': used})


def render_layer(job, fps, digests, tools, cache):
    """A transparent layer for one job: {'source': {path, sha256}, 'frames', 'job_sha256'}; reused when cached."""
    from overlay_ops import video_info
    import editing_runtime as runtime
    digest = _job_digest(job, fps, digests)
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    out, meta = cache / (digest[:32] + '.mov'), cache / (digest[:32] + '.json')
    if out.is_file() and meta.is_file():
        known = json.loads(meta.read_text(encoding='utf-8'))
        if runtime.sha256(out) == known['sha256']:
            return {'source': {'path': str(out), 'sha256': known['sha256']}, 'frames': known['frames'], 'job_sha256': digest}
    try:
        RENDERER(job, fps, out, tools, cache / 'build' / digest[:32])
    except Exception as exc:  # every renderer failure becomes a named rejection, never a half-applied plan
        code = getattr(exc, 'code', None)
        raise StyleApplyError(code if isinstance(code, str) and code else 'STYLE_LAYER_RENDER_FAILED',
                              [job.get('event_id', job.get('instance_id', '')), str(exc)[:300]],
                              ['安装渲染器：(cd tools/html-render && npm ci --ignore-scripts)'
                               if 'UNAVAILABLE' in str(exc) else '按报错修正组件或计划']) from exc
    ref = {'path': str(out), 'sha256': runtime.sha256(out)}
    try:
        frames = video_info(ref, tools, allow_alpha=True)['frames']
    except runtime.ContractError as exc:
        raise StyleApplyError('STYLE_LAYER_UNUSABLE', [str(exc)[:300]]) from exc
    meta.write_text(json.dumps({'sha256': ref['sha256'], 'frames': frames, 'job': digest}, sort_keys=True), encoding='utf-8')
    return {'source': ref, 'frames': frames, 'job_sha256': digest}


def _place(norm, start_ms, frames):
    fps = Fraction(str(norm['fps']))
    start = int(Fraction(start_ms, 1000) * fps + Fraction(1, 2))
    clip = next((c for c in norm['clips'] if c['output_start_frame'] <= start < c['output_end_frame']), None)
    if clip is None:
        raise StyleApplyError('STYLE_EVENT_OUTSIDE_WORK', [f'start {start_ms} ms'], ['用当前作品重新编译风格计划'])
    return {'anchor_clip_id': clip['id'], 'offset_frames': start - clip['output_start_frame'],
            'duration_frames': min(frames, norm['total_frames'] - start)}


def _layer(source, placement, rect, z):
    return {'source': source, 'source_start_frame': 0, **placement, 'rect': rect, 'opacity': 1, 'z': z,
            'allow_upscale': False, 'input_color': 'bt709-sdr-limited'}


def apply_plan(plan, plan_sha, doc, norm, tools, cache, root=spc.ROOT):
    """New style layers and notes.style_plan for the plan. Returns {'layers', 'note', 'removed'}."""
    check_plan(plan, doc, norm, root)
    fps = Fraction(str(norm['fps']))
    others = {lid: layer for lid, layer in doc.get('visual_layers', {}).items() if not lid.startswith(PREFIX)}
    z = max([layer['z'] for layer in others.values()] + [0])
    layers, instances = {}, {}
    for n, job in enumerate(spc.render_jobs(plan), 1):
        rendered = render_layer(job, fps, plan['facet_digests'], tools, cache)
        lid = PREFIX + job['instance_id']
        layers[lid] = _layer(rendered['source'], _place(norm, job['start_ms'], rendered['frames']),
                             [0, 0, norm['width'], norm['height']], z + n)
        instances[job['instance_id']] = {'event_id': job['event_id'], 'layer_id': lid, 'component': job['component_id'],
                                         'props': job['props'], 'slot': job['slot'], 'duration_s': job['duration_s'],
                                         'job_sha256': rendered['job_sha256']}
    if not layers:
        raise StyleApplyError('STYLE_PLAN_EMPTY', ['no SCHEDULED events'], ['计划里没有可显示的组件事件'])
    design = next(ref for ref in plan['facet_digests'] if ref.startswith('ds/'))
    note = {'plan_sha256': plan_sha, 'pack': plan['pack'], 'design_system': design,
            'facet_digests': {k: v for k, v in plan['facet_digests'].items() if k.startswith(('ds/', 'cmp/'))},
            'canvas': plan['canvas'], 'fps': str(fps), 'instances': instances}
    removed = sorted(lid for lid in doc.get('visual_layers', {}) if lid.startswith(PREFIX))
    return {'layers': layers, 'note': note, 'removed': removed}


def change_instance(instance_id, props, doc, norm, tools, cache, root=spc.ROOT):
    """One re-rendered layer for an instance with changed props. Returns {'layers', 'note', 'removed': []}."""
    note = doc['notes'].get('style_plan')
    if not isinstance(note, dict) or instance_id not in note.get('instances', {}):
        raise StyleApplyError('COMPONENT_INSTANCE_UNKNOWN', ['instance_id=' + str(instance_id)],
                              ['用 work_read 查看 notes.style_plan 中的实例'])
    if not isinstance(props, dict) or not props:
        raise StyleApplyError('INTENT_INVALID', ['params.props 必须是非空对象'])
    instance = note['instances'][instance_id]
    merged = {**instance['props'], **props}
    if merged == instance['props']:
        raise StyleApplyError('NO_CHANGE', ['props'], ['属性与当前实例相同，无需写入'])
    facet, _ = cr.load_component(instance['component'], root)
    _, problems = cr.check_props(facet['body']['props'], merged)
    if problems:
        raise StyleApplyError('PROPS_INVALID', problems, ['按组件属性表修正'])
    _facets_unchanged(note['facet_digests'], note['canvas'], root)
    layer_id = instance['layer_id']
    current = doc['visual_layers'].get(layer_id)
    if current is None:
        raise StyleApplyError('COMPONENT_LAYER_MISSING', [layer_id], ['图层已被移除；重新应用风格计划'])
    job = {'instance_id': instance_id, 'component_id': instance['component'], 'props': merged,
           'design_system': note['design_system'], 'width': note['canvas']['width'], 'height': note['canvas']['height'],
           'slot': instance['slot'], 'duration_s': instance['duration_s']}
    rendered = render_layer(job, Fraction(note['fps']), note['facet_digests'], tools, cache)
    if rendered['frames'] < current['duration_frames']:
        raise StyleApplyError('STYLE_LAYER_TOO_SHORT', [f'{rendered["frames"]} < {current["duration_frames"]}'])
    layer = {**current, 'source': rendered['source']}
    new_note = json.loads(json.dumps(note))
    new_note['instances'][instance_id].update(props=merged, job_sha256=rendered['job_sha256'])
    return {'layers': {layer_id: layer}, 'note': new_note, 'removed': []}
