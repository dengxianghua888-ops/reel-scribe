"""R1.10: style-route v0 over the three stage-1 packaging packs. Pure computation; runs everywhere."""

import copy
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(ROOT / 'tests' / 'runtime'))
import style_route as sr  # noqa: E402
from test_style_pack_compile import PROFILE as BASE  # noqa: E402

CAPS = [
    'media-inspect',
    'transcript-import',
    'speech-plan-compile',
    'content-signal-extract',
    'style-pack-compile',
    'work-render',
    'subject-safe-zone-detect',
    'mg-component-render',
    'caption-animate',
]


def profile(**changes):
    p = copy.deepcopy(BASE)
    p['sources'][0]['spec'] = {'duration_ms': 60000, 'width': 1920, 'height': 1080}
    p['derived'] = {'numeric_density_per_min': 1.8, 'free_side': 'right', 'story_ratio': 0.2, 'argument_ratio': 0.35}
    p['context'] = {'goal': 'explain'}
    p['audio'] = {'pause_ratio': 0.1}
    for key, value in changes.items():
        p[key] = value
    return p


def by_pack(result):
    return {e['pack']: e for e in result['evaluations']}


def test_a_spec_heavy_review_gets_the_spec_board_first_and_a_real_contrast():
    result = sr.route(profile(), capabilities=CAPS)
    picks = [(s['role'], s['pack']) for s in result['selected']]
    assert picks[0] == ('safe', 'speech-spec-redline@0.1.0')
    assert ('contrast', 'speech-notebook-companion@0.1.0') in picks
    safe = result['selected'][0]
    assert (
        'sig-01' in safe['evidence'] and '规格对' in safe['explanation'] and '人脸多在画面左侧' in safe['explanation']
    )
    contrast = next(s for s in result['selected'] if s['role'] == 'contrast')
    assert contrast['contrast_rationale'].startswith('与稳妥方向反着来：温度')
    assert all(v < sr.MAX_SIM for v in result['pairwise_similarity'].values())
    scores = by_pack(result)['speech-spec-redline@0.1.0']['scores']
    assert scores['fit'] == 1.0 and scores['goal'] == 1.0 and scores['total'] == pytest.approx(0.70)
    # bold-statement fits but is below the 0.55 floor for the signature slot, so only two directions
    assert result['status'] == 'NARROW_CHOICE' and len(picks) == 2


def test_more_claims_bring_the_bold_pack_in_as_the_signature_direction():
    p = profile()
    p['signals'] += [
        {
            'id': f'c{i}',
            'type': kind,
            'text': '观点',
            'source': 'model',
            'confidence': 0.8,
            'evidence': {'source_id': 'src-main', 'source_range_ms': [52000 + i * 1000, 52500 + i * 1000]},
        }
        for i, kind in enumerate(['claim', 'claim', 'claim'])
    ]
    result = sr.route(p, capabilities=CAPS)
    assert [s['role'] for s in result['selected']] == ['safe', 'signature', 'contrast']
    assert [s['pack'] for s in result['selected']] == [
        'speech-spec-redline@0.1.0',
        'speech-bold-statement@0.1.0',
        'speech-notebook-companion@0.1.0',
    ]
    assert by_pack(result)['speech-bold-statement@0.1.0']['scores']['total'] == pytest.approx(0.6111, abs=1e-4)
    assert result['status'] == 'RECOMMENDED'


def test_eligibility_names_its_reasons():
    no_specs = profile(signals=[s for s in BASE['signals'] if s['type'] != 'spec_pair'])
    result = sr.route(no_specs, capabilities=CAPS)
    redline = by_pack(result)['speech-spec-redline@0.1.0']
    assert redline['eligibility'] == 'ineligible' and any('spec_pair' in r for r in redline['reasons'])
    assert 'speech-spec-redline@0.1.0' not in [s['pack'] for s in result['selected']]
    narrow = sr.route(profile(), capabilities=[c for c in CAPS if c != 'work-render'])
    assert (
        all(e['eligibility'] == 'ineligible' for e in narrow['evaluations']) and narrow['status'] == 'NO_ELIGIBLE_PACK'
    )
    vertical = by_pack(sr.route(profile(), capabilities=CAPS, aspect='9:16'))['speech-notebook-companion@0.1.0']
    assert vertical['eligibility'] == 'eligible-degraded' and any('margin-note' in d for d in vertical['degrades'])
    excluded = by_pack(sr.route(profile(), capabilities=CAPS, exclusions=['ds/paper-highlighter@0.1.0']))
    assert excluded['speech-notebook-companion@0.1.0']['eligibility'] == 'ineligible'
    missing = by_pack(sr.route(profile(), capabilities=[c for c in CAPS if c != 'mg-component-render']))
    assert any('mg-component-render' in d for d in missing['speech-spec-redline@0.1.0']['degrades'])


def test_intent_bias_and_named_mode():
    calm = sr.route(profile(), capabilities=CAPS, intent={'bias': ['warmth+', 'tempo-']})
    loud = sr.route(profile(), capabilities=CAPS, intent={'bias': ['contrast+', 'formality+']})
    note = 'speech-notebook-companion@0.1.0'
    assert by_pack(calm)[note]['scores']['intent'] > by_pack(loud)[note]['scores']['intent']
    named = sr.route(profile(), capabilities=CAPS, named='speech-bold-statement@0.1.0')
    assert named['selected'][0]['role'] == 'named' and named['inputs']['mode'] == 'named'
    assert '适配分' in named['selected'][0]['explanation'] and named['selected'][1]['role'] == 'safe', (
        'low fit adds an alternative'
    )
    with pytest.raises(sr.spc.PackError, match='PACK_UNKNOWN'):
        sr.route(profile(), capabilities=CAPS, named='speech-nope@0.1.0')


def test_routing_is_deterministic_schema_valid_and_skins_stay_apart():
    one = json.dumps(sr.route(profile(), capabilities=CAPS), ensure_ascii=False, sort_keys=True)
    two = json.dumps(sr.route(profile(), capabilities=list(reversed(CAPS))), ensure_ascii=False, sort_keys=True)
    assert one == two
    jsonschema = pytest.importorskip('jsonschema')
    schema = json.loads((ROOT / 'docs/multi-style/schemas/style-route-result.schema.json').read_text(encoding='utf-8'))
    assert [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(json.loads(one))] == []
    packs = [sr.spc.load_pack(ref)[0] for ref in sr.registry()]
    assert len(packs) == 3
    for i, a in enumerate(packs):  # 06 chapter: skins of one base must stay below 0.85 similarity
        for b in packs[i + 1 :]:
            assert sr.similarity(a, b) < 0.85, (a['id'], b['id'])


def test_local_capabilities_follow_the_profile(monkeypatch):
    import html_render

    monkeypatch.setattr(html_render, 'available', lambda root=None, tools=None: False)
    caps = sr.local_capabilities(profile())
    assert 'content-signal-extract' in caps and 'subject-safe-zone-detect' in caps and 'mg-component-render' not in caps
    assert 'subject-safe-zone-detect' not in sr.local_capabilities(profile(visual={}))


def test_a_changed_pack_changes_the_registry_digest(tmp_path):
    root = tmp_path / 'lib'
    shutil.copytree(ROOT / 'styles', root / 'styles')
    before = sr.route(profile(), capabilities=CAPS, root=root)['inputs']['registry_sha256']
    path = root / 'styles/packs/speech-bold-statement.json'
    pack = json.loads(path.read_text(encoding='utf-8'))
    pack['vector']['tempo'] = 0.9
    path.write_text(json.dumps(pack, ensure_ascii=False), encoding='utf-8')
    assert sr.route(profile(), capabilities=CAPS, root=root)['inputs']['registry_sha256'] != before
