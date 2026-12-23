# File:        tests/test_backup_status.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Compare reports, freshness, notification transitions and operational markers.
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
        refs = status.inventory(self.dest,["primary"],None,True)["records"]
        self.assertEqual(len(refs),1)
        self.assertEqual((refs[0]["reference_count"],refs[0]["tags"]),(2,["app:v1"]))
        rows = status.inventory(self.dest,["primary"],None,False)["records"]
        self.assertEqual((rows[1]["protected"],rows[1]["tags"],rows[1]["note"]),(True,["daily"],"approved"))
        self.assertEqual(rows[1]["size"], ARCHIVE["size"])
        self.assertTrue(rows[1]["restore"].startswith("docker-restore "))
        self.assertFalse(repo.STATE.exists())

    def test_local(self):
        status.Attempt("backup",False,"example",self.dest).finish(5,"simulated")
        status.Attempt("backup",False,"app",self.dest).finish(0,size=123)
        result = status.Attempt("backup",False,"app")
        result.data.update(process=["old",1,"1"])
        result.persist()
        args = backup.parser("status").parse_args(["app","--json"])
        args.action="status"
        out = io.StringIO()
        with patch.object(maintenance,"Selection",side_effect=AssertionError("not local")),redirect_stdout(out):
            self.assertEqual(status.report(self.base,args),0)
        rows = json.loads(out.getvalue())["results"]
        self.assertEqual([r["state"] for r in rows],["interrupted","success"])
        self.assertEqual(rows[1]["size"],123)

    def test_freshness_and_cache(self):
        first = self.evaluate()
        self.assertEqual(len(first),4)
        self.assertFalse(repo.STATE.exists())
        self.assertTrue(all("no evidence" in message for _,message in first))
        for key in self.thresholds:
            self.thresholds[key]=0
        self.assertFalse(self.evaluate(True))
        with patch.object(monitor,"snapshot",side_effect=AssertionError("repeated scan")) as check:
            self.assertFalse(self.evaluate(True))
            check.assert_not_called()
        status.Attempt("backup",False,"app",self.dest).finish(5)
        self.assertIn(("app","backup primary failure"),self.evaluate(True))
        status.Attempt("backup",False,"app",self.dest).finish(0)
        self.assertFalse(self.evaluate())
        self.assertIsNotNone(monitor.stale(TIME,"48h",meta.parse("2026-03-01T01:00:00Z")))
        self.assertFalse(monitor.stale(TIME,0,self.now))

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

    def test_scoped_results(self):
        self.thresholds.update(max_age=0,max_verification_age=0,max_gc_age=0)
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

    def test_names_and_orphan_alerts(self):
        for key in self.thresholds:
            self.thresholds[key] = 0
        failed = status.Attempt("prune",False,"app",self.dest)
        failed.data["orphans"] = {"app":{"points":1}}
        failed.finish(0)
        self.assertIn(("app","orphaned or inactive recovery points at primary"),self.evaluate())
        other = repo.Repository({"path":str(self.base/"second")})
        other.initialize(other.describe())
        self.scope.destinations[repo.location(other.spec)] = other
        self.scope.names[repo.location(other.spec)] = {"primary"}
        for dest in (self.dest,other):
            status.Attempt("prune",False,destination=dest).finish(5)
        alerts = [reason for name,reason in self.evaluate() if reason.startswith("prune")]
        self.assertEqual(len(alerts),2)
        self.assertTrue(all(any(d.label in reason for reason in alerts) for d in (other,self.dest)))

    def test_scoped_orphans_survive_disappearance(self):
        message = ("departed","orphaned or inactive recovery points at primary")
        record = status.Attempt("prune",False,"departed",self.dest)
        record.finish(0,inspected=["departed"],observed_ns=1,orphans={"departed":{"points":2}})
        self.assertIn(message,self.evaluate())
        record = status.Attempt("gc",False,destination=self.dest)
        record.finish(0,inspected=["app"],observed_ns=2,orphans={},full_inventory=False)
        self.assertIn(message,self.evaluate())
        record = status.Attempt("gc",False,destination=self.dest)
        record.finish(0,inspected=[],observed_ns=3,orphans={},full_inventory=True)
        self.assertNotIn(message,self.evaluate())
