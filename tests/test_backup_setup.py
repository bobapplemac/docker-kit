# File:        tests/test_backup_setup.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Check sparse wizard settings, policy preservation and cron choices.
# SPDX-License-Identifier: 0BSD
from contextlib import redirect_stdout
import io
from pathlib import Path
from unittest.mock import patch

from test_repository import Temp

import backup_setup as wizard
import backup_run as run
import config
import localfiles
import receiver as fs
import settings

KEY = ("backup","enabled")


class Setup(Temp):
    def setUp(self):
        super().setUp()
        self.host = self.base/"host.yaml"
        self.enterContext(patch.object(config,"HOST",self.host))
        self.enterContext(redirect_stdout(io.StringIO()))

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
        expected = {"symlink":str(other),"backup":"symlink"}
        parent = next(path for path in other.parents if path.is_mount())
        if parent != Path("/"):
            expected["require_mount"] = str(parent)
        self.assertEqual(run.Stack(name).state.values["directories"]["./data"], expected)

    def test_cron(self):
        data = wizard.cron_text(["2:21",None,"09:00"]).decode()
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
