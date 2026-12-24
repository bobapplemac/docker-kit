# File:        tests/test_backup_status.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Compare reports, schedules, notification transitions and operational markers.
# SPDX-License-Identifier: 0BSD
from contextlib import redirect_stdout, redirect_stderr
import copy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from test_manifests import ARCHIVE, FIRST, FACTS, TIME, point, publish
from test_repository import Temp

import backup
import backup_inventory as library
import backup_monitor as monitor
import backup_policy as policy
import backup_run as run
import backup_status as status
import config
import maintenance
import manifests as meta
import repository as repo

ROOT = Path(__file__).resolve().parents[1]


class Reports(Temp):
    def setUp(self):
        super().setUp()
        self.init()
        self.enterContext(patch.object(status.schedule,"CRON",self.base/"schedule"))
        defaults = copy.deepcopy(policy.DEFAULTS)
        self.values = defaults
        self.thresholds = defaults["monitor"]["backup"]
        self.policy = defaults["backup"]
        self.policy.update(enabled=True,destinations={"primary":dict(self.spec,default=True)})
        self.stack = SimpleNamespace(base=Path("/opt/app"),policy=self.policy,
                                     state=SimpleNamespace(ignored=False,values=defaults))
        self.enterContext(patch.object(run,"host",return_value=SimpleNamespace(values=defaults)))
        self.enterContext(patch.object(run,"discover",return_value=[self.stack.base]))
        self.enterContext(patch.object(run,"Stack",return_value=self.stack))
        self.only = SimpleNamespace(stack=None,target=None,action="status")
        self.now = datetime.now(timezone.utc)
        self.scope = maintenance.Selection(Path("/opt"),self.only)

    def evaluate(self,save=False):
        return monitor.evaluate(self.scope,datetime.now(timezone.utc),save)

    def test_inventory(self):
        publish(self.dest,self.base,meta.image_record(FIRST,ARCHIVE,FACTS))
        publish(self.dest,self.base,dict(point(),protected=True,note="approved",tags=["daily"]))
        publish(self.dest,self.base,point("2026-09-12T00:00:00Z",history=True))
        refs = library.inventory(self.dest,["primary"],None,True)["records"]
        self.assertEqual(len(refs),1)
        self.assertEqual((refs[0]["reference_count"],refs[0]["tags"]),(2,["app:v1"]))
        rows = library.inventory(self.dest,["primary"],None,False)["records"]
        self.assertEqual((rows[1]["protected"],rows[1]["tags"],rows[1]["note"]),(True,["daily"],"approved"))
        self.assertEqual(rows[1]["size"], ARCHIVE["size"])
        self.assertTrue(rows[1]["restore"].startswith("docker-restore "))
        self.assertFalse(repo.STATE.exists())

    def test_component_aggregation(self):
        older = "2026-01-20T06:00:00Z"
        image = dict(meta.image_record(FIRST,ARCHIVE,FACTS),verification=meta.verification(older))
        key = publish(self.dest,self.base,image)
        name = publish(self.dest,self.base,point())
        publish(self.dest,self.base,point(stack="second"))
        def read():
            data = library.inventory(self.dest,["primary"],None,False)
            self.assertEqual(len(data["records"]),2)
            return data
        data = read()
        self.assertEqual(data["totals"]["total"],ARCHIVE["size"]*3)
        self.assertEqual([row["last_verified"] for row in data["records"]],[older,older])
        for change, expected in ((None,"unverified"), (meta.verification(TIME,interrupted=True),"unverified"),
                                 (meta.verification(TIME,reason="damaged"),"failed")):
            self.dest.edit(key+".json",dict(image,verification=change),
                           previous=meta.Catalog(self.dest).images[FIRST].previous)
            for row in read()["records"]:
                self.assertEqual(row["integrity"], expected)
                self.assertIsNone(row["last_verified"])
                self.assertEqual([item["integrity"] for item in row["components"]],["verified",expected])
        (self.root/(name+".tar.gz")).unlink()
        self.assertEqual([r["integrity"] for r in read()["records"]],["incomplete","failed"])
        missing = read()["records"][0]
        self.assertIsNone(missing["size"])
        self.assertIn("0 B",library.summary("app",[missing]))
        self.assertIn("12 B expected",library.details(missing,False))
        (self.root/(key+".tar.gz")).unlink()
        self.assertEqual([r["integrity"] for r in read()["records"]],["incomplete","incomplete"])
        catalog = meta.Catalog(self.dest)
        catalog.images[FIRST].data["platform"] = "linux/arm64"
        row = catalog.integrity(catalog.stacks["second"][0])
        self.assertEqual(row["integrity"],"incomplete")
        self.assertIn("mismatch",row["components"][1]["problem"])

    def test_limited(self):
        historical = point(history=True)
        historical["images"][FIRST]["archived"] = False
        publish(self.dest,self.base,historical)
        row = library.inventory(self.dest,["primary"],None,False)["records"][0]
        self.assertFalse(row["components"][1]["required"])
        self.assertEqual(row["components"][1]["integrity"], "unavailable")
        self.assertIn("Historical image evidence only", row["limitations"])
        self.assertTrue(any("not archived" in line for line in row["limitations"]))

    def test_local(self):
        status.Attempt("backup",False,"example",self.dest).finish(5,"simulated")
        status.Attempt("backup",False,"app",self.dest).finish(0,size=123)
        result = status.Attempt("backup",False,"app")
        result.data.update(process=["old",1,"1"])
        result.persist()
        args = backup.parser("status").parse_args(["app","--json"])
        args.action="status"
        out = io.StringIO()
        with patch.object(repo,"call",side_effect=AssertionError("repository access")),redirect_stdout(out):
            self.assertEqual(status.report(self.base,args),0)
        rows = json.loads(out.getvalue())["results"]
        self.assertEqual([r["state"] for r in rows],["interrupted","success"])
        self.assertEqual(rows[1]["size"],123)

    def test_no_jobs_no_age_alarms(self):
        self.assertFalse(self.evaluate())
        self.assertFalse(repo.STATE.exists())
        self.assertFalse(self.evaluate(True))
        with patch.object(monitor,"snapshot",side_effect=AssertionError("repeated scan")) as check:
            self.assertFalse(self.evaluate(True))
            check.assert_not_called()
        status.Attempt("backup",False,"app",self.dest).finish(5)
        self.assertIn(("app","backup primary failure"),self.evaluate(True))
        status.Attempt("backup",False,"app",self.dest).finish(0)
        self.assertFalse(self.evaluate())

    def test_integrity_and_transitions(self):
        name = publish(self.dest,self.base,point(ident=None))
        for key in self.thresholds:
            self.thresholds[key] = 0
        (self.root/(name+".tar.gz")).unlink()
        alerts = self.evaluate(True)
        self.assertIn(("app","backup primary · integrity failure"),alerts)
        stream=io.StringIO()
        with redirect_stderr(stream):
            monitor.transitions(alerts)
            monitor.transitions(alerts)
            monitor.transitions([])
        self.assertEqual(stream.getvalue().count("ALERT"),len(alerts))
        self.assertEqual(stream.getvalue().count("CLEARED"),len(alerts))
        status.Attempt("verify",False,destination=self.dest).finish(130)
        self.dest.ledger.unlink()
        new = self.evaluate()
        self.assertIn(("app","backup primary · destination unavailable"),new)
        self.assertIn(("app","backup primary · integrity failure"),new)
        self.assertIn(("","verify primary interrupted"),new)

    def test_unreadable_manifest_keeps_stack_attribution(self):
        name = publish(self.dest,self.base,point(ident=None))
        (self.root/(name+".json")).write_bytes(b"{")
        self.assertIn(("app","backup primary · integrity failure"),self.evaluate())

    def test_combined_result_under_filter(self):
        self.policy["destinations"]["other"] = dict(path=str(self.base/"other"),default=True)
        args = backup.arguments(["app"])
        def mixed(stack,opts,attempt,batch):
            self.assertEqual(len(batch.targets),2)
            batch.targets[0].result.finish(0)
            batch.targets[1].result.finish(5)
        with patch.object(backup,"capture",side_effect=mixed),redirect_stdout(io.StringIO()):
            self.assertEqual(backup.one(self.stack,args),3)
        def state(target):
            scope = maintenance.Selection(Path("/opt"),backup.arguments(["status","app","--target",target]))
            return status.summary(scope,self.now,targets=[target])["stacks"][0]["state"]
        self.assertEqual(state("default"),"partial")
        self.assertEqual({state("primary"),state("other")},{"success","failure"})

    def test_scoped_results(self):
        status.Attempt("prune",False,"app",self.dest).finish(5)
        status.Attempt("prune",False,"other",self.dest).finish(0)
        self.assertTrue(self.evaluate())
        status.Attempt("prune",False,"app",self.dest).finish(0)
        self.assertFalse(self.evaluate())

    def test_incomplete_restore(self):
        stack = self.base/"interrupted"
        marker = stack/run.MARKER
        marker.parent.mkdir(parents=True)
        marker.write_text("{}")
        for present in (False,True):
            if present:
                (stack/"compose.yaml").write_text("name: interrupted\nservices: {}\n")
            command = ROOT/"bin/docker-kit"
            proc = subprocess.run([command,"lint","--json","--source","."], cwd=stack,
                                  capture_output=True,timeout=5)
            result = json.loads(proc.stdout)
            self.assertIn("restore-incomplete",[r["check"] for r in result["findings"]])
            self.assertEqual(result["readiness"]["backup"],"blocked")
            self.assertNotEqual(proc.returncode,0)
            proc = subprocess.run([command,"setup","--yes","."],cwd=stack,capture_output=True,timeout=5)
            self.assertEqual(proc.returncode,5)
            self.assertIn(b"Incomplete restoration",proc.stderr)
            self.assertEqual(marker.read_text(),"{}")

    def test_retry_is_not_a_recovery(self):
        for key in self.thresholds:
            self.thresholds[key] = 0
        status.Attempt("backup",False,"app",self.dest).finish(5)
        with redirect_stderr(io.StringIO()):
            monitor.transitions(self.evaluate(True))
        retry = status.Attempt("backup",False,"app",self.dest)
        self.assertIn(("app","backup primary failure"),self.evaluate(True))
        self.scope.errors["app"] = (5, "Inputs unavailable.")
        self.scope.stacks.clear()
        self.assertIn(("app","backup primary failure"),self.evaluate(True))
        self.scope.errors.clear()
        self.scope.stacks["app"] = self.stack
        retry.finish(0)
        self.assertFalse(self.evaluate(True))

    def test_names_and_unmanaged_information(self):
        for key in self.thresholds:
            self.thresholds[key] = 0
        failed = status.Attempt("prune",False,"app",self.dest)
        failed.data["orphans"] = {"app":{"points":1}}
        failed.finish(0)
        self.assertFalse(self.evaluate())
        other = repo.Repository({"path":str(self.base/"second")})
        other.initialize(other.describe())
        self.scope.destinations[repo.location(other.spec)] = other
        self.scope.names[repo.location(other.spec)] = {"primary"}
        for dest in (self.dest,other):
            status.Attempt("prune",False,destination=dest).finish(5)
        alerts = [reason for name,reason in self.evaluate() if reason.startswith("prune")]
        self.assertEqual(len(alerts),2)
        self.assertTrue(all(any(d.label in reason for reason in alerts) for d in (other,self.dest)))

    def test_health_and_destination_scope(self):
        data = status.summary(self.scope,self.now)
        self.assertEqual(data["stacks"][0]["state"],"unrecorded")
        with redirect_stdout(io.StringIO()) as out:
            status.display(data)
        self.assertIn("No matching schedule",out.getvalue())
        other = repo.Repository({"ssh":"example","path":"/vault"})
        self.policy["destinations"]["vault"] = dict(other.spec,default=True)
        current = maintenance.Selection(Path("/opt"),self.only)
        status.Attempt("backup",False,"app").finish(0,uncompressed_size=9000)
        status.Attempt("backup",False,"app").finish(3,"check failed destinations")
        status.Attempt("backup",False,"app",self.dest).finish(0)
        status.Attempt("backup",False,"app",other).finish(5,"offline")
        with patch.object(repo,"call",side_effect=AssertionError("remote access")):
            data = status.summary(current,self.now)
            stack = data["stacks"][0]
            self.assertEqual((stack["state"],stack["last_size"],stack["destination_health"]),("partial",9000,"degraded"))
            self.assertTrue(stack["last_success"])
            self.assertIn(("app","backup vault failure"),data["alerts"])
            with redirect_stdout(io.StringIO()) as out:
                status.display(data,True)
            self.assertIn("offline",out.getvalue())
            self.assertIn("Degraded",out.getvalue())
            status.Attempt("backup",False,"app",self.dest).finish(5)
            status.Attempt("backup",False,"app").finish(5)
            data = status.summary(current,self.now)
            self.assertEqual(data["stacks"][0]["destination_health"],"failed")
            self.assertEqual(len(data["alerts"]),2)
            args = backup.arguments(["status","--target","primary","--json"])
            with redirect_stdout(io.StringIO()) as out:
                status.report(Path("/opt"),args)
            self.assertNotIn("example:/vault",out.getvalue())

    def test_manual_verification_and_unmanaged(self):
        record = status.Attempt("prune",False,"departed",self.dest)
        record.finish(0,orphans={"departed":{"points":2}})
        self.assertFalse(self.evaluate())
        status.Attempt("artifact",False,"departed",self.dest).finish(130)
        self.assertIn(("departed","artifact primary interrupted"),self.evaluate())

    def test_broad_success_only_after_full_retry(self):
        status.Attempt("verify",False,"app",self.dest).finish(130)
        status.Attempt("verify",False,"app",self.dest).finish(0,verified=0,skipped=3)
        retry = status.Attempt("verify",False,"app",self.dest)
        self.assertIn(("app","verify primary interrupted"),self.evaluate())
        retry.finish(0,verified=0,skipped=3)
        self.assertIn(("app","verify primary interrupted"),self.evaluate())
        status.Attempt("verify",False,None,self.dest).finish(0,verified=0,skipped=5)
        self.assertIn(("app","verify primary interrupted"),self.evaluate())
        status.Attempt("verify",False,None,self.dest).finish(0,verified=5,skipped=0)
        self.assertFalse(self.evaluate())
        status.Attempt("artifact",False,"app",self.dest,artifact="A").finish(130)
        status.Attempt("artifact",False,"app",self.dest,artifact="B").finish(0)
        self.assertIn(("app","artifact primary interrupted"),self.evaluate())
        status.Attempt("verify",False,"app",self.dest).finish(0,verified=0,skipped=2)
        self.assertIn(("app","artifact primary interrupted"),self.evaluate())
        status.Attempt("artifact",False,"app",self.dest,artifact="A").finish(0)
        self.assertFalse(self.evaluate())

    def test_explicit_lock_failure_becomes_latest(self):
        result = status.Attempt("backup",False,"app")
        result.finish(0,uncompressed_size=210)
        lock = status.Invocation(dict(operation="backup",stack="app"))
        lock.finish(4,"Lock unavailable",early=True)
        data = status.summary(self.scope,self.now)
        stack, = data["stacks"]
        self.assertEqual(stack["state"],"failure")
        self.assertEqual((stack["last_success"],stack["last_size"]),(result.data["completed"],210))
        self.assertIn(("app","backup app · lock unavailable"),data["alerts"])

    def test_staging_failure_in_target_status(self):
        args = backup.arguments(["app","--target","primary"])
        status.Attempt("backup",False,"app",self.dest).finish(0,uncompressed_size=145)
        # Fail the first storage inspection without touching Docker or the host.
        with patch.object(backup,"capture",side_effect=lambda *a: a[-1].preflight(None)), \
                patch.object(repo,"Stage",side_effect=ValueError("Staging unavailable.")), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(backup.one(self.stack,args),2)
        data = status.summary(self.scope,self.now,targets=args.target)
        stack, = data["stacks"]
        self.assertEqual((stack["state"],stack["destination_health"]),("failure","failed"))
        self.assertEqual(stack["last_size"],145)
        self.assertEqual(stack["destinations"][self.dest.label]["reason"],"Staging unavailable.")
        self.assertIn(("app","backup primary failure"),data["alerts"])

    def test_interrupted_check_can_be_resolved_by_full_verify(self):
        publish(self.dest,self.base,meta.image_record(FIRST,ARCHIVE,FACTS))
        publish(self.dest,self.base,point())
        with patch.object(config,"load",return_value=dict(stack_root="/opt")), \
                redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            with patch.object(repo.Repository,"verify",side_effect=run.Interrupted(15)):
                self.assertRaises(run.Interrupted,status.invoke,backup.arguments(["verify","app"]),backup.execute)
            self.assertTrue(self.evaluate())
            self.assertEqual(status.invoke(backup.arguments(["verify"]),backup.execute),0)
            self.assertFalse(self.evaluate())

    def test_current_directory_interruption_is_attributed_once(self):
        with patch.object(config,"load",return_value=dict(stack_root="/opt")), \
                patch.object(Path,"cwd",return_value=self.stack.base), \
                patch.object(backup,"capture",side_effect=run.Interrupted(15)), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertRaises(run.Interrupted,status.invoke,backup.arguments([]),backup.execute)
        self.assertFalse(next(iter(status.invocations().values()))["early"])
        self.assertEqual(self.evaluate(),[("app","backup primary interrupted")])
