# File:        tests/test_engine_safety.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise passive listener, storage, and package transaction checks without Docker.
# SPDX-License-Identifier: 0BSD

from pathlib import Path
import os
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lib"))
import engine_apt as apt
import engine_safety as safety
import native
from receiver import Refusal


class Listener(unittest.TestCase):
    def test_socket_activation(self):
        systemd = b'u_str LISTEN users:(("systemd",pid=1,fd=91))\n'
        active = b'u_str LISTEN users:(("dockerd",pid=832,fd=4),("systemd",pid=1,fd=91))\n'
        manual = b'u_str LISTEN users:(("dockerd",pid=1023,fd=4))\n'
        with patch.object(os, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFSOCK)), \
                patch.object(os, "geteuid", return_value=0), \
                patch.object(subprocess, "check_output") as query, patch.object(subprocess, "Popen") as start:
            for raw, expected in [(systemd, None), (b"", None), (active, 832), (manual, 1023),
                                  (active + manual, None), (b"no evidence", None)]:
                query.return_value = raw
                self.assertEqual(native.listener(), expected)
            query.side_effect = OSError()
            with self.assertRaises(native.Failure):
                native.run(["info"], network=True)
            start.assert_not_called()

    def test_limited_visibility(self):
        with patch.object(os, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFSOCK)), \
                patch.object(os, "geteuid", return_value=1000), \
                patch.object(subprocess, "check_output") as query, patch.object(Path, "read_bytes") as name:
            for state, cmd, expected in [("inactive", b"dockerd\n", None), ("active", b"other\n", None),
                                         ("active", b"dockerd\n", 223)]:
                query.side_effect = [b"u_str LISTEN\n", f"ActiveState={state}\nMainPID=223\n".encode()]
                name.return_value = cmd
                self.assertEqual(native.listener(), expected)


class AptProtocol(unittest.TestCase):
    header = b"VERSION 3\nAPT::Auth synthetic-private\n\n"
    remove = b"docker.io 26.1+dfsg1-1 amd64 none > - - none **REMOVE**\n"
    install = b"docker-ce - - none < 5:29.0~deb amd64 none "
    unpack = install + b"/var/cache/apt/archives/docker-ce_5%3a29.0~deb_amd64.deb\n"
    configure = install + b"**CONFIGURE**\n"
    old = {"docker.io": ["26.1+dfsg1-1", "amd64"]}
    new = {"docker-ce": ["5:29.0~deb", "amd64"]}

    def test_exact_transaction(self):
        apt.validate(self.header + self.remove, self.old, {})
        apt.validate(self.header + self.remove + self.unpack + self.configure, self.old, self.new)

    def test_unreviewed_actions_or_lost_evidence(self):
        valid = self.header + self.remove
        for raw in [valid.replace(b"VERSION 3", b"VERSION 2"), valid[:-1], self.header,
                    valid.replace(b"amd64", b"arm64"), valid.replace(b"26.1", b"26.2"),
                    valid.replace(b"none", b"same"), valid.replace(b"REMOVE", b"PURGE"),
                    valid + self.unpack, valid + self.configure, valid + self.remove,
                    valid + self.remove.replace(b"docker.io", b"needed-by-something-else"),
                    valid + self.unpack.replace(b"- - none <", b"6 amd64 none >"),
                    valid + self.unpack.replace(b"- - none <", b"4 amd64 none <"),
                    valid + b"malformed\n", valid + b"\xff\n"]:
            with self.subTest(raw=raw), self.assertRaises((ValueError, Refusal)):
                apt.validate(raw, self.old, {})
        for body in [self.unpack, self.configure, self.unpack + self.configure * 2,
                     self.unpack + self.configure.replace(b"5:29", b"5:30")]:
            with self.assertRaises(Refusal):
                apt.validate(valid + body, self.old, self.new)

    def test_no_authority_from_package_presence(self):
        with patch.object(apt, "authority", side_effect=Refusal("no authority")), \
                patch.object(apt, "packages") as lookup:
            for names in [apt.CE, apt.CE[:-1], (*apt.CE, "runc")]:
                with self.assertRaises(Refusal):
                    apt.review("remove", names)
            lookup.assert_not_called()


class Storage(unittest.TestCase):
    def test_store_and_pending_activation(self):
        with tempfile.TemporaryDirectory() as folder:
            info = dict(DockerRootDir=folder, Driver="overlayfs", ServerVersion="29.1",
                        DriverStatus=[["driver-type", "io.containerd.snapshotter.v1"]])
            root = {"data-root": folder}
            self.assertTrue(safety.check_store(info, root)["snapshotter"])
            for extra in [{"data-root": "/unrelated"}, {"storage-driver": "overlay2"},
                          {"features": {"containerd-snapshotter": False}},
                          {"features": {"containerd-migration": True}}, {"userns-remap": "default"}]:
                with self.assertRaises(Refusal):
                    safety.check_store(info, {**root, **extra})
            (Path(folder)/"overlay2").mkdir()
            (Path(folder)/"overlay2/layer").touch()
            with self.assertRaises(Refusal):
                safety.check_store(info, root)
            info.update(Driver="overlay2", DriverStatus=[])
            self.assertFalse(safety.check_store(info, root)["snapshotter"])

    def test_pending_unit_changes(self):
        for field in ["Environment=DOCKER_DRIVER=btrfs", "BindPaths=/new:/var/lib/docker",
                      "EnvironmentFiles=/custom", "NeedDaemonReload=yes"]:
            with patch.object(safety, "command", return_value="NeedDaemonReload=no\nExecStart=\n" + field):
                with self.assertRaises(Refusal):
                    safety.startup("docker")

    def test_open_metadata_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"store"
            with path.open("wb"):
                safety.active_file(os.getpid(), path)
                path.rename(path.with_suffix(".old"))
                path.touch()
                with self.assertRaises(Refusal):
                    safety.active_file(os.getpid(), path)

    def test_guard_checks_before_and_after_install(self):
        def query(*args):
            if args[0] == "busctl":
                return '{"data":[["ConditionPathExists",false,true,"/test/block-start",0]]}'
            return "not-found"
        body = b"[Unit]\nConditionPathExists=!/test/block-start\n"
        with patch.object(safety, "regular", side_effect=lambda path, **kw: b"" if kw else body), \
                patch.object(safety, "command", side_effect=query) as read:
            safety.check_guard(Path("/test"), installing=True)
            self.assertEqual(read.call_count, 2)
            safety.check_guard(Path("/test"))
            read.side_effect = None
            read.return_value = '{"data":[["ConditionPathExists",false,false,"/test/block-start",0]]}'
            with self.assertRaises(Refusal):
                safety.check_guard(Path("/test"))
