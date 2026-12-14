# docker-upgrade — deferred design

Most ambitious utility; explicitly not required for first release. Reevaluate language after other utilities are working; Python is acceptable and likely appropriate for source-preserving edits and complex version logic. Do not design a shared management engine in anticipation of this feature. No automatic cron upgrades. Interactive, native Docker/Compose orchestrator.

## User interface and scenarios

`docker-upgrade [stack]`, optional --check/--dry-run. Infer stack from cwd or offer list under /opt. Inspect resolved Compose and original source. Support pull/recreate existing mutable tags, pinned version changes, custom rebuild with refreshed base, Dockerfile FROM version changes, versioned Dockerfile copies and mixed image/build services. User selects service/target and approves actual diff. No blind global string replacement, no overwriting source with rendered Compose. Preserve comments, anchors, env interpolation, existing files and user edits. Refuse ambiguous transformations and provide manual route.

## Nextcloud acceptance use case

Owner builds custom derived Nextcloud image each version bump and keeps historical Dockerfiles with version in filename. New upgrade must copy current Dockerfile to a new versioned filename, edit base version in new copy, update Compose build.dockerfile reference (and versioned local image tag if applicable), build new image, recreate selected service, preserve all previous Dockerfiles byte-for-byte. Inspect owner's actual files before implementing assumptions; example names and versions are illustrative only.

Before:
```yaml
services:
  nextcloud:
    image: local/nextcloud:32.0.3
    build:
      context: ./nextcloud
      dockerfile: Dockerfile-32.0.3
```
`Dockerfile-32.0.3`: `FROM nextcloud:32.0.3-apache` plus existing custom instructions.
After selecting 32.0.5: create `Dockerfile-32.0.5` with `FROM nextcloud:32.0.5-apache`; update image and dockerfile references; old files remain untouched. Do not overwrite existing target file silently. Check actual supported Nextcloud upgrade paths; sequential major upgrades and app compatibility matter. No automatic downgrade after migrations.

## Version discovery

Reuse actual registry logic when warranted, not speculative framework. Strategies: auto, pull, retag, rebuild, versioned-build, manual, ignore. Policies: same-tag, same-minor, same-major, latest-stable, manual. Numeric version comparison; exclude prerelease by default; preserve variant suffixes (apache/fpm, slim-bookworm/alpine etc.), optional v prefix, arbitrary tag patterns only when configured. Distinct major version confirmation; do not assume all tags are semver. Handle digest pins, ARG in FROM, multiple external base images and stage aliases incrementally; refuse unsupported ambiguity. Allow manual version entry and check existence/platform.

Optional Compose extension `x-upgrade` (future proposal, not required for ordinary stacks):
```yaml
x-upgrade:
  backup: required
  services:
    nextcloud:
      strategy: versioned-build
      version_policy: same-major
      upstream: docker.io/library/nextcloud
      tag_pattern: '{version}-apache'
      dockerfile_pattern: 'Dockerfile-{version}'
      image_pattern: 'local/nextcloud:{version}'
    postgres:
      strategy: pull
      version_policy: same-tag
```
Monitor can eventually use this metadata to check upstream custom image updates. Optional trusted preflight/pre-backup/post-backup/pre-upgrade/post-upgrade/verify hooks later, never execute unreviewed extension code automatically. Example verification: `docker compose exec -T -u www-data nextcloud php occ status` (verify actual stack).

## Execution and failure handling

Discover → plan/diff → approve → stage/pull/build before downtime where practical → cold backup of original state (required for Nextcloud policy) → apply validated source changes → native Compose recreate/wait → verify health and application → human review → optional cleanup. Prevent staging or pulling a mutable tag from silently changing original backup restart behavior. Scope commands to approved services and staged config; don't accidentally upgrade unrelated dependencies. Preserve old image identity and source; avoid cleanup until administrator verifies. Use locking when needed; revalidate files haven't changed before applying. Report exact failure stage and recovery options. Config rollback, image rollback and data rollback are distinct; reverting image alone can corrupt migrated data. No automatic destructive rollback. Full restoration needs appropriate backup, old image and explicit approval.

Networkless: pull-only upgrades may be supported; general-purpose rebuilds not a supported requirement. Test simple pull first, then pinned edits, then custom rebuilds, then versioned Nextcloud workflow. Include source-preservation, failure/partial changes, backups, stale plan, registry errors and migration safety tests. Do not implement this milestone until explicitly requested.
