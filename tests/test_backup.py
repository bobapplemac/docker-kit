# File:        tests/test_backup.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Backup selection, exit precedence and partial evidence tests.
# SPDX-License-Identifier: 0BSD
import io
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

from test_repository import Temp

import backup
import backup_run as run
import backup_status as status
import distribution
import repository


class Selection(Temp):
    def test_exits(self):
        for codes, expected in (([],0), ([0,0],0), ([1,2,5],5), ([1,5,0],3), ([2,1],2), ([2,4],4),
                                ([0,130,5],130), ([143],143), ([0, 143],143), ([1,3],3)):
            self.assertEqual(status.combine(codes), expected)
        for flag in ("--hot", "--allow-drift", "--force", "--yes", "--level", "--json", "--dest"):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as fail:
                backup.parser("backup").parse_args(["app",flag])
            self.assertEqual(fail.exception.code, 2)

    def test_missing_producer_precedes_downtime(self):
        with patch.object(backup.os, "access", side_effect=lambda name, flags:name != "/usr/bin/pigz"), (
                patch.object(run, "Deployment", side_effect=AssertionError("deployment"))):
            self.assertRaisesRegex(repository.Refusal, "pigz", backup.capture, None, None, None, None)

    def test_bulk(self):
        def stack(base):
            return SimpleNamespace(base=base, policy=dict(enabled=base.name != "skip",
                    tags=["daily","db"] if base.name == "db" else []),
                    state=SimpleNamespace(ignored=base.name == "ignore"))
        for name in ("skip","empty","db","ignore"):
            directory = self.base/name
            directory.mkdir()
            (directory/"compose.yaml").write_bytes(b"fixture")
        def check(flags, names, expected):
            seen = []
            def execute(selected, args):
                seen.append(selected.base.name)
                return 1 if selected.base.name == "empty" else 0
            with patch.object(run, "Stack", stack), patch.object(backup, "one", execute), (
                    redirect_stderr(io.StringIO())):
                args = backup.parser("backup").parse_args(flags.split())
                self.assertEqual(backup.backups(self.base, args), expected)
            self.assertEqual(seen, names)
        check("--all", ["db", "empty"], 3)
        check("--tag daily --tag db --tag missing", ["db"], 0)
        check("--tag missing", [], 2)
        check("skip", ["skip"], 0)
        check("ignore", ["ignore"], 0)

    def test_shared_capacity(self):
        self.init()
        result = status.Attempt("backup", True, "demo")
        item = distribution.Target("test", self.dest, result)
        batch = distribution.Distribution.__new__(distribution.Distribution)
        batch.targets = [item]
        batch.current = True
        batch.stage = repository.Stage(dict(path=str(self.root),min_free_space="0"))
        available = self.dest.info["available"]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertRaises(repository.Refusal, batch.capacity, SimpleNamespace(estimate=available//2+1), True)
        self.assertEqual(item.result.result, 5)

    def test_record(self):
        result = status.Attempt("backup", False, "stack", self.dest)
        self.assertFalse(status.interrupted(repository.local(result.path)))
        result.finish(0, uncompressed_size=123)
        result = status.Attempt("backup", False, "stack", self.dest)
        result.finish(143)
        saved = repository.local(result.path)
        self.assertEqual(saved["last_size"],123)
        self.assertEqual(saved["state"],"interrupted")
        self.assertIsNotNone(saved["last_success"])
        self.assertTrue(status.interrupted(dict(saved, state="running", process=["old-boot",1,"1"])))

class Publication(Temp):
    def setUp(self):
        super().setUp()
        from test_manifests import ARCHIVE, FACTS, FIRST, point, publish
        import manifests
        self.init()
        self.spec.update(min_free_space="0",default=True)
        self.image = publish(self.dest, self.base, manifests.image_record(FIRST, ARCHIVE, FACTS))
        self.example = point()
        self.result = status.Attempt("backup",False,"app")
        self.args = backup.parser("backup").parse_args(["app"])
        self.stack = SimpleNamespace(base=Path("/opt/app"),policy=dict(
            destinations=dict(good=self.spec), targets=["default"],tags=[], compression={},
            staging=dict(path=str(self.base/"staging"), min_free_space="0")))
        self.layout = SimpleNamespace(separate=lambda _:None,excluded=[])
        self.deploy = SimpleNamespace(full={},rows=[],layout=self.layout,compose=self.example["compose"])
        self.inv = SimpleNamespace(estimate=1024, storage={})
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(redirect_stdout(io.StringIO()))

    def plan(self):
        batch = distribution.Distribution(self.stack,self.args,self.result)
        batch.preflight(self.layout)
        with patch.object(distribution.images, "collect", return_value=(self.example["services"],
                                                                       self.example["images"],True)):
            batch.plan_images(self.deploy)
        return batch

    def test_missing_shared_stage_or_subtree(self):
        missing = self.base/"missing"
        policy = self.stack.policy
        policy["destinations"]["unused"] = dict(path=str(missing))
        policy["staging"]["path"] = str(missing)
        self.assertRaises(repository.Refusal, self.plan)
        self.assertFalse(missing.exists())
        missing.mkdir()
        self.assertRaises(repository.Refusal, self.plan)
        self.assertFalse(list(missing.iterdir()))
        policy["staging"]["path"] = str(missing/"stage")
        self.assertRaises(repository.Refusal, self.plan)
        policy["staging"]["path"] = str(self.root)
        self.assertIsNotNone(self.plan().stage.shared)
        (self.root/"stacks/app").touch()
        self.assertRaises(repository.Refusal, self.plan)

    def test_alias_and_changed_ownership(self):
        self.stack.policy["destinations"]["alias"] = dict(self.spec, require_mount=True)
        self.args.target = ["good"]
        self.assertRaises(ValueError,self.plan)
        self.stack.policy["destinations"].pop("alias")
        self.stack.policy["staging"]["path"] = str(self.root)
        batch = self.plan()
        (self.root/".docker-kit.json").unlink()
        with self.assertRaises(repository.Refusal), batch.stage.use():
            self.fail("Unauthorized writes to shared staging")

    def test_corrupt_at_handoff(self):
        import maintenance
        from test_manifests import FIRST, ARCHIVE, PAYLOAD
        batch = self.plan()
        batch.capacity(self.inv,True)
        with batch.stage.use() as work:
            batch.deliver_images(work, 1024)
            path = self.root/(self.image+".tar.gz")
            path.write_bytes(b"X"*path.stat().st_size)
            pair = distribution.meta.Catalog(self.dest).images[FIRST]
            self.assertRaises(repository.Refusal,maintenance.verify_one,self.dest,pair,False)
            batch.capacity(self.inv)
            (work.path/"stack.tar.gz").write_bytes(PAYLOAD)
            batch.publish(work, dict(ARCHIVE,uncompressed_size=11),self.inv,self.deploy,"cold")
            self.assertEqual(batch.close(),3)
        catalog = distribution.meta.Catalog(self.dest)
        self.assertEqual(catalog.images[FIRST].integrity, "failed")
        point = catalog.latest("app")
        self.assertEqual(point.integrity, "verified")
        self.assertEqual(point.data["images"][FIRST]["limitation"], "damaged")
        self.assertIn("app", catalog.affected)

    def test_image_check_interrupted_during_stack_commit(self):
        from test_manifests import FIRST, ARCHIVE, PAYLOAD
        batch = self.plan()
        dest = batch.viable[0].dest
        original = dest.commit_pair
        meta = distribution.meta
        def race(name, data, stamp, proofs):
            if proofs:
                pair = meta.Catalog(self.dest).images[FIRST]
                dest.checked(pair,meta.verification(meta.utc(),pair.verification,interrupted=True))
            original(name,data,stamp,proofs)
        with batch.stage.use() as work, patch.object(dest,"commit_pair",side_effect=race) as commit:
            batch.deliver_images(work, 1024)
            (work.path/"stack.tar.gz").write_bytes(PAYLOAD)
            batch.publish(work,dict(ARCHIVE,uncompressed_size=11),self.inv,self.deploy,"cold")
            self.assertEqual(commit.call_count,2)
            self.assertEqual(batch.close(),3)
        point = meta.Catalog(self.dest).latest("app")
        self.assertEqual(point.data["images"][FIRST]["limitation"],"unverified")

    def test_historical_platform(self):
        from test_manifests import SECOND, FIRST, FACTS, point
        previous = point(ident=SECOND, history=True)
        previous["images"][SECOND]["selected_manifest"] = FIRST
        for platform in ("linux/arm64", "linux/amd64"):
            batch = distribution.Distribution(self.stack,self.args,self.result)
            batch.preflight(self.layout)
            facts = {SECOND:dict(FACTS,platform=platform)}
            with patch.object(distribution.images, "inspect",return_value=facts), patch.object(
                    distribution.images, "collect", return_value=(previous["services"],previous["images"],False)):
                batch.plan_images(self.deploy)
            if platform == "linux/arm64":
                self.assertNotIn(SECOND,batch.local)
                self.assertFalse(batch.viable[0].images[SECOND]["archived"])
            else:
                self.assertEqual(batch.local[SECOND]["selected_manifest"],FIRST)

    def test_cross_destination_conflicting_children(self):
        from test_manifests import FIRST, SECOND, ARCHIVE, FACTS, publish
        other = repository.Repository(dict(path=str(self.base/"alt"),min_free_space="0",default=True))
        other.initialize(other.describe())
        self.stack.policy["destinations"]["second"] = other.spec
        publish(other,self.base,distribution.meta.image_record(
            FIRST,ARCHIVE,dict(FACTS,platform="linux/arm64",selected_manifest=SECOND)))
        self.example["images"][FIRST].clear()
        batch = self.plan()
        for item in batch.viable:
            self.assertEqual(item.images[FIRST]["limitation"],"platform")
            self.assertFalse(item.proofs)

    def test_staging_failure_preserves_source_proof(self):
        from test_manifests import FIRST
        batch = self.plan()
        batch.local.clear()
        with batch.stage.use() as work:
            original = Path.open
            def full(path, *args, **kwargs):
                if path == work.path/"image.tar.gz":
                    raise OSError("No space left")
                return original(path,*args,**kwargs)
            with patch.object(Path,"open",full):
                self.assertRaises(repository.Refusal,batch.stage_image,work,FIRST,1<<20)
            self.assertTrue(batch.viable[0].images[FIRST]["archived"])
            self.assertIn(self.image,batch.viable[0].proofs)

    def test_oversized_digest_lists(self):
        from test_manifests import SECOND, ARCHIVE, PAYLOAD, FACTS, point
        meta = distribution.meta
        self.example = point(ident=SECOND)
        digests = ["registry/"+str(i)+"x"*185+"@"+SECOND for i in range(8200)]
        self.example["images"][SECOND]["repository_digests"] = digests
        batch = self.plan()
        record = meta.image_record(SECOND,ARCHIVE,dict(FACTS,repository_digests=digests))
        with batch.stage.use() as work:
            path = work.path/"image.tar.gz"
            path.write_bytes(PAYLOAD)
            with patch.object(batch,"stage_image",return_value=(path,record)):
                batch.deliver_images(work, 1024)
            (work.path/"stack.tar.gz").write_bytes(PAYLOAD)
            batch.publish(work,dict(ARCHIVE,uncompressed_size=11),self.inv,self.deploy,"cold")
            self.assertEqual(batch.close(),0)
        catalog = meta.Catalog(self.dest)
        self.assertFalse(catalog.errors)
        self.assertEqual(catalog.images[SECOND].data["repository_digests"],[])

    def test_lost_publication(self):
        from test_manifests import ARCHIVE,PAYLOAD
        batch = self.plan()
        with batch.stage.use() as work:
            batch.deliver_images(work, 1024)
            batch.capacity(self.inv)
            target = batch.viable[0].dest
            publish = target.publish
            def lose(name, path, digest):
                stamp = publish(name,path,digest)
                (self.root/name).unlink()
                return stamp
            (work.path/"stack.tar.gz").write_bytes(PAYLOAD)
            with patch.object(target,"publish",lose):
                batch.publish(work,dict(ARCHIVE,uncompressed_size=11),self.inv,self.deploy,"cold")
        self.assertEqual(batch.close(),5)
        self.assertFalse((self.root/(batch.name+".json")).exists())

    def test_independent_targets(self):
        from test_manifests import FIRST, PAYLOAD, ARCHIVE
        second = repository.Repository(dict(path=str(self.base/"elsewhere"),min_free_space="0",default=True))
        second.initialize(second.describe())
        self.stack.policy["destinations"]["second"] = second.spec
        for failure in ("staging","export"):
            batch = self.plan()
            with batch.stage.use() as work, patch.object(batch,"stage_image",side_effect=OSError("simulated")) as save:
                if failure == "staging":
                    with patch.object(work, "check", return_value=dict(work.check(), available=4<<20)):
                        batch.deliver_images(work, 1024)
                    save.assert_not_called()
                else:
                    batch.deliver_images(work, 1024)
                    save.assert_called_once()
                batch.capacity(self.inv)
                good, limited = batch.viable
                self.assertTrue(good.images[FIRST]["archived"])
                self.assertFalse(limited.images[FIRST]["archived"])
                self.assertEqual(limited.images[FIRST]["limitation"], "capacity" if failure=="staging" else failure)
                if failure=="staging":
                    continue
                (work.path/"stack.tar.gz").write_bytes(PAYLOAD)
                batch.publish(work,dict(ARCHIVE,uncompressed_size=11),self.inv,self.deploy,"cold")
                self.assertEqual(batch.close(),3)
                self.assertEqual((good.result.result, limited.result.result),(0,3))
                self.assertTrue(limited.result.data["data_preserved"])
                self.assertEqual(limited.result.data["image_coverage"], "incomplete")

    def test_independent_capacity(self):
        from test_manifests import FIRST
        second = repository.Repository(dict(path=str(self.base/"elsewhere"),min_free_space="0",default=True))
        second.initialize(second.describe())
        self.stack.policy["destinations"]["second"] = second.spec
        for reverse in (False,True):
            batch = self.plan()
            for item in batch.viable:
                item.dest.info["available"] = 500 << 20
                if item.name == "second":
                    item.needed[FIRST] = 450 << 20
            if reverse:
                batch.targets.reverse()
            with patch.object(batch.stage,"inspect",return_value=dict(batch.stage.before,available=500<<20)):
                batch.capacity(SimpleNamespace(estimate=100<<20),True)
            self.assertEqual({i.name for i in batch.viable},{"good","second"})
            self.assertTrue(next(i.result.data["warnings"] for i in batch.viable if i.name=="second"))

    def test_lost_stack_directory(self):
        batch = self.plan()
        with batch.stage.use() as work:
            batch.deliver_images(work, 1024)
            (self.root/"stacks/app").touch()
            self.assertRaises(repository.Refusal,batch.capacity,self.inv)
        self.assertEqual(batch.close(),5)

    def test_late_space_loss(self):
        batch = self.plan()
        batch.stage.spec["min_free_space"] = "40M"
        with batch.stage.use() as work:
            target = batch.viable[0]
            with patch.object(target.dest,"request",return_value=dict(target.dest.info,available=41<<20)):
                self.assertRaises(repository.Refusal,batch.writing,target,100,work)
