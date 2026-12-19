# File:        tests/revision.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Check a proposed publication against the last published Git tree.
# SPDX-License-Identifier: 0BSD
"""Check a proposed publication against the last published Git tree."""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True)


def number(text):
    if not re.fullmatch(r"r[1-9][0-9]*\n", text):
        sys.exit("Expected a single rN line in REVISION.")
    return int(text[1:])


if len(sys.argv) != 2:
    sys.exit("Usage: python3 -B tests/revision.py origin/main")
base = git("rev-parse", "--verify", "--end-of-options", sys.argv[1]+"^{commit}").strip()
changed = git("diff", "--name-only", base, "--", "install.sh", "bin", "lib", "standards/rules.json")
current = number((ROOT/"REVISION").read_text())
if git("ls-tree", "--name-only", base, "REVISION"):
    previous = number(git("show", base+":REVISION"))
    if current < previous or (changed and current == previous):
        sys.exit("Increase REVISION before publishing changed runtime components.")
else:
    headers = git("grep", "^# Revision:", base, "--", "install.sh", "bin", "tests")
    history = git("show", base+":CHANGELOG.md")
    previous = max(map(int, re.findall(r"\br(\d+)\b", headers + history)))
    print(f"Historical maximum r{previous} across {len(headers.splitlines())} headers and changelog.")
    if current != previous + 1:
        sys.exit("Initial revision must immediately follow the historical maximum.")
if not re.search(rf"^## r{current}\b", (ROOT/"CHANGELOG.md").read_text(), re.M):
    sys.exit("Add the current revision heading to CHANGELOG.md.")
for path in sorted((ROOT/"bin").glob("docker-*")):
    expected = f"{path.name} · Docker Kit r{current}\n"
    for flag in ("--help", "--version"):
        result = subprocess.check_output([path, flag], text=True, timeout=5)
        if not result.startswith(expected):
            sys.exit(f"Unexpected revision for {path.name} {flag}.")
print(f"Docker Kit r{current} · publication check passed.")
