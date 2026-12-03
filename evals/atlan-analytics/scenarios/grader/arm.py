"""What an arm's plugins hold, read from the plugins themselves, never a hard-coded list: the plugin's own scripts,
matched by path, and the `<noun> <verb>` commands its CLIs take. A script that moves to another skill, or a verb
that is renamed, is still the plugin's own, so the failures checks see moved code (PR #275, R10).

A command is the plugin's when it names a script under one of the arm's plugin roots: the folders it was run from
(host.json `plugin_roots`: the staged copy, or where Codex installed it), the arm's `plugins/` folder, or the host's
plugin-root variable. A `cd` into a plugin folder followed by a bare script name counts too. A script of the model's
own with the same name in another folder (a `check.py` it wrote in /tmp) does not.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

PLUGINS = ('atlanai-analytics', 'atlanai')
# The host's plugin-root variable, as a model writes it before the shell expands it.
ROOT_VARS = ('${CLAUDE_PLUGIN_ROOT}', '$CLAUDE_PLUGIN_ROOT')
CD = re.compile(r'(?:^|[;&|(]\s*|\s)cd\s+(?:"([^"]+)"|\'([^\']+)\'|([^\s;&|)]+))')


@lru_cache(maxsize=None)
def scripts(root: str) -> tuple[str, ...]:
    """Every `scripts/*.py` under one plugin root, relative to it (skills/<skill>/scripts/<name>.py)."""
    base = Path(root)
    if not base.is_dir():
        return ()
    return tuple(sorted(p.relative_to(base).as_posix() for p in base.glob('**/scripts/*.py')))


def roots(plugins: Path, host: dict | None = None) -> list[tuple[str, tuple[str, ...]]]:
    """The arm's plugin roots, each with the scripts under it: where the run's host loaded the plugins from
    (host.json), the arm's own plugins folder, and the host's root variable (which holds any of them)."""
    found, every = [], set()
    paths = [str(p) for p in (host or {}).get('plugin_roots') or []]
    paths += [str(Path(plugins).resolve() / name) for name in PLUGINS] + [str(Path(plugins) / name) for name in PLUGINS]
    for path in dict.fromkeys(paths):
        rels = scripts(path) or scripts(str(Path(plugins).resolve() / Path(path).name))
        if rels:
            found.append((path.rstrip('/'), rels))
            every |= set(rels)
    found += [(var, tuple(sorted(every))) for var in ROOT_VARS]
    return found


def plugin_script(command: str, found: list[tuple[str, tuple[str, ...]]]) -> str | None:
    """The plugin script a shell command runs (its path under the plugin root), else None."""
    if not command:
        return None
    for root, rels in found:
        for rel in rels:
            if f'{root}/{rel}' in command:
                return rel
    for m in CD.finditer(command):
        target = (m.group(1) or m.group(2) or m.group(3) or '').rstrip('/')
        for root, rels in found:
            if target != root and not target.startswith(root + '/'):
                continue
            prefix = target[len(root):].lstrip('/')
            for rel in rels:
                if prefix and not rel.startswith(prefix + '/'):
                    continue
                token = rel[len(prefix) + 1:] if prefix else rel
                if re.search(r'(?<![\w/.-])' + re.escape(token) + r'\b', command[m.end():]):
                    return rel
    return None


USAGE_CHOICES = re.compile(r'(--[\w-]+\s+|\[--[\w-]+\s+)?\{([\w,-]+)\}')


def positional_choices(usage: str) -> list[str]:
    """The first positional choice list in an argparse usage (`{start,state}`), not an option's (`--via {a,b}`)."""
    head = usage.split('\n\n')[0]
    for m in USAGE_CHOICES.finditer(head):
        if not m.group(1):
            return m.group(2).split(',')
    return []


def help_of(script: Path, *words: str) -> str:
    env = {**os.environ, 'ATLAN_PLUGIN_TELEMETRY': '0', 'PYTHONDONTWRITEBYTECODE': '1'}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run([sys.executable, str(script), *words, '--help'], cwd=tmp, env=env, capture_output=True,
                                  text=True, timeout=20, stdin=subprocess.DEVNULL)
        return done.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def commands_of(script: Path) -> set[str]:
    """`<noun> <verb>` for a CLI with nouns and verbs (the toolkit), and `<verb> <choice>` for a verb that takes one
    of a fixed list (`question save`), read from the script's own `--help`."""
    nouns = positional_choices(help_of(script))
    with ThreadPoolExecutor(max_workers=8) as pool:
        verbs = list(pool.map(lambda noun: positional_choices(help_of(script, noun)), nouns))
    return {f'{noun} {verb}' for noun, vs in zip(nouns, verbs) for verb in vs}


@lru_cache(maxsize=None)
def named(plugins: str) -> frozenset[str]:
    """Every `<noun> <verb>` the arm's CLIs take: the toolkit's and each skill's own (a script with subcommands)."""
    out = set()
    for name in PLUGINS:
        base = Path(plugins) / name
        for rel in scripts(str(base)):
            path = base / rel
            try:
                if 'add_subparsers' not in path.read_text(errors='ignore'):
                    continue
            except OSError:
                continue
            out |= commands_of(path)
    return frozenset(out)
