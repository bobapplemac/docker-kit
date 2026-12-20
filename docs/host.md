# Installer and docker-kit

## Install on Debian 13

Use Debian 13 Trixie, root or sudo, Bash, GNU tar, curl and CA certificates. The Engine requires systemd and access to Docker's APT repository. Docker Kit installs missing prerequisites from Debian with APT. These include jq, iproute2, util-linux, curl, ca-certificates, python3, python3-yaml and acl. A minimal host without Python first needs the bootstrap's Python installation.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash
```

The bootstrap downloads one archive from GitHub main and prompts on the controlling terminal. Running downloaded code as root trusts the repository and HTTPS transport. To inspect the files first, use `./install.sh` in a trusted checkout. No Git installation is needed on the host.

On a fresh machine, press Enter for Docker Engine and Docker Kit. With Docker present, the default installs the toolkit alone. With Docker Kit already installed, choose update, verification, repair, Engine review or removal. Without a terminal the bootstrap installs or refreshes the toolkit alone.

| Explicit choice | Effect |
|---|---|
| `--tools-only` | Install the five commands and supporting files. Leave Docker as it is. |
| `--with-engine` | Install the toolkit and request managed Engine setup or adoption. |
| `--engine-only` | On a clean host, install an independently managed Engine without installing Docker Kit. |
| `--uninstall` | Remove the toolkit after confirmation. |

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --tools-only
sudo ./install.sh --engine-only --upstream --profile regular
sudo ./install.sh --engine-only --recommended --profile networkless
sudo ./install.sh --with-engine --profile regular --dry-run
sudo docker-kit doctor --check
```

These are independent examples. Engine-only setup defaults to upstream settings. Networkless always restricts networking, even with upstream settings. Missing prerequisites can prevent an Engine preview. See [Engine profiles, Proxmox safeguards, adoption and shared networks](engine.md) before making infrastructure changes.

### Migrate earlier installations

Run the current bootstrap once with `--tools-only` to migrate a per-script installation to the global revision. The older updater expects individual script revisions and a different component list. Migration uses protected hashes, checks for edits and keeps existing YAML. Very early installations may have managed commands in `/usr/local/sbin`. The installer verifies replacements before removing these older commands. Change absolute paths in operator schedules to `/usr/local/bin` and clear shell command caches with `hash -r`. Unrecorded files, unexpected links, conflicting ownership or unsafe directory permissions need manual review.

### Files and settings

| Path | Purpose |
|---|---|
| `/usr/local/bin/docker-*` | Five commands, mode 0755 |
| `/usr/local/lib/docker-kit/*.py` | Python modules, mode 0644. [Show](show.md) uses inspection.py, native.py and the existing lint, config, runtime and checks modules. |
| `/usr/local/share/docker-kit/rules.json` | Installed machine-readable catalog |
| `/usr/local/share/docker-kit/REVISION` | Installed revision for help and version reporting |
| `/etc/docker-kit.yaml` | Optional operator settings |
| `/var/lib/docker-kit/installed.json` | Public receipt with no operator configuration |
| `/var/lib/docker-kit/tools` | Protected integrity record and preserved edits |
| `/var/lib/docker-kit/in-progress.json` | Private evidence during publication |
| `/var/lib/docker-kit/host`, `monitor` | Separate Engine and monitoring records |

Initial installation creates a commented reference. Missing, empty and commented YAML use built-in defaults. Set `stack_root: /srv/docker` to use a dedicated, existing root-owned directory instead of `/opt`. Use an absolute path with real directory components protected against group or other writes. Changing it moves no data. Protect the file with `chmod 600 /etc/docker-kit.yaml` **before** adding [monitor settings](monitor.md). If the YAML is absent on migration, the installer imports protected `/etc/docker-kit/monitor.json` and leaves the original intact. Review and archive that original separately to avoid a future reimport. Existing YAML stays operator-owned. If inaccessible, use an explicit source path with `lint --source` or run discovery as an authorized user.

## Update Docker Kit

```bash
docker-kit update --check
docker-kit update --check --json
sudo docker-kit update
sudo docker-kit update --yes
```

Checks work without root. They fetch one main archive, inspect the fixed component list without executing candidate code and compare actual installed bytes. A successful inspection exits zero even with changes. JSON includes `installed`, `available`, `changed_components`, `missing_packages` and `update_available`. The installed receipt describes the last successful publication. The changed list uses current disk contents, including missing files and edits under unchanged revisions.

The receipt records one global `revision`, ruleset, UTC installation time and component SHA-256 hashes. Its digest hashes sorted logical paths, a tab, the corresponding lowercase SHA-256 and a newline per component. A 40-character lowercase hexadecimal Git commit in archive PAX metadata identifies the observed upstream source when available. Checkout installations use no commit claim. Documentation-only upstream changes leave installed files and receipt untouched. These measures detect differences and describe provenance. They cannot authenticate a compromised upstream. Installation trusts the selected source and HTTPS transport.

Review the preview and confirm to apply. Ordinary `--yes` refuses local edits. Run interactively without it to inspect differences and preserve originals under `tools/saved-*` before replacement. The default cancels. Always protect terminal output when inspecting local code. Toolkit updates leave Docker Engine, Compose, workloads and network settings alone. The fixed list of components and dependencies belongs to the installer. Use the bootstrap if a future release changes that list.

## Validate Compose stacks

Use [docker-kit lint](lint.md) for stack diagnostics, inventory and operational readiness. Doctor checks the host independently.

## Doctor, repair, and uninstall

```bash
sudo docker-kit doctor
sudo docker-kit doctor --check
sudo docker-kit doctor --json
sudo docker-kit doctor --repair --yes
sudo docker-kit engine doctor
sudo docker-kit engine repair --dry-run
sudo docker-kit uninstall --dry-run
sudo docker-kit uninstall --purge
sudo ./install.sh --uninstall --dry-run
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --uninstall
```

Doctor inspects protected records, managed files, Debian dependencies and host configuration. A toolkit-only host can pass with Docker absent. A detected Engine gets separate checks for local capabilities and network availability. Compatible independently managed Engines need no adoption. `--check` and `--json` only inspect and exit nonzero on failure. JSON separates ownership (`engine`) from check results (`engine_status`, `engine_detail`). Correct invalid operator settings manually.

**Repair keeps the installed revision.** Verified local files can restore a missing public receipt or file permissions. For damaged components the installer checks the original Git commit when available. A checkout or the current main archive can supply the same bytes. Every selected component hash must match protected evidence. If exact recovery fails, an interactive operator can choose to review an upgrade instead. The default cancels. `--repair --yes` never accepts this fallback or replaces local edits. To use an original checkout interactively, run its `./install.sh` and choose repair.

Missing prerequisites may be installed. If APT would upgrade installed packages, review that transaction separately. Toolkit repair never adopts an Engine, restarts a daemon or changes a stack. Use the separate [Engine repair preview](engine.md) before authorizing infrastructure changes.

Toolkit removal requires confirmation or `--yes`. It removes verified components and installation records. Missing components can be skipped, while local edits require review. `--purge` also removes the recognized host YAML after validation. Both retain Debian prerequisites, preserved edits, legacy settings, Engine and monitoring history, Docker, volumes, stacks and backups. Docker Kit installs no service or scheduled job of its own. Check operator schedules for obsolete references.

## Recover from a failed run

Toolkit maintenance coordinates with host operations through a nonblocking lock on the existing `/var/lib` directory. Retry after other operations finish. The installer records accepted hashes and the target hashes before replacing individual files atomically. The private marker blocks installed stack operations until verification and record publication succeed. Run `sudo docker-kit doctor --repair` or rerun the curl bootstrap if commands, Python or private modules are broken. Do not delete the marker. A changed file outside the accepted hashes still requires interactive preservation. If protected evidence is missing or contradictory, verify ownership and archive ambiguous files before retrying. Never reconstruct authority from the public receipt.

After an interrupted update, repair targets the last successful installation. If the interruption occurred during first installation, supply the same original files. Use a trusted bootstrap if installed code may have changed. Review [Engine recovery](engine.md) separately for interrupted package or daemon configuration.

## Acceptance

On a fresh disposable Debian 13 guest, run `sudo tests/bootstrap-vm.sh --disposable-vm`. It changes installed packages and toolkit files. It uses a local GitHub archive fixture to exercise streamed installation, checkout installation, read-only updates, exact repair, interrupted publication, preservation of edits and removal. It should finish with a successful lifecycle message and no installed toolkit commands.
