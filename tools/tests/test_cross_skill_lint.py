"""A skill reaches another by name and command, never by a path into its folder: tools/lint.py's cross-skill check."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import lint  # noqa: E402


class CrossSkillPaths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.skills = Path(tmp.name)
        for name in ('one', 'two'):
            (self.skills / name / 'references').mkdir(parents=True)
            (self.skills / name / 'SKILL.md').write_text('# x\n')
        (self.skills / 'two' / 'references' / 'r.md').write_text('# r\n')

    def write(self, rel, text):
        (self.skills / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.skills / rel).write_text(text)

    def test_a_link_a_flow_reference_and_a_script_path_into_another_skill_are_each_caught(self):
        self.write('one/SKILL.md', 'See [two](../two/references/r.md) and [mine](references/a.md).\n')
        self.write('one/flow.json', '{"m": {"kind": "reference", "run": "skills/two/references/r.md"},'
                                    ' "n": {"kind": "reference", "run": "references/a.md"}}')
        self.write('one/scripts/a.py', "BUILD = HERE.parents[2] / 'two' / 'scripts'\n")
        found = lint.cross_skill_paths(self.skills)
        self.assertEqual(sorted(found), ['one/SKILL.md', 'one/flow.json', 'one/scripts/a.py'])
        self.assertEqual(found['one/flow.json'], ['skills/two/references/r.md'])

    def test_a_sys_path_entry_through_a_constant_and_the_imports_it_lets_through_are_each_caught(self):
        self.write('two/scripts/helper.py', 'X = 1\n')
        self.write('one/scripts/mine.py', 'Y = 2\n')
        self.write('one/scripts/a.py', "import json\nimport sys\nSKILLS = HERE.parents[2]\n"
                                       "BUILD = SKILLS / 'two' / 'scripts'\nsys.path.insert(0, str(BUILD))\n"
                                       "import helper\nimport mine\n\ndef later():\n    from helper import X\n")
        hits = lint.cross_skill_paths(self.skills)['one/scripts/a.py']
        self.assertEqual(len(hits), 4, hits)   # the constant, the sys.path line, and both helper imports
        self.assertTrue(any('sys.path.insert(0, str(BUILD))' in h for h in hits))
        self.assertFalse([h for h in hits if 'mine' in h or 'json' in h])

    def test_a_flow_is_read_as_json_whatever_order_a_move_keys_come_in(self):
        self.write('one/flow.json', '{"q": {"options": [{"leads_to": {"run": "skills/two/references/r.md", '
                                    '"kind": "reference"}}]}}')
        self.assertEqual(lint.cross_skill_paths(self.skills)['one/flow.json'], ['skills/two/references/r.md'])

    def test_the_allowlist_may_only_shrink(self):
        self.write('one/SKILL.md', 'See [two](../two/references/r.md).\n')
        self.assertEqual(lint.lint_cross_skill(self.skills, {'one/SKILL.md': 1}), [])
        self.assertIn('allowed 0', lint.lint_cross_skill(self.skills, {})[0])
        self.assertIn('lower its allowance', lint.lint_cross_skill(self.skills, {'one/SKILL.md': 2})[0])

    def test_the_demo_and_the_toolkits_docs_reach_no_other_skill(self):
        allowed = lint.CROSS_SKILL_ALLOWED['atlanai-analytics']
        self.assertFalse([k for k in allowed if k.startswith('analytics-demo/')])
        self.assertFalse([k for k in allowed if k.startswith('analytics-toolkit/') and not k.endswith('.py')])
        self.assertEqual(lint.lint_cross_skill(ROOT / 'plugins/atlanai-analytics/skills', allowed), [])


if __name__ == '__main__':
    unittest.main()
