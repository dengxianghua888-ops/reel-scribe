"""Run-scoped context and the single path through which external tools start.

Imports only the standard library and contract_core. The source-consumption
binding context variable lives here so tool execution needs no business module.
"""

from contextvars import ContextVar
import importlib.util
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import threading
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
# Per-run trace of external tool processes, written to the receipt as tool_calls: {'calls': [...], 'omitted': n}.
# A nested run() records its own calls in its own receipt.
TOOL_CALLS = ContextVar('editing_tool_calls', default=None)
TOOL_CALL_LIMIT = 1000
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
    # Only the executable name and an argument digest: argv carries local paths. A failed call's
    # full argv is in its tool-termination-N.json.
    argv = [str(argument) for argument in command]
    return {
        'executable': Path(argv[0]).name if argv else None,
        'argv_sha256': fingerprint(argv),
        'elapsed_seconds': None,
        'exit_code': None,
        'termination_reason': None,
    }


def _keep_trace(record, trace):
    if len(record['calls']) >= TOOL_CALL_LIMIT:
        record['omitted'] += 1
    else:
        record['calls'].append(trace)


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
            _keep_trace(calls, trace)
        raise
    if trace is not None:
        proc.trace, proc._trace_started = trace, started
        _keep_trace(calls, trace)
    return proc


# macOS answers EPERM rather than ESRCH when the group holds only zombies (the leader is reaped later, by
# communicate()); either way nothing in it can run again.
_GROUP_GONE = (ProcessLookupError, PermissionError)


def _signal_group(proc, signum):
    try:
        os.killpg(proc.pid, signum)
    except _GROUP_GONE:
        pass


def _feed_tool_stdin(fd, data, stop, errors):
    """Write independently of communicate's output polls; own and close the write end."""
    try:
        os.set_blocking(fd, False)
        pending = memoryview(data)
        poller = select.poll()
        poller.register(fd, select.POLLOUT)
        while pending and not stop.is_set():
            try:
                pending = pending[os.write(fd, pending[:65536]) :]
            except BlockingIOError:
                poller.poll(100)
            except BrokenPipeError:
                break
    except OSError as exc:
        errors.append(exc)
    finally:
        os.close(fd)


class _Feeder:
    """Feeds one tool's stdin from a thread. On CPython 3.12 communicate() does not resume writing
    stdin after a timed-out poll, so the write end stays out of its hands."""

    def __init__(self, data):
        self.data, self.stop, self.errors, self.thread = data, threading.Event(), [], None
        self.read_fd, self.write_fd = os.pipe()

    def spawn(self, command, options):
        try:
            proc = spawn_tool(command, stdin=self.read_fd, **options)
        except BaseException:
            os.close(self.write_fd)
            raise
        finally:
            os.close(self.read_fd)
        self.thread = threading.Thread(target=_feed_tool_stdin, args=(self.write_fd, self.data, self.stop, self.errors))
        try:
            self.thread.start()
        except RuntimeError:
            self.thread = None
            os.close(self.write_fd)
            _signal_group(proc, signal.SIGKILL)
            proc.communicate()
            raise
        return proc

    def close(self):
        if self.thread is not None:
            self.stop.set()
            self.thread.join()


def _communicate(proc, timeout):
    """(stdout, stderr, termination reason); stops the process group on cancellation or timeout."""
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
                return *proc.communicate(timeout=min(0.1, remaining)), None
            except subprocess.TimeoutExpired:
                continue
    except KeyboardInterrupt:
        reason = 'cancelled'
    _signal_group(proc, signal.SIGTERM)
    try:
        stdout, stderr = proc.communicate(timeout=2)
    except subprocess.TimeoutExpired:
        _signal_group(proc, signal.SIGKILL)
        stdout, stderr = proc.communicate()
    if proc.trace is not None:
        proc.trace['termination_reason'] = reason
    return stdout, stderr, reason


def owned_process(command, timeout=300, cwd=None, env=None, binary=False, input=None):
    """Stop only this invocation's process group on catchable cancellation.

    With binary=True stdout stays bytes (raw decoded frames or samples); stderr is still text.
    input: bytes written to the tool's stdin (binary=True only).
    """
    require(input is None or (binary and isinstance(input, bytes)), 'TOOL_INPUT_NEEDS_BINARY')
    # Decode as UTF-8 regardless of locale; undecodable bytes in tool output
    # (for example container tags) become U+FFFD instead of aborting the run.
    text = {} if binary else {'text': True, 'encoding': 'utf-8', 'errors': 'replace'}
    options = {'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE, 'cwd': cwd, 'env': env, **text}
    feeder = _Feeder(input) if input is not None else None
    proc = spawn_tool(command, **options) if feeder is None else feeder.spawn(command, options)
    try:
        stdout, stderr, reason = _communicate(proc, timeout)
    finally:
        if feeder is not None:
            feeder.close()
    if feeder is not None and feeder.errors and reason is None:
        raise feeder.errors[0]
    if binary:
        stderr = (stderr or b'').decode('utf-8', 'replace')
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


def exec_tool(
    command, timeout=300, cwd=None, env=None, binary=False, failure='TOOL_FAILED', tail=4000, input=None, check=True
):
    """Run one external tool with source binding, cancellation, timeout and failure diagnostics.

    binary=True keeps stdout as bytes (raw frames or samples; the diagnostic then records only its
    length). `failure` and `tail` shape the error for a non-zero exit. input: bytes for stdin
    (binary=True only). check=False returns a non-zero exit to the caller, which then owns the error;
    cancellation and timeout still raise.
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
            **({"binary": True} if binary else {}),
            **({"input": input} if input is not None else {}),
        )
    finally:
        if binding is not None:
            binding.observe('after-tool-consumption', touched)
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
                **({'stdout_bytes': len(result.stdout or b'')} if binary else {'stdout': result.stdout}),
                'stderr': result.stderr,
            },
        )
    if result.termination_reason == 'cancelled':
        raise OperationCancelled('TOOL_CANCELLED: partial outputs retained')
    require(result.termination_reason != 'timeout', 'TOOL_TIMEOUT: partial outputs retained')
    require(not check or result.returncode == 0, failure + ': ' + result.stderr[-tail:])
    return result
