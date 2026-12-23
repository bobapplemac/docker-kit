# File:        tests/vault.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Initialize one dedicated synthetic repository inside an explicitly designated guest.
# SPDX-License-Identifier: 0BSD
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lib"))
from repository import Repository, lock

if not (len(sys.argv) in (3, 4) and sys.argv[1] == "--disposable-vm" and not os.geteuid()
        and subprocess.run(["systemd-detect-virt", "--vm", "--quiet"]).returncode == 0):
    sys.exit("Specify --disposable-vm and an empty directory in a disposable test guest.")
with lock("setup"):
    destination = Repository({"path":sys.argv[2]})
    description = destination.describe()
    assert description["contents"] in ("missing", "empty")
    destination.initialize(description)

    if len(sys.argv) == 4:
        from backup_setup import replace
        stack = Path(sys.argv[3])
        assert stack.is_absolute() and stack.resolve(strict=True) == stack
        directory = stack/".docker-kit"
        directory.mkdir(mode=0o700, exist_ok=True)
        path = directory/"config.yaml"
        assert not path.is_symlink() and not directory.is_symlink()
        before = path.read_bytes() if path.exists() else b""
        after = replace(before, ("backup", "destinations", "test", "path"), str(destination.path))
        path.write_bytes(after)
        path.chmod(0o600)
