"""Run-scoped context and the single path through which external tools start.

Imports only the standard library and contract_core. The source-consumption
binding context variable lives here so tool execution needs no business module.
"""

from contextvars import ContextVar
import importlib.util
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from contract_core import ContractError, OperationCancelled, fingerprint, require, write_json


# A local batch lock must outlive its controller if a render child is still alive.
# Context-local inheritance leaves ordinary operations unchanged.
SUBPROCESS_LOCK_FDS = ContextVar('editing_subprocess_lock_fds', default=())
RUN_CANCELLATION = ContextVar('editing_run_cancellation', default=None)
RUN_PROGRESS = ContextVar('editing_run_progress', default=None)
RUN_DIRECTORY = ContextVar('editing_run_directory', default=None)
TOOL_DIAGNOSTIC_SEQUENCE = ContextVar('editing_tool_diagnostic_sequence', default=0)
# Per-run reuse of identical decoded-clock observations (see windowed_mix_clock).
CLOCK_OBSERVATIONS = ContextVar('editing_clock_observations', default=None)
# Per-run trace of external tool processes, written to the receipt as tool_calls.
TOOL_CALLS = ContextVar('editing_tool_calls', default=None)
# Set by a plan executor: {'trace_id', 'node_id'} stamped on every receipt the node produces, nested runs included.
RUN_TRACE = ContextVar('editing_run_trace', default=None)
# The active source-consumption binding; exec_tool rewrites and observes tool input through it.
ACTIVE_BINDING = ContextVar('source_consumption_binding', default=None)


class _TracedProcess(subprocess.Popen):
    """Records exit code and elapsed time in the run's tool trace the first time an exit is observed."""

    trace = None

    def _observe_exit(self):
        trace = self.trace
        if trace is not None and trace['exit_code'] is None and self.returncode is not None:
            trace['exit_code'] = self.returncode
            trace['elapsed_seconds'] = round(time.monotonic() - self._trace_started, 6)
            if self.returncode < 0 and trace['termination_reason'] is None:
                trace['termination_reason'] = 'signal-%d' % -self.returncode

    def wait(self, timeout=None):
        code = super().wait(timeout=timeout)
        self._observe_exit()
        return code

    def poll(self):
        code = super().poll()
        self._observe_exit()
        return code


def _tool_trace(command):
    argv = [str(argument) for argument in command]
    return {
        'executable': Path(argv[0]).name if argv else None,
        'argv_sha256': fingerprint(argv),
        'elapsed_seconds': None,
        'exit_code': None,
        'termination_reason': None,
    }


def spawn_tool(command, **options):
    """Start an external tool in its own process group, holding the run's lock descriptors.

    Every runtime process starts here, so cancellation can stop the whole group,
    each call is traced for the receipt, and a tool never reads the caller's
    stdin (the MCP server's request stream) unless the caller pipes it explicitly.
    """
    options.setdefault('stdin', subprocess.DEVNULL)
    calls = TOOL_CALLS.get()
    trace = _tool_trace(command) if calls is not None else None
    started = time.monotonic()
    try:
        proc = _TracedProcess(command, pass_fds=SUBPROCESS_LOCK_FDS.get(), start_new_session=True, **options)
    except OSError:
        if trace is not None:
            trace.update(termination_reason='spawn-failed', elapsed_seconds=round(time.monotonic() - started, 6))
            calls.append(trace)
        raise
    if trace is not None:
        proc.trace, proc._trace_started = trace, started
        calls.append(trace)
    return proc


def owned_process(command, timeout=300, cwd=None, env=None, binary_output=False):
    """Stop only this invocation's process group on catchable cancellation.

    With binary_output the captured stdout and stderr are bytes, for raw decodes.
    """
    # Decode as UTF-8 regardless of locale; undecodable bytes in tool output
    # (for example container tags) become U+FFFD instead of aborting the run.
    text = {} if binary_output else {'text': True, 'encoding': 'utf-8', 'errors': 'replace'}
    proc = spawn_tool(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, env=env, **text)
    reason = None
    deadline = time.monotonic() + timeout
    try:
        while True:
            cancellation = RUN_CANCELLATION.get()
            if cancellation is not None and cancellation.is_set():
                reason = 'cancelled'
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                reason = 'timeout'
                break
            try:
                stdout, stderr = proc.communicate(timeout=min(0.1, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
    except KeyboardInterrupt:
        reason = 'cancelled'
    if reason is not None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            stdout, stderr = proc.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = proc.communicate()
        if proc.trace is not None:
            proc.trace['termination_reason'] = reason
    result = subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)
    result.pid = proc.pid
    result.termination_reason = reason
    return result


def require_platform():
    """Runs need process groups and advisory file locks; refuse before any directory is created."""
    missing = [name for name in ('killpg', 'setsid') if not hasattr(os, name)]
    if importlib.util.find_spec('fcntl') is None:
        missing.append('fcntl')
    if missing:
        raise ContractError(
            'PLATFORM_UNSUPPORTED: ' + sys.platform,
            retryable=False,
            details={'platform': sys.platform, 'missing': missing},
            hint='Run operations on Linux or macOS (on Windows inside WSL). Reading the library, its skills and '
            'the diagnosis works everywhere.',
        )


def exec_tool(command, timeout=300, cwd=None, env=None, binary_output=False):
    """Run one external tool with source binding, cancellation, timeout and failure diagnostics.

    With binary_output, stdout is returned as bytes (raw frames or samples) and the
    failure diagnostic records its size instead of its content.
    """
    binding = ACTIVE_BINDING.get()
    touched = []
    if binding is not None:
        command, touched = binding.command(command)
        binding.observe('before-tool-consumption', touched)
    try:
        # Optional keywords are passed only when set, keeping owned_process a stable seam for test doubles.
        result = owned_process(
            command,
            timeout=timeout,
            cwd=cwd,
            **({"env": env} if env is not None else {}),
            **({"binary_output": True} if binary_output else {}),
        )
    finally:
        if binding is not None:
            binding.observe('after-tool-consumption', touched)
    stderr = result.stderr.decode('utf-8', errors='replace') if binary_output else result.stderr
    directory = RUN_DIRECTORY.get()
    if directory is not None and (result.termination_reason is not None or result.returncode != 0):
        sequence = TOOL_DIAGNOSTIC_SEQUENCE.get() + 1
        TOOL_DIAGNOSTIC_SEQUENCE.set(sequence)
        write_json(
            directory / f'tool-termination-{sequence}.json',
            {
                'argv': command,
                'pid': result.pid,
                'exit_code': result.returncode,
                'termination_reason': result.termination_reason,
                **({'stdout_bytes': len(result.stdout)} if binary_output else {'stdout': result.stdout}),
                'stderr': stderr,
            },
        )
    if result.termination_reason == 'cancelled':
        raise OperationCancelled('TOOL_CANCELLED: partial outputs retained')
    require(result.termination_reason != 'timeout', 'TOOL_TIMEOUT: partial outputs retained')
    require(result.returncode == 0, 'TOOL_FAILED: ' + stderr[-4000:])
    return result
