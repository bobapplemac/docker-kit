# File:        tests/test_backup_policy.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Shared resource, inheritance and backup policy regressions.
# SPDX-License-Identifier: 0BSD
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lib"))
import backup_policy as policy
import filesystem
import settings


def layers(*documents):
    state = settings.Settings()
    for layer, text in zip(("host", "recipe", "local"), documents):
        state.apply(layer, layer, settings.document(text.encode(), layer))
    state.validate()
    return state


class Policy(unittest.TestCase):
    def test_published_examples(self):
        doc = (Path(__file__).resolve().parents[1]/"standards/backup.md").read_text()
        state = settings.Settings()
        snippets = re.findall(r"```yaml\n(.*?)\n```",doc,re.S)
        minimal = layers("{}", "{}", snippets.pop())
        self.assertTrue(minimal.clean, minimal.problems)
        self.assertEqual(minimal.values["directories"], {
            "./sessions": {"backup": "symlink"}, "./media": {"backup": "mountpoint"}})
        for layer, key, raw in zip(("host","recipe","local"), ("defaults","x-docker-kit",None), snippets, strict=True):
            node = settings.document(raw.encode(),layer)
            state.apply(layer,layer,node.fields()[key] if key else node)
        state.validate()
        self.assertTrue(state.clean,state.problems)
        prefs = state.values["backup"]
        self.assertEqual(set(policy.targets(prefs)), {"primary","offsite"})
        self.assertEqual(prefs["max_size"], "500G")
        self.assertEqual(prefs["retention"], policy.RETENTION)
        self.assertEqual(state.values["directories"]["./app/data"]["backup"], "contents")
        self.assertEqual(state.values["monitor"], policy.DEFAULTS["monitor"])

    def test_resolution(self):
        state = layers("""
backup:
  enabled: true
  tags: [offsite]
  destinations:
    inherit: {path: /srv/safe}
    primary: {path: /srv/one, default: true}
    vault: {path: /vault/two, require_mount: /vault, ssh: archive}
  max_size: 20G
  retention: {keep_daily: 9}
  compression: {level: 1}
directories:
  ./data: {owner: '1001'}
""", """
directories: {./data: {mode: "0700"}}
backup: {enabled: false, max_size: 4G, targets: [default, primary, vault], tags: [hourly, default]}
monitor: {backup: {grace_period: 30m}}
""", """
backup:
  enabled: {inherit: host}
  max_size: {inherit: builtin}
  tags: []
  destinations: {primary: {path: /srv/new}}
  compression: {threads: 4}
directories: {./data: {backup: contents}}
monitor: {backup: {grace_period: 0}}
""")
        self.assertTrue(state.clean, state.problems)
        self.assertEqual(state.values["directories"]["./data"],
                         dict(backup="contents", mode="0700", owner="1001"))
        prefs = state.values["backup"]
        self.assertEqual(state.winner(("backup", "destinations", "primary", "default"))["source"], "host")
        self.assertTrue(prefs["enabled"])
        self.assertEqual(prefs["tags"], [])
        self.assertEqual(prefs["max_size"], "5G")
        self.assertEqual(prefs["compression"], dict(level=1, threads=4, nice=10))
        self.assertEqual(policy.seconds(state.values["monitor"]["backup"]["grace_period"]), 0)
        self.assertEqual(state.winner(("monitor","backup","grace_period"))["source"],"local")
        self.assertEqual(list(policy.targets(prefs)), ["primary", "vault"])
        self.assertEqual(list(policy.targets(prefs, ["default"])), ["primary"])
        self.assertEqual(list(policy.targets(prefs, ["vault"])), ["vault"])
        self.assertEqual(list(policy.targets(prefs, inventory=True)), ["inherit", "primary", "vault"])
        self.assertRaises(ValueError, policy.targets, prefs, ["missing"])
        self.assertRaises(ValueError, policy.targets, policy.DEFAULTS["backup"])

    def test_boundaries(self):
        self.assertEqual(policy.reserve("2G", 1), 2**31)
        self.assertEqual(policy.reserve("5%", 21), 2)
        self.assertEqual(policy.size("512MiB"), 512 << 20)
        self.assertEqual(policy.size("9000"), 9000)
        self.assertEqual(policy.seconds("48h"), 172800)
        for item in ("mode: warm", "enabled: 'true'", "tags: null", "tags: [X]", "tags: [a, a]",
                     "tags: [null]", "tags: [true]", "targets: []", "targets: [all, daily]",
                     "max_size: 0", "max_size: 0G", "max_size: -1", "max_size: 100E",
                     "compression: {level: 10}", "compression: {threads: 0}", "compression: {nice: 20}",
                     "retention: {keep_yearly: false}", "staging: {min_free_space: 101%}",
                     "destinations: {all: {path: /backup}}", "destinations: {vault: {default: true}}",
                     "destinations: {vault: {path: /backup, ssh: '-A'}}",
                     "staging: {require_mount: /unrelated}", "staging: {path: /a/../../private}",
                     "staging: {path: /tmp/$NAME}", "staging: {path: relative}"):
            with self.subTest(item=item):
                self.assertFalse(layers("backup: {" + item + "}").valid)
        for item in ("setup: {}", "monitor: {backup: {max_age: 7d}}", "monitor: {backup: {grace_period: nope}}",
                     "files: {./a: {backup: no}}",
                     "files: {./a: {backup: mountpoint, symlink: ../b}}"):
            self.assertFalse(layers(item).valid)

    def test_required_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for kind in ("mountpoint", "symlink"):
                settings_ = dict(directories={"./data": {"backup":kind}})
                plan = filesystem.Plan(root, settings_, {}, {}, set(), {}, False)
                self.assertEqual(plan.items[0].status, "blocked")
                self.assertFalse(plan.items[0].actions)
            (root/"target").mkdir()
            (root/"link").symlink_to("target")
            item = filesystem.resource(root, "directories", "./link", {"backup":"symlink"}, {})
            self.assertEqual(item.target, root/"target")
            self.assertTrue(filesystem.storage_identity([item]))
