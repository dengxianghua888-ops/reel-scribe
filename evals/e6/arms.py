#!/usr/bin/env python3
"""E6 arms for one material: B1-P and each packaging pack on the same cut (architecture v2 R1.10).

One material is a Work store at a version (the cut every arm shares) plus its material profile.
For each arm this builds a candidate document, renders it with work-render's preview_candidate
(the Work itself is never changed), applies the same delivery step to every arm, and records:

  B1-P    the cut with baseline packaging (evals/e6/b1p.json): style layers removed, captions in
          cap-baseline-plain; look and sound as in the cut while stage-1 packs do not touch them
  <pack>  the pack's style plan compiled for the cut and applied (runtime/style_apply.py), with the
          same baseline captions, which give way during full-screen components

Outputs in --out:
  <arm>/delivered.mp4   two-pass loudnorm to the definition's target, picture copied
  arms.json             per arm: document digest, plan digest, render and delivery digests, loudness, release checks
  blind/<letter>.mp4    copies of the delivered files under letters only
  blind.json            letter -> blind/<letter>.mp4 for every letter, B1-A's included, for reviewers
  unblind.json          letter -> arm; keep it away from reviewers until judgments are in

B1-A is a host run; evals/e6/b1a.py writes its task and harness manifest. Its letter is drawn with the
others and named only in arms.json (b1a_letter) and unblind.json: the organiser copies the host's delivered
file to blind/<b1a_letter>.mp4 before handing blind/ to reviewers.

  python3 evals/e6/arms.py --store work.sqlite3 --version <v> --profile profile.json \
      --material m01 --out runs/E6/m01 [--packs a@0.1.0,b@0.1.0] [--seed 7] [--allow-font-substitute]
"""

import argparse
import copy
import json
import random
import re
import secrets
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import editing_runtime as runtime  # noqa: E402
import review_gates  # noqa: E402
import style_apply  # noqa: E402
import style_pack_compile as spc  # noqa: E402
import style_route  # noqa: E402
import tool_groups  # noqa: E402
import write_channel  # noqa: E402

DEFINITION = Path(__file__).resolve().parent / 'b1p.json'
REGULAR = ('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 'Noto Sans CJK SC')
# Where else the same Noto Sans CJK faces are installed (macOS user and system fonts, Homebrew casks, other
# Linux layouts). Only Noto file names: the family names in the definition must match the font itself.
FONT_DIRS = (
    '~/Library/Fonts',
    '/Library/Fonts',
    '/opt/homebrew/share/fonts',
    '/usr/local/share/fonts',
    '/usr/share/fonts',
    '~/.local/share/fonts',
    '~/.fonts',
)
MEDIUM_NAMES = ('NotoSansCJK-Medium.ttc', 'NotoSansCJKsc-Medium.otf')
REGULAR_NAMES = ('NotoSansCJK-Regular.ttc', 'NotoSansCJKsc-Regular.otf')


class ArmError(Exception):
    pass


def arm_folder(arm):
    return re.sub(r'[^A-Za-z0-9_.-]', '-', arm)


def load_definition(path=DEFINITION):
    return json.loads(Path(path).read_text(encoding='utf-8'))


# What is left of a cue beside a full-screen component is kept only if at least this long (b1p.json pack_arm_captions).
GIVE_WAY = load_definition()['pack_arm_captions']


def find_font(names, dirs=FONT_DIRS):
    for folder in dirs:
        root = Path(folder).expanduser()
        if root.is_dir():
            for name in names:
                found = sorted(root.rglob(name))
                if found:
                    return str(found[0])
    return None


def baseline_font(definition, allow_substitute=False, dirs=FONT_DIRS):
    """(font ref, family, deviation or None). The Medium face is required unless a substitute is allowed."""
    caption = definition['captions']
    medium = next((c for c in caption['font_files'] if Path(c).is_file()), None) or find_font(MEDIUM_NAMES, dirs)
    if medium:
        return {'path': medium, 'sha256': runtime.sha256(medium)}, caption['font_family'], None
    if not allow_substitute:
        raise ArmError(
            'BASELINE_FONT_MISSING: '
            + caption['font_note']
            + '；macOS 可装 Noto Sans CJK SC（brew install --cask font-noto-sans-cjk-sc）'
        )
    path = REGULAR[0] if Path(REGULAR[0]).is_file() else find_font(REGULAR_NAMES, dirs)
    if not path:
        raise ArmError('BASELINE_FONT_MISSING: neither the Medium nor the Regular Noto Sans CJK face was found')
    family = REGULAR[1]
    return (
        {'path': path, 'sha256': runtime.sha256(path)},
        family,
        f'字体替代：{family} Regular 代替 {caption["font_family"]}（--allow-font-substitute）；结果不可作 E6 正式数据',
    )


def baseline_caption_style(definition, width, height, font_ref, family):
    caption = definition['captions']
    aspect = '9:16' if height > width else '16:9'
    scale = Fraction(min(width, height), 1080)
    margin = caption['margin_v'][aspect]
    margin_v = (
        round(height * margin['ratio_of_height'])
        if 'ratio_of_height' in margin
        else round(Fraction(margin['px_at_1920'], 1920) * height)
    )
    return {
        'font': font_ref,
        'font_family': family,
        'font_size': max(8, round(caption['size_px_at_1080'][aspect] * scale)),
        'margin_v': margin_v,
        'color_rgb': caption['color_rgb'],
        'outline_px': max(1, round(caption['outline_px_at_1080'] * scale)),
    }


def _plain_captions(doc, style):
    doc['caption_style'] = style
    for cue in doc['captions'].values():
        cue.pop('style_override', None)


def b1p_document(cut, style):
    doc = copy.deepcopy(cut)
    doc['visual_layers'] = {
        k: v for k, v in doc.get('visual_layers', {}).items() if not k.startswith(style_apply.PREFIX)
    }
    if not doc['visual_layers']:
        doc.pop('visual_layers')
    doc['notes'].pop('style_plan', None)
    _plain_captions(doc, style)
    return doc


def _cue_times(doc, norm):
    starts = {c['id']: c['output_start'] for c in norm['clips']}
    return {
        cid: (starts[c['clip_id']] + float(c['start']), starts[c['clip_id']] + float(c['end']))
        for cid, c in doc['captions'].items()
    }


def give_way(doc, norm, ranges_ms, rule=GIVE_WAY):
    """Captions give way to full-screen components (b1p.json pack_arm_captions): each cue loses the part inside any
    window; what is left outside stays, split into pieces when a window falls inside the cue. Pieces too short to be
    read are dropped rather than flashed. Returns {'removed': ids, 'clipped': {id: piece ids}}; doc is changed."""
    windows = sorted((lo / 1000, hi / 1000) for lo, hi in ranges_ms)
    starts = {c['id']: c['output_start'] for c in norm['clips']}
    removed, clipped = [], {}
    for cid, (a, b) in sorted(_cue_times(doc, norm).items()):
        overlapping = [(lo, hi) for lo, hi in windows if lo < b and hi > a]
        if not overlapping:
            continue
        pieces, left = [], a
        for lo, hi in overlapping:
            pieces.append((left, lo))
            left = max(left, hi)
        pieces.append((left, b))
        cue = doc['captions'].pop(cid)
        needs = max(rule['min_piece_s'], review_gates.count_chars(cue['text']) / rule['max_chars_per_s'])
        pieces = [(x, y) for x, y in pieces if y - x >= needs]
        if not pieces:
            removed.append(cid)
            continue
        offset = starts[cue['clip_id']]
        ids = [cid] + [f'{cid}~{n}' for n in range(2, len(pieces) + 1)]
        for pid, (x, y) in zip(ids, pieces):
            doc['captions'][pid] = {**cue, 'start': round(x - offset, 6), 'end': round(y - offset, 6)}
        clipped[cid] = ids
    return {'removed': removed, 'clipped': clipped}


def pack_document(cut, norm, profile, pack, style, tools, cache, root=ROOT, rule=GIVE_WAY):
    """(document, plan, captions that gave way) for one pack on the cut."""
    base = b1p_document(cut, style)
    plan = spc.compile_pack(pack, profile, spc.edit_map_from_document(base), norm['width'], norm['height'], root=root)
    if not spc.render_jobs(plan):  # nothing scheduled: the arm is the cut with baseline captions, recorded as such
        return base, plan, {'removed': [], 'clipped': {}}
    plan_sha = spc._sha(plan)
    applied = style_apply.apply_plan(plan, plan_sha, base, norm, tools, cache, root)
    doc = copy.deepcopy(base)
    doc.setdefault('visual_layers', {}).update(applied['layers'])
    doc['notes']['style_plan'] = applied['note']
    return doc, plan, give_way(doc, norm, plan['captions']['suppressed_ranges_ms'], rule)


def _caption_rows(doc):
    """(B0 rows, typography rows) of a document's captions, as presented."""
    summary, plan = tool_groups.summarize(doc, SimpleNamespace(show=str)), doc['plan']
    shown = tool_groups.presented(doc, summary['captions'])
    size = (plan['width'], plan['height'])
    return review_gates.b0_captions(shown, doc['caption_style'], size, plan['fps']), review_gates.typography(shown)


def _gates(gates):
    return {
        name: {
            'status': review_gates.gate(name, rows, 'release')['status'],
            'failed': {r['name']: r.get('detail') for r in rows if r['status'] == 'fail'},
            'not_run': [r['name'] for r in rows if r['status'] == 'not-run'],
        }
        for name, rows in gates.items()
    }


def caption_checks(doc):
    """The caption part of release_checks: it needs no render, so prepare.py runs it on every material's cut."""
    b0, typography = _caption_rows(doc)
    return _gates({'B0': b0, 'typography': typography})


def release_checks(doc, video, tools):
    """What the prereg's technical gate reads (E6.md section 5, rule 1): review_check's B0 and typography gates for a
    release, on the delivered file. Its compliance gate needs a handoff, which these versions do not have."""
    summary, plan = tool_groups.summarize(doc, SimpleNamespace(show=str)), doc['plan']
    expected = {'duration': summary['duration_s'], **{k: plan[k] for k in ('width', 'height', 'fps')}}
    b0, typography = _caption_rows(doc)
    return _gates({'B0': review_gates.b0_media(tools, video, expected, 'release') + b0, 'typography': typography})


def render(store, version, head_doc, doc, folder, tools):
    """work-render of the arm; the Work is not changed. An arm that differs from the head is rendered as a preview
    candidate; one that equals it (B1-P on a Work prepare.py built, or a pack with nothing scheduled) is rendered as the
    head itself, since work-render refuses a candidate with no change. candidate.json records the document either way."""
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    bundle = {
        'schema': 'work-candidate/1',
        'base_version': version,
        'base_document_sha256': runtime.fingerprint(head_doc),
        'document': doc,
        'scope': write_channel._all_ids(head_doc, doc),
    }
    path = folder / 'candidate.json'
    runtime.write_json(path, bundle)
    request = {'operation': 'work-render', 'store': str(Path(store).resolve()), 'expected_version': version}
    if runtime.fingerprint(doc) != runtime.fingerprint(head_doc):
        request['preview_candidate'] = {'path': str(path), 'sha256': runtime.sha256(path)}
    receipt = runtime.run(request, folder / 'render', tools)
    if receipt['status'] != 'SUCCEEDED':
        raise ArmError('RENDER_FAILED: ' + str(receipt.get('error'))[:400])
    return Path(receipt['result']['video']['path'])


def deliver(video, output, definition, tools):
    """Two-pass loudnorm to the definition's target with the picture copied; same step for every arm."""
    target = definition['delivery']
    spec = f'I={target["integrated_lufs"]}:TP={target["true_peak_dbtp"]}:LRA={target["lra"]}'
    media = tools.probe(str(video))
    before = review_gates.measure_loudness(tools, video)
    if not any(s['codec_type'] == 'audio' for s in media['streams']):
        tools.ff(['-i', str(video), '-c', 'copy', str(output)])
        return {'before': None, 'after': None, 'note': 'no audio stream'}
    ffmpeg = tools.binary('ffmpeg')
    first = subprocess.run(
        [
            ffmpeg,
            '-nostdin',
            '-hide_banner',
            '-i',
            str(video),
            '-vn',
            '-af',
            f'loudnorm={spec}:print_format=json',
            '-f',
            'null',
            '-',
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    measured = json.loads(re.findall(r'\{[^{}]*\}', first.stderr)[-1])
    second = (
        f'loudnorm={spec}:measured_I={measured["input_i"]}:measured_TP={measured["input_tp"]}:'
        f'measured_LRA={measured["input_lra"]}:measured_thresh={measured["input_thresh"]}:'
        f'offset={measured["target_offset"]}:linear=true'
    )
    tools.ff(
        [
            '-i',
            str(video),
            '-map',
            '0:v:0',
            '-map',
            '0:a:0',
            '-c:v',
            'copy',
            '-af',
            second,
            '-c:a',
            'aac',
            '-b:a',
            '192k',
            '-ar',
            '48000',
            str(output),
        ]
    )
    after = review_gates.measure_loudness(tools, output)
    return {
        'before': {'integrated_lufs': before[0], 'true_peak_dbtp': before[1]},
        'after': {'integrated_lufs': after[0], 'true_peak_dbtp': after[1]},
        'filter': second,
    }


def build(
    store,
    version,
    profile,
    material,
    out,
    tools,
    packs=None,
    seed=None,
    allow_font_substitute=False,
    definition=None,
    root=ROOT,
):
    definition = definition or load_definition()
    out = Path(out).resolve()  # the runtime takes absolute paths only; arms.sh passes a relative --out
    store = Path(store).resolve()
    out.mkdir(parents=True, exist_ok=True)
    head = write_channel._read(store)
    if head['version'] != version:
        raise ArmError(f'WORK_VERSION: head is {head["version"]}, asked {version}')
    cut = head['document']
    norm = runtime.normalize_plan(cut['plan'], tools)
    font_ref, family, deviation = baseline_font(definition, allow_font_substitute)
    style = baseline_caption_style(definition, norm['width'], norm['height'], font_ref, family)
    cache = out / 'style-layers'
    arms = {}
    docs = {'B1-P': (b1p_document(cut, style), None, {'removed': [], 'clipped': {}})}
    for pack in packs or style_route.registry(root):
        docs[pack] = pack_document(cut, norm, profile, pack, style, tools, cache, root, definition['pack_arm_captions'])
    for arm, (doc, plan, gave_way) in docs.items():
        folder = out / arm_folder(arm)
        video = render(store, version, cut, doc, folder, tools)
        delivered = folder / 'delivered.mp4'
        loudness = deliver(video, delivered, definition, tools)
        arms[arm] = {
            'document_sha256': runtime.fingerprint(doc),
            'plan_sha256': spc._sha(plan) if plan else None,
            'events': None
            if plan is None
            else {s: sum(1 for e in plan['events'] if e['status'] == s) for s in ('SCHEDULED', 'FALLBACK', 'DROPPED')},
            'suppressed_captions': gave_way['removed'],
            'clipped_captions': gave_way['clipped'],
            'render': {'path': str(video), 'sha256': runtime.sha256(video)},
            'delivered': {'path': str(delivered), 'sha256': runtime.sha256(delivered)},
            'loudness': loudness,
            'same_cut': all(doc[k] == cut[k] for k in ('plan', 'audio_tracks')),
            'release_checks': release_checks(doc, delivered, tools),
        }
        if plan is not None:
            runtime.write_json(folder / 'style-plan.json', plan)
    unblind = assign_letters(arms, seed)
    manifest = {
        'schema': 'e6-arms/1',
        'material': material,
        'work': {'store': str(store), 'version': version},
        'profile_sha256': spc._sha(profile),
        'definition': {'id': definition['id'], 'version': definition['version'], 'sha256': spc._sha(definition)},
        'caption_style': {k: v for k, v in style.items() if k != 'font'} | {'font_sha256': font_ref['sha256']},
        'deviations': [d for d in [deviation] if d],
        'arms': arms,
        'b1a_letter': next(k for k, v in unblind.items() if v == 'B1-A'),
    }
    runtime.write_json(out / 'arms.json', manifest)
    blind = out / 'blind'
    blind.mkdir(exist_ok=True)
    for letter, arm in unblind.items():  # reviewers get letters only: no arm name in any path they see
        if arm in arms:
            shutil.copyfile(arms[arm]['delivered']['path'], blind / f'{letter}.mp4')
    # every letter gets the same kind of entry; which one is still waiting for the host run is in arms.json only
    runtime.write_json(out / 'blind.json', {k: str(blind / f'{k}.mp4') for k in unblind})
    runtime.write_json(out / 'unblind.json', unblind)
    return manifest


def assign_letters(arm_names, seed=None):
    """letter -> arm. B1-A is shuffled with the rest, so neither its letter's position nor its entry gives it away."""
    order = sorted(arm_names) + ['B1-A']
    random.Random(seed if seed is not None else secrets.randbits(64)).shuffle(order)
    return {chr(ord('A') + i): arm for i, arm in enumerate(order)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--store', required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--material', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--packs')
    parser.add_argument('--seed', type=int)
    parser.add_argument('--allow-font-substitute', action='store_true')
    args = parser.parse_args(argv)
    profile = json.loads(Path(args.profile).read_text(encoding='utf-8'))
    try:
        manifest = build(
            args.store,
            args.version,
            profile,
            args.material,
            args.out,
            runtime.Tools(),
            args.packs.split(',') if args.packs else None,
            args.seed,
            args.allow_font_substitute,
        )
    except (ArmError, spc.PackError, style_apply.StyleApplyError, runtime.ContractError) as exc:
        print(json.dumps({'status': 'FAILED', 'error': str(getattr(exc, 'code', '') or exc)}, ensure_ascii=False))
        return 1
    print(
        json.dumps(
            {'status': 'OK', 'arms': sorted(manifest['arms']), 'deviations': manifest['deviations']}, ensure_ascii=False
        )
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
