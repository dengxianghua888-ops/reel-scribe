import unittest
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    'e7_score_gate', Path(__file__).resolve().parents[2] / 'evals/e7/score.py'
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
score = module.score


def fixture():
    items = [
        {'item_id': k, 'category': 'deliverable' if k.startswith('d') else 'ab'} for k in ['a1', 'a2', 'd1', 'd2', 'd3']
    ]
    key = {'items': {k: {'pack_side': 'A'} if k.startswith('a') else {} for k in ['a1', 'a2', 'd1', 'd2', 'd3']}}
    labels = {'a1': 'A', 'a2': 'B', 'd1': 'yes', 'd2': 'no', 'd3': 'yes'}
    model = [{'ask_id': k + '-1', 'answer': v} for k, v in labels.items()] + [
        {'ask_id': 'a1-2', 'answer': 'A'},
        {'ask_id': 'a2-2', 'answer': 'B'},
    ]
    return items, key, labels, model


class Gate(unittest.TestCase):
    def test_complete(self):
        items, key, labels, model = fixture()
        self.assertTrue(score(items, key, labels, labels, {}, model, rounds=15)['decision']['prescreen_allowed'])

    def test_missing_model_responses(self):
        items, key, labels, model = fixture()
        model = [x for x in model if x['ask_id'] not in ('a2-2', 'd3-1')]
        self.assertFalse(score(items, key, labels, labels, {}, model, rounds=15)['decision']['prescreen_allowed'])

    def test_invalid_response(self):
        items, key, labels, model = fixture()
        model[-1]['answer'] = 'unparseable'
        self.assertFalse(score(items, key, labels, labels, {}, model, rounds=15)['decision']['prescreen_allowed'])

    def test_missing_human_adjudication(self):
        items, key, labels, model = fixture()
        self.assertFalse(
            score(items, key, labels, dict(labels, d3='no'), {}, model, rounds=15)['decision']['prescreen_allowed']
        )

    def test_malformed_content_label_is_not_a_success(self):
        items, key, labels, model = fixture()
        items += [{'item_id': 'c1', 'category': 'content'}]
        key['items']['c1'] = {'answers': {'q': 'A'}}
        labels['c1'] = '{bad json'
        model.append({'ask_id': 'c1-1', 'answer': {'q': 'A'}})
        self.assertFalse(score(items, key, labels, labels, {}, model, rounds=15)['decision']['prescreen_allowed'])

    def test_low_human_agreement_in_pooled_category_blocks_prescreen(self):
        for category, overrides in [
            ('ab', {'a1': 'B', 'a2': 'A'}),
            ('deliverable', {'d1': 'no', 'd2': 'yes', 'd3': 'no'}),
        ]:
            with self.subTest(category=category):
                items, key, labels, model = fixture()
                adjudicated = {k: labels[k] for k in overrides}
                report = score(items, key, labels, dict(labels, **overrides), adjudicated, model, rounds=15)
                self.assertTrue(report['decision']['complete_evidence'])
                self.assertEqual(report['categories']['pooled']['kappa'], 1.0)
                self.assertEqual(report['flip']['rate'], 0.0)
                self.assertEqual(report['decision']['categories_not_adopted'], [category])
                self.assertFalse(report['decision']['prescreen_allowed'])

    def test_only_content_low_agreement_does_not_block_pooled_decision(self):
        items, key, labels, model = fixture()
        other = dict(labels)
        for i, answer in enumerate(['A', 'B']):
            iid = f'c{i}'
            items.append({'item_id': iid, 'category': 'content'})
            key['items'][iid] = {'answers': {'q': 'A'}}
            labels[iid] = {'q': answer}
            other[iid] = {'q': 'B' if answer == 'A' else 'A'}
            model.append({'ask_id': f'{iid}-1', 'answer': labels[iid]})
        report = score(items, key, labels, other, {k: labels[k] for k in ['c0', 'c1']}, model, rounds=15)
        self.assertEqual(report['decision']['categories_not_adopted'], ['content'])
        self.assertTrue(report['decision']['prescreen_allowed'])

    def test_duplicate_model_response(self):
        items, key, labels, model = fixture()
        self.assertFalse(
            score(items, key, labels, labels, {}, model + [model[0]], rounds=15)['decision']['prescreen_allowed']
        )

    def test_complete_content_with_adjudication(self):
        items, key, labels, model = fixture()
        items += [{'item_id': 'c1', 'category': 'content'}]
        key['items']['c1'] = {'answers': {'q': 'A', 'q2': 'B'}}
        labels['c1'] = '{"q":"A","q2":"B"}'
        other = dict(labels, c1='{"q":"C","q2":"B"}')
        model.append({'ask_id': 'c1-1', 'answer': {'q': 'A', 'q2': 'B'}})
        report = score(items, key, labels, other, {'c1': labels['c1']}, model, rounds=15)
        self.assertTrue(report['decision']['prescreen_allowed'])
        self.assertEqual(report['categories']['content']['agreement'], 1.0)


if __name__ == '__main__':
    unittest.main()
