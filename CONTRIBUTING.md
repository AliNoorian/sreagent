# Contributing

## The bar

A change is welcome if it makes an on-call engineer's 3am faster or more
certain. A change is not welcome if it adds a surface someone has to maintain
for a scenario nobody has hit.

## Before you open a PR

- `make evals` must not regress the mean by more than 5%. This applies to any
  change to prompts, tools or retrieval — including "obvious improvements".
- New tools need an eval case that fails without them.
- Schema changes need a forward migration in `deploy/` and a note in the ADR
  log if they change a design decision.

## The most useful contribution

An eval case from a real incident you handled: the fixture, the ground-truth
root cause, and at least one red herring that was genuinely misleading at the
time. Sanitise it, then open a PR against `services/copilot/evals/cases/`.
Those are worth more than features.
