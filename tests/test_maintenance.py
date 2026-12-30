# File:        tests/test_maintenance.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Sequential retention, deletion safety, checksum history and dry runs.
# SPDX-License-Identifier: 0BSD
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from test_manifests import ARCHIVE, FACTS, FIRST, SECOND, TIME, point, publish
from test_repository import Temp

import backup
import backup_policy as policy
import backup_run as run
import maintenance as ops
import manifests as meta
import receiver as fs
import repository as repo

ZERO = dict.fromkeys(policy.RETENTION, 0)
NOW = datetime(2026, 12, 23, 17, tzinfo=timezone.utc)


class Periods(unittest.TestCase):
    def keep(self, rules, times, *, zone=timezone.utc, protect=(), live=(), historical=()):
        pairs = []
        for i, stamp in enumerate(times):
            when = stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
            source = "container" if i in live else "manifest"
            rows = [dict(source=source)] if i in live or i in historical else []
            pairs.append(SimpleNamespace(usable=True, name=str(i),
                data=dict(started=when, protected=i in protect, services={"web":{"replicas":rows}})))
        gone = ops.expired(pairs, dict(ZERO, **rules), NOW, zone)
        return [int(p.name) for p in pairs if p not in gone]

    def test_sequence(self):
        times = [NOW - timedelta(days=i) for i in range(450) if i not in (4, 6, 10, 11)]
        retained = self.keep(policy.RETENTION, times)
        kept = [times[i] for i in retained]
        self.assertEqual(len(kept), 3+7+4+3)
        self.assertEqual(kept[:10], times[:10])
        weeks = [d.isocalendar()[:2] for d in kept[9:14]]
        self.assertEqual(len(set(weeks)), 5)
        self.assertEqual(len(set(d.month for d in kept[13:])), 4)
        self.assertEqual(self.keep({}, times), list(range(len(times))))
        self.assertEqual(self.keep({"keep_last":1}, times), [0])

    def test_period_overlap(self):
        times = [NOW-timedelta(hours=h) for h in (0,1,2,4,6,25,27,56)]
        self.assertEqual(self.keep({"keep_last":2, "keep_daily":2}, times), [0,1,5,7])
        self.assertEqual(self.keep({"keep_hourly":2, "keep_daily":1}, times), [0,1,5])
        times = [meta.parse(f"{stamp}T00:00:00Z") for stamp in
                 ("2026-01-05", "2026-01-01", "2025-12-31","2025-12-29","2025-12-28", "2024-12-20")]
        self.assertEqual(self.keep({"keep_weekly":3}, times), [0,1,4])
        self.assertEqual(self.keep({"keep_monthly":2, "keep_yearly":1}, times), [0,2,5])

    def test_weeks_crossing_calendar_boundaries(self):
        for parts, rule, expected in [
                (("03-01", "02-28", "01-25"), "keep_monthly", [0,2]),
                (("03-01", "02-28", "02-22", "01-25"), "keep_monthly", [0,2]),
                (("01-01", "12-31", "12-28"), "keep_yearly", [0,2])]:
            dates = [meta.parse(("2025" if p.startswith("12-") else "2026")+"-"+p+"T00:00:00Z")
                     for p in parts]
            self.assertEqual(self.keep({"keep_weekly":1,rule:1}, dates), expected)

    def test_dst(self):
        zone = ZoneInfo("America/New_York")
        times = [meta.parse(f"2026-11-01T{stamp}:00Z") for stamp in ("06:42","06:01","05:35","04:10","03:01")]
        self.assertEqual(self.keep({"keep_hourly":2,"keep_daily":1}, times, zone=zone), [0,3,4])
        times = [meta.parse(f"2026-03-08T{stamp}:00Z") for stamp in ("07:29","07:01","06:35","05:10")]
        self.assertEqual(self.keep({"keep_hourly":2}, times, zone=zone), [0,2])

    def test_protected_future_and_confirmed(self):
        times = [NOW-timedelta(days=i) for i in range(-1, 120)]
        rules = {"keep_last":2}
        self.assertEqual(self.keep(rules, times, protect=(1,3), historical=(2,4), live=(67,68)), [0,1,2,3,4,67])
        self.assertEqual(self.keep(rules, times, live=(0,4,67)), [0,1,2,4])
        self.assertEqual(self.keep(rules, times, live=(1,2,4),protect=(1,)), [0,1,2,3])


class Maintenance(Temp):
    def setUp(self):
        super().setUp()
        self.init()
        self.library = publish(self.dest, self.base, meta.image_record(FIRST, ARCHIVE, FACTS))
        self.primary = dict(self.spec, default=True)
        self.policy = dict(policy.DEFAULTS["backup"], enabled=True,
                           retention=dict(ZERO,keep_last=1), destinations={"main":self.primary})
        self.stack = SimpleNamespace(base=Path("/opt/app"), state=SimpleNamespace(ignored=False,values=dict(ignore=False)),
            policy=self.policy, models=Mock(return_value=({"name":"app","services":{"web": {}}}, {})), check=Mock())
        self.enterContext(patch.object(run, "host", return_value=SimpleNamespace(values={"backup":self.policy})))
        self.enterContext(patch.object(run, "discover", return_value=[self.stack.base]))
        self.enterContext(patch.object(run, "Stack", return_value=self.stack))
        self.layout = self.enterContext(patch.object(ops,"Layout"))

    def put(self, day=1, **fields):
        when = TIME.replace("01T", f"{day:02}T")
        return publish(self.dest, self.base, point(when, **fields))

    def action(self, cli, expected=0):
        action, *rest = cli.split()
        args = backup.parser(action).parse_args(rest)
        args.action = action
        log = io.StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            code = ops.main(Path("/opt"), args)
        self.assertEqual(code, expected, log.getvalue())
        return log.getvalue()

    def test_chain(self):
        second = publish(self.dest, self.base, meta.image_record(SECOND, ARCHIVE, FACTS))
        old = self.put(1,ident=SECOND)
        current = self.put(2)
        older = self.put(3,history=True)
        self.put(4,ident=None)
        self.put(5,protected=True,ident=None)
        def tree():
            return {p:fs.token(p.lstat()) for p in self.base.rglob("*")}
        initial = tree()
        self.assertIn("1 unreferenced", self.action("prune --gc --dry-run"))
        self.action("verify --dry-run")
        self.assertEqual(initial, tree())
        self.assertIn("1 unreferenced",self.action("prune --gc"))
        catalog = meta.Catalog(self.dest)
        self.assertEqual(len(catalog.stacks["app"]), 3)
        self.assertEqual(catalog.latest("app").name, current)
        self.assertTrue(all(catalog.vacant(n) for n in (second, old, older)))
        self.assertNotIn("1 unreferenced",self.action("prune --gc"))

    def test_retain_latest_evidence_and_complete_deployment(self):
        good = self.put(1)
        old = self.put(2, history=True)
        limited = point(TIME.replace("01T","03T"), ident=SECOND)
        limited["images"][SECOND].update(archived=False, limitation="unavailable")
        recent = publish(self.dest,self.base,limited)
        unknown = point(TIME.replace("01T","04T"))
        unknown["images"].clear()
        service = unknown["services"]["app"]
        service["unidentified"] = [service["replicas"].pop()]
        del service["unidentified"][0]["image_id"]
        observed = publish(self.dest,self.base,unknown)
        historical = self.put(5,history=True)
        self.action("prune --gc")
        catalog = meta.Catalog(self.dest)
        self.assertTrue(catalog.vacant(old))
        self.assertEqual(set(catalog.images),{FIRST})
        self.assertEqual([p.name for p in catalog.stacks["app"]],[historical,observed,recent,good])
        self.assertIn(SECOND,catalog.references())

    def test_other_platform_is_not_damage(self):
        import backup_monitor
        limited = point()
        limited["images"][FIRST].update(archived=False,platform="linux/arm64",limitation="platform")
        publish(self.dest,self.base,limited)
        catalog = meta.Catalog(self.dest)
        summary = catalog.integrity(catalog.latest("app"))
        self.assertEqual(summary["components"][1]["integrity"],"verified")
        self.assertTrue(any("another platform" in s for s in summary["limitations"]))
        signal = backup_monitor.snapshot(self.dest)["stacks"]["app"]
        self.assertTrue(signal["image_incomplete"])
        self.assertFalse(signal["damaged"])

    def test_scoped_chain_still_classifies_every_series(self):
        self.put()
        self.put(stack="missing")
        self.assertIn("missing · retained",self.action("gc"))
        self.assertIn("missing · retained",self.action("prune app --gc"))
        self.assertEqual(len(meta.Catalog(self.dest).stacks["missing"]),1)

    def test_scoped_gc_recognizes_retired_directory(self):
        self.put(stack="retired")
        scope = ops.Selection(self.base,backup.arguments(["prune","app","--gc","--dry-run"]))
        retired = self.base/"retired"
        retired.mkdir()
        points = meta.Catalog(self.dest).stacks["retired"]
        with patch.object(run,"Stack",side_effect=ValueError("bad inputs")):
            self.assertEqual(scope.eligible("retired",self.dest,points),(None,"stack not discovered"))
            (retired/"compose.yaml").touch()
            self.assertRaisesRegex(ValueError,"bad inputs",scope.eligible,"retired",self.dest,points)

    def test_freeze(self):
        self.put()
        self.put(2)
        for what in ("gone", "ignored", "disabled", "invalid", "detached"):
            self.stack.state.ignored = what == "ignored"
            self.policy.update(enabled=what != "disabled", targets=["elsewhere"] if what == "detached" else ["default"])
            self.stack.models.side_effect = ValueError() if what == "invalid" else None
            with patch.object(run,"discover", return_value=[] if what == "gone" else [self.stack.base]):
                problem = what in ("invalid", "detached")
                text = self.action("prune --gc", 5 if problem else 0)
            self.assertIn("retained 2 points", text)
            self.assertIn("suspended" if problem else "unmanaged", text)
            if not problem:
                self.assertNotIn("WARN", text)
            self.assertEqual(len(meta.Catalog(self.dest).stacks["app"]),2)
        self.assertEqual(set(meta.Catalog(self.dest).images), {FIRST})
        self.policy["targets"] = ["default"]
        self.layout.side_effect = fs.Refusal("storage unavailable")
        self.assertIn("storage unavailable",self.action("prune",5))
        self.layout.assert_called()

    def test_preview_and_reasons(self):
        self.put()
        self.put(2)
        self.put(3,protected=True)
        log = self.action("prune app --gc --dry-run -v")
        for phrase in ("Pruning scope       app", "Entire destination", "protected",
                       "keep_last=1", "outside all retention periods", "latest confirmed",
                       "Estimated reclaimable space"):
            self.assertIn(phrase, log)
        self.assertIn("12 B", log)
        original = fs.reading

        def read_metadata(fd, name, *args):
            self.assertFalse(name.endswith(".tar.gz"), "Opened payload for reading")
            return original(fd, name, *args)

        with patch.object(repo.Repository, "verify", side_effect=AssertionError("hashed archive")), \
                patch.object(fs, "reading", side_effect=read_metadata):
            self.assertIn("4 eligible · 48 B", self.action("verify -v --dry-run"))
            text = self.action("verify --older-than 99999d --dry-run --verbose")
            self.assertIn("4 skipped", text)
            self.assertIn("recent verification", text)
        self.assertFalse(repo.STATE.exists())

    def test_summary(self):
        self.put()
        self.put(2)
        self.put(2,stack="other")
        archive = self.root/(self.library+".tar.gz")
        archive.write_bytes(b"x"*len(archive.read_bytes()))
        text = self.action("verify app -v", 3)
        for phrase in ("3 affected recovery points across 2 stacks", "Affected · stacks/other",
                       "Expected", "Observed", "2 verified · 1 failed · 0 interrupted", "36 B read"):
            self.assertIn(phrase, text)
        with patch.object(repo.Repository, "verify", side_effect=OSError("unavailable")):
            self.assertIn("0 failed · 3 interrupted", self.action("verify app", 1))
        self.assertTrue(meta.Catalog(self.dest).images[FIRST].failure)

    def test_shared_and_missing(self):
        for name in ("app","other"):
            self.put(1,stack=name)
            self.put(2,stack=name)
        image = self.root/(self.library+".tar.gz")
        data = image.read_bytes()
        image.write_bytes(b"x"*len(data))
        with patch.object(repo.Repository, "verify", autospec=True, side_effect=repo.Repository.verify) as check:
            self.action("verify",3)
        self.assertEqual(check.call_count, 5)
        catalog = meta.Catalog(self.dest)
        self.assertTrue(catalog.images[FIRST].failure)
        self.assertEqual(catalog.affected, {"app","other"})
        self.assertIn("suspended",self.action("prune",5))
        image.write_bytes(data)
        self.assertIn("4 skipped",self.action("verify --older-than 10d"))
        self.assertIsNone(ops.status.problem(ops.status.latest("verify",None,self.dest.label)))
        self.assertFalse(meta.Catalog(self.dest).affected)
        image.unlink()
        self.action("verify",3)
        self.assertIn("GC blocked",self.action("gc",5))
        self.assertTrue(meta.Catalog(self.dest).images[FIRST].failure)

    def test_malformed_or_interrupted(self):
        old = self.put()
        self.put(2)
        path = self.root/(old+".json")
        raw = path.read_bytes()
        gc_image = publish(self.dest, self.base, meta.image_record(SECOND, ARCHIVE, FACTS))
        for data in (b"{", raw.replace(b"backup/1",b"backup/9"),None):
            if data:
                path.write_bytes(data)
            else:
                path.unlink()
            self.assertIn("GC blocked",self.action("prune --gc",5))
            self.assertFalse(meta.Catalog(self.dest).vacant(gc_image))
        path.write_bytes(raw)
        (self.root/(old+".tar.gz")).unlink()
        self.assertIn("GC blocked",self.action("gc",5))
        self.assertEqual(len(meta.Catalog(self.dest).stacks["app"]),2)

    def test_verification(self):
        name = self.put()
        record = self.root/(name+".json")
        saved = dict(fs.decode(record.read_bytes()), note="!example", extension={"v":1}, protected=True)
        record.write_bytes(fs.encode(saved))
        pair = meta.Catalog(self.dest).stacks["app"][0]
        with patch.object(self.dest, "verify", side_effect=run.Interrupted(15)):
            self.assertRaises(run.Interrupted,ops.verify_one,self.dest,pair,False)
        data = fs.decode(record.read_bytes())
        self.assertEqual(data["verification"],dict(result="interrupted", last_attempt=data["verification"]["last_attempt"],
                                                   last_success=TIME))
        self.assertFalse(meta.Catalog(self.dest).affected)
        with patch.object(self.dest, "verify", return_value=dict(ARCHIVE,sha256="a"*64)):
            self.assertRaises(fs.Refusal,ops.verify_one,self.dest,meta.Catalog(self.dest).stacks["app"][0],False)
        pair = meta.Catalog(self.dest).stacks["app"][0]
        self.assertTrue(pair.failure)
        self.assertTrue(ops.due(pair,99999999,NOW))
        self.assertEqual(pair.verification["last_success"],TIME)
        with patch.object(self.dest, "verify", side_effect=OSError):
            self.assertRaises(OSError,ops.verify_one,self.dest,pair,False)
        self.assertTrue(meta.Catalog(self.dest).stacks["app"][0].failure)
        with patch.object(repo.Repository,"verify",autospec=True,side_effect=repo.Repository.verify) as check:
            self.action("verify app --older-than 99999d")
        self.assertEqual(check.call_count,1)
        verified = fs.decode(record.read_bytes())
        self.assertEqual(verified["verification"]["result"],"passed")
        self.assertEqual(dict(verified, verification=saved["verification"]), saved)

    def test_manual_edit_and_invalidated_policy(self):
        name = self.put()
        self.put(2)
        planned = meta.Catalog(self.dest).stacks["app"][-1]
        path = self.root/(name+".json")
        path.write_bytes(fs.encode(dict(planned.data,protected=True)))
        self.assertRaises(fs.Refusal, planned.remove, self.dest)
        ops.verify_one(self.dest,planned,False)
        self.assertTrue(fs.decode(path.read_bytes())["protected"])
        self.assertFalse(meta.Catalog(self.dest).vacant(name))
        self.stack.check.side_effect = [None,fs.Refusal("changed")]
        path.write_bytes(fs.encode(planned.data))
        self.action("prune",5)
        self.assertEqual(len(meta.Catalog(self.dest).stacks["app"]),2)

    def test_untrusted_inventory_and_late_reference(self):
        self.put(1,ident=None)
        location = self.root/"stacks/app"
        for path in [location, next(location.glob("*.json"))]:
            mode = path.stat().st_mode & 0o777
            path.chmod(0o777)
            self.assertIn("GC blocked", self.action("gc",5))
            self.assertIn(FIRST,meta.Catalog(self.dest).images)
            path.chmod(mode)
        original = meta.Pair.remove
        def insert(pair, dest, **guards):
            self.put(2)
            original(pair,dest,**guards)
        with patch.object(meta.Pair,"remove",insert):
            self.assertIn("inventory changed",self.action("gc",5))
        self.assertIn(FIRST,meta.Catalog(self.dest).images)

    def test_lost_survivor(self):
        old = self.put(1)
        recent = self.put(2)
        def vanish():
            (self.root/(recent+".tar.gz")).unlink()
        original = meta.Pair.remove
        def drop(pair, dest, **guards):
            vanish()
            original(pair,dest,**guards)
        with patch.object(meta.Pair,"remove",drop):
            self.action("prune",5)
        self.assertFalse(meta.Catalog(self.dest).vacant(old))

    def test_suspended_explanations(self):
        first = self.put()
        second = self.put(2,protected=True)
        path = self.root/(first+".json")
        path.write_bytes(fs.encode(dict(fs.decode(path.read_bytes()), verification=meta.verification(TIME,reason="failed"))))
        log = self.action("prune --dry-run -v",5)
        self.assertIn(first+" · integrity suspension · failed",log)
        self.assertIn(second+" · integrity suspension · verified · protected",log)
        self.assertIn("integrity failure",self.action("gc -v --dry-run",5))

    def test_inventory_read_error(self):
        self.put()
        original = repo.Repository.inventory
        def unavailable(dest):
            data = original(dest)
            data[self.library+".tar.gz"] = dict(error="Storage access error")
            return data
        with patch.object(repo.Repository, "inventory", unavailable):
            log = self.action("verify -v", 3)
            self.assertIn("0 failed · 1 interrupted", log)
            self.assertIn("not inspectable", log)
            self.assertNotIn(" · missing", log)
        self.assertEqual(meta.Catalog(self.dest).images[FIRST].integrity, "verified")

    def test_changed_image_is_confirmed_failure(self):
        self.put()
        image = self.root/(self.library+".tar.gz")
        original = repo.Repository.verify
        def raced(dest,name,stamp):
            data = original(dest,name,stamp)
            if name == self.library+".tar.gz":
                image.write_bytes(b"!"*stamp[-1])
            return data
        with patch.object(repo.Repository,"verify",raced):
            log = self.action("verify",3)
            self.assertIn("1 failed · 0 interrupted",log)
            self.assertIn("affected recovery",log)
        self.assertTrue(meta.Catalog(self.dest).images[FIRST].failure)

    def test_ignored_and_mount_alias(self):
        old = self.put(1)
        self.put(2)
        self.stack.state.values["ignore"] = True
        self.assertIn("unmanaged",self.action("prune"))
        self.stack.state.values["ignore"] = False
        self.policy["destinations"]["alias"] = dict(self.primary, require_mount=True)
        for name in ("main","alias"):
            self.assertRaisesRegex(ValueError,"mount safeguards", self.action, "prune --target "+name)
        self.assertFalse(meta.Catalog(self.dest).vacant(old))

    def test_check_result_with_interleaved_writes(self):
        old = self.put(1)
        key = self.put(2)
        document = self.root/(key+".json")
        path = self.root/(key+".tar.gz")
        raw = path.read_bytes()
        def damage():
            path.write_bytes(b"x"*len(raw))
        for change in ("note","replace"):
            path.write_bytes(raw)
            self.action("verify")
            if change == "note":
                damage()
            original = repo.Repository.verify
            def modify(dest, name, stamp):
                result = original(dest,name,stamp)
                if name == key+".tar.gz":
                    if change == "note":
                        document.write_bytes(fs.encode(dict(fs.decode(document.read_bytes()),note="Reviewed")))
                    else:
                        damage()
                return result
            with patch.object(repo.Repository,"verify",modify):
                self.action("verify",3)
            newest = fs.decode(document.read_bytes())
            self.assertEqual(newest["verification"]["result"], "failed")
            self.assertEqual(newest["note"], "Reviewed")
            self.assertIn("suspended",self.action("prune",5))
            self.assertFalse(meta.Catalog(self.dest).vacant(old))

    def test_completion_window(self):
        self.put(1)
        intended = self.put(2)
        (self.root/(intended+".json")).unlink()
        with repo.publishing(self.dest,intended):
            self.action("verify")
            self.assertFalse(meta.Catalog(self.dest,concurrent=True).errors)
        self.assertIn("Missing manifest",self.action("verify",3))

    def test_failed_historical_library(self):
        name = self.put(1,history=True)
        self.put(2,ident=None)
        path = self.root/(name+".json")
        data = fs.decode(path.read_bytes())
        data["images"][FIRST]["archived"] = False
        path.write_bytes(fs.encode(data))
        image = self.root/(self.library+".tar.gz")
        image.write_bytes(b"X"*image.stat().st_size)
        self.action("verify",3)
        self.assertIn("suspended",self.action("prune",5))
        self.assertFalse(meta.Catalog(self.dest).vacant(name))

    def test_gc_partial_after_edit(self):
        publish(self.dest, self.base, meta.image_record(SECOND, ARCHIVE, FACTS))
        original = meta.Pair.remove
        def edit(pair, dest, **guards):
            if pair.name == meta.library(SECOND):
                path = self.root/(pair.name+".json")
                path.write_bytes(fs.encode(dict(pair.data, optional=True)))
            original(pair,dest,**guards)
        with patch.object(meta.Pair, "remove",edit):
            self.action("gc",3)
        row = ops.status.latest("gc",None,self.dest.label)
        self.assertEqual((row["state"],row["collected"]),("partial",1))
        self.assertEqual(set(meta.Catalog(self.dest).images),{SECOND})
