#!/usr/bin/env python3
"""Refresh the Analytics Agent lock after the project and CI pins have been reviewed."""
import argparse
from datetime import date, datetime, timedelta, timezone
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


OWN_PACKAGES = {'atlan-analytics-engine'}


def instant(value):
    moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def cutoff(value):
    """A date, or a timestamp, kept as given: either must be at least seven days old."""
    if 'T' in value:
        if instant(value) > datetime.now(timezone.utc) - timedelta(days=7):
            raise argparse.ArgumentTypeError('Choose a cutoff at least seven days ago.')
        return value
    if date.fromisoformat(value) > date.today() - timedelta(days=7):
        raise argparse.ArgumentTypeError('Choose a cutoff at least seven days ago.')
    return value


def recorded_cutoff():
    """The cutoff the reviewed lock records. uv writes a date as the start of the day after it, so the check
    allows that one day, and no more, against the seven."""
    value = tomllib.loads((PLUGIN / 'uv.lock').read_text(encoding='utf-8')).get('options', {}).get('exclude-newer')
    if not value or instant(value) > datetime.now(timezone.utc) - timedelta(days=6):
        raise SystemExit('uv.lock records no cutoff at least seven days old. Pass --exclude-newer instead.')
    return value


def own_package_cutoff(value):
    package, _, day = value.partition('=')
    if package not in OWN_PACKAGES:
        raise argparse.ArgumentTypeError(f'only {", ".join(sorted(OWN_PACKAGES))} may skip the seven-day cutoff')
    return package, date.fromisoformat(day)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    chosen = parser.add_mutually_exclusive_group(required=True)
    chosen.add_argument('--exclude-newer', type=cutoff, metavar='YYYY-MM-DD or timestamp')
    # The release keeps the reviewed lock's own cutoff.
    chosen.add_argument('--keep-recorded-cutoff', action='store_true')
    # Our own package, published from reviewed main, can be locked before it is seven days old.
    parser.add_argument('--exclude-newer-package', action='append', default=[], metavar='PACKAGE=YYYY-MM-DD',
                        type=own_package_cutoff)
    args = parser.parse_args()
    cutoffs = ['--exclude-newer', args.exclude_newer or recorded_cutoff()]
    # Our own package is pinned to a version just published from reviewed main, newer than any cutoff.
    exempt = dict(args.exclude_newer_package) or {name: date.today() for name in OWN_PACKAGES}
    for package, day in exempt.items():
        cutoffs += ['--exclude-newer-package', f'{package}={day.isoformat()}']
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
        subprocess.run([*lock, *cutoffs], cwd=work, check=True)
        approved = versions(work)
        # Refresh using the actual shipped manifest, and reject any change in resolved
        # versions. The refresh keeps the same cutoffs: without them uv discards the lock it just
        # wrote and resolves again, which fails on a fresh cache or picks up newer unpinned packages.
        project.write_text(manifest)
        subprocess.run([*lock, '--no-config', *cutoffs], cwd=work, check=True)
        if versions(work) != approved:
            raise SystemExit('The unconfigured lock changed versions. Check the pins.')
        (PLUGIN / 'uv.lock').write_bytes((work / 'uv.lock').read_bytes())


if __name__ == '__main__':
    main()
