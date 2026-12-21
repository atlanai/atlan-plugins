"""The lock refresh keeps its cutoffs on both passes and lets only our own package skip them."""
from contextlib import redirect_stderr
from datetime import date, datetime, timedelta, timezone
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import lock_metrics_runtime as tool

LOCK = '[[package]]\nname = "sqlglot"\nversion = "1.0"\nsource = { registry = "https://pypi.org/simple" }\n'


class LockRefresh(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.plugin = Path(temp.name)
        (self.plugin / 'pyproject.toml').write_text('[project]\nname = "plugin"\n')
        pins = self.plugin / 'constraints.txt'
        pins.write_text('sqlglot==1.0\n')
        self.enterContext(mock.patch.object(tool, 'PLUGIN', self.plugin))
        self.enterContext(mock.patch.object(tool, 'PINS', pins))
        self.cutoff = (date.today() - timedelta(days=8)).isoformat()

    def lock(self, *extra, cutoff=None, chosen=None):
        def run(argv, cwd, check):
            (Path(cwd) / 'uv.lock').write_text(LOCK)
        chosen = chosen or ['--exclude-newer', cutoff or self.cutoff]
        with mock.patch.object(tool.subprocess, 'run', side_effect=run) as uv, \
                mock.patch.object(sys, 'argv', ['lock', *chosen, *extra]):
            tool.main()
        return [call.args[0] for call in uv.call_args_list]

    def test_both_passes_resolve_with_the_same_cutoffs_online(self):
        first, second = self.lock('--exclude-newer-package', f'atlan-analytics-engine={date.today()}')
        cutoffs = ['--exclude-newer', self.cutoff, '--exclude-newer-package', f'atlan-analytics-engine={date.today()}']
        self.assertEqual(first[-4:], cutoffs)
        self.assertEqual(second[-4:], cutoffs)
        self.assertIn('--no-config', second)
        self.assertNotIn('--offline', second)
        self.assertEqual((self.plugin / 'uv.lock').read_text(), LOCK)

    def test_only_our_own_package_may_skip_the_seven_day_cutoff(self):
        with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as refused:
            self.lock('--exclude-newer-package', f'sqlglot={date.today()}')
        self.assertEqual(refused.exception.code, 2)
        self.assertIn('only atlan-analytics-engine may skip the seven-day cutoff', error.getvalue())
        self.assertFalse((self.plugin / 'uv.lock').exists())

    def test_our_own_package_skips_the_cutoff_without_being_named(self):
        # Right after a release, its exact pin is newer than any cutoff a contributor may choose.
        for argv in self.lock():
            self.assertEqual(argv[-4:], ['--exclude-newer', self.cutoff, '--exclude-newer-package',
                                         f'atlan-analytics-engine={date.today()}'])

    def test_a_cutoff_recorded_as_a_timestamp_is_kept_as_it_is(self):
        recorded = (datetime.now(timezone.utc) - timedelta(days=8)).strftime('%Y-%m-%dT%H:%M:%SZ')
        for argv in self.lock(cutoff=recorded):
            self.assertEqual(argv[argv.index('--exclude-newer') + 1], recorded)

    def test_the_release_keeps_the_cutoff_uv_recorded_for_a_seven_day_old_date(self):
        # uv records --exclude-newer D as the start of the next day: D+1T00:00:00Z in UTC.
        recorded = f"{date.today() - timedelta(days=6)}T00:00:00Z"
        (self.plugin / 'uv.lock').write_text(f'version = 1\n[options]\nexclude-newer = "{recorded}"\n')
        for argv in self.lock(chosen=['--keep-recorded-cutoff']):
            self.assertEqual(argv[argv.index('--exclude-newer') + 1], recorded)

    def test_a_recorded_cutoff_newer_than_that_is_refused(self):
        recorded = (datetime.now(timezone.utc) - timedelta(days=5)).strftime('%Y-%m-%dT%H:%M:%SZ')
        (self.plugin / 'uv.lock').write_text(f'version = 1\n[options]\nexclude-newer = "{recorded}"\n')
        with self.assertRaises(SystemExit):
            self.lock(chosen=['--keep-recorded-cutoff'])

    def test_a_typed_timestamp_gets_no_leeway(self):
        # Third blind review of PR 357: a typed timestamp is the real cutoff, so it is held to the full seven days.
        almost = (datetime.now(timezone.utc) - timedelta(days=6, hours=20)).strftime('%Y-%m-%dT%H:%M:%SZ')
        with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            self.lock(cutoff=almost)
        self.assertIn('at least seven days ago', error.getvalue())

    def test_a_timestamp_inside_the_seven_days_is_refused(self):
        recent = (datetime.now(timezone.utc) - timedelta(days=5)).strftime('%Y-%m-%dT%H:%M:%SZ')
        with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            self.lock(cutoff=recent)
        self.assertIn('at least seven days ago', error.getvalue())


if __name__ == '__main__':
    unittest.main()
