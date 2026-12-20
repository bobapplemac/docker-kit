# File:        tests/test_show.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Read-only Compose preview and isolated native equivalence.
# SPDX-License-Identifier: 0BSD
"""Exercise the CLI with synthetic, private deployment inputs."""
import os
from pathlib import Path
import pty
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"lib"))
import native

FIXTURES = ROOT/"tests/fixtures/show"
CMD = [ROOT/"bin/docker-kit", "show"]
BASE = "name: demo\n\nservices:\n  web:\n    image: busybox:1.37\n"
ENV = {"PATH": "/usr/bin:/bin", "TERM": "xterm"}
NATIVE = os.getenv("KIT_NATIVE_TESTS") == "1"


class Preview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.write(BASE)

    def write(self, text, name="compose.yaml"):
        path = self.root/name
        path.write_bytes(text.encode())
        path.chmod(0o600)

    def stack(self, path):
        shutil.copytree(path, self.root, dirs_exist_ok=True)
        self.root.chmod(0o700)
        for item in self.root.rglob("*"):
            item.chmod(0o700 if item.is_dir() else 0o600)

    def cli(self, *args, status=0, env=ENV, tty=False, file=None):
        if tty:
            master, file = pty.openpty()
            self.addCleanup(os.close, master)
        result = subprocess.run([*CMD, *args], cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                stdout=file or subprocess.PIPE, stderr=subprocess.PIPE, timeout=18)
        out = result.stdout or b""
        if tty:
            os.close(file)
            out = os.read(master, 8192).replace(b"\r\n", b"\n")
        err = result.stderr.decode()
        self.assertEqual(result.returncode, status, err)
        return out.decode(), err

    def equivalent(self, *args, files=("compose.yaml",), env=".env"):
        rendered, _ = self.cli("--plain", "--no-runtime", "--show-secrets", *args)
        if NATIVE:
            # Equivalent project directory, profiles, environment and ordered sources.
            def model(names):
                cmd = ["compose", "--project-directory", str(self.root), "--env-file",
                       str(self.root/env) if (self.root/env).is_file() else "/dev/null"]
                for name in names:
                    cmd += ["-f", str(self.root/name)]
                return native.render(self.root, cmd, ["*"])[0]
            before = model(files)
            self.write(rendered, "result.yaml")
            self.assertEqual(model(["result.yaml"]), before)
        return rendered

    def test_fidelity(self):
        source = "# $MISSING header\r\n" + BASE.replace("\n", "\r\n") + '    labels: {role: "web"}  # $TAG'
        self.write(source)
        for arg in ((), (".",), ("compose.yaml",), (str(self.root),), (str(self.root/"compose.yaml"),)):
            out, err = self.cli(*arg)
            self.assertEqual(out, source)
            self.assertIn("Only declared", err)
        self.assertEqual(os.listdir(self.root), ["compose.yaml"])
        self.equivalent()

    def test_invalid_and_selection(self):
        for src in ("name: [\n", BASE+"    image: other:1\n", 'services: {a: "\\U00110000"}'):
            self.write(src)
            out, err = self.cli(status=1)
            self.assertFalse(out)
            self.assertRegex(err, r"compose.yaml:\d+:\d+")
        self.write(BASE)
        self.write(BASE, "compose.yml")
        self.assertIn("Multiple", self.cli(status=2)[1])
        self.assertEqual(self.cli("compose.yaml")[0], BASE)
        for name in ("compose.yaml", "compose.yml"):
            (self.root/name).unlink()
        self.assertIn("Usage", self.cli(status=2)[1])
        for opt in ("--host", "--running", "--model", "--json", "--absolute", "--pager"):
            self.assertFalse(self.cli(opt, status=2)[0])

    def test_defaults(self):
        self.write(BASE + '''    environment:
      ONE: "${FIRST:-${SECOND:-text}}"
      BOOL: ${VAR:-true}
      NUM: ${VAR:-00123}
      LITERAL: "$$FIRST"
      HOME_REF: "$$HOME"
      BOUNDARY: "${VAR:-$}SUFFIX"
''')
        out = self.equivalent()
        self.assertIn('ONE: "text"', out)
        self.assertIn('BOOL: "true"', out)
        self.assertIn('NUM: "00123"', out)
        self.assertIn('LITERAL: "$$FIRST"', out)

    def test_partial(self):
        self.write(BASE + '''    environment:
      URL: "postgresql://${USER:-reader}:${DB_PASSWORD}@${HOST:-db}:5432/$NAME"
      OTHER: "${MESSAGE:?private-diagnostic}"
''')
        out, err = self.cli(status=3)
        self.assertIn("reader:${DB_PASSWORD}@db:5432/$NAME", out)
        self.assertIn("DB_PASSWORD", err)
        self.assertNotIn("private-diagnostic", err)
        colored, _ = self.cli("--color=always", status=3)
        self.assertIn("\033[1;31m${DB_PASSWORD}\033[0m", colored)
        self.assertIn("\033[33mreader\033[0m", colored)
        self.assertEqual(re.sub(r"\033\[[\d;]+m", "", colored), out)

    def test_color_and_disclosure(self):
        self.write(BASE + '    environment: {TOKEN: "sample-canary", SITE: "visible"}\n')
        plain, err = self.cli()
        self.assertIn("sample-canary", plain)
        self.assertNotIn("\033", plain)
        self.assertIn("Only declared", err)
        self.assertEqual(self.cli("--verbose")[0], plain)
        self.assertEqual(self.cli("--plain", tty=True)[0], plain)
        self.assertEqual(self.cli(tty=True, env=dict(ENV, NO_COLOR=""))[0], plain)
        self.assertEqual(self.cli(tty=True, env=dict(ENV, TERM="dumb"))[0], plain)
        color = self.cli(tty=True)[0]
        self.assertIn("\033[1;36mweb", color)
        self.assertIn("\033[36mimage", color)
        self.assertEqual(color, self.cli("--color=always")[0])
        with tempfile.TemporaryFile() as f:
            self.cli(file=f)
            f.seek(0)
            self.assertEqual(f.read().decode(), plain)
        self.write("x-docker-kit: {environment: {TOKEN: {secret: true}}}\n" + plain)
        for tty in (True, False):
            out, err = self.cli(tty=tty)
            self.assertNotIn("sample-canary", out+err)
            self.assertIn("visible", out)
            self.assertIn("declared", err)
            self.assertIn("sample-canary", self.cli("--show-secrets", tty=tty)[0])

    def test_sanitization(self):
        self.write("x-docker-kit: {environment: {URL: {secret: true}, TOKEN: {generate: uuid}, PASSWORD: {secret: true}}}\n" + BASE + r'''    environment:
      Z: "\u202E${SAFE:-text}\u009b"
      URL: https://host/?auth=canary
      URL_PATH: "https://user:pass@host/${TOKEN:-canary}"
      DATABASE_URL: "postgres://${PASSWORD:-canary}:hidden@db:5432/app"
    command: ["--token", "${TOKEN:-canary}"] # ${TOKEN:-canary}
''')
        out, err = self.cli("-v")
        self.assertNotIn("canary", out+err)
        self.assertNotRegex(out+err, r"[\u202e\u009b]")

    def test_unsynthesized(self):
        self.write("services:\n  web:\n    volumes: [./data:/app]\n", "compose.override.yaml")
        out, err = self.cli(status=3)
        self.assertIn("compose.override.yaml", out)
        self.assertIn("./data:/app", out)
        self.assertIn("---", out)
        self.assertIn("separate", err)
        self.write("include: [https://example.invalid/project]\n"+BASE)
        self.assertIn("include:", self.cli(status=3)[0])

    def test_env_file(self):
        src = BASE+"    env_file: ./missing.env\n"
        self.write(src)
        self.assertEqual(self.cli()[0], src)
        self.assertEqual(self.cli("--expand", status=3)[0], src)
        self.write(BASE+"    env_file:\n      - path: ./missing.env\n        required: false\n")
        self.assertNotIn("env_file:", self.equivalent("--expand"))
        self.write(BASE+"    env_file: /etc/passwd\n")
        self.assertIn("env_file:", self.cli("--expand", status=3)[0])

    @unittest.skipUnless(NATIVE, "isolated native CLI")
    def test_canonical(self):
        for path in sorted((ROOT/"standards/examples").iterdir()):
            with self.subTest(path=path.name):
                self.stack(path)
                self.write("POSTGRES_PASSWORD=test-only\nMINIFLUX_PASSWORD=sample\nDOCKER_HOSTNAME=demo\n", ".env")
                self.equivalent()

    @unittest.skipUnless(NATIVE, "isolated native CLI")
    def test_representative(self):
        for name in ("litellm", "nextcloud", "m3u", "netbird", "caddy"):
            with self.subTest(name=name):
                self.stack(FIXTURES/name)
                self.write((FIXTURES/"deployment.env").read_text(), ".env")
                if name == "caddy":
                    self.write("services:\n  caddy:\n    environment:\n      TZ: UTC\n", "extra.yaml")
                    layers = ("compose.yaml", "compose.override.yaml", "extra.yaml")
                    out = self.equivalent("--override", layers[1], "--override", layers[2], files=layers)
                    self.assertIn("# From compose.override.yaml", out)
                    self.assertIn("# Keep this note", out)
                    self.assertIn("TZ: UTC  # extra.yaml", out)
                    self.equivalent(files=layers[:2])
                else:
                    self.equivalent()
                if name == "netbird":
                    out = self.equivalent("--expand")
                    self.assertIn("# From ./proxy.env", out)
                    self.assertEqual(out.count("TZ:"), 1)
                    self.assertNotIn("env_file:", out)
                    out, err = self.cli("--expand", "--verbose")
                    self.assertNotIn("synthetic", out+err)
                    self.assertNotIn("sample-only", out+err)
                if name == "litellm":
                    out, err = self.cli("--verbose")
                    self.assertNotIn("postgresql://", out)
                    self.assertIn('DATABASE_URL: "<redacted>"', out)
                    self.assertNotIn("example-only", out+err)
                    self.assertNotIn("demo-only", out+err)

    @unittest.skipUnless(NATIVE, "isolated native CLI")
    def test_tricky(self):
        self.write(BASE + '''    environment:
      QUOTE: '$QUOTED'
      MULTI: "${LINES}"
      NUM: $PAD
      EMPTY: "${EMPTY-default}"
      FALLBACK: "${EMPTY:-fallback}"
      BOOL: "${BOOLEAN}"
      SPECIAL: "${SPECIAL}"
      ANSI: "before-$PAD-after"
''')
        self.write("QUOTED=\"a'b\\\"c\"\nLINES=\"α😀\\nβ\"\nPAD=00123\nEMPTY=\nBOOLEAN=false\n"
                   "SPECIAL='  : # \\\\ $DOLLAR  '\n", "another.env")
        self.write("PAD=ignored\n", ".env")
        out = self.equivalent("--env-file", "another.env", env="another.env")
        self.assertIn("a''b", out)
        self.assertIn("$$DOLLAR", out)
        color, err = self.cli("--env-file", "another.env", "--color=always", "-v", env=dict(ENV, PAD="ambient"))
        self.assertIn("before-\033[32m00123\033[0m-after", color)
        self.assertIn("PAD", err)
        self.assertNotIn("00123", err)
        self.assertNotIn("ambient", err)


    def test_controls_and_extensions(self):
        self.write("\ufeff"+BASE+'    environment: {LABEL: "a\u00a0b"}\n')
        self.assertEqual(self.equivalent(), (self.root/"compose.yaml").read_bytes().decode())
        self.write(BASE+"    labels: {role: ok}\r# safe\r")
        self.assertNotIn("\r", self.cli()[0])
        self.write("""x-run: &run [app, --password, canary]
x-extra:
  command: [run, canary]
  API_CONFIG: |
    machine local login x password canary
  args: ["PASSWORD=canary"]
""" + BASE + "    command: *run\n")
        self.assertIn("canary", "".join(self.cli()))  # Unclassified literal is visible.
        self.assertNotIn("canary", "".join(self.cli("--color=canary", status=2)))

    def test_ambiguous(self):
        self.write("x-local: &files [local.env]\n"+BASE+"    env_file: *files\n")
        self.assertIn("*files", self.cli("--expand", status=3)[0])
        self.write("---\n"+BASE.replace("busybox:1.37", "${TAG:?missing}"))
        self.write("---\nservices:\n  web:\n    image: busybox\n", "compose.override.yaml")
        out, err = self.cli("-v", status=3)
        self.assertEqual(out.count("---"), 2)
        self.assertIn("${TAG:?missing}", out)
        self.assertIn("Unresolved: TAG", err)
        self.write(BASE)
        self.write("services: !override\n  web:\n    image: busybox\n", "compose.override.yaml")
        self.assertIn("!override", self.cli(status=3)[0])

    def test_winning_layer(self):
        self.write(BASE.replace("busybox:1.37", "caddy:${TAG:-1}") +
                   '    environment:\n      FLAG: "old"  # layer2.yaml\n')
        for layer in ("2", "3", "4"):
            self.write("services:\n  web:\n    image: caddy:" + layer +
                       "\n    hostname: edge" + layer + '\n    environment:\n      FLAG: "v' +
                       layer + '"\n', "layer"+layer+".yaml")
        names = ["layer2.yaml", "layer3.yaml", "layer4.yaml"]
        args = [arg for name in names for arg in ("--override", name)]
        out = self.equivalent(*args, files=["compose.yaml", *names])
        self.assertIn("image: caddy:4  # layer4.yaml", out)
        self.assertIn("hostname: edge4  # layer4.yaml", out)
        self.assertIn('# From layer4.yaml\n      FLAG: "v4"  # layer2.yaml', out)
        self.assertEqual(out.count("layer2.yaml"), 1)
        self.assertNotIn("layer3.yaml", out)
        _, err = self.cli(*args, "-v", env=dict(ENV, TAG="ambient"))
        self.assertIn("Different shell inputs ignored: TAG", err)
        self.assertIn("Superseded · 1", err)
        self.assertIn("overridden by layer4.yaml:3", err)
        self.assertNotIn("Defaults", err)

    def test_withheld_names(self):
        for index in (2, 3):
            self.write(f"services:\n  web:\n    image: caddy:{index}\n", f"layer {index}.yaml")
        out, _ = self.cli("--override", "layer 2.yaml", "--override", "layer 3.yaml")
        self.assertIn("image: caddy:3  # <source 3>", out)
        self.assertNotIn("# From", out)

    def test_overlay_lines(self):
        self.write("services:\n  web:\n    image: busybox:${VERSION:-latest}\n", "compose.override.yaml")
        out, err = self.cli("-v")
        self.assertIn("compose.override.yaml:3", err)
        self.assertIn("busybox:latest", out)
        self.equivalent(files=["compose.yaml", "compose.override.yaml"])

    def test_boundary(self):
        self.write(BASE+'''    environment:
      A: "$BAR${FOO:-b}"
      B: "${EMPTY:+not-used}"
''')
        out, _ = self.cli(status=3)
        self.assertIn('"$BAR${FOO:-b}"', out)
        self.assertIn('B: ""', out)

    def test_permissions(self):
        src = BASE+'    hostname: "$MACHINE"\n'
        self.write(src)
        self.write("MACHINE=canary\n", ".env")
        (self.root/".env").chmod(0o666)
        out, err = self.cli("-v", status=3)
        self.assertEqual(out, src)
        self.assertNotIn("canary", err)
        self.write("COMPOSE_FILE=other\nMACHINE=canary\n", ".env")
        self.assertEqual(self.cli(status=3)[0], src)

    @unittest.skipUnless(NATIVE, "isolated native CLI")
    def test_limits(self):
        self.write("BIG=" + "x"*16384 + "\n", ".env")
        self.write(BASE+'    hostname: "'+"${BIG}"*600+'"\n')
        self.assertEqual(self.cli(status=2)[0], "")

    @unittest.skipUnless(NATIVE, "isolated native CLI")
    def test_operators(self):
        self.write("EMPTY=\nPRESENT=yes\n", ".env")
        self.write(BASE + '''    environment:
      EMPTY: "${EMPTY?set}"
      ABSENT: "X${ABSENT+ignored}"
      P: "${PRESENT:+${EMPTY:-fallback}}"
      L: "$$A/$PRESENT/${EMPTY+yes}/${EMPTY:+no}"
      VALUE: "${COMPOSE_PROJECT_NAME}"
''')
        out = self.equivalent()
        self.assertIn('L: "$$A/yes/yes/"', out)
        self.assertIn('VALUE: "demo"', out)

if __name__ == "__main__":
    unittest.main()
