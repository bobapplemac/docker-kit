# File:        tests/test_engine_management.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Check daemon and bridge review decisions without an Engine.
# SPDX-License-Identifier: 0BSD
import ipaddress
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lib"))
import config
import engine
import engine_network as bridge
import engine_safety as safety
from receiver import Refusal


class EngineConfiguration(unittest.TestCase):
    def plan(self, current, **options):
        with patch.object(config, "host_data", return_value=({"engine":{"logging":options}}, False)):
            return engine.propose(current, "regular", True, "", False)

    def test_merge(self):
        original = {"debug":False, "log-opts":{"max-file":"7", "compress":"true"}}
        new = self.plan(original, max_size="50m")
        self.assertEqual(new, {"debug":False, "log-driver":"json-file",
                               "log-opts":{"max-size":"50m", "max-file":"5", "compress":"true"}})
        self.assertEqual(original["log-opts"]["max-file"], "7")
        del new["log-driver"]
        self.assertEqual(self.plan(new, max_size="50m"), new)
        self.assertIn("no size limit", engine.logging_text("json-file", {}))
        self.assertIn("invalid", engine.logging_text("json-file", {"max-size":"0"}))
        self.assertNotIn("private", engine.logging_text("local", {"endpoint":"private"}))

    def test_refuse_conflicts(self):
        for old in [{"log-driver":"local"}, {"log-opts":{"extra":"value"}}, {"log-opts":{"max-file":6}},
                    {"log-opts":{"compress":"true"}}, {"log-opts":{"compress":"no"}}, {"iptables":False}]:
            with self.subTest(old=old), self.assertRaises(Refusal):
                self.plan(old, max_file=1)
        for opts in [dict(max_size="0m"), dict(max_size="-1"), dict(max_file=True),
                     dict(max_file="5"), dict(max_file=0), dict(unknown="1")]:
            with self.subTest(opts=opts), self.assertRaises(Refusal):
                self.plan({}, **opts)
        with patch.object(safety, "check_disk", return_value={"debug": False, "labels":[""] * 160000}), \
             patch.object(safety, "editable"), self.assertRaisesRegex(Refusal, "1 MiB"):
            engine.plan("test", "regular", "recommended", "", Path("/fixture"))

    def test_invalid_and_incomplete_activation(self):
        with tempfile.TemporaryDirectory() as d, patch.object(safety, "regular", side_effect=lambda p, **kw:p.read_bytes()):
            root = Path(d)
            (root/"identity").write_bytes(b"fresh\nregular\n\n")
            (root/"daemon-target").write_bytes(b"b"*64+b"\n")
            for raw in [None, b"", b"a"*31+b"\n", b"?"*32+b"\n", b"a"*32]:
                if raw is not None:
                    (root/"restart-from").write_bytes(raw)
                with self.assertRaises(Refusal):
                    safety.records(root)
            (root/"restart-from").write_bytes(b"a"*32+b"\n")
            safety.records(root)
            with patch.object(engine, "HOST", root), patch.object(engine, "regular", safety.regular), \
                 patch.object(safety, "disk", return_value=("b"*64, {})), patch.object(safety, "unit") as unit:
                for ident, pending in [("", True), ("wrong", True), ("a"*32, True), ("c"*32, False)]:
                    unit.side_effect = [ident, "active"]
                    self.assertIs(engine.pending(), pending)
            (root/"daemon-target").write_bytes(b"b"*63+b"\n")
            with self.assertRaises(Refusal):
                safety.records(root)


class SharedBridge(unittest.TestCase):
    def test_publication(self):
        cidr = str(bridge.PREFERRED)
        for raw in [b"", b"# preserve this", b"stack_root: /srv/Stacks\r\n", b"# example\n\n"]:
            self.assertTrue(bridge.add_assignment(raw, cidr).startswith(raw))
        raw = b"#" + b" "*(config.MAX_BYTES - len(bridge.add_assignment(b"#", cidr)))
        self.assertEqual(len(bridge.add_assignment(raw, cidr)), config.MAX_BYTES)
        for invalid in [raw + b"x", b"stack_root: /srv\n...\n"]:
            with self.assertRaises(Refusal):
                bridge.add_assignment(invalid, cidr)

    def test_routes_and_fallback(self):
        self.assertEqual(bridge.choose("", [])[0], str(bridge.PREFERRED))
        addrs = [dict(ifname="lan", addr_info=[dict(family="inet", local="172.16.0.1", prefixlen=23)])]
        rows = [dict(Id="other", Name="user", IPAM=dict(Config=[dict(Subnet="172.16.2.0/24")]))]
        for route in [dict(dst="default", gateway="172.23.10.1"),
                      dict(dst="default", nexthops=[dict(gateway="172.23.10.1")]),
                      dict(dst="172.23.10.120", table=99)]:
            occupied = list(bridge.ranges(addrs, [route], rows))
            self.assertEqual(bridge.choose("", occupied)[0], "172.16.3.0/24")
            with self.assertRaises(Refusal):
                bridge.choose(str(bridge.PREFERRED), occupied)
        with self.assertRaises(Refusal):
            list(bridge.ranges([], [dict(dst="default", table=51820)], []))
        with self.assertRaises(Refusal):
            bridge.choose("", [(bridge.POOL, "vpn")])
        self.assertEqual(bridge.choose("10.1.0.0/24", [])[0], "10.1.0.0/24")
        for cidr in ("172.16.0.1/24", "203.0.113.0/24", "10.1.0.0/32", "172.16.0.0"):
            with self.assertRaises(Refusal):
                bridge.subnet(cidr)

    def test_existing(self):
        net = bridge.PREFERRED
        ident = "a" * 64
        dev, gw = "br-" + ident[:12], "172.23.10.1"
        data = dict(Id=ident, Name=bridge.NAME, Driver="bridge", Scope="local", EnableIPv6=False,
                    Internal=False, Options={}, Labels={}, IPAM=dict(Driver="default",
                    Config=[dict(Subnet=str(net), Gateway=gw)]))
        addrs = [dict(ifname=dev, mtu=1500, linkinfo=dict(info_kind="bridge"),
                      addr_info=[dict(family="inet", local=gw, prefixlen=24)])]
        receipt, own = bridge.bridge(data, addrs)
        self.assertTrue(receipt["standard"])
        routes = [dict(dst=str(net), dev=dev, protocol="kernel", scope="link"),
                  dict(dst=gw, dev=dev, protocol="kernel", table="local", type="local")]
        self.assertFalse(list(bridge.ranges(addrs, routes, [data], own)))
        self.assertTrue(list(bridge.ranges(addrs, routes+[dict(dst=str(net), dev=dev)], [data], own)))
        self.assertEqual(ipaddress.IPv4Network(receipt["subnet"]), net)
        self.assertFalse(bridge.bridge(dict(data, Labels={"owner":"native"}), addrs)[0]["standard"])
        for mods in [{"EnableIPv6": True}, {"Driver":"macvlan"}, {"Internal":True}, {"ConfigOnly":True}]:
            with self.assertRaises(Refusal):
                bridge.bridge(dict(data, **mods), addrs)

    def test_replacement_approval(self):
        plan = dict(action="create", subnet=str(bridge.PREFERRED), previous=None, current=None,
                    standalone=False, write=False, refs="same")
        for new in [{"id":"a"*64,"standard":False}, {"id":"b"*64,"standard":True}]:
            after = dict(plan, current=new, action="adopt")
            with patch.object(bridge, "review", side_effect=[plan, after]), \
                 patch.object(bridge.native, "run", return_value=(b"a"*64, b"")), \
                 patch.object(bridge.install, "atomic") as write, self.assertRaises(Refusal):
                try:
                    bridge.apply(plan)
                finally:
                    write.assert_not_called()

    def test_legacy_and_unknown_assignment(self):
        rows = [dict(Name="bridge", Driver="bridge", Id="b"*64, IPAM=dict(Config=[]))]
        refs = [dict(Name="/created", State={"Status":"created"}, HostConfig={"NetworkMode":bridge.NAME},
                     NetworkSettings={"Networks":{}})]
        ip = [[dict(ifname="lo", addr_info=[])], [dict(dst="default")]]
        with patch.object(bridge, "ownership", return_value=None), patch.object(bridge, "inventory", return_value=rows), \
             patch.object(bridge, "assignment", return_value=""), patch.object(bridge.native, "inventory", return_value=refs), \
             patch.object(safety, "regular", return_value=b"fresh\nregular\n10.9.8.0/24\n") as identity, \
             patch.object(safety, "command", side_effect=[json.dumps(v) for v in ip*2]), \
             patch.object(bridge.install, "read", return_value=b""), patch.object(safety, "editable"):
            self.assertEqual(bridge.review()["subnet"], "10.9.8.0/24")
            identity.return_value = b"fresh\nregular\n\n"
            with self.assertRaisesRegex(Refusal, "created"):
                bridge.review()
