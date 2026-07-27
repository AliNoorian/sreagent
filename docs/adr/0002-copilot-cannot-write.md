# ADR 0002 — The copilot has no write path to production

**Status:** accepted · **Date:** 2026-07

## Context

Auto-remediation demos well. The failure mode is specific and bad: a model
that is confidently wrong about a root cause, acting on it during an outage,
while the humans are busy looking somewhere else. The action taken is usually
plausible — restart the pod, scale the deployment, roll back — which is what
makes it dangerous. It looks like progress, and it destroys the evidence.

There is also an accountability problem. When an automated rollback makes an
incident worse, the postmortem has no honest answer for who decided.

## Decision

The copilot has read-only tools and one proposal tool. `propose_action`
records a remediation card with the command, rationale, blast radius and
verification step. A human clicks it. `COPILOT_READ_ONLY=false` exists for
lab environments and is not a supported production configuration.

## Consequences

**Good.** Every production change has a named human. The model's errors cost
attention, not availability. The proposal format forces the model to state
blast radius and verification, which improves the answers even when nobody
clicks. Adoption is far easier — no team lets an agent near prod on day one.

**Bad.** Slower mitigation for genuinely obvious cases, like a rollback five
minutes after a bad deploy where the evidence is unambiguous. We accept that
cost. If it becomes the dominant complaint, the right answer is a narrow,
audited auto-rollback bound to a specific deploy id within a specific window —
not general write access.

## Revisit when

Eval scores exceed 0.9 across 50+ cases *and* there is a per-action approval
policy engine with per-service opt-in. Not before.
