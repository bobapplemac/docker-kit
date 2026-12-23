# File:        tests/test_repository.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Filesystem repository, publication, ownership and lock safety.
# SPDX-License-Identifier: 0BSD
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lib"))
import repository as repo
import receiver as fs


class Temp(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        scope = patch.multiple(repo, STATE=self.base/"results", OWNERS=self.base/"owners")
        scope.start()
        self.addCleanup(scope.stop)
        self.root = self.base/"path with spaces and 'quotes'"
        self.spec = dict(path=str(self.root))
        self.dest = repo.Repository(self.spec)

    def init(self):
        self.dest.initialize(self.dest.describe())


class Repository(Temp):
    def test_adoption(self):
        self.assertRaises(fs.Refusal, self.dest.preflight)
        self.assertFalse(self.root.exists())
        self.root.mkdir()
        saved = self.root/"historical"
        saved.write_bytes(b"old")
        before = self.dest.describe()
        self.assertRaises(fs.Refusal, self.dest.initialize, before)
        self.dest.initialize(before, adopt=True)
        mark = self.root/fs.MARKER
        initial = mark.read_bytes()
        self.assertEqual(self.dest.owner, fs.decode(initial))
        self.assertEqual(mark.stat().st_mode & 0o777, 0o600)
        repo.Repository(self.spec).preflight()
        with patch.object(repo, "SYSTEM", "someone-else"):
            self.assertRaises(fs.Refusal, repo.Repository(self.spec).preflight)
        self.dest.ledger.unlink()
        self.assertRaises(fs.Refusal, self.dest.initialize, self.dest.describe(), adopt=True)
        mark.write_bytes(b"{")
        self.assertRaises(ValueError, self.dest.describe)
        mark.unlink()
        self.assertRaises(fs.Refusal, self.dest.preflight)
        fresh = repo.Repository(self.spec)
        fresh.initialize(fresh.describe(), adopt=True)
        self.assertNotEqual(mark.read_bytes(), initial)
        self.assertEqual(saved.read_bytes(), b"old")

    def test_path_safety(self):
        self.assertRaises(fs.Refusal, repo.Repository(dict(self.spec, require_mount=True)).describe)
        self.assertFalse(self.root.exists())
        self.root.symlink_to(self.base)
        self.assertRaises(OSError, self.dest.describe)
        self.root.unlink()
        self.init()
        self.assertRaises(fs.Refusal, self.dest.edit, "images/../unsafe", {})
        (self.root/"images").rmdir()
        (self.root/"images").symlink_to(self.base)
        self.assertIn("error", self.dest.inventory()["images"])
        self.assertRaises(OSError, self.dest.preflight)
        with fs.folder(self.root) as (fd, _):
            info = fs.facts(fd, self.root)
            self.assertTrue(repo.overlap(info, info))
            self.assertFalse(repo.overlap(info, dict(info, backing=info["backing"]+"2")))
        old = self.root.rename(self.base/"old")
        self.root.mkdir()
        (self.root/fs.MARKER).write_bytes((old/fs.MARKER).read_bytes())
        self.assertRaises(fs.Refusal, self.dest.preflight)

    def test_probe_no_probe(self):
        self.init()
        def report():
            return {file:fs.token(file.lstat()) for file in [self.base, *self.base.rglob("*")]}
        before = report()
        self.dest.preflight(False)
        self.assertFalse(self.dest.inventory())
        self.assertEqual(report(), before)
        self.dest.preflight(True)
        self.assertEqual(set(before), set(report()))

    def test_pair(self):
        self.init()
        path = self.base/"file"
        path.write_bytes(b"exact")
        name = "stacks/demo/demo-20261122-113012Z."
        upload = name+"tar.gz"
        document = name+"json"
        checksum = fs.digest(io.BytesIO(b"exact"))
        self.assertRaises(fs.Refusal, self.dest.publish, upload, path, dict(checksum, size=6))
        self.assertFalse(self.dest.inventory())
        self.dest.publish(upload, path, checksum)
        self.assertRaises(FileExistsError, self.dest.publish, upload, path, checksum)
        self.dest.edit(document, {"note":"One"})
        first = self.dest.inventory()
        self.assertEqual(self.dest.verify(upload, first[upload]["stamp"]), checksum)
        self.dest.edit(document, {"note":"Two"}, first[document]["sha256"])
        self.assertRaises(fs.Refusal, self.dest.edit, document, {}, first[document]["sha256"])
        self.assertRaises(fs.Refusal, self.dest.remove, document, first[document]["sha256"], first[upload]["stamp"])
        self.assertEqual(self.dest.inventory()[document]["data"]["note"], "Two")
        (self.root/fs.MARKER).unlink()
        self.assertRaises(fs.Refusal, self.dest.remove, document,
                          self.dest.inventory()[document]["sha256"], first[upload]["stamp"])
        self.assertIn(upload, self.dest.inventory())

    def test_stage(self):
        stage = repo.Stage(self.spec)
        self.assertFalse(self.root.exists())
        with self.assertRaises(KeyboardInterrupt), stage.use() as work:
            (work.path/"image.tar.gz").touch()
            raise KeyboardInterrupt
        self.assertEqual(list(self.root.iterdir()), [])
        unrelated = self.root/(".docker-kit-"+"a"*32)
        unrelated.mkdir()
        with repo.Stage(self.spec).use() as work:
            self.assertTrue(work.check()["writable"])
        self.assertEqual(list(self.root.iterdir()), [unrelated])
        with self.assertRaises(fs.Refusal), repo.Stage(self.spec).use() as work:
            (work.path/"foreign").touch()
        with self.assertRaises(fs.Refusal), repo.Stage(self.spec).use():
            pass
        self.assertEqual(len(list(self.root.glob("*/foreign"))), 1)

    def test_moved_staging(self):
        stage = repo.Stage(self.spec)
        with self.assertRaises(fs.Refusal), stage.use() as work:
            (work.path/"stack.tar.gz").touch()
            moved = (stage.root/work.receipt["name"]).rename(self.base/"moved")
            self.assertRaises(fs.Refusal,work.check)
        self.assertTrue(stage.record.exists())
        self.assertTrue((moved/"stack.tar.gz").exists())
        with self.assertRaises(fs.Refusal), stage.use():
            self.fail("Moved invocation must be reviewed.")

    def test_lock_matrix(self):
        operations = ("backup", "verify", "prune", "gc", "restore", "setup")
        for a in operations:
            for b in operations:
                with self.subTest(a=a, b=b), repo.lock(a):
                    if {a, b} == {"backup", "verify"}:
                        with repo.lock(b):
                            pass
                    else:
                        with self.assertRaises(repo.Busy), repo.lock(b):
                            pass
