#!/usr/bin/env python3
"""Explicit media operations, immutable receipts and version-bound local edits.

No editorial ranking, inferred cuts, narration writing or style selection lives here.
Python standard library core; still-image rendering additionally uses Pillow.
Media operations need explicitly resolved FFmpeg/ffprobe.

This module keeps run(), main() and dispatch. Shared code lives in kernel modules
that import no operation module: contract_core, process_core, media_tools,
timeline_render and caption_core. Their names are re-exported here so existing
``from editing_runtime import ...`` paths keep working.
"""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import traceback

from contract_core import (  # noqa: F401
    ASK_FOR_COLOR,
    ASK_FOR_FILE,
    ContractError,
    OperationCancelled,
    VERIFIED_JSON_LIMIT,
    error_code,
    error_detail,
    exact_keys,
    fingerprint,
    frame_rate,
    number,
    require,
    sha256,
    source,
    span,
    verified_json,
    write_json,
)
from process_core import (  # noqa: F401
    ACTIVE_BINDING,
    CLOCK_OBSERVATIONS,
    RUN_CANCELLATION,
    RUN_DIRECTORY,
    RUN_PROGRESS,
    RUN_TRACE,
    SUBPROCESS_LOCK_FDS,
    TOOL_CALLS,
    TOOL_CALL_LIMIT,
    TOOL_DIAGNOSTIC_SEQUENCE,
    exec_tool,
    owned_process,
    require_platform,
    spawn_tool,
)
from media_tools import (  # noqa: F401
    CLOCK_OBSERVATION_LIMIT,
    Tools,
    audio_intersection,
    canvas_filter,
    clock_observation_scope,
    display_size,
    require_video_coverage,
    windowed_mix_clock,
)
from timeline_render import (  # noqa: F401
    RUBBERBAND_STREAM_SHA256,
    RUBBERBAND_V4_SHA256,
    analyze_target_pcm,
    exec_rubberband,
    normalize_plan,
    patch_plan,
    prepare_rubberband_audio,
    render,
    selected_audio_backend,
    timeline_render,
)
from caption_core import caption_ass, caption_burn, map_captions  # noqa: F401
from media_ops import audio_extract, audio_mix, frame_extract, media_inspect, media_qc, tts_macos  # noqa: F401
import operations

VERSION = '0.18.0-dev'
# Receipts list every runtime file once. Set this to 1 to also get the two path-keyed tables of
# earlier receipts (runtime_source_snapshot, loaded_runtime_modules); it goes away with runtime 0.19.
FULL_RECEIPT_ENV = 'EDITING_RECEIPT_FULL'
TRACEBACK = 'internal-error-traceback.txt'


def execute(request, directory, tools):
    """Dispatch through the operation manifest; the operation module is imported on first use."""
    name = request.get('operation')
    operation = operations.find(name)
    if operation is None:
        close = operations.nearest(name)
        raise ContractError(
            'UNSUPPORTED_OPERATION: ' + str(name),
            retryable=False,
            details={'nearest': close},
            hint='Operation names are listed in runtime/operations.py; nearest: ' + ', '.join(close) + '.',
        )
    function = getattr(importlib.import_module(operation.module), operation.function)
    return function(request, directory, tools)


def runtime_module_sources():
    roots = {Path(__file__).resolve().parent}
    for name in ('tool_identity', 'overlay_ops'):
        spec = importlib.util.find_spec(name)
        if spec is not None and spec.origin:
            roots.add(Path(spec.origin).resolve().parent)
    return {str(p.resolve()): sha256(p) for root in roots for p in root.glob('*.py')}


def loaded_runtime_modules(snapshot):
    result = {}
    for name, module in tuple(sys.modules.items()):
        origin = getattr(module, '__file__', None)
        if origin:
            path = str(Path(origin).resolve())
            if path in snapshot:
                digest = sha256(path)
                require(digest == snapshot[path], 'RUNTIME_MODULE_SOURCE_CHANGED: ' + path)
                result[name] = {'path': path, 'sha256': digest}
    return result


def runtime_source_record(snapshot):
    """One table of the runtime files (name -> SHA-256) with the folder and one digest over the table."""
    home = Path(__file__).resolve().parent
    files = {path.name: snapshot[str(path)] for path in sorted(Path(p) for p in snapshot) if path.parent == home}
    record = {'directory': str(home), 'file_count': len(files), 'tree_sha256': fingerprint(files)}
    elsewhere = {path: digest for path, digest in snapshot.items() if Path(path).parent != home}
    if elsewhere:
        record['elsewhere'] = elsewhere
    return files, record


def _utc_now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def run(request, directory, tools):
    require_platform()
    require(isinstance(request, dict), 'REQUEST_OBJECT_REQUIRED')
    # Reject NaN/Infinity or non-JSON values before creating a directory that
    # could never receive a request copy or receipt.
    try:
        request_sha256 = fingerprint(request)
    except (TypeError, ValueError) as exc:
        raise ContractError('REQUEST_JSON_INVALID: ' + str(exc)) from exc
    directory = Path(directory).resolve()
    started = time.monotonic()
    started_at = _utc_now()
    directory.mkdir(parents=True, exist_ok=False)
    write_json(directory / 'request.json', request)
    receipt = {
        'schema': 'operation-receipt/1',
        'runtime_version': VERSION,
        'runtime_sha256': sha256(__file__),
        'request_sha256': request_sha256,
        'operation': request.get('operation'),
        'started_at': started_at,
    }
    if RUN_TRACE.get() is not None:
        receipt['trace'] = dict(RUN_TRACE.get())
    directory_token = RUN_DIRECTORY.set(directory)
    sequence_token = TOOL_DIAGNOSTIC_SEQUENCE.set(0)
    clock_token = CLOCK_OBSERVATIONS.set({})
    calls_token = TOOL_CALLS.set({'calls': [], 'omitted': 0})
    full_receipt = os.environ.get(FULL_RECEIPT_ENV) == '1'
    try:
        snapshot = {}
        try:
            snapshot = runtime_module_sources()
            receipt['runtime_files'], receipt['runtime_source'] = runtime_source_record(snapshot)
            if full_receipt:
                receipt['runtime_source_snapshot'] = snapshot
            cancellation = RUN_CANCELLATION.get()
            if cancellation is not None and cancellation.is_set():
                raise OperationCancelled('CANCELLED_BEFORE_EXECUTION')
            receipt['tools'] = tools.doctor()
            if cancellation is not None and cancellation.is_set():
                raise OperationCancelled('CANCELLED_BEFORE_EXECUTION')
            progress = RUN_PROGRESS.get()
            if progress is not None:
                progress('Executing operation')
            result = execute(request, directory, tools)
            # End-of-run check: hash every locked chain in full (calls in between compared file state).
            for name in tuple(getattr(tools, '_identity_lock', {})):
                tools.binary(name, full=True)
            loaded = loaded_runtime_modules(snapshot)
            receipt['runtime_source']['loaded_and_rechecked'] = sorted(loaded)
            if full_receipt:
                receipt['loaded_runtime_modules'] = loaded
            receipt['result'] = result
            receipt['status'] = 'SUCCEEDED'
        except OperationCancelled as exc:
            receipt['status'] = 'FAILED'
            receipt['error'] = str(exc)
            receipt['error_detail'] = error_detail(exc)
            receipt['cancelled'] = True
        except KeyboardInterrupt:
            receipt['status'] = 'FAILED'
            receipt['error'] = 'CANCELLED_BY_USER: partial outputs retained'
            receipt['error_detail'] = {'code': 'CANCELLED_BY_USER', 'kind': 'cancelled', 'retryable': True}
            receipt['cancelled'] = True
        except (ContractError, OSError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
            receipt['status'] = 'FAILED'
            receipt['error'] = str(exc)
            receipt['error_detail'] = error_detail(exc)
            if isinstance(exc, (KeyError, TypeError)) and not isinstance(exc, ContractError):
                # A malformed request and a defect look the same here, so the class of the failure stays
                # as it was; the traceback tells them apart.
                (directory / TRACEBACK).write_text(traceback.format_exc(), encoding='utf-8')
            if str(exc).startswith(('TOOL_CANCELLED:', 'RUBBERBAND_TOOL_CANCELLED:')):
                receipt['cancelled'] = True
                receipt['error_detail'].update(kind='cancelled', retryable=True)
        except Exception as exc:
            # A defect (ZeroDivisionError, IndexError, ...) must still leave a
            # durable FAILED receipt and artifact inventory, never a bare directory.
            receipt['status'] = 'FAILED'
            receipt['error'] = 'INTERNAL_ERROR: ' + type(exc).__name__ + ': ' + str(exc)
            receipt['error_detail'] = error_detail(exc)
            receipt['internal_error'] = True
            (directory / TRACEBACK).write_text(traceback.format_exc(), encoding='utf-8')
        receipt['artifacts'] = [
            {'path': str(p.relative_to(directory)), 'sha256': sha256(p), 'bytes': p.stat().st_size}
            for p in sorted(directory.rglob('*'))
            if p.is_file()
        ]
        receipt['tool_calls'] = [
            dict(call, termination_reason=call['termination_reason'] or 'exit-not-observed')
            if call['exit_code'] is None
            else call
            for call in TOOL_CALLS.get()['calls']
        ]
        if TOOL_CALLS.get()['omitted']:
            receipt['tool_calls_omitted'] = TOOL_CALLS.get()['omitted']
        receipt['finished_at'] = _utc_now()
        receipt['elapsed_seconds'] = round(time.monotonic() - started, 6)
        write_json(directory / 'receipt.json', receipt)
        return receipt

    finally:
        TOOL_CALLS.reset(calls_token)
        CLOCK_OBSERVATIONS.reset(clock_token)
        TOOL_DIAGNOSTIC_SEQUENCE.reset(sequence_token)
        RUN_DIRECTORY.reset(directory_token)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['doctor', 'run'])
    parser.add_argument('--ffmpeg')
    parser.add_argument('--ffprobe')
    parser.add_argument('--request', type=Path)
    parser.add_argument('--work-dir', type=Path)
    args = parser.parse_args()
    tools = Tools(args.ffmpeg, args.ffprobe)
    if args.command == 'doctor':
        print(json.dumps(tools.doctor(), ensure_ascii=False, indent=2))
        return 0
    require(args.request and args.work_dir, 'REQUEST_AND_WORK_DIR_REQUIRED')
    receipt = run(json.loads(args.request.read_text(encoding='utf-8')), args.work_dir, tools)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0 if receipt['status'] == 'SUCCEEDED' else 1


if __name__ == '__main__':
    sys.modules['editing_runtime'] = sys.modules[__name__]
    try:
        sys.exit(main())
    except (ContractError, OSError, ValueError) as exc:
        print(json.dumps({'status': 'FAILED', 'error': str(exc)}, ensure_ascii=False))
        sys.exit(1)
