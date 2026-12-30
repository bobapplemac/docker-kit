# File:        tests/test_terminal.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Drive the real setup controls over a terminal, with no live Engine or sudo.
# SPDX-License-Identifier: 0BSD
from importlib.util import find_spec
import json
import os
import pty
import re
import select
import signal
import subprocess
import sys
import termios
import time
import unittest

import test_setup as fixtures

ESC = b"\033"
ENTER = b"\r"
TAB = b"\t"
BACK = ESC+b"[Z"
PASTE = ESC+b"[200~syntheticPrivate"+ESC+b"[201~"
ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
NATIVE = os.environ.get("KIT_NATIVE_TESTS") == "1"


BACKUP = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import backup
import backup_inventory
import backup_setup
import config
import repository
import terminal

root = Path.cwd().parent
config.HOST = root/"host.yaml"
config.load = lambda: dict(stack_root=str(root))
backup_setup.schedule.CRON = root/"cron"
repository.OWNERS = root/"owners"
repository.STATE = root/"state"
def refuse(*a,**kw):
    raise AssertionError("unexpected live evidence")
backup.native.run = refuse
backup.run.Stack.models = lambda self: ({"services":{}},None)
if sys.argv[1] == "list":
    sys.path.insert(0, str(Path(backup.__file__).resolve().parents[1]/"tests"))
    from test_manifests import ARCHIVE, FACTS, FIRST, point, publish
    import manifests
    here = root/"repo"
    dest = repository.Repository(dict(path=str(here)))
    dest.initialize(dest.describe())
    publish(dest,root,manifests.image_record(FIRST,ARCHIVE,FACTS))
    publish(dest,root,point())
    publish(dest,root,point("2026-02-01T06:00:01Z"))
    # The driver runs unprivileged. Only a real administrator can supply host defaults.
    local = Path.cwd()/".docker-kit"
    local.mkdir(mode=0o700)
    (local/"config.yaml").write_text("backup: {destinations: {primary: {path: "+str(here)+", default: true}}}")
    sys.exit(backup_inventory.main(root,backup.arguments(sys.argv[1:])))
sys.exit(backup_setup.main(root,backup.arguments(sys.argv[1:])))
"""


@unittest.skipUnless(find_spec("prompt_toolkit"), "Debian python3-prompt-toolkit")
class Interview(unittest.TestCase):
    setUp = fixtures.Project.setUp
    recipe = fixtures.Project.recipe

    def drive(self, steps, *options, status=0, term="xterm", width=84, driver=fixtures.DRIVER):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        termios.tcsetwinsize(slave, (30, width))
        before = termios.tcgetattr(slave)
        output = bytearray()
        cursor = 0

        def receive(seconds):
            if select.select([master], [], [], seconds)[0]:
                output.extend(os.read(master, 16384))
                self.assertLess(len(output), 150000)
                return True
            return False

        with subprocess.Popen([sys.executable, "-I", "-B", "-c", driver, fixtures.ROOT/"lib", *options],
                              cwd=self.base, stdin=slave, stdout=slave, stderr=slave,
                              env=dict(PATH="/usr/bin:/bin", TERM=term, LANG="C.UTF-8")) as proc:
            try:
                for marker, answer in steps:
                    deadline = time.monotonic()+7
                    while marker.encode() not in ANSI.sub(b"", output[cursor:]):
                        if time.monotonic() > deadline or not receive(0.1) and proc.poll() is not None:
                            self.fail(f"Missing control {marker!r} · {ANSI.sub(b'', output[cursor:])[-300:]!r}")
                    while receive(.04):
                        if time.monotonic() > deadline:
                            self.fail("Terminal failed to settle")
                    cursor = len(output)
                    if isinstance(answer, int):
                        termios.tcsetwinsize(slave, (22, answer))
                        proc.send_signal(signal.SIGWINCH)
                    else:
                        os.write(master, answer)
                deadline = time.monotonic()+10
                while proc.poll() is None and time.monotonic() < deadline:
                    receive(.1)
                while receive(.02):
                    pass
                self.assertEqual(proc.poll(), status, ANSI.sub(b"", output)[-350:])
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertEqual(termios.tcgetattr(slave), before)
        self.assertNotIn(b"syntheticPrivate", output)
        return ANSI.sub(b"", output).decode()

    def test_backup_controls(self):
        self.drive([("Destination name",ENTER),("Storage type",b"2"),("SSH destination",b"remote"+ENTER),
                    ("4 of 4",ESC),("Review backup settings",ESC)],"setup","--host",driver=BACKUP)
        self.assertFalse((self.base.parent/"host.yaml").exists())
        text = self.drive([("Review backup settings",b"v"),("Compact",ESC+b"[6~"),
                           ("Retention",ENTER)],"setup",".",driver=BACKUP,width=56)
        self.assertIn("Stack enrolled", text)
        self.assertIn("No matching schedule",text)
        self.assertEqual(self.config.read_text(),"backup:\n  enabled: true\n")
        text = self.drive([("Review backup settings",ENTER)],"setup",".",driver=BACKUP)
        self.assertIn("Settings unchanged",text)

    def test_read_only_browser(self):
        text = self.drive([("Stacks",ENTER),("Recovery points",ENTER),("Print restore",b"v"),
                           ("Compact",b"p")],"list",driver=BACKUP)
        self.assertIn("docker-restore ", text)
        self.assertIn("/stacks/app/app-20260201-060001Z.json",text)
        for second in ("00","01"):
            self.assertRegex(text,rf"\d\d:\d\d:{second}[-+]\d\d:\d\d")
        self.assertNotIn("Proceed with restoration",text)
        self.assertFalse(self.state.exists())

    def test_interrupt(self):
        self.recipe("{environment: {ACCOUNT: {required: true}, TOKEN: {generate: uuid}}}")
        out = self.drive([("ACCOUNT", ENTER), ("Supply a value", TAB), ("TOKEN", ESC),
                          ("Generate credential", ESC), ("TOKEN", PASTE), ("****", b"\003")], status=130)
        self.assertFalse(self.env.exists())
        self.assertNotIn("Private", self.state.read_text())
        self.assertIn("interrupted", out)
        self.assertEqual(json.loads(self.state.read_text())["setup"]["environment"], {"ACCOUNT":"deferred"})

    def test_narrow_menu(self):
        self.recipe("{environment: {TEST: {}}}")
        text = self.drive([("TEST", 40), ("Value", ESC), ("Leave unset", ESC+b"[A"+ENTER)], width=76)
        self.assertIn("Accepted answers saved", text)
        self.assertFalse(self.env.exists())

    @unittest.skipUnless(NATIVE, "isolated Compose")
    def test_prepare_and_reset(self):
        self.recipe("""{environment: {DOMAIN: {required: true}, CODE: {generate: "hex:14"}, OPTIONAL: {},
  EMPTY: {}, GENERATED: {generate: uuid}}, directories: {./data: {}}}""")
        result = self.drive([("DOMAIN", b"testx\x7f"+ENTER), ("CODE", BACK),
                             ("DOMAIN", ENTER), ("CODE", PASTE+ENTER), ("OPTIONAL", ENTER),
                             ("EMPTY", ESC), ("Set explicitly empty", b"2"), ("GENERATED", ENTER),
                             ("Preparation plan", ENTER)])
        self.assertIn("Setup complete", result)
        saved = self.env.read_text()
        self.assertIn("DOMAIN=test\n", saved)
        self.assertIn("CODE=syntheticPrivate\n", saved)
        self.assertNotIn("OPTIONAL=", saved)
        self.assertIn("EMPTY=\n", saved)
        self.assertRegex(saved, r"GENERATED=[0-9a-f-]{36}")
        self.assertTrue(self.data.is_dir())
        self.drive([("Maintenance", ENTER)])
        self.drive([("Reconfigure", b"1,3-4"+ENTER), ("DOMAIN", ENTER),
                    ("OPTIONAL", ENTER), ("EMPTY", ENTER)], "--reconfigure")
        self.drive([("Reset wizard", ENTER)], "--reset")
        self.assertIn("completed_at", self.state.read_text())
        self.drive([("Reset wizard", TAB+ENTER)], "--reset")
        self.assertNotIn("completed_at", self.state.read_text())
        self.assertEqual(saved, self.env.read_text())

    @unittest.skipUnless(NATIVE, "isolated Compose")
    def test_resume_defer(self):
        self.recipe("{environment: {FIRST: {}, SECOND: {secret: true}, THIRD: {required: true}}}")
        self.env.write_text("FIRST=existing\nSECOND=syntheticPrivate\n")
        self.drive([("FIRST", ENTER), ("SECOND", b"\003")], status=130)
        self.drive([("SECOND", ENTER), ("THIRD", TAB)], status=5, term="vt100")
        self.assertEqual(json.loads(self.state.read_text())["setup"]["environment"], {"THIRD":"deferred"})
        self.drive([("THIRD", b"custom"+ENTER)], width=39)
        self.assertEqual(self.env.read_text().splitlines()[-1], "THIRD=custom")
        self.assertIn("completed_at", self.state.read_text())


if __name__ == "__main__":
    unittest.main()
