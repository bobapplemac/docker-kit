# File:        tests/test_inspection.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Selection, native Compose evidence and host rendering with synthetic inputs.
# SPDX-License-Identifier: 0BSD
"""Selection, native Compose evidence and host rendering with synthetic inputs."""
import argparse
import json
import os
from pathlib import Path
import pty
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"lib"))
import config
import checks
import image_identity
import projects as inspection
import lint
import native

CMD = [ROOT/"bin/docker-kit", "lint"]
BASE = "name: demo\n\nservices:\n  demo:\n    image: nginx:1\n"
ENV = {"PATH": "/usr/bin:/bin", "TERM": "dumb"}


class Selection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stack = Path(tmp.name)
        self.path = self.stack/"compose.yaml"
        self.write(BASE)

    def write(self, data, path=None):
        path = path or self.path
        path.write_text(data)
        path.chmod(0o600)

    def report(self, *args, status=0, env=None):
        run = subprocess.run([*CMD, "-j", *args], cwd=self.stack, timeout=45, capture_output=True, env=env or ENV)
        self.assertEqual(run.stderr, b"")
        data = json.loads(run.stdout)
        self.assertEqual(run.returncode, status, run.stdout[:1500])
        self.assertEqual(data["exitCode"], status)
        return data

    def test_conventional_names(self):
        for name in inspection.BASES:
            self.path.rename(self.stack/name)
            data = self.report("--source", ".")
            self.assertEqual(data["summary"]["warnings"], int(name != "compose.yaml"))
            (self.stack/name).rename(self.path)
        self.write(BASE, self.stack/"compose.yml")
        self.assertEqual(self.report(status=2)["findings"][0]["check"], "selection")
        self.report("--source", "compose.yml")
        self.report("--source", "./missing", status=2)

    def test_tty_selection(self):
        self.write(BASE, self.stack/"docker-compose.yaml")
        master, slave = pty.openpty()
        try:
            os.write(master, b"2\n")
            with subprocess.Popen([*CMD, "--source", "."], cwd=self.stack, env=ENV,
                                  stdin=slave, stdout=slave, stderr=slave) as proc:
                self.assertEqual(proc.wait(timeout=10), 0)
                self.assertIn(b"FMT-01", os.read(master, 4096))
        finally:
            os.close(slave)
            os.close(master)

    def test_no_fallback(self):
        self.write("name: [")
        self.assertEqual(self.report(status=1)["coverage"]["source"], "blocked")
        self.path.unlink()
        self.path.symlink_to("missing")
        self.assertEqual(self.report(status=2)["findings"][0]["check"], "read")
        for args in [("--source", "--runtime"), ("--host", "."), ("--source", "--for", "monitor")]:
            run = subprocess.run([*CMD, *args], cwd=self.stack, capture_output=True, timeout=5)
            self.assertEqual((run.returncode, run.stdout), (2, b""))

    def test_checkouts(self):
        self.write("raise SystemExit(42)", self.stack/"native.py")
        self.write("raise SystemExit(43)", self.stack/"yaml.py")
        self.write("TOKEN=hidden", self.stack/".env")
        before = sorted(self.stack.iterdir())
        data = self.report("--source", env=dict(ENV, PYTHONPATH=str(self.stack)))
        self.assertEqual(data["coverage"]["native"], "not_requested")
        self.assertNotIn("hidden", json.dumps(data))
        self.assertEqual(before, sorted(self.stack.iterdir()))

    def test_configuration(self):
        for bad in (".", "/", "//srv", "/a/../b", "/etc", "/run/dir", "/tmp", "/dev", "/var/lib/docker"):
            with self.assertRaises(ValueError):
                config.validate_root(bad)
        with patch.object(config, "HOST", self.path), patch.object(config, "LEGACY", self.stack/"old"):
            for value in ("# empty", "", "monitor: {}"):
                self.write(value)
                with patch.object(config, "read", return_value=({}, False)):
                    self.assertEqual(config.load()["stack_root"], "/opt")
            for value in ({"typo": 1}, {"monitor": "secret"}, {"monitor": {"bad": 1}}):
                with patch.object(config, "read", return_value=(value, False)):
                    with self.assertRaises(ValueError):
                        config.load()

    def test_inventory(self):
        root = self.stack/"configured"
        path = root/"demo"
        path.mkdir(parents=True, mode=0o700)
        self.write(BASE, path/"compose.yaml")
        args = argparse.Namespace(file="demo", host=False, stage="source", format="json")
        with patch.object(inspection, "host_root", return_value=root):
            self.assertEqual(inspection.select(args)[1], path/"compose.yaml")
            args.file = "./demo"
            self.assertEqual(inspection.select(args)[1], Path.cwd()/"demo")
        item = {"Name": "/helper", "Config": {"Labels": {}}, "HostConfig": {"RestartPolicy": {"Name": "no"}}}
        args = argparse.Namespace(file=None, host=True, stage="runtime", format="json", operation=None,
                                  override=[], profile=[], env_file=None, project=None,
                                  waive=False, unwaive=False, waivers=False, no_waivers=False,
                                  redact=True, strict=False, verbose=False, plain=True)
        with patch.object(native, "inventory", return_value=[item]), patch.object(
                native, "resolve", side_effect=native.Failure("trust", "Unsafe input.", "unknown")):
            data, text = inspection.host_report(root, args, lint.source_report, lint.terminal, lint.identifier)
        self.assertEqual(data["unmanaged"][0]["name"], "helper")
        self.assertIn("Host Inspection", text)
        self.assertIn("1 stack · 1 container", text)
        self.assertEqual(data["exitCode"], 3)

    def test_source_directory_identity(self):
        args = argparse.Namespace(file=None, host=True, stage="source", format="json", operation=None,
                                  override=[], profile=[], env_file=None, project=None,
                                  waive=False, unwaive=False, waivers=False, no_waivers=False,
                                  redact=True, strict=False, verbose=False, plain=True)
        root = self.stack/"managed"
        (root/"other").mkdir(parents=True)
        self.write(BASE, root/"other"/"compose.yaml")
        with patch.dict(os.environ, COLUMNS="45"):
            data, text = inspection.host_report(root, args, lint.source_report, lint.terminal,
                                                lint.identifier)
        self.assertIn("Stack / Health", text)
        self.assertIn("directory-name", [f["check"] for f in data["stacks"][0]["findings"]])

    def test_drift_is_not_a_count_of_blockers(self):
        data = {"scope": {"files": ["compose.yaml"]}, "findings": [
            {"check": "runtime-type", "result": "deviation"},
            {"check": "runtime-bind", "result": "unknown"},
            {"check": "runtime-extra", "result": "deviation"}]}
        inspection.deployed(lint.Review(argparse.Namespace(file="compose.yaml")), data, {"services": {}}, {"services": {}}, [])
        self.assertEqual(data["runtime"]["changes"], ["runtime-extra"])

    def test_drift_evidence(self):
        args = argparse.Namespace(file=str(self.path), plain=True, verbose=False, strict=False,
                                  operation=None, redact=True, project=None)
        review, data = lint.source_report(args)
        data["scope"]["stage"] = "installed"
        data["readiness"] = dict.fromkeys(inspection.OPERATIONS, "ready")
        full = {"services": {"demo": {"restart": "always", "network_mode": "none", "image": "demo:1"}}}
        item = {"Name": "/demo", "Config": {"Labels": {"com.docker.compose.service": "demo"},
                "Image": "demo:ghp_0123456789abcdef"}, "State": {"Status": "running"},
                "HostConfig": {"RestartPolicy": {"Name": "no"}, "NetworkMode": "none"}}
        with patch.object(native, "run", side_effect=PermissionError):
            inspection.deployed(review, data, full, full, [item])
        inspection.summarize(data, args)
        text = lint.terminal(review, data)
        self.assertIn("Expected   always", text)
        self.assertIn("Observed   no", text)
        self.assertIn("ghp_", text + json.dumps(data))  # Undeclared image tag, no guessing.
        self.assertIn(data["readiness"]["backup"], ("ready", "ready_with_limitations"))
        self.assertEqual(data["runtime"]["differenceCount"], 2)

    def test_optional_health_waivers(self):
        self.enterContext(patch.object(image_identity.Lookup, "read", return_value={
            "Id":"sha256:"+"b"*64, "Os":"linux", "Architecture":"amd64"}))
        root = self.stack
        directory = root/"demo"
        directory.mkdir()
        path = directory/"compose.yaml"
        local = directory/".docker-kit/config.yaml"
        local.parent.mkdir(mode=0o700)
        self.write(BASE, path)
        args = argparse.Namespace(file=None, host=True, stage="runtime", format="text", operation=None,
                                  override=[], profile=[], env_file=None, project=None,
                                  waive=False, unwaive=False, waivers=False, no_waivers=False,
                                  redact=True, strict=True, verbose=False, plain=True)
        labels = {checks.PREFIX + k: v for k, v in {
            "service": "demo", "project": "demo", "container-number": "1",
            "project.working_dir": str(directory), "project.config_files": str(path)}.items()}
        item = dict(Id="a"*64, Image="sha256:"+"b"*64, Name="/demo-demo-1", Platform="linux",
                    State=dict(Status="running", Running=True, Pid=123, StartedAt="2026-12-30T00:00:00Z"),
                    Config=dict(Labels=labels, Image="nginx:1", Hostname="a"*12, Cmd=None, Entrypoint=None), ImageConfig={"Env": []},
                    HostConfig=dict(NetworkMode="none", IpcMode="private", PidMode="", AutoRemove=False,
                                    RestartPolicy={"Name": "no"}), Mounts=[])
        spec = {"image": "nginx:1", "network_mode": "none"}
        full = {"name": "demo", "services": {"demo": spec}}

        def inspect(code, indicator, active=full):
            with patch.object(native, "inventory", return_value=[item]), patch.object(
                    native, "resolve", return_value=(full, active, [], False)), patch.object(
                    checks, "host_profile", return_value="regular"):
                host, text = inspection.host_report(root, args, lint.source_report, lint.terminal, lint.identifier)
            data = host["stacks"][0]
            self.assertEqual((host["exitCode"], data["exitCode"]), (code, code), text)
            self.assertIn(indicator, text)
            return data, text

        baseline, _ = inspect(4, "Running !")
        for selector in ("HEALTH-01", "HEALTH-01@demo", "HEALTH-01/healthcheck", "HEALTH-01/healthcheck@demo"):
            self.write(f"lint: {{waivers: {{{selector}: true}}}}", local)
            data, text = inspect(0, "1 waived")
            self.assertNotIn("Running !", text)
            self.assertEqual(data["summary"]["warnings"], 0)
            self.assertEqual(data["summary"]["waived"], 1)
            self.assertEqual(next(f["waiver"] for f in data["findings"] if f["check"] == "healthcheck")["selector"], selector)
            for key in ("prerequisites", "readiness", "runtime"):
                self.assertEqual(data[key], baseline[key])
        args.no_waivers = True
        inspect(4, "Running !")
        args.no_waivers = False
        self.write(BASE.replace("services:", "x-docker-kit: {lint: {waivers: {HEALTH-01: true}}}\n\nservices:"), path)
        self.write("lint: {waivers: {HEALTH-01@demo: false}}", local)
        inspect(4, "Running !")
        local.unlink()
        args.verbose = True
        data, text = inspect(0, "Waived findings")
        self.assertIn("HEALTH-01/healthcheck@demo", text)
        incomplete, _ = inspect(3, "Active profile evidence is unavailable.", active=None)
        self.assertEqual(incomplete["readiness"]["monitor"], "unknown")
        self.assertEqual(incomplete["summary"]["waived"], 1)
        self.assertEqual(next(f["waiver"] for f in data["findings"] if f["check"] == "healthcheck")["origin"]["source"], "recipe")
        item["State"]["Health"] = {"Status": "unhealthy"}
        inspect(4, "Unhealthy !")
        item["State"] = {"Status": "exited", "ExitCode": 2, "Pid": 0, "Running": False}
        failed, _ = inspect(4, "Failed !")
        self.assertEqual([(f["check"], f["disposition"]) for f in failed["findings"] if f["rule"] == "HEALTH-01"],
                         [("state", "active"), ("healthcheck", "waived")])
        item["State"] = {"Status": "restarting"}
        self.assertEqual(inspect(4, "Starting")[0]["readiness"]["backup"], "blocked")
        spec["healthcheck"] = {"disable": True}
        full["services"]["client"] = {"depends_on": {"demo": {"condition": "service_healthy"}}}
        required, _ = inspect(1, "dependency-health")
        self.assertTrue(any(f["check"] == "healthcheck" and f["result"] == "info"
                            for f in required["findings"]))
        self.assertTrue(all(f["disposition"] == "active" for f in required["findings"]))

    def test_readiness_matrix(self):
        self.enterContext(patch.object(image_identity.Lookup, "read", return_value={
            "Id":"sha256:"+"b"*64, "Os":"linux", "Architecture":"amd64"}))
        root = self.stack
        directory = root/"demo"
        directory.mkdir()
        path = directory/"compose.yaml"
        self.write(BASE, path)
        args = argparse.Namespace(file="demo", host=False, stage="runtime", format="text", operation="backup",
                                  override=[], profile=[], env_file=None, project=None,
                                  waive=False, unwaive=False, waivers=False, no_waivers=False,
                                  redact=True, strict=False, verbose=True, plain=True)
        labels = {checks.PREFIX + k: v for k, v in {
            "service": "demo", "project": "demo", "container-number": "1",
            "project.working_dir": str(directory), "project.config_files": str(path)}.items()}
        item = dict(Id="a"*64, Image="sha256:"+"b"*64, ImageInfo={"Id":"sha256:"+"b"*64},
                    Name="/demo-demo-1", Platform="linux",
                    State=dict(Status="running", Running=True, Pid=123, StartedAt="2026-12-30T00:00:00Z",
                               Health={"Status": "healthy"}),
                    Config=dict(Labels=labels, Image="nginx:1", Hostname="a"*12, Cmd=["private"], Entrypoint=None),
                    HostConfig=dict(NetworkMode="none", IpcMode="private", PidMode="", AutoRemove=False,
                                    RestartPolicy={"Name": "no"}), Mounts=[])
        spec = {"image": "nginx:1", "network_mode": "none"}
        full = {"name": "demo", "services": {"demo": spec}}

        def run(expected, code=0):
            with patch.object(native, "inventory", return_value=[item]), patch.object(
                    native, "resolve", return_value=(full, full, [], False)), patch.object(
                    checks, "host_profile", return_value="regular"), patch.object(inspection, "host_root", return_value=root):
                data, text = inspection.inspect_request(argparse.Namespace(**vars(args)), lint.source_report,
                                                        lint.terminal, lint.identifier)
            self.assertEqual(data["exitCode"], code, text)
            self.assertEqual(data["readiness"]["backup"], expected, text)
            self.assertNotIn("private", text + json.dumps(data))
            return data, text

        data, text = run("ready_with_limitations")
        self.assertEqual(data["readiness"]["monitor"], "ready")
        self.assertEqual(data["readiness"]["restore"], "ready")
        self.assertIn("! Ready with limitations", text)
        self.assertIn("✓ 1 healthy container", text)
        self.assertNotIn("No configuration drift", text)
        self.assertEqual({r["check"] for r in data["limitations"]}, {"command", "entrypoint", "environment"})
        for gap in data["limitations"]:
            self.assertEqual(gap["container"], "demo-demo-1")
            self.assertEqual(gap["operations"], ["backup"])
            self.assertIn(gap["reason"], text)
        args.verbose = False
        self.assertEqual(data, run("ready_with_limitations")[0])
        for width in ("48", "120"):
            host_args = argparse.Namespace(**dict(vars(args), file=None, host=True))
            with patch.object(native, "inventory", return_value=[item]), patch.object(
                    native, "resolve", return_value=(full, full, [], False)), patch.object(
                    checks, "host_profile", return_value="regular"), patch.dict(os.environ, COLUMNS=width):
                report, overview = inspection.host_report(root, host_args, lint.source_report, lint.terminal, lint.identifier)
            self.assertIn("Healthy", overview)
            self.assertNotIn("Healthy?", overview)
            self.assertIn("! Limited", overview)
            self.assertIn("Run docker-kit lint <stack>", overview)
            self.assertIn("Backup  Restore" if width == "120" else "B R M", overview)
            self.assertEqual(report["exitCode"], 0)
            self.assertEqual(report["stacks"][0]["limitations"], data["limitations"])
        replica = dict(item, Name="/demo-demo-2", Id="b"*64,
                       Config=dict(item["Config"], Hostname="b"*12,
                                   Labels={**labels, checks.PREFIX+"container-number": "2"}))
        with patch.object(native, "inventory", return_value=[item, replica]), patch.object(
                native, "resolve", return_value=(full, full, [], False)), patch.object(
                checks, "host_profile", return_value="regular"):
            report, overview = inspection.host_report(root, host_args, lint.source_report, lint.terminal, lint.identifier)
        self.assertIn("Compose may remove extra replicas.", overview)
        self.assertEqual(report["exitCode"], 0)
        args.strict = True
        run("ready_with_limitations")
        self.write(BASE.replace("nginx:1", "nginx"), path)
        run("ready_with_limitations", 4)
        spec["restart"] = "always"
        mixed, text = run("ready_with_limitations", 4)
        self.assertTrue(mixed["limitations"])
        self.assertEqual(text.count("Restart policy differs."), 1)
        self.assertLess(text.index("Standards"), text.index("Configuration drift"))
        self.assertNotIn("✗ Blocked", text)
        item["State"]["Status"] = "paused"
        run("blocked", 5)
        item["State"]["Status"] = "running"
        self.assertEqual(mixed["summary"]["warnings"], 2)
        del spec["restart"]
        item["Config"]["Healthcheck"] = {"Test": ["CMD", "true"]}
        item["ImageConfig"] = {"Cmd": ["private"], "Healthcheck": item["Config"]["Healthcheck"]}
        self.write(BASE, path)
        self.assertIn("✓ No configuration drift", run("ready")[1])
        del item["Mounts"]
        run("unknown", 3)
        args.file = str(self.path)
        run("not_applicable", 3)

    def test_precedence(self):
        args = argparse.Namespace(operation="backup", strict=True)
        data = dict(readiness={"backup": "blocked"}, findings=[], summary={})
        for result, code in (("deviation", 5), ("unknown", 3), ("invalid", 1), ("failed", 2)):
            inspection.note(data, "check", "Test", result=result)
            inspection.summarize(data, args)
            self.assertEqual(data["exitCode"], code)
            self.assertEqual(data["readiness"]["backup"], "blocked")

    def test_duplicate_container_inventory(self):
        with patch.object(native,"run",return_value=((b"a"*64+b"\n")*2,b"")) as call:
            self.assertRaises(native.Failure, native.inventory)
            call.assert_called_once()

    def test_partial_image_batch(self):
        rows = [{"Image": "sha256:"+letter*64} for letter in "ab"]
        found = [{"Id": rows[0]["Image"], "Os":"linux", "Architecture":"amd64", "Config": {"Cmd": ["default"]}}]
        with patch.object(native, "run", return_value=(json.dumps(found).encode(), b"missing")):
            native.attach_images(rows)
        self.assertEqual(rows[0]["ImageConfig"]["Cmd"], ["default"])
        self.assertNotIn("ImageConfig", rows[1])

    def test_input_change_at_publication(self):
        import io
        self.write(BASE + "    env_file: ./service.env\n")
        for name in (".env", "service.env", "compose.yaml", "compose.override.yaml", "docker-compose.yml"):
            with self.subTest(name=name):
                path = self.stack/name
                before = path.read_bytes() if path.exists() else None
                def flip(*args, **kwargs):
                    self.write("changed", path)
                    return b"nginx:1\n", b""
                out = io.BytesIO()
                with patch.object(native, "run", side_effect=flip), patch.object(sys, "stdout", argparse.Namespace(buffer=out)):
                    with self.assertRaises(native.Failure):
                        native.operation("images", self.stack, self.stack)
                self.assertEqual(out.getvalue(), b"")
                if before is None:
                    path.unlink()
                else:
                    path.write_bytes(before)

    def test_cleanup_selection_after_engine_lookup(self):
        import io
        root = self.stack/"stacks"
        base = root/"demo"
        base.mkdir(parents=True, mode=0o700)
        self.write(BASE,base/"compose.yaml")
        self.write("IMAGE=old:1",base/".env")
        with patch.object(native,"run",return_value=(b"old:1\n",b"")), patch.object(
                sys,"stdout",argparse.Namespace(buffer=io.BytesIO())):
            native.operation("images",base,self.stack)
        native.recheck_images(root,self.stack)
        self.assertNotIn("old:1",(self.stack/"inputs").read_text())
        self.write("IMAGE=new:1",base/".env")
        self.assertRaises(native.Failure,native.recheck_images,root,self.stack)
        self.write("IMAGE=old:1",base/".env")
        (root/".added").mkdir()
        self.write(BASE,root/".added/compose.yaml")
        self.assertRaises(native.Failure,native.recheck_images,root,self.stack)

    def test_optional_profile_inputs(self):
        active = {"name":"demo","services":{"app":{"image":"nginx:1"}}}
        full = {"name":"demo","services":dict(active["services"], other=dict(profiles=["extra"], env_file=["inactive.env"]))}
        args = argparse.Namespace(file=self.path, profile=[], env_file=None, project=None)
        args.plain, args.strict, args.redact, args.format, args.verbose = True,False,True,"text",False
        self.write(BASE+"    env_file: inactive.env\n")
        review, _ = lint.source_report(args)
        for cause in (native.Failure("inputs","Missing file.","unknown"), ValueError("private"), PermissionError()):
            with patch.object(native, "render", side_effect=[(full,False),(active,False),cause]):
                _, selected, notices, _ = native.resolve([review],args)
            self.assertIs(selected,active)
            self.assertEqual(notices[0][0],"profile-inputs")
            self.assertNotIn("private",str(notices))

    def test_control_variables(self):
        for key in ("DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT", "COMPOSE_FILE",
                    "COMPOSE_ENV_FILES", "LD_PRELOAD", "PYTHONPATH", "PATH"):
            self.write(f"export {key}=untrusted\n", self.stack/".env")
            data = self.report("--resolved", status=3)
            self.assertIn("inputs", [row["check"] for row in data["findings"]])
            self.assertNotIn("untrusted", json.dumps(data))

    def test_unsafe_references(self):
        for key in ("extends: https://example.invalid/bad", "provider: {type: custom}", "env_file: /etc/passwd"):
            self.write(BASE+"    "+key+"\n")
            data = self.report("--resolved", status=3)
            self.assertEqual(data["coverage"]["native"], "partial")
        self.write(BASE+"\ninclude: [https://example.invalid/x]\n")
        self.report("--resolved", status=3)

    @unittest.skipUnless(os.getenv("KIT_NATIVE_TESTS") == "1", "opt in to isolated native CLI")
    def test_portable_examples(self):
        for recipe in sorted((ROOT/"standards/examples").glob("*/compose.yaml")):
            with self.subTest(recipe=recipe.parent.name):
                self.write(recipe.read_text())
                self.write("POSTGRES_PASSWORD=synthetic-only-example\n"
                           "MINIFLUX_PASSWORD=synthetic-only-example\nDOCKER_HOSTNAME=demo\n", self.stack/".env")
                data = self.report("--resolved")
                self.assertEqual(data["coverage"]["native"], "complete")
                self.assertNotIn("synthetic-only-example", json.dumps(data))

    @unittest.skipUnless(os.getenv("KIT_NATIVE_TESTS") == "1", "opt in to isolated native CLI")
    def test_native(self):
        self.write(BASE + "    hostname: ${DOCKER_HOSTNAME}-demo\n\n    environment:\n"
                   '      EXAMPLE: "${DOCKER_APP}"\n      TZ: "${TZ}"\n')
        self.write("DOCKER_HOSTNAME=example\nDOCKER_APP=private-sample\nTZ=UTC\n", self.stack/".env")
        data = self.report("--resolved", env=dict(ENV, DOCKER_HOSTNAME="ambient"))
        self.assertIn("ambient", [f["check"] for f in data["findings"]])
        self.assertNotIn("private-sample", json.dumps(data))
        (self.stack/".env").unlink()
        self.write(BASE.replace("nginx:1", "nginx:${TAG:?private-marker}"))
        data = self.report("--resolved", status=3)
        self.assertNotIn("private-marker", json.dumps(data))
        self.write("TAG=local\n", self.stack/".env")
        data = self.report("--resolved", env=dict(ENV, TAG="changed", DATABASE_PASSWORD="canary"))
        self.assertIn("ambient", [f["check"] for f in data["findings"]])
        self.assertNotIn("canary", json.dumps(data))
        self.assertEqual(data["scope"]["environment"], "local")
        self.write("TAG=other\n", self.stack/"other.env")
        self.assertEqual(self.report("--resolved", "--env-file", "other.env")["scope"]["environment"], "explicit")
        self.write(BASE+"\n    env_file: missing.env\n")
        result = self.report("--resolved", status=3)
        self.assertIn("input-available", [f["check"] for f in result["findings"]])
        self.assertIn("active-services", [f["check"] for f in result["findings"]])
        self.write(BASE.replace("    image:", "    profiles: [demo]\n    image:"))
        self.report("--resolved", "--profile", "demo", "--profile", "extra")
        self.write("name: changed\n", self.stack/"compose.override.yaml")
        data = self.report("--resolved", "--profile", "*")
        self.assertEqual(data["scope"]["effectiveProject"], "changed")
        self.assertEqual(data["scope"]["files"], ["compose.yaml","compose.override.yaml"])
        self.write("name: explicit\n", self.stack/"dev.yaml")
        result = self.report("--resolved", "--override", "dev.yaml", "--profile", "demo")
        self.assertEqual(result["scope"]["effectiveProject"], "explicit")
        self.write("name: [\n", self.stack/"dev.yaml")
        self.report("--resolved", "--override", "dev.yaml", status=1)


if __name__ == "__main__":
    unittest.main()
