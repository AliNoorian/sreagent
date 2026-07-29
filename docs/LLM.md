# Running your own model

## Choosing one

Incident triage is a tool-calling and reading-comprehension task, not a
creative one. What matters, in order:

1. **Reliable tool calling.** A model that emits malformed arguments 5% of the
   time will burn your step budget on retries. Test this first.
2. **Long context that actually works.** You'll feed it 30–60k tokens of query
   results. Advertised context is not usable context — check retrieval at depth.
3. **Instruction adherence.** The output contract in the system prompt is the
   difference between an answer an SRE trusts and a wall of hedging.
4. **Latency.** Twelve steps at 8s each is 96 seconds. During a sev1 that's a
   long time to watch a spinner. Prefer a faster model over a smarter one and
   let the human close the gap.

Parameter count is roughly the least important variable. A well-prompted
30B-class instruct model with good tools consistently beats a frontier model
given raw SQL access, because tool design is doing most of the work.

## Connect an OpenAI-compatible provider

SREAgent accepts any provider that implements:

- `POST /v1/chat/completions`, including tool calls
- `GET /v1/models`, used by the connection check
- bearer authentication through `Authorization: Bearer <key>`

Sign in as an owner or administrator and open **Admin → LLM provider**. Enter:

| Field | Example |
|---|---|
| Provider | OpenAI-compatible |
| Base URL | `https://llm.example.com/v1` |
| Model | `Qwen/Qwen2.5-32B-Instruct` |
| API key | Provider credential |
| Request/connect timeout | `120` / `10` seconds |
| Retries/backoff | `2` / `0.5` seconds |
| Maximum output tokens | `4096` |
| Temperature | `0.1` |
| Verify TLS | Enabled |

Choose **Save**, then **Test connection**. Changes are loaded by the copilot
without a container restart. If the model server uses a private address, add
only its exact network (for example `10.1.16.12/32`) in **Allowed private
CIDRs**.

`LLM_BASE_URL` is always normalized to a `/v1` base. These all resolve to
`https://llm.example.com/v1`:

```text
https://llm.example.com
https://llm.example.com/v1/
https://llm.example.com/v1/chat/completions
```

Gateway prefixes are retained, so
`https://gateway.example.com/tenant-a/openai/v1` also works. URLs containing
embedded credentials, query strings, fragments, or a scheme other than HTTP(S)
are rejected. HTTP redirects are not followed; that avoids forwarding a bearer
key to an unexpected host.

The adapter retries connection failures, rate limits, and transient `5xx`
responses with bounded exponential backoff. It does not retry ordinary `4xx`
errors. Error messages are sanitized before they reach logs or the UI.

### Keep the key out of the repository

The dashboard sends the key only to the API over the authenticated admin
session. The API encrypts it before storing it in Postgres; the browser later
receives only `api_key_configured: true`, never the key or any prefix of it.
The copilot obtains the decrypted value through an internal token-protected
endpoint on the Compose network.

For production, provide the SREAgent encryption key from a secret manager
through `SREAGENT_SECRET_KEY_FILE`, terminate HTTPS before the web console, and
set `SREAGENT_COOKIE_SECURE=true`. Do not commit provider keys or encryption
keys.

Existing deployments may still import `LLM_*` environment variables once when
no dashboard-managed provider exists. That path is for migration and
automation; the dashboard is the normal configuration surface.

### Validate before an incident

Use **Test connection** in **Admin → LLM provider**. The API asks the copilot
to test the already-saved provider, so the browser cannot submit an arbitrary
URL or use the endpoint as an SSRF proxy. The check runs from the same
container and network path used during an investigation, verifies
authentication with `GET /v1/models`, and reports only redacted status.

The runtime endpoints are:

```text
GET  /healthz                    process health
GET  /readyz                     process readiness and redacted model state
GET  /v1/admin/llm               dashboard-managed provider status
PUT  /v1/admin/llm               save provider settings and encrypted key
POST /v1/admin/llm/test          test the saved provider
POST /v1/copilot/investigations/stream
                                  authenticated live investigation (SSE)
GET  /v1/copilot/investigations  tenant-scoped run history
```

The live test accepts no URL or API key in its body.

## Run a local provider

```yaml
# docker-compose.override.yml — 2x A10G / 1x A100 is plenty
services:
  vllm:
    image: vllm/vllm-openai:latest
    command: >
      --model Qwen/Qwen2.5-32B-Instruct
      --tensor-parallel-size 2
      --max-model-len 65536
      --enable-auto-tool-choice
      --tool-call-parser hermes
    deploy: {resources: {reservations: {devices: [{capabilities: [gpu]}]}}}

  vllm-embed:
    image: vllm/vllm-openai:latest
    command: --model BAAI/bge-large-en-v1.5 --port 8000
```

Then configure **Admin → LLM provider** with:

```text
Provider:              OpenAI-compatible
Base URL:              http://vllm:8000/v1
Model:                 Qwen/Qwen2.5-32B-Instruct
API key:               value expected by the local server
Allowed private CIDR:  the exact network used by the model container
```

Anything speaking the OpenAI chat-completions shape works with no code change:
vLLM, SGLang, TGI, llama.cpp, Ollama, LM Studio, NVIDIA NIM, OpenRouter.
Anthropic has a separate adapter in `services/copilot/app/llm.py`; adding
another provider is one class and one registry entry.

For an internal endpoint using a private CA, configure trust at the container
or ingress boundary and keep **Verify TLS** enabled. Disabling certificate
verification is intended only for isolated development.

## Why you may prefer a local model

Incident telemetry is the most sensitive data most companies have that isn't
customer PII: internal hostnames, dependency topology, exact failure modes,
and — despite everyone's best efforts — credentials in log lines. The default
posture should be to decide deliberately whether that evidence may cross your
network boundary. Point the dashboard at a hosted provider only after applying
your own log-scrubbing and data-governance policy. SREAgent does not currently
include a general-purpose PII scrubber.

## Current investigation limits

`COPILOT_MAX_ROWS_PER_TOOL` (default `200`) caps compatible offline/evaluation
tools; every live control-plane tool also applies a fixed result cap. A run has
code-level defaults of 12 model steps, 16 total tool calls, no more than four
concurrent calls per step, and a strict 180-second wall clock. The API
transport allows 210 seconds and caps the SSE response at 2 MiB. The copilot
admits two concurrent runs by default (`COPILOT_MAX_CONCURRENT_RUNS`) and
returns a clear capacity error instead of building an unbounded in-memory
queue.

The live path currently covers Fleet, managed connection health,
Alertmanager, Prometheus SLO/service/runtime signals, clustered Loki patterns,
and mounted Markdown runbooks. Tempo trace search, organisation-level token or
cost budgets, automatic incident-timeline attachment, and a general-purpose
PII scrubber remain future work. Tool actions are read-only proposals and are
never executed against production.

## Improving it

The prompt in `services/copilot/prompts/system.md` is yours to edit — it
encodes how *your* team investigates. Change it, then run `make evals`. If the
mean drops, revert. That loop is the entire method.

For a bigger jump, add tools rather than tuning the prompt. Most bad answers
trace back to a question the model couldn't ask, not to how you asked it to
behave. Look at the `never called X` notes in eval output; they usually mean
the tool is badly named or badly described, not that the model is stupid.

Fine-tuning is a distant last resort. Fix retrieval and tools first — the gap
between "good runbooks, well-chunked" and "a wiki dump" is larger than the gap
between model generations.
