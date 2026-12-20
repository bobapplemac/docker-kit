# File:        tests/test_environment.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Deployment metadata, Compose interpolation and disclosure tests.
# SPDX-License-Identifier: 0BSD
import argparse
import base64
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"lib"))
import environment
import localfiles
import settings
import show

CLI = ROOT/"bin/docker-kit"
NATIVE = os.environ.get("KIT_NATIVE_TESTS") == "1"


class Deployment(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.file = self.base/"compose.yaml"
        self.local = self.base/localfiles.LOCAL
        self.env = self.base/".env"
        self.args = argparse.Namespace(stage="source", env_file=None)
        self.recipe("{}")

    def recipe(self, metadata, service=""):
        self.file.write_text("name: recipe\n\nx-docker-kit: " + metadata +
                             "\n\nservices:\n  app:\n    image: busybox:1.37\n" + service)

    def preferences(self):
        return settings.resolve([show.read_document(self.file)], self.args)

    def inputs(self):
        return environment.Environment([show.read_document(self.file)], self.preferences(), self.args)

    def cli(self, *args, code=0):
        ret = subprocess.run([CLI, *args], cwd=self.base, text=True, capture_output=True, timeout=20)
        self.assertEqual(ret.returncode, code, ret.stderr)
        return ret.stdout, ret.stderr

    def test_inline_schema(self):
        self.recipe("""{environment: {CODE: {generate: uuid, secret: false}},
  setup: {accounts: {test: {uid: 3001}}, directories: {./data: {owner: "101:", mode: "0750"}},
          files: {"app:/etc/x": {}}}}""")
        values = self.preferences().values
        self.assertFalse(self.preferences().classified)
        self.assertEqual(values["setup"]["accounts"], {"test": {"uid": 3001}})
        self.recipe("\n" + "\n".join("  " + line for line in yaml.safe_dump(values).splitlines()))
        state = self.preferences()
        self.assertTrue(state.clean, state.problems)
        self.assertEqual(state.values, values)
        self.assertEqual(yaml.safe_load(self.cli("show", "--config", "-v")[0]), values)
        self.local.parent.mkdir()
        self.local.write_text("""setup:
  directories:
    ./data:
      mode: {inherit: builtin}
  accounts: {inherit: builtin}
environment: {CODE: {secret: true}}
""")
        state = self.preferences()
        self.assertEqual(state.classified, {"CODE"})
        self.assertNotIn("accounts", state.values["setup"])
        self.assertEqual(state.values["setup"]["directories"]["./data"], {"owner": "101:"})

    def test_invalid_schema(self):
        bad = [
            "environment: {BAD: {required: 'true'}}", "environment: {BAD: {secret: 1}}",
            "environment: {BAD: {default: true}}", "environment: {0BAD: {}}",
            "environment: {BAD: {generate: 'hex:0'}}", "environment: {BAD: {generate: 'base64:257'}}",
            "environment: {BAD: {generate: 'run:whatever'}}", "environment: {BAD: {generate: uuid, default: a}}",
            "environment: {BAD: {prompt: text}}", "environment: {LD_PRELOAD: {}}",
            "environment: {PWD: {}}", "environment: {LC_ALL: {}}",
            "setup: {directories: {./data: null}}", "setup: {files: {./x: true}}",
            "setup: {directories: {./data: {recursive_owner: true}}}",
            "setup: {files: {./x: {canary: marker}}}", "setup: {directories: {./x: {canary: ../marker}}}",
            "setup: {accounts: {root: {uid: 2300}}}", "setup: {accounts: {test: {}}}",
            "setup: {accounts: {test: {uid: '12'}}}", "setup: {accounts: {test: {uid: 0}}}",
            "setup: {files: {./x: {owner: 101}}}", "setup: {directories: {./a/../x: {}}}",
            "setup: {files: {./x: {mode: 0644}}}", "setup: {files: {./x: {mode: '04777'}}}",
            "setup: {files: {./x: {create: true}}}", "setup: {accounts: {test: {uid: 2002, shell: x}}}",
        ]
        for text in bad:
            with self.subTest(text=text):
                self.recipe("{" + text + "}")
                self.assertFalse(self.preferences().valid)

    def test_generators(self):
        for method in ("hex:24", "base64:27", "base64url:32", "uuid"):
            text = environment.generate(method)
            self.assertNotEqual(text, environment.generate(method))
            if method == "uuid":
                self.assertEqual(uuid.UUID(text).version, 4)
            elif method.startswith("hex"):
                self.assertEqual(len(bytes.fromhex(text)), 24)
            else:
                self.assertEqual(len(base64.urlsafe_b64decode(text + "==")), int(method.split(":")[1]))

    def test_questions(self):
        self.recipe("{environment: {A: {default: meta}, G: {generate: uuid}, D: {required: true}}}",
                    '    command: ["${A:-left}", "${A-right}", "${B?}", "${C:?}", "${D}", "$$HERE"]\n'
                    '    environment: {PASSTHROUGH: null}\n')
        items = self.inputs().variables
        self.assertEqual(set(items), {"A","B","C","D","G","PASSTHROUGH"})
        self.assertEqual(items["A"].defaults, ["left", "right"])
        self.assertEqual(items["A"].suggested({}), ("default", None))
        self.assertFalse(items["B"].nonempty)
        self.assertTrue(items["B"].missing and items["C"].nonempty and items["D"].nonempty)
        self.assertTrue(items["G"].secret and items["G"].required)
        self.assertFalse(items["PASSTHROUGH"].required)

    def test_targeted_edit(self):
        raw = b"# hello\r\nexport USER = item # saved\r\nY='untouched'\r\n"
        edited = environment.edit(raw, {"USER":"new", "EMPTY":""})
        self.assertEqual(edited, raw.replace(b"item", b"new") + b"EMPTY=\r\n")
        self.assertEqual(environment.edit(edited, {"USER": None}).count(b"new"), 0)
        for raw in (b"X=a\nX=b\n", b'Y="intro\nX=literal\nline"\n'):
            with self.assertRaises(ValueError):
                environment.edit(raw, {"X": "new"})
        example = b"# Head\n\nA=template\nB=placeholder\n\n# Footer\n"
        self.assertEqual(environment.edit(None, {"B":"accepted"}, environment.template(example)),
                         b"# Head\n\n# A=template\nB=accepted\n\n# Footer\n")
        self.assertIsNone(environment.template(b"X=one\nX=two"))

    def test_wrong_local_type(self):
        self.local.parent.symlink_to(self.base)
        self.assertFalse(self.preferences().valid)
        self.assertFalse(self.cli("show", code=1)[0])
        with self.assertRaises(ValueError):
            localfiles.write(self.local, b"ignore: true", None)
        self.assertFalse((self.base/"config.yaml").exists())

    def test_classification(self):
        self.recipe("""{environment: {ALPHA: {default: sampleMarker, secret: true},
    TOKEN: {secret: false}, SERIAL: {generate: uuid}}}""", '''
    environment:
      DATABASE_URL: "postgres://user:${ALPHA:-fallbackMarker}@db/app"
      ALPHA: authoredMarker
      TOKEN: unclassified
      PASSWORD: undeclared
      ID: ${SERIAL:-uuidMarker}
''')
        for command in (("show", "-v"), ("show", "--config", "-v"), ("lint", "--source", "-j"),
                        ("lint", "--source", "-v")):
            masked = "".join(self.cli(*command))
            self.assertNotIn("Marker", masked)
            self.assertIn("<redacted>", masked)
            self.assertIn("Marker", "".join(self.cli(*command, "--show-secrets")))
        preview = yaml.safe_load(self.cli("show")[0])["services"]["app"]["environment"]
        self.assertEqual(preview["DATABASE_URL"], "<redacted>")
        self.assertEqual(preview["TOKEN"], "unclassified")
        self.assertEqual(preview["PASSWORD"], "undeclared")

    @unittest.skipUnless(NATIVE, "isolated Compose")
    def test_roundtrip(self):
        self.env.write_text("# local\nRETAIN=existing\nEMPTY=\n")
        samples = ["007", "", " ", "trailing  ", " \\\"\\\\' ☃ # hash", "$VALUE", "${TAG:-x}", "a\nb", "\\", "'\\'"]
        names = [f"PARAM{i}" for i in range(len(samples))]
        self.recipe("{environment: {" + ", ".join(k+": {}" for k in names) + "}}")
        stack = self.inputs()
        stack.save(dict(zip(names, samples)))
        self.assertTrue(self.env.read_text().startswith("# local\nRETAIN=existing\nEMPTY=\n"))
        self.assertEqual(stat.S_IMODE(self.env.stat().st_mode), 0o600)
        self.assertEqual([stack.values[k].replace("$$", "$") for k in names], samples)
        self.env.write_text("MANUAL=edit\n")
        with self.assertRaises(ValueError):
            stack.save({names[0]:"changed"})
        self.assertEqual(self.env.read_text(), "MANUAL=edit\n")

    def test_history_and_withdrawal(self):
        self.recipe("{environment: {KEY: {secret: true, default: privateMarker}}}")
        self.local.parent.mkdir()
        self.local.write_text("environment: {KEY: {inherit: builtin}}\n")
        for command in (("show", "--config", "-v"), ("lint", "--source", "-j"), ("show", "--no-runtime")):
            self.assertNotIn("privateMarker", "".join(self.cli(*command)))
        self.assertIn("privateMarker", self.cli("show", "--config", "-v", "--show-secrets")[1])

    @unittest.skipUnless(NATIVE, "isolated Compose")
    def test_multiline_classification(self):
        self.recipe("{environment: {PIN: {secret: true}}}",
                    '    environment: {URL: "$COPY"}\n')
        self.env.write_text('PIN="begin\nprivateName=value\n# end"\nCOPY=$PIN\n')
        stack = self.inputs()
        self.assertNotIn("privateName", stack.variables)
        self.assertIn("COPY", stack.secrets)
        for command in (("show", "--no-runtime"), ("lint", "--resolved", "--json")):
            self.assertNotIn("privateName", "".join(self.cli(*command)))
        self.assertIn("privateName", self.cli("show", "--no-runtime", "--show-secrets")[0])
        with self.assertRaises(ValueError):
            stack.save({"PIN":"new"})
        self.assertIn("privateName", self.env.read_text())

    @unittest.skipUnless(NATIVE, "isolated Compose")
    def test_transitive(self):
        self.recipe("{environment: {PIN: {secret: true}}, lint: {waivers: {IMG-01: '$COPY'}}}",
                    '    env_file: ./more.env\n    environment:\n      URL: "app://$COPY"\n')
        self.env.write_text("PIN=privateMarker\nCOPY=$PIN\n")
        (self.base/"more.env").write_text("OTHER=$COPY\n")
        for opts in [("show", "--expand"), ("show", "--config", "-v"), ("lint", "--resolved", "-j")]:
            self.assertNotIn("privateMarker", "".join(self.cli(*opts)))
        self.assertIn("privateMarker", self.cli("show", "--expand", "--show-secrets")[0])
        report = json.loads(self.cli("lint", "--resolved", "-j")[0])
        self.assertEqual(report["settings"]["effective"]["lint"]["waivers"]["IMG-01"], "<redacted>")


if __name__ == "__main__":
    unittest.main()
