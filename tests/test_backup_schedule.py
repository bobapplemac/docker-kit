# File:        tests/test_backup_schedule.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Check actual backup starts, schedule changes and local cron clock semantics.
# SPDX-License-Identifier: 0BSD
from contextlib import redirect_stderr, redirect_stdout
import copy
from datetime import datetime, timezone
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from test_repository import Temp
import backup
import backup_monitor as monitor
import backup_policy as policy
import backup_run as run
import backup_schedule as schedule
import backup_status as status
import config
import maintenance
import manifests as meta
import repository as repo

ROOT = Path("/opt")
CRON = b"0 2 * * * root /usr/local/bin/docker-backup --all > /dev/null 2>&1\n"
CALENDAR = unittest.skipUnless(importlib.util.find_spec("croniter"),"Install python3-croniter for calendar cases.")


def clock(value):
    return meta.parse("2026-03-08T"+value+":00Z")


class Schedules(Temp):
    def setUp(self):
        super().setUp()
        self.file = self.base/"cron"
        self.enterContext(patch.object(schedule,"CRON",self.file))
        self.enterContext(patch.object(schedule,"local_zone",return_value=timezone.utc))
        self.settings = copy.deepcopy(policy.DEFAULTS)
        self.settings["backup"].update(enabled=True,tags=["daily"],destinations={"primary":dict(self.spec,default=True)})
        self.stack = SimpleNamespace(base=ROOT/"app",policy=self.settings["backup"],
                                     state=SimpleNamespace(ignored=False,values=self.settings))
        self.enterContext(patch.object(run,"discover",return_value=[self.stack.base]))
        self.enterContext(patch.object(run,"host",return_value=SimpleNamespace(values=policy.DEFAULTS)))
        self.enterContext(patch.object(run,"Stack",return_value=self.stack))
        self.enterContext(patch.object(config,"load",return_value={"stack_root":str(ROOT)}))
        self.scope = maintenance.Selection(ROOT,backup.arguments(["status"]))

    def test_clock_labels(self):
        for value,expected in (("0 2 * * *","Daily at 02:00"), ("30 23 * * 1-5","Monday–Friday at 23:30"),
                               ("0 9 * * 0","Sunday at 09:00"), ("0 9 * * 7","Sunday at 09:00"),
                               ("5 0 * * wed","Wednesday at 00:05"), ("0 */6 * * *","Every 6 hours"),
                               ("0 * * * *","Every hour"), ("*/15 * * * *","Every 15 minutes"),
                               ("* * * * *","Every minute"), ("@daily","Daily at 00:00")):
            with self.subTest(value=value):
                self.assertEqual(schedule.timing(value),expected)
        # Steps reset, a day-of-month can combine with weekdays, and lists can be irregular.
        for value in ("*/7 * * * *","0 */5 * * *","0 */6 * * 1-5","0 2 1 * 0","0 2 * 1 *",
                      "0 9,12 * * *","15 */6 * * *","*/0 * * * *","@reboot","0 2 * * 1,2"):
            self.assertEqual(schedule.timing(value),value)
        jobs,_ = schedule.parse(b"@monthly root docker-backup app --max-size 2G\n"
                                b"0 2 1 * MON root docker-backup app --max-size 2049\n",ROOT,original=True)
        monthly,restricted = jobs.values()
        self.assertEqual(schedule.caption(monthly),"@monthly")
        self.assertEqual(schedule.caption(restricted,verbose=True),"0 2 1 * MON")
        self.assertIn("--max-size 2GiB",schedule.describe(monthly["selection"],human=True))
        self.assertIn("--max-size 2147483648",schedule.describe(monthly["selection"]))
        self.assertIn("--max-size 2049",schedule.describe(restricted["selection"],human=True))

    @CALENDAR
    def test_schedule_display_and_raw_contract(self):
        self.file.write_bytes(CRON+b"@hourly root docker-backup app --target primary\n"
                              b"0 9 * * SUN root docker-backup verify --older-than 30d\n"
                              b"0 2 1 * * root docker-backup prune --gc\n")
        schedule.assess(self.scope,{},clock("01:00"),True)
        before = {p:p.read_bytes() for p in repo.STATE.rglob("*.json")}
        def output(*args):
            with redirect_stdout(io.StringIO()) as out, patch.object(status,"datetime") as time:
                time.now.return_value = clock("02:10")
                self.assertEqual(status.report(ROOT,backup.arguments(["status",*args])),0)
                return out.getvalue()
        compact, verbose = output(),output("-v")
        self.assertIn("Daily at 02:00",compact)
        self.assertIn("Every hour",compact)
        self.assertIn("Missed start · backup --all · Daily at 02:00",compact)
        self.assertNotIn("0 2 * * *",compact)
        for text in ("Daily at 02:00 · 0 2 * * *","Every hour · @hourly","Sunday at 09:00 · 0 9 * * SUN",
                     "0 2 1 * *","--older-than 30d","grace 5m","Last start  Not recorded"):
            self.assertIn(text,verbose)
        self.assertEqual(output("--json"),output("--json","-v"))
        data = json.loads(output("--json"))
        self.assertEqual(data["schema"],"docker-kit.status/3")
        self.assertEqual([job["expression"] for job in data["schedules"]],
                         ["0 2 * * *","0 * * * *","0 9 * * sun","0 2 1 * *"])
        self.assertNotIn('"original"',output("--json"))
        self.assertIn(["","missed start · backup --all · 0 2 * * *"],data["alerts"])
        self.assertEqual(before,{p:p.read_bytes() for p in repo.STATE.rglob("*.json")})

    def test_readable_transition_keeps_raw_identity(self):
        alerts = [("","missed start · backup --all · 0 2 * * *")]
        with redirect_stderr(io.StringIO()) as stream:
            monitor.transitions(alerts)
            monitor.transitions(alerts)
            self.assertEqual(repo.local(repo.STATE/"monitor"/"alerts.json")["active"],[list(alerts[0])])
            monitor.transitions([])
        self.assertEqual(stream.getvalue().count("Daily at 02:00"),2)
        self.assertEqual(stream.getvalue().count("CLEARED"),1)

    def test_direct_only(self):
        lines = [b"SHELL=/bin/sh",b"  PATH = /bin",b" # not a schedule",b"",CRON.strip(),
                 b"@daily root docker-backup prune app --gc --target vault",
                 b"0 9 * * sun root docker-backup verify --older-than 30d >> /var/log/backup.log 2>&1",
                 b"0 */6 * * * root docker-backup --tag daily --target default --cold --max-size 3G",
                 b"@hourly root docker-backup gc --target all",
                 b"0 2 * * * root docker-backup --all --note 'public note'"]
        unsafe = ["docker-backup --help","docker-backup verify -vh","docker-backup prune --yes",
                  "docker-backup .","sudo docker-backup --all","docker-backup --all; echo marker",
                  "docker-backup --all | tee /tmp/log","docker-backup --all >$(echo secret)",
                  "docker-backup --all --note $CREDENTIAL","cd /opt/app && docker-backup",
                  "docker-backup --tag '", "docker-backup --all --dry-run", "docker-backup list",
                  "docker-backup --tag x app","docker-backup --target x", "docker-backup --tag %s",
                  "/tmp/docker-backup --all","docker-backup --tag daily # inline"]
        lines.extend(("0 2 * * * root "+text).encode() for text in unsafe)
        lines.extend([b"@reboot root docker-backup --all",b"@daily user docker-backup --all",
                      b"2 60 1 3 * root docker-backup --all",b"0 */0 * * * root docker-backup --all",
                      b"@daily root docker-backup --all"])
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err, \
             patch.object(status.subprocess,"Popen",side_effect=AssertionError("never execute the file")):
            jobs,notes = schedule.parse(b"\n".join(lines),ROOT)
        self.assertFalse(err.getvalue() or out.getvalue())
        self.assertEqual(len(jobs),5)
        self.assertEqual(len(notes),len(unsafe)+6)
        self.assertNotIn("CREDENTIAL",str((jobs,notes)))
        self.assertNotIn("public note",str((jobs,notes)))
        self.assertEqual([j["selection"]["operation"] for j in jobs.values()],["backup","prune","verify","backup","gc"])
        self.assertEqual([j["line"] for j in jobs.values() if schedule.matches(j,self.stack)],[5,8])
        self.stack.policy["tags"] = []
        self.assertEqual([j["line"] for j in jobs.values() if schedule.matches(j,self.stack)],[5])

    def test_equivalent(self):
        def command(text):
            return schedule.direct("docker-backup "+text,ROOT)
        for left,right in [("prune app --gc -v","prune --gc /opt/app"),("verify --older-than 24h","verify --older-than 1d"),
                           ("--tag a --tag b --tag a","--tag b --tag a"), ("gc --target all","gc"),
                           ("app --max-size 1GiB --target b --target a","--target a --target b --max-size 1024M app")]:
            self.assertEqual(command(left),command(right))
        for left,right in [("app","--all"),("app","/srv/app"),("app --cold","app"),("--tag a","--tag a --tag b"),
                           ("app --protect","app"),("app --target all","app"),("verify --older-than 2d","verify"),
                           ("prune","prune --gc"),("gc","prune --gc"),("gc","gc --target vault")]:
            self.assertNotEqual(command(left),command(right))
        with patch.object(Path,"cwd",return_value=ROOT/"app"):
            for args in ([],["."]):
                self.assertEqual(schedule.selection(backup.arguments(args),ROOT),command("app"))

    def test_missing_library(self):
        self.file.write_bytes(CRON)
        with patch.dict("sys.modules",{"croniter":None}):
            jobs,_,alerts = schedule.assess(self.scope,{},clock("00:01"),False)
            self.assertTrue(any("python3-croniter" in alert for _,alert in alerts))
            self.assertEqual(len(jobs),1)
            self.file.unlink()
            self.assertFalse(schedule.assess(self.scope,{},clock("03:00"),True)[2])
        self.assertFalse(repo.STATE.exists())

    @CALENDAR
    def test_first_view_edit_remove_and_downtime(self):
        self.file.write_bytes(CRON+b"@weekly root docker-backup gc\n")
        def assess(now,save=True):
            return schedule.assess(self.scope,{},now,save)[2]
        self.assertFalse(assess(clock("01:00"),False))
        self.assertFalse(repo.STATE.exists())
        self.assertFalse(assess(clock("01:00")))
        self.assertFalse(assess(clock("02:04")))
        alerts = assess(clock("02:05"))
        self.assertEqual(len(alerts),1)
        self.assertIn("backup --all",str(alerts))
        self.assertEqual(assess(clock("09:00")), alerts)
        self.assertEqual(len(assess(meta.parse("2026-03-22T09:00:00Z"))),2)
        self.file.write_bytes(CRON.replace(b"0 2 ",b"0 1 "))
        self.assertFalse(assess(meta.parse("2026-03-22T09:10:00Z")))
        self.file.write_bytes(b"# "+CRON)
        self.assertFalse(assess(meta.parse("2026-03-23T09:10:00Z")))
        self.assertEqual(repo.local(repo.STATE/"monitor/schedule.json")["since"],{})
        self.file.unlink()
        for _ in range(2):
            self.assertEqual(assess(clock("03:00")),{("","backup cron file disappeared")})
        self.file.write_bytes(CRON)
        self.assertFalse(assess(clock("04:00")))

    @CALENDAR
    def test_grace_and_batch_start(self):
        self.file.write_bytes(CRON+b"0 2 * * * root docker-backup app\n30 2 * * * root docker-backup --all\n")
        self.stack.state.values["monitor"]["backup"]["grace_period"] = "2m"
        self.assertFalse(schedule.assess(self.scope,{},clock("01:00"),True)[2])
        alerts = schedule.assess(self.scope,{},clock("02:03"),True)[2]
        self.assertEqual([who for who,_ in alerts],["app"])
        with patch.object(meta,"utc",return_value="2026-03-08T02:01:00Z"):
            job = status.Invocation(dict(operation="backup",all=True))
            status.Invocation(dict(operation="backup",stack="app")).finish(0)
        starts = status.invocations()
        self.assertFalse(schedule.assess(self.scope,starts,clock("02:15"))[2])
        self.assertEqual(len(schedule.assess(self.scope,starts,clock("02:36"))[2]),1)
        job.finish(0)
        with patch.object(meta,"utc",return_value="2026-03-08T02:37:00Z"):
            status.Invocation(dict(operation="backup",all=True)).finish(0)
        self.assertFalse(schedule.assess(self.scope,status.invocations(),clock("02:38"))[2])

    @CALENDAR
    def test_failures_before_stack_and_notifications(self):
        self.init()
        self.file.write_bytes(CRON)
        self.assertFalse(monitor.evaluate(self.scope,clock("01:00"),True))
        self.assertTrue(monitor.evaluate(self.scope,clock("02:08"),True))
        args = backup.arguments(["--all"])
        with patch.object(meta,"utc",return_value="2026-03-08T02:09:00Z"),repo.lock("backup"):
            self.assertRaises(repo.Busy,status.invoke,args,backup.execute)
        failures = monitor.evaluate(self.scope,clock("02:10"),True)
        self.assertEqual(failures,[("","backup --all · lock unavailable")])
        self.assertFalse(status.results(None))
        with redirect_stderr(io.StringIO()) as out:
            monitor.transitions(failures)
            monitor.transitions(failures)
            with patch.object(meta,"utc",return_value="2026-03-08T02:11:00Z"):
                def retry(root, options):
                    self.assertEqual(failures,monitor.evaluate(self.scope,clock("02:12"),True))
                    return 0
                status.invoke(args,retry)
            cleared = monitor.evaluate(self.scope,clock("02:15"),True)
            self.assertFalse(cleared)
            monitor.transitions(cleared)
        self.assertEqual(out.getvalue().count("ALERT"),1)
        self.assertEqual(out.getvalue().count("CLEARED"),1)
        with patch.object(config,"load",side_effect=ValueError("configuration error")):
            self.assertRaises(ValueError,status.invoke,args,backup.execute)
        record, = status.invocations().values()
        self.assertEqual(record["state"],"failure")
        self.assertTrue(record["early"])

    def test_competing_starts_and_interruption(self):
        selection = dict(operation="prune",gc=True)
        earlier = status.Invocation(selection)
        later = status.Invocation(selection)
        later.finish(4,"busy",early=True)
        earlier.finish(0)
        row, = status.invocations().values()
        self.assertEqual(row["code"],4)
        job = status.Invocation(selection)
        job.data["process"] = ["departed",0,"1"]
        job.persist()
        row, = status.invocations().values()
        self.assertEqual(row["state"],"interrupted")
        self.assertTrue(row["early"])

    @CALENDAR
    def test_debian_day_and_dst(self):
        zone = ZoneInfo("America/New_York")
        def check(expr,instant,expected):
            self.assertEqual(schedule.previous(expr,meta.parse(instant),zone),meta.parse(expected))
        check("30 2 * * *","2026-03-08T07:10:00Z","2026-03-08T07:00:00Z")
        check("*/30 2 * * *","2026-03-08T07:10:00Z","2026-03-07T07:30:00Z")
        check("20 1 * * *","2026-11-01T06:30:00Z","2026-11-01T05:20:00Z")
        check("40 1 * * *","2026-11-01T06:30:00Z","2026-11-01T05:40:00Z")
        check("*/10 * * * *","2026-11-01T06:30:00Z","2026-11-01T06:30:00Z")
        check("40 * * * *","2026-11-01T06:30:00Z","2026-11-01T05:40:00Z")
        check("0 2 31 2 1","2026-03-08T06:15:00Z","2026-02-23T07:00:00Z")
        check("0 2 * * 7","2026-03-08T06:15:00Z","2026-03-01T07:00:00Z")
        check("0 2 */2 * 2","2026-01-01T07:00:00Z","2025-12-23T07:00:00Z")

    @CALENDAR
    def test_filtered_schedules_and_explicit_targets(self):
        self.settings["backup"]["destinations"]["vault"] = dict(path="/vault")
        self.file.write_bytes(b"0 2 * * * root docker-backup beta --target vault\n"+
                              b"0 2 * * * root docker-backup --all\n"+
                              b"0 1 * * * root docker-backup app --target primary\n"+
                              b"0 3 31 2 * root docker-backup app\n")
        def report(args):
            call = backup.arguments(["status",*args])
            selection = maintenance.Selection(ROOT, call)
            return status.summary(selection,clock("02:30"),targets=call.target)
        schedule.assess(self.scope,{},clock("00:00"),True)
        app = report(["app"])
        self.assertTrue(all("beta" not in reason for _,reason in app["alerts"]))
        self.assertEqual(len(app["schedules"]),2)
        for target in ("primary","default"):
            result = report(["--target",target])
            self.assertTrue(all("beta" not in reason for _,reason in result["alerts"]))
            self.assertEqual(len(result["schedules"]),2)
        self.assertFalse(report(["app","--target","vault"])["schedules"])
        self.file.write_bytes(CRON.replace(b"--all ",b"--all --target vault "))
        self.assertIn("/vault",report([])["stacks"][0]["destinations"])

    @CALENDAR
    def test_discovery_failure_is_not_recovery(self):
        self.file.write_bytes(CRON)
        self.init()
        monitor.evaluate(self.scope,clock("01:00"),True)
        missed = monitor.evaluate(self.scope,clock("02:10"),True)
        with redirect_stderr(io.StringIO()):
            monitor.transitions(missed)
        self.file.chmod(0o777)
        self.assertIn(missed[0],monitor.evaluate(self.scope,clock("02:20"),True))
        self.file.chmod(0o644)
        with patch.dict("sys.modules",{"croniter":None}):
            self.assertIn(missed[0],monitor.evaluate(self.scope,clock("02:30"),True))
        self.file.write_bytes(b"# "+CRON)
        self.assertFalse(monitor.evaluate(self.scope,clock("02:40"),True))

    @CALENDAR
    def test_schedule_removal_during_invalid_policy(self):
        self.file.write_bytes(CRON.replace(b"--all",b"app"))
        self.init()
        monitor.evaluate(self.scope,clock("01:00"),True)
        missed = monitor.evaluate(self.scope,clock("02:10"),True)
        self.assertEqual(missed,[("app","missed start · backup app · 0 2 * * *")])
        with redirect_stderr(io.StringIO()):
            monitor.transitions(missed)
        del self.scope.stacks["app"]
        self.scope.errors["app"] = (2,"Invalid configuration")
        def misses():
            return [m for m in monitor.evaluate(self.scope,clock("02:20"),True) if "missed start" in m[1]]
        self.assertEqual(misses(),missed)
        self.file.write_bytes(b"# disabled\n")
        self.assertFalse(misses())

    @CALENDAR
    def test_mixed_scope(self):
        self.settings["backup"]["destinations"]["vault"] = dict(path="/vault")
        second = copy.deepcopy(self.stack)
        second.base = ROOT/"beta"
        second.policy["targets"] = ["vault"]
        self.file.write_bytes(CRON+b"0 2 * * * root docker-backup verify /vault/stacks/app/app-20260101-000000Z.json\n")
        with patch.object(run,"discover",return_value=[self.stack.base,second.base]), (
                patch.object(run,"Stack",side_effect=lambda base: self.stack if base == self.stack.base else second)):
            def report(*argv):
                args = backup.arguments(["status",*argv])
                scope = maintenance.Selection(ROOT,args)
                return status.summary(scope,clock("03:00"),targets=args.target)
            schedule.assess(self.scope,{},clock("01:00"),True)
            data = report("--target","vault")
            scheduled = [s["stack"] for s in data["stacks"] if s["schedules"]]
            self.assertEqual(scheduled,["beta"])
            self.assertFalse(report("beta","--target","primary")["alerts"])
            self.assertEqual(len(report("app","--target","vault")["alerts"]),1)

    def test_ad_hoc_invalid_selection(self):
        bad = status.Invocation(dict(operation="backup",tags=["typo"]))
        bad.finish(2,"no matches",early=True)
        self.assertTrue(status.summary(self.scope,clock("02:00"))["alerts"])
        status.Invocation(dict(operation="backup",tags=["daily"])).finish(0)
        self.assertFalse(status.summary(self.scope,clock("02:00"))["alerts"])
        retry = status.Invocation(dict(operation="backup",tags=["daily"]))
        self.assertFalse(status.summary(self.scope,clock("02:00"))["alerts"])
        retry.finish(0)
        typo = backup.arguments(["verify","app","--target","primray"])
        self.assertRaises(ValueError,status.invoke,typo,backup.execute)
        self.assertTrue(status.summary(self.scope,clock("02:00"))["alerts"])
        status.Invocation(dict(operation="verify",stack="app",targets=["primary"])).finish(0)
        self.assertFalse(status.summary(self.scope,clock("02:00"))["alerts"])
        status.Attempt("backup",False,"app").finish(5)
        self.assertIn(("app","backup failure"),status.summary(self.scope,clock("02:00"),targets=["all"])["alerts"])

    @CALENDAR
    def test_explicit_destination_without_default_and_manifest_identity(self):
        self.file.write_bytes(b"@daily root docker-backup\t--all --target primary>/dev/null 2>&1\n")
        self.stack.policy["destinations"]["primary"]["default"] = False
        reports = monitor.evaluate(self.scope,clock("03:00"),True)
        self.assertIn(("app","backup primary · destination unavailable"),reports)
        spec = schedule.direct("docker-backup verify /vault/stacks/app/app-20260101-000000Z.json",ROOT)
        status.Invocation(spec).finish(4,"lock",early=True)
        status.Invocation({"operation":"verify","stack":"beta"}).finish(0)
        self.assertTrue(any("lock unavailable" in msg for _,msg in status.summary(self.scope,clock("03:00"))["alerts"]))
