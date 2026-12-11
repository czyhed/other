"""Local package-boundary checks (no database or network)."""
import tempfile
import unittest
from pathlib import Path

from workbench.packages import Packages, PackageError


class PackagesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.bundle, self.skills = root / 'bundle', root / 'skills'
        self.skills.mkdir()
        self.pkg = self.bundle / 'brief'
        self.pkg.mkdir(parents=True)
        self.doc = self.pkg / 'SKILL.md'
        self.doc.write_text('---\nname: brief\ndescription: Write a brief\n---\nUse references/guide.txt.')
        self.packages = Packages(self.bundle, self.skills)

    def test_expose_whole_package_without_owning_the_source_or_user_files(self):
        guide = self.pkg / 'references' / 'guide.txt'
        guide.parent.mkdir()
        guide.write_text('Format')
        self.assertEqual('Write a brief', self.packages.validate('brief'))
        self.packages.enable('brief')
        self.assertEqual('Format', (self.skills / 'brief/references/guide.txt').read_text())
        self.assertEqual(self.doc.read_text(), self.packages.document('brief'))
        self.packages.disable('brief')
        self.assertFalse((self.skills / 'brief').exists())
        self.assertTrue(guide.is_file())
        (self.skills / 'brief').write_text('unrelated')
        for action in (self.packages.enable, self.packages.disable):
            with self.assertRaises(PackageError):
                action('brief')
        self.assertEqual('unrelated', (self.skills / 'brief').read_text())

    def test_only_one_real_contained_package_can_be_activated(self):
        for name in ('../brief', str(self.pkg), 'missing'):
            with self.assertRaises(PackageError):
                self.packages.validate(name)
        link = self.pkg / 'other'
        link.symlink_to(self.skills, target_is_directory=True)
        with self.assertRaises(PackageError):
            self.packages.validate('brief')
        link.unlink()
        nested = self.pkg / 'nested'
        nested.mkdir()
        (nested / 'SKILL.md').write_text('unassigned')
        with self.assertRaises(PackageError):
            self.packages.validate('brief')
        self.doc.unlink()
        self.doc.symlink_to(nested / 'SKILL.md')
        with self.assertRaises(PackageError):
            self.packages.document('brief')


if __name__ == '__main__':
    unittest.main()
