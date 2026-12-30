# File:        tests/test_restore.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise guarded extraction, deliberate mapping, interruption and tag planning.
# SPDX-License-Identifier: 0BSD
from contextlib import redirect_stderr, redirect_stdout
import errno
import io
import os
from pathlib import Path
import tarfile
from types import SimpleNamespace
from unittest.mock import patch

from test_manifests import FIRST, SECOND, point
from test_repository import Temp

import backup_run as run
import manifests as meta
import receiver as fs
import restore
import restore_images as images
import restore_tree as tree

DIR = tarfile.DIRTYPE
FILE = tarfile.REGTYPE
LINK = tarfile.SYMTYPE
HARD = tarfile.LNKTYPE
FILES = [("app", DIR), ("app/compose.yaml", FILE, b"services: {}\n")]
CONTROL = [("app/.docker-kit", DIR), ("app/.docker-kit/state.json", FILE, b'{"keep":true}')]
LINKS = [("app/link", LINK, "/outside"),("app/relative", LINK, "../relative")]
MAPPED = [("app/data",DIR),("app/data/db",FILE,b"database")]


def fixture(members=(), inputs=None, storage=None, base=FILES):
    output = io.BytesIO()
    size = 0
    with tarfile.open(fileobj=output,mode="w:gz") as gz:
        for name, kind, *value in [*base,*members]:
            item = tarfile.TarInfo(name)
            item.type = kind
            item.uid, item.gid = os.geteuid(), os.getegid()
            item.mode = 0o750 if kind == DIR else 0o640
            if kind == FILE:
                item.size = len(value[0])
                size += item.size
                gz.addfile(item,io.BytesIO(value[0]))
            else:
                if value:
                    item.linkname = value[0]
                gz.addfile(item)
    record = point(ident=None)
    record["storage"] = storage or {}
    if inputs:
        record["compose"]["files"] = inputs
    output.seek(0)
    record["archive"].update(**fs.digest(output),uncompressed_size=size)
    meta.validate(record)
    return record, output.getvalue()


def content():
    return {"./data":dict(type="symlink",backup="contents",target="/external",size=8,kind="directory")}


class Trees(Temp):
    def setUp(self):
        super().setUp()
        self.stack = self.base/"restored"
        self.extra = self.base/"external"
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(redirect_stdout(io.StringIO()))

    def unpack(self, members=(), **options):
        data, raw = fixture(members, **options)
        dest = tree.Tree(data, self.stack, {})
        dest.capacity()
        held = dest.inspect(io.BytesIO(raw))
        with dest.reserve(held,"abc"):
            dest.inspect(io.BytesIO(raw),write=True)
            dest.finish(held)

    def test_refuse_conflicts_and_traversal(self):
        for bad in [[("app/../other", FILE,b"")],[("/absolute",DIR)],[("app//a",DIR)],[("app/./a",DIR)],
                    [("other",DIR)], [("app/link",LINK,"../"),("app/link/a",FILE,b"x")],
                    [("app/link",LINK,"/tmp"),("app/other",HARD,"app/link")],
                    [("app/other",HARD,"/outside")], [("app/missing/file",FILE,b"")],
                    [("app/bad",tarfile.FIFOTYPE)], [("app/compose.yaml.incomplete",FILE,b"")],
                    [("app/.docker-kit",LINK,"/outside")], [("app/compose.yaml",FILE,b"x")],
                    [*CONTROL, ("app/.docker-kit/restore-incomplete.json", FILE,b"{}")]]:
            with self.subTest(bad=bad):
                self.assertRaises((fs.Refusal,tarfile.TarError),self.unpack,bad)
                self.assertFalse(self.stack.exists())
        self.assertRaises(fs.Refusal,self.unpack, base=[("app",DIR)])
        self.assertRaises(fs.Refusal,self.unpack, MAPPED,
                          storage={"./data":dict(type="mountpoint",backup="mountpoint",size=0,kind="directory")})

    def test_restore_state_and_publication_order(self):
        files = ["compose.yaml","compose.override.yaml","extra.yaml"]
        others = [(f"app/{n}",FILE,b"# preserved") for n in files[1:]]
        ordered = []
        original = fs.publish
        def publish(fd,tmp,name):
            ordered.append(name)
            original(fd,tmp,name)
        with patch.object(fs,"publish",side_effect=publish):
            self.unpack([*CONTROL,*LINKS,*others,("app/file",FILE,b"exact"),("app/hard",HARD,"app/file")],
                        inputs=files)
        self.assertEqual(ordered, ["restore-incomplete.json",files[1],files[2],files[0]])
        self.assertEqual((self.stack/"relative").readlink(),Path("../relative"))
        self.assertEqual((self.stack/"link").readlink(),Path("/outside"))
        self.assertTrue((self.stack/"file").samefile(self.stack/"hard"))
        self.assertEqual((self.stack/"file").stat().st_mode & 0o777,0o640)
        self.assertEqual((self.stack/".docker-kit/state.json").read_bytes(),b'{"keep":true}')
        self.assertFalse(run.incomplete(self.stack))
        self.assertRaises(fs.Refusal,tree.Target,self.stack)

    def test_interruption(self):
        data, raw = fixture([*CONTROL,("app/compose.override.yml",FILE,b"keep")])
        dest = tree.Tree(data, self.stack, {})
        held = dest.inspect(io.BytesIO(raw))
        with self.assertRaises(run.Interrupted), dest.reserve(held,"abc"):
            dest.inspect(io.BytesIO(raw),write=True)
            raise run.Interrupted(15)
        self.assertTrue(run.incomplete(self.stack))
        for item in held:
            self.assertTrue((self.stack/(item.name+".incomplete")).is_file())
            self.assertFalse((self.stack/item).exists())
        self.assertTrue((self.stack/".docker-kit/state.json").exists())
        self.assertRaises(fs.Refusal,run.Stack,self.stack)

    def test_map(self):
        data, raw = fixture(MAPPED,storage=content())
        self.assertRaises(fs.Refusal,tree.Tree,data,self.stack,{Path("missing"):self.extra})
        self.assertRaises(fs.Refusal,tree.Tree,data,self.stack,{Path("data"):self.stack})
        self.extra.mkdir()
        self.assertRaises(fs.Refusal,tree.Tree,data,self.stack,{Path("data"):self.extra})
        self.extra.rmdir()
        self.extra.symlink_to(self.base)
        self.assertRaises((fs.Refusal,OSError),tree.Tree,data,self.stack,{Path("data"):self.extra})
        self.extra.unlink()
        dest = tree.Tree(data,self.stack,{Path("data"):self.extra})
        dest.capacity()
        held = dest.inspect(io.BytesIO(raw))
        with dest.reserve(held,"abc"):
            dest.inspect(io.BytesIO(raw),write=True)
            dest.finish(held)
        self.assertEqual((self.stack/"data").readlink(),self.extra)
        self.assertEqual((self.extra/"db").read_bytes(),b"database")

    def test_decisions(self):
        data, _ = fixture(MAPPED,storage=content())
        args = SimpleNamespace(manifest="./source.json",destination=str(self.stack),map=[],local=False)
        self.assertRaises(fs.Refusal,restore.selection,args,data)
        args.map = ["./data=/mnt/data"]*2
        self.assertRaises(ValueError,restore.selection,args,data)
        for path in ("/","/etc/cron.d/new","/usr/bin/new","/var/spool/cron","/tmp/../bad","/opt/.ssh/key"):
            self.assertRaises(fs.Refusal,tree.safe_target,Path(path))
        args.map = []
        args.local = True
        self.assertEqual(restore.selection(args,data),(self.stack,{}))

    def test_metadata_errors(self):
        data, _ = fixture()
        dest = tree.Tree(data, self.stack, {})
        with self.base.joinpath("file").open("wb") as file:
            entry = tarfile.TarInfo("name")
            entry.uid, entry.gid = os.getuid(), os.getgid()
            with patch.object(os,"fchown",side_effect=OSError(errno.EPERM,"test")):
                self.assertRaises(OSError,dest.metadata,file.fileno(),entry)
                dest.loss = True
                dest.metadata(file.fileno(),entry)
                self.assertTrue(dest.warnings)
            with patch.object(os,"fchmod",side_effect=OSError(errno.EIO,"test")):
                self.assertRaises(OSError,dest.metadata,file.fileno(),entry)
            entry.pax_headers["SCHILY.xattr.security.capability"] = "ignored"
            with patch.object(os,"setxattr") as setxattr:
                dest.metadata(file.fileno(),entry)
                setxattr.assert_not_called()

    def test_read_only_and_no_engine(self):
        data, raw = fixture(MAPPED,storage=content())
        manifest = self.base/"backup.json"
        manifest.write_bytes(fs.encode(data))
        path = self.base/data["archive"]["filename"]
        path.write_bytes(raw)
        args = SimpleNamespace(manifest=str(manifest),destination=str(self.stack),map=[],local=True,yes=False,
                               no_images=True,dry_run=True,allow_metadata_loss=False,verify=True)
        with patch.object(images.native,"run",side_effect=AssertionError("Docker")), patch.object(restore,"postcheck"):
            self.assertEqual(restore.restore(args),0)
            self.assertFalse(self.stack.exists())
            args.dry_run=False
            with patch.object(restore.status,"confirm",return_value=False):
                self.assertRaises(fs.Refusal,restore.restore,args)
            self.assertFalse(self.stack.exists())
            args.yes=True
            path.write_bytes(raw[:-1]+b"x")
            self.assertRaises((fs.Refusal,OSError),restore.restore,args)
            self.assertFalse(self.stack.exists())
            path.write_bytes(raw)
            self.assertEqual(restore.restore(args),0)
        self.assertEqual((self.stack/"data/db").read_bytes(),b"database")
        self.assertFalse((self.stack/"data").is_symlink())

    def test_conflicts(self):
        data = point()
        instance = dict(Args=None,Id=FIRST,Os="linux",Architecture="amd64")
        args = SimpleNamespace(offline=True, no_images=False, yes=True,dry_run=False)
        with patch.object(images,"inspect",side_effect=lambda ref:instance if ref == FIRST else {"Id":SECOND}), (
                patch.object(images.native,"inventory",return_value=[])), patch.object(images,"engine") as engine:
            recovery = images.Recovery(data,"",self.base,args)
            self.assertEqual(recovery.pins,{"app":FIRST})
            self.assertEqual(recovery.before,{"docker.io/library/app:v1":SECOND})
            recovery.apply()
            engine.assert_not_called()
        data["services"]["app"]["replicas"].append(dict(data["services"]["app"]["replicas"][0],image_id=SECOND))
        data["images"][SECOND] = data["images"][FIRST]
        with patch.object(images,"inspect",side_effect=lambda ref:dict(instance,Id=ref)):
            recovery = images.Recovery(data,"",self.base,args)
            self.assertTrue(recovery.manual)
            self.assertTrue(recovery.blockers)
            self.assertEqual(recovery.tags,{})

    def test_placeholder_cannot_satisfy_canary(self):
        storage = {"./data":dict(type="contents",backup="contents",size=0,kind="directory",canary=".ok"),
                   "./data/.ok":dict(type="mountpoint",backup="mountpoint",size=0,kind="file")}
        self.assertRaises(fs.Refusal,self.unpack,[("app/data",DIR),("app/data/.ok",FILE,b"")],storage=storage)
        storage["./data/.ok"]["omitted"] = True
        self.unpack([("app/data",DIR)],storage=storage)
        self.assertFalse((self.stack/"data/.ok").exists())

    def test_historical_library_arrival(self):
        data = point(history=True)
        item = data["images"][FIRST]
        item.update(archived=False,image_size=-1)
        self.assertRaises(fs.Refusal,meta.validate,data)
        item["image_size"] = 100
        meta.validate(data)
        args = SimpleNamespace(offline=True,no_images=False,dry_run=False)
        with patch.object(images,"inspect",return_value=None), patch.object(
                images.Recovery,"library_pair",return_value=("library","available")):
            plan = images.Recovery(data,"",self.base,args)
            self.assertIn(FIRST,plan.paths)
            self.assertTrue(plan.manual)
            self.assertFalse(plan.network)

    def test_later_library_for_another_platform_child(self):
        from test_manifests import ARCHIVE, FACTS
        data = point()
        item = data["images"][FIRST]
        item.update(archived=False,limitation="capacity",selected_manifest=SECOND)
        args = SimpleNamespace(offline=True,no_images=False,dry_run=True)
        library = meta.image_record(FIRST,ARCHIVE,dict(FACTS,selected_manifest="sha256:"+"d"*64))
        with patch.object(images,"inspect",return_value=None), patch.object(
                images.repo,"call",return_value={"data":library,"stamp":[ARCHIVE["size"]]}):
            with self.assertRaisesRegex(fs.Refusal,"Exact image unavailable"):
                images.Recovery(data,"",self.base,args)

    def test_unqualified_image_index(self):
        from test_manifests import ARCHIVE, FACTS
        data = point()
        data["services"] = {"app": data["services"]["app"]}
        data["images"][FIRST] = dict(archived=False, limitation="unavailable")
        meta.validate(data)
        args = SimpleNamespace(offline=True, no_images=False, dry_run=True)
        for arch in ("amd64", "arm64"):
            index = dict(Id=FIRST, Os="linux", Architecture=arch, Descriptor=dict(
                mediaType="application/vnd.oci.image.index.v1+json", digest=FIRST))
            with patch.object(images, "inspect", return_value=index):
                self.assertRaisesRegex(fs.Refusal, "platform", images.Recovery, data, "", self.base, args)
            library = meta.image_record(FIRST, ARCHIVE, dict(FACTS, platform="linux/"+arch, selected_manifest=SECOND))
            with patch.object(images, "inspect", return_value=None), patch.object(
                    images.repo, "call", return_value={"data":library, "stamp":[ARCHIVE["size"]]}):
                self.assertRaisesRegex(fs.Refusal, "Exact image unavailable", images.Recovery, data, "", self.base, args)
        # An exact classic config ID already identifies one immutable image.
        with patch.object(images, "inspect", return_value=dict(Id=FIRST, Os="linux", Architecture="amd64")):
            self.assertTrue(images.Recovery(data, "", self.base, args).exact(FIRST))

    def test_final_tag_race(self):
        data = point()
        args = SimpleNamespace(offline=True,no_images=False,dry_run=False,yes=True)
        instance = dict(Id=FIRST,Os="linux",Architecture="amd64")
        tags = {"docker.io/library/app:v1":FIRST}
        with patch.object(images,"identity",side_effect=tags.get), patch.object(images,"inspect",return_value=instance):
            plan = images.Recovery(data,"",self.base,args)
            extra = "docker.io/library/other:v1"
            plan.tags[extra] = FIRST
            plan.before[extra] = None
            with patch.object(images,"engine",side_effect=lambda cmd:tags.update({extra:FIRST,"docker.io/library/app:v1":SECOND})):
                self.assertRaises(fs.Refusal,plan.apply)

    def test_history_cannot_pull_a_tag(self):
        data = point(history=True)
        data["images"][FIRST].update(archived=False,repository_digests=["registry/app:latest"])
        self.assertRaises(fs.Refusal,meta.validate,data)
        args = SimpleNamespace(offline=False,no_images=False,yes=True,dry_run=False)
        with patch.object(images,"inspect",return_value=None), patch.object(images,"engine") as engine:
            self.assertRaises(fs.Refusal,images.Recovery,data,"",self.base,args)
            engine.assert_not_called()

    def test_pull_requires_digest_and_platform(self):
        data = point()
        args = SimpleNamespace(offline=True,no_images=False,yes=True,dry_run=False)
        with patch.object(images,"inspect",return_value=None):
            self.assertRaises(fs.Refusal,images.Recovery,data,"",self.base,args)
            args.offline=False
            recovery=images.Recovery(data,"",self.base,args)
            with patch.object(images,"engine") as engine, patch.object(recovery,"exact",return_value=False):
                self.assertRaises(fs.Refusal,recovery.apply)
            engine.assert_called_once_with(["pull","--platform","linux/amd64","registry/app@"+FIRST])

    def test_held_hardlinks_and_nested_timestamps(self):
        files = ["compose.yaml","other/deployment.yaml"]
        self.unpack([("app/other",DIR), ("app/other/deployment.yaml",HARD,"app/compose.yaml"),
                     ("app/second",HARD,"app/compose.yaml")], inputs=files)
        self.assertEqual((self.stack/"other").stat().st_mtime_ns,0)
        self.assertTrue((self.stack/files[1]).samefile(self.stack/files[0]))
        self.assertTrue((self.stack/"second").samefile(self.stack/files[0]))

    def test_metadata_downgrade_continues(self):
        data, _ = fixture()
        dest = tree.Tree(data, self.stack, {}, allow_loss=True)
        with self.base.joinpath("file").open("wb") as file:
            entry = tarfile.TarInfo("name")
            entry.mode = 0o640
            with patch.object(os,"fchown",side_effect=OSError(errno.ENOTSUP,"test")), patch.object(tree,"acl") as acl:
                dest.metadata(file.fileno(),entry)
                self.assertEqual(os.fstat(file.fileno()).st_mode & 0o777,0o640)
                acl.assert_called_once_with(file.fileno(), entry, "access")

    def test_postcheck_exact_inputs(self):
        data,_ = fixture(inputs=["compose.yaml","other/extra.yml"])
        instance = tree.Tree(data,self.stack,{})
        recovery = SimpleNamespace(args=SimpleNamespace(no_images=False),manual=True)
        with patch.object(restore.run,"Stack",return_value=SimpleNamespace(files=[self.stack/"compose.yaml"])):
            self.assertRaisesRegex(fs.Refusal,"file set",restore.prerequisites,instance,recovery)
        with patch.object(restore,"prerequisites",side_effect=fs.Refusal("missing storage")),redirect_stdout(io.StringIO()) as out:
            restore.postcheck(instance,recovery)
            self.assertNotIn("up -d",out.getvalue())
            self.assertIn("outstanding",out.getvalue())
        data["storage"] = {"./mounted":dict(type="mountpoint",backup="mountpoint",kind="file",size=0,source="/bad\nline")}
        self.assertRaises(fs.Refusal,meta.validate,data)
