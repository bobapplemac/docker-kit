# File:        tests/test_stack_archive.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Archive scope, cold fidelity, compression and storage failure fixtures.
# SPDX-License-Identifier: 0BSD
import io
import os
from pathlib import Path
import sys
import tarfile
import unittest
from contextlib import redirect_stdout

from test_repository import Temp

import backup_policy
import repository
import settings
import stack_archive as archive
import storage

COMPRESSION = backup_policy.DEFAULTS["backup"]["compression"]


class Archive(Temp):
    def setUp(self):
        super().setUp()
        self.stack = self.base/"demo"
        self.stack.mkdir()
        self.stage = repository.Stage(self.spec)
        self.real = self.base/"real [raw] & | $ \\."
        self.real.mkdir()
        self.state = settings.Settings()

    def capture(self, inv, hot=False):
        with self.stage.use() as stage:
            inv.capture(stage, COMPRESSION, hot)
            path = stage.path/"stack.tar.gz"
            stats = inv.verify(path, 3<<30, hot)
            self.assertEqual(path.stat().st_size, stats["size"])
            output = path.read_bytes()
        self.assertFalse(list(self.root.iterdir()))
        return tarfile.open(fileobj=io.BytesIO(output), mode="r:gz")

    def test_fidelity(self):
        source = self.stack/"data"
        source.mkdir()
        config = self.stack/".env"
        config.write_text("KEY=synthetic\n")
        (source/"hard").hardlink_to(config)
        (source/"link").symlink_to("/outside")
        (self.stack/".git").mkdir()
        files = self.stack/".docker-kit"
        files.mkdir()
        (files/"config.yaml").write_text("ignore: false\n")
        os.setxattr(config, "user.kit", b"\x00test")
        inv = archive.Inventory(storage.Layout(self.stack))
        self.assertEqual(inv.size, len(config.read_bytes())+14)
        with self.capture(inv) as data:
            self.assertEqual(data.extractfile("demo/.env").read(), config.read_bytes())
            self.assertEqual(data.getmember("demo/.env").pax_headers["SCHILY.xattr.user.kit"], "\x00test")
            self.assertEqual(data.getmember("demo/data/link").linkname, "/outside")
            self.assertEqual(data.getmember("demo/data/hard").linkname, "demo/.env")
            self.assertTrue(data.getmember("demo/.git").isdir())

    def test_materialization(self):
        link = self.stack/"file & [test] |"
        link.symlink_to(self.real)
        (self.real/"payload").write_bytes(b"important")
        (self.real/"nested").symlink_to("/")
        self.state.values["directories"] = {"./"+link.name: {"symlink":str(self.real), "backup":"contents"}}
        layout = storage.Layout(self.stack, {}, self.state)
        inv = archive.Inventory(layout)
        with self.capture(inv) as data:
            self.assertEqual(inv.size, 9)
            member = "demo/"+link.name
            self.assertTrue(data.getmember(member).isdir())
            self.assertEqual(data.extractfile(member+"/payload").read(), b"important")
            self.assertEqual(data.getmember(member+"/nested").linkname, "/")
        self.assertEqual(inv.storage["./"+link.name]["size"], 9)
        link.unlink()
        link.symlink_to(self.base)
        self.assertRaises(repository.Refusal, layout.check)

    def test_nested_policies(self):
        store = self.base/"dataset"
        store.mkdir()
        (store/"important").write_bytes(b"external")
        (self.stack/"link").symlink_to(self.real)
        (self.real/"deep").symlink_to(store)
        directories = self.state.values["directories"] = {
            "./link/deep": {"symlink": str(store), "backup": "symlink"},
            "./link": {"symlink": str(self.real), "backup": "contents"}}
        layout = storage.Layout(self.stack, {}, self.state)
        self.assertEqual(archive.Inventory(layout).size, 0)
        directories["./link/deep"]["backup"] = "contents"
        inv = archive.Inventory(storage.Layout(self.stack, {}, self.state))
        with self.capture(inv) as data:
            self.assertEqual(data.extractfile("demo/link/deep/important").read(), b"external")
        directories["./link/deep"]["symlink"] = str(self.base/"other")
        self.assertRaises(ValueError, storage.Layout, self.stack, {}, self.state)

    def test_excluded_descendant(self):
        library = self.stack/"library"
        library.symlink_to(self.real)
        dataset = self.base/"dataset"
        (dataset/"volume").mkdir(parents=True)
        (dataset/"volume/value").write_text("external")
        inside = library/"active"
        inside.symlink_to(dataset)
        model = {"services":{"app":{"volumes":[dict(type="bind",source=str(inside/"volume"))]}}}
        layout = storage.Layout(self.stack, model)
        self.assertEqual(layout.review, {library})
        for hot in (False, True):
            inv = archive.Inventory(layout)
            with self.capture(inv, hot) as data:
                self.assertEqual(data.getnames(), ["demo", "demo/library"])
            self.assertEqual(list(inv.storage), ["./library"])
            self.assertEqual(inv.storage["./library"]["size"], 0)
            self.assertEqual(inv.storage["./library"]["services"], ["app"])
        # A hidden link is still startup evidence, even when the final directory is unchanged.
        inside.unlink()
        inside.symlink_to(str(dataset)+"/.")
        self.assertRaises(repository.Refusal, layout.check)
        self.state.values["directories"] = {"./library":{"symlink":str(self.real),"backup":"contents"}}
        included = storage.Layout(self.stack, model, self.state)
        self.assertEqual(included.review, {inside})
        with self.capture(archive.Inventory(included)) as data:
            self.assertTrue(data.getmember("demo/library/active").issym())

    def test_reserved_and_excluded(self):
        path = self.stack/"compose.yaml.incomplete"
        path.touch()
        self.assertRaises(repository.Refusal, archive.Inventory, storage.Layout(self.stack))
        path.unlink()
        location = self.base/"external"
        location.mkdir()
        link = self.stack/"link"
        link.symlink_to(location)
        for source in (location, link):
            layout = storage.Layout(self.stack, {"services":{"app":{"volumes":[dict(
                type="bind",source=str(source))]}}})
            stage = repository.Stage(dict(path=str(location/"stage")))
            self.assertRaises(repository.Refusal,layout.separate,stage.before)

    def test_limits(self):
        file = self.stack/"data/db/huge"
        file.parent.mkdir(parents=True)
        with file.open("wb") as dst:
            dst.truncate(6 << 30)
        inv = archive.Inventory(storage.Layout(self.stack), False)
        with redirect_stdout(io.StringIO()) as report:
            self.assertRaises(repository.Refusal, inv.authorize, 5 << 30)
            self.assertEqual(inv.authorize(5 << 30, interactive=True, confirm=lambda _: True),
                             inv.size + inv.size//20)
        self.assertIn("data/db", report.getvalue())
        self.assertIn("6.00GiB", report.getvalue())
        self.assertIsNone(inv.entries)

    def test_exclusions(self):
        link = self.stack/"data"
        link.symlink_to(self.real)
        (self.real/"payload").write_bytes(b"external")
        model = {"services":{"app":{"volumes":[{"type":"bind", "source":str(self.real)}]}}}
        layout = storage.Layout(self.stack, model)
        self.assertEqual(layout.excluded, {str(self.real)})
        self.assertEqual(layout.review, {link})
        inv = archive.Inventory(layout)
        self.assertEqual(inv.size, 0)
        with self.capture(inv) as data:
            self.assertTrue(data.getmember("demo/data").issym())
        self.real.rename(self.base/"lost")
        self.assertRaises(OSError, layout.check)

    def test_invalid_paths(self):
        (self.stack/"oops").symlink_to(self.stack)
        self.state.values["directories"] = {"./oops":{"backup":"contents"}}
        self.assertRaises(ValueError, storage.Layout, self.stack, {}, self.state)
        os.mkfifo(self.stack/"fifo")
        self.assertRaises(ValueError, archive.Inventory, storage.Layout(self.stack))
        overlap = repository.Stage(dict(path=str(self.stack/"another")))
        self.assertRaises(ValueError, storage.Layout(self.stack).separate, overlap.before)

    def test_hot_and_cold(self):
        path = self.stack/"contents"
        path.write_bytes(b"old")
        inv = archive.Inventory(storage.Layout(self.stack))
        path.write_bytes(b"new value")
        self.assertRaises(repository.Refusal, self.capture, inv)
        with self.capture(archive.Inventory(storage.Layout(self.stack)), True) as data:
            self.assertEqual(data.extractfile("demo/contents").read(), b"new value")

    def test_pipeline_errors(self):
        def capture(message, code, hot):
            return archive.compress(["/bin/sh", "-c", 'echo "$1" >&2; exit "$2"', "sim", message, str(code)],
                                    self.base/os.urandom(5).hex(), COMPRESSION, hot=hot)
        benign = "tar: file: file changed as we read it"
        self.assertTrue(capture(benign, 1, True))
        for args in [(benign, 1, False), (benign, 2, True), (benign+"\nPermission denied", 1, True)]:
            self.assertRaises(OSError, capture, *args)
        self.assertRaises(OSError, archive.compress, ["true"], self.base/"bad", dict(COMPRESSION, level=42))


@unittest.skipUnless(os.environ.get("KIT_VM_TESTS") == "1" and os.geteuid() == 0, "disposable guest only")
class Boundaries(Temp):
    def setUp(self):
        import subprocess
        subprocess.run(["systemd-detect-virt", "--vm", "--quiet"], check=True)
        super().setUp()
        self.stack = self.base/"demo"
        self.stack.mkdir()
        self.outside = self.base/"store"
        self.outside.mkdir()
        self.target = self.stack/"nested"
        self.target.mkdir()
        self.command = lambda *args: subprocess.run(args, check=True)
        self.command("mount", "--bind", self.outside, self.target)
        self.addCleanup(self.command, "umount", self.target)
        self.state = settings.Settings()

    def test_required_external_child(self):
        root = self.base/"excluded"
        sub = root/"db"
        sub.mkdir(parents=True)
        link = self.stack/"linked"
        link.symlink_to(root)
        for path in (root,link):
            with self.subTest(source=path):
                self.command("mount","--bind",self.outside,sub)
                try:
                    layout = storage.Layout(self.stack,binds=[path])
                    layout.check()
                    self.command("umount",sub)
                    self.command("mount","--bind",self.outside,sub)
                    self.assertRaises(ValueError,layout.check)
                finally:
                    self.command("umount",sub)

    def test_mounted_file_and_directory(self):
        (self.outside/"private").write_bytes(b"outside")
        file = self.stack/"mounted"
        file.touch()
        self.command("mount", "--bind", self.outside/"private", file)
        self.addCleanup(self.command, "umount", file)
        before = storage.Layout(self.stack)
        self.assertEqual(before.review, {self.target, file})
        inv = archive.Inventory(before)
        self.assertEqual(inv.size, 0)
        with repository.Stage(self.spec).use() as work:
            inv.capture(work, COMPRESSION)
            path = work.path/"stack.tar.gz"
            inv.verify(path, 0)
            with tarfile.open(path) as data:
                self.assertEqual(data.getnames(), ["demo", "demo/mounted", "demo/nested"])
                self.assertEqual(data.getmember("demo/mounted").size, 0)
        model = {"services":{"app":{"volumes":[{"type":"bind", "source":str(file), "read_only":True,
                                              "bind":{"create_host_path":False}}]}}}
        plan = archive.Inventory(storage.Layout(self.stack, model))
        self.assertTrue(plan.storage["./mounted"]["omitted"])
        self.assertNotIn("demo/mounted", [row.name for row in plan.entries])
        self.state.values.update(files={"./mounted":{"backup":"contents"}})
        self.assertEqual(archive.Inventory(storage.Layout(self.stack, {}, self.state)).size, 7)
        self.command("umount", self.target)
        self.command("mount", "--bind", self.outside, self.target)
        self.assertRaises(ValueError, before.check)

    def test_nested_canary(self):
        real = self.base/"data"
        real.mkdir()
        file = real/"online"
        file.touch()
        (self.outside/"marker").touch()
        self.command("mount","--bind",self.outside/"marker",file)
        self.addCleanup(self.command,"umount",file)
        link = self.stack/"data"
        link.symlink_to(real)
        self.state.values["directories"] = {"./data":dict(symlink=str(real),backup="contents")}
        model = {"services":{"app":{"volumes":[dict(type="bind",source=str(link/"online"),read_only=True,
                                                        bind=dict(create_host_path=False))]}}}
        plan = archive.Inventory(storage.Layout(self.stack, model, self.state))
        self.assertTrue(plan.storage["./data/online"]["omitted"])
        self.assertNotIn("demo/data/online", [entry.name for entry in plan.entries])

    def test_nested_boundary(self):
        inner = self.target/"tmpfs"
        inner.mkdir()
        (self.outside/"payload").write_text("outside")
        self.command("mount", "-t", "tmpfs", "-o", "size=16m", "tmpfs", inner)
        self.addCleanup(self.command, "umount", inner)
        (inner/"data").write_text("deep")
        self.state.values["directories"] = {"./nested":{"backup":"contents", "require_mount":True}}
        plan = archive.Inventory(storage.Layout(self.stack, {}, self.state))
        self.assertEqual(plan.size, 7)
        self.assertEqual(plan.storage["./nested/tmpfs"]["backup"], "mountpoint")
        self.state.values["directories"]["./nested/tmpfs"] = {"backup":"contents"}
        plan = archive.Inventory(storage.Layout(self.stack, {}, self.state))
        self.assertEqual(plan.size, 11)
        self.command("setfacl", "-m", "u:1001:rwx,d:u:1001:r-x", inner)
        plan = archive.Inventory(storage.Layout(self.stack, {}, self.state))
        with repository.Stage(self.spec).use() as work:
            plan.capture(work, COMPRESSION)
            path = work.path/"stack.tar.gz"
            plan.verify(path, 11)
            with tarfile.open(path) as data:
                entry = data.getmember("demo/nested/tmpfs")
                self.assertTrue(entry.pax_headers["SCHILY.acl.access"])
                self.assertTrue(entry.pax_headers["SCHILY.acl.default"])
