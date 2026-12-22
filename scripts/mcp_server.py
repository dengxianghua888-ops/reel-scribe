#!/usr/bin/env python3
"""Local stdio MCP bridge to the existing Editing Skill Library runtime.

The server speaks newline-delimited JSON-RPC over stdio. It does not perform
remote model calls, select an editing host, or infer that a listed skill works.

EDITING_SKILL_TOOL_EXPOSURE picks the tool surface for the whole process
(architecture v2, chapter 03 §四 and 07 P13; runtime/tool_groups.py):
  atomic     diagnose_installation, list_skills, run_operation (default until the stage-1 gate)
  composite  diagnose_installation, list_skills and the listed group tools
  drilldown  as composite, plus describe and invoke
"""
import json
import os
from pathlib import Path
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit

_OUTPUT_LOCK = threading.Lock()

VERSION = '0.1.0'
NAME = 'editing-skill-library'
SUPPORTED_PROTOCOL_VERSIONS = ('2024-11-05', '2025-03-26', '2025-06-18')  # Oldest to latest.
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
    tier = os.environ.get('EDITING_SKILL_TOOL_EXPOSURE') or default_exposure()
    if tier not in TIERS:
        raise ValueError('TOOL_EXPOSURE_UNKNOWN: set EDITING_SKILL_TOOL_EXPOSURE to atomic, composite or drilldown')
    return tier


def _groups(root):
    runtime_dir = str(root / 'runtime')
    if runtime_dir not in sys.path:
        sys.path.insert(0, runtime_dir)
    import tool_groups
    return tool_groups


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
    return (isinstance(entries, list) and bool(entries)
            and all(isinstance(e, dict) and e.get('access') in ('read', 'none') for e in entries))


def _session(root, meta=None):
    """EDITING_SKILL_WORKSPACE when set, else the project folder the host names, else the folder the server runs in."""
    global _ACTIVE
    workspace = None if os.environ.get('EDITING_SKILL_WORKSPACE') else _host_workspace(root, meta)
    if workspace is None and not os.environ.get('EDITING_SKILL_WORKSPACE') and Path.cwd().resolve() == root.resolve():
        # The plugin starts the server in the library root; never treat the library as the user's project.
        raise ValueError('WORKSPACE_REQUIRED: the host did not name a project folder; open the folder that holds the '
                         'Work and its media as the project, or set EDITING_SKILL_WORKSPACE to its absolute path')
    session = _SESSIONS.get(workspace)
    if session is None:
        session = _SESSIONS[workspace] = _groups(root).Session(workspace=workspace)
    if _ACTIVE is not None and _ACTIVE is not session:
        _ACTIVE.close()  # one project at a time: a nested folder may reach the same Work, whose lease this one holds
    _ACTIVE = session
    return session


def _writes_unasked(groups, tier, name):
    """Listed tools that write and that the host runs without asking; it asks before a destructive one (invoke)."""
    return any(s['name'] == name and not s['annotations']['readOnlyHint'] and not s['annotations']['destructiveHint']
               for s in groups.listed_specs(tier))


def library_root():
    local = Path(__file__).resolve().parents[1]
    if (local / 'registry' / 'skills.json').is_file():
        return local
    configured = os.environ.get('EDITING_SKILL_LIBRARY_ROOT')
    if configured and Path(configured).is_absolute():
        root = Path(configured).resolve()
        if (root / 'registry' / 'skills.json').is_file():
            return root
    raise ValueError('LIBRARY_ROOT_UNAVAILABLE: integrate plugin at the library root or set EDITING_SKILL_LIBRARY_ROOT to an absolute library path')


def _tool_specs(tier='atomic'):
    base = _base_specs()
    if tier == 'atomic':
        return base
    return [s for s in base if s['name'] != 'run_operation'] + _groups(library_root()).listed_specs(tier)


def _base_specs():
    return [
        {'name': 'diagnose_installation',
         'description': 'Read-only target-environment dependency inventory. Presence is not host or media acceptance.',
         'annotations': {'readOnlyHint': True, 'destructiveHint': False,
                         'idempotentHint': True, 'openWorldHint': False},
         'inputSchema': {'type': 'object', 'properties': {
             'ffmpeg': {'type': 'string', 'description': 'Absolute executable path; optional.'},
             'ffprobe': {'type': 'string', 'description': 'Absolute executable path; optional.'},
             'bindings': {'type': 'object', 'description': 'Optional font/asr lock path+sha256 references.'},
             'request': {'type': 'object', 'description': 'Optional exact local runtime request for branch-specific diagnosis.'}},
             'additionalProperties': False}},
        {'name': 'list_skills',
         'description': 'List the local registry entries and declared layer/status. Static enumeration only.',
         'annotations': {'readOnlyHint': True, 'destructiveHint': False,
                         'idempotentHint': True, 'openWorldHint': False},
         'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
        {'name': 'run_operation',
         'description': 'Run one existing atomic runtime request into a new directory under EDITING_SKILL_WORK_ROOT. May update existing stores or invoke external providers. No generic retry/resume guarantee; existing work directories are rejected. Requires explicit task authorization and separate authorization for paid provider calls.',
         # This dispatcher also reaches mutable Work/Task stores and external
         # model providers; a fresh receipt directory does not make it additive,
         # repeatable, or confined to local entities. Use conservative hints for
         # the complete dispatch surface, not just read-only atomic requests.
         'annotations': {'readOnlyHint': False, 'destructiveHint': True,
                         'idempotentHint': False, 'openWorldHint': True},
         'inputSchema': {'type': 'object', 'properties': {
             'request': {'type': 'object', 'description': 'Exact editing_runtime request object.'},
             'work_dir': {'type': 'string', 'description': 'New absolute work directory under configured work root.'},
             'ffmpeg': {'type': 'string', 'description': 'Optional absolute FFmpeg executable.'},
             'ffprobe': {'type': 'string', 'description': 'Optional absolute ffprobe executable.'}},
             'required': ['request', 'work_dir'], 'additionalProperties': False}},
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
            return _groups(root).list_skills(root, tier)  # adds visibility and reached_through
        registry = json.loads((root / 'registry' / 'skills.json').read_text(encoding='utf-8'))
        return {'schema': registry.get('schema'), 'entries': [
            {k: row.get(k) for k in ('id', 'layer', 'entry', 'status')}
            for row in registry['entries']], 'limit': 'Static registry listing; no installation, route or capability execution claim.'}
    if tier != 'atomic' and name not in ('diagnose_installation',):
        groups = _groups(root)
        try:
            if _host_is_read_only(meta) and _writes_unasked(groups, tier, name):
                raise groups.ToolError('HOST_READ_ONLY', f'{name} writes files and this thread is read-only; nothing was changed',
                                       'ask the user to allow writing in the workspace, then call again')
            return groups.call(_session(root, meta), tier, name, arguments, cancel_event=cancel_event, progress=progress)
        except groups.ToolError as exc:
            return exc.payload()
    if name == 'diagnose_installation':
        if set(arguments) - {'ffmpeg', 'ffprobe', 'bindings', 'request'}:
            raise ValueError('UNKNOWN_TOOL_ARGUMENTS')
        local_runtime = Path(__file__).resolve().parents[1] / 'runtime'
        diagnostic_runtime = root / 'runtime' if (root / 'runtime' / 'dependency_discovery.py').is_file() else local_runtime
        sys.path.insert(0, str(diagnostic_runtime))
        try:
            from dependency_discovery import inspect
            return inspect(root, ffmpeg=arguments.get('ffmpeg'), ffprobe=arguments.get('ffprobe'),
                           bindings=arguments.get('bindings'), request=arguments.get('request'))
        finally:
            sys.path.pop(0)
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
        sys.path.insert(0, str(root / 'runtime'))
        try:
            import editing_runtime as runtime
            cancellation_token = runtime.RUN_CANCELLATION.set(cancel_event)
            progress_token = runtime.RUN_PROGRESS.set(progress)
            try:
                receipt = runtime.run(request, work_dir, runtime.Tools(arguments.get('ffmpeg'), arguments.get('ffprobe')))
            finally:
                runtime.RUN_CANCELLATION.reset(cancellation_token)
                runtime.RUN_PROGRESS.reset(progress_token)
        finally:
            sys.path.pop(0)
        return {'status': receipt['status'], 'receipt': receipt,
                'receipt_path': str(work_dir / 'receipt.json'),
                'limit': 'Runtime execution only; no human audiovisual or host acceptance.'}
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
        progress_token = params.get('_meta', {}).get('progressToken') if isinstance(params.get('_meta', {}), dict) else None
        count = 0
        def progress(message):
            nonlocal count
            if type(progress_token) not in (str, int, float):
                return
            count += 1
            _emit({'jsonrpc': '2.0', 'method': 'notifications/progress', 'params': {
                'progressToken': progress_token, 'progress': count, 'message': message}})
        try:
            progress('Started; cancellation is cooperative')
            output = call_tool(params.get('name'), params.get('arguments', {}),
                               cancel_event=cancellation, progress=progress, meta=params.get('_meta'))
            progress('Finished')
            # Release before publishing the terminal reply: a client can reuse
            # an ID immediately after reading it. Cleanup must not erase that
            # newer request's cancellation token.
            release_request(identifier, cancellation)
            # Group tool refusals also carry status FAILED, with an error code and a hint.
            _response(identifier, {'content': [{'type': 'text', 'text': json.dumps(output, ensure_ascii=False)}],
                                   'isError': output.get('status') in ('FAILED', 'BUNDLE_DIAGNOSTIC_IDENTITY_FAILED')})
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
                if (message.get('jsonrpc') != '2.0' or not isinstance(method, str)
                        or ('id' in message and not _valid_request_id(identifier))):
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
                    protocol = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[-1]
                    capabilities = {'tools': {'listChanged': False}}
                    if tier != 'atomic':  # the atomic tier takes absolute paths and needs no project folder
                        capabilities['experimental'] = {HOST_STATE: {}}
                    _response(identifier, {'protocolVersion': protocol, 'capabilities': capabilities,
                        'serverInfo': {'name': NAME, 'version': VERSION}})
                elif method == 'ping':
                    _response(identifier, {})
                elif method == 'tools/list':
                    _response(identifier, {'tools': _tool_specs(tier)})
                elif method == 'tools/call':
                    if not isinstance(params.get('arguments', {}), dict):
                        _response(identifier, error={'code': -32602, 'message': 'TOOL_ARGUMENTS_OBJECT_REQUIRED'})
                        continue
                    with pending_lock:
                        if identifier in pending or len(pending) >= 16:
                            _response(identifier, error={'code': -32600, 'message': 'DUPLICATE_OR_TOO_MANY_PENDING_REQUESTS'})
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
