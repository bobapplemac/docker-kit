# File:        tests/test_install.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Local discovery and integrity checks without system publication.
# SPDX-License-Identifier: 0BSD
import argparse
import io
import json
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import install


class Distribution(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for subdir in ('lib', 'bin', 'standards'):
            shutil.copytree(ROOT/subdir, self.root/subdir, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy(ROOT/'REVISION', self.root)
        self.args = argparse.Namespace(checkout=self.root, archive=None, yes=True)

    def archive(self, member=None):
        path = self.root/'snapshot.tar.gz'
        with tarfile.open(path, 'w:gz') as tar:
            for name in ('lib', 'REVISION', 'bin', 'standards'):
                tar.add(self.root/name, 'docker-kit-main/'+name)
            if member:
                info = tarfile.TarInfo('docker-kit-main/'+member)
                info.size = 1
                tar.addfile(info, io.BytesIO(b'x'))
        return install.snapshot(argparse.Namespace(checkout=None, archive=path))

    def test_same_discovery(self):
        for name in ('additional.py', '.scratch.py', 'test_dev.py', 'trial_test.py', 'tmp.py~', 'old.pyc'):
            (self.root/'lib'/name).write_text('x = 1\n')
        (self.root/'lib/nested').mkdir()
        (self.root/'lib/nested/no.py').touch()
        files, record = install.snapshot(self.args)
        self.assertEqual((files, record), self.archive())
        self.assertIn('lib/additional.py', files)
        for name in ('.scratch.py', 'test_dev.py', 'trial_test.py', 'tmp.py~', 'old.pyc', 'nested/no.py'):
            self.assertNotIn('lib/' + name, files)
        self.assertEqual(install.destination('lib/additional.py'), install.LIB/'additional.py')

    def test_ambiguous(self):
        for member in ('lib/lint.py', 'lib/../escape.py', 'lib//alias.py', 'lib/./extra.py',
                       'lib/Yaml.py', 'lib/bad-name.py', 'lib/yaml.py', 'lib/os.py'):
            with self.subTest(member=member), self.assertRaises(ValueError):
                self.archive(member)
        (self.root/'lib/link.py').symlink_to('lint.py')
        for method in (self.archive, lambda: install.snapshot(self.args)):
            with self.assertRaises(ValueError):
                method()
        (self.root/'lib/link.py').unlink()
        (self.root/'lib/show.py').unlink()
        for method in (self.archive, lambda: install.snapshot(self.args)):
            with self.assertRaises(ValueError):
                method()

    def test_evidence(self):
        _, record = install.snapshot(self.args)
        record['installed_at'] = '2026-01-01T00:00:00+00:00'
        install.validate_record(record)
        for field in record:
            damaged = record.copy()
            del damaged[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                install.validate_record(damaged)
        for path in ('/etc/passwd', 'lib/../../tmp/foreign.py', 'bin/unknown', 'lib/link.pyc'):
            hashes = {**record['components'], path: 'a'*64}
            with self.subTest(path=path), self.assertRaises(ValueError):
                install.validate_record(dict(record, components=hashes, digest=install.manifest_digest(hashes)))
        with self.assertRaises(ValueError):
            json.loads('{"target":1,"target":2}', object_pairs_hook=install.unique)

    def test_repair_uses_original_subset(self):
        files, record = install.snapshot(self.args)
        current = {**files, 'lib/incoming.py': b'added'}
        with patch.object(install, 'snapshot', side_effect=AssertionError):
            self.assertEqual((files, record), install.repair_source(self.args, current, record, {}))

    def test_engine_checksum_does_not_own_sbin(self):
        def evidence(path, mode=None):
            if path == install.HOST/'entry.sha256':
                return install.digest(b'fixture').encode()
            if path == Path('/usr/local/sbin/docker-kit'):
                return b'fixture'

        with patch.object(install, 'read', side_effect=evidence), patch.object(install, 'info', side_effect=evidence):
            with self.assertRaisesRegex(ValueError, 'Unrecognized executable'):
                install.legacy()

    def test_interrupted_consent(self):
        files, record = install.snapshot(self.args)
        old = 'lib/retiring.py'
        original = install.digest(b'original')
        with patch.object(install, 'atomic', side_effect=InterruptedError) as atomic:
            with self.assertRaises(InterruptedError):
                install.publish(files, record, {old: b'local edit'}, {}, [], {old: original})
        self.assertEqual(json.loads(atomic.call_args.args[1])['retiring'], {old: original})


if __name__ == '__main__':
    unittest.main()
