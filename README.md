# Docker Kit — specification starter

An opinionated collection of lightweight Docker installation and administration utilities for Debian and Debian-based hosts. Standardizes Compose deployments, supports regular and networkless Docker installations, and adds portable backups/restores, cleanup, health and image-update monitoring, and eventually an interactive upgrade wizard.

This is a **design starter**, not implemented software. Copy these files into a new `docker-kit` repository. Start Codex with `CODEX-START.md`. The normative deployment standard is `SPECIFICATION.md`; utility contracts are in `docs/`; implementation order and release gates are in `ROADMAP.md`. `AGENTS.md` governs agent work. Examples are illustrative, not production-ready deployments.

The core idea: GNU coreutils for an opinionated Docker environment, not Portainer. Native Docker and Compose remain sufficient to operate every stack.
