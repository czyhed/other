"""Run the local route and upstream-call observation, emitting only sanitized measurements."""
from pathlib import Path
import os
import subprocess
import tempfile

harness = Path(__file__).resolve().parent
ticket = harness.parent
backend = ticket.parent/'baseline/backend'
python = '/var/folders/kq/dz44fm994nz94zw2dfqnz_g00000gn/T/ajazz-backend-reconcile-1ry817ht/test-venv/bin/python'
with tempfile.TemporaryDirectory(dir=ticket/'scratch') as home:
    env = {'PATH':os.environ['PATH'],'HOME':home,'TMPDIR':home,'PYTHONDONTWRITEBYTECODE':'1',
           'PYTHONPATH':os.pathsep.join(str(backend/p) for p in ('app','tests'))}
    result = subprocess.run([python,'-B','-m','pytest','-q','-s','--disable-warnings','--tb=line',
                             '-p','no:cacheprovider','-c',backend/'pyproject.toml',harness/'test_launch_policy.py'],
                            cwd=home,env=env,capture_output=True,text=True,timeout=120)
    for line in result.stdout.splitlines():
        if line.startswith('{"scope":') or ' passed' in line or line.startswith(('FAILED','ERROR')):
            print(line)
    raise SystemExit(result.returncode)
