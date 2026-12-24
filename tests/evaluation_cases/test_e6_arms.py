"""R1.10: the E6 rerun scripts. B1-P and the three packs on one cut, and the B1-A task and manifest.

Uses the R0.7 baseline Work and the style-apply test profile; components are drawn by the FFmpeg
stand-in renderer, and the baseline caption face falls back to Regular (flagged as a deviation)
where the Medium face is not installed.
"""

import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(ROOT / 'tests' / 'runtime'))
import editing_runtime as runtime  # noqa: E402
import style_apply  # noqa: E402
import tool_groups  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


arms = _load('e6_arms', ROOT / 'evals' / 'e6' / 'arms.py')
b1a = _load('e6_b1a', ROOT / 'evals' / 'e6' / 'b1a.py')
setup_state = _load('e6_setup_state', ROOT / 'evals' / 'tasks' / 'revision-baseline' / 'setup_state.py')
style_tests = _load('e6_style_tests', ROOT / 'tests' / 'runtime' / 'test_style_apply.py')
TOOLS = runtime.Tools()

pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe') and style_tests._font_available()),
    reason='ffmpeg, ffprobe and fonts-noto-cjk are required (CI installs them)',
)


@pytest.fixture(scope='module')
def material(tmp_path_factory):
    root = tmp_path_factory.mktemp('e6-material')
    (root / 'state').mkdir()
    (root / 'run').mkdir()
    setup_state.build(root / 'state', root / 'run')
    initial = json.loads((root / 'run' / 'initial.json').read_text(encoding='utf-8'))
    return root, initial


@pytest.fixture
def built(material, tmp_path_factory):
    root, initial = material
    calls = []
    original = style_apply.RENDERER
    style_apply.RENDERER = style_tests.fake_renderer(calls)
    try:
        out = tmp_path_factory.mktemp('e6-out')
        manifest = arms.build(
            root / 'state' / 'work.sqlite3',
            initial['head_version'],
            style_tests.PROFILE,
            'm01',
            out,
            TOOLS,
            seed=7,
            allow_font_substitute=True,
        )
    finally:
        style_apply.RENDERER = original
    return out, manifest, initial


def test_every_arm_shares_the_cut_and_differs_only_in_components(built):
    out, manifest, initial = built
    assert sorted(manifest['arms']) == [
        'B1-P',
        'speech-bold-statement@0.1.0',
        'speech-notebook-companion@0.1.0',
        'speech-spec-redline@0.1.0',
    ]
    docs = {
        arm: json.loads((out / arms.arm_folder(arm) / 'candidate.json').read_text(encoding='utf-8'))['document']
        for arm in (
            'B1-P',
            'speech-spec-redline@0.1.0',
            'speech-bold-statement@0.1.0',
            'speech-notebook-companion@0.1.0',
        )
    }
    head = initial['head_document']
    for arm, doc in docs.items():
        assert doc['plan'] == head['plan'] and doc['audio_tracks'] == head['audio_tracks'], arm
        assert doc['caption_style'] == docs['B1-P']['caption_style'], arm
    assert not any(k.startswith('style.') for k in docs['B1-P'].get('visual_layers', {}))
    assert sorted(docs['speech-spec-redline@0.1.0']['visual_layers']) == [
        'style.inst-single-value-1',
        'style.inst-spec-row-1',
        'style.inst-spec-row-2',
    ]
    assert docs['speech-notebook-companion@0.1.0'] == docs['B1-P'], (
        'no quote or caveat: nothing scheduled, same as B1-P'
    )
    assert manifest['arms']['speech-notebook-companion@0.1.0']['events'] == {
        'SCHEDULED': 0,
        'FALLBACK': 0,
        'DROPPED': 0,
    }
    style = manifest['caption_style']
    assert (style['font_size'], style['margin_v'], style['outline_px'], style['color_rgb']) == (8, 9, 1, 'FFFFFF')
    assert manifest['deviations'] == [] or '不可作 E6 正式数据' in manifest['deviations'][0]


def test_delivery_is_the_same_step_for_every_arm(built):
    _, manifest, _ = built
    for arm, record in manifest['arms'].items():
        after = record['loudness']['after']
        assert after is not None and abs(after['integrated_lufs'] + 14) <= 1.0, (arm, record['loudness'])
        assert after['true_peak_dbtp'] <= -0.5, (arm, record['loudness'])
        assert TOOLS.probe(record['delivered']['path'])['streams'][0]['codec_name'] == 'h264'


def test_blinding_keeps_a_letter_for_b1a_and_is_reproducible(built, material, tmp_path):
    out, manifest, _ = built
    unblind = json.loads((out / 'unblind.json').read_text(encoding='utf-8'))
    blind = json.loads((out / 'blind.json').read_text(encoding='utf-8'))
    assert sorted(unblind) == ['A', 'B', 'C', 'D', 'E'] and sorted(unblind.values())[0] == 'B1-A'
    assert unblind[manifest['b1a_letter']] == 'B1-A'
    for letter, path in blind.items():
        assert Path(path).relative_to(out) == Path('blind') / f'{letter}.mp4', (
            'no arm name, and no B1-A marker, in what reviewers see'
        )
        if unblind[letter] == 'B1-A':
            assert not Path(path).exists(), 'the organiser copies the host result in later'
            continue
        assert runtime.sha256(path) == manifest['arms'][unblind[letter]]['delivered']['sha256']
    b1a_letters = {
        next(k for k, v in arms.assign_letters(manifest['arms'], seed).items() if v == 'B1-A') for seed in range(40)
    }
    assert len(b1a_letters) >= 3, 'B1-A is drawn with the others, not always given the last letter'


def test_the_medium_face_is_required_unless_a_substitute_is_allowed():
    definition = arms.load_definition()
    if any(Path(p).is_file() for p in definition['captions']['font_files']) or arms.find_font(arms.MEDIUM_NAMES):
        pytest.skip('the Medium face is installed here')
    with pytest.raises(arms.ArmError, match='BASELINE_FONT_MISSING'):
        arms.baseline_font(definition)


def test_b1a_task_and_manifest(material, tmp_path):
    root, initial = material
    materials = [
        {
            'id': 'm01',
            'initial_state': str(root / 'state'),
            'store': 'work.sqlite3',
            'brief': '做成能发的口播，干净一点',
            'aspect': '16:9',
        }
    ]
    manifest = b1a.build(materials, tmp_path / 'b1a', ['host', '{prompt_file}'], {'model': 'test'})
    assert manifest['arms'] == [
        {
            'id': 'B1-A',
            'env': {
                'EDITING_SKILL_VARIANT': 'no-pack',
                'EDITING_SKILL_TOOL_EXPOSURE': 'drilldown',
                'EDITING_SKILL_HIDE_TOOLS': 'style_search,style_card,guide_search',
            },
        }
    ]
    assert manifest['fixed']['cards'] == 'none' and manifest['fixed']['entry'] == 'evals/variants/no-pack/SKILL.md'
    spec = json.loads((tmp_path / 'b1a' / 'e6-b1a-m01.task.json').read_text(encoding='utf-8'))
    assert spec['frozen'][0]['target'] == 'clips:c1..c5' and spec['work']['version'] == initial['head_version']
    assert '不要改动剪辑' in manifest['tasks'][0]['prompt']
    jsonschema = pytest.importorskip('jsonschema')
    schema = json.loads((ROOT / 'contracts' / 'schemas' / 'task-spec.schema.json').read_text(encoding='utf-8'))
    assert [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(spec)] == []
    entry = (ROOT / 'evals' / 'variants' / 'no-pack' / 'SKILL.md').read_text(encoding='utf-8')
    assert 'guide_search' not in entry and 'style_search' not in entry and 'apply_style_plan' not in entry
    assert 'add_component' in entry and 'style_components' in entry


def test_each_b1a_run_gets_a_work_whose_media_are_in_its_own_workspace(material, tmp_path):
    """The harness copies the prepared state; setup re-creates the Work there so its sources are the copied files,
    which the grouped tools accept, and the prompt names the run's version."""
    root, initial = material
    materials = [
        {
            'id': 'm01',
            'initial_state': str(root / 'state'),
            'store': 'work.sqlite3',
            'brief': '做成能发的口播',
            'aspect': '16:9',
        }
    ]
    b1a.build(materials, tmp_path / 'b1a', ['python3', '-c', 'pass'], {'model': 'test'})
    manifest = b1a.harness.load_manifest(tmp_path / 'b1a' / 'manifest.json')
    record = b1a.harness.run_one(manifest, manifest['tasks'][0], manifest['arms'][0], 1, tmp_path / 'out')
    assert record['status'] == 'completed', (
        tmp_path / 'out' / 'runs' / 'e6-b1a-m01' / 'B1-A' / 'r1' / 'setup.txt'
    ).read_text()
    run_dir = tmp_path / 'out' / 'runs' / 'e6-b1a-m01' / 'B1-A' / 'r1'
    workdir = (run_dir / 'work').resolve()
    session = tool_groups.Session(workspace=workdir, holder='b1a-test')
    try:
        read = tool_groups.call(session, 'drilldown', 'work_read', {'full': True})
        sources = read['document']['plan']['sources']
        assert sources and all(workdir in Path(s['path']).parents for s in sources.values()), sources
        for source in sources.values():
            inspected = tool_groups.call(session, 'drilldown', 'media_inspect', {'path': source['path']})
            assert inspected.get('duration_s', inspected.get('duration')), inspected
    finally:
        session.close()
    binding = json.loads((run_dir / 'work-binding.json').read_text(encoding='utf-8'))
    assert binding['prepared_version'] == initial['head_version'] and binding['version'] == read['version']
    prompt = (run_dir / 'prompt.txt').read_text(encoding='utf-8')
    assert read['version'][:12] in prompt and initial['head_version'][:12] not in prompt
