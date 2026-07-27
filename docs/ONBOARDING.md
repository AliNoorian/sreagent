# Zero to productive in 30 days

Written for the engineer, not the manager. Each step ends with something you
can show someone.

## Hour 1 — cause the graphs

```bash
make demo
```

Open `http://localhost:3000`. One service, `checkout`, healthy, 24h of history.

Now break it four times and watch how each failure looks *different*:

```bash
make chaos KIND=latency      # p99 climbs, error rate flat, budget burns slowly
make chaos KIND=errors       # 5xx spike, budget burns 40x, pages in ~4 minutes
make chaos KIND=leak         # memory climbs for 20 min, then errors — the slow one
make chaos KIND=dependency   # checkout looks broken, fraud-scoring is the cause
```

The fourth is the one worth sitting with. The symptom and the cause are in
different services, which is what almost every real incident looks like and
almost no tutorial covers.

**Done when:** you can tell those four apart from the dashboard alone, before
reading the alert text.

## Day 1 — register a real service

Copy `catalog/services/checkout.yaml`, point it at something you own, run
`make apply`. You get dashboards, SLOs, alert routing and a runbook stub.

Then have the argument: **what should the objective be?** Not 99.99 because it
sounds good. Look at the last 30 days of actual availability, ask what users
notice, and pick a number you'd defend in a review when it's breached. Write
the reasoning into the catalog file. Future-you will want it.

**Done when:** your service is in the catalog with an objective you can justify
in two sentences, and the burn ladder is green.

## Week 1 — shadow, and rate

Sit second-chair on a rotation. Every time something fires, ask the copilot
before you dig in yourself, then rate the answer: **helpful / partial / wrong**.

Rating is not a satisfaction survey. Every `wrong` becomes a candidate eval
case, which is how the copilot stops being wrong that way for everyone. This
is the highest-leverage 30 seconds in your first week.

**Done when:** you've rated 10 investigations and filed one as an eval case.

## Week 2 — take a page with a buddy

You drive, they watch. Use the incident view: declare, set severity, and let
the timeline capture what you do. Every copilot finding lands there with its
query attached.

At the end, hit **Draft postmortem**. You'll get impact, timeline, contributing
factors and detection gaps assembled from what actually happened. It will be
80% right and the missing 20% is the part only you know — which is exactly the
part worth your time writing.

**Done when:** you've published a postmortem with at least one action item that
changed a runbook or an SLO.

## Weeks 3–4 — own something

Pick one:

- **An SLO.** You're accountable for the objective and the budget policy: what
  happens when it's exhausted. Write that policy down. "Feature freeze until
  the budget recovers" is only real if it's agreed before you need it.
- **A runbook.** Take the worst one you found while shadowing and rewrite it
  around the failure mode instead of the tool. Runbooks get embedded, so a bad
  one actively degrades the copilot.
- **An eval case.** Turn a real incident into a scored fixture with planted red
  herrings. Hardest option, best for understanding where the copilot's
  reasoning breaks.

**Done at day 30 when:** you're on the primary rotation, you own an SLO, and
something you wrote is making the next person's first month shorter.

## What we don't ask you to do in month one

Carry primary alone. Approve a copilot remediation without a second pair of
eyes. Change alert thresholds because a page annoyed you at 4am — write it in
the postmortem instead and change it in daylight.
