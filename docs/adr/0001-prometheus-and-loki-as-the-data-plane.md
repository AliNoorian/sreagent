# ADR 0001 — Prometheus and Loki are the data plane, not something we replace

**Status:** accepted · **Date:** 2026-07 · **Supersedes:** an earlier draft that made ClickHouse the primary store

## Context

The first design put every signal in one ClickHouse database so that
correlating traces, logs and deploys would be a JOIN rather than a
cross-vendor integration. Technically that argument still holds.

It is the wrong first move anyway. Every team this is built for already runs
Prometheus, and most run Loki. Asking them to migrate their telemetry before
they get any value means they never get any value. A reliability tool whose
adoption path starts with "first, replatform your observability stack" is a
tool nobody adopts.

There is also a harder constraint. Rules that live in SREAgent stop evaluating
when SREAgent restarts. Rules that live in Prometheus do not. For the alerting
path specifically, being a layer on top of a system that is already
battle-tested at 3am beats owning it.

## Decision

Prometheus, Loki, Tempo and Alertmanager are first-class datasources read
through a common interface. SREAgent owns the *definitions* — the service
catalog, SLOs, dashboards, permissions — and compiles them down into
Prometheus recording and alerting rules plus an Alertmanager route tree.
ClickHouse stays available behind an optional profile for the high-cardinality
analytics Prometheus genuinely cannot hold.

## Consequences

**Good.** Day-one adoption: point at an existing stack and the three
dashboards work. Alerting survives SREAgent being down. Alertmanager's
grouping, inhibition and silencing come for free and are better than what we
would have written. PromQL and LogQL are skills teams already have.

**Bad.** Correlation across signals is no longer a JOIN — it is a trace_id
carried through derived fields, and it only works where instrumentation
carries it. High-cardinality breakdowns ("error rate by customer") need the
ClickHouse profile or they need to not be asked. Four datasources means four
failure modes, four sets of query semantics, and a query gateway that has to
enforce tenancy correctly in two different languages.

**The cost we most feel.** Tenancy enforcement is now a per-language problem:
PromQL needs AST rewriting, LogQL needs structural selector rewriting, and
getting either subtly wrong is a cross-tenant data leak. That is why the
Prometheus adapter refuses to run at all if its parser is missing.
