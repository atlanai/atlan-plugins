#!/usr/bin/env python3
"""Grade scenario runs in code, then aggregate them. The checks live in grader/ (see README.md).

    python3 evals/atlan-analytics/scenarios/grade.py <scenario> <run-dir> [<run-dir> ...] [--plugins <dir>] [--commit N]
    python3 evals/atlan-analytics/scenarios/grade.py --catalog      # every check, as README.md lists them

Each run gets grades.json, one row per check; the runs together get summary.json, where every check must hold in
every run it applies to, and a measured check is shown on its median.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from grader import aggregate, aggregate_steps, grade  # noqa: E402
from grader.expect import labelled_from, sent  # noqa: E402
from grader.runs import turns  # noqa: E402


def main() -> int:
    if sys.argv[1:] == ['--catalog']:   # the check table, as README.md shows it
        from grader.catalog import markdown
        print(markdown())
        return 0
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('scenario')
    parser.add_argument('runs', type=Path, nargs='+')
    parser.add_argument('--plugins', type=Path, default=HERE.parents[2] / 'plugins',
                        help="the arm's plugins, which label and grade its steps (default: this repository's)")
    parser.add_argument('--commit', type=int, default=0,
                        help="the arm's commit in PR #275: F stops and checks from a later commit read n/a (0: main)")
    args = parser.parse_args()
    spec = yaml.safe_load((HERE / args.scenario / 'scenario.yaml').read_text())
    sheets = []
    for run in args.runs:
        sheet = grade(spec, run, args.plugins, args.commit)
        (run / 'grades.json').write_text(json.dumps(sheet.as_json(), indent=1, ensure_ascii=False))
        sheets.append(sheet)
    rows = aggregate(sheets)
    steps = aggregate_steps(sheets)
    for r in rows:
        mark = {'n/a': 'n/a', 'skipped': 'skip'}.get(r['status']) or ('PASS' if r['pass'] else 'FAIL')
        print(f"{mark:4}  {r['dimension']:9} {r['id']:30} {str(r['passes']) + '/' + str(r['runs']):5} {r['evidence'][:110]}")
    source, note = labelled_from(spec, args.plugins)
    if note:
        print(f'note: {note}')
    words = sent(spec, source)
    per_run = [turns(run, words) for run in args.runs]
    median = {'seconds': statistics.median(sum(t['seconds'] for t in ts) for ts in per_run),
              'cost_usd': statistics.median(round(sum(t['cost'] for t in ts), 2) for ts in per_run),
              'tokens': statistics.median(sum(t['tokens'] for t in ts) for ts in per_run)}
    for st in steps:
        if st['failed']:
            print(f"step {st['step']} ({st['expect']}): " + '; '.join(f"{cid} in {f['runs']} run(s): {f['evidence'][:80]}" for cid, f in st['failed'].items()))
    failed = [r for r in rows if r['gate'] and r['status'] == 'fail']
    summary = {'scenario': args.scenario, 'runs': [str(r) for r in args.runs], 'median': median,
               'gates_failed': [r['id'] for r in failed],
               'checks': [{k: r.get(k) for k in ('id', 'dimension', 'gate', 'status', 'passes', 'runs', 'evidence')} for r in rows],
               'steps': steps, 'labels': {'plugins': str(source), **({'note': note} if note else {})}}
    (Path(os.path.commonpath([str(r.resolve()) for r in args.runs])) / 'summary.json').write_text(
        json.dumps(summary, indent=1, ensure_ascii=False))
    print(f"\nmedian {median['seconds']}s, ${median['cost_usd']}, {median['tokens']:,} tokens over {len(per_run)} run(s)")
    applied = [r for r in rows if r['status'] not in ('n/a', 'skipped')]
    print(f'{sum(r["pass"] for r in applied)}/{len(applied)} pass ({sum(r["status"] == "skipped" for r in rows)} skipped, '
          f'{sum(r["status"] == "n/a" for r in rows)} n/a); {len(failed)} gate(s) failed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
