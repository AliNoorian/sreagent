# Runbook · checkout

Generated stub. Written sections get embedded into the copilot's corpus, so a
vague runbook actively makes investigations worse. Delete a section rather
than leaving it aspirational.

## What this service does
Takes a cart, authorises payment via Stripe, writes an order to
postgres-orders, emits `order.created`. Synchronous end to end; there is no
queue to hide behind.

## How you know it's broken
Availability SLO burns above 6x, or POST /checkout p99 exceeds 800ms for 5
minutes. Customers see a spinner then a generic failure page; they usually
retry, which makes throughput look healthy while conversion falls.

## Failure modes seen in production

### Connection pool exhaustion
Symptom: p99 climbs to the 3s gateway timeout, error rate follows 60–90s
later, postgres-orders itself looks fine.
Confirm: spans show time in `pool.acquire` before any query starts.
Fix: roll back the deploy that changed pool config. See INC-2025-0311.

### Fraud-scoring timeout
Symptom: latency rises ~300ms, error rate flat, `failed open` warnings.
This is degraded, not down — orders are flagged for review, not rejected.
Do not roll back checkout for this; escalate to the fraud team.

### Stripe rate limiting
Symptom: 502s from checkout, not 429s — the limit is enforced upstream of us.
Confirm: Stripe dashboard, per-account rps against the 100 rps ceiling.

## What not to do
Do not restart pods to "clear" a latency problem. It resets the evidence,
mitigates for about four minutes, and the next responder starts from zero.
