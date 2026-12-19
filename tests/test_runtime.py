# File:        tests/test_runtime.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Runtime evidence using project-filtered Docker inspect fixtures.
# SPDX-License-Identifier: 0BSD
"""Runtime evidence using project-filtered Docker inspect fixtures."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"lib"))
import runtime


def container(service="app", status="running", health="healthy", code=0):
    state = dict(Status=status, Running=status == "running", ExitCode=code)
    config = dict(Labels={runtime.PREFIX + "service": service}, Image="local:1", Env=["PATH=/bin"])
    if health:
        state["Health"] = {"Status": health}
        config["Healthcheck"] = {"Test": ["CMD", "true"]}
    return dict(Name="/demo-" + service, State=state, Config=config, ImageConfig={"Env": ["PATH=/bin"]},
                HostConfig={"RestartPolicy": {"Name": "no"}, "NetworkMode": "none"})


class Runtime(unittest.TestCase):
    def setUp(self):
        self.app = dict(image="local:1", network_mode="none")
        self.full = {"services": {"app": self.app}}
        self.live = container()

    def evaluate(self, inventory, active=None):
        result = runtime.evaluate(self.full, active or self.full, inventory)
        catalog = json.loads((ROOT/"standards/rules.json").read_text())["diagnostics"]
        for diff in result["differences"]:
            self.assertIn(diff["check"], catalog["DRIFT-01" if diff["material"] else "HEALTH-01"])
        return result

    def test_scale(self):
        self.assertEqual(self.evaluate([])["health"], ["undeployed"])
        self.assertEqual(self.evaluate([self.live])["health"], ["healthy"])
        extra = self.evaluate([self.live, container()])
        self.assertEqual(extra["changes"], [])
        self.assertTrue(extra["partial"])
        self.app["deploy"] = {"replicas": 2}
        missing = self.evaluate([self.live])
        self.assertEqual(missing["health"], ["degraded"])
        self.assertEqual(missing["changes"], ["replicas"])
        self.assertEqual(missing["services"][0]["missing"], 1)
        self.assertEqual(self.evaluate([self.live]*3)["changes"], ["replicas"])
        self.app["scale"] = 0
        self.assertEqual(self.evaluate([self.live])["changes"], ["replicas"])

    def test_lifecycle(self):
        for signal, state in [(None, "running"), ("starting", "starting"), ("unhealthy", "unhealthy")]:
            result = self.evaluate([container(health=signal)])
            self.assertEqual(result["health"], [state])
            self.assertFalse(result["changes"])
        for code, state in [(137, "stopped"), (0, "stopped"), (2, "failed")]:
            result = self.evaluate([container(status="exited", code=code)])
            self.assertEqual(result["health"], [state])
            self.assertFalse(result["changes"])

    def test_init_and_dependencies(self):
        self.app["depends_on"] = {"init": {"condition": "service_completed_successfully"}}
        self.full["services"]["init"] = {"network_mode": "none"}
        init = container("init", "exited", None)
        result = self.evaluate([init, self.live])
        self.assertEqual(result["health"], ["healthy"])
        self.assertEqual(result["services"][1]["completed"], 1)
        self.assertFalse(result["differences"])
        init["State"]["ExitCode"] = 1
        self.assertEqual(self.evaluate([init, self.live])["health"], ["degraded"])
        self.app["depends_on"]["init"]["condition"] = "service_healthy"
        self.assertIn("error", [d["severity"] for d in self.evaluate([self.live, init])["differences"]])
        self.assertEqual({d["severity"] for d in self.evaluate(None)["differences"]}, {"info"})
        self.full["services"]["init"]["healthcheck"] = {"disable": True}
        self.assertIn("error", [d["severity"] for d in self.evaluate(None)["differences"]])

    def test_profiles_and_oneoff(self):
        self.full["services"]["optional"] = dict(self.app, profiles=["audit"])
        active = {"services": {"app": self.app}}
        self.assertFalse(self.evaluate([self.live], active)["changes"])
        optional = container("optional", health="unhealthy")
        result = self.evaluate([self.live, optional], active)
        self.assertFalse(result["changes"])
        self.assertEqual(result["health"], ["degraded"])
        self.assertFalse(result["services"][1]["active"])
        optional["Config"]["Labels"][runtime.PREFIX+"oneoff"] = "True"
        result = self.evaluate([self.live, optional], active)
        self.assertEqual(len(result["inventory"]), 2)
        self.assertTrue(result["partial"])

    def test_environment(self):
        self.app["environment"] = {"SECRET": "new-private", "MISSING": "private", "ESC": "a$$b"}
        self.live["Config"]["Env"] += ["SECRET=old-private", "ADDED=private", "ESC=a$b"]
        result = self.evaluate([self.live])
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["changes"], ["environment"])
        self.assertEqual(len(result["differences"]), 3)
        self.assertEqual({d["message"].split()[0] for d in result["differences"]},
                         {"Missing", "Additional", "Changed"})

    def test_unresolved_pass_through(self):
        self.app["environment"] = {"PATH": None, "UNSET": None, "REMOVED": None}
        self.live["Config"]["Env"].append("REMOVED=private")
        result = self.evaluate([self.live])
        self.assertEqual([d["message"] for d in result["differences"]], ["Additional variable REMOVED."])
        self.assertNotIn("private", json.dumps(result))
        del self.live["ImageConfig"]
        self.assertTrue(self.evaluate([self.live])["partial"])

    def test_paused_replica(self):
        self.live["State"].update(Status="paused", Running=True)
        result = self.evaluate([self.live])
        self.assertEqual(result["services"][0]["running"], 0)
        self.assertEqual(result["services"][0]["missing"], 0)
        self.assertEqual(result["health"], ["degraded"])

    def test_material_fields(self):
        self.app.update(command=["private"], entrypoint=["private"], image="app:2", restart="always",
                        cpus=0.5, mem_limit="1024", pids_limit=10, ports=[{"target": 80, "published": "8080"}],
                        network_mode="host")
        result = self.evaluate([self.live])
        self.assertEqual(set(result["changes"]), {"image", "command", "entrypoint", "restart",
                                                  "limits", "ports", "network"})
        self.assertNotIn("private", json.dumps(result))
        self.live["Config"].update(Cmd=["private"], Entrypoint=["private"], Image="app:2")
        self.live["HostConfig"].update(NanoCpus=500000000, Memory=1024, PidsLimit=10, NetworkMode="host",
                                       RestartPolicy={"Name": "always"},
                                       PortBindings={"80/tcp": [{"HostPort": "8080", "HostIp": ""}]})
        self.assertFalse(self.evaluate([self.live])["changes"])

    def test_aliases(self):
        del self.app["network_mode"]
        self.full["networks"] = {"net": {"name": "bridge"}}
        self.app["networks"] = {"net": {"aliases": ["web.local"]}}
        aliases = ["demo-app", "app"]
        self.live["NetworkSettings"] = {"Networks": {"bridge": {"Aliases": aliases}}}
        self.assertEqual(self.evaluate([self.live])["changes"], ["network"])
        aliases.append("web.local")
        self.assertFalse(self.evaluate([self.live])["changes"])
        aliases.append("extra.local")
        self.assertEqual(self.evaluate([self.live])["changes"], ["network"])


if __name__ == "__main__":
    unittest.main()
