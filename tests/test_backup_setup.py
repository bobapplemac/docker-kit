# File:        tests/test_backup_setup.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Check sparse wizard settings, policy preservation and cron choices.
# SPDX-License-Identifier: 0BSD
from contextlib import redirect_stdout
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_repository import Temp
from test_manifests import container, FACTS, FIRST, MODEL

import backup_setup as wizard
import backup_run as run
import config
import images
import repository as repo
import localfiles
import receiver as fs
import settings

KEY = ("backup","enabled")


class Setup(Temp):
    def setUp(self):
        super().setUp()
        self.host = self.base/"host.yaml"
        self.enterContext(patch.object(config,"HOST",self.host))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(wizard.schedule,"CRON",self.base/"cron"))

    def test_patch(self):
        for text in ("", "# preserve\n","backup: {} # preserve\n","backup: {mode: hot} # preserve\n",
                     "backup:\n  mode: hot # preserve\n", "backup: {enabled: false} # preserve\n",
                     "backup:\n  enabled: false # preserve\n","ignore: false"):
            raw = wizard.replace(text.encode(),KEY,True)
            state = settings.Settings()
            state.apply("local","local",settings.document(raw,"local"))
            self.assertTrue(state.valid)
            self.assertTrue(state.values["backup"]["enabled"])
            if "#" in text:
                self.assertIn("# preserve",raw.decode())
        for raw in (b"---\n",b"# comment\r\n",b"backup: {inherit: host}",b"backup: {mode: hot,}"):
            self.assertRaises(ValueError,wizard.replace,raw,KEY,True)
        test = b"backup:\n  tags:\n    - old\n    - example # inline\n  enabled: true\n"
        new = wizard.replace(test,("backup","tags"),["new"])
        self.assertEqual(new,b'backup:\n  tags:\n    ["new"] # inline\n  enabled: true\n')
        self.assertRaises(ValueError,wizard.replace,test.replace(b"- old",b"- old # keep"),("backup","tags"),[])

    def test_host_minimal(self):
        self.host.write_bytes(b"# Header\n")
        with patch.object(config,"load",return_value={"stack_root":"/opt"}):
            setup = wizard.Wizard()
        setup.edit({("backup","max_size"):"5G",("backup","retention","keep_daily"):7})
        self.assertFalse(setup.changes)
        setup.edit({("backup","destinations","primary","path"):"/mnt/example",
                    ("backup","destinations","primary","default"):True})
        self.assertEqual(setup.raw,b'# Header\ndefaults:\n  backup:\n    destinations:\n      primary:\n'
                         b'        path: "/mnt/example"\n        default: true\n')
        self.assertRaises(ValueError,setup.edit,{("backup","compression","threads"):0})
        self.host.write_bytes(b"# different\n")
        with patch.object(localfiles,"system",side_effect=AssertionError("stale write")):
            self.assertRaises(fs.Refusal,setup.save)

    def test_stack_minimal(self):
        name = self.base/"example"
        name.mkdir()
        recipe = name/"compose.yaml"
        recipe.write_text("name: example\nx-docker-kit:\n  backup: {tags: [test]}\nservices:\n  web: {image: nginx}\n")
        original = recipe.read_bytes()
        folder = name/".docker-kit"
        folder.mkdir()
        local = folder/"config.yaml"
        local.write_text("backup: {max_size: 10G} # unchanged\n")
        other = self.base/"disk"
        other.mkdir()
        (name/"data").symlink_to(other)
        (name/"ordinary").mkdir()
        (name/"ordinary/nested").symlink_to(other)
        stack = run.Stack(name)
        with patch.object(stack,"models",return_value=({"services":{"web":{}}},None)):
            setup = wizard.Wizard(stack)
            self.assertEqual(setup.prefs["tags"],["test"])
            self.assertTrue(setup.prefs["enabled"])
            self.assertNotIn("ordinary", setup.raw.decode())
            setup.save()
        self.assertEqual(recipe.read_bytes(),original)
        self.assertIn(b"# unchanged",local.read_bytes())
        self.assertNotIn(b"test",local.read_bytes())
        expected = {"backup":"symlink"}
        self.assertEqual(run.Stack(name).state.values["directories"]["./data"], expected)

    def test_cron(self):
        data = wizard.cron_text(["2:21",None,"09:00"]).decode()
        review = wizard.schedule_review(data.encode(),data)
        self.assertIn("Daily at 02:21 · Backup --all",review)
        self.assertIn("Sunday at 09:00 · Verification --older-than 30d",review)
        self.assertNotIn("Daily at 06:00",review)
        self.assertTrue(review.endswith(data))
        self.assertIn("21 2 * * * root docker-backup --all\n",data)
        self.assertIn("# 0 6 * * * root docker-backup prune --gc\n",data)
        self.assertIn("0 9 * * 0 root docker-backup verify --older-than 30d\n",data)
        self.assertTrue(data.endswith("\n"))
        self.assertRaises(ValueError,wizard.cron_text,["24:00",None,None])
        self.assertRaises(ValueError,wizard.cron_text,["2:00\njob",None,None])
        self.assertFalse(any(line[:1].isdigit() for line in wizard.cron_text([None]*3).decode().splitlines()))
        self.assertRaises(ValueError,localfiles.system,self.host,b"test",None,None)

    def test_failed_selection_is_transactional(self):
        base = self.base/"demo"
        base.mkdir()
        (base/"compose.yaml").write_text("name: demo\nservices:\n  app: {image: busybox}\n")
        (base/"real").mkdir()
        link = base/"link"
        link.symlink_to("real")
        other = self.base/"outside"
        other.mkdir()
        (base/"one").symlink_to(other)
        (base/"two").symlink_to(other)
        stack = run.Stack(base)
        model = {"services":{"app":{"volumes":[{"type":"bind","source":str(link)}]}}}
        with patch.object(stack, "models",return_value=(model, model)), patch.object(wizard,"ui",create=True) as ui:
            wizard_ = wizard.Wizard(stack)
            before = wizard_.raw
            self.assertEqual(len(wizard_.state.values["directories"]),1)
            ui.menu.side_effect = [link,"contents"]
            with patch.object(wizard,"yes",return_value=True):
                self.assertRaises(ValueError,wizard_.resources)
            self.assertEqual(wizard_.raw, before)
            wizard_.save()
        self.assertNotIn(b"contents",(base/".docker-kit/config.yaml").read_bytes())
        self.assertEqual(wizard_.layout.records[link]["backup"],"symlink")

    def stack(self):
        base = self.base/"app"
        base.mkdir()
        (base/"compose.yaml").write_text("name: app\nservices:\n  app: {image: app:v1}\n")
        (base/"sessions").symlink_to(self.base/"external")
        (self.base/"external").mkdir()
        (self.base/"external/data").write_bytes(b"A"*2048)
        (base/"ordinary").mkdir()
        stack = run.Stack(base)
        model = {"services":{"app":{"volumes":[{"type":"bind","source":str(base/"ordinary")}]}}}
        with patch.object(stack,"models",return_value=(model,model)), (
                patch.object(wizard,"Inventory",side_effect=AssertionError("traversal on open"))):
            return wizard.Wizard(stack)

    def test_estimate_unsaved(self):
        self.init()
        before = {p:p.stat().st_ctime_ns for p in self.root.rglob("*")}
        view = self.stack()
        view.edit({("backup","staging","path"):str(self.base/"work"),
                   ("backup","staging","min_free_space"):"0",
                   (*wizard.DEST,"main","min_free_space"):"0",
                   ("backup","max_size"):"100",
                   (*wizard.DEST,"main","path"):self.spec["path"],
                   (*wizard.DEST,"main","default"):True})
        deployment = SimpleNamespace(layout=view.layout,full=MODEL,rows=[container()])
        def model(proposed, warn):
            self.assertEqual(proposed.policy["max_size"],"100")
            self.assertEqual(proposed.state.values["directories"]["./sessions"],{"backup":"symlink"})
            return deployment
        with patch.object(run,"Deployment",side_effect=model), patch.object(images,"inspect",return_value={FIRST:FACTS}), (
                patch.object(images,"export",side_effect=AssertionError("export"))), (
                patch.object(repo,"save",side_effect=AssertionError("persist"))), (
                patch.object(run,"action",side_effect=AssertionError("downtime"))), (
                patch.object(wizard,"Inventory",wraps=wizard.Inventory)) as inventory:
            view.calculate()
            text = view.show()
            self.assertNotIn("Bind · ./ordinary",text)
            self.assertIn("Bind · ./ordinary",view.show(True))
            self.assertIn("Proposed changes",text)
            self.assertIn("1 image to add",text)
            self.assertIn("available",text)
            self.assertIn("Staging ·",text)
            self.assertIn("reserve",text)
            self.assertIn("exceeds limit",text)
            self.assertIn(FIRST,view.show(True))
            self.assertNotIn(FIRST,text)
            self.assertEqual(inventory.call_count,1)
        self.assertFalse(view.path.exists())
        self.assertFalse((self.base/"work").exists())
        self.assertFalse(repo.STATE.exists())
        view.save()
        fresh = wizard.Inventory(view.layout,collect=False)
        self.assertIn("Included data   "+wizard.status.size(fresh.size),text)
        self.assertIn("Stack archive   "+wizard.status.size(fresh.estimate),text)
        self.assertIn("No matching schedule",self.output.getvalue())
        self.assertEqual({p:p.stat().st_ctime_ns for p in self.root.rglob("*")},before)

    def test_estimate_partial_and_authorization(self):
        view = self.stack()
        view.calculate()
        text = view.estimate_screen(True)
        self.assertIn("Partial estimate",text)
        self.assertIn("Included data",text)
        self.assertNotIn("2 KiB  ./sessions",text)
        path = view.stack.base/"sessions"
        raw = view.raw
        with patch.object(wizard,"ui",create=True) as ui, patch.object(wizard,"yes",side_effect=(True,False)) as yes:
            ui.menu.side_effect = [path,"contents"]
            view.resources()
            self.assertIn("shared storage",yes.call_args[0][0])
        self.assertEqual(raw,view.raw)
        self.assertTrue(view.estimate)
        with patch.object(wizard,"ui",create=True) as ui, patch.object(wizard,"yes",return_value=True):
            ui.menu.side_effect = [path,"contents"]
            view.resources()
        self.assertIn("symlink",view.state.values["directories"]["./sessions"])
        self.assertIsNone(view.estimate)
        view.calculate()
        self.assertIn("2 KiB  ./sessions",view.estimate_screen(True))
        view.edit({("backup","max_size"):"1G"})
        self.assertIsNone(view.estimate)
        self.assertFalse(view.path.exists())

    def test_cron_overlap_and_replacement(self):
        path = wizard.schedule.CRON
        original = b"# operator choice\n"
        path.write_bytes(original)
        with patch.object(wizard.shutil,"which",return_value="cron"), patch.object(wizard,"ui",create=True) as ui, (
                patch.object(wizard,"question",side_effect=["2:00","02:00"]*2)), (
                patch.object(wizard,"preserve")) as preserve, patch.object(localfiles,"system") as write:
            ui.menu.side_effect = ["generate",True,False,True,False, "generate",True,False,True,True,False]
            wizard.schedule_jobs()
            self.assertIn("overlapping",ui.menu.call_args_list[4].args[0])
            self.assertEqual(ui.menu.call_args_list[4].kwargs["default"],1)
            self.assertEqual(ui.menu.call_args.kwargs["default"],1)
            self.assertIn("-# operator choice",ui.menu.call_args.kwargs["review"])
            self.assertIn("Sunday at 02:00",ui.menu.call_args.kwargs["review"])
            preserve.assert_not_called()
            write.assert_not_called()
            ui.menu.side_effect = ["examples",True]
            wizard.schedule_jobs()
            preserve.assert_called_once_with(original)
            write.assert_called_once()
            raw = write.call_args.args[1]
            self.assertIn(b"Host-local",raw)
            self.assertIn(b"No automatic retries",raw)
            self.assertIn(b"docker-backup nextcloud",raw)
            self.assertFalse(wizard.schedule.parse(raw,self.base)[0])
        self.assertEqual(len(wizard.schedule.parse(wizard.cron_text(["02:00","06:00","09:00"]), self.base)[0]),3)

    def test_stack_save_and_disable(self):
        with patch.object(config,"load",return_value={"stack_root":str(self.base)}):
            wizard.schedule.CRON.write_text("0 2 * * * root docker-backup --all\n")
            view = self.stack()
            view.edit({(*wizard.DEST,"main","path"):str(self.root),(*wizard.DEST,"main","default"):True})
            view.save()
            self.assertIn("Stack enrolled",self.output.getvalue())
            self.assertIn("Daily at 02:00",self.output.getvalue())
            self.assertIn(str(wizard.schedule.CRON)+":1",self.output.getvalue())
            self.assertIn("docker-backup app --dry-run",self.output.getvalue())
            stack = run.Stack(view.stack.base)
            with patch.object(stack,"models",return_value=(view.model,view.model)):
                current = wizard.Wizard(stack)
            self.assertFalse(current.changes)
            current.save()
            self.assertIn("Settings unchanged",self.output.getvalue())
            current.edit({KEY:False})
            current.save()
            self.assertIn("Stack unenrolled · recovery points preserved",self.output.getvalue())
            self.assertIn("No matching schedule",self.output.getvalue())
            self.assertFalse(run.Stack(stack.base).policy["enabled"])

    def test_unchanged_storage_and_no_targets(self):
        view = self.stack()
        with patch.object(config,"load",return_value={"stack_root":str(self.base)}):
            view.save()
        self.assertNotIn("--dry-run",self.output.getvalue())
        stack = run.Stack(view.stack.base)
        with patch.object(stack,"models",return_value=(view.model,view.model)), (
                patch.object(wizard,"ui",create=True)) as ui:
            current = wizard.Wizard(stack)
            ui.menu.side_effect = [stack.base/"sessions","symlink"]
            current.resources()
            self.assertEqual(current.changes,{})
            with patch.object(localfiles,"write",side_effect=AssertionError("No rewrite")):
                current.save()

    def test_nested_link(self):
        view = self.stack()
        outside = self.base/"more"
        outside.mkdir()
        (outside/"records").mkdir()
        (self.base/"external/second").symlink_to(outside)
        base = view.stack.base
        deep = base/"sessions/second/records"
        view.model["services"]["app"]["volumes"].append({"type":"bind","source":str(deep)})
        view.scan()
        with patch.object(wizard,"ui",create=True) as ui, patch.object(wizard,"yes",return_value=True):
            ui.menu.side_effect = [base/"sessions","contents",base/"sessions","symlink"]
            view.resources()
            self.assertEqual(set(view.state.values["directories"]),{"./sessions"})
            self.assertIn("Under a symlink",view.show())
            view.resources()
        self.assertNotIn("Under a symlink",view.show())

    def test_cancel_initialization(self):
        with patch.object(config,"load",return_value={"stack_root":"/opt"}):
            view = wizard.Wizard()
        for name in ("first","second"):
            dest = repo.Repository(dict(path=str(self.base/name)))
            view.pending[name] = dest,dest.describe()
        with patch.object(wizard,"yes",side_effect=[True,KeyboardInterrupt()]) as ask:
            self.assertRaises(KeyboardInterrupt,view.save)
            self.assertIn(fs.MARKER,ask.call_args.kwargs["review"])
            self.assertTrue(ask.call_args.args[1])
        self.assertFalse((self.base/"first").exists())
        self.assertFalse((self.base/"second").exists())

    def test_cron_newlines(self):
        with patch.object(wizard.shutil,"which",return_value="cron"), patch.object(wizard,"ui",create=True) as ui:
            raw = wizard.cron_text([None]*3)
            for change,mark in ((raw[:-1],"missing final LF"),(raw.replace(b"\n",b"\r\n"),r"\r")):
                wizard.schedule.CRON.write_bytes(change)
                ui.menu.side_effect = ["examples",False]
                wizard.schedule_jobs()
                self.assertIn(mark,ui.menu.call_args.kwargs["review"])
                self.assertEqual(wizard.schedule.CRON.read_bytes(),change)

    def test_overlapping_initializations(self):
        with patch.object(config,"load",return_value={"stack_root":"/opt"}):
            view = wizard.Wizard()
        for pair in (("one","one"),("one","one/two"),("one/a","one/b")):
            view.pending = {}
            for n,name in enumerate(pair):
                dest = repo.Repository(dict(path=str(self.base/name)))
                view.pending[n] = dest,dest.describe()
            with patch.object(wizard,"yes",return_value=True) as confirm:
                self.assertRaisesRegex(fs.Refusal,"shared parent",view.save)
                confirm.assert_not_called()
            self.assertFalse((self.base/"one").exists())
