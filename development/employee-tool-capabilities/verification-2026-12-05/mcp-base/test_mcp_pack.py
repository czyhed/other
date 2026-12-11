import csv
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from mcp_pack import build

SITE = 'resources/agent-payload/venv/Lib/site-packages/'


def distribution(archive, name, version, dependencies=(), files=None):
    info = f'{name}-{version}.dist-info/'
    content = {f'{name}/__init__.py': b'', **(files or {}), info+'METADATA': (
        f'Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n' + ''.join(f'Requires-Dist: {d}\n' for d in dependencies) + '\n').encode()}
    record = io.StringIO()
    writer = csv.writer(record)
    for path in [*content, info+'RECORD']:
        writer.writerow([path, '', ''])
    content[info+'RECORD'] = record.getvalue().encode()
    for path, data in content.items():
        archive.writestr(SITE+path, data)


class McpPackTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.full = self.dir/'full.zip'
        self.base = self.dir/'base.zip'
        self.out = self.dir/'mcp-base.zip'

    def assemble(self, *, extra_files=None, extra_deps=(), common_version='1'):
        with ZipFile(self.full,'w') as archive:
            distribution(archive, 'mcp', '2', ('common[crypto]>=1', 'win; sys_platform == "win32"', 'other; sys_platform == "darwin"', *extra_deps), extra_files)
            distribution(archive, 'common', '1', ('cryptolib; extra == "crypto"',))
            distribution(archive, 'cryptolib', '1')
            distribution(archive, 'win', '1')
            distribution(archive, 'other', '1')
            distribution(archive, 'local_inference', '1')
        with ZipFile(self.base,'w') as archive:
            distribution(archive, 'common', common_version, ('cryptolib; extra == "crypto"',))

    def invoke(self):
        return build(self.full, hashlib.sha256(self.full.read_bytes()).hexdigest(), self.base, hashlib.sha256(self.base.read_bytes()).hexdigest(), self.out)

    def test_runtime_dependencies_for_windows_extras_and_preinstalled_files(self):
        self.assemble()
        report = self.invoke()
        with ZipFile(self.out) as archive:
            names = archive.namelist()
            self.assertEqual(set(names), {row[0] for row in report['files']})
            self.assertEqual(sorted(names), names)
            self.assertIn(SITE+'mcp/__init__.py', names)
            self.assertIn(SITE+'win/__init__.py', names)
            self.assertIn(SITE+'cryptolib/__init__.py', names)
            self.assertFalse(any('/common' in n or '/other' in n or 'local_inference' in n for n in names))
        self.assertEqual(report['pack_sha256'], hashlib.sha256(self.out.read_bytes()).hexdigest())

    def test_incompatible_installed_version_fails_before_output(self):
        self.assemble(common_version='9')
        with self.assertRaises(ValueError): self.invoke()
        self.assertFalse(self.out.exists())

    def test_rejects_engine_requirement_even_when_marker_would_omit_it(self):
        self.assemble(extra_deps=('faster-whisper; sys_platform == "darwin"',))
        with self.assertRaisesRegex(ValueError,'excluded'): self.invoke()
        self.assertFalse(self.out.exists())

    def test_rejects_weight_file_even_in_allowed_distribution(self):
        self.assemble(extra_files={'mcp/data/model.safetensors': b'weight'})
        with self.assertRaisesRegex(ValueError,'excluded'): self.invoke()
        self.assertFalse(self.out.exists())

    def test_bad_input_digest_never_creates_pack(self):
        self.assemble()
        with self.assertRaisesRegex(ValueError,'digest'):
            build(self.full, '0'*64, self.base, '1'*64, self.out)
        self.assertFalse(self.out.exists())


if __name__ == '__main__':
    unittest.main()
