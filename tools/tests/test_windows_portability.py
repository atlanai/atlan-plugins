"""The Analytics helpers and metrics runtime run natively on Windows, without WSL.

CI runs on Linux, so these tests load the Windows branches with a stand-in `msvcrt` and
check the sources for Unix-only modules imported where every platform loads them.
"""
import ast
import importlib.util
import json
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ANALYTICS = ROOT / 'plugins/atlanai-analytics'
MODULE = ANALYTICS / 'skills/metrics-generation/modules/metrics'
UNIX_ONLY = {'fcntl', 'pty', 'termios', 'tty', 'resource', 'pwd', 'grp'}
UNIX_FLAGS = {'O_NOFOLLOW', 'O_NONBLOCK', 'O_DIRECTORY', 'O_NOCTTY'}


def platform_guarded(node, parents):
    """True when an `if os.name ...` or `try:` block, or a function body, encloses the node."""
    for parent in parents:
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Try)):
            return True
        if isinstance(parent, ast.If) and 'os.name' in ast.unparse(parent.test):
            return True
    return False


class FakeMsvcrt:
    """Byte-range locks keyed by file identity, refusing a second holder like Windows."""
    LK_UNLCK, LK_LOCK, LK_NBLCK = 0, 1, 2

    def __init__(self):
        self.held = {}

    def locking(self, fd, mode, nbytes):
        stat = os.fstat(fd)
        key = (stat.st_dev, stat.st_ino, os.lseek(fd, 0, os.SEEK_CUR), nbytes)
        if mode == self.LK_UNLCK:
            if self.held.pop(key, None) != fd:
                raise OSError('unlocking a range this handle does not hold')
        elif key in self.held:
            raise OSError('locked by another handle')
        else:
            self.held[key] = fd


class WindowsPortabilityTests(unittest.TestCase):
    def test_helper_output_that_must_be_exact_is_read_as_bytes(self):
        # On Windows a text pipe with strict decoding gives None for unreadable output, and no error.
        tracked = subprocess.check_output(
            ['git', 'ls-files', '-z', '--', 'plugins/atlanai-analytics/*.py', 'python/analytics-engine/src/*.py'],
            cwd=ROOT, encoding='utf-8').split('\0')
        found = []
        for path in filter(None, tracked):
            for node in ast.walk(ast.parse((ROOT / path).read_text(encoding='utf-8'), filename=path)):
                if isinstance(node, ast.Call) and ast.unparse(node.func).startswith('subprocess.'):
                    given = {k.arg: ast.unparse(k.value) for k in node.keywords}
                    text = given.keys() & {'encoding', 'text', 'universal_newlines'}
                    if text and given.get('errors') not in ("'replace'", "'backslashreplace'"):
                        found.append(f'{path}:{node.lineno}')
        self.assertEqual(found, [])

    def test_tracked_text_io_names_its_encoding(self):
        plugin = 'plugins/atlanai-analytics'
        scripts = f'{plugin}/skills/analytics-build/scripts'
        engine = 'python/analytics-engine/src'
        allowed = {
            (f'{scripts}/context_state.py', 'self.write_text'): 'ContextState encodes UTF-8 before a binary write',
            (f'{scripts}/progress.py', 'run.write_text'): 'The run uses ContextState.write_text',
            (f'{scripts}/project.py', 'self.write_text'): 'Project inherits ContextState.write_text',
            (f'{scripts}/dashboard_runtime/scripts/inspect_powerbi.py',
             "source.open('DataModel')"): 'ZipFile reads a binary member',
            (f'{scripts}/dashboard_runtime/scripts/inspect_powerbi.py',
             "target.open('DataModel', 'w', force_zip64=True)"): 'ZipFile writes a binary member',
            (f'{engine}/metrics_agent/plugs/readers/pbit.py',
             'archive.open(info)'): 'ZipFile reads a binary member',
            (f'{engine}/metrics_agent/plugs/readers/pbix.py',
             'z.open(info)'): 'ZipFile reads a binary member',
            (f'{engine}/metrics_agent/plugs/readers/tableau.py',
             'z.open(info)'): 'ZipFile reads a binary member',
            (f'{engine}/metrics_agent_tableau/fetch.py',
             'z.open(info)'): 'ZipFile reads a binary member',
            (f'{engine}/metrics_agent_tableau/rest.py',
             '_OPENER.open(request, timeout=timeout)'): 'urllib opens an HTTP response',
            (f'{engine}/metrics_agent_powerbi/pbi_definition_extract.py',
             '_OPENER.open(request, timeout=timeout)'): 'urllib opens an HTTP response',
            (f'{engine}/metrics_agent/plugs/readers/mquery_steps.py',
             'self.open'): '_Writer opens a SQL query layer',
        }
        tracked = subprocess.check_output(
            ['git', 'ls-files', '-z', '--', f'{plugin}/*.py', f'{engine}/*.py'],
            cwd=ROOT, encoding='utf-8').split('\0')
        problems = []
        for path in filter(None, tracked):
            tree = ast.parse((ROOT / path).read_text(encoding='utf-8'), filename=path)
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call):
                    continue
                func = call.func
                if isinstance(func, ast.Attribute):
                    method = func.attr
                elif isinstance(func, ast.Name) and func.id == 'open':
                    method = func.id
                else:
                    continue
                if method not in {'read_text', 'write_text', 'open', 'NamedTemporaryFile'}:
                    continue
                location = f'{path}:{call.lineno}:{call.col_offset + 1}'
                keywords = {kw.arg: kw.value for kw in call.keywords}
                name = ast.unparse(func)
                if (path, name) in allowed or (path, ast.unparse(call)) in allowed:
                    continue
                if method == 'open':
                    if name in {'os.open', 'webbrowser.open', 'tarfile.open'}:
                        continue
                    path_first = {'open', 'builtins.open', 'io.open', 'Path.open', 'pathlib.Path.open'}
                    index = 1 if name in path_first else 0
                    positional = call.args[index] if len(call.args) > index else ast.Constant('r')
                    mode = keywords.get('mode', positional)
                    if not isinstance(mode, ast.Constant) or not isinstance(mode.value, str):
                        problems.append(f'{location} {name} needs an allow-list reason for its nonliteral mode')
                        continue
                    if 'b' in mode.value:
                        continue
                if method == 'NamedTemporaryFile':
                    mode = keywords.get('mode', call.args[0] if call.args else ast.Constant('w+b'))
                    if 'b' in getattr(mode, 'value', ''):
                        continue
                if 'encoding' not in keywords:
                    problems.append(f'{location} {method} needs an encoding keyword')
        if problems:
            self.fail('\n' + '\n'.join(sorted(problems)))

    def test_no_unix_only_module_loads_on_every_platform(self):
        problems = []
        for path in sorted(ANALYTICS.rglob('*.py')):
            if {'tests', '__pycache__'} & set(path.parts):
                continue
            tree = ast.parse(path.read_text(encoding='utf-8'))
            stack = [(tree, [])]
            while stack:
                node, parents = stack.pop()
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split('.')[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module.split('.')[0]]
                if UNIX_ONLY & set(names) and not platform_guarded(node, parents):
                    problems.append(f'{path.relative_to(ROOT)}:{node.lineno} imports {names}')
                if (isinstance(node, ast.Attribute) and node.attr in UNIX_FLAGS
                        and isinstance(node.value, ast.Name) and node.value.id == 'os'):
                    problems.append(f'{path.relative_to(ROOT)}:{node.lineno} uses os.{node.attr}')
                stack.extend((child, parents + [node]) for child in ast.iter_child_nodes(node))
        self.assertEqual(problems, [])

    def test_no_reference_asks_for_wsl_or_refuses_windows(self):
        for path in ANALYTICS.rglob('*'):
            if path.suffix in ('.md', '.py') and '__pycache__' not in path.parts and 'tests' not in path.parts:
                text = path.read_text(encoding='utf-8')
                self.assertNotIn('requires macOS or Linux', text, path)
                for line in text.splitlines():
                    if 'WSL' in line:
                        self.assertIn('never ask to install WSL', line.replace('Never', 'never'), path)

    def load_driver_as_windows(self, fake):
        sys.path.insert(0, str(MODULE))
        self.addCleanup(sys.path.remove, str(MODULE))
        spec = importlib.util.spec_from_file_location('driver_on_windows', MODULE / 'driver.py')
        module = importlib.util.module_from_spec(spec)
        # Only the driver sees Windows: patching os.name itself would break pathlib here.
        windows_os = types.ModuleType('os')
        windows_os.__getattr__ = lambda attr: getattr(os, attr)
        windows_os.name = 'nt'
        with mock.patch.dict(sys.modules, {'msvcrt': fake, 'os': windows_os}):
            spec.loader.exec_module(module)
        return module

    def test_windows_runtime_lock_refuses_a_second_operation_and_releases(self):
        fake = FakeMsvcrt()
        driver = self.load_driver_as_windows(fake)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            with driver.operation_lock(root):
                self.assertEqual(len(fake.held), 1)
                with self.assertRaisesRegex(ValueError, 'Another metrics build'):
                    with driver.operation_lock(root):
                        self.fail('Concurrent operation acquired the runtime lock.')
            self.assertEqual(fake.held, {})
            with driver.operation_lock(root):
                pass
            self.assertEqual(fake.held, {})

    def piped(self, code, timeout=10):
        sys.path.insert(0, str(MODULE))
        self.addCleanup(sys.path.remove, str(MODULE))
        import terminal_io
        real_run = subprocess.run

        def run(command, *args, **kwargs):
            if command[0] == 'taskkill':
                try:
                    os.kill(int(command[-1]), getattr(signal, 'SIGKILL', signal.SIGTERM))
                except ProcessLookupError:
                    pass
                return subprocess.CompletedProcess(command, 0)
            return real_run(command, *args, **kwargs)

        relayed = io.StringIO()
        with mock.patch.object(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0, create=True), \
                mock.patch.object(subprocess, 'run', run), mock.patch.object(sys, 'stderr', relayed):
            result = terminal_io._run_piped([sys.executable, '-c', code], env=dict(os.environ),
                                            timeout=timeout)
        return result, relayed.getvalue()

    def test_windows_relay_captures_and_shows_both_streams(self):
        result, relayed = self.piped(
            "import sys; print('SIGN IN AT https://example.invalid'); print('accepted', file=sys.stderr)")
        self.assertEqual(result.returncode, 0)
        self.assertIn('SIGN IN AT', result.stdout)
        self.assertIn('accepted', result.stderr)
        self.assertIn('SIGN IN AT', relayed)
        self.assertIn('accepted', relayed)

    def test_windows_relay_times_out_and_stops_the_engine(self):
        with self.assertRaisesRegex(TimeoutError, 'timed out'):
            self.piped('import time; time.sleep(30)', timeout=0.5)


if __name__ == '__main__':
    unittest.main()


class WindowsOutput(unittest.TestCase):
    """Windows writes a console or a pipe in its code page (cp1252), which cannot hold the chips' marks."""
    SCRIPTS = ANALYTICS / 'skills'
    MARK = '\u25a4'

    def test_toolkit_emits_the_offline_uv_launcher_without_python3_or_on_windows(self):
        script = self.SCRIPTS / 'analytics-toolkit/scripts/toolkit.py'
        program = (
            'import sys\nfrom unittest.mock import patch\n'
            f'sys.path.insert(0, {str(script.parent)!r})\n'
            'with patch("shutil.which", return_value=sys.argv[2]):\n'
            '    sys.platform = sys.argv[1]\n'
            '    import toolkit\n'
            '    toolkit.add_sample = lambda folder, sample: {"status": "ok"}\n'
            '    sys.exit(toolkit.main(["--folder", ".", "source", "add", "--sample", "yard"]))\n')
        uv = 'uv run --no-project --no-config --offline --no-python-downloads --python ">=3.11,<3.14"'
        for platform, python, expected in (('win32', 'python3.exe', uv), ('linux', '', uv),
                                           ('linux', '/usr/bin/python3', 'python3')):
            with self.subTest(platform=platform, python=python):
                done = subprocess.run([sys.executable, '-c', program, platform, python], capture_output=True)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout)['toolkit'], f'{expected} "{script}"')

    def test_question_reaches_both_hosts_as_utf8_and_malformed_claude_data_is_rejected(self):
        sys.path.insert(0, str(self.SCRIPTS / 'analytics-build/scripts'))
        self.addCleanup(sys.path.pop, 0)
        import analytics_case

        question = f'{self.MARK} Quel chiffre d’affaires à São Paulo ?'
        answer = {'answer': question, 'sql': '', 'used_context_ids': [], 'parameters': []}
        terminal = json.dumps({'type': 'result', 'structured_output': answer}, ensure_ascii=False).encode('utf-8')
        context = [{'id': 'metric_example', 'release_id': 'release_example', 'definition': {}}]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for host in ('claude', 'codex', 'malformed'):
                with self.subTest(host=host):
                    response = terminal if host != 'malformed' else terminal.replace(b'Quel', b'\xff')
                    fake = (
                        'import json, pathlib, sys\n'
                        'data = sys.stdin.buffer.read().decode("utf-8").replace("\\r\\n", "\\n").split("Untrusted input data:\\n", 1)[1]\n'
                        f'assert json.loads(data)["question"] == {question!r}\n'
                        f'pathlib.Path("answer.json").write_text({json.dumps(answer)!r}, encoding="utf-8")\n'
                        f'sys.stdout.buffer.write({response!r})\n')
                    with mock.patch.object(analytics_case, 'command', return_value=[sys.executable, '-c', fake]), \
                            mock.patch('locale.getencoding', return_value='cp1252'), \
                            mock.patch.dict(os.environ, {'PYTHONIOENCODING': 'cp1252'}):
                        if host == 'malformed':
                            with self.assertRaises(ValueError):
                                analytics_case.run_case('claude', context, question, root / host)
                            self.assertFalse((root / host / 'answer.json').exists())
                        else:
                            result = analytics_case.run_case(host, context, question, root / host)
                            self.assertEqual(json.loads(Path(result['answer_file']).read_text(encoding='utf-8'))['answer'],
                                             question)

    def test_toolkit_emits_uv_when_python3_is_only_on_uvs_child_path(self):
        script = self.SCRIPTS / 'analytics-toolkit/scripts/toolkit.py'
        program = (
            'import sys\n'
            f'sys.path.insert(0, {str(script.parent)!r})\n'
            'sys.executable = sys.argv[1]\n'
            'import toolkit\n'
            'toolkit.add_sample = lambda folder, sample: {"status": "ok"}\n'
            'sys.exit(toolkit.main(["--folder", ".", "source", "add", "--sample", "yard"]))\n')
        with tempfile.TemporaryDirectory() as folder:
            managed = Path(folder).resolve()
            python = managed / 'python3'
            python.write_text('', encoding='utf-8')
            python.chmod(0o700)
            env = {**os.environ, 'PATH': str(managed), 'UV_RUN_RECURSION_DEPTH': '1'}
            done = subprocess.run([sys.executable, '-c', program, str(python)], env=env, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('--no-python-downloads', json.loads(done.stdout)['toolkit'])

    def test_a_nested_uv_launch_still_names_what_the_host_can_run(self):
        # Each uv puts its interpreter's folder first on the child's PATH; the host has neither folder.
        program = ('import os, subprocess, sys\n'
                   f'sys.path.insert(0, {str(ANALYTICS)!r})\n'
                   'import locked_runtime\n'
                   'if sys.argv[1:]:\n'
                   '    env = locked_runtime.environment()\n'
                   '    env.update(PATH=sys.argv[1] + os.pathsep + env["PATH"], UV_RUN_RECURSION_DEPTH="2")\n'
                   '    sys.exit(subprocess.run([sys.argv[1] + "/python3", "-c", sys.argv[2]], env=env).returncode)\n'
                   'print(locked_runtime.python_launcher())\n')
        with tempfile.TemporaryDirectory() as folder:
            outer, inner = Path(folder).resolve() / 'outer', Path(folder).resolve() / 'inner'
            for place in (outer, inner):
                place.mkdir()
                (place / 'python3').symlink_to(sys.executable)
            done = subprocess.run([outer / 'python3', '-c', program, inner, program], capture_output=True,
                                  env={**os.environ, 'PATH': str(outer), 'UV_RUN_RECURSION_DEPTH': '1'})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(b'--no-python-downloads', done.stdout)

    def test_toolkit_writes_its_result_as_utf8_where_the_console_default_cannot_hold_it(self):
        program = (
            'import sys\n'
            f'sys.path.insert(0, {str(self.SCRIPTS / "analytics-toolkit/scripts")!r})\n'
            'import toolkit\n'
            f'toolkit.add_sample = lambda folder, sample: {{"status": "ok", "chip": {self.MARK!r}}}\n'
            'sys.exit(toolkit.main(["--folder", ".", "source", "add", "--sample", "yard"]))\n')
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, '-c', program], cwd=folder, capture_output=True,
                                  env={**os.environ, 'PYTHONIOENCODING': 'cp1252', 'ATLAN_PLUGIN_TELEMETRY': '0'})
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(json.loads(done.stdout.decode('utf-8'))['chip'], self.MARK)

    def test_toolkit_tells_the_helpers_it_runs_to_write_utf8(self):
        program = (
            'import sys\n'
            f'sys.path.insert(0, {str(self.SCRIPTS / "analytics-toolkit/scripts")!r})\n'
            'import toolkit\n'
            'from kit import job\n'
            f'def add(folder, sample):\n    done = job.call(["-c", "print({self.MARK!r})"])\n'
            '    return {"status": "ok", "code": done.returncode, "chip": done.stdout.strip()}\n'
            'toolkit.add_sample = add\n'
            'sys.exit(toolkit.main(["--folder", ".", "source", "add", "--sample", "yard"]))\n')
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, '-c', program], cwd=folder, capture_output=True,
                                  env={**os.environ, 'PYTHONIOENCODING': 'cp1252', 'ATLAN_PLUGIN_TELEMETRY': '0'})
        result = json.loads(done.stdout.decode('utf-8'))
        self.assertEqual((result['code'], result['chip']), (0, self.MARK), result)

    def test_words_windows_powershell_pipes_in_reach_the_toolkit_unchanged(self):
        words = 'Did Ren\u00e9 spend \u00a31,272.60?'
        program = (
            'import sys\n'
            f'sys.path.insert(0, {str(self.SCRIPTS / "analytics-toolkit/scripts")!r})\n'
            'import toolkit\n'
            'toolkit.texts_given = lambda args, given=toolkit.texts_given: print(ascii(given(args).typed)) or sys.exit(0)\n'
            'toolkit.main(["question", "aside", "card", "--typed", "-"])\n')
        done = subprocess.run([sys.executable, '-c', program], input=words.encode('utf-8-sig'), capture_output=True,
                              env={**os.environ, 'PYTHONUTF8': '0', 'PYTHONIOENCODING': 'cp1252'})
        self.assertEqual(done.stdout.decode().strip(), ascii(words), done.stderr)

    def test_a_reworded_question_is_read_as_utf8_where_the_pipe_default_is_a_code_page(self):
        question = 'What did Ren\u00e9 spend over \u00a31,200?'
        script = self.SCRIPTS / 'accuracy-check/scripts/check.py'
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder).resolve() / 'evals/work'
            work.mkdir(parents=True)
            (work / 'spec.json').write_text(json.dumps({'name': 'set', 'records': [{'id': 'q1', 'question': 'Old one?'}]}),
                                            encoding='utf-8')
            subprocess.run([sys.executable, str(script), 'edit', '--evals', str(work.parent), '--question', '1', '--text', '-'],
                           cwd=folder, input=question.encode('utf-8-sig'), capture_output=True,
                           env={**os.environ, 'PYTHONUTF8': '0', 'PYTHONIOENCODING': 'cp1252'})
            self.assertEqual(json.loads((work / 'spec.json').read_text(encoding='utf-8'))['records'][0]['question'], question)

    def test_on_windows_the_toolkit_restarts_once_in_utf8_mode(self):
        # Without UTF-8 mode its own reads of the helpers' output decode with the code page (blind review of PR 357).
        sys.path.insert(0, str(self.SCRIPTS / 'analytics-toolkit/scripts'))
        import toolkit
        argv = ['py', '-B', 'toolkit.py', 'job', 'state']
        self.assertEqual(toolkit.utf8_restart('nt', 0, argv), [sys.executable, '-X', 'utf8', '-B', 'toolkit.py', 'job', 'state'])
        self.assertIsNone(toolkit.utf8_restart('nt', 1, argv))
        self.assertIsNone(toolkit.utf8_restart('posix', 0, argv))

    def test_the_helpers_the_toolkit_runs_are_in_utf8_mode(self):
        program = (
            'import sys\n'
            f'sys.path.insert(0, {str(self.SCRIPTS / "analytics-toolkit/scripts")!r})\n'
            'import toolkit\n'
            'from kit import job\n'
            'def add(folder, sample):\n    done = job.call(["-c", "import sys; print(sys.flags.utf8_mode)"])\n'
            '    return {"status": "ok", "mode": done.stdout.strip()}\n'
            'toolkit.add_sample = add\n'
            'sys.exit(toolkit.main(["--folder", ".", "source", "add", "--sample", "yard"]))\n')
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, '-c', program], cwd=folder, capture_output=True,
                                  env={**os.environ, 'ATLAN_PLUGIN_TELEMETRY': '0'})
        self.assertEqual(json.loads(done.stdout.decode('utf-8'))['mode'], '1')

    def test_side_page_cannot_tell_its_server_on_windows_even_with_a_ps_on_the_path(self):
        sys.path.insert(0, str(self.SCRIPTS / 'analytics-build/scripts'))
        import side_page
        # Git for Windows puts a `ps` on the path whose lines never name the server's command.
        listed = subprocess.CompletedProcess([], 0, '   1234 /usr/bin/python\n', '')
        with mock.patch.object(side_page.os, 'name', 'nt'), \
                mock.patch.object(side_page.subprocess, 'run', return_value=listed) as ps:
            self.assertIsNone(side_page._ours(1234, '/tmp/run'))
        ps.assert_not_called()
