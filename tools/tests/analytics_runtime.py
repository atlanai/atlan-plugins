"""Run synthetic acceptance probes with the engine and extras from the plugin lock."""
from pathlib import Path
import subprocess

PLUGIN = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics'
MODULE = PLUGIN / 'skills/metrics-generation/modules/metrics'


def run_probe(program, *args, features=('duckdb',), conformance=False, **kwargs):
    """Run a test program without retaining or guessing the worker's interpreter path."""
    selected = sorted(set(features))
    bootstrap = (f"import sys; sys.path[:0] = [{str(MODULE)!r}, {str(PLUGIN)!r}]; "
                 f"from bundled_engine import activate; activate({selected!r})\n")
    extras = [arg for feature in selected if feature != 'tableau' for arg in ('--extra', feature)]
    if conformance:
        extras.extend(['--with-requirements', str(Path(__file__).with_name('analytics-conformance.txt'))])
    kwargs.setdefault('capture_output', True)
    return subprocess.run(['uv', 'run', '--project', str(PLUGIN), '--frozen', '--isolated',
                           '--no-dev', '--no-config', '--no-build', '--no-python-downloads', *extras,
                           'python', '-I', '-c', bootstrap + program, *map(str, args)], **kwargs)


if __name__ == '__main__':
    # Only the opt-in Make target prepares connector and test wheels. Keep the
    # conformance requirements and the developer's run out of plugin setup state.
    result = run_probe('import duckdb, metrics_agent, pytest', features=('duckdb', 'databricks', 'snowflake', 'powerbi'),
                       conformance=True)
    if result.returncode:
        raise SystemExit('Could not prepare the locked metrics test packages. Check uv, Python 3.11 or 3.12 '
                         'and access to the required wheels.')
