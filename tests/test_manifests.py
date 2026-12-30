# File:        tests/test_manifests.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Portable v1 metadata, deployed image identity and observation history.
# SPDX-License-Identifier: 0BSD
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
from unittest.mock import patch

from test_repository import Temp

import images
import manifests as meta
import receiver as fs
import repository as repo

FIRST = "sha256:"+"a"*64
SECOND = "sha256:"+"b"*64
TIME = "2026-02-01T06:00:00Z"
FACTS = dict(image_size=100, platform="linux/amd64", created=TIME, repository_digests=["registry/app@"+FIRST])
PAYLOAD = b"synthesized\n"
ARCHIVE = fs.digest(io.BytesIO(PAYLOAD))
MODEL = {"services":{"app":{"image":"app:v1"}, "build":{"build":{}}, "disabled":{"profiles":["other"]}}}


def container(ident=FIRST, name="web", number=1, state="running", oneoff=False):
    return dict(Name="/"+name, Image=ident, Config=dict(Image="app:v1", Labels={
        images.PREFIX+"service":"app", images.PREFIX+"container-number":str(number),
        images.PREFIX+"oneoff":str(oneoff)}, Env=["SECRET=not-for-archive"]),
        State=dict(Status=state, ExitCode=0))


def point(when=TIME, stack="app", ident=FIRST, protected=False, history=False):
    with patch.object(images, "inspect", return_value={ident:FACTS} if ident else {}):
        data = images.observe(MODEL, [container(ident)] if ident else [], now=when)
    if history:
        data["services"]["app"]["replicas"][0].update(source="manifest", observed=TIME)
    data["images"] = {key:dict(value, archived=True) for key,value in data["images"].items()}
    result = meta.stack_record(Path("/opt")/stack, when, 120, dict(ARCHIVE,uncompressed_size=112),
                               dict(project=stack, files=["compose.yaml"], profiles=[], drift=None),
                               {}, [], data["services"], data["images"], mode="cold", protected=protected)
    result["completed"] = when
    result["completed_local"] = meta.local(when)
    result["verification"] = meta.verification(when)
    return result


def publish(dest, parent, record, payload=PAYLOAD):
    path = parent/"pair"
    path.write_bytes(payload)
    name = meta.validate(record)
    dest.publish(name+".tar.gz", path, fs.digest(io.BytesIO(payload)))
    dest.edit(name+".json", record)
    return name


def layer(data):
    return hashlib.sha256(data).hexdigest()


def bundle(*, tags=None, alias=False, mismatch=False, index=False):
    config = b'{"os":"linux","architecture":"amd64"}'
    ident = "sha256:"+layer(config)
    path = "blobs/sha256/"+ident[7:]
    other = b'{"os":"linux","architecture":"arm64"}' if mismatch else config
    oci = json.dumps(dict(schemaVersion=2, layers=[], config=dict(
        digest="sha256:"+layer(other), size=len(other)))).encode()
    descriptor = dict(digest="sha256:"+layer(oci), size=len(oci))
    extra = {}
    if index:
        parent = json.dumps(dict(schemaVersion=2, manifests=[descriptor])).encode()
        ident = "sha256:"+layer(parent)
        extra["blobs/sha256/"+layer(parent)] = parent
        descriptor = dict(digest=ident, size=len(parent))
    if alias:
        descriptor["annotations"] = {"org.opencontainers.image.ref.name":"moved"}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as archive:
        for name, raw in {**extra, path:config, "blobs/sha256/"+layer(other):other,
                          "blobs/sha256/"+layer(oci):oci, "manifest.json":json.dumps([dict(Config=path, Layers=[], RepoTags=tags)]).encode(),
                          "index.json":json.dumps(dict(manifests=[descriptor])).encode()}.items():
            member = tarfile.TarInfo(name)
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
    buf.seek(0)
    return buf, ident


class Manifests(Temp):
    def test_image_safety(self):
        buf, ident = bundle()
        self.assertEqual(images.inspect_archive(buf, ident, "linux/amd64")["size"], len(buf.getvalue()))
        for stream, image_id in [bundle(tags=["moved"]), bundle(alias=True), bundle(mismatch=True), (bundle()[0], SECOND)]:
            self.assertRaises(fs.Refusal, images.inspect_archive, stream, image_id, "linux/amd64")
        self.assertRaises(fs.Refusal, images.inspect_archive, bundle()[0], ident, "linux/arm64")
        images.inspect_archive(bundle()[0], ident, "linux/amd64", require_single=True)
        stream, parent = bundle(index=True)
        images.inspect_archive(stream, parent, "linux/amd64")
        with self.assertRaisesRegex(fs.Refusal, "Unknown deployed child"):
            images.inspect_archive(bundle(index=True)[0], parent, "linux/amd64", require_single=True)

    def test_v1(self):
        record = point()
        record["extension"] = {"optional":True}
        base = meta.validate(record)
        self.assertEqual(base, "stacks/app/app-20260201-060000Z")
        self.assertNotIn("not-for-archive", json.dumps(record))
        self.assertEqual(meta.validate(meta.image_record(FIRST, ARCHIVE, FACTS)), meta.library(FIRST))
        self.assertRaises(fs.Refusal, meta.validate, record, base+"x")
        for change in (dict(schema="docker-kit.backup/2"), dict(protected=1), dict(stack="../app"),
                       dict(archive=dict(record["archive"],filename="../name")),dict(images={}),
                       dict(compose=dict(record["compose"], files=["/etc/config"])),
                       dict(verification={"result":"passed"}), dict(note="bad\n"),
                       dict(storage={"./../wrong":{"type":"contents"}})):
            self.assertRaises(fs.Refusal, meta.validate, dict(record, **change))
        self.assertRaises(fs.Refusal, fs.decode, b'{"protected":true,"protected":false}')

    def test_all_deployed(self):
        rows = [container(), container(SECOND, "replica", 2, "exited"), container(name="job", oneoff=True)]
        with patch.object(images, "inspect", return_value={FIRST:FACTS, SECOND:FACTS}):
            data = images.observe(MODEL, rows, now=TIME)
        self.assertEqual(set(data["images"]), {FIRST, SECOND})
        self.assertEqual([r["state"] for r in data["services"]["app"]["replicas"]], ["running","exited"])
        self.assertEqual(data["services"]["disabled"]["replicas"], [])
        self.assertTrue(data["services"]["build"]["build"])
        limited = images.observe(MODEL, [container("wrong")])
        self.assertTrue(meta.unidentified(limited))
        self.assertEqual(meta.coverage(limited), "incomplete")
        self.assertNotIn("wrong", json.dumps(limited))
        index = dict(Id=FIRST, Os="linux", Architecture="amd64", Size=10, Created=TIME,
                     Descriptor=dict(mediaType="application/vnd.oci.image.index.v1+json", digest=FIRST))
        data = images.observe(MODEL, [dict(container(), ImageInfo=index)])
        self.assertTrue(data["images"][FIRST]["platform_uncertain"])

    def test_history(self):
        self.init()
        base = Path("/opt/app")
        self.assertEqual(images.history(base, []), (None, None))
        publish(self.dest, self.base, meta.image_record(FIRST, ARCHIVE, FACTS))
        publish(self.dest, self.base, point())
        publish(self.dest, self.base, point("2026-06-12T00:00:00Z", history=True))
        publish(self.dest, self.base, point("2026-10-12T00:00:00Z", ident=None))
        catalog = meta.Catalog(self.dest)
        self.assertFalse(catalog.errors)
        self.assertEqual(catalog.latest("app").data["started"], TIME)
        services, _, live = images.collect(base, MODEL, [], [catalog], lambda _:None)
        self.assertFalse(live)
        item = services["app"]["replicas"][0]
        self.assertEqual((item["observed"], item["source"]), (TIME,"manifest"))
        current = {"services":{"app":{"image":"app:v2"},"worker":{"build":{}}}}
        history, _, _ = images.collect(base,current,[],[catalog],lambda _:None)
        self.assertEqual(set(history), {"app","worker"})
        self.assertEqual(history["app"]["image"], "app:v2")
        self.assertEqual(history["app"]["replicas"][0]["image"],"app:v1")
        history, _, _ = images.collect(base,{"services":{}},[],[catalog],lambda _:None)
        self.assertTrue(history["app"]["historical_only"])
        with patch.object(images, "inspect", return_value={SECOND:FACTS}):
            record = images.observe(MODEL, [container(SECOND)])
        repo.save(images.last_path(base), dict(record, path=str(base)))
        services, _, _ = images.collect(base, MODEL, [], [catalog], lambda _:None)
        item = services["app"]["replicas"][0]
        self.assertEqual((item["image_id"], item["source"]), (SECOND,"monitor"))
        self.assertEqual(item["observed"], record["observed"])

    def test_untrustworthy_inventory(self):
        self.init()
        publish(self.dest, self.base, point())
        self.assertEqual(meta.Catalog(self.dest).affected, {"app"})
        image = publish(self.dest, self.base, meta.image_record(FIRST, ARCHIVE, FACTS))
        self.assertFalse(meta.Catalog(self.dest).errors)
        (self.root/(image+".tar.gz")).write_bytes(b"truncated")
        catalog = meta.Catalog(self.dest)
        self.assertTrue(catalog.errors)
        self.assertEqual(catalog.affected, {"app"})
        self.assertFalse(catalog.images[FIRST].usable)
