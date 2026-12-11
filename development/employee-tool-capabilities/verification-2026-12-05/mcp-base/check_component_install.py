"""Exercise the actual component archive through the RC6 restore entry in an empty workspace."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def run(restore, args, success=True):
    proc = subprocess.run([sys.executable, '-I', '-S', '-B', restore, *args], capture_output=True, text=True, timeout=60)
    if (proc.returncode == 0) != success:
        raise RuntimeError(f'{args[0]} unexpected status {proc.returncode}: {proc.stderr}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pack', type=Path)
    parser.add_argument('old_catalog', type=Path)
    parser.add_argument('old_restore', type=Path)
    args = parser.parse_args()
    receipt = json.loads(args.pack.with_suffix('.receipt.json').read_bytes())
    original = args.old_restore.read_bytes()
    old_pin = hashlib.sha256(args.old_catalog.read_bytes()).hexdigest().encode()
    assert original.count(old_pin) == 1
    with tempfile.TemporaryDirectory(dir=args.pack.parent) as tmp:
        root = Path(tmp)/'workbench'
        parts = root/'portable-components'
        parts.mkdir(parents=True)
        source = Path(tmp)/'source'
        release = 'MCP-component-QA'
        repository = source/release
        repository.mkdir(parents=True)
        pack = repository/'mcp-base.zip'
        catalog = dict(release=release, archive_name='AJAZZ-Workbench-x64-WebSlim-RC1.zip',
                       archive_sha256=receipt['full_sha256'], components={'mcp-base':{k:receipt[k] for k in ('files','pack_sha256','pack_size')}})
        raw = json.dumps(catalog,sort_keys=True,separators=(',',':')).encode()
        (parts/'catalog.json').write_bytes(raw)
        helper = parts/'restore.py'
        helper.write_bytes(original.replace(old_pin,hashlib.sha256(raw).hexdigest().encode()))
        content = args.pack.read_bytes()
        pack.write_bytes(content[:-1] + bytes([content[-1]^1]))
        options = ['install', 'mcp-base', '--source', str(source)]
        run(helper, options, success=False)
        assert not (root/'resources').exists() and not (parts/'receipts/mcp-base.sha256').exists()
        shutil.copyfile(args.pack,pack)
        run(helper,options)
        for name, size, sha in receipt['files']:
            entry = root/name
            assert entry.stat().st_size == size and hashlib.sha256(entry.read_bytes()).hexdigest() == sha
        pack.unlink()
        run(helper,options)
        run(helper,['verify','mcp-base'])
        print(json.dumps(dict(restore='RC6 source, QA catalog pin', installed=len(receipt['files']), invalid_pack_rejected=True, offline_reuse=True)))


if __name__ == '__main__': main()
