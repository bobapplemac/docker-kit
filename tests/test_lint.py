# File:        tests/test_lint.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Checkout-only acceptance tests.
# SPDX-License-Identifier: 0BSD
"""Checkout-only acceptance tests. No Docker, root or network required."""
import json
import os
from pathlib import Path
import pty
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CMD = [str(ROOT / "bin/docker-kit"), "lint", "--source"]
BASE = 'name: beacon\n\nservices:\n  beacon:\n    image: '


class Lint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "compose.yaml"

    def declare(self, *names):
        folder = self.path.parent/".docker-kit"
        folder.mkdir(mode=0o700, exist_ok=True)
        (folder/"config.yaml").write_text("environment:\n" + "".join(
            f"  {name}: {{secret: true}}\n" for name in names))
        (folder/"config.yaml").chmod(0o600)

    def run_cli(self, source, *args, status=0, tty=False, color=False, term="xterm"):
        if source is not None:
            self.path.write_bytes(source if isinstance(source, bytes) else source.encode())
        env = {"PATH": "/usr/bin:/bin", "TERM": term}
        if not color:
            env["NO_COLOR"] = "1"
        if tty:
            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
        result = subprocess.run(CMD + list(args), cwd=self.path.parent, env=env, timeout=15,
                                stdout=slave if tty else subprocess.PIPE, stderr=subprocess.PIPE)
        if tty:
            os.close(slave)
            out = os.read(master, 4096).decode().replace("\r\n", "\n")
        else:
            out = result.stdout.decode()
        self.assertEqual(result.returncode, status, (out[:500], result.stderr[:200]))
        if out:
            self.assertEqual(result.stderr, b"")
        return out

    def report(self, source, *args, status=0):
        data = json.loads(self.run_cli(source, "--json", *args, status=status))
        self.assertEqual(data["exitCode"], status)
        self.assertEqual(data["schema"], "docker-kit.lint/2")
        self.assertEqual(len(data["findings"]), sum(data["summary"].values()))
        return data

    def checks(self, source, *args, status=0):
        return [f["check"] for f in self.report(source, *args, status=status)["findings"]]


class C1(Lint):
    def test_images(self):
        for image in ["nginx:latest", "registry:5000/app:1", "postgres:${POSTGRES_VERSION}",
                      "app@sha256:" + "0"*64, "registry:5000/app:1@sha256:" + "a"*64]:
            self.assertEqual(self.checks(BASE + image + "\n"), [], image)
        self.assertEqual(self.checks(BASE + "registry:5000/demo\n"), ["explicit-tag"])
        self.assertEqual(self.checks(BASE + "${POSTGRES_IMAGE}\n", status=3), ["explicit-tag"])
        self.assertEqual(self.checks(BASE.replace("image: ", "build: .\n")), [])

    def test_strict_and_status(self):
        src = BASE + "nginx\n"
        ordinary = self.report(src)
        strict = self.report(src, "--strict", status=4)
        self.assertEqual(ordinary["findings"], strict["findings"])
        self.assertEqual(ordinary["findings"][0]["location"],
                         dict(file="compose.yaml", line=5, column=12, endLine=5, endColumn=17))
        mixed = self.report(BASE+"${IMAGE}\n", "--project", "other", "--strict", status=3)
        self.assertEqual([r["check"] for r in mixed["findings"]], ["expected-name", "explicit-tag"])
        self.assertEqual(mixed["coverage"]["native"], "not_requested")
        self.assertEqual(self.checks(src.split("\n\n")[1]), ["explicit-name", "explicit-tag"])

    def test_source_errors(self):
        for s, check in [(b"\xff", "encoding"), ("# empty\n", "empty"), ("a: [1,", "syntax"),
                         (BASE + "*missing\n", "undefined-alias"), ('a: b\n"a": c\n', "duplicate-key")]:
            self.assertEqual(self.checks(s, "--strict", status=1), [check])
        dup = self.report(BASE+"web\n    image: other\n", status=1)["findings"][0]
        self.assertEqual(dup["related"][0]["line"], 5)
        self.assertEqual(self.checks("a: b\n---\nc: d\n", status=3), ["multiple-documents"])

    def test_limits(self):
        for src in ["x"*2097153, "["*130+"]"*130, "a: &a 1\nb: [" + "*a,"*1025 + "]", "a: b\n"*502]:
            self.assertIn("limit", self.checks(src, status=2))

    def test_usage_and_read(self):
        for args in [("--json", "--verbose"), ("--json", "--format", "text"), ("--redact",), ("--unredacted",),
                     ("--strict", "--strict"), ("one", "two"), ("--bad",)]:
            self.assertEqual(self.run_cli(None, *args, status=2), "")
        self.assertEqual(self.checks(None, status=2), ["read"])
        self.path.symlink_to("/dev/null")
        self.assertEqual(self.checks(None, status=2), ["read"])
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertEqual(self.checks(None, status=2), ["read"])

    def test_modes(self):
        src = BASE + "private_image # private_comment\n"
        self.assertNotIn("private_", self.run_cli(src))
        self.assertIn("private_comment", self.run_cli(src, "--verbose", "--show-secrets"))
        self.assertNotIn("private_comment", self.run_cli(src, "--verbose", tty=True))
        verbose = self.run_cli(src, "--verbose", "--show-secrets", tty=True)
        self.assertIn("Showing secrets", verbose)
        self.assertIn("private_comment", verbose)
        self.assertIn("│            ^^^^^^^^^^^^^", verbose)
        self.assertNotIn("\033", verbose)
        self.assertIn("\033[33m", self.run_cli(src, tty=True, color=True))
        self.assertNotIn("\033", self.run_cli(src, color=True))
        raw = self.report(src, "--show-secrets")
        self.assertIn("private_image", raw["findings"][0].pop("snippet"))
        hidden = self.report(src)
        self.assertNotIn("private_comment", json.dumps(hidden))
        self.assertIn("private_image", hidden["findings"][0]["snippet"])
        hidden["findings"][0].pop("snippet")
        self.assertEqual(raw["findings"], hidden["findings"])
        self.assertEqual(self.run_cli(src, "--json"), self.run_cli(src, "--format", "json"))
        self.assertNotIn("private_comment", self.run_cli(src, "--json", tty=True))
        hostile = self.run_cli(BASE + "app # \u202eBAD\n", "--verbose", "--show-secrets")
        self.assertNotIn("\u202e", hostile)

    def test_no_mutation(self):
        src = BASE + "app:${VERSION}\n"
        self.path.write_text(src)
        (self.path.parent / ".env").write_text("VERSION=secret")
        self.assertEqual(self.checks(None), [])
        self.assertEqual(self.path.read_text(), src)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), [".env", "compose.yaml"])



class C2(Lint):
    def test_order(self):
        intro = "name: beacon\n\nservices:\n  beacon:\n"
        for body, check in [
            ("    restart: always\n    image: foo:1\n", "property-order"),
            ("    user: app\n    image: foo:1\n    command: run\n", "group-order"),
            ("    image: foo:1\n    healthcheck: {}\n    user: app\n\n    ports: []\n", "group-order"),
            ("    image: foo:1\n    ports: []\n", "group-gap"),
            ("    ports: []\n    unknown: true\n    image: foo:1\n", "group-order"),
            ("    image: foo:1\n\n    # private\n    ports: []\n", None),
            ("    image: foo:1\n    command: |\n      keep\n\n      text\n    user: app\n", None),
        ]:
            self.assertEqual(self.checks(intro+body), [check] if check else [], body)

    def test_service_gap(self):
        for n in range(4):
            source = BASE+"web:1\n"+"\n"*n+"  db:\n    image: db:1\n"
            self.assertEqual(self.checks(source), [] if n == 2 else ["service-gap"])

    def test_group_breaks_and_fields(self):
        body = """    image: public/app:1
    command: ["start", "--", "a"]

    user: app
    read_only: true

    labels: { test: "ok" }

    networks: [private]
    ports: ["8080:80/tcp"]

    volumes:
      - ./data:/data

    ulimits: {}
    deploy: {}

    logging: {}

    healthcheck: {}
"""
        src = "name: beacon\n\nservices:\n  beacon:\n"+body
        self.assertEqual(self.checks(src), [])
        self.assertEqual(self.checks(src.replace("    ulimits: {}\n    deploy: {}",
                                                 "    deploy: {}\n    ulimits: {}")), ["property-order"])

    def test_sections(self):
        src = BASE+"web:1\n"
        self.assertEqual(self.checks("---\n"+src), ["document-marker"])
        self.assertEqual(self.checks(src.replace("\n\n", "\n")), ["section-gap"])
        self.assertEqual(self.checks(src+"\nnetworks: {}\n"), ["section-order"])
        self.assertEqual(self.checks('version: "3"\n\n'+src), ["obsolete-version"])
        self.assertEqual(self.checks(src.replace("\n", "\r\n").rstrip()), ["line-ending","final-newline"])
        self.assertEqual(self.checks(src.replace("  beacon:", "   beacon:")), ["indent"])
        self.assertEqual(self.checks("\ufeff"+src), [])
        self.path.with_name("legacy.yml").write_text(src)
        self.assertEqual(self.checks(None, "legacy.yml"), ["filename"])

    def test_inherited(self):
        src = """name: beacon

x-base: &base
  image: app:1

services:
  beacon:
    <<: *base
    image: web:1
"""
        self.assertEqual(self.checks(src, status=3), ["anchor", "merge-key", "inherited-fields"])
        self.assertEqual(self.checks(BASE+'!override "foo:1"\n', status=3), ["explicit-tag"])



EXAMPLES = ROOT / "standards/examples"
FIXTURES = ROOT / "tests/fixtures/lint"


class C3(Lint):
    def test_environment(self):
        env = BASE + "app:1\n\n    environment:\n"
        for value in ['"1000"', "'1000'", "null", "~", "", '""', '"${UNSET}"']:
            self.assertEqual(self.checks(env+("      PUID: "+value).rstrip()+"\n"), [])
        for value in ["002", "true", "1000", "${VALUE}", "UTC"]:
            self.assertEqual(self.checks(env+("      PUID: "+value).rstrip()+"\n"), ["quoted-value"])
        entries = "      - TOKEN\n      - EMPTY=\n      - KEY=secret\n      - KEY=again\n"
        self.assertEqual(self.checks(env+entries), ["mapping-style"])
        self.assertEqual(self.checks(env+"      KEY: a\n      KEY: b\n", status=1), ["duplicate-key"])

    def test_ports(self):
        src = BASE + "app:1\n\n    ports:\n"
        entries = ['"8080:80"', '"[::1]:9000-9002:8000-8002"', '{ target: 81, published: "9090" }',
                   '"127.0.0.1:9000:8080"', '"${PUBLIC}:8000/tcp"', '"55:55/udp"', '{ target: 53, protocol: udp }']
        def targets(items):
            findings = self.report(src+"".join("      - "+value+"\n" for value in items))["findings"]
            self.assertEqual(len(findings), 4)
            return [r["target"]["item"] for r in findings]
        items = targets(entries)
        self.assertEqual(items[0], {"target": 80, "published": 8080, "protocol": "tcp"})
        self.assertEqual(items[1]["host"], "::1")
        self.assertEqual(items[2]["published"], 9090)
        self.assertEqual(items[3]["host"], "127.0.0.1")
        self.assertEqual(targets(reversed(entries)), items[::-1])
        self.assertEqual(self.checks(src+'      - "${BIND}"\n', status=3), ["explicit-protocol"])
        self.assertEqual(self.checks(src.replace("ports:", "expose:")+'      - "123"\n'), ["explicit-protocol"])

    def test_secrets(self):
        self.declare("TOKEN")
        hidden = "fixture_password_731"
        src = BASE + 'nginx\n    command: ["echo", "${TOKEN:-'+hidden+'}"]\n\n    environment:\n      TOKEN: '+hidden+'\n'
        for args in [(), ("--json",), ("--verbose",)]:
            self.assertNotIn(hidden, self.run_cli(src, *args))
            self.assertNotIn(hidden, self.run_cli(src+'      X: ['+hidden, *args, status=1))
        self.assertIn(hidden, self.run_cli(src, "--show-secrets", "--verbose"))
        self.assertIn(hidden, self.run_cli(src, "--show-secrets", "--json"))
        self.assertNotIn(hidden, self.run_cli(src, "--show-secrets"))
        self.assertNotIn("\x1b", self.run_cli(src+"\x1b]2;boom", "--show-secrets", "--verbose", status=1))

    def test_mixed(self):
        src = BASE+'${IMAGE}\n\n    environment: [PUID=1]\n'
        self.assertEqual(self.checks(src, "--strict", status=3), ["explicit-tag","mapping-style"])
        self.assertEqual(self.checks(BASE+"app:${TAG:-${FALLBACK}}\n"), [])
        self.assertEqual(self.checks(BASE+'${IMAGE:-registry:5000/app}\n', status=3), ["explicit-tag"])
        self.assertEqual(self.checks(src+'    image: app\n', "--strict", status=1), ["duplicate-key"])
        self.assertEqual(self.checks(BASE+"app:1\n\n    ports: [80, 80]\n"), ["explicit-protocol"]*2)

    def test_fixtures(self):
        for case, status, count in [("beacon",0,0), ("seed",0,0), ("gateway",0,11), ("partial",3,2), ("invalid",1,1)]:
            source = (FIXTURES/case/"compose.yaml").read_bytes()
            data = self.report(source, status=status)
            self.assertEqual(len(data["findings"]), count, case)
            self.assertEqual(self.run_cli(source, "--json", status=status),
                             self.run_cli(source, "--format", "json", status=status))
            if case in ("beacon", "gateway"):
                self.assertEqual(self.run_cli(source), ((FIXTURES/"beacon.txt") if case=="beacon" else FIXTURES/case/"compact.txt").read_text())
            if case == "gateway":
                self.assertEqual(data, json.loads((FIXTURES/case/"report.json").read_text()))
                self.assertEqual(self.run_cli(source, "--verbose", "--show-secrets"),
                                 (FIXTURES/case/"verbose.txt").read_text())

    def test_catalog(self):
        data = json.loads((ROOT/"standards/rules.json").read_text())
        self.assertEqual(len(data["rules"]), 59)
        self.assertEqual(data["ruleset"], self.report(BASE+"app:1\n")["ruleset"])
        self.assertEqual({k for k,v in data["rules"].items() if v["coverage"] == "partial"},
                         {"ID-02","IMG-01","FMT-01","FMT-05","CFG-01","CFG-05","SET-01","SET-03","SET-06","NET-04"})

    def test_standards_references(self):
        catalog = json.loads((ROOT/"standards/rules.json").read_text())
        rules = catalog["rules"]
        checks = {(key, check) for key, rule in rules.items() for check in rule.get("checks", [])}
        checks.update((row["rule"], key) for key, row in catalog["inspection"].items())
        checks.update((key, check) for key, group in catalog["diagnostics"].items() for check in group)
        sections = catalog["subcheckSections"]
        self.assertLessEqual(set(sections), {f"{key}/{name}" for key, name in checks})
        self.assertEqual(catalog["diagnostics"].keys(), catalog["diagnosticSections"].keys())
        titles = catalog["referenceTitles"]
        for key, name in checks:
            default = catalog["diagnosticSections"].get(key) or rules[key]["section"]
            self.assertIn(sections.get(f"{key}/{name}", default), titles)
        for section in [r["section"] for r in rules.values() if "section" in r]:
            if "#" in section:
                self.assertIn(section, titles)
            else:
                self.assertTrue((ROOT/"standards"/section).is_file())
        for section, title in titles.items():
            path, anchor = section.split("#")
            doc = (ROOT/"standards"/path).read_text()
            self.assertEqual(doc.splitlines().count("## " + title), 1)
            self.assertEqual(anchor, re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-"))

        rows = self.report(BASE + "app\n    environment:\n      TZ: UTC\n")["findings"]
        self.assertEqual([row["reference"]["anchor"] for row in rows],
                         ["images-and-builds", "service-properties", "configuration-and-secrets"])
        for row in rows:
            ref = row["reference"]
            self.assertEqual(ref["path"], "standards/compose.md")
            self.assertEqual(ref["title"], titles["compose.md#" + ref["anchor"]])
            self.assertTrue(ref["url"].endswith("/main/standards/compose.md#" + ref["anchor"]))

    def test_diagnostic_safety_and_locations(self):
        source = BASE + '"nginx" # untrusted\u202e\n'
        line = self.report(source)["findings"][0]
        self.assertEqual((line["location"]["column"], line["location"]["endColumn"]), (12, 19))
        self.assertNotIn("\u202e", self.run_cli(source, "--verbose", "--show-secrets"))
        # No assumed display width when a wide symbol precedes a marked token.
        src = BASE + 'app:1\n\n    environment:\n      文字: plain\n'
        self.assertNotIn("^", self.run_cli(src, "--verbose", "--show-secrets"))
        self.assertIn("^", self.run_cli(source, "--verbose"))
        self.declare("TOKEN")
        payload = "sensitive-input-731"
        src = BASE + "app\n    command: |\n      ${TOKEN:-" + payload + "}\n\n    environment:\n      TOKEN: " + payload + "\n"
        self.assertNotIn(payload, self.run_cli(src, "--strict", "--json", status=4))
        self.assertNotIn(payload, self.run_cli(src, "--verbose", tty=True))

    def test_boundaries(self):
        self.assertEqual(self.checks("name: demo\n\ninclude: [missing.yaml]\n", status=3),
                         ["external-definition"])
        self.assertEqual(self.checks(BASE + "app:1\n    extends: other\n", status=3),
                         ["external-definition"])
        self.assertEqual(self.checks(BASE+"app:1\n\n    env_file: ./missing.env\n"), [])
        self.assertEqual(self.checks(BASE+"app:1\n\n    environment:\n      PGID: \"${REQUIRED:?private}\"\n"), [])
        self.assertEqual(self.checks(BASE+"app:1\n\n    ports: [\"80/tcp\"]\n", "--strict"), [])
        mixed = self.report("a: b\n"*510, "--strict", status=2)
        self.assertEqual(mixed["coverage"]["source"], "failed")
        self.assertEqual(len(mixed["findings"]), 500)
        self.assertEqual(self.checks("name: beacon\n\nservices: {}\n", status=3), ["unsupported-shape"])

    def test_unsupported_and_ambiguous(self):
        data = self.report(BASE + "app:1\n\n    ports: [80, 80]\n")
        self.assertTrue(all(f["target"]["ambiguous"] for f in data["findings"]))
        names = BASE.replace("name: beacon", "name: ${PROJECT}") + "app:1\n"
        self.assertEqual(self.checks(names), [])
        self.assertEqual(self.checks(names, "--project", "demo", status=3), ["expected-name"])
        self.assertEqual(self.checks(BASE+'app:1\n\n    ports: ["${PUBLISHED}:80/tcp"]\n'), [])

    def test_no_parser(self):
        self.path.write_text(BASE + "app:1\n")
        run = subprocess.run(["/usr/bin/python3", "-I", "-B", "-S", str(ROOT/"lib/lint.py"),
                              "--source", "--json", str(self.path)], capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)["findings"][0]["check"], "dependency")


class C4(Lint):
    def test_original_key_for_all_duplicates(self):
        source = BASE + "web:1\n    image: web:2\n    image: web:3\n"
        result = self.report(source, status=1)
        self.assertEqual(result["scope"]["declaredProject"], "beacon")
        self.assertEqual([f["related"][0]["line"] for f in result["findings"]], [5, 5])
        self.assertEqual([f["location"]["line"] for f in result["findings"]], [6, 7])
        text = self.run_cli(source, "-v", status=1)
        self.assertEqual(text.count("~~~~~ reference"), 2)

    def test_unicode_escape(self):
        for escape in [r'"\U00110000"', r'"\UFFFFFFFF"', r'"\uZ000"']:
            result = self.report(BASE + escape + "\n", "--strict", status=1)
            f = result["findings"][0]
            self.assertEqual((f["check"], f["severity"], f["location"]["line"]), ("syntax", "error", 5))
            self.assertNotIn(escape, json.dumps(result))

    def test_parameterized(self):
        src = (FIXTURES/"proxy/compose.yaml").read_text()
        result = self.report(src, "--strict", status=4)
        self.assertTrue(result["strict"])
        self.assertEqual(result["summary"]["unknown"], 0)
        self.assertEqual(result["findings"][0]["rule"], "IMG-01")
        ports = [f for f in result["findings"] if f["rule"] == "NET-04"]
        self.assertEqual([f["target"]["item"]["target"] for f in ports], [5432,80])
        self.assertTrue(all(f["target"]["ambiguous"] for f in ports))
        self.assertEqual(self.checks(BASE + "${REGISTRY}/team/app:${TAG}\n"), [])
        self.assertEqual(self.checks(BASE + "${REGISTRY}/team/${IMAGE}\n", status=3), ["explicit-tag"])

    def test_cli_and_alignment(self):
        src = BASE + "${IMAGE}\n    user: app\n"
        self.assertEqual(self.run_cli(src, "-sj", status=3),
                         self.run_cli(src, "--strict", "--format", "json", status=3))
        self.assertIn("--plain", self.run_cli(src, "-h"))
        plain = self.run_cli(src, "--plain", tty=True, color=True, status=3)
        self.assertIn("Source inspection incomplete.", plain)
        self.assertEqual(plain, self.run_cli(src, status=3))
        self.assertEqual(plain, self.run_cli(src, tty=True, color=True, term="dumb", status=3))
        self.assertEqual(plain.index("IMG-01") - plain.rindex("\n",0,plain.index("IMG-01")),
                         plain.index("FMT-05") - plain.rindex("\n",0,plain.index("FMT-05")))
        clean = self.run_cli(BASE+"app:1\n", tty=True, color=True)
        self.assertIn("\033[32m✓ No findings.", clean)
        self.assertIn("\033[1mbeacon", clean)
        self.assertEqual(self.run_cli(src, "-v", "-j", status=2), "")

    def test_disclosure_independent_of_output(self):
        src = BASE+"web:1\n\n    environment:\n      API_KEY: synthetic-marker\n"
        self.declare("API_KEY")
        for args, visible in [(("-v","--show-secrets"),True), (("-v",),False),
                              (("-j",),False), (("-j","--show-secrets"),True)]:
            piped = self.run_cli(src, *args)
            self.assertEqual("synthetic-marker" in piped, visible)
            self.assertEqual(self.run_cli(src, *args, tty=True), piped)
            with tempfile.TemporaryFile() as sink:
                subprocess.run(CMD + list(args), cwd=self.path.parent, stdout=sink, check=True, timeout=10)
                sink.seek(0)
                self.assertEqual(sink.read().decode(), piped)

    def test_redacted_context(self):
        self.declare("TOKEN", "KEY", "POSTGRES_PASSWORD", "API_KEY", "ENDPOINT", "KEY_MATERIAL", "URL")
        values = """      PUID: 1000
      PARAM: ${TOKEN-FAKE_SIX}
      KEY: FAKE_SEVEN
      POSTGRES_PASSWORD: FAKE_ONE
      TOKEN: ${TOKEN:-FAKE_TWO}
      API_KEY: FAKE_THREE
      ENDPOINT: https://user:FAKE_FOUR@host.example.invalid/api
      ACCESS_TOKEN: ${ACCESS_TOKEN}
      HOST: db.example.invalid
      SITE: 192.0.2.15
      ROOT: /srv/data
      KEY_MATERIAL: |
        -----BEGIN PRIVATE KEY-----
        FAKE_FIVE
        -----END PRIVATE KEY-----
      TZ: UTC
"""
        src = BASE + "nginx\n\n    environment:\n" + values
        for args in [("-v",),("-j",)]:
            out = self.run_cli(src, *args)
            self.assertNotIn("FAKE_", out)
            for visible in ["1000","POSTGRES_PASSWORD","API_KEY","${ACCESS_TOKEN}",
                            "db.example.invalid","192.0.2.15","/srv/data","nginx"]:
                self.assertIn(visible, out)
        raw, masked = self.report(src, "--show-secrets"), self.report(src)
        for doc in [raw, masked]:
            doc.pop("redacted")
            for finding in doc["findings"]:
                finding.pop("snippet")
        self.assertEqual(raw, masked)
        for syntax in ['[TOKEN=FAKE_ONE, "URL=https://user:FAKE_TWO@host/path"]',
                       '{TOKEN: FAKE_THREE, TZ: UTC}']:
            text = BASE+"app:1\n\n    environment: "+syntax+"\n"
            self.assertNotIn("FAKE_", self.run_cli(text, "-v"))
            self.assertNotIn("FAKE_", self.run_cli(text, "-j"))

    def test_layout(self):
        src = BASE+"app:1\n"
        for sample, check in [("\n"+src,"leading-blank"), (src+"\n","final-newline"),
                              ("# header\n"+src,"header-gap"), (src.rstrip()+" \n","trailing-space"),
                              (src.replace("\n\n","\n   \n"),"separator-space"),
                              (src+"\n    restart: always\n","property-gap")]:
            self.assertEqual(self.checks(sample), [check])
        self.assertEqual(self.checks("# line one\n# line two\n\n"+src), [])
        self.assertEqual(self.checks(src+"    future: yes\n    ports: []\n"), [])
        self.assertEqual(self.checks(src+"    volume_driver: local\n    labels: {}\n"), [])
        self.assertEqual(self.checks(src+"    # attached\n    user: app\n"), ["group-gap"])
        self.assertEqual(self.checks(src+"    # unclear\n\n    user: app\n"), [])
        self.assertEqual(self.checks(src+'    command: |+\n      preserve  \n   \n\n'), [])
        self.assertEqual(self.checks(src+'    command: "keep  \n      spacing"\n'), [])
        self.assertEqual(self.checks(src+"\n    deploy:\n      resources: {}\n"), [])

    def test_relations(self):
        lines = "    hostname: web\n    container_name: web\n    restart: always\n"
        src = BASE + "web:1\n" + lines
        text = self.run_cli(src, "-v")
        for expected in ["^^^^^^^", "~~~~~", "7 │     container_name:", "Expected order: image → container_name"]:
            self.assertIn(expected, text)
        distant = src.replace("    container_name:", "    # a\n"*18+"    container_name:")
        self.assertIn("│ …", self.run_cli(distant, "-v"))
        gap = BASE+"app:1\n    ports: []\n"
        self.assertIn("+ blank line", self.run_cli(gap, "-v"))
        self.assertIn("reference", self.run_cli(BASE+"app:1\n    ports: []\n    labels: {}\n", "-v"))

    def test_project_and_labels(self):
        src = BASE+"app:1\n"
        self.assertEqual(self.checks(src.replace("name: beacon","name: my_stack")), ["name-style"])
        self.assertEqual(self.checks(src.replace("name: beacon","name: ${STACK_NAME}")), [])
        self.assertEqual(self.checks(src.replace("name: beacon","name: web-1")), [])
        labels = src + "\n    labels:\n"
        self.assertEqual(self.checks(labels+"      - org.example.name=foo\n"), ["label-mapping"])
        self.assertEqual(self.checks(labels+'      - "${KEY}=foo"\n'), [])
        self.assertEqual(self.checks(labels+"      title: web\n"), ["label-quoted-value"])
        self.assertEqual(self.checks(labels+"      title: 'web'\n"), [])
        self.assertEqual(self.checks(src+'\n    environment:\n      INHERIT:\n\n      EMPTY: ""\n'), [])

    def test_cross_service_quoting(self):
        src = BASE+"""app:1

    ports:
      - "8080:80/tcp"
      - target: 9000
        protocol: udp


  peer:
    image: peer:1

    network_mode: host
    expose:
      - '53/udp'
      - 54/tcp
"""
        self.assertEqual(self.checks(src), ["consistent-quoting"])
        self.assertEqual(self.checks(src.replace("54/tcp",'"54/tcp"')), [])
        self.assertEqual(self.checks(src.replace("54/tcp","54")), ["consistent-quoting","explicit-protocol"])

    def test_examples(self):
        recipes = sorted(EXAMPLES.glob("*/compose.yaml"))
        self.assertTrue(recipes)
        for path in recipes:
            self.assertTrue(path.read_text().startswith(f"name: {path.parent.name}\n"))
            self.assertEqual(self.checks(path.read_text(), "-s"), [])
        for fixture in ("gallery","relay","seed","beacon"):
            self.assertEqual(self.checks((FIXTURES/fixture/"compose.yaml").read_text(), "-s"), [])
        self.assertEqual(self.checks((FIXTURES/"relay-legacy/compose.yaml").read_text()),
                         ["consistent-quoting","property-gap","explicit-protocol"])
        codes = self.checks((FIXTURES/"reuse/compose.yaml").read_text(), "-s", status=3)
        for check in ("anchor","alias","merge-key","inherited-fields","quoted-value"):
            self.assertIn(check, codes)

    def test_final_order(self):
        src = "name: beacon\n\nservices:\n  beacon:\n"
        groups = json.loads((ROOT/"standards/rules.json").read_text())["groups"]
        samples = dict(image="app:1", ports="[]", expose="[]", environment="{}", labels="{}")
        body = "\n\n".join("\n".join(f"    {k}: {samples.get(k, 'example')}" for k in group)
                            for group in groups)
        self.assertEqual(self.checks(src + body + "\n", "-s"), [])
        self.assertEqual(self.checks(BASE + "app:1\n\n    ports:\n    - 80/tcp\n"), ["indent"])
        self.assertEqual(self.checks(BASE + "app:1\n\n    expose: [80/tcp]\n    ports: ['81/tcp']\n"),
                         ["property-order", "consistent-quoting"])

    def test_policy_matches_spec(self):
        catalog = json.loads((ROOT/"standards/rules.json").read_text())
        spec = (ROOT/"standards/compose.md").read_text()
        rows = [line.split("|")[2].strip().split(", ") for line in spec.splitlines() if " · " in line and line.startswith("|")]
        self.assertEqual(rows, catalog["groups"])
        self.assertIn(", ".join(catalog["sections"]), spec)
        for key, rule in catalog["rules"].items():
            if rule["coverage"] == "partial":
                self.assertIn(key, spec)
                self.assertEqual(len(set(rule["checks"])), len(rule["checks"]))
        self.assertEqual(len(set(sum(rows, []))), sum(map(len, rows)))


if __name__ == "__main__":
    unittest.main()
