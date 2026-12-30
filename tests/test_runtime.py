# File:        tests/test_runtime.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Runtime evidence using project-filtered Docker inspect fixtures.
# SPDX-License-Identifier: 0BSD
"""Runtime evidence using project-filtered Docker inspect fixtures."""
import json
from pathlib import Path
import socket
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"lib"))
import runtime


def container(service="app", status="running", health="healthy", code=0):
    state = dict(Status=status, Running=status == "running", ExitCode=code)
    config = dict(Labels={runtime.PREFIX + "service": service, runtime.PREFIX + "project": "demo",
                          runtime.PREFIX + "container-number": "1"}, Image="local:1", Env=["PATH=/bin"],
                  Hostname="a"*12, Cmd=None, Entrypoint=None)
    if health:
        state["Health"] = {"Status": health}
        config["Healthcheck"] = {"Test": ["CMD", "true"]}
    return dict(Id="a"*64, Name="/demo-" + service + "-1", State=state, Config=config,
                Image="sha256:"+"b"*64, ImageConfig={"Env": ["PATH=/bin"], "Healthcheck":config.get("Healthcheck")},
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
            self.assertIn(diff["check"], catalog["DRIFT-01" if diff["material"] or diff["check"] == "coverage" else "HEALTH-01"])
        return result

    def test_scale(self):
        self.assertEqual(self.evaluate([])["health"], ["undeployed"])
        self.assertEqual(self.evaluate([self.live])["health"], ["healthy"])
        extra = self.evaluate([self.live, container()])
        self.assertEqual(extra["changes"], [])
        self.assertTrue(extra["partial"])
        uncertain = next(d for d in extra["differences"] if d["comparison"] == "replicas")
        self.assertIsNone(uncertain["expected"])
        self.assertIsNone(extra["services"][0]["expected"])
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

    def test_removed_execution_overrides(self):
        for field, key in (("command", "Cmd"), ("entrypoint", "Entrypoint")):
            with self.subTest(field=field):
                self.live["ImageConfig"][key] = ["private-default"]
                self.live["Config"][key] = ["private-value"]
                self.app[field] = ["private-value"]
                self.assertFalse(self.evaluate([self.live])["differences"])
                self.app[field] = ["private-change"]
                self.assertEqual(self.evaluate([self.live])["changes"], [field])
                del self.app[field]
                result = self.evaluate([self.live])
                self.assertEqual(result["changes"], [field])
                self.assertEqual(result["differences"][0]["expected"], "image default")
                self.assertNotIn("private", json.dumps(result))
                self.live["Config"][key] = None
                self.assertEqual(self.evaluate([self.live])["changes"], [field])
                self.live["ImageConfig"][key] = None

    def test_engine_argument_defaults(self):
        self.live["ImageConfig"].update(Cmd=["true"], Entrypoint=["echo"])
        # Observed with docker compose create, Engine 29.10.2.
        for cmd, entry, args, program in [
                (None, None, ["true"], ["echo"]), ([], None, ["true"], ["echo"]),
                (None, [], ["true"], []), ([], [], ["true"], []),
                (None, ["printf"], None, ["printf"]), ([], ["printf"], None, ["printf"]),
                (["$$arg"], [], ["$arg"], []), (["true"], [""], ["true"], None)]:
            with self.subTest(cmd=cmd, entry=entry):
                self.app.update(command=cmd, entrypoint=entry)
                self.live["Config"].update(Cmd=args, Entrypoint=program)
                self.assertFalse(self.evaluate([self.live])["differences"])

    def test_unavailable_execution_defaults(self):
        del self.live["ImageConfig"]
        self.live["Config"]["Cmd"] = ["private"]
        result = self.evaluate([self.live])
        self.assertEqual(result["changes"], [])
        self.assertEqual(result["health"], ["healthy"])
        self.assertTrue(result["partial"])
        self.assertEqual({d["comparison"] for d in result["differences"]},
                         {"command", "entrypoint", "environment"})
        self.assertNotIn("private", json.dumps(result))
        self.app["entrypoint"] = ["private"]
        self.assertEqual(set(self.evaluate([self.live])["changes"]), {"command", "entrypoint"})
        self.live["ImageConfig"] = {"Cmd": ["old"]}
        del self.app["entrypoint"]
        self.app["image"] = "another:1"
        self.assertEqual(self.evaluate([self.live])["changes"], ["image"])

    def test_generated_identity(self):
        self.live["Name"] = "/demo_app_1"
        self.assertFalse(self.evaluate([self.live])["differences"])
        self.live["Name"] = "/custom"
        self.live["Config"]["Hostname"] = "custom"
        self.assertEqual(self.evaluate([self.live])["changes"], ["container_name", "hostname"])
        self.app.update(container_name="custom", hostname="custom")
        self.assertFalse(self.evaluate([self.live])["differences"])
        del self.app["container_name"], self.app["hostname"]
        del self.live["Config"]["Labels"][runtime.PREFIX+"container-number"]
        self.app["network_mode"] = "service:other"
        result = self.evaluate([self.live])
        self.assertEqual(result["changes"], [])
        self.assertEqual({d["comparison"] for d in result["differences"]},
                         {"container_name", "network-namespace"})

    def test_removed_properties(self):
        del self.app["image"]
        self.app["build"] = {"context": "."}
        self.live["HostConfig"].update(Memory=1024, RestartPolicy={"Name": "always"},
                                       PortBindings={"80/tcp": [{"HostPort": "8080", "HostIp": ""}]})
        self.assertEqual(self.evaluate([self.live])["changes"], ["image", "limits", "ports", "restart"])
        self.live["Config"]["Image"] = "demo-app"
        self.assertEqual(self.evaluate([self.live])["changes"], ["limits", "ports", "restart"])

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
        self.live["Config"]["Hostname"] = socket.gethostname()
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
        aliases = ["demo-app-1", "app"]
        self.live["NetworkSettings"] = {"Networks": {"bridge": {"Aliases": aliases}}}
        self.assertEqual(self.evaluate([self.live])["changes"], ["network"])
        aliases.append("web.local")
        self.assertFalse(self.evaluate([self.live])["changes"])
        aliases.append("extra.local")
        self.assertEqual(self.evaluate([self.live])["changes"], ["network"])

    def test_health_is_not_a_desired_probe(self):
        consumer = {"depends_on":{"app":{"condition":"service_healthy"}}}
        self.full["services"]["client"] = consumer
        member = container(health=None)
        result = self.evaluate([member])
        self.assertIn("dependency-health", [d["check"] for d in result["differences"]])
        self.app.update(healthcheck={"test":["CMD","private"]})
        result = self.evaluate([member])
        self.assertNotIn("error", [d["severity"] for d in result["differences"]])
        self.assertIn("probe", result["changes"])
        self.assertNotIn("private", json.dumps(result))
        self.assertIn("probe", self.evaluate([self.live])["changes"])
        del self.app["healthcheck"]
        active = {"services":{"app":self.app}}
        self.assertNotIn("error", [d["severity"] for d in self.evaluate([member], active)["differences"]])
        consumer["depends_on"]["app"]["required"] = False
        self.assertNotIn("error", [d["severity"] for d in self.evaluate([member])["differences"]])

    def test_range_and_fixed_ports(self):
        self.app["ports"] = [dict(target=53, protocol="udp", published="5000-5010"),
                             dict(target=53, published="5553")]
        bindings = self.live["HostConfig"]["PortBindings"] = {
            "53/udp":[dict(HostIp="",HostPort="5001")], "53/tcp":[dict(HostIp="",HostPort="5553")]}
        result = self.evaluate([self.live])
        self.assertTrue(result["partial"])
        self.assertFalse(result["changes"])
        bindings["53/tcp"][0]["HostPort"] = "8853"
        self.assertEqual(self.evaluate([self.live])["changes"], ["ports"])

    def test_shared_namespace_evidence(self):
        self.full["services"]["vpn"] = dict(self.app)
        self.app["network_mode"] = "service:vpn"
        owner = container("vpn")
        owner["Id"] = "b"*64
        owner["Config"]["Hostname"] = "b"*12
        self.live["HostConfig"]["NetworkMode"] = "container:" + owner["Id"]
        self.assertFalse(self.evaluate([self.live, owner])["differences"])
        self.live["HostConfig"]["NetworkMode"] = "container:" + "c"*64
        self.assertEqual(self.evaluate([owner,self.live])["changes"], ["network"])
        self.assertTrue(self.evaluate([owner,owner,self.live])["partial"])
        self.live["HostConfig"]["NetworkMode"] = "container:alias"
        result = self.evaluate([owner,self.live])
        self.assertTrue(result["partial"])
        self.assertFalse(result["changes"])


if __name__ == "__main__":
    unittest.main()
