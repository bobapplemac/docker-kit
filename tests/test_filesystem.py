# File:        tests/test_filesystem.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Unprivileged preparation tests with real filesystem identities.
# SPDX-License-Identifier: 0BSD
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"lib"))
import accounts
import filesystem as fs


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


class Filesystem(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)/"app"
        self.root.mkdir()
        self.data = self.root/"data"
        self.external = self.root.parent/"outside"
        self.external.mkdir()
        self.setup = {}
        self.model = None

    def plan(self, recursive=True, history=None):
        return fs.Plan(self.root, self.setup, self.model, {}, set(), history or {}, recursive)

    def test_backup_only_link_is_evidence_not_permission(self):
        self.data.mkdir()
        target = self.data/"nested"
        target.mkdir()
        (self.root/"link").symlink_to(target)
        self.setup = {"directories":{"./data":{"directory_mode":"0750"}, "./link":{"backup":"symlink"}}}
        plan = self.plan()
        self.assertFalse(any(item.actions for item in plan.items))
        self.assertTrue(all(item.status == "ready" for item in plan.items))
        self.assertIn("backup policy only", plan.items[-1].description)
        (self.root/"link").unlink()
        self.setup = {"directories":{"./link":{"backup":"symlink"}}}
        item, = self.plan().items
        self.assertFalse(item.actions)
        self.assertNotEqual(item.status,"ready")

    def test_backup_parent_pin(self):
        self.data.symlink_to(self.external)
        target = self.external/"config"
        target.touch()
        self.setup = {"directories":{"./data":{"backup":"symlink"}}, "files":{str(target):{"mode":"0644"}}}
        plan = self.plan()
        parent, child = plan.items
        self.assertTrue(parent.pinned)
        plan.apply(child)
        self.assertEqual(mode(target),0o644)
        target.chmod(0o600)
        plan = self.plan()
        self.external.rename(self.external.with_name("old"))
        self.external.mkdir()
        target.touch()
        self.assertRaisesRegex(ValueError,"Parent changed",plan.apply,plan.items[-1])
        self.assertEqual(mode(target),0o600)

    def apply(self):
        plan = self.plan()
        for item in plan.items:
            if item.status in ("create", "change"):
                plan.apply(item)
        return self.plan().items

    def test_parents_and_existing(self):
        self.setup.update(files={"./data/deep/new": {"mode":"0600"}, "./seed":{}},
                          directories={"./data": {"mode":"0700"}})
        seed = self.root/"seed"
        seed.write_text("original")
        self.assertTrue(all(item.status == "ready" for item in self.apply()))
        self.assertEqual(mode(self.data), 0o700)
        self.assertEqual(mode(self.data/"deep"), 0o755)
        self.assertEqual(mode(self.data/"deep/new"), 0o600)
        self.assertEqual((mode(seed), seed.read_text()), (0o600,"original"))

    def test_owner_syntax(self):
        for value, ids in (("999",(999,999)), ("999:",(999,None)), (":999",(None,999)),
                           ("1:2",(1,2)), ("root",(0,0)), ("root:3",(0,3)), ("100:root",(100,0))):
            self.assertEqual(accounts.ownership(value, {}), ids)
        for text in (":","2:3:4", "-1", "4294967295", "0:no-such-kit-group"):
            with self.assertRaises(ValueError):
                accounts.ownership(text, {})
        self.assertEqual(accounts.ownership("demo", {"demo":{"uid":2000,"gid":3000}}), (2000,3000))
        self.assertEqual(fs.resolved({"owner":"${PUID}:${PGID}"}, {"PUID":"3","PGID":"5"}, set()), {"owner":"3:5"})
        with self.assertRaises(fs.Incomplete):
            fs.resolved({"owner":"${PUID}:${PGID}"}, {}, set())

    def test_precedence(self):
        directory = self.data/"nested"
        directory.mkdir(parents=True)
        (directory/"other").write_text("unchanged")
        (directory/"script").touch()
        (self.data/"seed").touch()
        self.setup.update(directories={"./data/nested":{"mode":"0750"}, "./data":{
            "file_mode":"0640","directory_mode":"0755","mode":"0711"}},
            files={"./data/nested/script":{"mode":"0700"}})
        self.assertEqual([i.status for i in self.apply()], ["ready"] * 3)
        self.assertEqual(mode(self.data), 0o711)
        self.assertEqual(mode(directory), 0o750)
        self.assertEqual(mode(directory/"other"), 0o640)
        self.assertEqual(mode(directory/"script"), 0o700)
        (directory/"other").chmod(0o600)
        later = self.plan(False)
        self.assertTrue(later.skipped)
        self.assertEqual(later.scanned, 0)
        self.assertEqual(sum(len(i.actions) for i in self.plan().items), 1)

    def test_reference_and_duplicate(self):
        mounts = [{"target":"/db", "type":"bind", "source":str(self.data), "read_only":True},
                  {"target":"/db/init", "type":"bind", "source":str(self.root/"init")},
                  {"target":"/db/volume","type":"volume"}]
        self.model = {"services":{"pg":{"volumes":mounts}}}
        self.setup.update(files={"pg:/db/init/a.sql": {}, "pg:/db/volume/b":{}})
        self.assertCountEqual([i.status for i in self.apply()], ["blocked", "ready"])
        self.assertTrue((self.root/"init/a.sql").is_file())
        self.setup.update(files={"pg:/db/init/a.sql": {}, "./init/a.sql":{}})
        self.assertEqual([i.status for i in self.plan().items], ["invalid"]*2)
        mounts.append(mounts[0])
        with self.assertRaises(ValueError):
            fs.bind_path("pg:/db", self.model)

    def test_conflicts(self):
        self.data.mkdir()
        self.setup.update(files={"./data": {}, "./normal":{}})
        rows = self.apply()
        self.assertEqual([i.status for i in rows], ["blocked","ready"])
        self.assertTrue(self.data.is_dir())
        self.assertTrue((self.root/"normal").is_file())

    def test_canaries(self):
        self.setup.update(directories={"./data":{"symlink":str(self.external), "canary":".live"}})
        row, = self.apply()
        self.assertTrue(row.established)
        marker = self.external/".live"
        marker.write_text("managed elsewhere")
        self.assertTrue(fs.storage_identity([row.resource]))
        self.assertTrue(self.apply()[0].established)
        self.assertEqual(marker.read_text(), "managed elsewhere")
        marker.unlink()
        plan = self.plan(history={"./data":[".live"]})
        self.assertTrue(plan.items[0].recreate)
        with self.assertRaises(ValueError):
            plan.apply(plan.items[0])
        with self.assertRaises(ValueError):
            fs.storage_identity([row.resource])
        self.assertFalse(marker.exists())
        plan.apply(plan.items[0], recreate=True)
        self.assertTrue(marker.exists())
        marker.unlink()
        marker.symlink_to(self.root/"missing")
        self.assertEqual(self.plan().items[0].status, "blocked")

    def test_bad_paths(self):
        for spec in [{"require_mount": True}, {"require_mount": str(self.root)},
                     {"symlink": "data"}, {"symlink":"missing"}, {"symlink":"/etc"},
                     {"symlink":str(self.external), "require_mount":True, "canary":".live"}]:
            self.setup.update(directories={"./data":spec})
            self.assertEqual(self.apply()[0].status, "blocked")
            self.assertFalse(self.data.exists())
            self.assertFalse((self.external/".live").exists())
        for key in ("/etc/passwd", "./../outside", "./.git/config", "./.env", "./.docker-kit/state.json"):
            self.setup = {"files":{key:{}}}
            self.assertEqual(self.plan().items[0].status, "blocked")

    def test_link_correction(self):
        self.data.symlink_to("not-the-right-path")
        self.setup.update(directories={"./data":{"symlink":"../outside"}})
        self.assertEqual(self.apply()[0].status, "ready")
        self.assertEqual(self.data.resolve(), self.external)
        self.data.unlink()
        self.data.mkdir()
        self.assertEqual(self.apply()[0].status, "blocked")
        self.assertFalse(self.data.is_symlink())

    def test_recursive_boundaries(self):
        self.data.mkdir()
        outside = self.external/"original"
        outside.write_text("private")
        leaf = self.data/"leaf"
        self.setup.update(directories={"./data":{"file_mode":"0644"}})
        for make in (lambda: leaf.symlink_to(outside), lambda: leaf.hardlink_to(outside), lambda: os.mkfifo(leaf)):
            make()
            self.assertEqual(self.apply()[0].status, "blocked")
            self.assertEqual(mode(outside), 0o600)
            leaf.unlink()

    def test_replacement(self):
        self.data.mkdir()
        self.setup.update(files={"./data/wanted":{}})
        plan = self.plan()
        self.data.rename(self.root/"original")
        self.data.symlink_to(self.external)
        with self.assertRaises(ValueError):
            plan.apply(plan.items[0])
        self.assertFalse((self.external/"wanted").exists())
        self.data.unlink()
        self.data.mkdir()
        with self.assertRaises(ValueError):
            plan.apply(plan.items[0])
        self.assertFalse((self.data/"wanted").exists())

    def test_target_identity(self):
        self.setup.update(directories={"./data":{"symlink":str(self.external),"canary":".marker"}})
        plan = self.plan()
        self.external.rename(self.root.parent/"before")
        self.external.mkdir()
        with self.assertRaises(ValueError):
            plan.apply(plan.items[0])
        self.assertFalse(self.data.exists())
        self.assertFalse((self.external/".marker").exists())


    def test_unresolved_reservations(self):
        self.setup.update(directories={"./data": {"require_mount":"${MISSING}"}}, files={"./data/seed":{}})
        self.assertEqual([i.status for i in self.apply()], ["unknown", "blocked"])
        self.assertFalse(self.data.exists())
        self.setup["directories"]["./data"] = {"symlink":"./missing"}
        self.apply()
        self.assertFalse(self.data.exists())
        self.data.mkdir()
        (self.data/"seed").touch()
        self.setup.update(directories={"./data":{"file_mode":"0664"}}, files={"./data/seed":{"owner":"$MISSING"}})
        self.apply()
        self.assertEqual(mode(self.data/"seed"), 0o600)
        self.model = {"services":{"app":{"volumes":[{"type":"bind","target":"/d","source":str(self.data)}]}}}
        both = [("./data", {"require_mount":"$MISSING"}), ("app:/d", {"mode":"0755"})]
        for entries in (both, reversed(both)):
            self.setup = {"directories":dict(entries)}
            self.assertTrue(all(i.status == "invalid" for i in self.apply()))
            self.assertEqual(mode(self.data), 0o700)

    def test_implicit_inputs_and_storage_parents(self):
        self.setup = {"files":{"./optional.env/data":{}}}
        plan = fs.Plan(self.root, self.setup, None, {}, set(), {}, True, protected=[self.root/"optional.env"])
        self.assertEqual(plan.items[0].status, "blocked")
        self.assertFalse((self.root/"optional.env").exists())
        (self.data/"storage").mkdir(parents=True)
        self.setup = {"directories":{"./data":{"canary":"storage/.online"},
                                     "./data/storage":{"require_mount":True}}}
        self.assertTrue(all(row.status == "blocked" for row in self.apply()))
        self.assertFalse((self.data/"storage/.online").exists())
        self.setup = {"directories":{"./link":{"symlink":"data","require_mount":True,"owner":"$UNKNOWN"}},
                      "files":{"./data/file":{}}}
        self.assertEqual([i.status for i in self.apply()], ["unknown","blocked"])
        self.assertFalse((self.data/"file").exists())

    def test_link_target_precedence(self):
        self.data.mkdir()
        (self.data/"seed").touch()
        self.setup = {"directories":{"./links/app":{"symlink":"../data", "canary":".ok", "file_mode":"0640"},
                                     "./links":{}},
                      "files":{"./data/seed":{},"./data/new":{}}}
        self.assertTrue(all(row.status == "ready" for row in self.apply()))
        self.assertEqual(mode(self.data/"seed"), 0o640)
        self.assertEqual(mode(self.data/"new"), 0o640)
        self.assertTrue((self.data/".ok").is_file())
        self.setup = {"directories":{"./data":{"file_mode":"0666"}}, "files":{"app:/seed":{"mode":"0600"}}}
        self.assertTrue(all(i.status == "unknown" for i in self.apply()))
        self.assertEqual(mode(self.data/"seed"), 0o640)

    def test_inherited_owner_scopes(self):
        (self.data/"sub").mkdir(parents=True)
        (self.data/"sub"/"entry").touch()
        self.setup.update(directories={"./data":{"owner":"3555","recursive_owner":True},
                                       "./data/sub":{"owner":"3666"}})
        actions = {a.path.name:a.owner for row in self.plan().items for a in row.actions}
        self.assertEqual(actions["entry"], (3555, 3555))
        self.assertEqual(actions["sub"], (3666, 3666))

    def test_parent_loss(self):
        self.data.mkdir()
        (self.data/".ok").touch()
        self.setup.update(directories={"./data":{"canary":".ok"}}, files={"./data/seed":{}})
        plan = self.plan()
        (self.data/".ok").unlink()
        with self.assertRaises(ValueError):
            plan.apply(plan.items[-1])
        self.assertFalse((self.data/"seed").exists())

    def test_link_parent_and_nested_marker(self):
        for index, entries in enumerate((False, True)):
            folder = "./links"+str(index)
            items = [(folder, {}), (folder+"/data", {"symlink":"../../outside"})]
            self.setup = {"directories": dict(reversed(items) if entries else items)}
            self.assertTrue(all(i.status == "ready" for i in self.apply()))
            self.assertEqual((self.root/folder/"data").resolve(), self.external)
        self.setup = {"directories": {"./data":{"canary":"nested/.online"}}}
        self.assertTrue(self.apply()[0].established)
        self.assertTrue((self.data/"nested/.online").is_file())

    def test_link_parent_change(self):
        self.setup = {"directories":{"./links":{"mode":"0775"},
                                     "./links/app":{"symlink":"../../outside","mode":"0750"}}}
        self.assertEqual([r.status for r in self.apply()], ["ready","blocked"])
        self.assertEqual(mode(self.external), 0o700)
        self.assertFalse((self.root/"links/app").is_symlink())
        self.setup["directories"]["./links"]["mode"] = "0750"
        plan = self.plan()
        with self.assertRaises(ValueError):
            plan.apply(plan.items[-1])  # The operator declined the parent correction.
        self.assertEqual(mode(self.external), 0o700)
        self.assertTrue(all(row.status == "ready" for row in self.apply()))
        self.assertEqual(mode(self.external), 0o750)

    def test_file_link_limits(self):
        (self.external/"key").touch()
        for suffix in ("/", "/."):
            self.setup = {"files":{"./key":{"symlink":"../outside/key"+suffix}}}
            self.assertEqual(self.apply()[0].status, "blocked")
            self.setup = {"directories":{"./data":{"canary":".live"+suffix}}}
            self.assertEqual(self.apply()[0].status, "blocked")
        self.setup = {"directories":{"./data":{"canary":".ssh/authorized_keys"}}}
        self.assertEqual(self.apply()[0].status, "blocked")
        self.setup = {"files":{"./key":{"symlink":"../outside/key","mode":"0640"}}}
        self.assertEqual(self.apply()[0].status, "ready")
        self.assertEqual(mode(self.external/"key"), 0o640)
        self.assertTrue((self.root/"key").is_symlink())

    def test_more_specific_unsupported(self):
        model = {"services":{"app":{"volumes":[{"target":"/tree","type":"bind","source":str(self.data)}]}}}
        for special in ("/tree/private", "//tree/private", "/tree/tmp/../private"):
            model["services"]["app"]["tmpfs"] = [special]
            with self.assertRaises(ValueError):
                fs.bind_path("app:/tree/private/file", model)

    def test_account_conflicts(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        with (patch.object(accounts, "lookup", return_value=None),
              patch.object(accounts.pwd, "getpwall", return_value=[SimpleNamespace(pw_name="other",pw_gid=3456)]) as users,
              patch.object(os, "getgrouplist", return_value=[3456,9])):
            with self.assertRaises(ValueError):
                accounts.status("synthetic", {"uid":3456})
            users.return_value = []
            with self.assertRaises(ValueError):
                accounts.status("synthetic", {"uid":3456})


if __name__ == "__main__":
    unittest.main()
