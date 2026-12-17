# Docker Kit

Docker Kit installs and manages rootful Docker on Debian 13 with systemd and documents conventions for native Compose deployments. It supports regular and networkless installations.

## Quick Start

With Bash, curl, CA certificates and sudo (or a root shell), stream the installer from GitHub's `main` branch.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash
```

The bootstrap downloads one archive from GitHub over HTTPS without using Git. It installs the five Docker Kit commands and offers to install or adopt Docker Engine when a terminal is available. Press Enter to skip Engine setup. An unattended run defaults to the toolkit only.

```bash
sudo docker-kit engine install --dry-run
sudo docker-kit engine install
```

For an unattended setup with Docker Engine, pass `--with-engine` to the bootstrap.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --with-engine
```

Use `/usr/local/sbin/docker-kit update --check` to compare installed scripts with `main` and `sudo docker-kit update` to refresh them without restarting or reconfiguring Docker. APT handles Engine updates. If you still have `docker-host`, rerun the quick-start bootstrap to switch to `docker-kit`.

To inspect the scripts or test them from a local checkout, clone `main` and run the installer there.

```bash
git clone --branch main https://github.com/bobapplemac/docker-kit.git
cd docker-kit
sudo ./install.sh --tools-only
sudo docker-kit engine install --dry-run
sudo docker-kit engine install
```

To refresh from a checkout, run `git pull --ff-only` and `sudo ./install.sh --tools-only`.

`sudo docker-kit doctor` checks the toolkit, Engine, and deployed stacks. `sudo docker-kit uninstall` removes the toolkit and leaves Docker running. To remove Docker Engine explicitly, use `sudo docker-kit engine uninstall`. [Repair and removal](docs/host.md#doctor-repair-and-uninstall)

## Lint Compose source from a checkout

Use Debian `python3` and `python3-yaml`. Run without sudo, Docker or a deployment environment.

```bash
./bin/docker-kit lint tests/fixtures/lint/beacon/compose.yaml
./bin/docker-kit lint --verbose --redact tests/fixtures/lint/gateway/compose.yaml
./bin/docker-kit lint --strict --json ./compose.yaml
```

[Source lint](docs/lint.md) checks authored conventions without modifying files. **Verbose output is unredacted even in pipes and files.** Use `--redact` for best-effort credential masking and review before sharing. JSON defaults to redacted. Installed distribution and native integration are planned separately.

## Validate Compose stacks

```bash
docker-kit validate ./compose.yaml
sudo docker-kit validate --host
sudo docker-kit validate --host my-stack --format json
```

Validate a checkout before deployment, or check the live configuration and mounts of running and stopped Compose containers. The validator reports `PASS`, `WARN`, or `FAIL` and exits nonzero for failed checks. [Validation guide](docs/host.md#validate-compose-stacks)

The [host guide](docs/host.md) covers prerequisites, profile selection, Docker adoption, doctor, repair, uninstall, and VM test results. Use [docker-cleanup](docs/cleanup.md) to review and remove unused images and build cache after an upgrade.

Use [docker-backup and docker-restore](docs/backup-restore.md) to archive a Compose stack, optionally send it over SSH, and restore it from a local copy.

Use [docker-monitor](docs/monitor.md) to check Compose health, push to Uptime Kuma, and report image updates with optional release suggestions and SMTP notifications.

The [deployment specification](docs/specification.md) defines the host and Compose conventions. Native Docker and Compose remain sufficient to operate every stack. The [roadmap](docs/roadmap.md) tracks remote backups, monitoring, and upgrades.

The [Milestone 0 review](docs/milestone-0.md) records the original installer revision, host-standard gaps, and Milestone 1 test gates.

The [Milestone 6 review](docs/release-readiness.md) records the tested configurations and the decisions to revisit if work on `docker-upgrade` resumes.

Docker Kit is available under the [0BSD license](LICENSE).

Get the latest scripts from `main`. Each script has its own `r#` revision in its header. The [changelog](CHANGELOG.md) and Git history track revision changes.
