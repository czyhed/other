"""Exercise a packaged Windows supervisor in a new employee workspace, without a model call.

Run with the package's Python, PYTHONPATH set to its repo and site-packages, and
arguments pointing to owned_gateway.py and validation_profile.py.
"""
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

import psutil


def start_supervisor(script, env, files):
    proc = subprocess.Popen([sys.executable, '-P', str(script)], env=env, cwd=files,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    proc.stdin.write(b'W' * 43 + b'\n')
    proc.stdin.flush()
    return proc


def read_ready(proc):
    lines = Queue()
    Thread(target=lambda: lines.put(proc.stdout.readline()), daemon=True).start()
    try:
        assert lines.get(timeout=335).strip() == b'ready', 'Supervisor exited before readiness'
    except Empty as exc:
        raise AssertionError('Supervisor never reported readiness') from exc


def find_gateway(proc):
    parent = psutil.Process(proc.pid)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        for child in parent.children():
            if child.cmdline()[1:] == ['-P', '-m', 'hermes_cli.main', '--profile', 'default', 'gateway', 'run', '--quiet']:
                return child
        time.sleep(.025)
    raise AssertionError('Disposable supervisor did not create its gateway')


def exercise(script, env, files, mode):
    proc = start_supervisor(script, env, files)
    children = []
    try:
        gateway = find_gateway(proc)
        children.append(gateway)
        if mode != 'kill-during-start':
            read_ready(proc)
            children.extend(gateway.children(recursive=True))
        if mode == 'close-owner-pipe':
            duplicate = start_supervisor(script, env, files)
            try:
                assert duplicate.wait(20) == 73, 'Live employee owner was not identified'
                assert proc.poll() is None and gateway.is_running(), 'The original owner was interrupted'
            finally:
                duplicate.kill()
                duplicate.wait(10)
                duplicate.stdin.close()
                duplicate.stdout.close()
            proc.stdin.close()
            assert proc.wait(15) == 0, 'Supervisor failed to exit normally on owner EOF'
        else:
            proc.kill()  # TerminateProcess: Python finally/atexit cannot run.
            proc.wait(10)
        _, alive = psutil.wait_procs(children, timeout=5)
        assert not alive, f'{mode}: {len(alive)} gateway process(es) survived supervisor exit'
        print(f'PASS {mode}: all {len(children)} observed gateway processes exited', flush=True)
    finally:
        proc.kill()
        proc.wait(10)
        proc.stdin.close()
        proc.stdout.close()
        # On an unfixed build, clean up only children observed under our disposable supervisor.
        for child in children:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(children, timeout=5)


def main(script, validation):
    if os.name != 'nt':
        raise SystemExit('This check requires Windows.')
    with TemporaryDirectory(prefix='workbench-job-') as temp:
        base = Path(temp).resolve()
        root, files, desktop, user, skills = (base / name for name in ('hermes', 'files', 'desktop', 'user', 'skills'))
        profile = root / 'profiles' / 'employee'
        local = user / 'AppData' / 'Local'
        roaming = user / 'AppData' / 'Roaming'
        for folder in (profile, files, desktop, skills, local, roaming):
            folder.mkdir(parents=True)
        env = {key: os.environ[key] for key in ('SystemRoot', 'PATH', 'TEMP', 'TMP', 'PYTHONPATH')}
        env.update(HOME=str(user), USERPROFILE=str(user), APPDATA=str(roaming), LOCALAPPDATA=str(local),
                   HERMES_HOME=str(profile), PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1')
        policy = json.dumps({'url': 'http://127.0.0.1:1/model/v1', 'model': 'test', 'models': ['test']})
        subprocess.run([sys.executable, '-P', str(validation), str(base), 'employee', str(skills), policy],
                       env=env, cwd=files, check=True, timeout=120, stdout=subprocess.DEVNULL)
        env.update(HERMES_HOME=str(root), WORKBENCH_MODEL_POLICY=policy)
        for mode in ('kill-during-start', 'kill-after-ready', 'close-owner-pipe'):
            exercise(script, env, files, mode)
        # Windows may deny command-line inspection even when the same-user control
        # pipe identifies its owner. Both readiness and duplicate detection still work.
        restricted = base / 'restricted_supervisor.py'
        restricted.write_text(
            'import runpy\nfrom gateway import status\n'
            'status.live_gateway_pid_for_home = lambda _home: None\n'
            f'entry = runpy.run_path({str(script)!r})\n'
            "raise SystemExit(entry['main']([]))\n", encoding='utf-8')
        exercise(restricted, env, files, 'close-owner-pipe')
        print('PASS private control identity without process-record access', flush=True)


if __name__ == '__main__':
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
