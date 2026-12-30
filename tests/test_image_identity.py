# File:        tests/test_image_identity.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise local image references, identity domains and deployment considerations.
# SPDX-License-Identifier: 0BSD
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lib"))
import disclosure
import image_identity as images
import native
import runtime
from test_runtime import container

A, B, C = ["sha256:" + v*64 for v in "abc"]


def child(ident):
    return dict(mediaType="application/vnd.oci.image.manifest.v1+json", digest=ident,
                platform=dict(os="linux", architecture="amd64"))


def info(ident, **options):
    return dict(Id=ident, Architecture="amd64", Os="linux", **options)


def output(row):
    return json.dumps([row]).encode(), b""


class Identity(unittest.TestCase):
    def test_ipv6_registry(self):
        self.assertEqual(images.key("[::1]:5001/app:v1"), "[::1]:5001/app:v1")
        self.assertNotEqual(images.key("[::1]/app"), images.key("[::1]:5001/app"))

    def setUp(self):
        self.spec = dict(image="local:1", network_mode="none")
        self.model = {"name":"demo", "services":{"app":self.spec}}
        self.row = container()
        self.lookup = images.Lookup()

    def inspect(self, result, members=None, active=None):
        members = [self.row] if members is None else members
        selected = self.model if active is None else active
        with patch.object(native, "run", side_effect=result) as run:
            evidence = self.lookup.collect(self.model, selected, members)
        self.calls = run.call_args_list
        for args, options in self.calls:
            self.assertEqual(args[0][:2], ["image","inspect"])
            self.assertEqual(args[0][-2], "--")
            self.assertLessEqual(options["timeout"], 2)
        return runtime.evaluate(self.model, selected, members, evidence)

    def test_normalization(self):
        for ref in ("pg", "pg:latest", "library/pg", "docker.io/pg:latest", "index.docker.io/library/pg"):
            self.assertEqual(images.key(ref), "docker.io/library/pg:latest")
            self.assertEqual(images.key(ref+"@"+B), "docker.io/library/pg@"+B)
        for ref in ("pg:LATEST", "pg:18", "localhost/pg", "registry-1.docker.io/pg",
                    "localhost:5000/pg:latest", "other/pg:latest", B, "pg@"+C):
            self.assertNotIn(images.key(ref), (images.key("pg"), images.key("pg@"+B)))
        self.assertEqual(images.key(B[7:]), images.key(B))
        self.assertNotEqual(images.key("localhost:19/x"), images.key("localhost:20/x"))

    def test_references(self):
        self.spec["image"] = "docker.io/library/local:1"
        result = self.inspect([output(info(B))])
        self.assertFalse(result["differences"])
        self.assertEqual(result["considerations"][0]["check"], "spelling")
        self.spec["image"] = "local:2"
        for ident, kinds in ((B, ["reference"]), (A, ["reference", "identity"])):
            self.lookup = images.Lookup()
            result = self.inspect([output(info(ident))])
            self.assertEqual(result["changes"], ["image"])
            self.assertEqual(result["differences"][0]["facts"], kinds)
            disclosure.protect_runtime(result, {"image"})
            for value in (ident, "local:1", "local:2"):
                self.assertNotIn(value, json.dumps(result))

    def test_generated(self):
        self.spec.pop("image")
        self.spec["build"] = {"context":"."}
        self.row["Config"]["Image"] = "demo-app"
        self.assertEqual(self.inspect([output(info(A))])["changes"], ["image"])
        self.assertEqual(self.calls[0].args[0][-1], "demo-app")
        self.row["Config"]["Image"] = "demo_app"
        self.row["Name"] = "/demo_app_1"
        self.lookup = images.Lookup()
        change = self.inspect([output(info(B))])
        self.assertEqual(change["changes"], ["image"])
        self.assertEqual(self.calls[0].args[0][-1], "demo-app")

    def test_lookup_failure(self):
        self.spec["restart"] = "always"
        for broken in (PermissionError(), native.Failure("timeout", "private"), (b"[]", b"permission denied"),
                       (b"[]", b"Error: No such image: unrelated:3"), (b"[{}]", b""),
                       (b'[{"Id":"sha256:a"}]', b""), (b"{", b""), (output(info(B))[0], b"denied"),
                       (json.dumps([info(B),info(B)]).encode(), b"")):
            self.lookup = images.Lookup()
            result = self.inspect([broken])
            self.assertTrue(result["partial"])
            self.assertEqual(result["changes"], ["restart"])
            self.assertEqual(result["differences"][0]["severity"], "info")
            self.assertNotIn("private", json.dumps(result))
        self.spec["image"] = "missing"
        missing = self.inspect([(b"[]", b"Error response from daemon: No such image: missing:latest\n")])
        self.assertEqual(missing["changes"], ["image","restart"])
        self.assertEqual(missing["differences"][0]["severity"], "warning")

    def test_budget_after_excess_data(self):
        with patch.object(native, "run", side_effect=native.Failure("limit", "private")) as run:
            self.assertFalse(self.lookup.read("one"))
            self.assertFalse(self.lookup.read("two"))
            self.assertEqual(run.call_count, 1)

    def test_changed_index_same_manifest(self):
        self.row["ImageManifestDescriptor"] = child(A)
        self.spec["pull_policy"] = "always"
        top = info(C, Descriptor=dict(mediaType="application/vnd.docker.distribution.manifest.list.v2+json"))
        result = self.inspect([output(top),output(info(A,Descriptor=child(A)))])
        self.assertIn("manifest unchanged", result["differences"][0]["message"])
        self.assertEqual(result["differences"][0]["facts"], ["identity"])
        self.assertEqual(result["considerations"][0]["check"], "pull")

    def test_direct_manifest_disagrees_with_container(self):
        self.row["ImageManifestDescriptor"] = child(A)
        single = info(B, Descriptor=child(B), Config=self.row["ImageConfig"])
        with patch.object(native, "run", return_value=output(single)):
            native.attach_images([self.row])
        self.assertIsNone(self.row["ImageInfo"])
        self.assertNotIn("ImageConfig", self.row)
        result = self.inspect([output(single)])
        self.assertTrue(result["partial"])
        self.assertIn("image-platform", [d["comparison"] for d in result["differences"]])
        self.assertEqual(result["changes"], [])

    def test_cost_and_selection(self):
        other = container()
        other.update(Name="/demo-app-2", Id="c"*64)
        other["Config"]["Hostname"] = "c"*12
        other["Config"]["Labels"][runtime.PREFIX+"container-number"] = "2"
        result = self.inspect([output(info(B))], [self.row, other])
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(result["changes"])
        self.assertIsNone(result["services"][0]["expected"])
        self.assertTrue(result["considerations"][0]["compact"])
        self.inspect([], [self.row])
        self.assertFalse(self.calls)
        self.spec["image"] = "new:1"
        self.lookup.seconds = 0
        self.assertTrue(self.inspect([])["partial"])
        self.assertFalse(self.calls)
        self.spec.update(scale=0)
        self.assertFalse(self.inspect([], [])["partial"])
        self.spec.pop("scale")
        self.assertFalse(self.inspect([], [], {"services":{}})["partial"])
        self.lookup = images.Lookup()
        inactive = self.inspect([output(info(B))], [self.row], {"services":{}})
        self.assertEqual([x["check"] for x in inactive["considerations"]], ["profile"])
        self.assertIsNone(inactive["services"][0]["expected"])
        self.assertIsNone(inactive["services"][0]["missing"])
        self.assertEqual(len(self.calls), 1)

    def test_absent_never_pull(self):
        self.spec.update(pull_policy="never")
        result = self.inspect([(b"[]",b"Error: No such image: local:1\n")], [])
        self.assertEqual([x["check"] for x in result["considerations"]],["pull"])

    def test_missing_desired_healthcheck(self):
        result = self.inspect([output(info(A, Config={"Env": ["PATH=/bin"]}))], [])
        self.assertEqual([(d["check"], d["severity"]) for d in result["differences"]], [("healthcheck","warning")])
        refreshed = self.inspect([])
        self.assertIn("probe", refreshed["changes"])
        self.assertIn("healthcheck", [d["check"] for d in refreshed["differences"]])
        self.assertEqual(refreshed["health"], ["healthy"])
        self.spec.update(scale=0)
        self.assertNotIn("warning", [d["severity"] for d in self.inspect([], [])["differences"]])

    def test_inconsistent_descriptors(self):
        self.spec.update(platform="linux/amd64")
        top = info(B, Descriptor=dict(mediaType="application/vnd.oci.image.index.v1+json", digest=B))
        result = self.inspect([output(top),output(info(C,Descriptor=child(C)))])
        self.assertTrue(result["partial"])
        self.assertIn("image-platform",[r["comparison"] for r in result["differences"]])
        self.lookup = images.Lookup()
        top["Descriptor"]["digest"] = C
        result = self.inspect([output(top)])
        self.assertTrue(result["partial"])
        self.assertFalse(result["changes"])
        contradictory = info(B,Descriptor=child(B),Config={"Cmd":["private"]})
        contradictory["Descriptor"]["platform"]["architecture"] = "arm64"
        self.assertFalse(images.compatible(self.row,contradictory))
        self.lookup = images.Lookup()
        result = self.inspect([output(contradictory)])
        self.assertTrue(result["partial"])
        self.assertFalse(result["changes"])

    def test_pinned(self):
        self.row["ImageManifestDescriptor"] = child(A)
        self.spec["platform"] = "linux/amd64"
        top = info(B, Descriptor=dict(mediaType="application/vnd.oci.image.index.v1+json", digest=B))
        result = self.inspect([output(top), output(info(A, Descriptor=child(A)))])
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(result["differences"])
        self.assertEqual(self.calls[-1].args[0][-1], B)
        wrong = child(C)
        wrong["platform"]["architecture"] = "arm64"
        for platform in (dict(Id=A, Os="linux", Architecture="arm64"), info(A), info(C, Descriptor=wrong),
                         (b"[]", b"No such image: local:1")):
            self.lookup = images.Lookup()
            result = self.inspect([output(top), output(platform) if isinstance(platform, dict) else platform])
            self.assertTrue(result["partial"])
            self.assertEqual(result["differences"][0]["comparison"], "image-platform")
            self.assertFalse(result["changes"])
        self.lookup = images.Lookup()
        result = self.inspect([output(top), output(info(C, Descriptor=child(C)))])
        self.assertEqual(result["differences"][0]["facts"], ["manifest"])

    def test_deployed_defaults(self):
        a = dict(Image=A, ImageManifestDescriptor=child(C))
        b = dict(Image=B)
        records = [info(B, Config=dict(Cmd=["private"])), dict(Id=A, Config={}, Os="linux", Architecture="arm64")]
        with patch.object(native, "run", return_value=(json.dumps(records).encode(), b"")):
            native.attach_images([a,b])
        self.assertIn("ImageConfig", b)
        self.assertNotIn("ImageConfig", a)
        self.row.pop("ImageConfig")
        result = self.inspect([output(info(A, Config={"Env":["CREDENTIAL=private"], "Cmd":["private"],
                                                     "Healthcheck":self.row["Config"]["Healthcheck"]}))])
        self.assertEqual(result["changes"], ["image"])
        self.assertNotIn("private", json.dumps(result))
        self.assertTrue(result["partial"])

    def test_identical_defaults_across_refresh(self):
        self.row["Config"]["Cmd"] = ["old-override"]
        result = self.inspect([output(info(A, Config=self.row["ImageConfig"]))])
        self.assertFalse(result["partial"])
        self.assertEqual(result["changes"],["command","image"])
        self.assertNotIn("old-override",json.dumps(result))

    def test_independent_defaults_across_refresh(self):
        self.row["Config"]["Cmd"] = ["old-override"]
        refreshed = dict(self.row["ImageConfig"], Env=["BUILD=private"])
        result = self.inspect([output(info(A, Config=refreshed))])
        self.assertEqual(result["changes"], ["command", "image"])
        self.assertEqual([d["comparison"] for d in result["differences"] if d["comparison"]], ["environment"])
        self.assertNotIn("private", json.dumps(result))

    def test_sensitive_and_unusable_metadata(self):
        for raw in ("malformed", dict(Healthcheck="bad"), dict(Env=[1]), dict(Cmd="private")):
            self.assertIsNone(images.defaults(dict(Config=raw)))
        for field in ("*", "build", "name", "image", "platform"):
            with patch.object(native, "run") as run:
                self.assertFalse(self.lookup.collect(self.model, self.model, [self.row], {field}))
                run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
