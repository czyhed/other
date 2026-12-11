"""Keep one employee gateway alive for precisely this verified desktop session."""
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import time

from gateway.status import get_process_start_time, live_gateway_pid_for_home
from hermes_cli.gateway_runtime import DEFAULT_ENSURE_TIMEOUT, workbench_endpoint
from hermes_cli.gateway_runtime_discovery import query_identify
from hermes_cli.gateway_runtime_progress import StartRunway


def contain_windows_supervisor():
    import ctypes
    from ctypes import wintypes
    from hermes_cli.local_runtime.processes import _ExtendedLimits

    api = ctypes.WinDLL('kernel32', use_last_error=True)
    for name, args, result in (
        ('CreateJobObjectW', [ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE),
        ('SetInformationJobObject', [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL),
        ('GetCurrentProcess', [], wintypes.HANDLE),
        ('AssignProcessToJobObject', [wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
        ('CloseHandle', [wintypes.HANDLE], wintypes.BOOL),
    ):
        fn = getattr(api, name)
        fn.argtypes, fn.restype = args, result
    # A non-inheritable handle with no name and no breakaway flags. Joining BEFORE
    # Popen puts even a not-yet-initialized child in the job at process creation.
    job = api.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = _ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    try:
        if not api.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not api.AssignProcessToJobObject(job, api.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())
    except BaseException:
        api.CloseHandle(job)
        raise
    # The OS owns the final close at process exit, including TerminateProcess.
    # Closing here would kill this supervisor as well as its gateway.


def watch_desktop_pipe(closed):
    # The Windows desktop owns the write end. EOF also cancels a cold start.
    try:
        os.read(sys.stdin.fileno(), 1)
    finally:
        closed.set()
    if os.name == 'nt':
        # Even if discovery is wedged, an abandoned desktop cannot leave a gateway.
        # The ordinary main-thread teardown exits before this grace period elapses.
        time.sleep(15)
        os._exit(0)


def workspace_owner(root, employee):
    # Only the root control channel can attest that our child serves this employee.
    # A separate profile owner (or another workspace's same-named employee) cannot.
    try:
        identity = query_identify(root, timeout=.5)
        pid = identity.get('pid')
        birth = identity.get('start_time')
        owner_home = identity.get('hermes_home')
        if (identity.get('kind') == 'hermes-gateway' and type(pid) is int and pid > 0
                and type(birth) is int and isinstance(owner_home, str)
                and Path(owner_home) == root and get_process_start_time(pid) == birth):
            return pid, all(workbench_endpoint(identity, home, root).state == 'ready' for home in (root, employee))
    except (OSError, ValueError, TypeError):
        pass  # An absent/starting owner or an invalid peer is never ready.
    return None, False


def main(args):
    # A stale launcher must not export a credential to discovery or any child.
    os.environ.pop('WORKBENCH_INFERENCE_KEY', None)
    root = Path(os.environ['HERMES_HOME']).resolve(strict=True)
    employee = root / 'profiles' / 'employee'
    if workspace_owner(root, employee)[0] or any(live_gateway_pid_for_home(home) for home in (root, employee)):
        return 73
    if os.name == 'nt':
        contain_windows_supervisor()
    env = {**os.environ, 'HERMES_HOME': str(root), 'HERMES_GATEWAY_DETACHED': '1', 'WORKBENCH_GRANT_STDIN': '1'}
    if args:  # Legacy macOS launcher passes the grant on a private descriptor.
        with os.fdopen(9, 'rb') as stream:
            grant = stream.readline(46)
    else:
        grant = sys.stdin.buffer.readline(46)
    if not grant.endswith(b'\n') or len(grant) > 44:
        raise ValueError('Invalid workspace grant frame')
    # Do not follow active_profile (initially employee) or import from the employee files cwd.
    cmd = [sys.executable, '-P', '-m', 'hermes_cli.main', '--profile', 'default', 'gateway', 'run', '--quiet']
    closed = Event()
    if not args:
        Thread(target=watch_desktop_pipe, args=(closed,), daemon=True).start()
    runway = StartRunway(None, DEFAULT_ENSURE_TIMEOUT)
    gateway = subprocess.Popen(
        cmd, env=env, stdin=subprocess.PIPE, stdout=sys.stderr, stderr=sys.stderr,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
    )
    try:
        with gateway.stdin:
            gateway.stdin.write(grant)
        while not closed.is_set():
            code = gateway.poll()
            if time.monotonic() >= runway.extend((), gateway):
                return 124
            if code is not None:
                raise RuntimeError('员工网关未能就绪，请重新登录。')
            if workspace_owner(root, employee) == (gateway.pid, True):
                break
            closed.wait(.15)
        else:
            return 0
        if args:  # macOS native desktop; the supervisor holds the workspace lock
            return subprocess.call(args)
        print('ready', flush=True)
        closed.wait()
        return 0
    finally:
        if gateway.poll() is None:
            gateway.terminate()
            try:
                gateway.wait(10)
            except subprocess.TimeoutExpired:
                gateway.kill()
                gateway.wait()


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
