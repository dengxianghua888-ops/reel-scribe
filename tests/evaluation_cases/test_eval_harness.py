"""H4 batch runner: isolation, repeats, full denominator, usage parsing."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('eval_harness', ROOT / 'evals' / 'harness' / 'run.py')
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)

FAKE_HOST = r'''
import json, os, sys, time
from pathlib import Path
work, prompt, arm = Path(sys.argv[1]), Path(sys.argv[2]).read_text(encoding="utf-8"), sys.argv[3]
cache = Path(os.environ["XDG_CACHE_HOME"])
was_empty = not any(cache.iterdir())
(cache / "seen").write_text("x")
(work / "state.txt").write_text((work / "state.txt").read_text() + "edited by " + arm + "\n")
if "sleep" in prompt:
    time.sleep(5)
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
        tasks = [{'id': 't' + str(i), 'prompt': p, 'initial_state': 'state',
                  'tree_sha256': harness.tree_sha256(self.state)} for i, p in enumerate(prompts)]
        body = {'schema': 'eval-run-manifest/1', 'experiment': 'E-test', 'prereg': 'evals/prereg/TEMPLATE.md',
                'repeats': 3, 'fixed': {'model': 'fake'},
                'host': {'command': [sys.executable, str(self.root / 'host.py'), '{workdir}', '{prompt_file}', '{arm}'],
                         'timeout_s': timeout, 'usage': 'stdout-json'},
                'arms': [{'id': 'with-usage'}, {'id': 'no-usage'}], 'tasks': tasks}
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


if __name__ == '__main__':
    unittest.main()
