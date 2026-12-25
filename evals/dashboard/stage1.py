#!/usr/bin/env python3
"""Stage-1 dashboard (architecture v2 R1.15): facts from the code, the experiment records and receipts.

Collects only what can be read, never estimates:
  build        tool surfaces per tier, entry size, scenario cards, packs, components, golden frames,
               write-channel operations compiled or not, default exposure and activation state;
  experiments  for E1-E7: preregistration, run log and report present or not;
  interface    from Work ledgers (<store>.channel/ledger.sqlite3) found under --stores: edits by state,
               rejection rate and codes, readback levels, operations; from harness run logs
               (runs.jsonl) under --runs: attempts by status and recorded usage (tokens = input + output, only where
               the host reported both).

Missing data is NOT_RECORDED, never zero. Writes stage-1-dashboard.json and replaces the block
between the dashboard markers in docs/architecture-v2/reports/stage-1.md.

  python3 evals/dashboard/stage1.py [--stores DIR ...] [--runs DIR ...] [--check]
"""

import argparse
import collections
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
REPORT = ROOT / 'docs' / 'architecture-v2' / 'reports' / 'stage-1.md'
DATA = ROOT / 'docs' / 'architecture-v2' / 'reports' / 'stage-1-dashboard.json'
START, END = '<!-- dashboard:start -->', '<!-- dashboard:end -->'
EXPERIMENTS = ('E1', 'E2', 'E3', 'E5', 'E6', 'E7')
NR = 'NOT_RECORDED'
STATE_NAMES = {
    'reported': '有报告',
    'cancelled': '已取消',
    'running': '运行中',
    'preregistered': '已预注册',
    'prereg-draft': '预注册草案，未运行',
    'not started': '未开始',
}


def build_facts(root=ROOT):
    import card_index
    import tool_groups
    import write_channel

    surface = json.loads((root / 'contracts' / 'tool-surface.json').read_text(encoding='utf-8'))
    entry = (root / 'skills-v2' / 'editing-skill-library' / 'SKILL.md').read_text(encoding='utf-8')
    registry = json.loads((root / 'registry' / 'skills.json').read_text(encoding='utf-8'))
    layers = collections.Counter(row.get('layer') for row in registry['entries'])
    cards = {p.parent.name: p.stat().st_size for p in sorted((root / 'skills-v2' / 'cards').glob('*/SKILL.md'))}
    golden = sorted(p.name for p in (root / 'tests' / 'runtime' / 'fixtures' / 'golden').glob('*.png'))
    packs = [
        p.stem
        for p in sorted((root / 'styles' / 'packs').glob('*.json'))
        if not json.loads(p.read_text(encoding='utf-8')).get('abstract')
    ]
    return {
        'default_exposure': surface['default_exposure'],
        'v2_activated': bool(surface.get('v2_activated')),
        'tiers': {t: tool_groups.surface(t)['tools'] for t in tool_groups.TIERS},
        'entry_tokens': card_index.estimate_tokens(entry),
        'entry_budget': 3000,
        'registry': {'atomic': layers['atomic'], 'complex': layers['complex']},
        'cards_bytes': cards,
        'packs': packs,
        'components': sorted(
            p.parent.name for p in (root / 'styles' / 'facets' / 'components').glob('*/component.json')
        ),
        'golden_frames': len(golden),
        'intent_ops': {
            'compiled': sorted(set(write_channel.PARAMS) - set(write_channel.NOT_YET)),
            'not_yet': sorted(write_channel.NOT_YET),
        },
    }


def experiment_facts(root=ROOT, runs=()):
    out = {}
    for name in EXPERIMENTS:
        prereg = root / 'evals' / 'prereg' / f'{name}.md'
        report = root / 'evals' / 'reports' / f'{name}.md'
        logs = [
            p
            for d in runs
            for p in Path(d).rglob('runs.jsonl')
            if any(
                json.loads(line).get('experiment') == name
                for line in p.read_text(encoding='utf-8').splitlines()
                if line.strip()
            )
        ]
        head = prereg.read_text(encoding='utf-8')[:400] if prereg.is_file() else ''
        cancelled, draft = '已取消' in head, '草案' in head
        state = (
            'reported'
            if report.is_file()
            else 'cancelled'
            if cancelled
            else 'running'
            if logs
            else 'prereg-draft'
            if draft
            else 'preregistered'
            if prereg.is_file()
            else 'not started'
        )
        out[name] = {
            'prereg': prereg.is_file(),
            'draft': draft,
            'run_logs': len(logs),
            'report': report.is_file(),
            'state': state,
        }
    return out


def ledger_metrics(stores):
    ledgers = sorted({p for d in stores for p in Path(d).rglob('ledger.sqlite3') if p.parent.name.endswith('.channel')})
    if not ledgers:
        return {'ledgers': 0, 'note': NR}
    states, codes, readback, ops = (
        collections.Counter(),
        collections.Counter(),
        collections.Counter(),
        collections.Counter(),
    )
    for path in ledgers:
        db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            for state, intent, receipt in db.execute('SELECT state, intent, receipt FROM edits'):
                states[state] += 1
                ops[json.loads(intent).get('op', '?')] += 1
                if receipt:
                    data = json.loads(receipt)
                    if data.get('rejection'):
                        codes[data['rejection']['code']] += 1
                    if data.get('readback'):
                        readback[data['readback'].get('status', '?')] += 1
        finally:
            db.close()
    decided = states['committed'] + states['rejected']
    return {
        'ledgers': len(ledgers),
        'edits': dict(states),
        'operations': dict(ops.most_common()),
        'rejection_rate': round(states['rejected'] / decided, 4) if decided else NR,
        'rejection_codes': dict(codes.most_common()),
        'readback': dict(readback),
        'contradiction_rate': round(readback['contradiction'] / sum(readback.values()), 4) if readback else NR,
    }


def _total_tokens(record):
    """input + output tokens as evals/harness/run.py records them (parse_usage); None unless both were reported."""
    usage = record.get('usage') or {}
    counts = [usage.get('input_tokens'), usage.get('output_tokens')]
    if all(isinstance(c, int) and not isinstance(c, bool) and c >= 0 for c in counts):
        return sum(counts)
    return None


def run_metrics(runs):
    records = [
        json.loads(line)
        for d in runs
        for p in Path(d).rglob('runs.jsonl')
        for line in p.read_text(encoding='utf-8').splitlines()
        if line.strip()
    ]
    if not records:
        return {'attempts': 0, 'note': NR}
    status = collections.Counter(r.get('status') for r in records)
    known = [t for t in map(_total_tokens, records) if t is not None]
    return {
        'attempts': len(records),
        'status': dict(status),
        'tokens_recorded': len(known),
        'tokens_mean': round(sum(known) / len(known)) if known else NR,
    }


def render(data):
    b, e = data['build'], data['experiments']
    lines = [
        f'数据生成于 {data["generated"]}，由 `evals/dashboard/stage1.py` 写入；缺的数据写“未记录”，不按零计。',
        '',
        '| 项 | 现在 |',
        '| --- | --- |',
        f'| 默认工具档 / v2 已启用 | `{b["default_exposure"]}` / {"是" if b["v2_activated"] else "否（入口比较后不采用）"} |',
        f'| 各档工具数 | atomic {b["tiers"]["atomic"]}、composite {b["tiers"]["composite"]}、drilldown {b["tiers"]["drilldown"]}（上限 20） |',
        f'| v2 入口常驻（估算 token） | {b["entry_tokens"]} / {b["entry_budget"]} |',
        f'| 注册表 | 原子 {b["registry"]["atomic"]}、场景工作流 {b["registry"]["complex"]} |',
        '| 两张活跃场景卡（字节） | ' + '、'.join(f'{k} {v}' for k, v in b['cards_bytes'].items()) + ' |',
        f'| 风格最小集 | 包 {len(b["packs"])}、组件 {len(b["components"])}、黄金帧 {b["golden_frames"]} |',
        f'| 写入通道已编译的操作 | {len(b["intent_ops"]["compiled"])} 个；未编译：'
        + ('、'.join(b['intent_ops']['not_yet']) or '无')
        + ' |',
        '',
        '| 实验 | 预注册 | 运行记录 | 报告 | 状态 |',
        '| --- | --- | --- | --- | --- |',
    ]
    for name, x in e.items():
        lines.append(
            f'| {name} | {"草案" if x["draft"] else "有" if x["prereg"] else "无"} | {x["run_logs"] or "无"} | '
            f'{"有" if x["report"] else "无"} | {STATE_NAMES[x["state"]]} |'
        )
    ledger, runs = data['interface']['ledgers'], data['interface']['runs']
    lines += ['', '| 接口与体验指标（05 章 §一） | 现在 |', '| --- | --- |']
    if ledger.get('ledgers'):
        lines += [
            f'| 写入（作品账本 {ledger["ledgers"]} 个） | '
            + '、'.join(f'{k} {v}' for k, v in ledger['edits'].items())
            + ' |',
            f'| 拒绝率 | {ledger["rejection_rate"]} |',
            f'| 读回矛盾率 | {ledger["contradiction_rate"]} |',
        ]
    else:
        lines.append('| 写入、拒绝率、读回矛盾率 | 未记录（还没有真实任务的作品账本） |')
    if runs.get('attempts'):
        lines.append(
            f'| 批跑尝试 | {runs["attempts"]}：' + '、'.join(f'{k} {v}' for k, v in runs['status'].items()) + ' |'
        )
    else:
        lines.append(
            '| 每任务写入调用数、pass^3、首版可交付率、修订轮数、关键调用延迟 | 未记录（等 E2、E5、E6 运行） |'
        )
    return '\n'.join(lines)


def collect(stores=(), runs=(), root=ROOT, generated=None):
    import datetime

    return {
        'schema': 'stage1-dashboard/1',
        'generated': generated or datetime.date.today().isoformat(),
        'build': build_facts(root),
        'experiments': experiment_facts(root, runs),
        'interface': {'ledgers': ledger_metrics(stores), 'runs': run_metrics(runs)},
    }


def write(data, report=REPORT, path=DATA):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    text = report.read_text(encoding='utf-8')
    head, _, rest = text.partition(START)
    _, _, tail = rest.partition(END)
    report.write_text(f'{head}{START}\n{render(data)}\n{END}{tail}', encoding='utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--stores', nargs='*', default=[])
    parser.add_argument('--runs', nargs='*', default=[])
    parser.add_argument('--check', action='store_true', help='print, do not write')
    args = parser.parse_args(argv)
    data = collect(args.stores, args.runs)
    if args.check:
        print(render(data))
    else:
        write(data)
        print(json.dumps({'status': 'OK', 'report': str(REPORT), 'data': str(DATA)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
