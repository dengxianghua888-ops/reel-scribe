"""H4 batch runner: isolation, repeats, full denominator, usage parsing."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('eval_harness', ROOT / 'evals' / 'harness' / 'run.py')
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)
spec = importlib.util.spec_from_file_location('eval_summarize', ROOT / 'evals' / 'harness' / 'summarize.py')
summarize = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summarize)

FAKE_HOST = r'''
import json, os, subprocess, sys, time
from pathlib import Path
work, prompt, arm = Path(sys.argv[1]), Path(sys.argv[2]).read_text(encoding="utf-8"), sys.argv[3]
cache = Path(os.environ["XDG_CACHE_HOME"])
was_empty = not any(cache.iterdir())
(cache / "seen").write_text("x")
(work / "state.txt").write_text((work / "state.txt").read_text() + "edited by " + arm + "\n")
if "spawn" in prompt:  # a helper that would keep editing the work after the host is stopped
    subprocess.Popen([sys.executable, "-c", "import sys, time; time.sleep(1.5); "
                      "open(sys.argv[1], 'a').write('late write\\n')", str(work / "state.txt")],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(5)
if "sleep" in prompt:
    time.sleep(5)
if "stdin" in prompt:
    sys.stdin.read()
if "fail" in prompt:
    sys.exit(3)
print("log line")
usage = {"input_tokens": 10, "output_tokens": 5} if arm == "with-usage" else {}
print(json.dumps({"usage": usage, "cache_was_empty": was_empty}))
'''


class EvalHarness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'host.py').write_text(FAKE_HOST, encoding='utf-8')
        self.state = self.root / 'state'
        self.state.mkdir()
        (self.state / 'state.txt').write_text('frozen\n')

    def manifest(self, prompts, *, timeout=30):
        tasks = [
            {'id': 't' + str(i), 'prompt': p, 'initial_state': 'state', 'tree_sha256': harness.tree_sha256(self.state)}
            for i, p in enumerate(prompts)
        ]
        body = {
            'schema': 'eval-run-manifest/1',
            'experiment': 'E-test',
            'prereg': 'evals/prereg/TEMPLATE.md',
            'repeats': 3,
            'fixed': {'model': 'fake'},
            'host': {
                'command': [sys.executable, str(self.root / 'host.py'), '{workdir}', '{prompt_file}', '{arm}'],
                'timeout_s': timeout,
                'usage': 'stdout-json',
            },
            'arms': [{'id': 'with-usage'}, {'id': 'no-usage'}],
            'tasks': tasks,
        }
        path = self.root / 'manifest.json'
        path.write_text(json.dumps(body), encoding='utf-8')
        return path

    def test_isolated_repeats_keep_initial_state_and_record_usage_honestly(self):
        records, summary = harness.run(self.manifest(['ok', 'ok again']), self.root / 'out')
        self.assertEqual(len(records), 2 * 2 * 3)
        self.assertEqual(summary['with-usage'], {'attempts': 6, 'by_status': {'completed': 6}})
        self.assertEqual((self.state / 'state.txt').read_text(), 'frozen\n')
        self.assertEqual(len({r['workdir'] for r in records}), 12)
        for record in records:
            stdout = (self.root / 'out' / Path(record['workdir']).parent / 'stdout.txt').read_text()
            self.assertTrue(json.loads(stdout.strip().splitlines()[-1])['cache_was_empty'])
            self.assertNotEqual(record['final_state_sha256'], record['initial_state_sha256'])
            if record['arm'] == 'with-usage':
                self.assertEqual(record['usage']['input_tokens'], 10)
            else:
                self.assertEqual(record['usage']['input_tokens'], harness.NOT_RECORDED)
            self.assertEqual(record['usage']['tool_calls'], harness.NOT_RECORDED)

    def test_failures_and_timeouts_stay_in_the_denominator(self):
        records, summary = harness.run(self.manifest(['fail', 'sleep'], timeout=1), self.root / 'out')
        self.assertEqual(len(records), 12)
        statuses = {(r['task'], r['status']) for r in records}
        self.assertEqual(statuses, {('t0', 'host-error'), ('t1', 'timeout')})
        self.assertEqual(sum(v['attempts'] for v in summary.values()), 12)

    def test_a_timed_out_host_leaves_nothing_running_in_the_work(self):
        records, _ = harness.run(self.manifest(['spawn'], timeout=1), self.root / 'out')
        time.sleep(2)  # a surviving helper would have written by now
        for record in records:
            work = self.root / 'out' / record['workdir']
            self.assertEqual(record['status'], 'timeout')
            self.assertNotIn('late write', (work / 'state.txt').read_text())
            self.assertEqual(harness.tree_sha256(work), record['final_state_sha256'])

    def test_the_host_never_waits_on_the_stdin_of_whatever_started_the_batch(self):
        # `codex exec` reads an open stdin to the end first; a batch started from a pipe must not hold every run.
        batch = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / 'evals' / 'harness' / 'run.py'),
                str(self.manifest(['read stdin'], timeout=2)),
                '--out',
                str(self.root / 'out'),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            arms = json.loads(batch.stdout.read())['arms']
        finally:
            batch.stdin.close()
            batch.stdout.close()
            batch.wait()
        self.assertEqual([arm['by_status'] for arm in arms.values()], [{'completed': 3}, {'completed': 3}])

    def test_a_group_of_zombies_counts_as_stopped(self):
        # macOS answers EPERM, not ESRCH, while the reaped-later leader is the group's only member
        sent = []

        def killpg(pgid, sig):
            sent.append(sig)
            if sig == 0:
                raise PermissionError(1, 'Operation not permitted')

        original = harness.os.killpg
        harness.os.killpg = killpg
        try:
            harness._stop_group(12345, grace=0.2)
        finally:
            harness.os.killpg = original
        self.assertEqual(sent, [harness.signal.SIGTERM, 0])

    def test_a_relative_output_directory_reaches_the_host(self):
        # setup and host run with cwd=workdir; the paths handed to them must not be relative to the caller
        cwd = os.getcwd()
        os.chdir(self.root)
        try:
            _, summary = harness.run(self.manifest(['ok']), 'out-relative')
        finally:
            os.chdir(cwd)
        self.assertEqual(summary['with-usage']['by_status'], {'completed': 3})

    def test_documented_relative_output_works_from_nested_host_cwd(self):
        manifest = self.manifest(['ok'])
        body = json.loads(manifest.read_text(encoding='utf-8'))
        body['repeats'] = 1
        body['host']['setup'] = [
            sys.executable,
            '-c',
            "import sys; from pathlib import Path; assert Path(sys.argv[1]).is_file()",
            '{prompt_file}',
        ]
        manifest.write_text(json.dumps(body), encoding='utf-8')
        for name, out in [('relative', 'runs/relative'), ('absolute', str(self.root / 'runs' / 'absolute'))]:
            with self.subTest(out=name):
                proc = subprocess.run(
                    [sys.executable, str(ROOT / 'evals' / 'harness' / 'run.py'), manifest.name, '--out', out],
                    cwd=self.root,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(json.loads(proc.stdout)['arms']['with-usage']['by_status'], {'completed': 1})
                log = self.root / 'runs' / name / 'runs.jsonl'
                for line in log.read_text(encoding='utf-8').splitlines():
                    workdir = Path(json.loads(line)['workdir'])
                    self.assertFalse(workdir.is_absolute())
                    self.assertTrue((log.parent / workdir / 'state.txt').is_file())

    def test_changed_initial_state_is_refused(self):
        path = self.manifest(['ok'])
        (self.state / 'state.txt').write_text('changed\n')
        with self.assertRaisesRegex(harness.HarnessError, 'INITIAL_STATE_CHANGED'):
            harness.run(path, self.root / 'out')

    def test_output_directory_must_be_empty(self):
        out = self.root / 'out'
        out.mkdir()
        (out / 'old').write_text('x')
        with self.assertRaisesRegex(harness.HarnessError, 'OUTPUT_NOT_EMPTY'):
            harness.run(self.manifest(['ok']), out)

    def limited(self, prompts, **stop):
        path = self.manifest(prompts)
        body = json.loads(path.read_text(encoding='utf-8'))
        path.write_text(json.dumps({**body, 'stop': stop}), encoding='utf-8')
        return path

    def kept(self, name):
        path = self.root / 'out' / name
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None

    def test_rounds_are_complete_before_the_next_and_the_first_arm_changes(self):
        records, _ = harness.run(self.manifest(['ok', 'ok']), self.root / 'out', rounds=1)
        order = [(r['repeat'], r['task'], r['arm']) for r in records]
        first = [(1, 't0', 'with-usage'), (1, 't0', 'no-usage'), (1, 't1', 'no-usage'), (1, 't1', 'with-usage')]
        self.assertEqual(order, first)
        records, _ = harness.run(self.root / 'manifest.json', self.root / 'out', resume=True)
        self.assertEqual([(r['repeat'], r['task'], r['arm']) for r in records][:4], first)
        self.assertEqual([r['repeat'] for r in records], [1] * 4 + [2] * 4 + [3] * 4)
        self.assertEqual(len({r['workdir'] for r in records}), 12)
        self.assertEqual((self.kept('summary.json')['runs'], self.kept('summary.json')['stopped']), (12, None))

    def test_a_batch_that_was_cut_off_repeats_only_the_run_nobody_recorded(self):
        path, out = self.manifest(['ok']), self.root / 'out'
        harness.run(path, out, rounds=1)
        cut = out / 'runs/t0/no-usage/r2/work'
        cut.mkdir(parents=True)
        (cut / 'half').write_text('x')
        records, _ = harness.run(path, out, resume=True)
        self.assertEqual(len(records), 6)
        self.assertFalse((cut / 'half').exists())
        self.assertTrue((out / 'interrupted/t0-no-usage-r2-1/work/half').is_file())

    def test_only_the_same_manifest_goes_on(self):
        out = self.root / 'out'
        with self.assertRaisesRegex(harness.HarnessError, 'NOTHING_TO_RESUME'):
            harness.run(self.manifest(['ok']), out, resume=True)
        harness.run(self.manifest(['ok']), out, rounds=1)
        with self.assertRaisesRegex(harness.HarnessError, 'MANIFEST_CHANGED_SINCE_START'):
            harness.run(self.manifest(['ok, but other words']), out, resume=True)
        with self.assertRaisesRegex(harness.HarnessError, 'TASK_UNKNOWN'):
            harness.run(self.manifest(['ok']), self.root / 'other', only=['t9'])

    def test_a_token_limit_stops_the_batch_and_can_be_raised(self):
        out = self.root / 'out'
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
            code = harness.main([str(self.limited(['ok'], max_tokens=20)), '--out', str(out)])
        self.assertEqual((code, json.loads(printed.getvalue())['status']), (3, 'STOPPED'))
        self.assertEqual((self.kept('summary.json')['runs'], self.kept('summary.json')['tokens']), (4, 30))
        records, _ = harness.run(self.limited(['ok'], max_tokens=100), out, resume=True)
        self.assertEqual(len(records), 6)

    def test_failures_in_a_row_stop_the_batch_and_are_put_aside_not_lost(self):
        path, out = self.limited(['fail'], faults=3), self.root / 'out'
        records, _ = harness.run(path, out)
        self.assertEqual([r['status'] for r in records], ['host-error'] * 3)
        self.assertTrue(self.kept('summary.json')['stopped'].startswith('FAULTS_IN_A_ROW'))
        host = self.root / 'host.py'
        host.write_text(FAKE_HOST.replace('sys.exit(3)', 'pass'), encoding='utf-8')
        records, _ = harness.run(path, out, resume=True)
        self.assertEqual([r['status'] for r in records], ['completed'] * 6)
        aside = [json.loads(line) for line in (out / 'set-aside.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(
            [(r['arm'], r['repeat']) for r in aside], [('with-usage', 1), ('no-usage', 1), ('no-usage', 2)]
        )
        self.assertTrue(all((out / r['workdir'] / 'state.txt').is_file() for r in aside))

    def test_timeouts_stop_the_batch_but_stay_in_the_denominator(self):
        path, out = self.limited(['sleep'], faults=2), self.root / 'out'
        body = json.loads(path.read_text(encoding='utf-8'))
        body['host']['timeout_s'] = 0.5
        path.write_text(json.dumps(body), encoding='utf-8')
        self.assertEqual(len(harness.run(path, out)[0]), 2)
        self.assertEqual([r['repeat'] for r in harness.run(path, out, resume=True)[0]], [1, 1, 2, 2])
        self.assertFalse((out / 'set-aside.jsonl').exists())

    def test_stopping_the_batch_stops_the_host_it_was_running(self):
        path = self.manifest(['spawn'])
        batch = subprocess.Popen(
            [sys.executable, str(ROOT / 'evals/harness/run.py'), str(path), '--out', str(self.root / 'out')],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        state = self.root / 'out/runs/t0/with-usage/r1/work/state.txt'
        for _ in range(100):
            if state.is_file() and 'edited' in state.read_text():
                break
            time.sleep(0.05)
        batch.terminate()
        self.assertEqual(batch.wait(timeout=10), 143)
        time.sleep(2)
        self.assertNotIn('late write', state.read_text())

    def test_hash_state_needs_no_output_directory(self):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertEqual(harness.main(['--hash-state', str(self.state)]), 0)
        self.assertEqual(printed.getvalue().strip(), harness.tree_sha256(self.state))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            harness.main([str(self.manifest(['ok']))])


class UsageParsers(unittest.TestCase):
    def test_codex_jsonl_sums_turns_and_counts_tool_items(self):
        lines = [
            {'type': 'thread.started', 'thread_id': 'x'},
            {'type': 'turn.started'},
            {'type': 'item.completed', 'item': {'id': 'i0', 'type': 'reasoning', 'text': '...'}},
            {'type': 'item.completed', 'item': {'id': 'i1', 'type': 'mcp_tool_call', 'server': 's', 'tool': 't'}},
            {'type': 'item.completed', 'item': {'id': 'i2', 'type': 'command_execution', 'command': 'ls'}},
            {
                'type': 'turn.completed',
                'usage': {
                    'input_tokens': 100,
                    'cached_input_tokens': 40,
                    'output_tokens': 7,
                    'reasoning_output_tokens': 3,
                },
            },
            {'type': 'turn.started'},
            {
                'type': 'item.completed',
                'item': {
                    'id': 'i3',
                    'type': 'mcp_tool_call',
                    'status': 'failed',
                    'error': {'message': 'MCP tool call cancelled'},
                },
            },
            {
                'type': 'turn.completed',
                'usage': {
                    'input_tokens': 50,
                    'cached_input_tokens': 0,
                    'output_tokens': 5,
                    'reasoning_output_tokens': 0,
                },
            },
        ]
        usage = harness.parse_usage('\n'.join(json.dumps(x) for x in lines) + '\nnot json\n', 'codex-jsonl')
        self.assertEqual((usage['input_tokens'], usage['output_tokens'], usage['cached_input_tokens']), (150, 12, 40))
        self.assertEqual((usage['num_turns'], usage['tool_calls'], usage['mcp_tool_calls']), (2, 3, 2))
        self.assertEqual(usage['mcp_tool_calls_failed'], 1)
        self.assertEqual(usage['total_cost_usd'], harness.NOT_RECORDED)

    def test_codex_without_completed_turn_records_nothing(self):
        usage = harness.parse_usage(json.dumps({'type': 'turn.failed', 'error': {'message': 'x'}}), 'codex-jsonl')
        self.assertTrue(all(v == harness.NOT_RECORDED for v in usage.values()))

    def test_claude_result_object(self):
        def said(role, **block):
            return {'type': role, 'message': {'role': role, 'content': [block]}}

        init = {'type': 'system', 'subtype': 'init', 'mcp_servers': [{'name': 'lib', 'status': 'connected'}]}
        result = {
            'type': 'result',
            'result': 'done',
            'session_id': 's',
            'total_cost_usd': 0.42,
            'num_turns': 6,
            'usage': {
                'input_tokens': 900,
                'output_tokens': 80,
                'cache_read_input_tokens': 300,
                'cache_creation_input_tokens': 50,
            },
        }
        stream = '\n'.join(
            json.dumps(x)
            for x in (
                init,
                said('assistant', type='tool_use', id='a', name='Bash', input={}),
                said('user', type='tool_result', tool_use_id='a', is_error=True, content='x'),
                said('assistant', type='tool_use', id='b', name='mcp__lib__work_read', input={}),
                said('user', type='tool_result', tool_use_id='b', content='ok'),
                said('assistant', type='tool_use', id='c', name='mcp__lib__edit_apply', input={}),
                said('user', type='tool_result', tool_use_id='c', is_error=True, content='refused'),
                said('assistant', type='text', text='done'),
                result,
            )
        )
        usage = harness.parse_usage(stream, 'claude-json')
        # Input counts the cached parts, as Codex reports it; cached_input_tokens says how much of it was read back.
        self.assertEqual((usage['input_tokens'], usage['output_tokens'], usage['cached_input_tokens']), (1250, 80, 300))
        self.assertEqual((usage['num_turns'], usage['total_cost_usd']), (6, 0.42))
        self.assertEqual((usage['tool_calls'], usage['mcp_tool_calls'], usage['mcp_tool_calls_failed']), (3, 2, 1))
        self.assertEqual(harness.parse_usage(json.dumps(result), 'claude-json')['tool_calls'], harness.NOT_RECORDED)
        bare = harness.parse_usage(json.dumps({'result': 'done', 'total_cost_usd': 0.1}), 'claude-json')
        self.assertEqual((bare['total_cost_usd'], bare['input_tokens']), (0.1, harness.NOT_RECORDED))

    def test_a_refused_approval_is_a_fault_of_the_configuration_and_a_refused_edit_is_not(self):
        def call(**item):
            return json.dumps(
                {'type': 'item.completed', 'item': {'type': 'mcp_tool_call', 'tool': 'work_commit', **item}}
            )

        words = 'MCP tool call cancelled: interactive approval is unavailable in exec mode'  # Codex CLI 0.179.0
        refused = call(status='failed', error={'message': words})
        self.assertEqual(harness.host_fault(refused, 'codex-jsonl'), 'MCP_APPROVAL_REFUSED: work_commit')
        edit = call(status='failed', error=None, result={'content': [{'text': 'AUDIO_REVIEW_SCOPE_REQUIRED'}]})
        self.assertIsNone(harness.host_fault(edit, 'codex-jsonl'))
        self.assertIsNone(harness.host_fault(call(status='completed'), 'codex-jsonl'))

    def test_a_claude_run_without_its_tools_is_a_host_error(self):
        def init(status):
            return json.dumps({'type': 'system', 'subtype': 'init', 'mcp_servers': [{'name': 'lib', 'status': status}]})

        self.assertEqual(harness.host_fault(init('failed'), 'claude-json'), 'MCP_SERVER_NOT_CONNECTED: lib')
        self.assertIsNone(harness.host_fault(init('connected'), 'claude-json'))
        self.assertIsNone(harness.host_fault(init('failed'), 'codex-jsonl'))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'state').mkdir()
            (root / 'state/a.txt').write_text('a', encoding='utf-8')
            manifest = {
                'schema': 'eval-run-manifest/1',
                'experiment': 'X',
                'repeats': 1,
                'fixed': {},
                'arms': [{'id': 'a'}],
                'host': {
                    'command': ['echo', init('failed').replace('{', '{{').replace('}', '}}')],
                    'usage': 'claude-json',
                },
                'tasks': [
                    {
                        'id': 't',
                        'prompt': 'p',
                        'initial_state': 'state',
                        'tree_sha256': harness.tree_sha256(root / 'state'),
                    }
                ],
            }
            (root / 'm.json').write_text(json.dumps(manifest), encoding='utf-8')
            records, _ = harness.run(root / 'm.json', root / 'out')
            self.assertEqual((records[0]['status'], records[0]['exit_code']), ('host-error', 0))
            self.assertIn(
                'MCP_SERVER_NOT_CONNECTED', next((root / 'out').rglob('stderr.txt')).read_text(encoding='utf-8')
            )

    def test_generic_hosts_keep_a_fractional_cost(self):
        usage = harness.parse_usage(
            json.dumps({'usage': {'input_tokens': 120, 'output_tokens': 30, 'total_cost_usd': 0.42}}), 'stdout-json'
        )
        self.assertEqual((usage['input_tokens'], usage['output_tokens'], usage['total_cost_usd']), (120, 30, 0.42))
        odd = harness.parse_usage(json.dumps({'usage': {'input_tokens': 1.5, 'total_cost_usd': -1}}), 'stdout-json')
        self.assertEqual((odd['input_tokens'], odd['total_cost_usd']), (harness.NOT_RECORDED, harness.NOT_RECORDED))

    def test_unknown_mode_records_nothing(self):
        self.assertTrue(
            all(v == harness.NOT_RECORDED for v in harness.parse_usage('{"usage": {"input_tokens": 1}}', None).values())
        )


class Summaries(unittest.TestCase):
    @staticmethod
    def run_record(task, arm, repeat, status='completed', tokens=100):
        return {
            'task': task,
            'arm': arm,
            'repeat': repeat,
            'status': status,
            'duration_s': 2.0,
            'usage': {'input_tokens': tokens, 'output_tokens': harness.NOT_RECORDED, 'tool_calls': 4},
        }

    def test_denominators_pass_k_and_violation_bound(self):
        runs = [self.run_record(t, 'composite', r) for t in ('t1', 't2') for r in (1, 2, 3)]
        runs[5]['status'] = 'timeout'
        verdicts = [
            {
                'task': r['task'],
                'arm': r['arm'],
                'repeat': r['repeat'],
                'pass': True,
                'locked_violation': False,
                'failure_class': None,
            }
            for r in runs[:5]
        ]
        verdicts[1].update({'pass': False, 'failure_class': 'wrong-parameters'})
        out = summarize.summarise(runs, verdicts)['composite']
        self.assertEqual(out['attempts'], 6)
        self.assertEqual(out['missing_verdicts'], 1)
        self.assertAlmostEqual(out['pass_rate'], 4 / 6)
        self.assertEqual((out['pass_at_k'], out['pass_hat_k']), (1.0, 0.0))
        self.assertEqual(out['failure_classes'], {'wrong-parameters': 1})
        self.assertEqual(out['locked_violations'], 0)
        self.assertAlmostEqual(out['violation_rate_upper_95'], 1 - 0.025 ** (1 / 5), places=6)
        self.assertEqual(out['output_tokens'], {'recorded': 0, 'not_recorded': 6, 'total': None, 'median': None})
        self.assertEqual(out['input_tokens']['total'], 600)

    def test_zero_violations_over_180_runs_bounds_rate_near_two_percent(self):
        self.assertAlmostEqual(summarize.violation_upper_bound(0, 180), 1 - 0.025 ** (1 / 180), places=6)
        self.assertLess(summarize.violation_upper_bound(0, 180), 0.021)
        self.assertLess(summarize.violation_upper_bound(0, 300), 0.0123)

    def test_duplicate_verdict_cannot_hide_a_locked_violation(self):
        run = self.run_record('t1', 'a', 1)
        verdict = {
            'task': 't1',
            'arm': 'a',
            'repeat': 1,
            'pass': False,
            'locked_violation': True,
            'failure_class': 'frozen-constraint-overridden',
        }
        replacement = dict(verdict, locked_violation=False, failure_class=None)
        with self.assertRaisesRegex(ValueError, 'DUPLICATE_VERDICT'):
            summarize.summarise([run], [verdict, replacement])

    def test_duplicate_run_cannot_inflate_the_denominator(self):
        run = self.run_record('t1', 'a', 1)
        with self.assertRaisesRegex(ValueError, 'DUPLICATE_RUN'):
            summarize.summarise([run, run], [])

    def test_locked_violation_cannot_be_counted_as_a_pass(self):
        run = self.run_record('t1', 'a', 1)
        verdict = {
            'task': 't1',
            'arm': 'a',
            'repeat': 1,
            'pass': True,
            'locked_violation': True,
            'failure_class': 'frozen-constraint-overridden',
        }
        report = summarize.summarise([run], [verdict])['a']
        self.assertEqual(report['pass_rate'], 0)
        self.assertEqual(report['locked_violations'], 1)
        self.assertEqual(report['failure_classes'], {'frozen-constraint-overridden': 1})

    def test_unknown_runs_and_classes_are_refused(self):
        runs = [self.run_record('t1', 'a', 1)]
        with self.assertRaisesRegex(ValueError, 'VERDICT_FOR_UNKNOWN_RUN'):
            summarize.summarise(runs, [{'task': 't9', 'arm': 'a', 'repeat': 1, 'pass': True}])
        with self.assertRaisesRegex(ValueError, 'FAILURE_CLASS_UNKNOWN'):
            summarize.summarise(
                runs, [{'task': 't1', 'arm': 'a', 'repeat': 1, 'pass': False, 'failure_class': 'bad-luck'}]
            )


if __name__ == '__main__':
    unittest.main()
