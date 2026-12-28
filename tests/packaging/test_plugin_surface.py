"""R1.6: the plugin description matches the registry and the default tool surface, and the v2
activation is checked and rehearsed before M1.

The default surface comes from contracts/tool-surface.json (atomic until M1). The activation
plan is validated in memory against this repository and then applied to a copy of the files it
touches; a second activation is refused.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import activate_v2  # noqa: E402
import check_plugin_surface  # noqa: E402


def test_plugin_description_matches_registry_and_default_surface():
    assert check_plugin_surface.check() == []


def test_the_check_catches_drift():
    plugin = json.loads((ROOT / '.codex-plugin' / 'plugin.json').read_text(encoding='utf-8'))
    stale = json.loads(json.dumps(plugin, ensure_ascii=False).replace('51 个原子操作', '52 个原子操作'))
    assert any('52 atomic' in p for p in check_plugin_surface.check(plugin=stale, readmes=False))
    named = json.loads(json.dumps(plugin, ensure_ascii=False))
    named['interface']['longDescription'] += '另可调用 run_everything。'
    assert any('run_everything' in p for p in check_plugin_surface.check(plugin=named, readmes=False))
    v2 = json.loads((ROOT / 'skills-v2' / 'activation.json').read_text(encoding='utf-8'))['plugin']['longDescription']
    plugin['interface']['longDescription'] = v2.replace('19 个工具', '25 个工具')
    assert any('25 tools' in p for p in check_plugin_surface.check(plugin=plugin, tier='drilldown', readmes=False))


def test_readme_maturity_and_scenario_status_follow_the_registry_and_chapter_03():
    zh = (ROOT / 'README.md').read_text(encoding='utf-8')
    en = (ROOT / 'README.en.md').read_text(encoding='utf-8')
    rows = check_plugin_surface.scenario_problems(
        'README.md', zh, check_plugin_surface.counts(ROOT)['complex_ids'], check_plugin_surface.scenario_status(ROOT)
    )
    assert rows == [], 'all 17 workflows appear once with their chapter 03 status'

    def problems(**texts):
        return check_plugin_surface.check(readme_texts={'README.md': zh, 'README.en.md': en, **texts})

    assert any(
        'says 44 synthetic-tested' in p
        for p in problems(**{'README.md': zh.replace('43 个在注册表中标为', '44 个在注册表中标为')})
    )
    assert any(
        'says 9 experimental' in p
        for p in problems(**{'README.en.md': en.replace('8 are still experimental', '9 are still experimental')})
    )
    row = next(line for line in zh.splitlines() if '](workflows/raven-localization/SKILL.md)' in line)
    assert row.endswith('| 暂停投入 |')
    promoted = zh.replace(row, row.replace('| 暂停投入 |', '| 阶段 1 主线 |'))
    assert any('raven-localization is marked "阶段 1 主线"' in p for p in problems(**{'README.md': promoted}))
    dropped = '\n'.join(line for line in en.splitlines() if '](workflows/raven-localization/SKILL.md)' not in line)
    assert any('leaves out raven-localization' in p for p in problems(**{'README.en.md': dropped}))


def test_every_synthetic_tested_operation_is_named_by_a_test(tmp_path):
    assert check_plugin_surface.untested_operations(ROOT) == []
    (tmp_path / 'registry').mkdir()
    (tmp_path / 'tests').mkdir()
    rows = [
        {'id': 'audio-extract', 'layer': 'atomic', 'status': 'local-synthetic-tested'},
        {'id': 'frame-extract', 'layer': 'atomic', 'status': 'local-synthetic-tested'},
        {'id': 'speech-transcribe-local', 'layer': 'atomic', 'status': 'experimental'},
    ]
    (tmp_path / 'registry' / 'skills.json').write_text(json.dumps({'entries': rows}), encoding='utf-8')
    (tmp_path / 'tests' / 'test_x.py').write_text(
        "run({'operation': 'audio-extract'})  # frame-extract only in prose\n", encoding='utf-8'
    )
    assert check_plugin_surface.untested_operations(tmp_path) == ['frame-extract']
    shutil.rmtree(tmp_path / 'tests')
    assert check_plugin_surface.untested_operations(tmp_path) == [], 'packaged copies carry no tests'


def test_server_uses_the_configured_default_without_the_variable():
    default = json.loads((ROOT / 'contracts' / 'tool-surface.json').read_text(encoding='utf-8'))['default_exposure']
    env = {k: v for k, v in os.environ.items() if not k.startswith('EDITING_')}
    result = subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'mcp_server.py')],
        text=True,
        capture_output=True,
        input=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}) + '\n',
        env=env,
        timeout=60,
        check=True,
    )
    names = [t['name'] for t in json.loads(result.stdout.splitlines()[0])['result']['tools']]
    assert names == check_plugin_surface.surface(ROOT, default)


def _activated():
    return json.loads((ROOT / 'contracts' / 'tool-surface.json').read_text(encoding='utf-8')).get('v2_activated', False)


def test_activation_plan_is_valid_and_touches_only_the_listed_files():
    if _activated():  # after M1 the invariant is that it cannot run twice
        try:
            activate_v2.plan()
            raise AssertionError('a second activation must be refused')
        except activate_v2.ActivationError as exc:
            assert str(exc).startswith('ALREADY_ACTIVATED')
        return
    writes = activate_v2.plan()
    assert activate_v2.validate(writes) == []
    assert sorted(writes) == [
        '.codex-plugin/plugin.json',
        'contracts/tool-surface.json',
        'evals/variants/cards-v1/raven-local-revision/SKILL.md',
        'evals/variants/cards-v1/raven-speech-edit/SKILL.md',
        'evals/variants/entry-long-router/SKILL.md',
        'skills/editing-skill-library/SKILL.md',
        'workflows/raven-local-revision/SKILL.md',
        'workflows/raven-speech-edit/SKILL.md',
    ]
    assert json.loads(writes['contracts/tool-surface.json'])['default_exposure'] == 'drilldown'
    # The archived long-router entry keeps working from its new folder.
    assert '](../../../registry/router.md)' in writes['evals/variants/entry-long-router/SKILL.md']
    assert '](../../contracts/work-contract.md)' in writes['workflows/raven-speech-edit/SKILL.md']


def test_a_file_changed_after_its_v2_text_was_written_is_not_silently_replaced(tmp_path):
    manifest = json.loads((ROOT / 'skills-v2/activation.json').read_text(encoding='utf-8'))
    replaced = [item['from'] for item in manifest['archive']]
    assert sorted(manifest['written_against']) == sorted(replaced)
    source = {item['from']: item['to'] if _activated() else item['from'] for item in manifest['archive']}
    for rel in ['skills-v2/activation.json', *replaced]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / source.get(rel, rel), tmp_path / rel)
    if not _activated():
        assert activate_v2.changed_since_v2(tmp_path) == []
    with (tmp_path / replaced[1]).open('a', encoding='utf-8') as handle:
        handle.write('一条新规则。\n')
    assert replaced[1] in activate_v2.changed_since_v2(tmp_path)


def test_applying_rebuilds_the_index_that_holds_the_replaced_titles(tmp_path, capsys):
    if _activated():
        return
    keep = {'.md', '.json', '.py'}
    for name in (
        'atomic',
        'contracts',
        'harness',
        'registry',
        'runtime',
        'scripts',
        'skills',
        'skills-v2',
        'workflows',
    ):
        for path in (ROOT / name).rglob('*'):
            if path.is_file() and path.suffix in keep and 'raven-film-recap/' not in path.as_posix():
                (tmp_path / path.relative_to(ROOT)).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, tmp_path / path.relative_to(ROOT))
    for rel in ('.codex-plugin/plugin.json', 'workflows/raven-film-recap/SKILL.md'):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    before = (tmp_path / activate_v2.INDEX).read_text(encoding='utf-8')
    assert activate_v2.INDEX in activate_v2.apply(activate_v2.plan(tmp_path), tmp_path)
    assert capsys.readouterr().out == ''  # the command prints one JSON report and nothing else
    after = json.loads((tmp_path / activate_v2.INDEX).read_text(encoding='utf-8'))
    titles = {row['id']: row['title'] for row in after['entries']}
    assert '场景卡 v2' in titles['raven-speech-edit'] and '场景卡 v2' not in before


def test_rewrite_links_keeps_urls_and_anchors():
    text = '[a](../x.md#part) [b](https://example.org/y) [c](#local)'
    moved = activate_v2.rewrite_links(text, 'skills-v2/cards/w/SKILL.md', 'workflows/w/SKILL.md')
    assert moved == '[a](../../skills-v2/cards/x.md#part) [b](https://example.org/y) [c](#local)'


def test_apply_writes_the_plan_once(tmp_path):
    if _activated():
        return  # covered by the invariant above
    writes = activate_v2.plan()
    for rel in [
        'skills-v2/activation.json',
        'contracts/tool-surface.json',
        '.codex-plugin/plugin.json',
        'skills/editing-skill-library/SKILL.md',
        'skills-v2/editing-skill-library/SKILL.md',
        'workflows/raven-speech-edit/SKILL.md',
        'workflows/raven-local-revision/SKILL.md',
        'skills-v2/cards/raven-speech-edit/SKILL.md',
        'skills-v2/cards/raven-local-revision/SKILL.md',
    ]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    assert activate_v2.apply(writes, tmp_path) == sorted(writes)
    for rel, text in writes.items():
        assert (tmp_path / rel).read_text(encoding='utf-8') == text
    try:
        activate_v2.plan(tmp_path)
        raise AssertionError('a second activation must be refused')
    except activate_v2.ActivationError as exc:
        assert str(exc).startswith('ALREADY_ACTIVATED')
