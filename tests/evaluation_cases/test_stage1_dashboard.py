"""R1.15: the stage-1 dashboard reads facts and receipts, and says NOT_RECORDED for what is missing."""

import importlib.util
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('stage1_dashboard', ROOT / 'evals' / 'dashboard' / 'stage1.py')
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)


def test_facts_without_runs_are_not_invented():
    data = dashboard.collect(generated='2026-12-02')
    build = data['build']
    assert build['tiers']['drilldown'] <= 20 and build['entry_tokens'] <= build['entry_budget']
    assert len(build['packs']) == 3 and len(build['components']) == 6
    assert 'apply_style_plan' in build['intent_ops']['compiled']
    assert data['interface']['ledgers'] == {'ledgers': 0, 'note': 'NOT_RECORDED'}
    assert data['interface']['runs'] == {'attempts': 0, 'note': 'NOT_RECORDED'}
    assert data['experiments']['E6']['prereg'] and not data['experiments']['E6']['report']
    assert data['experiments']['E3']['state'] == 'cancelled'
    text = dashboard.render(data)
    assert '未记录' in text and '| E6 | 草案 |' in text


def test_ledgers_and_run_logs_are_counted(tmp_path):
    folder = tmp_path / 'w' / 'work.sqlite3.channel'
    folder.mkdir(parents=True)
    db = sqlite3.connect(folder / 'ledger.sqlite3')
    db.execute(
        'CREATE TABLE edits(edit_id TEXT PRIMARY KEY, intent_digest TEXT, intent TEXT, state TEXT, proposal TEXT, '
        'receipt TEXT, updated_at REAL)'
    )
    rows = [
        ('e1', 'committed', {'op': 'set_clip'}, {'readback': {'status': 'verified'}}),
        ('e2', 'committed', {'op': 'add_component'}, {'readback': {'status': 'contradiction'}}),
        ('e3', 'rejected', {'op': 'remove'}, {'rejection': {'code': 'FROZEN_TARGET_CHANGED'}}),
    ]
    for edit_id, state, intent, receipt in rows:
        db.execute(
            'INSERT INTO edits VALUES(?,?,?,?,?,?,?)',
            (edit_id, 'x', json.dumps(intent), state, None, json.dumps(receipt), 0),
        )
    db.commit()
    db.close()
    runs = tmp_path / 'runs'
    runs.mkdir()
    (runs / 'runs.jsonl').write_text(
        '\n'.join(
            json.dumps(r)
            for r in (
                # the fields evals/harness/run.py parse_usage writes: input and output, never a total
                {'experiment': 'E2', 'status': 'completed', 'usage': {'input_tokens': 800, 'output_tokens': 200}},
                {
                    'experiment': 'E2',
                    'status': 'completed',
                    'usage': {'input_tokens': 500, 'output_tokens': 'NOT_RECORDED'},
                },
                {
                    'experiment': 'E2',
                    'status': 'timeout',
                    'usage': {'input_tokens': 'NOT_RECORDED', 'output_tokens': 'NOT_RECORDED'},
                },
            )
        )
        + '\n',
        encoding='utf-8',
    )
    data = dashboard.collect([tmp_path / 'w'], [runs], generated='2026-12-02')
    ledger = data['interface']['ledgers']
    assert ledger['edits'] == {'committed': 2, 'rejected': 1} and ledger['rejection_rate'] == round(1 / 3, 4)
    assert ledger['contradiction_rate'] == 0.5 and ledger['rejection_codes'] == {'FROZEN_TARGET_CHANGED': 1}
    assert data['interface']['runs'] == {
        'attempts': 3,
        'status': {'completed': 2, 'timeout': 1},
        'tokens_recorded': 1,
        'tokens_mean': 1000,
    }
    assert data['experiments']['E2']['run_logs'] == 1
    # an experiment with runs is under way until its report is there
    (tmp_path / 'evals' / 'prereg').mkdir(parents=True)
    (tmp_path / 'evals' / 'prereg' / 'E2.md').write_text('# E2', encoding='utf-8')
    assert dashboard.experiment_facts(tmp_path, [runs])['E2']['state'] == 'running'
    (tmp_path / 'evals' / 'reports').mkdir()
    (tmp_path / 'evals' / 'reports' / 'E2.md').write_text('# E2', encoding='utf-8')
    assert dashboard.experiment_facts(tmp_path, [runs])['E2']['state'] == 'reported'


def test_the_report_block_is_replaced_in_place(tmp_path):
    report = tmp_path / 'stage-1.md'
    report.write_text(f'# 报告\n\n{dashboard.START}\nold\n{dashboard.END}\n\n## 下一节\n', encoding='utf-8')
    dashboard.write(dashboard.collect(generated='2026-12-02'), report, tmp_path / 'data.json')
    text = report.read_text(encoding='utf-8')
    assert 'old' not in text and text.count(dashboard.START) == 1 and text.endswith('## 下一节\n')
    assert json.loads((tmp_path / 'data.json').read_text(encoding='utf-8'))['schema'] == 'stage1-dashboard/1'
