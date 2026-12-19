# Milestone D · implementation plan, 2026-12-19

The completed workshop supersedes the earlier D proposal. Keep the five regular public commands, curl bootstrap and a single main snapshot. No releases, generated deployment files or build step.

1. Separate portable standards and private code. Establish safe stack selection, one optional host YAML and a validated configurable root. Explicit source inspection preserves the deterministic C contract.
2. Replace both validators together. Catalog mandatory subchecks by operation phase. Reuse raw checks from Python with fresh caller-owned JSON. Preserve the Bash transaction checks and timing. Review this boundary before expanding the implementation.
3. Integrate controlled native evidence, runtime inventory, host summary and focused readiness. Automatic mode attempts appropriate trusted local evidence. A skipped check never proves readiness. Reserve exit 5 for a confirmed focused blocker, behind failure, invalidity and incomplete evidence.
4. Extend distribution and lifecycle across /usr/local/bin, private lib, share and state. Protect edits and record interrupted publication. Prefer a verified reinstall over transaction replay. Test and publish only coherent installation boundaries.
5. Run isolated regression and guest tests, independent review and remediation. Record evidence outside Git.

Default lint selects a local conventional definition or, only if none exists, host inventory. No upward search. Keep stricter operational selection. Configuration precedence for future metadata remains CLI, local YAML, recipe, host YAML and built-ins. Defer show, setup, waiver syntax, comprehensive drift monitoring and Engine changes.

## Internal checkpoint · after consumer migration

Reviewed bin/docker-backup, docker-restore, docker-monitor and docker-cleanup against the C4 versions and the new checks.py and rules.json. Both old entry points and the old jq model evaluator are absent. Bash passes fresh private models and inventory directly, Python selects a catalog phase and returns status from required raw rows. No lint filter, YAML metadata, public report or waiver reaches this decision. A model failure does not turn into a lint severity decision. A future caller should reuse inspect with its own evidence, adding a catalog phase only for a genuinely new decision.

The standard and operational result must come from the same raw observation. In particular, a dynamic list of only failed findings cannot identify which mandatory checks actually ran. Review missing rows as unknown and pair the mandatory map with the evaluator to detect incompatible copies. Distinguish active replicas from all authored services. Avoid repeated scale validation and host-prefix advice in the consumers. The shared alias predicate qualifies an already prefixed key once and limits advice to the actual shared network.

Keep fresh backup mount identity and per-restart guards, archive boundaries and capacity in backup. Restore must project absolute paths through staging and recheck in the real destination before startup. The additional post-publication check is intentional. Cleanup owns deletion and monitor owns alert state. A common lifecycle controller would add risk and couple unrelated failure handling. Retain the small private Python entry point, one phase argument and JSON supplied by the caller. Test malformed and unavailable evidence at that boundary independently of the public presentation.
