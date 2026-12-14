#!/usr/bin/env python3
"""Refresh the Analytics Agent lock after the project and CI pins have been reviewed."""
import argparse
from datetime import date, timedelta
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib

PLUGIN = Path(__file__).resolve().parents[1] / 'plugins/atlanai-analytics'
PINS = PLUGIN / 'skills/metrics-generation/modules/metrics/engine/constraints.txt'


def versions(project):
    lock = tomllib.loads((project / 'uv.lock').read_text())
    return {(item['name'], item['version']) for item in lock['package'] if item['source'] != {'virtual': '.'}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exclude-newer', type=date.fromisoformat, required=True, metavar='YYYY-MM-DD')
    cutoff = parser.parse_args().exclude_newer
    if cutoff > date.today() - timedelta(days=7):
        parser.error('Choose a cutoff at least seven days ago.')
    # Only the constraints of packages already in the project should participate.
    # Keep temporary resolution settings out of the shipped manifest.
    pins = [line for line in PINS.read_text().splitlines() if re.match(r'^[\w.-]+==', line)]
    manifest = (PLUGIN / 'pyproject.toml').read_text()
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        project = work / 'pyproject.toml'
        project.write_text(manifest + '\n[tool.uv]\nconstraint-dependencies = [\n'
                           + ''.join(f'    "{pin}",\n' for pin in pins) + ']\n')
        lock = ['uv', 'lock', '--no-build', '--no-python-downloads']
        subprocess.run([*lock, '--exclude-newer', cutoff.isoformat()], cwd=work, check=True)
        approved = versions(work)
        # uv records the cutoff and constraints in its output. Refresh offline using
        # the actual shipped manifest, and reject any change in resolved versions.
        project.write_text(manifest)
        subprocess.run([*lock, '--no-config', '--offline'], cwd=work, check=True)
        if versions(work) != approved:
            raise SystemExit('The unconfigured lock changed versions. Check the pins.')
        (PLUGIN / 'uv.lock').write_bytes((work / 'uv.lock').read_bytes())


if __name__ == '__main__':
    main()
