# Initial Codex handoff prompt

This archived prompt records the original Milestone 0 instructions and repository layout. See the [Milestone 0 review](../milestone-0.md) for the outcome and the [roadmap](../roadmap.md) for the current implementation sequence.

You are helping me build `docker-kit`, my canonical opinionated Docker installation and convenience toolkit for Debian 13 and compatible derivatives.

Read AGENTS.md, SPECIFICATION.md, ROADMAP.md and docs/ in full. The specification captures my deployment conventions; the utility contracts describe the intended eventual feature set, not an instruction to implement everything now. I want a collection of small, readable shell scripts on top of bog-standard Docker, Docker Compose and Linux/Unix administration tools — not a Docker management engine, wrapper platform, daemon, framework or speculative library. Python is acceptable where genuinely justified, especially the deferred upgrade wizard.

For this initial task, do **Milestone 0 only**: inspect the starter repository, retrieve and inspect my existing installer gist (https://gist.github.com/bobapplemac/ed4ec692bb8363fc32f658f181eeebac), record its exact revision and reconcile its behavior against the host standard. Preserve the original script as a reference if useful, with attribution. Identify concrete implementation risks, relevant current Docker/Debian behavior and any decisions that materially affect milestone 1. Verify documentation claims against upstream sources where appropriate. Prepare a small milestone 1 implementation/test plan with clear acceptance criteria. Keep documentation and proposed defaults distinct from verified behavior. Do not implement the whole roadmap, add placeholders, create a shared library, touch live hosts, or run destructive installation commands. Do not invent license terms. If the gist cannot be accessed, report that and proceed with the available spec.

Report findings, changes, tests or checks actually performed, blockers, and recommended next steps. Stop after milestone 0. I will explicitly authorize milestone 1 separately.
