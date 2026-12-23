# File:        tests/test_setup.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: One-stack setup, native defaults, protected state and operational separation.
# SPDX-License-Identifier: 0BSD
import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"lib"))
import checks
import filesystem
import native
import setup

# Test process never contacts a host Engine or launches an elevation command.
DRIVER = """
import sys
sys.path.insert(0, sys.argv.pop(1))
import native
import setup
# An installed host may have a protected or networkless profile. Exercise
# those cases separately from these isolated regular-host recipes.
setup.checks.host_profile = lambda: "regular"
original = native.run
def isolated(args, **kwargs):
    if kwargs.get("network"):
        assert args[:2] == ["container", "ls"], args[:2]
        raise native.Failure("inventory", "isolated")
    assert args[0] == "compose" and "config" in args
    return original(args, **kwargs)
native.run = isolated
def refuse(*args):
    raise AssertionError("unexpected elevation")
setup.elevate = refuse
if sys.argv[1:2] == ["lint"]:
    sys.argv.pop(1)
    sys.exit(setup.lint.main())
sys.exit(setup.main())
"""


class Project(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)/"sample"
        self.base.mkdir()
        self.source = self.base/"compose.yaml"
        self.state = self.base/".docker-kit/state.json"
        self.config = self.state.with_name("config.yaml")
        self.env = self.base/".env"
        self.data = self.base/"data"
        self.args = argparse.Namespace(file=str(self.source), paths=[self.source], stage="source",
                                       env_file=None, profile=[], yes=True)
        self.recipe()

    def recipe(self, metadata="{}", extra=""):
        self.source.write_text("name: sample\n\nservices:\n  app:\n    image: busybox:1.37\n" +
                               extra + "\nx-docker-kit: " + metadata + "\n")

    def run_cli(self, *options, code=0, shell=None, lint=False):
        cmd = [sys.executable, "-I", "-B", "-c", DRIVER, ROOT/"lib"]
        if lint:
            cmd.append("lint")
        result = subprocess.run(cmd + list(options), cwd=self.base, capture_output=True, text=True,
                                stdin=subprocess.DEVNULL, timeout=25, env={"PATH":"/usr/bin:/bin", **(shell or {})})
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_permission_scope(self):
        self.recipe("""{setup: {directories: {
  ./link: {symlink: ../outside, mode: "0750", file_mode: "0640", canary: .online},
  ./explicit: {file_mode: "0640"}}, files: {./explicit/manual.conf: {}}}}""")
        outside = self.base.parent/"outside"
        outside.mkdir()
        (outside/"seed").touch()
        (self.base/"explicit").mkdir()
        (self.base/"explicit/manual.conf").touch()
        env, progress = setup.read_project(self.args)
        plan = setup.Inspection(env, progress, {}, None, recursive=True)
        link, _, file = plan.fs.items
        self.assertEqual(link.report()["changes"], 4)  # seed, directory, marker and link
        self.assertEqual(link.report()["descendantChanges"], 1)
        self.assertTrue(link.report()["recursive"])
        self.assertTrue(file.report()["inheritedChange"])
        self.assertFalse(file.report()["recursive"])
        out = io.StringIO()
        with redirect_stdout(out):
            setup.display(plan)
        self.assertIn("recursive (1 descendant)", out.getvalue())
        self.assertIn("./explicit/manual.conf  0640 · inherited attributes", out.getvalue())
        prompts = []
        controls = argparse.Namespace(menu=lambda *a, **kw:"apply", Finished=Exception,
                                      confirm=lambda question:prompts.append(question) or True)
        with patch.dict(sys.modules, {"terminal":controls}):
            self.assertEqual(setup.approve(plan, "full"), [link, file])
            self.assertEqual(len(prompts), 3)
            self.assertIn("recursive changes under ./link", prompts[0])
            self.assertIn("Modify external storage", prompts[1])
            self.assertIn("inherited attributes to ./explicit/manual.conf", prompts[2])
            controls.confirm = lambda question:False
            self.assertEqual(setup.approve(plan, "full"), [])
        (outside/"second").touch()
        plan = setup.Inspection(env, progress, {}, None, recursive=True)
        with redirect_stdout(out):
            setup.display(plan)
        self.assertIn("recursive (2 descendants)", out.getvalue())
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o700)
        self.assertFalse((outside/".online").exists())

    def test_network_evidence(self):
        model = {"services":{"app":{"networks":{"bridge":{}}}},
                 "networks":{"bridge":{"external":True,"name":"docker-internal"}}}
        with patch.object(checks, "host_profile", return_value="networkless"), patch.object(native, "run") as run:
            rows = setup.networks(model, inspect_engine=False)
            self.assertEqual([r.status for r in rows], ["blocked","unknown"])
            self.assertFalse(setup.networks({"services":{"utility":{"network_mode":"none"}}}))
            run.assert_not_called()
        with patch.object(checks, "host_profile", side_effect=ValueError):
            rows = setup.networks(model, inspect_engine=False)
            self.assertEqual([r.status for r in rows], ["unknown", "unknown"])
            self.assertEqual(rows[0].privileged, bool(os.geteuid()))
        with patch.object(checks, "host_profile", return_value="regular"), patch.object(native, "run", return_value=(b"", b"")):
            row, = setup.networks(model)
            self.assertEqual(row.status, "blocked")
            self.assertIn("docker-kit doctor", row.description)

    def test_stack_selection(self):
        self.assertIn("--check", self.run_cli("--help"))
        self.assertNotIn("private", self.run_cli("--invalid=private", code=2))
        self.assertIn("terminal", self.run_cli(code=2))
        self.run_cli("--yes", "--check", code=2)
        self.source.unlink()
        self.assertIn("No Compose", self.run_cli("--yes", code=2))
        self.assertEqual(list(self.base.iterdir()), [])

    def test_progress(self):
        self.state.parent.mkdir()
        self.state.write_text('{"other":{"keep":4},"setup":{"canaries":{"./data":[".ok"]},"completed_at":"then"}}')
        self.env.write_text("KEY=keep\n")
        self.config.write_text("ignore: true\n")
        self.run_cli("--reset", "--yes")
        self.assertEqual(json.loads(self.state.read_text()), {"other":{"keep":4},"setup":{"canaries":{"./data":[".ok"]}}})
        self.assertFalse(setup.Progress(self.base).started)
        self.assertEqual(self.env.read_text(), "KEY=keep\n")
        self.assertEqual(self.config.read_text(), "ignore: true\n")
        for value in ('{"setup":[]}', '{"setup":null}', '{"setup":{},"setup":{}}', 'invalid'):
            self.state.write_text(value)
            self.run_cli("--reset", "--yes", code=1)
            self.assertEqual(self.state.read_text(), value)

    def test_required_not_weakened(self):
        self.recipe("{environment: {FIRST: {required: false}, SECOND: {default: ''}}}",
                    '    command: ["${FIRST:?}", "${SECOND?}"]\n')
        env, _ = setup.read_project(self.args)
        self.assertTrue(env.variables["FIRST"].nonempty)
        self.assertTrue(env.variables["SECOND"].required)
        self.assertFalse(env.variables["SECOND"].nonempty)
        self.assertEqual(setup.suggest(env.variables["SECOND"], {})[1], "")
        self.assertNotIn("prompt_toolkit", sys.modules)

    def test_input_freshness(self):
        self.recipe("{setup: {directories: {./data: {}}}}", "    env_file: ./app.env\n")
        (self.base/"app.env").write_text("APP=ok\n")
        env, state = setup.read_project(self.args)
        plan = setup.Inspection(env, state, None, None)
        with patch.object(native, "render", return_value=({"services":{}}, False)):
            setup.inspect(env, state, False)
        self.assertEqual(setup.fingerprint(env, state), setup.fingerprint(*setup.read_project(self.args)))
        (self.base/"app.env").chmod(0o666)
        with self.assertRaises(ValueError):
            setup.stable(plan, None)
        self.assertFalse(self.data.exists())

    def test_invalid_native_input(self):
        self.recipe("{setup: {directories: {./data: {}}}}")
        env, state = setup.read_project(self.args)
        failure = native.Failure("invalid", "Invalid test project.", "invalid")
        with patch.object(native, "render", side_effect=failure), redirect_stdout(io.StringIO()):
            self.assertEqual(setup.prepare(self.args, env, state, "resolve"), 1)
        self.assertFalse(self.data.exists())
        self.assertFalse(self.state.exists())

    def test_safety_independent_of_progress(self):
        self.recipe("{setup: {directories: {./data: {canary: .online}}}, lint: {waivers: {SET-06: true}}}")
        self.data.mkdir()
        self.state.parent.mkdir()
        self.state.write_text('{"setup":{"completed_at":"previously"}}')
        model = {"name":"sample","services":{"app":{}}}
        def evidence():
            prefs = filesystem.operational_state(self.base)
            return next(row for row in checks.inspect(model, "sample", self.base, preferences=prefs)
                        if row["check"] == "declared-storage")
        row = evidence()
        self.assertNotEqual(row["status"], "pass")
        self.assertEqual(set(row["required_by"]), {"backup", "restore", "monitor"})
        (self.data/".online").touch()
        self.assertEqual(evidence()["status"], "pass")
        self.state.unlink()
        self.assertEqual(evidence()["status"], "pass")
        (self.data/".online").unlink()
        self.assertNotEqual(evidence()["status"], "pass")


@unittest.skipUnless(os.environ.get("KIT_NATIVE_TESTS") == "1", "isolated native Compose")
class Native(unittest.TestCase):
    setUp = Project.setUp
    recipe = Project.recipe
    run_cli = Project.run_cli

    def report(self, code=0, *options):
        return json.loads(self.run_cli("--resolved", "-j", *options, lint=True, code=code))

    def test_wizard_cycle(self):
        self.recipe("""{environment: {KEY: {generate: 'hex:18'}, PORT: {default: '9400'}},
  setup: {directories: {./data: {mode: '0700', canary: .online}}}}""",
                    '\n    environment: {KEY: "${KEY:?supply}"}\n\n    volumes: ["./data:/data"]\n')
        original = self.source.read_bytes()
        self.assertIn("Generate", self.run_cli("--check", code=5))
        self.assertEqual(list(self.base.iterdir()), [self.source])
        self.run_cli("--source", "-sj", lint=True)
        self.assertFalse(self.state.parent.exists())
        self.assertIn("docker compose up -d", self.run_cli("--yes"))
        self.assertEqual(self.source.read_bytes(), original)
        saved = self.env.read_bytes()
        before = self.state.read_bytes()
        self.assertNotIn(saved.splitlines()[0].partition(b"=")[2], before)
        self.assertTrue((self.data/".online").is_file())
        for path, mode in ((self.env,0o600),(self.state,0o600),(self.state.parent,0o700)):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)
        self.run_cli("--yes")
        self.run_cli("--check")
        self.assertEqual(self.env.read_bytes(), saved)
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(self.report()["readiness"]["setup"], "complete")
        (self.data/".online").unlink()
        self.assertEqual(self.report()["readiness"]["setup"], "attention_required")
        self.run_cli("--reset", "--yes")
        self.recipe("""{setup: {directories: {"app:/data": {canary: ./.online}}}}""", '\n    volumes: ["./data:/data"]\n')
        self.assertIn("ESTABLISHED CANARY MISSING", self.run_cli("--yes", code=5))
        self.assertFalse((self.data/".online").exists())
        (self.data/".online").touch()
        self.state.unlink()
        self.assertEqual(self.report()["readiness"]["setup"], "verified")
        self.assertFalse(self.state.exists())

    def test_dependency_order(self):
        self.recipe("""{environment: {ENDPOINT: {default: 'db://$COPY'}, COPY: {default: '$KEY'},
  KEY: {generate: uuid}, PORT: {default: '8000'}}}""",
                    '\n    environment: {URL: "$ENDPOINT", LEFT: "${PORT:-a}", RIGHT: "${PORT:-b}"}\n')
        self.run_cli("--yes")
        env, progress = setup.read_project(self.args)
        self.assertEqual(env.values["ENDPOINT"], "db://"+env.values["KEY"])
        self.assertTrue({"COPY","KEY","ENDPOINT"} <= env.secrets)
        self.assertNotIn("PORT", env.values)
        self.assertEqual(progress.answers["PORT"], "default")
        self.assertNotIn(env.values["KEY"], json.dumps(self.report()))

    def test_template(self):
        (self.base/".env.example").write_text("# P=comment\nP=example\n\n# Section\nQ=example # docs\n\n# Footer\n")
        self.recipe("{environment: {P: {}, Q: {}}}")
        env, _ = setup.read_project(self.args)
        env.save({"P":"first"})
        env.save({"Q":"second"})
        self.assertEqual(self.env.read_text(), "# P=comment\nP=first\n\n# Section\nQ=second # docs\n\n# Footer\n")
        self.env.unlink()
        self.recipe(extra="    env_file: .env\n")
        self.run_cli("--yes")
        self.assertIn("# Q=example", self.env.read_text())
        self.assertNotIn("\nP=", self.env.read_text())

    def test_partial_no_drift(self):
        self.recipe("""{environment: {KEY: {generate: uuid}, PATH_PART: {required: true}},
  setup: {directories: {"app:/data": {}, ./local: {}, ./protected: {owner: "${PATH_PART}:999"}}}}""",
                    '\n    volumes: ["./${PATH_PART}/data:/data"]\n')
        self.env.write_text("KEY=\nPATH_PART=\n")
        text = self.run_cli("--yes", code=3)
        self.assertIn("incomplete", text)
        self.assertEqual(self.env.read_text(), "KEY=\nPATH_PART=\n")
        self.assertTrue((self.base/"local").is_dir())
        self.assertFalse(self.data.exists())
        self.assertFalse((self.base/"protected").exists())
        self.assertNotIn("up -d", text)
        self.assertEqual(self.report()["readiness"]["setup"], "incomplete")

    def test_bind_without_evidence(self):
        self.recipe('{setup: {directories: {"app:/data": {}}}}',
                    '\n    volumes: ["./${BASE}/data:/data"]\n')
        self.run_cli("--yes", code=3)
        self.assertFalse(self.data.exists())
        self.env.write_text("BASE=te$$st\n")
        self.run_cli("--yes")
        self.assertTrue((self.base/"te$st/data").is_dir())

    def test_profiles_and_shell(self):
        self.recipe(extra='    profiles: ["tools"]\n    build: .\n')
        output = self.run_cli("--yes", "--profile", "tools",
                              shell=dict(COMPOSE_FILE="other", COMPOSE_PROFILES="unrelated", COMPOSE_PROJECT_NAME="elsewhere"))
        self.assertIn("COMPOSE_FILE", output)
        self.assertIn("COMPOSE_PROJECT_NAME", output)
        self.assertIn("COMPOSE_PROFILES", output)
        self.assertNotIn("elsewhere", output)
        self.assertIn("-f compose.yaml --profile tools build --pull", output)

    def test_guidance(self):
        self.recipe(extra='    profiles: ["tools"]\n    pull_policy: never\n')
        output = self.run_cli("--yes")
        self.assertIn("No active services", output)
        self.assertNotIn("prerequisites satisfied", output)
        output = self.run_cli("--yes", "--profile", "tools")
        self.assertIn("Runtime inventory unavailable", output)
        self.assertIn("compose --profile tools up -d", output)
        self.assertNotIn("tools pull", output)
        self.recipe(extra='    pull_policy: never\n\n\n  db:\n    image: postgres:17\n')
        self.assertIn("compose pull db", self.run_cli("--yes"))

    def test_declaration_boundaries(self):
        self.recipe("""{setup: {directories: {./data: {owner: "$UNKNOWN"}}}}""",
                    '\n    volumes: ["./data:/data", "./other:/other"]\n')
        report = self.report(4, "--strict")
        self.assertEqual([r["message"] for r in report["findings"] if r["check"] == "missing-source"],
                         ["Missing undeclared bind source ./other."])
        self.assertTrue(any(r["check"] == "bind-available" and r["severity"] == "warning"
                            for r in report["findings"]))

    def test_review_and_native_default_idempotence(self):
        self.recipe("""{environment: {HOST: {default: localhost}, TARGET: {default: 'https://${HOST:-localhost}'}}}""",
                    '    environment: {HOST: "${HOST:-localhost}", TARGET: "$TARGET"}\n')
        self.env.write_text("EXISTING=saved\n")
        self.state.parent.mkdir()
        self.state.write_text('{"setup":{"environment":{"EXISTING":"review"}}}')
        self.run_cli("--yes")
        first = self.env.read_text()
        self.assertEqual(first, "EXISTING=saved\nTARGET=https://localhost\n")
        self.assertEqual(setup.Progress(self.base).answers, {"HOST":"default"})
        self.run_cli("--yes")
        self.assertEqual(first, self.env.read_text())

    def test_service_scope(self):
        self.recipe(extra='    env_file: ./service.env\n')
        private = self.base/"service.env"
        for content in ("HOST=localhost\nURL=http://${HOST:?required}:8080\n",
                        "URL=literal # ${HOST:?required}\n", "URL='${HOST:?}'\n"):
            private.write_text(content)
            self.assertNotIn("HOST", self.run_cli("--check"))
            self.run_cli("--yes")
            self.assertFalse(self.env.exists())
        private.write_text("URL=http://${HOST:?required}:8080\n")
        self.recipe(extra='    profiles: [test]\n    env_file: ./service.env\n')
        self.assertNotIn("HOST", self.run_cli("--check"))
        self.assertIn("HOST", self.run_cli("--check", "--profile", "test", code=5))
        self.assertFalse(self.env.exists())

    def test_service_evidence(self):
        self.recipe(extra="    env_file: ./service.env\n")
        file = self.base/"service.env"
        file.write_text("URL=${HOST:?required}\n")
        override = self.base/"compose.override.yaml"
        override.write_text("services: {app: {profiles: [tools]}}\n")
        self.run_cli("--check")
        self.run_cli("--yes")
        self.assertIn("HOST", self.run_cli("--check", "--profile", "tools", code=5))
        override.unlink()
        file.write_text("HOST=localhost\nURL=${HOST:-${OTHER:?required}}\n")
        self.run_cli("--check")
        self.recipe("{environment: {OTHER: {required: true}}}", extra="    env_file: ./service.env\n")
        self.assertIn("OTHER", self.run_cli("--check", code=5))

    def test_profile_bind(self):
        self.recipe('{environment: {OPTIONAL: {}}, setup: {directories: {"app:/data": {}}}}',
                    '    volumes: ["./${ROOT_DIR:-data}:/data"]\n  debug:\n    image: busybox\n    env_file: service.env\n')
        (self.base/"service.env").write_text("ROOT=${ROOT_DIR:?needed}\n")
        override = self.base/"compose.override.yaml"
        override.write_text("services: {debug: {profiles: [tools]}}\n")
        self.data.mkdir()
        self.run_cli("--check")
        self.assertIn("ROOT_DIR", self.run_cli("--check", "--profile", "tools", code=3))
        self.args.paths.append(override)
        env, progress = setup.read_project(self.args)
        questions = []

        def answer(var, *_):
            questions.append((var.name, var.required))
            return ("write", "custom") if var.name == "OPTIONAL" else ("default", None)

        with patch.dict(sys.modules, {"terminal":object()}), patch.object(setup, "ask", answer):
            setup.configure(env, progress)
        self.assertEqual(questions, [("OPTIONAL", False), ("ROOT_DIR", False)])
        self.run_cli("--check")

    def test_stale_inheritance(self):
        self.recipe(extra='    environment: {PORT: "${PORT:-8080}"}\n')
        self.run_cli("--yes")
        self.recipe("{environment: {PORT: {default: '9000'}}}", extra='    environment: {PORT: "$PORT"}\n')
        text = self.run_cli("--check")
        self.assertIn("0 of 1 configured", text)
        self.assertIn("Proposed deployment values · PORT", text)
        self.run_cli("--yes")
        self.assertEqual(self.env.read_text(), "PORT=9000\n")

    def test_private_default(self):
        self.recipe("""{environment: {KEY: {secret: true, default: '${INPUT:-privateMarker}'}}}""",
                    '    environment: {KEY: "${OTHER:-privateMarker}"}\n')
        env, unused = setup.read_project(self.args)
        for name in ("KEY","INPUT","OTHER"):
            self.assertNotIn("privateMarker", setup.suggest(env.variables[name], env.values)[2])

    def test_missing_model_with_storage(self):
        self.recipe("""{environment: {SMTP: {required: true}},
  setup: {directories: {"app:/data": {require_mount: true}}, files: {./data/seed: {}}}}""",
                    '    environment: {SMTP: "${SMTP:?required}"}\n    volumes: ["./data:/data"]\n')
        self.data.mkdir()
        self.assertIn("storage bind", self.run_cli("--yes", code=3))
        self.assertFalse((self.data/"seed").exists())

    def test_required_service_input(self):
        self.recipe("{environment: {CODE: {generate: uuid}}}", '    env_file: ./service.env\n')
        self.run_cli("--check", code=3)
        self.assertNotIn(self.report(3)["setup"]["status"], ("complete","verified"))
        (self.base/"service.env").write_text("CODE=already-present\nURL=${HOST:?needed}\n")
        output = self.run_cli("--yes", code=5)
        self.assertIn("HOST", output)
        self.assertFalse(self.env.exists())
        self.assertEqual((self.base/"service.env").read_text(), "CODE=already-present\nURL=${HOST:?needed}\n")

    def test_no_control_paths(self):
        self.recipe("""{environment: {CODE: {secret: true}}, setup: {directories: {"app:/data": {}}}}""",
                    '\n    volumes: ["./${CODE}/dir:/data"]\n')
        self.env.write_text("CODE=privateMarker\n")
        self.assertNotIn("privateMarker", self.run_cli("--yes", code=3))
        self.assertNotIn("privateMarker", json.dumps(self.report()))
        self.assertFalse((self.base/"privateMarker").exists())

    def test_authoring_vs_preparation(self):
        self.recipe("""{setup: {directories: {./data: {}}}}""", '\n    volumes: ["./data:/data"]\n')
        report = self.report(0, "--strict")
        self.assertEqual(report["setup"]["status"], "not_started")
        self.assertFalse(self.state.exists())
        self.recipe(extra='\n    volumes: ["./data:/data"]\n')
        report = self.report(4, "--strict")
        self.assertTrue(any(r["check"] == "missing-source" and r["suggestion"] for r in report["findings"]))
        self.run_cli("--yes")
        self.assertFalse(self.data.exists())


if __name__ == "__main__":
    unittest.main()
