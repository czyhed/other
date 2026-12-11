"""Build the Windows employee MCP SDK component from two digest-pinned portable releases."""
import argparse
import csv
import hashlib
import io
import json
import os
import stat
from collections import deque
from email.parser import BytesHeaderParser
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

SITE = 'resources/agent-payload/venv/Lib/site-packages/'
WINDOWS = dict(os_name='nt', sys_platform='win32', platform_machine='AMD64', platform_release='10',
               platform_system='Windows', platform_version='10.0.19045', python_version='3.14',
               python_full_version='3.14.9', implementation_name='cpython', implementation_version='3.14.9',
               platform_python_implementation='CPython')
EXCLUDED = {'faster-whisper', 'openai-whisper', 'whispercpp', 'whisper-cpp-python', 'vosk', 'ctranslate2',
            'llama-cpp-python', 'llama-cpp', 'llama.cpp', 'ollama', 'torch', 'onnxruntime', 'onnxruntime-gpu',
            'tensorflow', 'tensorflow-cpu', 'vllm', 'transformers', 'mlx', 'mlx-lm', 'sherpa-onnx'}
WEIGHT_SUFFIXES = ('.gguf', '.ggml', '.safetensors', '.onnx', '.tflite', '.pth.tar', '.pt', '.ckpt')


def digest(stream):
    stream.seek(0)
    value = hashlib.file_digest(stream, 'sha256').hexdigest()
    stream.seek(0)
    return value


def indexed(archive):
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise ValueError('Duplicate input ZIP member')
    result = {}
    for name in names:
        if name.startswith(SITE) and name.endswith('.dist-info/METADATA') and '/' not in name[len(SITE):].split('.dist-info/')[0]:
            meta = BytesHeaderParser().parsebytes(archive.read(name))
            key = canonicalize_name(meta['Name'])
            if key in result:
                raise ValueError(f'Duplicate installed distribution: {key}')
            result[key] = (meta, name.removesuffix('METADATA')+'RECORD')
    return result


def runtime_closure(distributions):
    pending = deque([('mcp', '')])
    visited = set()
    while pending:
        name, extra = pending.popleft()
        if (name, extra) in visited:
            continue
        visited.add((name, extra))
        meta, _ = distributions[name]
        for text in meta.get_all('Requires-Dist', []):
            req = Requirement(text)
            key = canonicalize_name(req.name)
            if key in EXCLUDED:
                raise ValueError(f'excluded engine dependency: {key}')
            if req.marker and not req.marker.evaluate({**WINDOWS, 'extra':extra}):
                continue
            if req.url or key not in distributions or distributions[key][0]['Version'] not in req.specifier:
                raise ValueError(f'Unsatisfied pinned dependency: {name} -> {key}')
            pending.extend((key, flag) for flag in ['', *sorted(req.extras)])
    return sorted({name for name, _ in visited})


def wheel_members(archive, record):
    rows = csv.reader(io.StringIO(archive.read(record).decode('utf8')))
    for rel, _hash, _size in rows:
        # Console launchers embed build-host paths. MCP is loaded by Python import.
        if rel.startswith('../../Scripts/') and len(rel.split('/')) == 4 and rel.endswith('.exe'):
            continue
        path = PurePosixPath(rel)
        if path.is_absolute() or '..' in path.parts or str(path) != rel or '\\' in rel or ':' in rel:
            raise ValueError(f'Unexpected wheel path: {rel}')
        if '__pycache__' in path.parts or rel.endswith(('.pyc', '.pdb')):
            continue
        if rel.lower().endswith(WEIGHT_SUFFIXES):
            raise ValueError(f'excluded model weights: {rel}')
        info = archive.getinfo(SITE+rel)
        if info.is_dir() or info.external_attr & 0x400 or stat.S_IFMT(info.external_attr >> 16) not in (0,stat.S_IFREG):
            raise ValueError(f'Unexpected wheel member type: {rel}')
        yield info.filename


def build(full_zip, full_digest, base_zip, base_digest, output):
    if output.exists():
        raise FileExistsError(output)
    with full_zip.open('rb') as f, base_zip.open('rb') as b:
        if digest(f) != full_digest or digest(b) != base_digest:
            raise ValueError('Portable release digest mismatch')
        with ZipFile(f) as full, ZipFile(b) as base:
            available, installed = indexed(full), indexed(base)
            dependencies = runtime_closure(available)
            members, versions = set(), {}
            for name in dependencies:
                meta, record = available[name]
                version = versions[name] = meta['Version']
                if name in installed:
                    if installed[name][0]['Version'] != version:
                        raise ValueError(f'Conflicting base version for {name}')
                    continue
                for member in wheel_members(full, record):
                    if member in base.NameToInfo:
                        if base.read(member) != full.read(member):
                            raise ValueError(f'Conflicting base file: {member}')
                    else:
                        members.add(member)
            if not members:
                raise ValueError('No missing MCP runtime files')
            with TemporaryDirectory(dir=output.parent) as temp:
                candidate = Path(temp)/'mcp-base.zip'
                rows = []
                with ZipFile(candidate, 'x') as pack:
                    for member in sorted(members):
                        content = full.read(member)
                        info = ZipInfo(member)
                        info.create_system = 3
                        info.external_attr = 0o100644 << 16
                        pack.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)
                        rows.append([member,len(content),hashlib.sha256(content).hexdigest()])
                with ZipFile(candidate) as check:
                    if check.namelist() != [row[0] for row in rows]:
                        raise ValueError('Incomplete component ZIP')
                    for member, size, sha in rows:
                        with check.open(member) as entry:
                            if check.getinfo(member).file_size != size or hashlib.file_digest(entry, 'sha256').hexdigest() != sha:
                                raise ValueError(f'Component readback failed: {member}')
                with candidate.open('rb') as stream:
                    report = dict(pack_size=candidate.stat().st_size, pack_sha256=digest(stream), files=rows,
                                  full_sha256=full_digest, base_sha256=base_digest, distributions=versions,
                                  bundled_distributions=sorted(set(dependencies)-installed.keys()))
                os.link(candidate, output)
                return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('full_zip', type=Path)
    parser.add_argument('base_zip', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    receipt = args.output.with_suffix('.receipt.json')
    if receipt.exists():
        parser.error('Choose an unused receipt filename')
    result = build(args.full_zip, '4b3132241db5e20bca431232bf7bb4fb7394aa6889b1046dce2adaf9b0a20e69',
                   args.base_zip, 'b500838814a4d7fa5cf1d0aa591b8f0d5fd235fbc4766cfe6b8a3f1b3642fd6c', args.output)
    with receipt.open('x', encoding='utf8') as out:
        json.dump(result, out, indent=2)
        out.write('\n')
    print(f"{len(result['files'])} files, {result['pack_size']} bytes, sha256={result['pack_sha256']}")
