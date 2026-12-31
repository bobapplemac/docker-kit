# The Docker Kit Manifesto

*Opinionated infrastructure. Native Docker. Less mental overhead.*

Docker makes it easy to run an application. Docker Compose makes it easy to describe one. Neither tells us how to consistently operate dozens of applications across a fleet of servers for years.

Docker Kit exists because we got tired of making the same infrastructure decisions over and over again.

We believe that the freedom to choose how things are done is valuable. The obligation to make the same choice every time is not.

## Our principles

### 1. Make the decision once

When a recurring question has a satisfactory answer, document it, standardize it and automate it. Revisit the decision when the evidence changes, not every time a new application is deployed.

### 2. Be opinionated, not dogmatic

Good defaults are the product of experience. A useful standard makes deliberate choices instead of pretending every possible approach is equally suitable. Legitimate exceptions deserve an escape hatch, not a fight with the tooling. An exception should be expressible, visible and understandable.

### 3. Think beyond the first successful deployment

Getting a container running is only the beginning. A deployment should be understandable, maintainable, monitorable, upgradable, recoverable and portable. The true test of a deployment is whether someone can restore and operate it years later.

### 4. Keep Docker native

Docker already does a great job of running containers. Let it. Docker Compose remains the authoritative deployment definition. Docker Kit enhances the experience without becoming an obligatory wrapper, another orchestrator or a permanent dependency of running applications.

If you ask the Engine to enforce a host policy, that policy stays with the Engine. Uninstalling a convenience should never undo a safeguard.

If Docker Kit disappears tomorrow, your applications should still work.

### 5. Prefer conventions over complexity

A consistent directory layout, predictable networking and discoverable persistent state can eliminate entire classes of problems. Prefer straightforward conventions and ordinary files to bespoke integration layers, hidden state and unnecessary infrastructure.

### 6. Keep intent in code and data discoverable

Deployment definitions belong in version control. Installation-specific values, secrets and persistent state belong in appropriate local storage and backups. Keep the recipe portable and the installation recoverable. Make it clear what must be preserved, where it lives and how it can be restored.

### 7. Specify the result, not every path to it

Define what a correct deployment looks like. Let humans and AI agents interpret upstream documentation, understand application intent and author compliant stacks. Verify the result with deterministic checks rather than building a universal conversion engine.

The specification is independent of any particular model, provider or authoring tool. AI is a useful author, not a trusted source of conformance or a required runtime dependency.

### 8. Automate the mechanical; leave judgment to humans

Validation and routine initialization should be deterministic and repeatable. A formatter or safe mechanical corrections may be useful conveniences, but they are not prerequisites for compliant authoring. Uncertain or behavior-changing decisions should be made explicitly. Monitoring should inform the operator; upgrades should remain under the operator's control by default.

### 9. Craftsmanship is welcome when its cost approaches zero

Readability, consistency and attention to detail are worthwhile, even when they are partly matters of taste. No one should have to spend fifteen minutes rearranging YAML fields or rediscovering their favorite placement of blank lines. Codify the preference, let the author apply it, and let the linter verify it.

Artisanal craftsmanship at industrial scale.

### 10. Standards should reduce friction, not create bureaucracy

Conformance should make the easy path the good path. Rules should have understandable reasons, remediation should be practical, and exceptions should be inexpensive to express. The standard serves the operator, not the other way around.

### 11. Simplicity is measured across the whole system

A tool earns its complexity only by removing greater complexity elsewhere. Prefer small, independently useful utilities, native commands and transparent behavior. Do not build a management platform where a convention and a script will suffice.

### 12. Optimize for the human operator first

Discover what can be discovered. Infer what can be inferred safely. Ask when a meaningful decision is required. Provide explicit arguments for automation without making those arguments a prerequisite for ordinary use.

## The promise

Docker Kit is not a new way to run Docker. It is a consistent way to use Docker well.

Take an upstream deployment or application reference, preserve its intent, author a stack against the standard, verify it, resolve genuine exceptions and run it with ordinary Docker Compose.

Make the decision once. Codify it. Automate it. Move on.

The specification defines it. You or your agent author it. The linter verifies it. Docker runs it.

Andrew can finally stop rearranging YAML.

**Made with care. Deployed by machines.**
