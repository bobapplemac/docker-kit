# File:        tests/test_checks.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Private checks with real local files, no Docker or host settings.
# SPDX-License-Identifier: 0BSD
"""Private checks with real local files, no Docker or host settings."""
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import checks
import live_storage
import settings


class Inspection(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "configured" / "workshop"
        self.root.mkdir(parents=True)
        self.root.chmod(0o700)
        self.data = self.root / "data"
        self.data.mkdir()
        self.spec = {"volumes": [{"type": "bind", "source": str(self.data), "target": "/app"}]}
        self.model = {"name": "workshop", "services": {"workshop-db": self.spec},
                      "x-docker-kit": {"ignore": True, "waivers": [{"rule": "STOR-01"}]}}
        self.labels = {checks.PREFIX + k: v for k, v in {
            "service": "workshop-db", "project": "workshop", "project.working_dir": str(self.root),
            "project.config_files": str(self.root / "compose.yaml")}.items()}
        self.mount = {"Type": "bind", "Source": str(self.data), "Destination": "/app", "RW": True}
        self.inventory = [{"State": dict(Status="exited", Running=False, Pid=0),
                           "Config": {"Labels": self.labels}, "Mounts": [self.mount]}]

    def inspect(self, **options):
        return checks.inspect(self.model, "workshop", self.root, self.inventory,
                              active_model=self.model, preferences=settings.Settings(), **options)

    def failure(self, check, blocked=("backup", "restore"), **options):
        rows = self.inspect(**options)
        failures = {row["check"] for row in rows if row["status"] == "fail"}
        self.assertIn(check, failures)
        states = checks.readiness(rows)
        for op in checks.OPERATIONS:
            self.assertEqual(states[op], "blocked" if op in blocked else "ready", rows)

    def test_unknown(self):
        self.assertEqual(set(checks.readiness(self.inspect()).values()), {"ready"})
        self.assertEqual(set(checks.readiness(checks.inspect(None, "workshop", self.root)).values()), {"unknown"})
        self.assertEqual(set(checks.readiness(checks.inspect(self.model, "workshop", self.root)).values()), {"unknown"})
        self.assertEqual(checks.readiness(checks.inspect(self.model, "workshop", self.root, preferences=settings.Settings())),
                         {"backup": "unknown", "restore": "ready", "monitor": "unknown"})
        self.inventory[0].pop("Mounts")
        self.assertEqual(checks.readiness(self.inspect())["backup"], "unknown")
        self.spec["volumes"] = [{"type": "bind"}]
        self.assertEqual(checks.readiness(self.inspect())["restore"], "unknown")

    def test_incomplete_mounts(self):
        for data in ({"volumes": {}}, {"volumes": [{"type": "bind", "source": str(self.data)}]},
                     {"secrets": [{}]}):
            self.spec.clear()
            self.spec.update(data)
            self.inventory.clear()
            self.assertEqual(checks.readiness(self.inspect())["backup"], "unknown")

    def test_no_waiver_or_filter_bypass(self):
        self.spec["volumes"].append({"type": "volume", "target": "/db"})
        self.failure("mount-type")
        self.spec["volumes"].pop()
        self.spec["volumes_from"] = ["other"]
        self.failure("volumes-from")
        self.spec.pop("volumes_from")
        self.model["name"] = "different"
        self.failure("project", checks.OPERATIONS)
        self.model["services"] = {}
        self.failure("services", checks.OPERATIONS)

    def test_paths(self):
        self.spec["env_file"] = [{"path": "missing", "required": False}]
        self.spec["restart"] = "always"
        self.assertEqual(checks.readiness(self.inspect())["monitor"], "ready")
        self.spec["env_file"].append({"path": "missing"})
        self.failure("input-available")
        del self.spec["env_file"]
        for kind in ("configs", "secrets"):
            self.model[kind] = {"one": {"file": "/etc/localtime"}}
            self.failure("input-location")
        del self.model["configs"], self.model["secrets"]
        self.data.rmdir()
        self.failure("bind-available")
        self.data.symlink_to(self.base)
        self.failure("external-link", ())
        self.spec["volumes"][0]["source"] = str(self.base)
        self.mount["Source"] = str(self.base)
        self.failure("external-bind", ())
        self.spec["volumes"][0]["source"] = str(self.base/"absent")
        self.failure("bind-available")

    def test_active(self):
        self.spec["scale"] = -1
        self.failure("active-services", ("monitor",))
        self.spec["scale"] = 1
        self.failure("networkless", ("restore",), networkless=True)
        self.spec["network_mode"] = "none"
        self.assertEqual(checks.readiness(self.inspect(networkless=True))["restore"], "ready")

    def test_networkless(self):
        for case in ({"network_mode": "service:proxy"}, {"networks": {"db": {}}},
                     {"ports": [{"target": 80}]}, {"links": ["worker"]}, {"external_links": ["app"]}):
            with self.subTest(case=case):
                self.spec.clear()
                self.inventory.clear()
                self.spec.update({"network_mode": "host"}, **case)
                self.failure("networkless", ("restore",), networkless=True)
        self.spec.clear()
        self.spec.update(network_mode="none", build={"context": "."})
        for build in (".", {"context": "."}, {"network": "private"}):
            self.spec["build"] = build
            self.failure("networkless-build", (), networkless=True)
            self.assertFalse(any(row["status"] == "fail" for row in self.inspect()))
        for mode in ("host", "none"):
            self.spec["build"] = {"network": mode}
            self.assertFalse(any(row["status"] == "fail" for row in self.inspect(networkless=True)))
        self.model["services"]["sidecar"] = {}
        rows = self.inspect(networkless=None)
        self.assertEqual(checks.readiness(rows)["restore"], "unknown")
        self.assertEqual([r["status"] for r in rows if r["check"] == "networkless"], ["unknown"])

    def test_state_and_config_mounts(self):
        self.inventory[0]["State"]["Status"] = "paused"
        self.failure("runtime-state", ("backup",))
        self.inventory[0]["State"]["Status"] = "exited"
        self.model["configs"] = {"sample": {"file": str(self.data)}}
        self.spec["configs"] = [{"source": "sample", "target": "/config"}]
        mount = dict(Type="bind", Source="/etc", Destination="/config", RW=True)
        self.inventory[0]["Mounts"].append(mount)
        self.failure("runtime-bind", ("backup",))
        mount.update(Source=str(self.data), RW=False)
        self.assertEqual(checks.readiness(self.inspect())["backup"], "ready")

    def test_runtime(self):
        self.labels[checks.PREFIX + "project.config_files"] = "/elsewhere"
        self.failure("runtime-path", ("backup",))
        self.labels[checks.PREFIX + "project.config_files"] = str(self.root / "compose.yaml")
        self.mount["RW"] = False
        self.failure("runtime-bind", ("backup",))
        self.mount["RW"] = True
        self.mount["Destination"] = "/other"
        self.failure("runtime-extra", ("backup",))
        self.mount["Source"] = str(self.base)
        self.failure("runtime-bind", ("backup",))
        self.mount["Source"] = str(self.root / "missing")
        self.failure("runtime-available", ("backup",))
        self.mount["Type"] = "volume"
        self.failure("runtime-type", ("backup",))
        self.labels[checks.PREFIX + "service"] = "old"
        self.failure("runtime-service", ("backup",))

    def test_shared_dns(self):
        self.model["networks"] = {"shared": {"external": True, "name": "docker-internal"}}
        link = {"aliases": ["workshop-workshop-db.docker.internal"]}
        self.spec["networks"] = {"shared": link, "private": None}
        self.failure("shared-alias", ())
        for name in ("workshop-db", "workshop"):
            link["aliases"] = [name + ".docker.internal"]
            self.assertFalse(any(r["status"] == "fail" for r in self.inspect()))
        self.assertEqual(checks.qualified("workshop", "db"), "workshop-db")

    def test_backup_identifiers(self):
        state = settings.Settings()
        state.private_fields.add("configs")
        rows = checks.inspect(self.model, "workshop", self.root, self.inventory,
                              active_model=self.model, preferences=state)
        self.assertEqual(checks.readiness(rows), {"backup":"blocked", "restore":"ready", "monitor":"ready"})
        self.assertIn("backup-identifiers", [r["check"] for r in rows if r["status"] == "fail"])

    def test_unavailable_live_proof_and_restart(self):
        row = self.inventory[0]
        row.update(Id="a"*64, State=dict(Status="running", Running=True, Pid=123, StartedAt="one"),
                   Platform="linux", HostConfig=dict(AutoRemove=False, NetworkMode="none", IpcMode="", PidMode=""))

        def replace(_row, layout, **kwargs):
            layout.live["first"] = ()
            self.data.rename(self.root/"old")
            self.data.mkdir()

        def expire(*args, **kwargs):
            signal.raise_signal(signal.SIGALRM)

        for failure in (PermissionError, ProcessLookupError, KeyError, expire, replace):
            with patch.object(live_storage, "verify", side_effect=failure):
                for cold in (True, False):
                    self.assertEqual(checks.readiness(self.inspect(cold=cold))["backup"], "unknown")
        with patch.object(live_storage, "verify", side_effect=live_storage.Mismatch("File changed.")):
            self.failure("live-storage", ("backup",))
        with patch.object(live_storage, "verify"):
            for key in ("PidMode", "NetworkMode", "IpcMode"):
                row["HostConfig"][key] = "container:" + "b"*64
                self.failure("cold-restart", ("backup",))
                self.assertEqual(checks.readiness(self.inspect(cold=False))["backup"], "ready")
                row["HostConfig"][key] = ""
            for timeout in (-1, 241, False):
                row["Config"]["StopTimeout"] = timeout
                self.failure("cold-restart", ("backup",))
            row["Config"]["StopTimeout"] = 10
            row["State"]["Pid"] = 0
            self.assertEqual(checks.readiness(self.inspect())["backup"], "unknown")

    def test_namespace_owners(self):
        a, b = "a"*64, "b"*64
        def member(key, mode):
            return dict(Id=key, State=dict(Status="running"), Config={}, Platform="linux",
                        HostConfig=dict(AutoRemove=False, NetworkMode=mode, IpcMode="", PidMode=""))
        rows = [member(a, "container:"+b), member(b, "none")]
        self.assertEqual(checks.restart_order(rows), ({a:{b}, b:set()}, [[b], [a]]))
        rows[1]["HostConfig"]["PidMode"] = "container:"+a
        with self.assertRaisesRegex(ValueError, "circular"):
            checks.restart_order(rows)
        rows[1]["State"]["Status"] = "exited"
        with self.assertRaisesRegex(ValueError, "namespace owner"):
            checks.restart_order(rows)
        self.assertEqual(checks.qualified("workshop", "workshop"), "workshop")
        self.assertEqual(checks.qualified("workshop", "workshop2"), "workshop-workshop2")

    def test_missing_result(self):
        rows = [r for r in self.inspect() if r["check"] != "mount-type"]
        self.assertEqual(checks.readiness(rows), {"backup": "unknown", "restore": "unknown", "monitor": "ready"})

    def test_catalog_mismatch(self):
        catalog = json.loads((ROOT / "standards/rules.json").read_bytes())
        catalog["inspection"]["mount-type"]["required_by"] = []
        with self.assertRaises(ValueError):
            self.inspect(catalog=catalog)

    def test_private_consumers(self):
        model = self.base / "model"
        runtime = self.base / "runtime"
        runtime.write_text(json.dumps(self.inventory))
        final = self.base / "restored" / "workshop"

        final.parent.mkdir()

        def gate(phase, *extra):
            model.write_text(json.dumps(self.model))
            return subprocess.run([sys.executable, "-I", "-B", ROOT / "lib/checks.py", phase,
                                   "workshop", self.root, model, *extra], capture_output=True, timeout=5)

        self.assertNotEqual(gate("backup", runtime).returncode, 0)
        (self.root/"compose.yaml").write_text("name: workshop\nservices: {}\n")
        (self.root/"compose.yaml").chmod(0o600)
        self.assertEqual(gate("backup", runtime).returncode, 0)
        runtime.write_text("{}")
        self.assertNotEqual(gate("backup", runtime).returncode, 0)
        self.spec["volumes"][0]["source"] = str(final / "link")
        (self.root / "link").symlink_to(final / "data")
        self.assertEqual(gate("restore-start", final, "regular").returncode, 0)
        self.data.rmdir()
        self.assertEqual(gate("restore-stage", final).returncode, 0)
        self.assertNotEqual(gate("restore-start", final, "regular").returncode, 0)
        self.assertEqual(gate("monitor", self.base / "counts").returncode, 0)
        self.spec["volumes"][0]["source"] = "/srv/outside"
        self.assertEqual(gate("restore-stage", final).returncode, 0)
        self.assertNotEqual(gate("restore-start", final, "regular").returncode, 0)
        self.spec["volumes"][0]["source"] = "/supersecret"
        result = gate("restore-start", final, "regular")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b"supersecret", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
