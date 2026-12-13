"""The metrics runtime downloads only what its shipped hash locks list, at the constraints' versions."""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
sys.path.insert(0, str(ROOT / 'plugins/atlanai-analytics/skills/metrics-generation'))
from modules.metrics import driver  # noqa: E402


def norm(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def requirements(text):
    """(name, version, marker, hash count) for each requirement in a hash lock."""
    out = []
    for block in re.split(r'\n(?=\S)', '\n'.join(l for l in text.splitlines() if not l.startswith('#')).strip()):
        first = block.split('\n')[0].removesuffix(' \\')
        m = re.match(r'([A-Za-z0-9._-]+)==(\S+)(?:\s*;\s*(.+))?$', first)
        assert m, first
        out.append((norm(m.group(1)), m.group(2), (m.group(3) or '').strip(), block.count('--hash=sha256:')))
    return out


class MetricsRuntimeLocks(unittest.TestCase):
    def setUp(self):
        self.locks = {p.stem: requirements(p.read_text()) for p in sorted((ENGINE / 'locks').glob('*.txt'))}
        self.pins = {}
        for line in (ENGINE / 'constraints.txt').read_text().splitlines():
            m = re.match(r'([A-Za-z0-9._-]+)==([^\s;]+)(?:\s*;\s*(.+))?', line)
            if m:
                self.pins[(norm(m.group(1)), (m.group(3) or '').strip())] = m.group(2)

    def test_every_lock_names_a_set_up_feature(self):
        self.assertIn('base', self.locks)
        self.assertLessEqual(set(self.locks) - {'base'}, set(driver.FEATURES))

    def test_every_requirement_is_one_version_with_hashes(self):
        for lock, reqs in self.locks.items():
            for name, version, _, hashes in reqs:
                self.assertGreater(hashes, 0, f'{lock}.txt: {name}=={version} has no hash')

    def test_versions_are_the_constraints_pins(self):
        # setuptools and wheel build the plugin's own packages; constraints.txt does not pin them.
        for lock, reqs in self.locks.items():
            for name, version, marker, _ in reqs:
                if name in ('setuptools', 'wheel'):
                    continue
                self.assertEqual(self.pins.get((name, marker)), version,
                                 f'{lock}.txt: {name}=={version} is not the constraints pin; run tools/lock_metrics_runtime.py')

    def test_base_holds_the_build_tools(self):
        names = {r[0] for r in self.locks['base']}
        self.assertLessEqual({'setuptools', 'wheel', 'sqlglot', 'duckdb', 'jsonschema', 'pyyaml'}, names)


if __name__ == '__main__':
    unittest.main()
