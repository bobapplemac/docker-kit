# Shared Compose prerequisites

The [catalog](../standards/rules.json) separates source coverage from the `inspection` table. Each resolved or runtime subcheck names its standard, severity and required phases. A warning can block some operations while leaving others ready. Lint reports the prerequisites it could inspect. It cannot authorize an operation.

[checks.py](../lib/checks.py) evaluates caller-owned native JSON. Lint imports it. Backup, restore and monitoring run the same code under isolated system Python with private temporary inputs. The private process accepts no saved lint results. Each operation requests fresh evidence. Missing results and unavailable mandatory evidence prevent approval. The evaluator checks the SHA-256 of the sorted JSON serialization of the inspection table to detect an incompatible catalog. Update REQUIREMENTS only after reviewing a table change. This compatibility check does not prove authenticity.

## Migration from validate and validate-model

| Former evidence | Current subchecks | Enforcement |
|---|---|---|
| STACK-001 model identity | project, services | Backup, both restore phases, monitor |
| Active profile and replica counts | active-services | Monitor. The caller still owns health, state, jobs and delivery |
| STORE-001 declarations | volumes-from, mount-type | Backup and both restore phases. Bind or tmpfs only |
| STORE-002 location | input-location, bind-location | Backup and both restore phases. Project staged and absolute final paths onto the same destination |
| STORE-004 availability | input-available, bind-available | Backup and restore-start. Stage-only permits missing targets. Optional env files are exempt |
| STORE-003 host exceptions, STORE-004 external dependencies | host-resource, external-link | Advisory. A permitted bind exception never permits an external Compose input |
| STACK-001 deployed labels | runtime-path, runtime-service | Backup. Compare every project container against all profiles |
| STORE-001 and STORE-002 deployed storage | runtime-type, runtime-bind, runtime-extra, runtime-location, runtime-available | Backup. Check declared bind source, target and access, recognize config and secret targets |
| NET-005 host restrictions | networkless | Restore-start on networkless hosts |
| NET-002 alias, LIFE-001 health | shared-alias, healthcheck | Advisory. Only the external docker-internal network needs the qualified alias. For workshop, db and workshop-db both qualify as workshop-db.docker.internal |

Cleanup retains its own image protection, confirmation and immediate deletion rechecks. Restore retains safe extraction, checks every staged symlink before startup, verifies networks and active images, then re-renders at the published destination and checks required mounts again. A final failure leaves files for review. Backup retains scope, size, identity, cold verification and per-start recovery guards. Keep other writers idle throughout.

## Architectural checkpoint

Review found duplicated bind allowlists, alias construction, replica count validation and a risk of reporting readiness from partial results. The shared implementation now owns those predicates and compares returned keys with the mandatory set before approval. Restore no longer repeats an approximate hostname-prefix check. Review host-specific names manually. Presentation, suppression and extension data have no role in the decision. A missing inventory differs from a successful empty inventory. Full runtime drift and application availability remain outside these gates.

Run `python3 -B tests/test_checks.py` and `bash tests/backup-recovery.sh` from the checkout. These use temporary files and simulated evidence. The operational guides describe the separate disposable guest suites.
