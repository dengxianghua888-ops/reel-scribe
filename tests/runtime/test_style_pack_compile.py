"""R1.10: style-pack-compile v0 over the three stage-1 packaging packs.

A synthetic one-minute phone review: three spec pairs and a stand-alone number in chapter 1, a claim,
a quote and a caveat after the chapter boundary, then a cut that removes one spec pair and splits
another. Everything here runs without Node or fontTools.
"""

import copy
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import component_render as cr  # noqa: E402
import style_pack_compile as spc  # noqa: E402

PACKS = ('speech-spec-redline', 'speech-bold-statement', 'speech-notebook-companion')


def signal(sid, kind, text, span, confidence=0.95, **extra):
    return {
        'id': sid,
        'type': kind,
        'text': text,
        'source': 'rule',
        'confidence': confidence,
        'evidence': {'source_id': 'src-main', 'word_ids': [f'w-{sid}-{i}' for i in range(2)], 'source_range_ms': span},
        **extra,
    }


PROFILE = {
    'schema': 'material-profile/1',
    'work': {'work_id': 'demo', 'version': 'v1'},
    'sources': [
        {'source_id': 'src-main', 'kind': 'video', 'spec': {'duration_ms': 60000, 'width': 1920, 'height': 1080}}
    ],
    'signals': [
        signal(
            'sig-01',
            'spec_pair',
            '电池 5000 毫安',
            [5000, 6500],
            0.98,
            protected=True,
            fields={'label': '电池', 'value': '5000', 'unit': 'mAh', 'index': 0},
        ),
        signal('sig-02', 'numeric', '5000', [5600, 6200], fields={'value': 5000, 'unit': 'mAh'}),
        signal(
            'sig-03',
            'spec_pair',
            '重量 187 克',
            [9000, 10500],
            fields={'label': '重量', 'value': '187', 'unit': 'g', 'index': 1},
        ),
        signal(
            'sig-04',
            'spec_pair',
            '快充 67 瓦',
            [14000, 15200],
            fields={'label': '快充', 'value': '67', 'unit': 'W', 'index': 2},
        ),
        signal(
            'sig-05', 'numeric', '机身 40 度', [20000, 21000], fields={'value': 40, 'unit': '℃', 'label': '机身温度'}
        ),
        signal('sig-06', 'chapter_boundary', '说说拍照', [26000, 27000], 0.8),
        signal('sig-07', 'claim', '它终于不烫手了', [28000, 29500], 0.8),
        signal('sig-08', 'claim', '这是一句超过十六个字的很长很长的观点句子', [30000, 31500], 0.8),
        signal('sig-09', 'quote', '慢一点，反而更快', [33000, 34500], 0.8),
        signal('sig-10', 'limitation', '官方数据，实测会略低一些', [38000, 40000], 0.8),
        signal(
            'sig-11',
            'spec_pair',
            '像素 5000 万',
            [45000, 46500],
            fields={'label': '像素', 'value': '5000', 'unit': '万', 'index': 0},
        ),
        signal('sig-12', 'numeric', '续航多了 3.5 倍', [49000, 50000], fields={'value': 3.5, 'unit': '倍'}),
        signal(
            'sig-13',
            'spec_pair',
            '变焦 3 倍',
            [41500, 42500],
            fields={'label': '变焦', 'value': '3', 'unit': '倍', 'index': 1},
        ),
    ],
    'visual': {
        'subject_tracks': [
            {
                'source_id': 'src-main',
                'kind': 'face',
                'range_ms': [0, 60000],
                'confidence': 0.9,
                'boxes': [{'t_ms': 0, 'x': 300, 'y': 200, 'width': 400, 'height': 500}],
            }
        ]
    },
    'context': {'goal': 'explain'},
}
EDIT_MAP = [
    {'source_id': 'src-main', 'source_range_ms': [0, 42000], 'output_start_ms': 0},
    {'source_id': 'src-main', 'source_range_ms': [48000, 60000], 'output_start_ms': 42000},
]


def by_signal(plan):
    return {e['signal_id']: e for e in plan['events']}


def test_a_profile_of_other_bytes_under_the_same_source_id_is_refused():
    """Signals are placed by source id and time. A profile built from another recording that happens to share the
    id would put its claims on this footage; where both sides know the byte hash, they must agree."""
    profile = copy.deepcopy(PROFILE)
    profile['sources'][0]['identity'] = {'sha256': 'a' * 64}
    other = [{**seg, 'source_sha256': 'b' * 64} for seg in EDIT_MAP]
    with pytest.raises(spc.PackError, match='PROFILE_SOURCE_MISMATCH: src-main'):
        spc.compile_pack('speech-spec-redline', profile, other, 1920, 1080)
    same = [{**seg, 'source_sha256': 'a' * 64} for seg in EDIT_MAP]
    assert spc.compile_pack('speech-spec-redline', profile, same, 1920, 1080)['events']
    unhashed = copy.deepcopy(profile)  # a host asset id without a byte hash cannot be compared, and is not refused
    unhashed['sources'][0]['identity'] = {'host_asset_id': 'asset-1', 'host_revision': '3', 'bytes_hash_unknown': True}
    assert spc.compile_pack('speech-spec-redline', unhashed, other, 1920, 1080)['events']


# ---------------------------------------------------------------- packs


@pytest.mark.parametrize('pack', PACKS)
def test_packs_are_schema_valid_and_inherit_the_base(pack):
    jsonschema = pytest.importorskip('jsonschema')
    schema = json.loads(
        (ROOT / 'docs' / 'multi-style' / 'schemas' / 'style-pack.schema.json').read_text(encoding='utf-8')
    )
    raw = json.loads((ROOT / 'styles' / 'packs' / f'{pack}.json').read_text(encoding='utf-8'))
    assert list(jsonschema.Draft202012Validator(schema).iter_errors(raw)) == []
    merged, digests = spc.load_pack(pack + '@0.1.0')
    base = json.loads((ROOT / 'styles' / 'packs' / 'speech-packaging-base.json').read_text(encoding='utf-8'))
    assert (
        merged['capability_requirements'] == base['capability_requirements'] and merged['pipeline'] == base['pipeline']
    )
    assert merged['facets']['caption_style'] == raw['facets']['caption_style'] != base['facets']['caption_style']
    assert 'abstract' not in merged
    assert set(digests) == {f'{pack}@0.1.0', 'speech-packaging-base@0.1.0'}
    for ref in merged['facets']['components']:
        cr.load_component(ref)


def test_bad_packs_are_refused(tmp_path):
    with pytest.raises(spc.PackError, match='PACK_ABSTRACT'):
        spc.load_pack('speech-packaging-base')
    with pytest.raises(spc.PackError, match='PACK_VERSION'):
        spc.load_pack('speech-spec-redline@9.0.0')
    root = tmp_path / 'lib'
    shutil.copytree(ROOT / 'styles', root / 'styles')
    path = root / 'styles' / 'packs' / 'speech-spec-redline.json'
    pack = json.loads(path.read_text(encoding='utf-8'))
    pack['binding_rules'][1]['on']['where'] = 'sentiment > 0.5'
    path.write_text(json.dumps(pack, ensure_ascii=False), encoding='utf-8')
    with pytest.raises(spc.PackError, match='PACK_RULE_UNSUPPORTED'):
        spc.load_pack('speech-spec-redline', root)


# ---------------------------------------------------------------- the spec-redline pack


def test_spec_rows_hand_over_and_lower_priority_numbers_wait():
    plan = spc.compile_pack('speech-spec-redline', PROFILE, EDIT_MAP, 1920, 1080)
    events = by_signal(plan)
    rows = [events[s] for s in ('sig-01', 'sig-03', 'sig-04')]
    assert [e['status'] for e in rows] == ['SCHEDULED'] * 3
    assert [e['props']['active_row'] for e in rows] == [0, 1, 2]
    assert [r['label'] for r in rows[0]['props']['rows']] == ['电池', '重量', '快充']
    assert rows[0]['output_range_ms'][1] == rows[1]['output_range_ms'][0] == 9000 - 120, 'the next row takes over'
    assert all(e['placement']['slot'] == 'beside-subject-right' for e in rows), 'face is on the left'
    assert rows[0]['instance_id'] != rows[1]['instance_id']
    assert 'sig-02' not in events, 'a number inside a spec pair is not a stand-alone value'
    assert events['sig-05']['status'] == 'DROPPED' and events['sig-05']['reason'].startswith('CONCURRENT')
    later = events['sig-12']
    assert later['status'] == 'SCHEDULED' and later['component'] == 'cmp/value-callout@0.1.0'
    assert later['output_range_ms'][0] == 49000 - 6000 - 80, 'times are remapped across the cut'
    assert later['props'] == {'value': '3.5', 'unit': '倍'}
    voided = {v['signal_id']: v['reason'] for v in plan['voided_signals']}
    assert voided == {'sig-11': 'SIGNAL_CUT', 'sig-13': 'SIGNAL_CROSSES_CUT'}
    assert plan['protections_read'] == ['sig-01'] and plan['signature_occurrences'] == 3
    assert {d['facet'] for d in plan['degrades']} >= {'caption_style', 'look', 'sound', 'rhythm', 'placement'}
    assert (plan['status'], plan['render'], plan['style_effect'], plan['applied_to_work']) == (
        'CANDIDATE_COMPILED',
        'NOT_RUN',
        'NOT_VERIFIED',
        False,
    )


def test_the_next_row_is_the_next_in_time_not_in_id_order():
    # signal ids need not be chronological: swap the ids of the second and third spec pairs
    profile = copy.deepcopy(PROFILE)
    by_id = {s['id']: s for s in profile['signals']}
    by_id['sig-03']['id'], by_id['sig-04']['id'] = 'sig-04', 'sig-03'
    events = by_signal(spc.compile_pack('speech-spec-redline', profile, EDIT_MAP, 1920, 1080))
    assert [events[s]['status'] for s in ('sig-01', 'sig-04', 'sig-03')] == ['SCHEDULED'] * 3
    assert events['sig-01']['output_range_ms'][1] == events['sig-04']['output_range_ms'][0] == 9000 - 120


def test_holds_respect_the_design_system_and_every_job_builds(tmp_path):
    plan = spc.compile_pack('speech-spec-redline', PROFILE, EDIT_MAP, 1920, 1080)
    jobs = spc.render_jobs(plan)
    assert len(jobs) == 4
    for job in jobs:
        args = {k: job[k] for k in ('component_id', 'props', 'design_system', 'width', 'height', 'slot', 'duration_s')}
        cr.build(**args, folder=tmp_path / job['event_id'], fonts=False)


def test_compiling_is_deterministic_and_jsonschema_valid():
    one = spc.dumps(spc.compile_pack('speech-spec-redline', PROFILE, EDIT_MAP, 1920, 1080))
    two = spc.dumps(
        spc.compile_pack('speech-spec-redline', copy.deepcopy(PROFILE), copy.deepcopy(EDIT_MAP), 1920, 1080)
    )
    assert one == two
    jsonschema = pytest.importorskip('jsonschema')
    schema = json.loads(
        (ROOT / 'docs' / 'multi-style' / 'schemas' / 'style-plan.schema.json').read_text(encoding='utf-8')
    )
    for pack in PACKS:
        plan = spc.compile_pack(pack, PROFILE, EDIT_MAP, 1920, 1080)
        assert [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(plan)] == []


def test_a_skin_that_changes_only_the_design_system_keeps_every_event_time(tmp_path):
    root = tmp_path / 'lib'
    shutil.copytree(ROOT / 'styles', root / 'styles')
    ds = json.loads((root / 'styles/facets/design-systems/tech-redblack.json').read_text(encoding='utf-8'))
    ds['id'], ds['body']['colors']['accent']['rgb'] = 'tech-blueblack', '2F6BE3'
    (root / 'styles/facets/design-systems/tech-blueblack.json').write_text(
        json.dumps(ds, ensure_ascii=False), encoding='utf-8'
    )
    skin = {
        'schema': 'style-pack/1',
        'id': 'speech-spec-blueline',
        'name': '蓝黑参数看板',
        'version': '0.1.0',
        'status': 'authored-adhoc',
        'extends': 'speech-spec-redline@0.1.0',
        'cost_tier': 'skin',
        'facets': {'design_system': 'ds/tech-blueblack@0.1.0'},
    }
    (root / 'styles/packs/speech-spec-blueline.json').write_text(json.dumps(skin, ensure_ascii=False), encoding='utf-8')
    red = spc.compile_pack('speech-spec-redline', PROFILE, EDIT_MAP, 1920, 1080, root=root)
    blue = spc.compile_pack('speech-spec-blueline', PROFILE, EDIT_MAP, 1920, 1080, root=root)
    strip = lambda plan: [
        (e['event_id'], e['output_range_ms'], e['status'], e['placement'].get('slot')) for e in plan['events']
    ]  # noqa: E731
    assert strip(red) == strip(blue)
    assert red['resolved_tokens_sha256'] != blue['resolved_tokens_sha256']


# ---------------------------------------------------------------- placement and fallbacks


def test_without_face_boxes_face_avoiding_rules_fall_back_and_say_so():
    plan = spc.compile_pack('speech-spec-redline', PROFILE, EDIT_MAP, 1080, 1920)  # vertical: the source is reframed
    events = by_signal(plan)
    assert events['sig-01']['status'] == 'FALLBACK' and 'face unknown' in events['sig-01']['reason']
    assert 'w-sig-01-0' in plan['captions']['emphasis_word_ids'], 'caption-emphasis fallback marks the words'
    assert any(d['facet'] == 'placement' and 'face' in d['missing'] for d in plan['degrades'])


def test_a_declared_caption_band_blocks_slots_that_cross_it():
    band = [0, 860, 1920, 160]
    plan = spc.compile_pack('speech-notebook-companion', PROFILE, EDIT_MAP, 1920, 1080, caption_band=band)
    quote = by_signal(plan)['sig-09']
    assert quote['status'] == 'FALLBACK' and 'lower-third (caption band)' in quote['reason']
    assert not any(d['missing'] == 'caption band' for d in plan['degrades'])
    aside = by_signal(plan)['sig-10']
    assert aside['status'] == 'SCHEDULED' and aside['placement']['slot'] == 'margin-note-right'


def test_bold_statement_takes_short_claims_full_screen_and_captions_give_way():
    plan = spc.compile_pack('speech-bold-statement', PROFILE, EDIT_MAP, 1920, 1080)
    events = by_signal(plan)
    assert events['sig-07']['status'] == 'SCHEDULED' and events['sig-07']['placement']['slot'] == 'fullscreen'
    assert 'sig-08' not in events, 'claims over 16 characters are not shown as giant type'
    assert events['sig-12']['props'] == {'number': '3.5', 'unit': '倍'}
    assert events['sig-07']['output_range_ms'] in plan['captions']['suppressed_ranges_ms']


# ---------------------------------------------------------------- staleness


def test_stale_names_what_changed(tmp_path):
    root = tmp_path / 'lib'
    shutil.copytree(ROOT / 'styles', root / 'styles')
    plan = spc.compile_pack('speech-spec-redline', PROFILE, EDIT_MAP, 1920, 1080, root=root)
    assert spc.stale(plan, PROFILE, EDIT_MAP, root) == []
    moved = copy.deepcopy(EDIT_MAP)
    moved[1]['output_start_ms'] = 41000
    template = root / 'styles/facets/components/value-callout/template.html'
    template.write_text(template.read_text(encoding='utf-8').replace('0.24s', '0.3s'), encoding='utf-8')
    assert spc.stale(plan, PROFILE, moved, root) == ['edit map', 'cmp/value-callout@0.1.0']


def test_edit_map_from_a_work_document():
    doc = {
        'plan': {
            'sources': {'src-main': {'path': 'main.mp4', 'sha256': 'a' * 64}},
            'clips': [
                {'source_id': 'src-main', 'start': '0', 'end': '42'},
                {'source_id': 'src-main', 'start': '48', 'end': '60'},
            ],
        }
    }
    assert spc.edit_map_from_document(doc) == [{**seg, 'source_sha256': 'a' * 64} for seg in EDIT_MAP]
    assert spc.edit_map_from_document({'plan': {**doc['plan'], 'fps': '25'}}) == spc.edit_map_from_document(doc)


def test_edit_map_positions_are_whole_output_frames():
    """Sixty 0.51 s clips at 25 fps render as 13 frames each: the 60th starts at 30.68 s, not 30.09 s, and a signal
    one second into it must be placed one second into the rendered clip."""
    doc = {
        'plan': {
            'fps': '25',
            'sources': {'s': {'sha256': 'b' * 64}},
            'clips': [{'source_id': 's', 'start': 0, 'end': 0.51} for _ in range(60)],
        }
    }
    edit_map = spc.edit_map_from_document(doc)
    assert edit_map[59]['output_start_ms'] == 30680 and edit_map[1]['output_start_ms'] == 520
