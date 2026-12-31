# File:        tests/test_networkless.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Check networkless requests, startup and recovery without Docker or systemd.
# SPDX-License-Identifier: 0BSD
import base64
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lib"))
import engine_policy as manager
import networkless as policy


class Request(unittest.TestCase):
    def call(self, data, path="/AuthZPlugin.AuthZReq", framing=None):
        # Exercise the real request handler through an in-memory connection.
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        frame = framing or f"Content-Length: {len(raw)}"
        head = f"POST {path} HTTP/1.0\r\n{frame}\r\n\r\n"
        response = bytearray()
        wire = SimpleNamespace(makefile=lambda *_: BytesIO(head.encode()+raw), sendall=response.extend)
        policy.Handler(wire, None, SimpleNamespace(digest="version"))
        headers, reply = response.split(b"\r\n\r\n", 1)
        self.assertIn(b"X-Networkless-Program: version", headers)
        self.assertNotIn(b"private-marker", response)
        return json.loads(reply)

    def request(self, path, method="POST", data=None, media="application/json", **headers):
        request = dict(RequestMethod=method, RequestUri=path, RequestHeaders={"Content-Type": media, **headers})
        if data is not None:
            raw = data if isinstance(data, bytes) else json.dumps(data).encode()
            request["RequestBody"] = base64.b64encode(raw).decode()
        return self.call(request)["Allow"]

    def test_protocol(self):
        self.assertEqual(self.call({}, "/Plugin.Activate"), {"Implements": ["authz"]})
        self.assertTrue(self.call(b"x"*100000, "/AuthZPlugin.AuthZRes")["Allow"])
        self.assertFalse(self.call({}, "/unknown")["Allow"])
        for frame in ("Content-Length: -1", "Content-Length: 8388609", "Content-Length: 12",
                      "Content-Length: 2\r\nTransfer-Encoding: chunked", "Wrong-Header: 2"):
            self.assertFalse(self.call({}, framing=frame)["Allow"])
        for bad in ([], {}, b"private-marker", b'{"a":1,"a":2}', b'{"RequestUri":NaN}'):
            self.assertFalse(self.call(bad)["Allow"])
        self.assertFalse(self.request("/version", "GET", **{"X-Networkless-Probe": "1"}))

    def test_create(self):
        for version in ("", "/v1.44", "/v1.57"):
            uri = version+"/containers/create?name=private-marker"
            allowed = {"HostConfig": {"NetworkMode": "host"}}
            for mode in ("host", "none"):
                body = {"HostConfig": {"NetworkMode": mode, "Privileged": True, "CapAdd": ["NET_ADMIN"]},
                        "NetworkingConfig": {"EndpointsConfig": {}}, "ExposedPorts": {"80/tcp": {}}}
                self.assertTrue(self.request(uri, data=body, media="application/json; charset=utf-8"))
            for mode in ("bridge", "private-marker", "default", "", None, "container:test", [], True):
                self.assertFalse(self.request(uri, data={"HostConfig": {"NetworkMode": mode}}))
            for body in (None, {}, {"HostConfig": {}}, {"HostConfig": []},
                         {**allowed, "NetworkingConfig": {"EndpointsConfig": {"foo": {}}}},
                         {**allowed, "hostConfig": {"NetworkMode": "bridge"}},
                         b'{"HostConfig":{"NetworkMode":"host","NetworkMode":"none"}}',
                         b'{"HostConfig":{"NetworkMode":"none"},"x":NaN}'):
                self.assertFalse(self.request(uri, data=body))
            for extra in ({"Links": ["db"]}, {"PortBindings": {"80/tcp": []}},
                          {"PublishAllPorts": True}, {"networkmode": "none"}):
                self.assertFalse(self.request(uri, data={"HostConfig": {"NetworkMode": "none", **extra}}))
            self.assertFalse(self.request(uri, data=allowed, media="text/plain"))

    def test_routes(self):
        for path in ("/networks", "/networks/", "/v1.57/version", "/containers/x/json", "/images/repo%2Fapp/json"):
            self.assertTrue(self.request(path, "GET"))
        for path in ("/images/load", "/images/vendor/app/tag", "/containers/x/stop?t=1",
                     "/exec/abc/start", "/containers/x/start", "/networks/prune", "/volumes/create",
                     "/networks/x/disconnect", "/grpc", "/session"):
            self.assertTrue(self.request(path))
        self.assertTrue(self.request("/networks/id", "DELETE"))
        self.assertTrue(self.request("/containers/id/archive", "PUT"))
        for path in ("/networks/create", "/v1.57/networks/test/connect", "/networks%2Fcreate",
                     "/swarm/init", "/swarm/join", "/services/create", "/plugins/install",
                     "/containers/x/start?checkpoint=import", "/networks/../images/load", "/images//push",
                     "/v1.57/containers/id/update/", "/unknown", "/unexpected?private-marker"):
            self.assertFalse(self.request(path), path)
        self.assertFalse(self.request("/containers/x/start", "PUT"))

    def test_build_transport(self):
        for mode in ("host", "none"):
            self.assertTrue(self.request("/build?networkmode="+mode, media="application/x-tar"))
        for path in ("/build", "/build?networkmode=bridge", "/build?networkmode=host&networkmode=none"):
            self.assertFalse(self.request(path, media="application/x-tar"))
        self.assertFalse(self.request("/build?networkmode=none", media="application/x-www-form-urlencoded"))


class Commissioning(unittest.TestCase):
    def test_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)/"local.service"
            linked = Path(directory)/"alias.service"
            linked.symlink_to(target)
            with patch.object(manager.safety, "regular", side_effect=Path.read_bytes):
                for command in ("dockerd", "'/usr/bin/dockerd' -H fd://", '-"/usr/bin/containerd"'):
                    target.write_text("[Service]\nExecStart=" + command + "\n")
                    with self.assertRaises(policy.Review):
                        manager.check_launcher(linked)
                target.write_text("ExecStart=/usr/bin/logger dockerd\n")
                manager.check_launcher(linked)
                linked.unlink()
                linked.symlink_to("/dev/null")
                manager.check_launcher(linked)

    def test_settings(self):
        policy.daemon_settings({**policy.POLICY, "log-driver": "json-file"})
        for key in policy.POLICY:
            config = dict(policy.POLICY)
            del config[key]
            with self.assertRaises(policy.Review):
                policy.daemon_settings(config)
        for other in ({"authorization-plugins": []}, {"iptables": 0}, {"Iptables": True},
                      {"firewall-backend": "nftables"}, {"hosts": []}, {"data-root": "/srv/docker"},
                      {"features": {"embedded-containerd": True}}, {"features": {"containerd-migration": True}},
                      {"features": {"containerd-snapshotter": False}}):
            with self.assertRaises(policy.Review):
                policy.daemon_settings({**policy.POLICY, **other})

    def test_record(self):
        roots = {"store": [1, 2]}
        with patch.object(policy, "roots", return_value=roots):
            record = manager.encode(manager.files(), "r25")
            self.assertIn(policy.checksum(record), policy.sums(record).decode())
            for change in ({"roots": {"store": [1, 3]}}, {"files": {}}, {"revision": "untracked"}):
                with self.assertRaises(policy.Review):
                    policy.sums(json.dumps({**json.loads(record), **change}))
        with patch.object(policy, "regular") as read, patch.object(policy.os.path, "lexists", return_value=True):
            with self.assertRaisesRegex(policy.Review, "interrupted"):
                policy.installed()
            read.assert_not_called()

    def test_mount_evidence(self):
        absent = dict(LoadState="not-found", ActiveState="inactive")
        rows = json.dumps({"filesystems": [{"target": "/var/lib", "source": "/dev/expected"}]})
        with patch.object(policy, "systemd", return_value=absent), patch.object(manager.safety, "command") as query:
            query.side_effect = [rows, "/dev/expected[/hidden]"]
            with self.assertRaises(policy.Review):
                manager.clean_mounts()
            query.side_effect = subprocess.CalledProcessError(1, ["findmnt"])
            with patch.object(manager.safety, "regular", return_value=b"# empty\n"):
                manager.clean_mounts()
            with patch.object(manager.safety, "regular", return_value=b"unverified"):
                with self.assertRaises(policy.Review):
                    manager.clean_mounts()

    def test_passive_worker(self):
        with patch.object(policy, "systemd", return_value={"ActiveState": "inactive"}), \
             patch.object(policy, "preflight") as check, patch.object(manager, "active") as active:
            with self.assertRaises(policy.Review):
                manager.verified()
            check.assert_not_called()
            active.assert_not_called()

    def test_historical_profile(self):
        issues = []
        with patch.object(manager, "associated", return_value=False), patch.object(manager, "active") as active:
            self.assertFalse(manager.diagnosis(policy.RESTRICTED, [], issues))
            self.assertEqual(len(issues), 1)
            self.assertIn("clean transition", issues[0])
            active.assert_not_called()

    def test_live_denial_rechecks_process(self):
        with patch.object(manager.native, "require_runtime", side_effect=[17, 19]), \
             patch.object(manager.socket, "socket") as sock, patch.object(manager.http.client, "HTTPConnection") as http:
            http.return_value.getresponse.return_value.status = 200
            with self.assertRaisesRegex(policy.Review, "Engine changed"):
                manager.active()
            self.assertEqual(sock.return_value.__enter__.return_value.connect.call_count, 1)
            http.return_value.request.assert_called_once_with("GET", "/version", headers={})
