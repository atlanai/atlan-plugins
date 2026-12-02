"""The scenario grader catches every failure we have seen. For each entry in a scenario's failures.yaml,
build the minimal run its evidence describes (what the person saw, the tool calls, the run folder) and
assert the guarding check fails, for the reason the entry expects. Every gate guards a failure or a
design rule, and every failure is guarded by a gate: a check that guards nothing has not earned its place."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / 'evals' / 'atlan-analytics' / 'scenarios'
spec_ = importlib.util.spec_from_file_location('scenario_grade', SCENARIOS / 'grade.py')
grade = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(grade)


def build(spec: dict, evidence: dict, into: Path) -> Path:
    """A run folder and transcripts holding the scenario's turns up to the evidence's, with the evidence in it."""
    run, projects = into / 'run', into / 'config' / 'projects' / 'test'
    run.mkdir(parents=True)
    projects.mkdir(parents=True)
    sessions, rows, sid = [], {}, 's1'
    for n, turn in enumerate(spec['turns'][:evidence['turn']], 1):
        if turn.get('session') == 'new':
            sid = f's{len(sessions) + 1}'
        if sid not in sessions:
            sessions.append(sid)
        rs = rows.setdefault(sid, [])
        rs.append({'type': 'user', 'message': {'role': 'user', 'content': turn['say']}})
        if n == evidence['turn']:
            content = [{'type': 'text', 'text': '\n'.join(evidence.get('shown', []))}] if evidence.get('shown') else []
            calls = [{'type': 'tool_use', 'id': f'tu_{i}', 'name': c['name'], 'input': c.get('input', {})}
                     for i, c in enumerate(evidence.get('calls', []))]
            blocks = [{'type': 'tool_use', 'id': f'tb_{i}', 'name': 'Bash', 'input': {'command': 'toolkit.py milestone show'}}
                      for i, _ in enumerate(evidence.get('handed_over', []))]
            rs.append({'type': 'assistant', 'message': {'id': f'm{n}a', 'role': 'assistant', 'content': calls + blocks}})
            rs.append({'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'tool_result', 'tool_use_id': b['id'], 'content': json.dumps({'show_first': block})}
                for b, block in zip(blocks, evidence.get('handed_over', []))]}})
            rs.append({'type': 'assistant', 'message': {'id': f'm{n}b', 'role': 'assistant', 'content': content}})
        (run / f'turn{n}.json').write_text(json.dumps({'session_id': sid, 'duration_ms': 1000}))
    (run / 'sessions.json').write_text(json.dumps(sessions))
    for sid, rs in rows.items():
        (projects / f'{sid}.jsonl').write_text('\n'.join(json.dumps(r) for r in rs) + '\n')
    folder = evidence.get('run_folder')
    if folder:
        ctx = run / 'project' / '.atlan-analytics' / 'run_test' / 'context'
        ctx.mkdir(parents=True)
        (ctx.parent / 'run.json').write_text('{}')
        (ctx / 'metrics.json').write_text(json.dumps(folder.get('metrics', [])))
        (ctx / 'candidate-checks.json').write_text(json.dumps(folder.get('checks', {})))
    return run


class ScenarioGraderCatchesKnownFailures(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = os.environ.get('CLAUDE_CONFIG_DIR')
        self.addCleanup(lambda: os.environ.__setitem__('CLAUDE_CONFIG_DIR', self.old) if self.old else os.environ.pop('CLAUDE_CONFIG_DIR', None))

    def graded(self, spec, failure):
        into = Path(self.tmp.name) / failure['id']
        run = build(spec, failure['evidence'], into)
        os.environ['CLAUDE_CONFIG_DIR'] = str(into / 'config')
        return grade.grade(spec, run, ROOT / 'plugins', judge=False).rows

    def test_each_known_failure_fails_its_guarding_check_for_the_expected_reason(self):
        catalog = yaml.safe_load((SCENARIOS / 'failures.yaml').read_text())
        for scenario in sorted(p.parent for p in SCENARIOS.glob('*/scenario.yaml')):
            spec = yaml.safe_load((scenario / 'scenario.yaml').read_text())
            seen = {}
            for failure in catalog['failures']:
                with self.subTest(failure=failure['id']):
                    rows = self.graded(spec, failure)
                    seen.update({r['id']: r for r in rows})
                    row = next((r for r in rows if r['id'] == failure['guarded_by']), None)
                    self.assertIsNotNone(row, f"no check named {failure['guarded_by']}")
                    self.assertFalse(row['pass'], f"{failure['id']}: {row['evidence']}")
                    self.assertIn(failure['expect'], row['evidence'], f"{failure['id']} failed for another reason")
            known = {f['id'] for f in catalog['failures']} | set(catalog['design_rules'])
            gates = {r['id']: r for r in seen.values() if r['gate']}
            for cid, row in gates.items():
                self.assertTrue(set(row['guards']) & known, f'{cid} guards nothing in failures.yaml')
            for failure in catalog['failures']:
                self.assertIn(failure['guarded_by'], gates, f"{failure['id']} has no gate")


if __name__ == '__main__':
    unittest.main()
