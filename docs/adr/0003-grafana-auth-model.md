# ADR 0003 — Adopt Grafana's org/team/folder model instead of inventing one

**Status:** accepted · **Date:** 2026-07

## Context

SREAgent needs multi-tenant access control. The obvious alternatives were a
flat role enum, full ABAC with a policy engine, or copying a model SREs already
have in their heads.

## Decision

Orgs as hard tenancy boundaries, teams as the unit of granting, folders as the
unit of dashboard grouping, and permissions attached to folders rather than
individual dashboards. Roles are named bundles of `(scope, action)` grants,
expanded at grant time.

## Consequences

**Good.** Zero training cost — anyone who has administered Grafana can
administer SREAgent on day one. Migration from Grafana is close to mechanical.
Permission resolution is one indexed query, which matters because it runs on
every request. Explicit grant rows mean a denial can name exactly what was
missing instead of saying "forbidden".

**Bad.** No attribute-based rules, so "engineers may silence alerts for
services their team owns, during business hours" is not expressible; you model
it as a team grant and accept the coarseness. Folder-level permissions mean a
dashboard with a sensitive panel has to move folders rather than get its own
ACL. We consider that a feature — see below.

## Explicitly rejected: per-panel permissions

They sound useful. In practice they produce an ACL count nobody can audit, and
every deployment that has them converges on one folder per person. If a panel
is too sensitive for its folder's audience, it belongs in another folder.

## Also rejected: an external policy engine

OPA or Cedar would give real ABAC. It would also add a service that has to be
up for anyone to load a dashboard, and a second place where access rules live.
For a system whose entire job is being available when other things are not,
that trade is wrong.
