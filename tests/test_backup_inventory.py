# File:        tests/test_backup_inventory.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Read-only browsing and revalidated, single-point management.
# SPDX-License-Identifier: 0BSD
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_manifests import ARCHIVE, FACTS, FIRST, SECOND, point, publish
from test_repository import Temp

import backup
import backup_inventory as library
import backup_policy as policy
import backup_run as run
import manifests as meta
import receiver as fs
import repository as repo

ROOT = Path("/opt")


class Management(Temp):
    def setUp(self):
        super().setUp()
        self.init()
        self.image = publish(self.dest,self.base,dict(meta.image_record(FIRST,ARCHIVE,FACTS),images=5))
        self.point = publish(self.dest,self.base,dict(point(),extra="keep"))
        self.manifest = str(self.root/(self.point+".json"))
        self.images = str(self.root/(self.image+".json"))
        self.settings = dict(policy.DEFAULTS["backup"], destinations={"main":dict(self.spec,default=True)})
        host = SimpleNamespace(values={"backup":self.settings})
        self.enterContext(patch.object(run,"host",return_value=host))
        self.enterContext(patch.object(run,"discover",return_value=[]))
        self.enterContext(patch.object(backup.config,"load",return_value={"stack_root":str(ROOT)}))
        self.enterContext(patch.object(backup,"os",SimpleNamespace(geteuid=lambda:0)))
        self.tty = self.enterContext(patch("sys.stdin.isatty",return_value=False))
        self.text = io.StringIO()
        self.enterContext(redirect_stdout(self.text))
        self.enterContext(redirect_stderr(self.text))

    def record(self):
        return fs.decode(Path(self.manifest).read_bytes())

    def test_protect_note(self):
        record = self.record()
        self.assertEqual(backup.main(["protect",self.manifest]),0)
        self.assertRaisesRegex(fs.Refusal,"Protected",backup.main,["delete",self.manifest,"--yes"])
        note = "Before app upgrade #3"
        self.assertEqual(backup.main(["note",self.manifest,note]),0)
        self.assertEqual(self.record(),dict(record,protected=True,note=note))
        self.assertRaises(fs.Refusal,backup.main,["note",self.manifest,"a\nb"])
        backup.main(["note",self.manifest,""])
        backup.main(["unprotect",self.manifest])
        self.assertEqual(self.record(),record)
        self.assertRaisesRegex(fs.Refusal,"--yes",backup.main,["delete",self.manifest])
        self.assertTrue(Path(self.manifest).exists())

    def test_typed_even_with_yes(self):
        self.tty.return_value = True
        for entry in ("yes"," app","*", "APP"):
            with patch("builtins.input",return_value=entry) as answer:
                self.assertNotEqual(backup.main(["delete",self.manifest,"--yes"]),0)
                answer.assert_called_once()
            self.assertTrue(Path(self.manifest).exists())
        self.assertIn("LAST RECOVERY POINT",self.text.getvalue())
        self.assertIn("LAST KNOWN-GOOD",self.text.getvalue())
        with patch("builtins.input",return_value="app") as answer:
            self.assertEqual(backup.main(["delete",self.manifest]),0)
            answer.assert_called_once()
        self.assertTrue(meta.Catalog(self.dest).vacant(self.point))
        self.assertTrue(Path(self.images).exists())

    def test_unattended_one_only(self):
        other = publish(self.dest,self.base,point(stack="other"))
        publish(self.dest,self.base,dict(point("2026-08-01T01:10:00Z"),verification=None))
        self.assertEqual(backup.main(["delete",self.manifest,"--yes"]),0)
        self.assertIn("LAST KNOWN-GOOD",self.text.getvalue())
        self.assertNotIn("LAST RECOVERY POINT",self.text.getvalue())
        catalog = meta.Catalog(self.dest)
        self.assertTrue(catalog.vacant(self.point))
        self.assertEqual(len(catalog.stacks["app"]),1)
        self.assertFalse(catalog.vacant(other))
        self.assertFalse(catalog.vacant(self.image))

    def test_limited_survivors(self):
        for day,fields in (("03",dict(ident=None)),("04",dict(history=True))):
            publish(self.dest,self.base,point(f"2026-02-{day}T01:10:00Z",**fields))
        backup.main(["delete",self.manifest,"--yes"])
        self.assertIn("LAST KNOWN-GOOD",self.text.getvalue())

    def test_replica_names_in_limited_point(self):
        data = point("2026-02-02T00:00:00Z", ident=SECOND)
        data["images"][SECOND] = dict(archived=False, limitation="unavailable")
        replicas = data["services"]["app"]["replicas"]
        replicas.append(dict(replicas[0], name="web-2", number=2))
        publish(self.dest, self.base, data)
        row = library.inventory(self.dest, ["main"], "app", False)["records"][0]
        self.assertEqual(row["image_coverage"], "incomplete")
        for verbose in (True, False):
            text = library.details(row, verbose)
            self.assertIn(" · web-2", text)
            self.assertIn(" · web", text.replace(" · web-2",""))
            self.assertIn("exact image unavailable", text)

    def test_forbidden(self):
        for address in (self.images, self.manifest.replace("app-","*-"),self.manifest+".bak",
                        "/tmp/other.json","untrusted:/etc/settings.json",self.manifest.replace("stacks/","../")):
            with self.subTest(address=address), patch.object(repo,"command",side_effect=AssertionError()):
                self.assertRaises(fs.Refusal, backup.main, ["delete",address,"--yes"])
        with repo.lock("backup"):
            self.assertRaises(repo.Busy,backup.main,["protect",self.manifest])
        self.dest.ledger.unlink()
        self.assertRaisesRegex(fs.Refusal,"ownership",backup.main,["delete",self.manifest,"--yes"])
        self.assertTrue(Path(self.manifest).exists())

    def test_change_while_selecting(self):
        self.tty.return_value = True
        def change(_):
            with repo.lock("prune"):
                Path(self.manifest).write_bytes(fs.encode(dict(self.record(),protected=True)))
            return "app"
        with patch("builtins.input",side_effect=change):
            self.assertRaisesRegex(fs.Refusal,"changed",backup.main,["delete",self.manifest])
        self.assertTrue(self.record()["protected"])
        original = repo.lock
        @contextmanager
        def swap(key):
            with original(key):
                path = self.root/(self.point+".tar.gz")
                path.write_bytes(b"X"*path.stat().st_size)
                yield
        with patch.object(repo,"lock",swap):
            self.assertRaisesRegex(fs.Refusal,"changed",backup.main,["unprotect",self.manifest])
        self.assertTrue(self.record()["protected"])

    def test_cas(self):
        original = repo.Repository.edit
        def raced(dest, name, *args, **kwargs):
            Path(self.manifest).write_bytes(fs.encode(dict(self.record(),note="Other operator")))
            original(dest,name,*args,**kwargs)
        with patch.object(repo.Repository,"edit",raced):
            self.assertRaisesRegex(fs.Refusal,"Concurrent", backup.main, ["protect",self.manifest])
        self.assertFalse(self.record()["protected"])
        self.assertEqual(self.record()["note"],"Other operator")

    def test_survivor_or_ownership_lost_before_delete(self):
        library_key = publish(self.dest,self.base,meta.image_record(SECOND,ARCHIVE,FACTS))
        publish(self.dest,self.base,point("2026-08-01T01:10:00Z",ident=SECOND))
        original = repo.Repository.remove
        for path in (self.root/(library_key+".tar.gz"), self.dest.ledger):
            data = path.read_bytes()
            def lost(dest, *args, **kwargs):
                path.unlink()
                original(dest,*args,**kwargs)
            with patch.object(repo.Repository,"remove",lost):
                self.assertRaises(fs.Refusal,backup.main,["delete",self.manifest,"--yes"])
            self.assertTrue(Path(self.manifest).exists())
            path.write_bytes(data)

    def test_protection_changed_during_receiver_inventory(self):
        inventory = fs.inventory
        def refresh(*args, **kwargs):
            rows = inventory(*args, **kwargs)
            if kwargs.get("stamps_only"):
                Path(self.manifest).write_bytes(fs.encode(dict(self.record(),protected=True)))
            return rows
        with patch.object(fs,"inventory",refresh):
            self.assertRaises(fs.Refusal,backup.main,["delete",self.manifest,"--yes"])
        self.assertTrue(self.record()["protected"])
        self.assertTrue((self.root/(self.point+".tar.gz")).is_file())

    def test_selective_verification(self):
        publish(self.dest,self.base,meta.image_record(SECOND,ARCHIVE,FACTS))
        publish(self.dest,self.base,point(stack="second"))
        with patch.object(repo.Repository,"verify",autospec=True,side_effect=repo.Repository.verify) as check:
            backup.main(["verify",self.manifest])
            self.assertEqual([c.args[1] for c in check.call_args_list],
                             [self.point+".tar.gz",self.image+".tar.gz"])
            check.reset_mock()
            backup.main(["verify",self.images])
            self.assertEqual([c.args[1] for c in check.call_args_list],[self.image+".tar.gz"])
            check.reset_mock()
            backup.main(["verify",self.images,"--dry-run"])
            check.assert_not_called()

    def test_unsafe_single_preview(self):
        (self.root/(self.image+".tar.gz")).chmod(0o777)
        self.assertEqual(backup.main(["verify",self.images,"--dry-run"]),5)
        self.assertIn("unreadable",self.text.getvalue())

    def test_static(self):
        publish(self.dest,self.base,meta.image_record(SECOND,ARCHIVE,FACTS))
        with repo.lock("prune"), patch.object(library,"browse",side_effect=AssertionError()):
            for command in (["list"],["list","--plain","--all","-v"],["list","--images"]):
                self.assertEqual(backup.main(command),0)
        for word in ("Backups","Stack archives","Reclaimable","docker-restore",
                     "Latest","Historical names","SHA-256","Verified","12 B"):
            self.assertIn(word,self.text.getvalue())
        with redirect_stdout(io.StringIO()) as out:
            backup.main(["list","--images","--json"])
        item = json.loads(out.getvalue())["destinations"][0]
        self.assertEqual(item["totals"]["reclaimable_images"],ARCHIVE["size"])
        self.assertEqual(item["records"][1]["reference_count"],0)

    def test_missing_browser_dependency(self):
        self.tty.return_value = True
        with patch.dict("sys.modules",{"terminal":None}), patch.dict("os.environ",{"TERM":"xterm"}), (
                patch("sys.stdout.isatty",return_value=True)):
            self.assertEqual(backup.main(["list"]),0)
        self.assertIn("static list",self.text.getvalue())
        self.assertIn("doctor --repair",self.text.getvalue())
        self.assertIn("Stack archives",self.text.getvalue())
