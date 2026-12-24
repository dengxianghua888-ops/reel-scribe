"""Routing-set annotation helpers: blind sheets and Cohen's kappa."""

import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('annotate', ROOT / 'evals' / 'routing' / 'annotate.py')
annotate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(annotate)


class RoutingAnnotation(unittest.TestCase):
    def test_dev_set_shape(self):
        cases = annotate.load_cases()
        self.assertEqual(len(cases), 160)
        self.assertEqual(len({c['id'] for c in cases}), 160)
        self.assertEqual(len({c['query'] for c in cases}), 160)
        self.assertEqual({c['split'] for c in cases}, {'dev'})
        counts = {}
        for c in cases:
            counts[c['category']] = counts.get(c['category'], 0) + 1
        self.assertEqual(
            counts, {'single-op': 27, 'multi-op': 27, 'judgment': 27, 'mixed': 27, 'ask-or-refuse': 26, 'revision': 26}
        )

    def test_sheet_hides_category_and_orders_per_annotator(self):
        cases = annotate.load_cases()
        a = annotate.sheet_rows(cases, 'A')
        b = annotate.sheet_rows(cases, 'B')
        self.assertEqual(a, annotate.sheet_rows(cases, 'A'))
        self.assertNotEqual([r['id'] for r in a], [r['id'] for r in b])
        self.assertEqual(sorted(r['id'] for r in a), sorted(c['id'] for c in cases))
        self.assertTrue(all('category' not in r and r['delivery_mode'] == '' for r in a))

    def test_kappa_values(self):
        self.assertEqual(annotate.cohen_kappa(list('aabb'), list('aabb')), 1.0)
        self.assertAlmostEqual(annotate.cohen_kappa(list('aabb'), list('abab')), 0.0)
        self.assertAlmostEqual(annotate.cohen_kappa(list('aaab'), list('aaba')), -1 / 3)

    def test_kappa_report_requires_full_labels_and_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = annotate.sheet_rows(annotate.load_cases()[:4], 'A')
            paths = []
            for name, modes in (
                ('a', ['render', 'render', 'analysis', 'revision']),
                ('b', ['render', 'render', 'analysis', 'revision']),
            ):
                for row, mode in zip(rows, modes, strict=False):
                    row.update(delivery_mode=mode, scenario='atomic-only', should_ask='no', refusal='none')
                path = Path(tmp) / (name + '.csv')
                annotate.write_sheet(rows, path)
                paths.append(path)
            report = annotate.kappa_report(*paths)
            self.assertTrue(report['usable'])
            with open(paths[1], encoding='utf-8-sig', newline='') as f:
                rows_b = list(csv.DictReader(f))
            rows_b[0]['refusal'] = ''
            annotate.write_sheet(rows_b, paths[1])
            report = annotate.kappa_report(*paths)
            self.assertFalse(report['usable'])
            self.assertEqual(report['fields']['refusal']['unlabelled'], 1)
            json.dumps(report, ensure_ascii=False)


if __name__ == '__main__':
    unittest.main()
