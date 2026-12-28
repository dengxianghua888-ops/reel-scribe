"""Tool groups: every request they build equals the direct one, and a session holds hashes and versions."""

import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'runtime')]
import mcp_tools  # noqa: E402
import operations  # noqa: E402

GROUPS = json.loads((ROOT / 'registry/tool-groups.json').read_text(encoding='utf-8'))
TOOLS = mcp_tools.load_tools(ROOT, operations)
SHA = re.compile('[0-9a-f]{64}')
needs_ffmpeg = pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='needs FFmpeg')


def request_schema(name):
    return json.loads((ROOT / operations.find(name).request_schema).read_text(encoding='utf-8'))


def examples():
    for operation in operations.OPERATIONS:
        path = ROOT / f'contracts/schemas/examples/{operation.name}.examples.json'
        for index, row in enumerate(json.loads(path.read_text(encoding='utf-8'))['valid']):
            request = row.get('request', row)
            yield pytest.param(request, id=f'{operation.name}-{index}')


def tool_for(request):
    split = f'{request["operation"]}:{request.get("action")}'
    name = split if any(split in g['tools'] for g in GROUPS['groups'].values()) else request['operation']
    return next(t for t in TOOLS.values() if t.key == name)


# ---------------------------------------------------------------- the surface


def test_every_operation_and_action_belongs_to_exactly_one_tool():
    keys = [key for group in GROUPS['groups'].values() for key in group['tools']]
    assert len(keys) == len(set(keys)) == len(TOOLS)
    assert {key.partition(':')[0] for key in keys} == {o.name for o in operations.OPERATIONS}
    for operation in operations.OPERATIONS:
        branches = request_schema(operation.name).get('oneOf', [])
        actions = {mcp_tools._action_of(b) for b in branches} - {None}
        split = {key.partition(':')[2] for key in keys if key.startswith(operation.name + ':')}
        assert (operation.name in keys) != bool(split), operation.name
        if split:
            assert split == actions, operation.name


def test_specs_are_usable_by_every_supported_client():
    for tool in TOOLS.values():
        spec = tool.spec()
        assert re.fullmatch('[a-zA-Z0-9_-]{1,64}', spec['name'])
        schema = spec['inputSchema']
        assert schema['type'] == 'object' and not {'oneOf', 'anyOf', 'allOf'} & set(schema), spec['name']
        assert set(schema['required']) <= set(schema['properties'])
        used = set(re.findall(r'"#/\$defs/([a-z_0-9]+)"', json.dumps(schema)))
        assert used == set(schema.get('$defs', {})), spec['name']
        assert 10 <= len(GROUPS['groups'][tool.group]['tools'][tool.key]) <= 80 and '操作' not in spec['name']


def test_annotations_follow_the_manifest_and_are_only_ever_narrowed():
    hints = {name: tool.annotations() for name, tool in TOOLS.items()}
    assert hints['media_inspect']['readOnlyHint'] and not hints['frame_extract']['readOnlyHint']
    assert not hints['frame_extract']['destructiveHint'] and not hints['work_version_read']['destructiveHint']
    assert hints['work_version_commit']['destructiveHint'] and not hints['work_version_commit']['openWorldHint']
    for name, tool in TOOLS.items():
        assert set(tool.effects) <= set(tool.manifest.effects), name
        if 'paid-provider' in tool.manifest.effects:
            assert hints[name]['openWorldHint'] and hints[name]['destructiveHint'], name
    assert set(GROUPS['action_effects']) <= {t.key for t in TOOLS.values()}


def test_groups_open_by_name_by_tier_or_not_at_all():
    assert mcp_tools.open_groups(ROOT, None) == mcp_tools.open_groups(ROOT, ' ') == []
    assert mcp_tools.open_groups(ROOT, 'work, inspect') == ['inspect', 'work']
    assert mcp_tools.open_groups(ROOT, 'all') == list(GROUPS['groups'])
    knob = json.loads((ROOT / 'registry/harness-tiers.json').read_text(encoding='utf-8'))['knobs']['K1']
    assert knob['status'] == 'active' and (ROOT / knob['code']).is_file()
    for tier in mcp_tools.TIERS:
        assert set(mcp_tools.open_groups(ROOT, tier)) <= set(GROUPS['groups'])
    assert 'generate' not in mcp_tools.open_groups(ROOT, 'T2')
    with pytest.raises(mcp_tools.ToolError, match='TOOL_GROUP_UNKNOWN: magic'):
        mcp_tools.open_groups(ROOT, 'work,magic')


# ---------------------------------------------------------------- the same request as a direct one


class Known(mcp_tools.Session):
    """A session that has already seen the files and Works of one recorded request."""

    def __init__(self, request):
        self.work_root, self.recorded = Path('/work-root'), {}
        self.versions = {}
        self._learn(request)

    def _learn(self, node):
        if isinstance(node, dict):
            if isinstance(node.get('path'), str) and 'sha256' in node:
                self.recorded[self.path(node['path'])] = node['sha256']
            for name, value in node.items():
                pair = name.removesuffix('sha256') + 'path'
                if name.endswith('_sha256') and isinstance(node.get(pair), str):
                    self.recorded[self.path(node[pair])] = value
                self._learn(value)
            for field, store in mcp_tools.VERSIONS.items():
                if field in node and store in node:
                    self.versions[self.path(node[store])] = node[field]
            for field, names in mcp_tools.FINGERPRINTS.items():
                for name in names:
                    if field in node and name in node:
                        self.recorded[json.dumps(node[name], sort_keys=True)] = node[field]
        elif isinstance(node, list):
            for value in node:
                self._learn(value)

    def file_hash(self, path):
        return self.recorded.get(path)  # None: the recorded request left an optional hash out

    def version(self, store):
        return self.versions[store]

    def fingerprint(self, value):
        return self.recorded[json.dumps(value, sort_keys=True)]


def without_hashes(schema, node, defs):
    """Drop what the tool says may be omitted, the way a model would call it."""
    node = mcp_tools._resolve(node, defs)
    schema = mcp_tools._resolve(schema, defs)
    if isinstance(node, list):
        return [without_hashes(schema.get('items', {}), v, defs) for v in node]
    if not isinstance(node, dict):
        return node
    drop = {'sha256'} if mcp_tools._is_file_ref(schema) else set()
    props, extra = schema.get('properties', {}), schema.get('additionalProperties')
    fallback = extra if isinstance(extra, dict) else {}
    return {k: without_hashes(props.get(k, fallback), v, defs) for k, v in node.items() if k not in drop}


@pytest.mark.parametrize('request_', list(examples()))
def test_a_tool_call_becomes_the_recorded_direct_request(request_):
    jsonschema = pytest.importorskip('jsonschema')
    tool, session = tool_for(request_), Known(request_)
    omitted = {'operation'} | ({'action'} if tool.action else set()) | set(tool.hashes)
    omitted |= {f for f in (*mcp_tools.VERSIONS, *mcp_tools.FINGERPRINTS) if f in tool.properties}
    arguments = {k: without_hashes(tool.properties[k], v, tool.defs) for k, v in request_.items() if k not in omitted}
    call = {k: v for k, v in arguments.items()}
    if 'base_version' in tool.properties:
        call['base_version'] = request_['base_version']
    jsonschema.Draft202012Validator(tool.input_schema()).validate(call)
    before = copy.deepcopy(call)
    # home-relative paths are expanded here instead of in the runtime
    expected = json.loads(json.dumps(request_).replace('"~/', '"' + os.path.expanduser('~') + '/'))
    assert session.request(tool, call) == expected
    assert call == before


def test_a_call_the_schema_would_refuse_is_refused_before_anything_runs():
    session = Known({})
    with pytest.raises(mcp_tools.ToolError, match='TOOL_ARGUMENT_UNKNOWN: sorce; known: source'):
        session.request(TOOLS['media_inspect'], {'sorce': {'path': 'a.mp4'}})
    with pytest.raises(mcp_tools.ToolError, match='TOOL_ARGUMENT_REQUIRED: source'):
        session.request(TOOLS['media_inspect'], {})
    with pytest.raises(mcp_tools.ToolError, match='TOOL_ARGUMENT_REQUIRED: work or document'):
        session.request(TOOLS['caption_coverage_check'], {'requirements': []})
    with pytest.raises(mcp_tools.ToolError, match='PATH_OUTSIDE_WORK_ROOT'):
        session.path('../elsewhere.mp4')


def test_a_relative_path_means_the_same_file_with_and_without_its_hash():
    session = Known({'path': 'clip.mp4', 'sha256': 'a' * 64})
    whole = {'path': '/work-root/clip.mp4', 'sha256': 'a' * 64}
    for ref in ({'path': 'clip.mp4'}, {'path': 'clip.mp4', 'sha256': 'a' * 64}, whole):
        document = {'plan': {'sources': {'a': ref}}}
        made = session.request(
            TOOLS['work_version_init'], {'store': 's', 'work_id': 'w', 'document': document, 'message': 'm'}
        )
        assert made['document'] == {'plan': {'sources': {'a': whole}}}
        assert session.request(TOOLS['media_inspect'], {'source': ref})['source'] == whole
    wrong = {'path': 'clip.mp4', 'sha256': 'b' * 64}  # kept as given, for the runtime to refuse
    assert session._fill_untyped(wrong) == {'path': '/work-root/clip.mp4', 'sha256': 'b' * 64}
    assert session._fill_untyped({'path': 'clip.mp4', 'note': 'x'}) == {'path': 'clip.mp4', 'note': 'x'}
    with pytest.raises(mcp_tools.ToolError, match='PATH_OUTSIDE_WORK_ROOT'):
        session._fill_untyped({'path': '../clip.mp4', 'sha256': 'a' * 64})


def test_a_request_with_several_forms_names_what_each_one_needs():
    ledger, lut = TOOLS['generation_task'], TOOLS['color_lut_apply']
    assert ledger.missing({'action': 'submit'}) and not ledger.missing(
        {'action': 'task-read', 'store': 's', 'task_id': 't'}
    )
    assert ledger.missing({'action': 'guess', 'store': 's'}).startswith('action is one of budget-create,')
    assert lut.required == ['source'] or 'source' in lut.missing({})
    assert ' or ' in lut.missing({f: 1 for f in lut.required}) and '必填参数有几种写法' in lut.text()


def test_describe_gives_the_full_format_and_real_examples():
    row = mcp_tools.describe(ROOT, TOOLS, {'name': 'work_version_commit'})
    assert row['contract'] == 'contracts/work-contract.md' and (ROOT / row['direct_request_schema']).is_file()
    assert all(r['action'] == 'commit' for r in row['direct_request_examples'])
    with pytest.raises(mcp_tools.ToolError, match='TOOL_UNKNOWN'):
        mcp_tools.describe(ROOT, TOOLS, {'name': 'work.commit'})


# ---------------------------------------------------------------- over the wire


class Client:
    """A line-by-line MCP client: one server process, one session."""

    def __init__(self, work_root, **env):
        clean = {k: v for k, v in os.environ.items() if not k.startswith('EDITING_') and k != 'DEEPSEEK_API_KEY'}
        clean.update(env, EDITING_SKILL_WORK_ROOT=str(work_root), PYTHONDONTWRITEBYTECODE='1')
        self.process = subprocess.Popen(
            [sys.executable, str(ROOT / 'scripts/mcp_server.py')],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=clean,
        )
        self.count = 0

    def ask(self, method, params=None):
        self.count += 1
        row = {'jsonrpc': '2.0', 'id': self.count, 'method': method, 'params': params or {}}
        self.process.stdin.write(json.dumps(row) + '\n')
        self.process.stdin.flush()
        reply = json.loads(self.process.stdout.readline())
        assert reply['id'] == self.count
        return reply['result']

    def call(self, name, arguments):
        result = self.ask('tools/call', {'name': name, 'arguments': arguments})
        assert json.loads(result['content'][0]['text']) == result['structuredContent']
        assert result['isError'] == (result['structuredContent'].get('status') == 'FAILED')
        return result['structuredContent']

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.stdin.close()
        self.process.wait(timeout=20)
        self.process.stdout.close()


def test_the_server_offers_three_tools_until_groups_are_opened(tmp_path):
    with Client(tmp_path, EDITING_SKILL_TOOL_EXPOSURE='atomic') as client:
        names = [t['name'] for t in client.ask('tools/list')['tools']]
        assert names == ['diagnose_installation', 'list_skills', 'run_operation']
        assert 'instructions' not in client.ask('initialize', {'protocolVersion': '2025-11-25'})
    with Client(tmp_path, EDITING_MCP_GROUPS='T3') as client:
        tools = {t['name']: t for t in client.ask('tools/list')['tools']}
        assert 'describe_tool' in tools and 'work_version_commit' in tools and 'work_render' not in tools
        assert tools['work_version_commit']['_meta'] == {'editing/group': 'work'}
        assert client.call('describe_tool', {'name': 'work_render'})['group'] == 'render'
        refused = client.call('media_inspect', {'source': {'path': 'missing.mp4'}})
        assert refused['error']['code'] == 'SOURCE_NOT_FOUND' and refused['run_id'] is None
        assert client.ask('tools/call', {'name': 'work_render', 'arguments': {}})['isError']
    assert list(tmp_path.iterdir()) == []


def synthesize(path, colour):
    subprocess.run(
        ['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'color={colour}:s=160x90:r=25:d=3']
        + ['-f', 'lavfi', '-i', 'sine=440:r=48000:d=3', '-shortest', '-c:v', 'libx264', '-pix_fmt', 'yuv420p']
        + ['-c:a', 'aac', str(path)],
        check=True,
    )


# ---------------------------------------------------------------- what nobody told the model


def test_how_a_picture_is_read_is_spelled_out_and_not_left_to_a_guess():
    found = {}
    for tool in TOOLS.values():
        schema = tool.input_schema()
        for name in ('input_color', 'input', 'reference', 'target'):
            node = mcp_tools._resolve(schema['properties'].get(name, {}), schema.get('$defs', {}))
            if name in ('input_color', 'input') and node:
                assert 'enum' in node or node['required'] == list(node['properties']), (tool.name, name)
                found[tool.name] = node
            elif tool.name == 'color_reference_fit' and node:
                assert set(node['required']) == {'source', 'input_color', 'frames'}
    checked = {'color_lut_apply', 'color_profile_scan', 'color_consistency_check', 'film_texture_apply'}
    assert checked | {'color_input_transform'} == {
        n for n, node in found.items() if 'basis' in node.get('properties', {})
    }
    assert all('only when the user said' in found[name]['description'] for name in checked)
    assert 'ask' in found['color_log_transform']['description']


def test_every_color_refusal_that_a_declaration_would_silence_says_to_ask():
    text = ''.join(p.read_text(encoding='utf-8') for p in (ROOT / 'runtime').glob('*.py'))
    codes = set(re.findall(r"'([A-Z_]*COLOR[A-Z_]*_METADATA_REQUIRED)", text))
    assert len(codes) == 4 and all('先问用户' in mcp_tools.HINTS[code] for code in codes)


GRADED = {'color': {'inputs': {'a': {'space': 'bt709-sdr', 'range': 'limited', 'basis': 'caller-declared'}}}}
CHECKED = {'color': {'inputs': {'a': {'space': 'bt709-sdr', 'range': 'limited', 'basis': 'verified-metadata'}}}}


@pytest.mark.parametrize(
    'key, arguments, current, named',
    [
        ('color-lut-apply', {'input_color': GRADED['color']['inputs']['a']}, None, ['input_color']),
        ('color-lut-apply', {'input_color': CHECKED['color']['inputs']['a']}, None, []),
        (
            'color-reference-fit',
            {'target': {'input_color': GRADED['color']['inputs']['a']}},
            None,
            ['target.input_color'],
        ),
        ('color-log-transform', {'input': {'colorspace': 'Apple Log'}}, None, ['input']),
        ('color-input-transform', {'input': {'transfer': 'pq', 'basis': 'verified-metadata'}}, None, []),
        ('timeline-revise', {'candidate': GRADED}, CHECKED, ['candidate.color.inputs.a']),
        ('timeline-revise', {'candidate': GRADED, 'document': GRADED}, GRADED, []),  # said before, not now
        ('work-version:init', {'document': GRADED, 'author': 'agent'}, GRADED, ['document.color.inputs.a']),
        ('work-version:commit', {'author': 'human', 'message': 'm'}, None, ['author']),
        ('work-version:set-protection', {'change_basis': 'the user agreed'}, None, ['change_basis']),
        ('media-inspect', {'source': {'path': 'a.mp4'}}, None, []),
    ],
)
def test_a_result_names_what_only_the_caller_vouches_for(key, arguments, current, named):
    said = mcp_tools.taken_on_trust(key, arguments, current)
    assert said.get('taken_on_trust', {}).get('arguments', []) == named and bool(said) == bool(named)


@needs_ffmpeg
def test_made_up_files_and_colors_are_sent_back_to_the_user(tmp_path):
    work_root = tmp_path / 'runs'
    work_root.mkdir()
    synthesize(work_root / 'a.mp4', 'red')  # carries no color tags
    source = {'path': 'a.mp4'}
    speech = {'source': source, 'audio_stream': 1, 'start': 0, 'end': 1, 'language': 'zh', 'beam_size': 5}
    speech |= {'vad_filter': False, 'condition_on_previous_text': False, 'cpu_threads': 2}
    speech |= {name: {'path': f'/w/{name}.json'} for name in ('model_lock', 'environment_lock')}
    segments = [{'id': 's', 'start_frame': 0, 'end_frame': 20}]
    check = {'reference': source, 'candidate': source, 'segments': segments, 'samples_per_segment': 2}
    color = {'space': 'bt709-sdr', 'range': 'limited'}
    with Client(work_root, EDITING_MCP_GROUPS='all') as client:
        refused = client.call('speech_transcribe_local', speech)
        assert refused['run_id'] is None and '问清' in refused['error']['hint']
        assert refused['error']['message'] == (
            'SOURCE_NOT_FOUND: model_lock = /w/model_lock.json; environment_lock = /w/environment_lock.json'
        )
        untagged = {**check, 'input_color': {**color, 'basis': 'verified-metadata'}}
        refused = client.call('color_consistency_check', untagged)
        assert refused['error']['code'] == 'COLOR_PROFILE_METADATA_REQUIRED' and '先问用户' in refused['error']['hint']
        assert 'taken_on_trust' not in refused
        declared = {**check, 'input_color': {**color, 'basis': 'caller-declared'}}
        done = client.call('color_consistency_check', declared)
        assert done['status'] == 'SUCCEEDED' and done['taken_on_trust']['arguments'] == ['input_color']
        direct = {'operation': 'color-consistency-check', **declared}
        whole = {'path': str(work_root / 'a.mp4'), 'sha256': done['result']['reference']['sha256']}
        direct |= {'reference': whole, 'candidate': whole}
        done = client.call('run_operation', {'request': direct, 'work_dir': str(work_root / 'direct')})
        assert done['status'] == 'SUCCEEDED' and done['taken_on_trust']['arguments'] == ['input_color']


@needs_ffmpeg
def test_a_revision_without_a_single_hash_from_the_model(tmp_path):
    work_root, media = tmp_path / 'runs', tmp_path / 'media'
    work_root.mkdir()
    media.mkdir()
    synthesize(media / 'a.mp4', 'red')
    store = str(tmp_path / 'work.sqlite')
    with Client(work_root, EDITING_MCP_GROUPS='all') as client, Client(work_root, EDITING_MCP_GROUPS='work') as other:
        assert client.call('media_inspect', {'source': {'path': str(media / 'a.mp4')}})['status'] == 'SUCCEEDED'
        clip = {'id': 'one', 'source_id': 'a', 'start': 0, 'end': 2, 'gain_db': 0}
        output = {'fps': '25', 'width': 160, 'height': 90, 'fit': 'contain', 'allow_source_reuse': False}
        plan = {'schema': 'execution-plan/1', 'sources': {'a': {'path': str(media / 'a.mp4')}}}
        document = {
            'schema': 'work-document/1',
            'plan': {**plan, **output, 'clips': [clip]},
            'captions': {},
            'caption_style': None,
            'audio_tracks': {},
            'style_bindings': {},
            'notes': {},
        }
        made = client.call('work_version_init', {'store': store, 'work_id': 'w', 'document': document, 'message': 'm'})
        assert made['status'] == 'SUCCEEDED', made['error']

        unread = other.call('timeline_revise', {'work': store, 'candidate': document, 'scope': {}})
        assert unread['error']['code'] == 'WORK_NOT_READ' and 'work_version_read' in unread['error']['hint']
        assert other.call('work_version_read', {'store': store})['result']['sequence'] == 1

        louder = copy.deepcopy(document)
        louder['plan']['clips'][0]['gain_db'] = -3
        empty = ('source_ids', 'caption_ids', 'audio_ids', 'style_keys', 'note_keys', 'output_fields')
        scope = {'clip_ids': ['one'], **{k: [] for k in empty}, 'caption_style': False}
        scope.update(freeze_positions=[], freeze_duration=True)
        revised = client.call('timeline_revise', {'work': store, 'candidate': louder, 'scope': scope})
        assert revised['status'] == 'SUCCEEDED', revised['error']
        candidate = next(o['path'] for o in revised['outputs'] if o['path'].endswith('candidate.json'))
        assert not candidate.startswith('/')
        commit = {'store': store, 'candidate': {'path': candidate}, 'message': '压低 3 dB'}

        (work_root / candidate).write_text('{}', encoding='utf-8')
        changed = client.call('work_version_commit', commit)
        assert changed['error']['code'] == 'SOURCE_CHANGED_SINCE_LAST_USE'
        revised = client.call('timeline_revise', {'work': store, 'candidate': louder, 'scope': scope})
        commit['candidate']['path'] = next(o['path'] for o in revised['outputs'] if 'candidate' in o['path'])
        done = client.call('work_version_commit', commit)
        assert done['status'] == 'SUCCEEDED' and done['result']['sequence'] == 2

        # the other session still holds version 1: its write is a conflict, not a silent overwrite
        stale = other.call('work_version_commit', commit)
        assert stale['error']['code'] == 'WORK_VERSION_CONFLICT' and '重新读取' in stale['error']['hint']
        stale = other.call('timeline_revise', {'work': store, 'candidate': louder, 'scope': scope})
        assert stale['error']['code'] == 'WORK_VERSION_CONFLICT'

        film = client.call('work_render', {'store': store})
        assert film['status'] == 'SUCCEEDED', film['error']
        path = next(o['path'] for o in film['outputs'] if o['path'].endswith('.mp4'))
        assert client.call('media_inspect', {'source': {'path': path}})['status'] == 'SUCCEEDED'
        stored = client.call('work_version_read', {'store': store})['result']['document']['plan']['sources']['a']
        assert SHA.fullmatch(stored['sha256'])
    for folder in work_root.iterdir():
        assert json.loads((folder / 'receipt.json').read_text(encoding='utf-8'))['status'] in ('SUCCEEDED', 'FAILED')
