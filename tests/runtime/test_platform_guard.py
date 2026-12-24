"""On a platform without process groups and fcntl, a run is refused before it creates anything."""

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
# What Windows lacks and the runtime needs; the rest of Python stays as it is here.
WITHOUT_POSIX = """
import os, sys
sys.modules['fcntl'] = None
del os.killpg, os.setsid
sys.path[:0] = [r'{root}/runtime', r'{root}/scripts']
"""


def script(body, *args):
    return subprocess.run(
        [sys.executable, '-B', '-c', WITHOUT_POSIX.format(root=ROOT) + body, *map(str, args)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_a_run_is_refused_without_creating_its_directory(tmp_path):
    target = tmp_path / 'run'
    done = script(
        """
import json
import editing_runtime as rt
try:
    rt.run({'operation': 'media-inspect'}, sys.argv[1], rt.Tools('/no/ffmpeg', '/no/ffprobe'))
except rt.ContractError as error:
    print(json.dumps([str(error), error.code, error.retryable, error.details['missing'], error.hint]))
""",
        target,
    )
    message, code, retryable, missing, hint = json.loads(done.stdout)
    assert message == 'PLATFORM_UNSUPPORTED: ' + sys.platform and code == 'PLATFORM_UNSUPPORTED'
    assert retryable is False and missing == ['killpg', 'setsid', 'fcntl'] and 'WSL' in hint
    assert not target.exists()


def test_the_command_line_reports_the_code(tmp_path):
    request = tmp_path / 'request.json'
    request.write_text('{"operation": "media-inspect"}')
    done = script(
        """
import runpy
sys.argv = ['editing_runtime.py', 'run', '--request', sys.argv[1], '--work-dir', sys.argv[2]]
runpy.run_path(r'%s', run_name='__main__')
"""
        % (ROOT / 'runtime/editing_runtime.py'),
        request,
        tmp_path / 'run',
    )
    assert done.returncode == 1 and json.loads(done.stdout)['error'].startswith('PLATFORM_UNSUPPORTED: ')
    assert [p.name for p in tmp_path.iterdir()] == ['request.json']


def test_reading_and_diagnosing_still_work(tmp_path):
    done = script(
        """
import json
import mcp_server
listed = mcp_server.call_tool('list_skills', {})
report = mcp_server.call_tool('diagnose_installation', {})
print(json.dumps([len(listed['entries']), json.dumps(report).count('fcntl') > 0]))
"""
    )
    assert json.loads(done.stdout) == [69, True], done.stderr
