# File:        tests/test_settings.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Synthetic configuration, discovery and interactive acceptance.
# SPDX-License-Identifier: 0BSD
import argparse
import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"lib"))
import config
import settings
import show
import waivers

KIT = ROOT/"bin/docker-kit"
BASE = "name: demo\n\nservices:\n  db:\n    image: busybox\n"
ENV = dict(PATH="/usr/bin:/bin", TERM="dumb", LC_ALL="C.UTF-8")


class Preferences(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root/"compose.yaml"
        self.local = self.root/settings.LOCAL
        self.local.parent.mkdir(mode=0o700)
        self.file.write_text(BASE)

    def recipe(self, text):
        self.file.write_text("name: demo\n\nx-docker-kit: " + text + "\n\n" + BASE.split("\n\n")[1])

    def cli(self, *args, code=0, env=ENV):
        result = subprocess.run([KIT, *args], cwd=self.root, env=env, capture_output=True,
                                stdin=subprocess.DEVNULL, text=True, timeout=20)
        self.assertEqual(result.returncode, code, result.stdout[:500]+result.stderr)
        return result.stdout, result.stderr

    def report(self, *opts, code=0):
        return json.loads(self.cli("lint", "--source", "-j", *opts, code=code)[0])

    def test_sparse(self):
        for text in (None, "", "# comment\n", "lint: {}", "lint: {waivers: {}}", "ignore: false"):
            if text is not None:
                self.local.write_text(text)
            out, err = self.cli("show", "--config")
            self.assertEqual(yaml.safe_load(out), yaml.safe_load(text or "") or {})
            if not yaml.safe_load(text or ""):
                self.assertIn("Built-in", err)
            self.assertEqual(self.local.read_text() if self.local.exists() else None, text)
            self.assertEqual(yaml.safe_load(self.cli("show", "--config", "-v")[0]), settings.BUILTIN)
        self.cli("show", "--config", "--json", code=2)

    def test_synthetic(self):
        state = settings.Settings({"foo": {"a": 1, "b": [1]}})
        state.merge("host", {"foo": {"a": 2, "b": [2, 3]}})
        state.merge("recipe", {"foo": {"a": 3, "b": [], "c": True}})
        self.assertEqual(state.values["foo"]["b"], [])
        state.merge("local", {"foo": {"a": {"inherit": "host"}, "c": {"inherit": "builtin"}}})
        self.assertEqual(state.values, {"foo": {"a": 2, "b": []}})
        state.merge("cli", {"foo": {"b": [4]}})
        self.assertEqual(state.values["foo"]["b"], [4])

    def test_host(self):
        host = self.root/"host"
        host.write_text("defaults: {ignore: true, lint: {waivers: {IMG-01: '$HOME'}}}")
        self.recipe("{ignore: false, lint: {waivers: {IMG-01: false}}}")
        self.local.write_text("ignore: {inherit: host}\nlint: {waivers: {IMG-01: {inherit: host}}}")
        with patch.object(config, "HOST", host), patch.object(config, "read"):
            state = settings.resolve([show.read_document(self.file)], argparse.Namespace(stage="source"))
        self.assertTrue(state.ignored)
        self.assertEqual(state.waivers, {"IMG-01": "$HOME"})
        self.assertEqual(state.winner(("ignore",))["selected"]["line"], 1)
        self.assertEqual(len(state.history), 6)

    def test_invalid(self):
        for text in ["ignore:", "ignore: on", "ignore: 'false'", "ignore: '${IGNORE:-false}'",
                     "ignore: {inherit: local}", "lint: {inherit: recipe, waivers: {}}",
                     "lint: []", "backup: {unrecognized: true}", "igonre: true", "ignore: true\nignore: false",
                     "lint: {waivers: {IMG-01: null}}", "lint: {waivers: {IMG-01: 123}}",
                     "lint: {waivers: {IMG-01: ' '}}", '? [a,b]\n: true', 'ignore: [',
                     r'lint: {waivers: {IMG-01: "\uD800"}}']:
            with self.subTest(text=text):
                self.local.write_text(text)
                self.assertFalse(self.report(code=1)["settings"]["valid"])
        self.local.unlink()
        self.recipe("{ignore: {inherit: recipe}}")
        self.report(code=1)

    def test_precedence(self):
        entries = {"FMT-05": True, "FMT-05/property-order": False, "FMT-05@caddy": True,
                   "FMT-05/property-order@postgres": True}
        for order in (entries, dict(reversed(entries.items()))):
            for service in ("caddy", "postgres", "redis", "nextcloud", None):
                for check in ("property-order", "group-gap"):
                    selector = next(k for k in waivers.candidates("FMT-05", check, service) if k in order)
                    self.assertEqual(order[selector], service in ("caddy", "postgres") or check == "group-gap")
        self.recipe("{lint: {waivers: {IMG-01@db: true}}}")
        for value, code in [("IMG-01: false", 0), ("IMG-01@db: false", 4), ("inherit: builtin", 4),
                            ("IMG-01@db: {inherit: builtin}", 4), ("IMG-01@db: {inherit: recipe}", 0)]:
            self.local.write_text("lint: {waivers: {" + value + "}}")
            data = self.report("-s", code=code)
            self.assertEqual(data["summary"]["waived"], int(code == 0))
            if "inherit: builtin}" in value:
                self.assertIn("withdrawn", self.cli("show", "--config")[0])

    def test_catalog_and_keys(self):
        for key in ("_db", ".db", "a"*81, "on"):
            self.file.write_text(BASE.replace("db:", key + ":"))
            self.local.write_text(f"lint: {{waivers: {{IMG-01@{key}: 'false', NET-04@unused: true, CORE-01: yes}}}}")
            self.assertEqual(self.report("-s")["summary"]["waived"], 1)
        for bad in ("IMG-01@*", "NO-99", "IMG-01/nope", "IMG-01@@db", "IMG-01@${DB}"):
            self.local.write_text("lint: {waivers: {'" + bad + "': true, IMG-01: true}}")
            report = self.report("-s", code=4)
            self.assertEqual(report["summary"]["waived"], 1)
            self.assertEqual(report["settings"]["diagnostics"][0]["line"], 1)

    def test_presentation(self):
        self.recipe('{lint: {waivers: {IMG-01: "Synthetic private explanation"}}}')
        data = self.report("-s")
        self.assertEqual(data, self.report("-s"))
        self.assertEqual(data["findings"][0]["disposition"], "waived")
        self.assertIn("Synthetic", json.dumps(data))
        self.assertIn("Synthetic", self.cli("lint", "--source", "-v")[0])
        self.assertIn("Recipe", self.cli("lint", "--source", "--waivers")[0])
        for args in (["show", "--config", "-v"], ["show", "--no-runtime"], ["lint", "--source", "-v"]):
            output = "".join(self.cli(*args))
            self.assertIn("Synthetic", output)
            self.assertNotIn("\033", output)
        self.assertIn("\033", self.cli("show", "--config", "--color=always")[0])
        self.assertTrue(self.report("-s", "--no-waivers", code=4)["waiversDisabled"])
        self.assertFalse(self.local.exists())

    def test_discovery(self):
        self.recipe("{ignore: true}")
        self.assertTrue(settings.discovery(self.file))
        self.assertEqual(self.report()["summary"]["warnings"], 1)
        self.local.write_text("ignore: false")
        self.assertFalse(settings.discovery(self.file))
        self.local.write_text("ignore: true\nlint: {waivers: {BAD: true}}")
        self.assertFalse(settings.discovery(self.file))
        self.local.write_text("ignore: true")
        self.local.chmod(0o666)
        self.assertFalse(settings.discovery(self.file))
        self.report(code=2)
        self.local.unlink()
        self.local.symlink_to(self.file)
        self.report(code=2)
        self.assertFalse(settings.discovery(self.file))
        self.local.unlink()
        self.file.write_text("x-docker-kit: {ignore: true}\nx-def: &def {x-docker-kit: {ignore: true}}\nservices: {db: *def}")
        self.assertFalse(settings.discovery(self.file))

    def test_inline_merge(self):
        self.file.write_text("x-docker-kit: {ignore: true}\nservices: {web: {<<: "
                             "{image: busybox, x-docker-kit: {ignore: false}}}}\n")
        self.assertFalse(settings.discovery(self.file))

    def test_report_limit(self):
        self.recipe("{lint: {waivers: {IMG-01: true}}}")
        extra = "".join(f"  web{i}: {{image: busybox}}\n" for i in range(130))
        self.file.write_text(self.file.read_text() + extra)
        (self.root/"extra.yaml").write_bytes(self.file.read_bytes())
        data = self.report("--override", "extra.yaml", code=2)
        self.assertEqual(data["summary"]["waived"],
                         sum(r["disposition"] == "waived" for r in data["findings"]))
        self.cli("lint", "--source", "--override", "extra.yaml", "-v", code=2)

    def test_missing_input(self):
        self.local.write_text("lint: {waivers: {IMG-01: '${WHY}'}}")
        self.assertEqual(self.report(code=3)["summary"]["waived"], 0)
        self.cli("show", "--config", code=3)
        self.local.write_text("lint: {waivers: {IMG-01: '${WHY:-fallback}'}}")
        self.assertIn("fallback", self.cli("show", "--config")[0])
        self.cli("lint", "-j", code=3)

    @unittest.skipUnless(os.environ.get("KIT_NATIVE_TESTS") == "1", "Compose required")
    def test_native(self):
        self.recipe("{environment: {WHY: {secret: true}}, lint: {waivers: {IMG-01: '${WHY}'}}}")
        (self.root/"compose.override.yaml").write_text("x-docker-kit: {lint: {waivers: {NET-04: true}}}\n")
        (self.root/"custom.env").write_text("WHY=private\nUNUSED=$(touch bad)\n")
        out, err = self.cli("show", "--config", "--env-file", "custom.env", "--show-secrets", "-v", env=dict(ENV, WHY="other"))
        self.assertEqual(yaml.safe_load(out)["lint"]["waivers"], {"IMG-01": "private", "NET-04": True})
        self.assertIn("ignored: WHY", err)
        self.assertNotIn("other", err)
        self.assertFalse((self.root/"bad").exists())
        out, _ = self.cli("lint", "--resolved", "--env-file", "custom.env", "-j")
        self.assertNotIn("private", out)
        self.assertEqual(json.loads(out)["summary"]["waived"], 1)
        (self.root/"custom.env").write_text("WHY=\n")
        self.cli("show", "--config", "--env-file", "custom.env", code=1)

    @unittest.skipUnless(os.environ.get("KIT_NATIVE_TESTS") == "1", "Compose required")
    def test_optional_health_interaction(self):
        self.file.write_text(BASE.replace("busybox", "busybox:1.37") + "\n    healthcheck: {disable: true}\n")
        self.interact("--waive", [("Selection", "1\n"), ("Process supervision", "\n"),
                                  ("Save changes", "y\n")], stage="--resolved")
        self.assertIn("HEALTH-01/healthcheck@db", self.local.read_text())
        self.assertIn("1 waived", self.cli("lint", "--resolved", "-s")[0])
        self.interact("--unwaive", [("Selection", "1\n"), ("Save changes", "y\n")], stage="--resolved")
        self.assertIn("Health check explicitly disabled.", self.cli("lint", "--resolved", "-s", code=4)[0])

    def interact(self, flag, steps, code=0, stage="--source"):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        proc = subprocess.Popen([KIT, "lint", stage, flag], cwd=self.root, env=ENV,
                                stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)
        transcript = b""
        try:
            for prompt, reply in steps:
                while prompt.encode() not in transcript:
                    self.assertTrue(select.select([master], [], [], 5)[0], transcript)
                    transcript += os.read(master, 16384)
                transcript = transcript.split(prompt.encode(), 1)[1]
                if callable(reply):
                    reply(proc)
                else:
                    os.write(master, reply.encode())
            self.assertEqual(proc.wait(timeout=5), code, transcript)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_terminal(self):
        self.file.write_text(BASE+'\n    environment: [TZ=UTC]\n\n    ports: ["80", "81"]\n')
        original = self.file.read_bytes()
        self.interact("--waive", [("Selection", "9\n"), ("Selection", "1,2-3\n"), ("Accept", "\n"),
                                 ("Accept", "e\n"), ("Explanation:", " More 🚀\n"), ("Accept", "n\n"),
                                 ("Save changes", "y\n")])
        self.assertEqual(self.report("-s")["summary"]["waived"], 4)
        self.assertIn("More 🚀", self.local.read_text())
        self.interact("--unwaive", [("Selection", "1-3\n"), ("Save changes", "y\n")])
        self.assertEqual(self.report()["summary"]["waived"], 0)
        self.interact("--waive", [("Selection", "1\n"), ("Accept", "\n"), ("Save changes", "y\n")])
        self.assertEqual(self.file.read_bytes(), original)

    def test_withdraw(self):
        self.recipe("{lint: {waivers: {IMG-01/explicit-tag: true}}}")
        self.local.write_text("# hi\nignore: false\nlint:\n  waivers:\n    IMG-01@db: true # keep\n")
        self.interact("--unwaive", [("Selection", "2\n"), ("Save changes", "y\n")])
        self.assertIn("IMG-01@db: false # keep", self.local.read_text())
        self.report("-s", code=4)
        self.local.unlink()
        self.interact("--unwaive", [("Selection", "1\n"), ("Save changes", "y\n")])
        self.assertIn("IMG-01/explicit-tag: false", self.local.read_text())

    def test_joint_withdrawal(self):
        self.recipe("{lint: {waivers: {FMT-05/property-gap: true, FMT-05/property-order: true}}}")
        self.local.write_text("lint:\n  waivers:\n    FMT-05@db: true\n    FMT-05/property-order@db: true\n")
        self.interact("--unwaive", [("Selection", "3,4\n"), ("Save changes", "y\n")])
        self.assertEqual(yaml.safe_load(self.local.read_text())["lint"]["waivers"], {"FMT-05@db": False})
        self.assertEqual(list(waivers.remaining("IMG-01/explicit-tag", {
            "IMG-01@db": True, "IMG-01/explicit-tag@db": False})), [])

    def test_cancel(self):
        steps = [("Selection", "1\n"), ("Accept", "n\n")]
        for cancel in ["\n", "\x04", lambda p: p.send_signal(signal.SIGINT)]:
            self.interact("--waive", [("Selection", cancel)], 0 if cancel == "\n" else 1)
        self.interact("--waive", steps + [("Save changes", "\n")])
        self.cli("lint", "--waive", code=2)
        self.cli("lint", "--waive", "--host", code=2)
        self.cli("lint", "--unwaive", "-j", code=2)
        self.assertFalse(self.local.exists())
        self.local.write_text("# another editor\n")
        def change(proc):
            self.local.write_text("# changed\n")
        self.interact("--waive", steps + [("Save changes", change), ("[y/N]", "y\n")], 2)
        self.assertEqual(self.local.read_text(), "# changed\n")
        self.local.write_text("lint: {waivers: {NET-04: false}}")
        self.interact("--waive", steps, 2)
        self.assertEqual(self.local.read_text(), "lint: {waivers: {NET-04: false}}")


if __name__ == "__main__":
    unittest.main()
