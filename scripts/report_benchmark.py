#!/usr/bin/env python3
"""Offline receipt observations, not authenticated performance or billing claims."""

import argparse
import hashlib
import json
from pathlib import Path

UNKNOWN = 'NOT_RECORDED'


def tool_calls(d):
    calls = d.get('tool_calls')
    if calls is None:
        return None
    if not isinstance(calls, list):
        raise ValueError('RECEIPT_TOOL_CALLS_INVALID')
    counts = {}
    for call in calls:
        if not isinstance(call, dict) or not isinstance(call.get('executable'), str):
            raise ValueError('RECEIPT_TOOL_CALL_INVALID')
        counts[call['executable']] = counts.get(call['executable'], 0) + 1
    return counts


def timing(d):
    """Runtime 0.18.0-dev receipts carry their own clock and tool-call trace; older ones do not."""
    elapsed = d.get('elapsed_seconds', UNKNOWN)
    if elapsed != UNKNOWN and (isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or elapsed < 0):
        raise ValueError('RECEIPT_ELAPSED_INVALID')
    counts, omitted = tool_calls(d), d.get('tool_calls_omitted', 0)
    # A capped trace still knows how many calls there were, but not which tools the rest ran.
    complete = counts is not None and not omitted
    return {
        'runtime_version': d.get('runtime_version', UNKNOWN),
        'elapsed_seconds': elapsed,
        'tool_calls': UNKNOWN if counts is None else sum(counts.values()) + omitted,
        'ffmpeg_invocations': counts.get('ffmpeg', 0) if complete else UNKNOWN,
        'tool_calls_by_executable': counts if complete else UNKNOWN,
    }


def total(entries, key):
    values = [e[key] for e in entries]
    if not values or any(v == UNKNOWN for v in values):
        return UNKNOWN
    if key == 'tool_calls_by_executable':
        return {name: sum(v.get(name, 0) for v in values) for name in sorted(set().union(*values))}
    return round(sum(values), 6) if key == 'elapsed_seconds' else sum(values)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def unique(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError('DUPLICATE_JSON_KEY')
        d[k] = v
    return d


def parse(data):
    return json.loads(
        data, object_pairs_hook=unique, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('NONFINITE'))
    )


def inside(root, path):
    p = Path(path)
    if not p.is_absolute():
        p = root / p
    if p.is_symlink() or not p.resolve().is_relative_to(root):
        raise ValueError('OUTSIDE_EVIDENCE_ROOT')
    return p.resolve(strict=True)


def report(root, refs):
    root = Path(root).resolve(strict=True)
    evidence, seen, attempts, events, media = [], set(), {}, [], []
    named = set()

    def bound(path, expected):
        p = inside(root, path)
        if sha(p) != expected:
            raise ValueError('EVIDENCE_HASH_MISMATCH')
        return p

    def bound_json(path, expected):
        p = inside(root, path)
        data = p.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("EVIDENCE_HASH_MISMATCH")
        return p, parse(data)

    def receipt(p, expected):
        p, d = bound_json(p, expected)
        if str(p) in seen:
            return
        seen.add(str(p))
        if d.get('schema') != 'operation-receipt/1':
            raise ValueError('RECEIPT_SCHEMA')
        evidence.append(
            {
                'path': str(p),
                'sha256': expected,
                'operation': d.get('operation'),
                'status': d.get('status'),
                **timing(d),
            }
        )
        artifacts = {}
        for a in d.get('artifacts', []):
            ap = inside(root, p.parent / a['path'])
            if ap in artifacts:
                raise ValueError('DUPLICATE_ARTIFACT')
            bound(ap, a['sha256'])
            if ap.stat().st_size != a['bytes']:
                raise ValueError('ARTIFACT_SIZE')
            artifacts[ap] = a
        r = d.get('result', {})
        if d.get('operation') == 'work-batch-render' and r.get('schema') == 'batch-state/1':
            batch = r['batch_id']
            local = set()
            for a in r.get('attempts', []):
                attempt_path = inside(root, a['path'])
                key = (str(attempt_path), a['job_id'], a['number'])
                if key in local:
                    raise ValueError('DUPLICATE_ATTEMPT')
                local.add(key)
                old = attempts.get(key)
                if old and old != a:
                    raise ValueError('CONFLICTING_ATTEMPT_SNAPSHOTS')
                attempts[key] = a
            events.extend({'batch_id': batch, **e} for e in r.get('events', []))
            for j in r.get('jobs', []):
                if j.get('receipt') and j.get('receipt_sha256'):
                    receipt(j['receipt'], j['receipt_sha256'])
        if d.get('operation') == 'timeline-render' and d.get('status') == 'SUCCEEDED':
            pp = inside(root, p.parent / r['normalized_plan'])
            if pp not in artifacts:
                raise ValueError('UNBOUND_PLAN')
            _, plan = bound_json(pp, artifacts[pp]['sha256'])
            media.append(
                {
                    'receipt_sha256': expected,
                    'source_windows': [
                        {'source_id': c['source_id'], 'start': c['start'], 'end': c['end']} for c in plan['clips']
                    ],
                    'output_duration_seconds': r['media']['duration'],
                    'source_identities': {
                        k: {'sha256': v['sha256'], 'bytes': v['bytes']} for k, v in plan['sources'].items()
                    },
                }
            )
        for ap, a in artifacts.items():
            if ap.name == 'receipt.json':
                receipt(ap, a['sha256'])

    for ref in refs:
        before = len(evidence)
        receipt(ref['path'], ref['sha256'])
        if len(evidence) > before:
            named.add(evidence[before]['path'])
    roots = [e for e in evidence if e['path'] in named]
    return {
        'schema': 'receipt-benchmark/1',
        'evidence': evidence,
        'media': media,
        'attempts': list(attempts.values()),
        'attempt_count': len(attempts),
        'failed_attempt_count': sum(a['status'] == 'FAILED' for a in attempts.values()),
        'events': events,
        'reuse_verified_events': sum(e.get('action') == 'REUSED_VERIFIED' for e in events),
        'recovered_receipt_events': sum(e.get('action') == 'RECOVERED_RECEIPT' for e in events),
        # A nested run's time is inside its parent's, so elapsed time sums the named receipts only.
        # Each receipt lists only its own tool calls, so invocations sum over every receipt.
        'elapsed_seconds': total(roots, 'elapsed_seconds'),
        'ffmpeg_invocations': total(evidence, 'ffmpeg_invocations'),
        'tool_calls_by_executable': total(evidence, 'tool_calls_by_executable'),
        'timing_coverage': {
            'receipts': len(evidence),
            'with_elapsed': sum(e['elapsed_seconds'] != UNKNOWN for e in evidence),
            'with_tool_calls': sum(e['tool_calls'] != UNKNOWN for e in evidence),
        },
        'model_calls': UNKNOWN,
        'cost': UNKNOWN,
        'human_time_saved': UNKNOWN,
        'scope': 'Historical bound receipt observations only; hashes detect changes, not forgery/authenticity. No current-head/cache approval. No timing inferred from mtime: timing comes only from receipts that record it (runtime 0.18.0-dev or later), and a total is NOT_RECORDED when any receipt it covers lacks it. Elapsed time sums the named receipts; tool invocations sum every bound receipt. Repeated receipt paths deduplicated; conflicting attempt snapshots rejected.',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--receipt', action='append', required=True, help='SHA256=absolute-or-root-relative-path')
    args = parser.parse_args()
    refs = [dict(zip(('sha256', 'path'), r.split('=', 1), strict=True)) for r in args.receipt]
    print(json.dumps(report(args.root, refs), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
