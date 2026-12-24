"""Tool groups for the MCP server: one tool per runtime operation, or per action of one.

Everything comes from three declarations: the operation manifest (``runtime/operations.py``) gives the
operation and its effects, ``contracts/schemas/requests`` its arguments, and ``registry/tool-groups.json``
the grouping, the description and the actions that get a tool of their own. A tool runs exactly the
request it stands for; there is no second implementation here.

What the runtime can know, the model does not have to carry. The server keeps, for this session, the
bytes of every file it has seen and the version of every Work it has read:

- a file is named by its path (absolute, or relative to the work root) and hashed here; when its bytes
  changed since it was last seen, the call is refused once and says so;
- a change to a Work is bound to the version this session read, never to whatever is current, so a
  concurrent edit is still a conflict;
- the run directory is chosen here, and results name files relative to the work root.

What nobody told the model, it should ask for and not make up. A call that names files that do not exist lists
all of them and says to ask, and a result lists the arguments that nothing but the caller's word supports.
"""

import copy
import json
import os
from pathlib import Path

GROUPS_ENV = 'EDITING_MCP_GROUPS'
TIERS = ('T1', 'T2', 'T3')
GROUPS_FILE = 'registry/tool-groups.json'
TIERS_FILE = 'registry/harness-tiers.json'
DESCRIBE = 'describe_tool'
# hash field -> the inline objects it can be the fingerprint of, first one present wins
FINGERPRINTS = {
    'expected_document_sha256': ('document',),
    'expected_candidate_sha256': ('candidate',),
    'expected_recipe_sha256': ('recipe',),
    'expected_revision': ('plan', 'transcript', 'master', 'document'),
}
VERSIONS = {'expected_version': 'store', 'expected_parent_version': 'parent_store'}
PATH_NOTE = '绝对路径，或相对于工作根目录的路径（之前结果里 outputs 给出的写法）。没人给过就先问，不要编。'
SHA_NOTE = '可省略：由本服务计算，并核对文件自上次见到以来没有变过。'
OBJECT_NOTE = '完整内容。其中引用文件时可以只写 {"path": …}，哈希由本服务补上。'
RUN_FILES = ('request.json', 'receipt.json')
# arguments the runtime has no way to check: tool key -> field, and fields that are so in every tool
ON_TRUST = {'color-log-transform': 'input', 'still-image-render': 'input_color'}
ON_TRUST_ANYWHERE = ('change_basis', 'clock_evidence', 'marker_evidence')
ON_TRUST_NOTE = '这些参数以你写的为准，程序没有逐项核实。用户没有说过的，答复时写明是你的假设，并请用户确认。'

OUTPUT_SCHEMA = {
    'type': 'object',
    'properties': {
        'status': {'type': 'string', 'enum': ['SUCCEEDED', 'FAILED']},
        'operation': {'type': 'string'},
        'run_id': {'type': ['string', 'null']},
        'result': {'type': ['object', 'null'], 'description': '操作自己的结果；字段见该操作的合同。'},
        'outputs': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {'path': {'type': 'string'}, 'bytes': {'type': 'integer'}},
                'required': ['path', 'bytes'],
            },
        },
        'error': {
            'type': ['object', 'null'],
            'properties': {'code': {'type': 'string'}, 'message': {'type': 'string'}, 'hint': {'type': 'string'}},
            'required': ['code', 'message'],
        },
        'taken_on_trust': {'type': 'object'},  # only when there are such arguments
        'limit': {'type': 'string'},
    },
    'required': ['status', 'operation', 'run_id', 'result', 'outputs', 'error', 'limit'],
}
LIMIT = '只说明本次执行的结果；画面、声音与内容是否合适仍要读回作品来判断。'
ASK_FOR_COLOR = '素材没有写明自己的色彩。先问用户这段素材是怎么拍的或怎么导出的；用户说了，才能写 caller-declared。'
HINTS = {
    'SOURCE_NOT_FOUND': '文件不存在。路径只能来自用户的话或之前结果的 outputs。用户给过的就如实说找不到；没人给过的，一次问清缺哪几个文件。不要换个路径再试。',
    'COLOR_METADATA_REQUIRED': ASK_FOR_COLOR,
    'COLOR_PROFILE_METADATA_REQUIRED': ASK_FOR_COLOR,
    'COLOR_INPUT_METADATA_REQUIRED': ASK_FOR_COLOR,
    'WORK_COLOR_METADATA_REQUIRED': ASK_FOR_COLOR,
    'WORK_NOT_READ': '先用 work_version_read 读取这个作品。',
    'WORK_VERSION_CONFLICT': '作品在读取之后变过。重新读取，确认别人的改动，再在新版本上重做这次修改。',
    'CANDIDATE_BASE_CONFLICT': '候选是基于旧版本做的。重新读取作品，用 timeline_revise 在新版本上重做候选。',
    'SOURCE_CHANGED_SINCE_LAST_USE': '文件内容和上次见到时不同。确认这是预期的变化后，再调用一次即可使用新内容。',
    'WORK_ROOT_REQUIRED': '由部署者设置 EDITING_SKILL_WORK_ROOT。',
}


class ToolError(ValueError):
    """Refused before the runtime was called: ``CODE: detail``."""


def fail(code, detail=''):
    raise ToolError(code + (': ' + detail if detail else ''))


def _read(root, relative):
    return json.loads((Path(root) / relative).read_text(encoding='utf-8'))


# ---------------------------------------------------------------- which groups are open


def open_groups(root, value):
    """Groups named by the switch: ``""`` (none), a tier (its K1 default), ``all`` or a comma list."""
    value = (value or '').strip()
    if not value:
        return []
    known = list(_read(root, GROUPS_FILE)['groups'])
    if value == 'all':
        return known
    if value in TIERS:
        return _read(root, TIERS_FILE)['knobs']['K1'][value]['groups']
    names = [part.strip() for part in value.split(',') if part.strip()]
    unknown = sorted(set(names) - set(known))
    if unknown:
        fail('TOOL_GROUP_UNKNOWN', ','.join(unknown) + '; known: ' + ','.join(known))
    return [name for name in known if name in names]


# ---------------------------------------------------------------- schemas


def _resolve(node, defs):
    while isinstance(node, dict) and '$ref' in node:
        node = defs[node['$ref'].rsplit('/', 1)[-1]]
    return node


def _is_file_ref(node):
    """An object that names one file by path and hash, the hash required or not."""
    return (
        isinstance(node, dict)
        and {'path', 'sha256'} <= set(node.get('properties', ()))
        and 'path' in node.get('required', ())
    )


def _action_of(branch):
    return branch.get('properties', {}).get('action', {}).get('const')


def request_shape(schema, action):
    """Properties and required fields of one action, or of all branches of the request together."""
    branches = schema.get('oneOf')
    if not branches:
        return dict(schema['properties']), list(schema['required']), None
    if action is not None:
        chosen = next(b for b in branches if _action_of(b) == action)
        return dict(chosen['properties']), list(chosen['required']), None
    shared, merged, variants = schema.get('required', []), {}, []
    branches = [
        {
            'properties': {**schema.get('properties', {}), **branch.get('properties', {})},
            'required': list(dict.fromkeys([*shared, *branch.get('required', [])])),
        }
        for branch in branches
    ]
    for branch in branches:
        for name, node in branch['properties'].items():
            seen = merged.setdefault(name, [])
            if node not in seen:
                seen.append(node)
        variants.append((_action_of(branch), [f for f in branch['required'] if f not in ('operation', 'action')]))
    required = [f for f in branches[0]['required'] if all(f in b['required'] for b in branches)]
    properties = {name: nodes[0] if len(nodes) == 1 else {'anyOf': nodes} for name, nodes in merged.items()}
    if 'action' in properties:
        properties['action'] = {'enum': [name for name, _ in variants]}
    return properties, required, variants


def _loosen(node):
    """The model-facing form of a schema node: hashes optional, paths may be relative to the work root."""
    if isinstance(node, list):
        return [_loosen(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _loosen(value) for key, value in node.items()}
    if out.get('type') == 'string' and out.get('pattern') == '^[/~]':
        out = {'type': 'string', 'description': PATH_NOTE}
    if _is_file_ref(node):
        out['required'] = [name for name in node['required'] if name != 'sha256']
        out['properties']['sha256'] = {'type': 'string', 'description': SHA_NOTE}
        out.pop('description', None)
    return out


def _used_defs(node, defs, found):
    if isinstance(node, dict):
        name = node['$ref'].rsplit('/', 1)[-1] if '$ref' in node else None
        if name and name not in found:
            found[name] = _loosen(defs[name])
            _used_defs(found[name], defs, found)
        for value in node.values():
            _used_defs(value, defs, found)
    elif isinstance(node, list):
        for value in node:
            _used_defs(value, defs, found)
    return found


def _paired_hashes(properties):
    """``body_sha256`` -> ``body_path``: a hash that names a file given by the field next to it."""
    found = {name: name.removesuffix('sha256') + 'path' for name in properties if name.endswith('_sha256')}
    return {name: path for name, path in found.items() if path in properties}


class Tool:
    """One operation (or one of its actions) as the model sees it."""

    def __init__(self, root, group, key, description, operation, effects):
        self.group, self.key, self.description = group, key, description
        self.operation, _, self.action = key.partition(':')
        self.action = self.action or None
        self.manifest, self.effects = operation, tuple(effects)
        self.name = key.replace(':', '_').replace('-', '_')
        self.request_schema = _read(root, operation.request_schema)
        self.defs = self.request_schema.get('$defs', {})
        self.properties, required, self.variants = request_shape(self.request_schema, self.action)
        self.properties.pop('operation')
        if self.action:
            self.properties.pop('action')
        self.inline = next((n for n in ('document', 'plan') if n in required), None) if self._binds_inline() else None
        self.hashes = _paired_hashes(self.properties)
        filled = set(FINGERPRINTS) | set(VERSIONS) | set(self.hashes) | {'author', 'operation', self.inline}
        if self.inline:
            filled.add('base_version')
        self.required = [f for f in required if f not in filled and f in self.properties]
        self.forms = [(action, [f for f in fields if f not in filled]) for action, fields in self.variants or ()]

    def _binds_inline(self):
        """A request that carries a whole Work document with its hash can take the Work instead."""
        hashes = {'document': 'expected_document_sha256', 'plan': 'expected_revision'}
        return any(name in self.properties and field in self.properties for name, field in hashes.items())

    def fields(self, action):
        """The fields a call may carry; with an ``action`` argument, those of that action only."""
        branches = self.request_schema.get('oneOf', []) if self.variants else []
        chosen = next((b for b in branches if action and _action_of(b) == action), None)
        return set(chosen['properties']) if chosen else set(self.properties)

    def input_schema(self):
        properties = {name: _loosen(node) for name, node in self.properties.items()}
        for name in set(FINGERPRINTS) & set(properties):
            properties[name] = {'type': 'string', 'description': '可省略：由本服务从对应内容计算。'}
        for name in self.hashes:
            properties[name] = {'type': 'string', 'description': SHA_NOTE}
        for name in set(VERSIONS) & set(properties):
            properties[name] = {'type': 'string', 'description': '可省略：使用本会话读到的版本。'}
        if 'author' in properties:
            properties['author'] = {
                'enum': ['agent', 'human'],
                'description': '默认 agent；human 只用于用户亲手做的改动。',
            }
        for name in {'document', 'candidate', 'plan'} & set(properties):
            if properties[name].get('type') == 'object' and 'properties' not in properties[name]:
                properties[name] = {'type': 'object', 'description': OBJECT_NOTE}
        if self.inline:
            properties['work'] = {
                'type': 'string',
                'description': f'作品库路径。给出后可省略 {self.inline}，由本服务取本会话读到的那一版。' + PATH_NOTE,
            }
            if 'base_version' in properties:
                properties['base_version'] = {'type': 'string', 'description': '可省略：给出 work 时自动填写。'}
        out = {'type': 'object', 'properties': properties, 'required': self.required, 'additionalProperties': False}
        defs = _used_defs(properties, self.defs, {})
        return {**out, '$defs': defs} if defs else out

    def annotations(self):
        paid, store = 'paid-provider' in self.effects, 'writes-store' in self.effects
        quiet = self.effects == ('read-only',)
        return {
            'readOnlyHint': quiet,
            'destructiveHint': paid or store,
            'idempotentHint': quiet,
            'openWorldHint': paid,
        }

    def missing(self, arguments):
        """The arguments still needed, or ``""``; a request with several forms needs one of them."""
        lacking = [name for name in self.required if name not in arguments]
        if lacking or not self.variants:
            return ','.join(lacking)
        forms = [form for form in self.forms if 'action' not in arguments or form[0] == arguments['action']]
        if not forms:
            return 'action is one of ' + ','.join(action for action, _ in self.forms)
        gaps = [[name for name in fields if name not in arguments] for _, fields in forms]
        return '' if [] in gaps else ' or '.join(','.join(gap) for gap in gaps)

    def text(self):
        if not self.variants:
            return self.description
        if 'action' in self.properties:
            rows = [f'{action}（{"、".join(fields) or "无"}）' for action, fields in self.forms]
            return self.description + '。各动作的必填参数：' + '；'.join(rows)
        return self.description + '。必填参数有几种写法：' + '；或 '.join('、'.join(f) for _, f in self.forms)

    def spec(self):
        return {
            'name': self.name,
            'title': self.key,
            'description': self.text(),
            'annotations': self.annotations(),
            'inputSchema': self.input_schema(),
            'outputSchema': OUTPUT_SCHEMA,
            '_meta': {'editing/group': self.group},
        }


def load_tools(root, operations, groups=None):
    """Tools by name for the named groups (default: all), in the order of the group file."""
    doc, found = _read(root, GROUPS_FILE), {}
    for group, row in doc['groups'].items():
        if groups is not None and group not in groups:
            continue
        for key, description in row['tools'].items():
            operation = operations.find(key.partition(':')[0])
            if operation is None:
                fail('TOOL_OPERATION_UNKNOWN', key)
            effects = doc['action_effects'].get(key, operation.effects)
            tool = Tool(root, group, key, description, operation, effects)
            found[tool.name] = tool
    return found


def describe_spec(names):
    return {
        'name': DESCRIBE,
        'title': '查看一个工具的完整说明',
        'description': '返回某个工具的完整请求格式、合同位置与可用例子。参数写不对时先看它，不要猜。',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {'name': {'type': 'string', 'description': '工具名，例如 ' + names[0]}},
            'required': ['name'],
            'additionalProperties': False,
        },
        'outputSchema': {'type': 'object', 'properties': {'tool': {'type': 'string'}}, 'required': ['tool']},
    }


def describe(root, tools, arguments, *, examples=2):
    if set(arguments) != {'name'} or arguments['name'] not in tools:
        fail('TOOL_UNKNOWN', str(arguments.get('name')))
    tool = tools[arguments['name']]
    path = Path(root) / f'contracts/schemas/examples/{tool.operation}.examples.json'
    held = json.loads(path.read_text(encoding='utf-8'))['valid'] if path.is_file() else []
    requests = [row.get('request', row) if isinstance(row, dict) else row for row in held]
    fitting = [r for r in requests if tool.action is None or r.get('action') == tool.action]
    return {
        'tool': tool.name,
        'group': tool.group,
        'operation': tool.operation,
        'action': tool.action,
        'effects': list(tool.effects),
        'contract': tool.manifest.contract,
        'input_schema': tool.input_schema(),
        'direct_request_schema': tool.manifest.request_schema,
        'direct_request_examples': fitting[:examples],
        'note': '例子是直接请求（run_operation）的完整写法；用本工具时哈希、版本、operation 与 action 都不用写。',
    }


# ---------------------------------------------------------------- what only the caller vouches for


def taken_on_trust(key, arguments, current=None):
    """The arguments that nothing but the caller's word supports, as ``taken_on_trust`` in a result, or ``{}``.

    ``current`` is the Work document a candidate was made from: what it already said is not said anew.
    """
    found = [name for name in (ON_TRUST.get(key), *ON_TRUST_ANYWHERE) if name in arguments]
    found += ['author'] if arguments.get('author') == 'human' else []

    def look(value, held, at):
        if isinstance(value, dict):
            if value.get('basis') == 'caller-declared' and value != held:
                found.append(at)
            for name, item in value.items():
                look(item, held.get(name) if isinstance(held, dict) else None, f'{at}.{name}')
        elif isinstance(value, list):
            for index, item in enumerate(value):
                look(item, None, f'{at}.{index}')

    for name, value in arguments.items():
        if name != 'document' or 'candidate' not in arguments:
            look(value, current if name == 'candidate' else None, name)
    return {'taken_on_trust': {'arguments': found, 'note': ON_TRUST_NOTE}} if found else {}


# ---------------------------------------------------------------- one session


class Session:
    """Files and Works this client has seen, and the calls made on them."""

    def __init__(self, root, work_root, *, runtime, connect, load, fingerprint, tools_factory):
        self.root = Path(root)
        self.work_root = Path(work_root).resolve() if work_root else None
        self.runtime, self._connect, self._load = runtime, connect, load
        self.fingerprint, self.tools_factory = fingerprint, tools_factory
        self.files, self.works = {}, {}

    # ------------------------------------------------ what was seen

    def path(self, value):
        path = Path(value).expanduser()
        if path.is_absolute():
            return str(path)
        joined = (self.work_root / path).resolve()
        if self.work_root not in joined.parents:
            fail('PATH_OUTSIDE_WORK_ROOT', value)
        return str(joined)

    @staticmethod
    def _state(path):
        info = os.stat(path)
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    def file_hash(self, path):
        """SHA-256 of a file, refusing once when it is not what this session saw before."""
        try:
            key, state = str(Path(path).resolve()), self._state(path)
        except OSError:
            fail('SOURCE_NOT_FOUND', path)
        held = self.files.get(key)
        if held and held[0] == state:
            return held[1]
        digest = self.runtime.sha256(path)
        if held and held[1] != digest:
            del self.files[key]
            fail('SOURCE_CHANGED_SINCE_LAST_USE', path)
        self.files[key] = (state, digest)
        return digest

    def version(self, store):
        held = self.works.get(str(Path(store).resolve()))
        if held is None:
            fail('WORK_NOT_READ', store)
        return held

    def _document(self, store, must_have_read):
        """The Work's current document; the one this session read, when it did or has to."""
        db = self._connect(store)
        try:
            current = self._load(db)
        finally:
            db.close()
        held = self.version(store) if must_have_read else self.works.get(str(Path(store).resolve()))
        if held is not None and held != current['version']:
            fail('WORK_VERSION_CONFLICT', store)
        return current

    # ------------------------------------------------ arguments -> request

    def _fill_untyped(self, value):
        """Inside a Work document or plan the schema leaves open: ``{"path": ...}``, with or without its
        ``sha256``, is a file reference. A missing hash is filled in; a given one is for the runtime to check."""
        if isinstance(value, list):
            return [self._fill_untyped(item) for item in value]
        if not isinstance(value, dict):
            return value
        if {'path'} <= set(value) <= {'path', 'sha256'} and isinstance(value['path'], str):
            path = self.path(value['path'])
            return {'path': path, 'sha256': value['sha256'] if 'sha256' in value else self.file_hash(path)}
        return {name: self._fill_untyped(item) for name, item in value.items()}

    def _fill_files(self, node, value, defs):
        node = _resolve(node, defs)
        if not isinstance(node, dict):
            return value
        if node.get('type') == 'object' and not node.get('properties'):
            return self._fill_untyped(value)
        if isinstance(value, str) and node.get('pattern') == '^[/~]':
            return self.path(value)
        if isinstance(value, list) and 'items' in node:
            return [self._fill_files(node['items'], item, defs) for item in value]
        if not isinstance(value, dict):
            return value
        out = dict(value)
        extra = node.get('additionalProperties')
        for name, item in value.items():
            child = node.get('properties', {}).get(name, extra if isinstance(extra, dict) else None)
            if child is not None:
                out[name] = self._fill_files(child, item, defs)
        for branch in node.get('anyOf', []) + node.get('oneOf', []):
            out = self._fill_files(branch, out, defs)
        if _is_file_ref(node) and isinstance(out.get('path'), str) and 'sha256' not in out:
            out['path'] = self.path(out['path'])
            digest = self.file_hash(out['path'])
            if digest is not None:
                out['sha256'] = digest
        return out

    def _fill_arguments(self, tool, given):
        """Every argument with its files filled in; files that do not exist are refused together, by argument."""
        out, absent = {}, []
        for name, value in given.items():
            try:
                out[name] = self._fill_files(tool.properties[name], value, tool.defs)
            except ToolError as exc:
                code, _, path = str(exc).partition(': ')
                if code != 'SOURCE_NOT_FOUND':
                    raise
                absent.append(f'{name} = {path}')
        if absent:
            fail('SOURCE_NOT_FOUND', '; '.join(absent))
        return out

    def request(self, tool, arguments):
        """The exact runtime request behind a call."""
        allowed = set(tool.properties) | ({'work'} if tool.inline else set())
        unknown = sorted(set(arguments) - allowed)
        if unknown:
            fail('TOOL_ARGUMENT_UNKNOWN', ','.join(unknown) + '; known: ' + ','.join(sorted(allowed)))
        missing = tool.missing(arguments)
        if missing:
            fail('TOOL_ARGUMENT_REQUIRED', missing)
        given = copy.deepcopy(arguments)
        work = given.pop('work', None)
        if tool.inline and tool.inline not in given:
            if not isinstance(work, str):
                fail('TOOL_ARGUMENT_REQUIRED', f'work or {tool.inline}')
            current = self._document(self.path(work), 'base_version' in tool.properties)
            document = current['document']
            given[tool.inline] = document if tool.inline == 'document' else document['plan']
            if 'base_version' in tool.properties:
                given.setdefault('base_version', current['version'])
        given = self._fill_arguments(tool, given)
        open_fields = tool.fields(given.get('action')) - set(given)
        for field, names in FINGERPRINTS.items():
            source = next((n for n in names if n in given), None)
            if field in open_fields and source is not None:
                given[field] = self.fingerprint(given[source])
        for field, path in tool.hashes.items():
            if field in open_fields and isinstance(given.get(path), str):
                given[field] = self.file_hash(given[path])
        for field, store in VERSIONS.items():
            if field in open_fields and isinstance(given.get(store), str):
                given[field] = self.version(given[store])
        if 'author' in open_fields:
            given['author'] = 'agent'
        head = {'operation': tool.operation}
        return {**head, 'action': tool.action, **given} if tool.action else {**head, **given}

    # ------------------------------------------------ running and reading back

    def _run_dir(self, tool):
        for number in range(1, 1_000_000):
            path = self.work_root / f'{tool.name}-{number:04d}'
            if not path.exists():
                return path

    def _observe(self, tool, request, directory, receipt):
        for row in receipt.get('artifacts', []):
            path = directory / row['path']
            self.files[str(path.resolve())] = (self._state(path), row['sha256'])
        result = receipt.get('result')
        if receipt['status'] == 'SUCCEEDED' and tool.operation == 'work-version' and 'version' in (result or {}):
            self.works[str(Path(request['store']).resolve())] = result['version']

    def call(self, tool, arguments):
        if self.work_root is None:
            fail('WORK_ROOT_REQUIRED', 'set EDITING_SKILL_WORK_ROOT to an absolute exclusive work parent')
        request = self.request(tool, arguments)
        directory = self._run_dir(tool)
        receipt = self.runtime.run(request, directory, self.tools_factory())
        self._observe(tool, request, directory, receipt)
        detail, error = receipt.get('error_detail') or {}, None
        if receipt['status'] != 'SUCCEEDED':
            error = {'code': detail.get('code') or 'FAILED', 'message': receipt.get('error', '')}
            error.update({k: detail[k] for k in ('path', 'details', 'retryable') if detail.get(k) is not None})
            hint = HINTS.get(error['code']) or detail.get('hint')
            if hint:
                error['hint'] = hint
        return {
            'status': receipt['status'],
            'operation': tool.key,
            'run_id': directory.name,
            'result': receipt.get('result'),
            'outputs': [
                {'path': f'{directory.name}/{row["path"]}', 'bytes': row['bytes']}
                for row in receipt.get('artifacts', [])
                if row['path'] not in RUN_FILES
            ],
            'error': error,
            **(taken_on_trust(tool.key, arguments, request.get('document')) if error is None else {}),
            'limit': LIMIT,
        }


def refusal(tool_key, message):
    """The structured form of a call refused before it ran."""
    code = message.split(':')[0]
    error = {'code': code, 'message': message}
    if code in HINTS:
        error['hint'] = HINTS[code]
    return {
        'status': 'FAILED',
        'operation': tool_key,
        'run_id': None,
        'result': None,
        'outputs': [],
        'error': error,
        'limit': LIMIT,
    }
