#!/usr/bin/env python3
"""Local stdio MCP bridge to the existing Editing Skill Library runtime.

The server speaks newline-delimited JSON-RPC over stdio. It does not perform
remote model calls, select an editing host, or infer that a listed skill works.

Three tools are there by default. Three switches, read once per process, change the surface:

EDITING_SKILL_TOOL_EXPOSURE (architecture v2, chapter 03 §四 and 07 P13; runtime/tool_groups.py)
  atomic     diagnose_installation, list_skills, run_operation (default until the stage-1 gate)
  composite  diagnose_installation, list_skills and the listed group tools
  drilldown  as composite, plus describe and invoke
EDITING_MCP_GROUPS adds typed one-operation tools (``mcp_tools``) to the atomic surface. The two
surfaces guard writes differently, so asking for both is refused at start.
The project setting ``slim_entry`` adds the slim entry as server instructions and its
``route_request`` tool to any surface.
"""

import contextlib
import importlib
import json
import os
from pathlib import Path
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import mcp_tools
finally:
    sys.path.pop(0)

_OUTPUT_LOCK = threading.Lock()

VERSION = '0.2.0'
NAME = 'editing-skill-library'
SUPPORTED_PROTOCOL_VERSIONS = ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25')  # Oldest to latest.
TIERS = ('atomic', 'composite', 'drilldown')
# Codex adds the thread's sandbox state, with its project folder, to each call of a server that declares this.
HOST_STATE = 'codex/sandbox-state-meta'
_SESSIONS = {}  # workspace, or None for the process default -> tool-group session
_ACTIVE = None  # the session that may hold write leases


def default_exposure():
    """contracts/tool-surface.json holds the default; a missing or unreadable file means atomic."""
    try:
        surface = json.loads((library_root() / 'contracts' / 'tool-surface.json').read_text(encoding='utf-8'))
        tier = surface.get('default_exposure', 'atomic')
    except (OSError, ValueError):
        return 'atomic'
    return tier if tier in TIERS else 'atomic'


def exposure():
    # Typed groups add to the atomic surface, so a client that asks only for them means atomic, whatever the default.
    default = 'atomic' if os.environ.get(mcp_tools.GROUPS_ENV) else default_exposure()
    tier = os.environ.get('EDITING_SKILL_TOOL_EXPOSURE') or default
    if tier not in TIERS:
        raise ValueError('TOOL_EXPOSURE_UNKNOWN: set EDITING_SKILL_TOOL_EXPOSURE to atomic, composite or drilldown')
    return tier


def _host_workspace(root, meta):
    """The project folder the host names for this call, or None. It comes from the host's request metadata, which
    the model cannot write. The library itself and a filesystem root are never the user's project."""
    state = meta.get(HOST_STATE) if isinstance(meta, dict) else None
    folder = state.get('sandboxCwd') if isinstance(state, dict) else None
    if not isinstance(folder, str):
        return None
    uri = urlsplit(folder)
    if uri.scheme == 'file' and uri.netloc in ('', 'localhost'):
        folder = unquote(uri.path)
    path = Path(folder)
    if not path.is_absolute() or not path.is_dir():
        return None
    path, library = path.resolve(), root.resolve()
    return None if path == library or library in path.parents or path == Path(path.anchor) else path


def _host_is_read_only(meta):
    """True when the host says this thread may write no file at all. This server runs outside the host's sandbox, so
    nothing else would stop an edit. An unfamiliar or missing description never blocks."""
    state = meta.get(HOST_STATE) if isinstance(meta, dict) else None
    profile = state.get('permissionProfile') if isinstance(state, dict) else None
    files = profile.get('file_system') if isinstance(profile, dict) else None
    entries = files.get('entries') if isinstance(files, dict) and files.get('type') == 'restricted' else None
    return (
        isinstance(entries, list)
        and bool(entries)
        and all(isinstance(e, dict) and e.get('access') in ('read', 'none') for e in entries)
    )


def _session(root, meta=None):
    """EDITING_SKILL_WORKSPACE when set, else the project folder the host names, else the folder the server runs in."""
    global _ACTIVE
    workspace = None if os.environ.get('EDITING_SKILL_WORKSPACE') else _host_workspace(root, meta)
    if workspace is None and not os.environ.get('EDITING_SKILL_WORKSPACE') and Path.cwd().resolve() == root.resolve():
        # The plugin starts the server in the library root; never treat the library as the user's project.
        raise ValueError(
            'WORKSPACE_REQUIRED: the host did not name a project folder; open the folder that holds the '
            'Work and its media as the project, or set EDITING_SKILL_WORKSPACE to its absolute path'
        )
    session = _SESSIONS.get(workspace)
    if session is None:
        session = _SESSIONS[workspace] = _import(root, 'runtime', 'tool_groups').Session(workspace=workspace)
    if _ACTIVE is not None and _ACTIVE is not session:
        _ACTIVE.close()  # one project at a time: a nested folder may reach the same Work, whose lease this one holds
    _ACTIVE = session
    return session


def _writes_unasked(groups, tier, name):
    """Listed tools that write and that the host runs without asking; it asks before a destructive one (invoke)."""
    return any(
        s['name'] == name and not s['annotations']['readOnlyHint'] and not s['annotations']['destructiveHint']
        for s in groups.listed_specs(tier)
    )


def library_root():
    local = Path(__file__).resolve().parents[1]
    if (local / 'registry' / 'skills.json').is_file():
        return local
    configured = os.environ.get('EDITING_SKILL_LIBRARY_ROOT')
    if configured and Path(configured).is_absolute():
        root = Path(configured).resolve()
        if (root / 'registry' / 'skills.json').is_file():
            return root
    raise ValueError(
        'LIBRARY_ROOT_UNAVAILABLE: integrate plugin at the library root or set EDITING_SKILL_LIBRARY_ROOT to an absolute library path'
    )


@contextlib.contextmanager
def _on_path(folder):
    """The runtime imports operation modules on first use, so a run needs its folder throughout."""
    sys.path.insert(0, str(folder))
    try:
        yield
    finally:
        sys.path.remove(str(folder))


def _import(root, folder, name):
    with _on_path(root / folder):
        return importlib.import_module(name)


class Surface:
    """What this server process offers beyond the three base tools, decided once at start."""

    def __init__(self, root, environ):
        self.root, self.tools, self.instructions, self.entry = root, {}, None, None
        self.tier = exposure()
        self.groups = mcp_tools.open_groups(root, environ.get(mcp_tools.GROUPS_ENV))
        if self.groups and self.tier != 'atomic':
            raise ValueError(
                f'TOOL_SURFACES_EXCLUSIVE: {mcp_tools.GROUPS_ENV} adds tools to the atomic surface; '
                'unset it or set EDITING_SKILL_TOOL_EXPOSURE to atomic'
            )
        if self.groups:
            operations = _import(root, 'runtime', 'operations')
            self.catalog = mcp_tools.load_tools(root, operations)
            self.tools = {name: tool for name, tool in self.catalog.items() if tool.group in self.groups}
            runtime, work = _import(root, 'runtime', 'editing_runtime'), _import(root, 'runtime', 'work_ops')
            work_root = environ.get('EDITING_SKILL_WORK_ROOT')
            self.session = mcp_tools.Session(
                root,
                work_root if work_root and Path(work_root).is_absolute() else None,
                runtime=runtime,
                connect=work.connect,
                load=work.load,
                fingerprint=runtime.fingerprint,
                tools_factory=lambda: runtime.Tools(None, None),
            )
        if (root / 'harness' / 'config.py').is_file():
            settings = _import(root, '', 'harness.config').load(environ=environ)
            if settings['slim_entry']:
                self.entry = _import(root, '', 'harness.entry')
                self.instructions = self.entry.instructions(self.tier, root)

    def specs(self):
        found = [s for s in _base_specs() if self.tier == 'atomic' or s['name'] != 'run_operation']
        if self.entry:
            found.append(ROUTE_SPEC)
        if self.tier != 'atomic':
            found.extend(_import(self.root, 'runtime', 'tool_groups').listed_specs(self.tier))
        if self.tools:
            found.append(mcp_tools.describe_spec(list(self.tools)))
            found.extend(tool.spec() for tool in self.tools.values())
        return found


_SURFACE = None


def surface():
    global _SURFACE
    if _SURFACE is None:
        _SURFACE = Surface(library_root(), os.environ)
    return _SURFACE


ROUTE_SPEC = {
    'name': 'route_request',
    'title': '判断这句话该走哪个入口',
    'description': '把用户原话编译成下一步：读哪个入口、问哪一个问题、从哪些候选里选，或直接执行哪些操作。返回的 entry 是相对 library_root 的路径。只用规则与检索，不调用模型。',
    'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
    'inputSchema': {
        'type': 'object',
        'properties': {
            'utterance': {'type': 'string', 'description': '用户的原话，不要改写。'},
            'work_exists': {'type': 'boolean', 'description': '是否已有正在修改的作品。'},
            'materials': {'type': 'array', 'items': {'type': 'string'}, 'description': '素材文件的绝对路径。'},
            'material_text': {'type': 'string', 'description': '素材里的文字，只用来检查夹带的指令。'},
        },
        'required': ['utterance'],
        'additionalProperties': False,
    },
    'outputSchema': {
        'type': 'object',
        'properties': {
            'next': {'enum': ['ask', 'choose', 'operations', 'read']},
            'delivery_mode': {'type': 'string'},
            'read': {'type': 'array'},
            'candidates': {'type': 'array'},
            'operations': {'type': 'array'},
            'question': {'type': ['object', 'null']},
            'library_root': {'type': 'string'},
        },
        'required': ['next', 'delivery_mode', 'read', 'candidates', 'operations', 'question', 'library_root'],
    },
}


def _base_specs():
    return [
        {
            'name': 'diagnose_installation',
            'description': 'Read-only target-environment dependency inventory. Presence is not host or media acceptance.',
            'annotations': {
                'readOnlyHint': True,
                'destructiveHint': False,
                'idempotentHint': True,
                'openWorldHint': False,
            },
            'inputSchema': {
                'type': 'object',
                'properties': {
                    'ffmpeg': {'type': 'string', 'description': 'Absolute executable path; optional.'},
                    'ffprobe': {'type': 'string', 'description': 'Absolute executable path; optional.'},
                    'bindings': {'type': 'object', 'description': 'Optional font/asr lock path+sha256 references.'},
                    'request': {
                        'type': 'object',
                        'description': 'Optional exact local runtime request for branch-specific diagnosis.',
                    },
                },
                'additionalProperties': False,
            },
            'outputSchema': {
                'type': 'object',
                'properties': {'schema': {'type': 'string'}, 'status': {'type': 'string'}},
                'required': ['schema', 'status'],
            },
        },
        {
            'name': 'list_skills',
            'description': 'List the local registry entries and declared layer/status. Static enumeration only.',
            'annotations': {
                'readOnlyHint': True,
                'destructiveHint': False,
                'idempotentHint': True,
                'openWorldHint': False,
            },
            'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
            'outputSchema': {
                'type': 'object',
                'properties': {
                    'schema': {'type': 'string'},
                    'entries': {
                        'type': 'array',
                        'items': {
                            'type': 'object',
                            'properties': {
                                'id': {'type': 'string'},
                                'layer': {'type': 'string'},
                                'entry': {'type': 'string'},
                                'status': {'type': 'string'},
                            },
                            'required': ['id', 'layer', 'entry', 'status'],
                        },
                    },
                    'limit': {'type': 'string'},
                },
                'required': ['schema', 'entries', 'limit'],
            },
        },
        {
            'name': 'run_operation',
            'description': 'Direct request: the caller supplies every hash, version and directory itself. Run one existing atomic runtime request into a new directory under EDITING_SKILL_WORK_ROOT. May update existing stores or invoke external providers. No generic retry/resume guarantee; existing work directories are rejected. Requires explicit task authorization and separate authorization for paid provider calls.',
            # This dispatcher also reaches mutable Work/Task stores and external
            # model providers; a fresh receipt directory does not make it additive,
            # repeatable, or confined to local entities. Use conservative hints for
            # the complete dispatch surface, not just read-only atomic requests.
            'annotations': {
                'readOnlyHint': False,
                'destructiveHint': True,
                'idempotentHint': False,
                'openWorldHint': True,
            },
            'inputSchema': {
                'type': 'object',
                'properties': {
                    'request': {'type': 'object', 'description': 'Exact editing_runtime request object.'},
                    'work_dir': {
                        'type': 'string',
                        'description': 'New absolute work directory under configured work root.',
                    },
                    'ffmpeg': {'type': 'string', 'description': 'Optional absolute FFmpeg executable.'},
                    'ffprobe': {'type': 'string', 'description': 'Optional absolute ffprobe executable.'},
                },
                'required': ['request', 'work_dir'],
                'additionalProperties': False,
            },
            'outputSchema': {
                'type': 'object',
                'properties': {
                    'status': {'type': 'string', 'enum': ['SUCCEEDED', 'FAILED']},
                    'receipt': {'type': 'object'},
                    'receipt_path': {'type': 'string'},
                    'taken_on_trust': mcp_tools.OUTPUT_SCHEMA['properties']['taken_on_trust'],
                    'limit': {'type': 'string'},
                },
                'required': ['status', 'receipt', 'receipt_path', 'limit'],
            },
        },
    ]


def call_tool(name, arguments, *, cancel_event=None, progress=None, tier=None, meta=None):
    if not isinstance(arguments, dict):
        raise ValueError('TOOL_ARGUMENTS_OBJECT_REQUIRED')
    root = library_root()
    tier = tier or exposure()
    if name == 'list_skills':
        if arguments:
            raise ValueError('UNKNOWN_TOOL_ARGUMENTS')
        if tier != 'atomic':
            groups = _import(root, 'runtime', 'tool_groups')
            return groups.list_skills(root, tier)  # adds visibility and reached_through
        registry = json.loads((root / 'registry' / 'skills.json').read_text(encoding='utf-8'))
        return {
            'schema': registry.get('schema'),
            'entries': [{k: row.get(k) for k in ('id', 'layer', 'entry', 'status')} for row in registry['entries']],
            'limit': 'Static registry listing; no installation, route or capability execution claim.',
        }
    if tier != 'atomic' and name not in ('diagnose_installation', 'route_request'):
        return _call_grouped(root, tier, name, arguments, cancel_event, progress, meta)
    if name == 'diagnose_installation':
        if set(arguments) - {'ffmpeg', 'ffprobe', 'bindings', 'request'}:
            raise ValueError('UNKNOWN_TOOL_ARGUMENTS')
        local_runtime = Path(__file__).resolve().parents[1] / 'runtime'
        diagnostic_runtime = (
            root / 'runtime' if (root / 'runtime' / 'dependency_discovery.py').is_file() else local_runtime
        )
        with _on_path(diagnostic_runtime):
            from dependency_discovery import inspect

            return inspect(
                root,
                ffmpeg=arguments.get('ffmpeg'),
                ffprobe=arguments.get('ffprobe'),
                bindings=arguments.get('bindings'),
                request=arguments.get('request'),
            )
    if name == 'run_operation':
        if set(arguments) - {'request', 'work_dir', 'ffmpeg', 'ffprobe'}:
            raise ValueError('UNKNOWN_TOOL_ARGUMENTS')
        request, raw = arguments.get('request'), arguments.get('work_dir')
        if not isinstance(request, dict) or not isinstance(raw, str) or not Path(raw).is_absolute():
            raise ValueError('REQUEST_OBJECT_AND_ABSOLUTE_WORK_DIR_REQUIRED')
        configured = os.environ.get('EDITING_SKILL_WORK_ROOT')
        if not configured or not Path(configured).is_absolute():
            raise ValueError('WORK_ROOT_REQUIRED: set EDITING_SKILL_WORK_ROOT to an absolute exclusive work parent')
        work_root = Path(configured).resolve()
        work_dir = Path(raw).resolve()
        if work_dir == work_root or work_root not in work_dir.parents or work_dir.exists():
            raise ValueError('NEW_WORK_DIR_UNDER_CONFIGURED_ROOT_REQUIRED')
        with _on_path(root / 'runtime'):
            import editing_runtime as runtime

            with _watched(runtime, cancel_event, progress):
                receipt = runtime.run(
                    request, work_dir, runtime.Tools(arguments.get('ffmpeg'), arguments.get('ffprobe'))
                )
        return {
            'status': receipt['status'],
            'receipt': receipt,
            'receipt_path': str(work_dir / 'receipt.json'),
            **(
                mcp_tools.taken_on_trust(request['operation'], request, request.get('document'))
                if receipt['status'] == 'SUCCEEDED'
                else {}
            ),
            'limit': 'Runtime execution only; no human audiovisual or host acceptance.',
        }
    return _call_offered(name, arguments, cancel_event, progress)


def _call_grouped(root, tier, name, arguments, cancel_event, progress, meta):
    """One call on the composite or drilldown surface (runtime/tool_groups.py)."""
    groups = _import(root, 'runtime', 'tool_groups')
    try:
        if _host_is_read_only(meta) and _writes_unasked(groups, tier, name):
            raise groups.ToolError(
                'HOST_READ_ONLY',
                f'{name} writes files and this thread is read-only; nothing was changed',
                'ask the user to allow writing in the workspace, then call again',
            )
        with _on_path(root / 'runtime'):
            return groups.call(
                _session(root, meta), tier, name, arguments, cancel_event=cancel_event, progress=progress
            )
    except groups.ToolError as exc:
        return exc.payload()


@contextlib.contextmanager
def _watched(runtime, cancel_event, progress):
    """Give one run this call's cancellation event and progress sink."""
    cancellation_token = runtime.RUN_CANCELLATION.set(cancel_event)
    progress_token = runtime.RUN_PROGRESS.set(progress)
    try:
        yield
    finally:
        runtime.RUN_CANCELLATION.reset(cancellation_token)
        runtime.RUN_PROGRESS.reset(progress_token)


def _call_offered(name, arguments, cancel_event, progress):
    """The tools a switch opened: a tool group's, its ``describe_tool``, or ``route_request``."""
    offered = surface()
    if name == 'route_request' and offered.entry:
        if set(arguments) - set(ROUTE_SPEC['inputSchema']['properties']) or 'utterance' not in arguments:
            raise ValueError('UNKNOWN_TOOL_ARGUMENTS')
        with _on_path(offered.root):
            # An installed plugin runs in the user's project, so relative entry paths need their root.
            return {**offered.entry.route_request(**arguments), 'library_root': str(offered.root)}
    if name == mcp_tools.DESCRIBE and offered.tools:
        return mcp_tools.describe(offered.root, offered.catalog, arguments)
    if name in offered.tools:
        tool = offered.tools[name]
        try:
            with _on_path(offered.root / 'runtime'), _watched(offered.session.runtime, cancel_event, progress):
                return offered.session.call(tool, arguments)
        except mcp_tools.ToolError as exc:
            return mcp_tools.refusal(tool.key, str(exc))
    raise ValueError('UNKNOWN_TOOL: ' + str(name))


def _response(identifier, result=None, error=None):
    value = {'jsonrpc': '2.0', 'id': identifier}
    if error is None:
        value['result'] = result
    else:
        value['error'] = error
    _emit(value)


def _emit(value):
    with _OUTPUT_LOCK:
        sys.stdout.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n')
        sys.stdout.flush()


def _reject_json_constant(value):
    # Python's JSON reader otherwise accepts NaN/Infinity, which are not JSON.
    raise ValueError('NON_JSON_CONSTANT')


def _valid_request_id(value):
    # Match MCP RequestId: bool, float and null are not request identifiers.
    return type(value) in (str, int)


def serve():
    # One execution lane preserves store/work ordering. Protocol input remains
    # live for ping and cancellation; output is atomic across both threads.
    pending = {}
    pending_lock = threading.Lock()
    tier = exposure()

    def release_request(identifier, cancellation):
        with pending_lock:
            if pending.get(identifier) is cancellation:
                pending.pop(identifier)

    def execute_call(identifier, params, cancellation):
        progress_token = (
            params.get('_meta', {}).get('progressToken') if isinstance(params.get('_meta', {}), dict) else None
        )
        count = 0

        def progress(message):
            nonlocal count
            if type(progress_token) not in (str, int, float):
                return
            count += 1
            _emit(
                {
                    'jsonrpc': '2.0',
                    'method': 'notifications/progress',
                    'params': {'progressToken': progress_token, 'progress': count, 'message': message},
                }
            )

        try:
            progress('Started; cancellation is cooperative')
            output = call_tool(
                params.get('name'),
                params.get('arguments', {}),
                cancel_event=cancellation,
                progress=progress,
                meta=params.get('_meta'),
            )
            progress('Finished')
            # Release before publishing the terminal reply: a client can reuse
            # an ID immediately after reading it. Cleanup must not erase that
            # newer request's cancellation token.
            release_request(identifier, cancellation)
            # Group tool refusals also carry status FAILED, with an error code and a hint.
            _response(
                identifier,
                {
                    'content': [{'type': 'text', 'text': json.dumps(output, ensure_ascii=False)}],
                    'structuredContent': output,
                    'isError': output.get('status') in ('FAILED', 'BUNDLE_DIAGNOSTIC_IDENTITY_FAILED'),
                },
            )
        except Exception as exc:  # Do not swallow KeyboardInterrupt/SystemExit.
            release_request(identifier, cancellation)
            _response(identifier, {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True})
        finally:
            release_request(identifier, cancellation)

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='mcp-operation') as executor:
        for line in sys.stdin:
            message = None
            if not line.strip():
                continue
            try:
                try:
                    message = json.loads(line, parse_constant=_reject_json_constant)
                except ValueError:
                    # No usable ID is available. Keep stdout valid for MCP
                    # clients and never echo a payload that may hold secrets.
                    print('MCP_PARSE_ERROR: invalid JSON message', file=sys.stderr, flush=True)
                    continue
                if not isinstance(message, dict):
                    print('MCP_INVALID_REQUEST: no usable request id', file=sys.stderr, flush=True)
                    continue
                identifier = message.get('id')
                method = message.get('method')
                if (
                    message.get('jsonrpc') != '2.0'
                    or not isinstance(method, str)
                    or ('id' in message and not _valid_request_id(identifier))
                ):
                    if _valid_request_id(identifier):
                        _response(identifier, error={'code': -32600, 'message': 'INVALID_MCP_REQUEST'})
                    else:
                        print('MCP_INVALID_REQUEST: no usable request id', file=sys.stderr, flush=True)
                    continue
                params = message.get('params', {})
                if 'id' not in message:
                    if method == 'notifications/cancelled' and isinstance(params, dict):
                        request_id = params.get('requestId')
                        if _valid_request_id(request_id):
                            with pending_lock:
                                cancellation = pending.get(request_id)
                                if cancellation is not None:
                                    cancellation.set()
                    continue
                if not isinstance(params, dict):
                    _response(identifier, error={'code': -32602, 'message': 'PARAMS_OBJECT_REQUIRED'})
                    continue
                if method == 'initialize':
                    requested = params.get('protocolVersion')
                    # MCP: echo a supported requested version, otherwise offer the latest one.
                    protocol = (
                        requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[-1]
                    )
                    started = {
                        'protocolVersion': protocol,
                        'capabilities': {'tools': {'listChanged': False}},
                        'serverInfo': {'name': NAME, 'version': VERSION},
                    }
                    if tier != 'atomic':  # the atomic tier takes absolute paths and needs no project folder
                        started['capabilities']['experimental'] = {HOST_STATE: {}}
                    if surface().instructions:
                        started['instructions'] = surface().instructions
                    _response(identifier, started)
                elif method == 'ping':
                    _response(identifier, {})
                elif method == 'tools/list':
                    _response(identifier, {'tools': surface().specs()})
                elif method == 'tools/call':
                    if not isinstance(params.get('arguments', {}), dict):
                        _response(identifier, error={'code': -32602, 'message': 'TOOL_ARGUMENTS_OBJECT_REQUIRED'})
                        continue
                    with pending_lock:
                        if identifier in pending or len(pending) >= 16:
                            _response(
                                identifier, error={'code': -32600, 'message': 'DUPLICATE_OR_TOO_MANY_PENDING_REQUESTS'}
                            )
                            continue
                        cancellation = threading.Event()
                        pending[identifier] = cancellation
                    executor.submit(execute_call, identifier, params, cancellation)
                else:
                    _response(identifier, error={'code': -32601, 'message': 'Method not found'})
            except (ValueError, TypeError, KeyError) as exc:
                if isinstance(message, dict) and _valid_request_id(message.get('id')):
                    _response(message['id'], error={'code': -32600, 'message': str(exc)})
    for session in _SESSIONS.values():
        session.close()  # release write leases held by this process
    return 0


if __name__ == '__main__':
    sys.exit(serve())
