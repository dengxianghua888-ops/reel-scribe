"""Strict Blender 4.3.2 cut snapshot bridge; never saves the open host or adopts edits.
Blender: -b --disable-autoexec PROJECT --python-exit-code 1 --python THIS -- PACKAGE NEW_OTIO EXPECTED_HOST_SHA256
         [EXTENSION_SCOPE EXTENSION_SHA256] [--color INTERPRETATION NEW_GRADES_JSON]
The resulting saved OTIO feeds existing film otio_readback.capture_saved_snapshot. Color Balance
modifiers block the cut unless the caller asks for them to be read into a separate grades file.
"""

import importlib.util
import json
import hashlib
import os
import tempfile
import subprocess
from pathlib import Path
import sys
from fractions import Fraction

_spec = importlib.util.spec_from_file_location('cut_import', Path(__file__).with_name('blender_cut_import.py'))
imp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(imp)
require = imp.require
_cb_spec = importlib.util.spec_from_file_location('color_balance', Path(__file__).with_name('blender_color_balance.py'))
cb = importlib.util.module_from_spec(_cb_spec)
_cb_spec.loader.exec_module(cb)

# Restrict processing rather than silently discarding unsupported native properties.
COMMON = {
    'mute': False,
    'blend_type': 'ALPHA_OVER',
    'blend_alpha': 1.0,
    'effect_fader': 0.0,
    'use_default_fade': False,
    'use_linear_modifiers': False,
}
VIDEO = {
    'alpha_mode': 'STRAIGHT',
    'views_format': 'INDIVIDUAL',
    'stream_index': 0,
    'use_multiview': False,
    'use_deinterlace': False,
    'use_flip_x': False,
    'use_flip_y': False,
    'use_float': False,
    'use_reverse_frames': False,
    'color_multiply': 1.0,
    'multiply_alpha': False,
    'color_saturation': 1.0,
    'strobe': 0.0,
    'use_proxy': False,
    'animation_offset_start': 0,
    'animation_offset_end': 0,
}
AUDIO = {'sound_offset': 0.0, 'volume': 1.0, 'pan': 0.0, 'animation_offset_start': 0, 'animation_offset_end': 0}


def integer(value):
    require(type(value) in (int, float) and Fraction(str(value)).denominator == 1, 'HOST_SUBFRAME_UNSUPPORTED')
    return int(value)


def observe(bpy, color_balance=False):
    """Native cut observation. With color_balance, movie-strip modifiers are left to
    blender_color_balance.read_grades, which accepts only one plain Color Balance modifier."""
    require(tuple(bpy.app.version) == imp.SUPPORTED_VERSION, 'HOST_VERSION_UNSUPPORTED')
    scene = bpy.context.scene
    require(scene.get('reel_adapter') == 'experimental-blender-cut/1', 'HOST_ADAPTER_BINDING')
    require(not bpy.data.libraries and not scene.animation_data and not scene.use_nodes, 'HOST_ANIMATION_OR_COMPOSITOR')
    require(scene.render.frame_map_old == 100 and scene.render.frame_map_new == 100, 'HOST_TIME_REMAP_UNSUPPORTED')
    require(scene.frame_step == 1 and scene.use_audio, 'HOST_AUDIO_OR_FRAME_STEP')
    require(
        scene.audio_volume == 1
        and scene.render.use_sequencer
        and scene.render.pixel_aspect_x == 1
        and scene.render.pixel_aspect_y == 1,
        'HOST_OUTPUT_PROCESSING',
    )
    require(scene.render.fps_base == 1 and scene.render.resolution_percentage == 100, 'HOST_PROFILE_CHANGED')
    require(
        scene.view_settings.view_transform == 'Standard'
        and scene.view_settings.look == 'None'
        and scene.view_settings.exposure == 0
        and scene.view_settings.gamma == 1
        and not scene.view_settings.use_curve_mapping
        and scene.sequencer_colorspace_settings.name == 'sRGB',
        'HOST_COLOR_PROCESSING',
    )
    seq = scene.sequence_editor
    require(seq is not None and not seq.meta_stack, 'HOST_SEQUENCE_REQUIRED')
    require(all(not c.mute for c in seq.channels), 'HOST_MUTED_CHANNEL')
    rows = []
    for strip in seq.sequences_all:
        require(strip.type in ('MOVIE', 'SOUND'), 'HOST_STRIP_TYPE_UNSUPPORTED')
        if strip.modifiers:
            # A modifier changes the picture; the OTIO cut cannot carry it. Only an explicit grades
            # output may take Color Balance on picture strips, so nothing is dropped silently.
            require(
                color_balance and strip.type == 'MOVIE',
                'HOST_MODIFIER_UNSUPPORTED: %s' % strip.name
                + ('' if color_balance or strip.type != 'MOVIE' else ' (Color Balance needs a grades output)'),
            )
        for key, expected in {**COMMON, **(VIDEO if strip.type == 'MOVIE' else AUDIO)}.items():
            require(hasattr(strip, key) and getattr(strip, key) == expected, 'HOST_PROCESSING_UNSUPPORTED: ' + key)
        if strip.type == 'MOVIE':
            require(strip.colorspace_settings.name == 'sRGB', 'HOST_SOURCE_COLOR_CHANGED')
            require(not strip.retiming_keys, 'HOST_RETIMING_UNSUPPORTED')
            require(
                all(
                    getattr(strip.transform, k) == v
                    for k, v in {'offset_x': 0, 'offset_y': 0, 'scale_x': 1, 'scale_y': 1, 'rotation': 0}.items()
                ),
                'HOST_TRANSFORM_UNSUPPORTED',
            )
            require(
                all(getattr(strip.crop, k) == 0 for k in ('min_x', 'max_x', 'min_y', 'max_y')), 'HOST_CROP_UNSUPPORTED'
            )
            path = bpy.path.abspath(strip.filepath)
        else:
            require(
                strip.sound
                and not strip.sound.packed_file
                and not strip.sound.use_mono
                and not getattr(strip.sound, 'animation_data', None),
                'HOST_PACKED_SOUND_UNSUPPORTED',
            )
            path = bpy.path.abspath(strip.sound.filepath)
        rows.append(
            {
                'id': strip.get('reel_instance_id'),
                'name': strip.name,
                'kind': 'Video' if strip.type == 'MOVIE' else 'Audio',
                'path': str(Path(path).resolve()),
                'channel': strip.channel,
                'target': integer(strip.frame_final_start),
                'offset': integer(strip.frame_final_start - strip.frame_start),
                'length': integer(strip.frame_final_end - strip.frame_final_start),
            }
        )
    return {
        'package_sha256': scene.get('reel_package_sha256'),
        'profile': {'fps': scene.render.fps, 'width': scene.render.resolution_x, 'height': scene.render.resolution_y},
        'frame_start': scene.frame_start,
        'frame_end': scene.frame_end,
        'clips': rows,
    }


def read_extension(reference):
    """Read an explicitly bound scope; consistency does not authenticate approval."""
    require(isinstance(reference, dict) and set(reference) == {'path', 'sha256'}, 'HOST_EXTENSION_REFERENCE_REQUIRED')
    path = Path(reference['path'])
    require(path.is_file() and not path.is_symlink(), 'HOST_EXTENSION_FILE_REQUIRED')
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == reference['sha256'], 'HOST_EXTENSION_IDENTITY_CHANGED')
    return json.loads(raw, object_pairs_hook=imp.unique)


def extension_declarations(scope, package_sha, expected):
    if scope is None:
        return {}
    import re

    require(
        isinstance(scope, dict) and set(scope) == {'schema', 'package_sha256', 'host_sha256', 'instances'},
        'HOST_EXTENSION_FIELDS_REQUIRED',
    )
    require(scope['schema'] == 'blender-bound-extension/1', 'HOST_EXTENSION_SCHEMA')
    for key in ('package_sha256', 'host_sha256'):
        require(
            isinstance(scope[key], str) and re.fullmatch('[0-9a-f]{64}', scope[key]) is not None,
            'HOST_EXTENSION_DIGEST_REQUIRED',
        )
    require(scope['package_sha256'] == package_sha, 'HOST_EXTENSION_PACKAGE_MISMATCH')
    rows = scope['instances']
    require(isinstance(rows, dict) and bool(rows), 'HOST_EXTENSION_INSTANCES_REQUIRED')
    for iid, row in rows.items():
        require(
            isinstance(iid, str)
            and iid in expected
            and isinstance(row, dict)
            and set(row)
            == {
                'source_sha256',
                'before_start_frame',
                'before_end_frame',
                'start_frame',
                'end_frame',
                'target_start_frame',
            },
            'HOST_EXTENSION_INSTANCE_INVALID',
        )
        require(
            isinstance(row['source_sha256'], str) and re.fullmatch('[0-9a-f]{64}', row['source_sha256']) is not None,
            'HOST_EXTENSION_DIGEST_REQUIRED',
        )
        require(
            all(type(row[k]) is int for k in ['before_start_frame', 'before_end_frame', 'target_start_frame'])
            and 0 <= row['before_start_frame'] < row['before_end_frame']
            and row['target_start_frame'] >= 0,
            'HOST_EXTENSION_RANGE_INVALID',
        )
        require(
            row['before_start_frame'] == expected[iid]['offset']
            and row['before_end_frame'] == expected[iid]['offset'] + expected[iid]['length'],
            'HOST_EXTENSION_ORIGINAL_WINDOW_MISMATCH',
        )
        require(
            type(row['start_frame']) is int
            and type(row['end_frame']) is int
            and 0 <= row['start_frame'] < row['end_frame'],
            'HOST_EXTENSION_RANGE_INVALID',
        )
    return rows


def project(root, observed, media_probe=imp.probe, *, extension_scope=None):
    """Validate all native observations before constructing a saved OTIO branch."""
    root = Path(root).resolve()
    _, seal = imp.package(root)
    seal_sha = imp.digest(root / 'checksums.json')
    base = imp.validate(root, media_probe)
    require(base['package_sha256'] == seal_sha, 'PACKAGE_CHANGED_DURING_READBACK')
    require(observed['package_sha256'] == base['package_sha256'], 'HOST_PACKAGE_MISMATCH')
    profile = {'fps': base['fps'], 'width': base['profile']['width'], 'height': base['profile']['height']}
    require(observed['profile'] == profile and observed['frame_start'] == 1, 'HOST_PROFILE_CHANGED')
    expected = {r['name']: r for r in base['clips']}
    actual = {}
    declarations = extension_declarations(extension_scope, seal_sha, expected)
    extended = set()
    raw = (root / 'timeline.otio').read_bytes()
    require(
        hashlib.sha256(raw).hexdigest() == seal['files']['timeline.otio']['sha256'], 'PACKAGE_CHANGED_DURING_READBACK'
    )
    timeline = json.loads(raw, object_pairs_hook=imp.unique)
    clips = {
        c['name']: c for t in timeline['tracks']['children'] for c in t['children'] if c['OTIO_SCHEMA'] == 'Clip.1'
    }
    resources = imp.read(root / 'media-manifest.json')['resources']
    probes = {}

    for row in observed['clips']:
        require(
            row['id'] in expected and row['id'] not in actual and row['name'] == row['id'], 'HOST_INSTANCE_SET_CHANGED'
        )
        old = expected[row['id']]
        require(all(row[k] == old[k] for k in ('kind', 'path', 'channel')), 'HOST_RESOURCE_OR_TRACK_CHANGED')
        require(
            all(type(row[k]) is int for k in ('target', 'offset', 'length'))
            and row['target'] >= 1
            and row['offset'] >= 0
            and row['length'] > 0,
            'HOST_INVALID_WINDOW',
        )
        resource_id = clips[row['id']]['media_reference']['metadata']['recap']['resource_id']
        if resources[resource_id].get('kind') == 'narration':
            require(
                row['offset'] == old['offset'] and row['length'] == old['length'], 'HOST_NARRATION_EDIT_UNSUPPORTED'
            )
        inside = old['offset'] <= row['offset'] and row['offset'] + row['length'] <= old['offset'] + old['length']
        if not inside:
            require(row['id'] in declarations, 'HOST_WINDOW_EXTENSION_UNSUPPORTED')
            declared = declarations[row['id']]
            extended.add(row['id'])
            require(
                row['offset'] == declared['start_frame']
                and row['offset'] + row['length'] == declared['end_frame']
                and row['target'] - 1 == declared['target_start_frame'],
                'HOST_EXTENSION_RANGE_MISMATCH',
            )
            # Preserve the entire prior source window; do not combine trim/reorder with extension.
            require(
                row['offset'] <= old['offset'] and row['offset'] + row['length'] >= old['offset'] + old['length'],
                'HOST_EXTENSION_MUST_CONTAIN_ORIGINAL',
            )
            ref = clips[row['id']]['media_reference']['metadata']['recap']
            resource = resources[ref['resource_id']]
            require(declared['source_sha256'] == resource['sha256'] == ref['sha256'], 'HOST_EXTENSION_SOURCE_MISMATCH')
            facts = resource['facts']
            finish = Fraction(declared['end_frame'], base['fps'])
            require(declared['end_frame'] <= facts['frame_count'], 'HOST_EXTENSION_SOURCE_OVERRUN')
            if row['path'] not in probes:
                probes[row['path']] = media_probe(row['path'])
            kind = 'video' if row['kind'] == 'Video' else 'audio'
            streams = [v for v in probes[row['path']] if v['codec_type'] == kind]
            require(
                len(streams) == 1 and 'duration_ts' in streams[0] and 'time_base' in streams[0],
                'HOST_EXTENSION_SOURCE_DURATION_UNVERIFIED',
            )
            require(
                finish <= Fraction(str(streams[0]['duration_ts'])) * Fraction(streams[0]['time_base']),
                'HOST_EXTENSION_SOURCE_OVERRUN',
            )
            if kind == 'audio':
                require(finish * facts['sample_rate'] <= facts['duration_samples'], 'HOST_EXTENSION_SOURCE_OVERRUN')
        actual[row['id']] = row
    require(set(actual) == set(expected), 'HOST_INSTANCE_SET_CHANGED')
    require(extended == set(declarations), 'HOST_EXTENSION_EXACT_SCOPE_REQUIRED')
    paired = set()
    end = 1
    for track in timeline['tracks']['children']:
        cursor = 1
        children = []
        gap = None
        for clip in track['children']:
            if clip['OTIO_SCHEMA'] == 'Gap.1':
                require(track['kind'] == 'Audio' and gap is None, 'HOST_GAP_UNSUPPORTED')
                gap = clip
                continue
            require(clip['OTIO_SCHEMA'] == 'Clip.1', 'HOST_GAP_UNSUPPORTED')
            row = actual[clip['name']]
            meta = clip['metadata']['recap']
            if track['kind'] == 'Audio':
                rid = clip['media_reference']['metadata']['recap']['resource_id']
                if resources[rid].get('kind') == 'narration':
                    # Permit only ripple movement with this segment's unchanged
                    # picture. No trim, independent move, replacement or retime.
                    sid = meta.get('segment_id')
                    require(isinstance(sid, str) and bool(sid), 'HOST_NARRATION_SEGMENT_REQUIRED')
                    pictures = [
                        actual[iid]
                        for iid, c in clips.items()
                        if actual[iid]['kind'] == 'Video' and c['metadata']['recap'].get('segment_id') == sid
                    ]
                    require(bool(pictures), 'HOST_NARRATION_PICTURE_REQUIRED')
                    position = row['target']
                    for picture in pictures:
                        prior = expected[picture['id']]
                        require(
                            picture['offset'] == prior['offset']
                            and picture['length'] == prior['length']
                            and picture['target'] == position,
                            'HOST_NARRATION_PICTURE_CHANGED',
                        )
                        position += picture['length']
                    require(position == row['target'] + row['length'], 'HOST_NARRATION_PICTURE_DURATION')
                else:
                    require(meta.get('linked_video_instance') in actual, 'HOST_AUDIO_PAIR_REQUIRED')
                    picture = actual[meta['linked_video_instance']]
                    paired.update([row['id'], picture['id']])
                    require(
                        picture['kind'] == 'Video'
                        and all(row[k] == picture[k] for k in ('path', 'target', 'offset', 'length')),
                        'HOST_AUDIO_VIDEO_DESYNC',
                    )
            # Existing explicit audio gaps may change only to the already
            # validated picture-derived target. Never invent or remove gaps.
            if gap is not None:
                require(row['target'] > cursor, 'HOST_GAP_COLLAPSED_OR_OVERLAPPED')
                rate = imp.number(gap['source_range']['duration']['rate'])
                units = Fraction(row['target'] - cursor, base['fps']) * rate
                require(units.denominator == 1, 'HOST_AUDIO_SUBSAMPLE_UNSUPPORTED')
                gap['source_range']['duration']['value'] = int(units)
                children.append(gap)
                gap = None
                cursor = row['target']
            require(row['target'] == cursor, 'HOST_GAP_OVERLAP_OR_REORDER_UNSUPPORTED')
            for field, value in [
                ('source_start', row['offset']),
                ('duration', row['length']),
                ('target_start', row['target'] - 1),
            ]:
                meta[field] = {'numerator': value, 'denominator': base['fps']}
            rate = imp.number(clip['source_range']['start_time']['rate'])
            duration_rate = imp.number(clip['source_range']['duration']['rate'])
            require(rate == duration_rate, 'HOST_RATE_MISMATCH')
            start_units = Fraction(row['offset'], base['fps']) * rate
            duration_units = Fraction(row['length'], base['fps']) * rate
            require(start_units.denominator == duration_units.denominator == 1, 'HOST_AUDIO_SUBSAMPLE_UNSUPPORTED')
            clip['source_range'] = {
                'OTIO_SCHEMA': 'TimeRange.1',
                'start_time': {'OTIO_SCHEMA': 'RationalTime.1', 'value': int(start_units), 'rate': float(rate)},
                'duration': {'OTIO_SCHEMA': 'RationalTime.1', 'value': int(duration_units), 'rate': float(rate)},
            }
            children.append(clip)
            cursor += row['length']
        require(gap is None, 'HOST_TRAILING_GAP_UNSUPPORTED')
        track['children'] = children
        end = max(end, cursor)
    require(extended <= paired, 'HOST_EXTENSION_AUDIO_VIDEO_PAIR_REQUIRED')
    require(observed['frame_end'] == end - 1, 'HOST_RENDER_RANGE_CHANGED')
    imp.package(root)
    require(imp.digest(root / 'checksums.json') == seal_sha, 'PACKAGE_CHANGED_DURING_READBACK')
    return timeline


def color_output(root, output, grades_output, interpretation):
    """Both or neither; a new .json beside, never inside, the package and distinct from the OTIO."""
    require((grades_output is None) == (interpretation is None), 'HOST_COLOR_OUTPUT_ARGUMENTS')
    if grades_output is None:
        return None
    require(interpretation in cb.INTERPRETATIONS, 'HOST_COLOR_INTERPRETATION_UNSUPPORTED')
    grades_output = Path(grades_output).absolute()
    require(
        grades_output.suffix == '.json'
        and grades_output.parent.is_dir()
        and not grades_output.exists()
        and not grades_output.is_symlink()
        and grades_output != Path(output).absolute(),
        'GRADES_OUTPUT_UNSAFE_OR_EXISTS',
    )
    require(not grades_output.resolve().is_relative_to(Path(root).resolve()), 'OUTPUT_CANNOT_MODIFY_PACKAGE')
    return grades_output


def export_snapshot(
    root, output, bpy, expected_host_sha256, extension_reference=None, grades_output=None, interpretation=None
):
    source = Path(bpy.data.filepath)
    require(source.is_file() and not source.is_symlink(), 'SAVED_HOST_REQUIRED')
    before = imp.digest(source)
    require(before == expected_host_sha256, 'HOST_FILE_IDENTITY_CONFLICT')
    grades_output = color_output(root, output, grades_output, interpretation)
    scope = read_extension(extension_reference) if extension_reference is not None else None
    if scope is not None:
        require(scope.get('host_sha256') == before, 'HOST_EXTENSION_HOST_MISMATCH')
    observed = observe(bpy, color_balance=grades_output is not None)
    timeline = project(root, observed, extension_scope=scope)
    grades = None
    if grades_output is not None:
        # Same loaded host as the cut; the grades carry its identity so they cannot be paired with another save.
        grades = {
            **cb.read_grades(bpy, interpretation),
            'saved_host_sha256': before,
            'package_sha256': observed['package_sha256'],
        }
    if scope is not None:
        require(read_extension(extension_reference) == scope, 'HOST_EXTENSION_IDENTITY_CHANGED')
    require(imp.digest(source) == before, 'HOST_FILE_CHANGED_DURING_READBACK')
    output = Path(output)
    require(output.parent.is_dir() and output.suffix == '.otio' and not output.is_symlink(), 'OUTPUT_UNSAFE')
    require(not output.resolve().is_relative_to(Path(root).resolve()), 'OUTPUT_CANNOT_MODIFY_PACKAGE')
    atomic_new(output, json.dumps(timeline, ensure_ascii=False, sort_keys=True, allow_nan=False).encode())
    result = {
        'saved_otio': str(output),
        'saved_host_sha256': before,
        'saved_host_path': str(source),
        'saved_otio_sha256': imp.digest(output),
        'adoption_performed': False,
        'host_cas': False,
    }
    if grades is not None:
        try:
            atomic_new(grades_output, json.dumps(grades, ensure_ascii=False, sort_keys=True, allow_nan=False).encode())
        except BaseException:
            output.unlink()
            raise
        result['grades'] = {
            'path': str(grades_output),
            'sha256': imp.digest(grades_output),
            'interpretation': interpretation,
            'graded_strips': sorted(grades['grades']),
        }
    return result


def host_arguments(args):
    """PACKAGE NEW_OTIO HOST_SHA [SCOPE SCOPE_SHA] [--color INTERPRETATION NEW_GRADES] -> export_snapshot arguments."""
    options = {}
    if '--color' in args:
        at = args.index('--color')
        require(len(args) == at + 3, 'EXPECTED_COLOR_INTERPRETATION_AND_GRADES')
        options = {'interpretation': args[at + 1], 'grades_output': args[at + 2]}
        args = args[:at]
    require(len(args) in (3, 5), 'EXPECTED_PACKAGE_NEW_OTIO_AND_HOST_SHA')
    return args[:3] + [{'path': args[3], 'sha256': args[4]} if len(args) == 5 else None], options


def host_main(argv, bpy):
    """In-Blender entry: Blender's argv up to '--', then the host arguments."""
    (root, output, host_sha, reference), options = host_arguments(argv[argv.index('--') + 1 :])
    return export_snapshot(root, output, bpy, host_sha, reference, **options)


def atomic_new(output, raw):
    """Same-directory hard-link commit: no partial target and no overwrite."""
    output = Path(output)
    fd, name = tempfile.mkstemp(prefix='.readback-', suffix='.pending', dir=output.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(name, output)
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


def launch(
    saved_host, root, output, *, blender='blender', extension_reference=None, grades_output=None, interpretation=None
):
    """Only supported public entry: controlled saved-file load with pre/post identity."""
    saved_host = Path(saved_host).absolute()
    root = Path(root).absolute()
    output = Path(output).absolute()
    require(saved_host.is_file() and not saved_host.is_symlink(), 'SAVED_HOST_REQUIRED')
    require(not output.exists() and not output.is_symlink() and output.parent.is_dir(), 'OUTPUT_UNSAFE_OR_EXISTS')
    require(not output.resolve().is_relative_to(root.resolve()), 'OUTPUT_CANNOT_MODIFY_PACKAGE')
    grades_output = color_output(root, output, grades_output, interpretation)
    imp.package(root)
    package_sha = imp.digest(root / 'checksums.json')
    expected = imp.digest(saved_host)
    scope = read_extension(extension_reference) if extension_reference is not None else None
    if scope is not None:
        require(scope.get('host_sha256') == expected, 'HOST_EXTENSION_HOST_MISMATCH')
        require(scope.get('package_sha256') == package_sha, 'HOST_EXTENSION_PACKAGE_MISMATCH')
    with tempfile.TemporaryDirectory(prefix='reel-readback-') as tmp:
        staged = Path(tmp) / 'saved.otio'
        extra = []
        if scope is not None:
            frozen = Path(tmp) / 'extension.json'
            raw_scope = Path(extension_reference['path']).read_bytes()
            require(
                hashlib.sha256(raw_scope).hexdigest() == extension_reference['sha256'],
                'HOST_EXTENSION_IDENTITY_CHANGED',
            )
            frozen.write_bytes(raw_scope)
            extra = [str(frozen), extension_reference['sha256']]
        staged_grades = Path(tmp) / 'grades.json'
        if grades_output is not None:
            extra += ['--color', interpretation, str(staged_grades)]
        result = subprocess.run(
            [
                blender,
                '-b',
                '--disable-autoexec',
                str(saved_host),
                '--python-exit-code',
                '1',
                '--python',
                str(Path(__file__).resolve()),
                '--',
                str(root),
                str(staged),
                expected,
            ]
            + extra,
            capture_output=True,
            text=True,
            timeout=180,
        )
        require(result.returncode == 0, 'HOST_READBACK_FAILED: ' + result.stdout[-2500:] + result.stderr[-1000:])
        require(imp.digest(saved_host) == expected, 'HOST_FILE_CHANGED_DURING_READBACK')
        imp.package(root)
        require(imp.digest(root / 'checksums.json') == package_sha, 'PACKAGE_CHANGED_DURING_READBACK')
        if scope is not None:
            require(read_extension(extension_reference) == scope, 'HOST_EXTENSION_IDENTITY_CHANGED')
        raw = staged.read_bytes()
        json.loads(raw)
        grades = None
        if grades_output is not None:
            raw_grades = staged_grades.read_bytes()
            grades = json.loads(raw_grades, object_pairs_hook=imp.unique)
            require(
                grades.get('saved_host_sha256') == expected
                and grades.get('package_sha256') == package_sha
                and grades.get('interpretation') == interpretation,
                'HOST_GRADES_IDENTITY_MISMATCH',
            )
        atomic_new(output, raw)
        if grades is not None:
            try:
                atomic_new(grades_output, raw_grades)
            except BaseException:
                output.unlink()
                raise
    return {
        'saved_otio': str(output),
        'saved_host_path': str(saved_host),
        'saved_host_sha256': expected,
        'saved_otio_sha256': imp.digest(output),
        'adoption_performed': False,
        'host_cas': False,
        'mode': 'controlled-background-saved-file-readback',
        'extension_scope': scope,
        'extension_scope_sha256': extension_reference['sha256'] if scope is not None else None,
        'grades': None
        if grades is None
        else {
            'path': str(grades_output),
            'sha256': imp.digest(grades_output),
            'interpretation': interpretation,
            'graded_strips': sorted(grades['grades']),
        },
    }


if __name__ == '__main__':
    try:
        import bpy
    except ModuleNotFoundError:
        import argparse

        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--host', required=True)
        parser.add_argument('--package', required=True)
        parser.add_argument('--output', required=True)
        parser.add_argument('--blender', default='blender')
        parser.add_argument('--extension-scope')
        parser.add_argument('--extension-scope-sha256')
        parser.add_argument(
            '--grades-output', help='new .json for Color Balance grades; without it any modifier is refused'
        )
        parser.add_argument(
            '--interpretation', choices=cb.INTERPRETATIONS, help='declared interpretation of the read grades'
        )
        args = parser.parse_args()
        require(bool(args.extension_scope) == bool(args.extension_scope_sha256), 'HOST_EXTENSION_REFERENCE_REQUIRED')
        reference = (
            {'path': args.extension_scope, 'sha256': args.extension_scope_sha256} if args.extension_scope else None
        )
        print(
            json.dumps(
                launch(
                    args.host,
                    args.package,
                    args.output,
                    blender=args.blender,
                    extension_reference=reference,
                    grades_output=args.grades_output,
                    interpretation=args.interpretation,
                )
            )
        )
    else:
        print(json.dumps(host_main(sys.argv, bpy)))
