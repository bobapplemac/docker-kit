# File:        tests/test_restore_compose.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exact service edits, retained evidence and unpublishable recoveries.
# SPDX-License-Identifier: 0BSD
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import shlex
from types import SimpleNamespace
from unittest.mock import patch

from test_manifests import FIRST, SECOND, point
from test_repository import Temp
from test_restore import CONTROL, DIR, FILE, HARD, MAPPED, content, fixture

import backup_run as run
import manifests as meta
import restore
import restore_compose as compose
import restore_images as images
import restore_tree as tree
import receiver as fs
import repository as repo


PRIMARY = Path("compose.yaml")
OVERRIDE = Path("compose.override.yaml")
DOC = ('# Keep this\r\nname: app\r\nservices:\r\n  app:\r\n    image: "demo:${VERSION}"  # private comment\r\n'
       '    command: ["sleep", "600"]\r\n    environment: {X: "unchanged"}\r\n')
MODEL = {"app":FIRST}


class Compose(Temp):
    def setUp(self):
        super().setUp()
        self.root = self.base/"restored"
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.err = self.enterContext(redirect_stderr(io.StringIO()))

    def instance(self, doc=DOC, more=None, extra=CONTROL):
        base = [("app",DIR),("app/compose.yaml",FILE,doc.encode())]
        files = ["compose.yaml"]
        if more:
            base.append(("app/compose.override.yaml",FILE,more.encode()))
            files.append("compose.override.yaml")
        data,raw = fixture(extra,base=base,inputs=files)
        dest = tree.Tree(data,self.root,{})
        held = dest.inspect(io.BytesIO(raw))
        return dest, held, raw

    def test_preserve(self):
        dest,held,raw = self.instance()
        dest.edits = compose.plan(dest,MODEL)
        self.assertEqual(dest.edits[PRIMARY],DOC.replace("demo:${VERSION}",FIRST).replace(
            "    command:", "    pull_policy: never\r\n    command:").encode())
        compose.preview(dest)
        self.assertNotIn("private comment",self.out.getvalue())
        self.assertIn("--- compose.yaml.original",self.out.getvalue())
        self.assertNotIn("unchanged",self.out.getvalue())
        with dest.reserve(held,"sample"):
            dest.inspect(io.BytesIO(raw),write=True)
            self.assertFalse((self.root/PRIMARY).exists())
            dest.finish(held)
        self.assertEqual((self.root/"compose.yaml.original").read_bytes(), DOC.encode())
        self.assertEqual((self.root/PRIMARY).read_bytes(), dest.edits[PRIMARY])
        for filename in (PRIMARY,"compose.yaml.original"):
            self.assertEqual((self.root/filename).stat().st_mode & 0o777, 0o640)
        state = fs.decode((self.root/".docker-kit/state.json").read_bytes())
        self.assertTrue(state["keep"])
        self.assertEqual(state["restore"]["originals"],["compose.yaml.original"])

    def test_winning_fields(self):
        second = "services:\n  app: {image: tag:x, labels: {token: example}}\n"
        dest,_,_ = self.instance(more=second)
        changes = compose.plan(dest,MODEL)
        self.assertEqual(changes, {OVERRIDE:second.replace("tag:x",FIRST+", pull_policy: never").encode()})
        dest.edits = changes
        compose.preview(dest)
        self.assertNotIn("example",self.out.getvalue())
        policy = "services:\n  app:\n    pull_policy: 'always'  # keep\n"
        dest,_,_ = self.instance(more=policy)
        changes = compose.plan(dest,MODEL)
        self.assertEqual(changes[OVERRIDE],policy.replace("always","never").encode())
        self.assertEqual(changes[PRIMARY],DOC.replace("demo:${VERSION}",FIRST).encode())
        dest,_,_ = self.instance(more=policy.replace("always","never"))
        self.assertEqual(set(compose.plan(dest,MODEL)), {PRIMARY})
        self.assertEqual(compose.plan(dest,{}),{})

    def test_build_and_no_newline(self):
        build = "services:\n  app:\n    build:\n      context: ."
        dest,_,_ = self.instance(build)
        result = compose.plan(dest,MODEL)[PRIMARY].decode()
        self.assertEqual(result,build.replace("build:",f"image: {FIRST}\n    pull_policy: never\n    build:"))
        dest,_,_ = self.instance("services:\n  app:\n    image: old")
        self.assertTrue(compose.plan(dest,MODEL)[PRIMARY].endswith(b"\n    pull_policy: never"))

    def test_manual_alternatives(self):
        for extra in [[("app/compose.yaml.original",FILE,b"keep")],[("app/same",HARD,"app/compose.yaml")]]:
            dest,_,_ = self.instance(extra=extra)
            self.assertRaises(fs.Refusal,compose.plan,dest,MODEL)
        for source in ("x-base: &base {image: a}\nservices: {app: {<<: *base}}",
                       "services: {app: &base {image: tag:v1}, web: *base}",
                       "services: {app: {image: !reset null}}",
                       "services: {app: {extends: base}}", "services: {app: {command: sleep}}"):
            dest,_,_ = self.instance(source)
            self.assertRaises(fs.Refusal,compose.plan,dest,MODEL)
        self.assertFalse(self.root.exists())

    def test_original_appears_after_inspection(self):
        dest,held,raw = self.instance()
        dest.edits = compose.plan(dest,MODEL)
        with self.assertRaises(FileExistsError), dest.reserve(held,"sample"):
            (self.root/"compose.yaml.original").write_bytes(b"preserve")
            dest.inspect(io.BytesIO(raw),write=True)
        self.assertEqual((self.root/"compose.yaml.original").read_bytes(),b"preserve")
        self.assertTrue(run.incomplete(self.root))
        self.assertFalse((self.root/PRIMARY).exists())

    def test_do_not_create_an_omitted_mount_as_an_original(self):
        dest,_,raw = self.instance()
        dest.data["storage"]["./compose.yaml.original"] = dict(
            type="mountpoint",backup="mountpoint",kind="file",size=0,omitted=True)
        candidate = tree.Tree(dest.data,self.root,{})
        candidate.inspect(io.BytesIO(raw))
        self.assertRaises(fs.Refusal,compose.plan,candidate,MODEL)

    def test_do_not_recreate_omitted_state(self):
        dest,held,raw = self.instance(extra=[])
        dest.storage[Path(".docker-kit/state.json")] = dict(
            type="mountpoint",backup="mountpoint",kind="file",size=0,omitted=True)
        dest.edits = compose.plan(dest,MODEL)
        with dest.reserve(held,"sample"):
            dest.inspect(io.BytesIO(raw),write=True)
            dest.finish(held)
        self.assertFalse((self.root/".docker-kit/state.json").exists())
        self.assertIn("deliberately omitted",self.err.getvalue())

    def test_blocked_preserves_data_and_pending_images(self):
        doc = "x-base: &base {image: app:v1}\nservices: {app: {<<: *base}}\n"
        dest,_,raw = self.instance(doc,extra=MAPPED)
        record = point()
        record.update(archive=dest.data["archive"])
        source = self.base/"fixture.json"
        source.write_bytes(fs.encode(record))
        (source.parent/record["archive"]["filename"]).write_bytes(raw)
        args = SimpleNamespace(offline=True,no_images=False,verify=False,yes=True,dry_run=False,map=[],
                               allow_metadata_loss=False,local=False,manifest=str(source),destination=str(self.root))
        def inspect(ref):
            return dict(Id=FIRST if ref==FIRST else SECOND,Os="linux",Architecture="amd64")
        with patch.object(images,"inspect",side_effect=inspect),patch.object(images,"engine",side_effect=AssertionError()):
            self.assertEqual(restore.restore(args),5)
        self.assertTrue(run.incomplete(self.root))
        self.assertFalse((self.root/PRIMARY).exists())
        self.assertEqual((self.root/"compose.yaml.incomplete").read_text(),doc)
        self.assertEqual((self.root/"data/db").read_bytes(),b"database")
        receipt, = (repo.STATE/"pending").glob("*.json")
        self.assertEqual(repo.local(receipt)["images"],[FIRST])
        self.assertNotIn("up -d", self.out.getvalue())
        self.assertIn("Restoration incomplete", self.err.getvalue())

    def test_missing_map_suggestions(self):
        data,_ = fixture(MAPPED, storage=content())
        data["storage"]["./data"]["target"] = str(self.base/"path with ' quote")
        args = SimpleNamespace(offline=True,verify=True,local=False,map=[],manifest="my point.json",
                               destination=str(self.root))
        self.assertRaises(fs.Refusal,restore.selection,args,data)
        commands = [shlex.split(s) for s in self.out.getvalue().splitlines() if "docker-restore" in s]
        self.assertEqual(len(commands),2)
        self.assertIn("--map",commands[0])
        self.assertNotIn("--local",commands[0])
        self.assertIn("--local",commands[1])
        self.assertNotIn("--map",commands[1])
        for command in commands:
            self.assertEqual(command[1],"my point.json")
            self.assertTrue({"--offline","--verify","--dry-run"} <= set(command))

    def test_mapping_requires_recorded_mount_at_original_location(self):
        data,_ = fixture(MAPPED,storage=content())
        target = self.base/"offline"
        record = data["storage"].pop("./data")
        record.update(target=str(target),require_mount=str(self.base))
        data["storage"]["./data=1"] = record
        args = SimpleNamespace(local=False,map=[],manifest="point.json",destination=str(self.root))
        self.assertRaises(fs.Refusal,restore.selection,args,data)
        self.assertIn("--local",self.out.getvalue())
        self.assertNotIn("--map",self.out.getvalue())
        args.map = ["./data=1="+str(target)]
        path,mapped = restore.selection(args,data)
        self.assertRaisesRegex(fs.Refusal,"mount",tree.Tree,data,path,mapped)
        tree.Tree(data,path,{Path("data=1"):self.base/"different=new"})
        tree.Tree(data,path,{})
        self.assertFalse(self.root.exists())

    def test_matching_digest_and_advance_verification(self):
        record = point()
        ref = "app@"+FIRST
        record["services"]["app"]["image"] = ref
        record["services"]["app"]["replicas"][0]["image"] = ref
        args = SimpleNamespace(offline=True,no_images=False,verify=True,dry_run=False)
        here = dict(Id=FIRST,Os="linux",Architecture="amd64")
        with patch.object(images,"inspect",return_value=here),patch.object(images.Recovery,"library_pair",return_value=object()), \
             patch.object(images.Recovery,"archive") as check:
            plan = images.Recovery(record,"",self.base,args)
            check.assert_called_once_with(FIRST,load=False)
            self.assertFalse(plan.pins)
            self.assertFalse(plan.tags)
            check.side_effect = fs.Refusal("bad hash")
            self.assertRaisesRegex(fs.Refusal,"bad hash",images.Recovery,record,"",self.base,args)

    def test_preflight_hides_all_fallbacks(self):
        for expr in ("${POLICY-secret}", "${POLICY+secret}", "${POLICY:-secret}", "${POLICY:${SECRET}}"):
            source = DOC.replace("    command:",f"    pull_policy: '{expr}' # secret\r\n    command:")
            dest,_,_ = self.instance(source)
            dest.edits = compose.plan(dest,MODEL)
            compose.preview(dest)
            self.assertNotIn("secret",self.out.getvalue())

    def test_replaced_destinations_untouched(self):
        for part in ("", ".docker-kit"):
            self.root = self.base/("root" if not part else "private")
            dest,held,raw = self.instance()
            dest.edits = compose.plan(dest,MODEL)
            with dest.reserve(held,"sample"):
                dest.inspect(io.BytesIO(raw),write=True)
                changed = self.root/part
                saved = changed.rename(self.base/("saved-"+self.root.name))
                state = self.root/".docker-kit/state.json"
                state.parent.mkdir(parents=True)
                state.write_bytes(b'{"keep":true}')
                with self.assertRaisesRegex(fs.Refusal, "changed"):
                    dest.finish(held)
                self.assertEqual(state.read_bytes(),b'{"keep":true}')
                self.assertTrue((saved/("restore-incomplete.json" if part else run.MARKER)).exists())
                self.assertFalse((self.root/PRIMARY).exists())

    def test_recheck_validated_content(self):
        source = "name: app\nservices: {app: {image: app:v1}}\n"
        dest,held,raw = self.instance(source)
        dest.data["services"] = {"app":point()["services"]["app"]}
        dest.data["images"] = point()["images"]
        plan = SimpleNamespace(chosen=MODEL,data=dest.data,pins={},reference=lambda _: "app:v1",check_refs=lambda: None)
        model = dict(name="app",services={"app":dict(image="app:v1",platform="linux/amd64")})
        with patch.object(compose.native,"render",return_value=(model, False)), dest.reserve(held,"sample"):
            dest.inspect(io.BytesIO(raw), write=True)
            compose.validate(dest,plan)
            (self.root/"compose.yaml.incomplete").write_text(source.replace("v1","v2"))
            with self.assertRaisesRegex(fs.Refusal,"before publication"):
                dest.finish(held)
            self.assertTrue(run.incomplete(self.root))
            self.assertFalse((self.root/PRIMARY).exists())
        for changed in (dict(app=dict(image="app:v2")), dict(app=dict(image="app:v1",platform="linux/arm64")),
                        dict(model["services"],extra=dict(image="app:v1")), {}):
            self.assertRaises(fs.Refusal,compose.check_model,dict(model,services=changed),plan)

    def test_historical_name_conflict_requires_reconciliation(self):
        record = point(history=True)
        here = dict(Id=FIRST,Os="linux",Architecture="amd64")
        with patch.object(images,"inspect",side_effect=lambda key:here if key == FIRST else dict(Id=SECOND)), (
                patch.object(images,"engine",side_effect=AssertionError())):
            plan = images.Recovery(record,"",self.base,SimpleNamespace(offline=True,no_images=False))
            self.assertTrue(plan.blockers)
            self.assertFalse(plan.tags or plan.pins)
            plan.apply()

    def test_source_host_mount_and_canary_survive(self):
        dest,_,_ = self.instance()
        (self.root/"data").mkdir(parents=True)
        record = dict(type="contents",backup="contents",size=0,kind="directory",canary=".online",
                      require_mount=str(self.base))
        dest.data["storage"] = {"./data":record}
        for available in (False,True):
            if available:
                (self.root/"data/.online").touch()
            self.assertRaisesRegex(ValueError,"mount",restore.recorded_storage,dest,{})
        del record["require_mount"]
        self.assertTrue(restore.recorded_storage(dest,{}))
        (self.root/"data/.online").unlink()
        self.assertRaisesRegex(ValueError,"canary",restore.recorded_storage,dest,{})

    def test_advice_suppressed_for_shell_and_unobserved_service(self):
        dest,_,_ = self.instance()
        dest.data.update(stack_path=str(self.root),stack=self.root.name)
        model = dict(name=self.root.name,services={"app":dict(image="app:v1")})
        dest.data["compose"].update(drift=False,project=self.root.name)
        dest.data["services"] = {"app":point()["services"]["app"]}
        recovery = SimpleNamespace(chosen=MODEL,data=dest.data,pins={},reference=lambda _: "app:v1",
                                   args=SimpleNamespace(no_images=False),manual=False,check_refs=lambda:None)
        stack = SimpleNamespace(files=[self.root/PRIMARY],models=lambda:(model,model),profiles=lambda:[],
                                state=None,docs=[],args=None,check=lambda:None)
        env = SimpleNamespace(conflicts=[],raw=None,texts=[],service_texts=[],passthrough=[])
        with patch.object(restore.run,"Stack",return_value=stack), patch.object(restore.checks,"inspect",return_value=[]), \
             patch.object(restore.checks,"outcome",return_value="ready"), patch.object(restore.checks,"host_profile"), \
             patch.object(restore.environment,"Environment",return_value=env), patch.object(restore.setup,"Inspection",
                return_value=SimpleNamespace(issues=[])),patch.object(restore.native,"inventory",return_value=[]), \
             patch.dict(restore.os.environ,{},clear=True):
            restore.prerequisites(dest,recovery)
            with patch.dict(restore.os.environ,DOCKER_DEFAULT_PLATFORM="linux/arm64"):
                self.assertRaisesRegex(fs.Refusal,"shell overrides",restore.prerequisites,dest,recovery)
            with patch.dict(restore.os.environ,CHANNEL="private"):
                env.raw = b"TAG=${CHANNEL:-v1}\n"
                self.assertRaisesRegex(fs.Refusal,"CHANNEL",restore.prerequisites,dest,recovery)
                env.raw = b"TAG='${CHANNEL:-v1}'\n"
                restore.prerequisites(dest,recovery)
            env.texts = ["${PWD:-/srv}/data"]
            self.assertRaisesRegex(fs.Refusal,"PWD",restore.prerequisites,dest,recovery)
            env.texts = []
            full = dict(model,services={**model["services"],"worker":dict(image="app:v1",profiles=["manual"])})
            with patch.dict(dest.data["services"],worker=point()["services"]["app"]):
                stack.models = lambda:(full,model)
                self.assertRaisesRegex(fs.Refusal,"omits services",restore.prerequisites,dest,recovery)
                dest.data["services"]["worker"]["replicas"] = []
                restore.prerequisites(dest,recovery)
            stack.models = lambda:(model,model)
            env.conflicts = ["TAG","COMPOSE_PROJECT_NAME"]
            restore.postcheck(dest,recovery)
            self.assertNotIn("up -d",self.out.getvalue())
            self.assertIn("COMPOSE_PROJECT_NAME",self.out.getvalue())
            env.conflicts = []
            for changed in (dict(model,name="other"),dict(model,services={"app":{"image":"app:other"}}),
                            dict(model,services={"app":{"image":"app:v1","platform":"linux/arm64"}})):
                stack.models = lambda:(model,changed)
                self.assertRaises(fs.Refusal,restore.prerequisites,dest,recovery)
            stack.models = lambda:(model,model)
            recovery.chosen = {}
            self.assertRaisesRegex(fs.Refusal,"without proven",restore.prerequisites,dest,recovery)

    def test_historical_tag_race_cannot_reassign(self):
        data = point(history=True)
        args = SimpleNamespace(offline=True,no_images=False)
        with patch.object(images,"identity",side_effect=[FIRST,None]),patch.object(images,"inspect",
                return_value=dict(Id=FIRST,Os="linux",Architecture="amd64")):
            plan = images.Recovery(data,"",self.base,args)
            self.assertFalse(plan.tags or plan.pins)
            self.assertRaisesRegex(fs.Refusal,"tag changed",plan.unchanged)

    def test_image_load_is_not_a_mutable_tag_change(self):
        data = point(history=True)
        data["services"]["app"]["image"] = FIRST
        local = {}
        with patch.object(images,"inspect",side_effect=local.get),patch.object(images.Recovery,"library_pair",
                return_value=("library","available")):
            plan = images.Recovery(data,"",self.base,SimpleNamespace(no_images=False,offline=True))
            self.assertTrue(plan.blockers)
            self.assertNotIn(FIRST,plan.before)
            with patch.object(plan,"archive",side_effect=lambda ident,load:local.update(
                    {ident:dict(Id=FIRST,Os="linux",Architecture="amd64")})):
                plan.apply()

    def test_only_release_when_cleanup_discovers_same_files(self):
        dest,_,_ = self.instance()
        self.root.mkdir()
        (self.root/PRIMARY).touch()
        with patch.object(restore.config,"load",return_value={"stack_root":str(self.base)}):
            self.assertTrue(restore.discoverable(dest))
            dest.files.append(Path("production.yaml"))
            self.assertFalse(restore.discoverable(dest))
            dest.files = [Path("docker-compose.yml")]
            self.assertFalse(restore.discoverable(dest))
        with patch.object(restore.config,"load",side_effect=ValueError("missing")):
            self.assertFalse(restore.discoverable(dest))
