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

Set the provider in `.env`:

```bash
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://llm.example.com/v1
LLM_MODEL=Qwen/Qwen2.5-32B-Instruct
LLM_API_KEY=replace-with-your-provider-key

LLM_REQUEST_TIMEOUT_S=120
LLM_CONNECT_TIMEOUT_S=10
LLM_MAX_RETRIES=2
LLM_RETRY_BACKOFF_S=0.5
LLM_MAX_OUTPUT_TOKENS=4096
LLM_TEMPERATURE=0.1
LLM_VERIFY_TLS=true
```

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

`.env` is gitignored and is acceptable for a local deployment. For production,
mount the key as a Docker/Kubernetes secret and configure its path:

```bash
LLM_API_KEY=
LLM_API_KEY_FILE=/run/secrets/sreagent_llm_api_key
```

Set only one key source. SREAgent reads the file at startup, strips its final
newline, and never returns any part of the credential from health or status
endpoints. Do not use the provider API key as `COPILOT_ADMIN_TOKEN`; they have
different purposes.

For Docker Compose, mount that path with an override kept outside the
repository:

```yaml
services:
  copilot:
    secrets: [sreagent_llm_api_key]

secrets:
  sreagent_llm_api_key:
    file: /secure/path/sreagent-llm-api-key
```

Kubernetes should mount the equivalent `Secret` as a read-only file. Do not
commit the secret manifest with a plaintext value.

### Validate before an incident

Run the check from the same container and network path the copilot uses:

```bash
make llm-check
```

It verifies authentication with `GET /v1/models`, confirms whether
`LLM_MODEL` appears in the response, and prints only redacted configuration.
Exit code `2` means the provider is reachable but the selected model was not
listed.

The runtime endpoints are:

```text
GET  /healthz          process health
GET  /readyz           configuration readiness, with a redacted model summary
GET  /v1/llm/status    redacted provider configuration for the admin console
POST /v1/llm/test      live provider check; requires COPILOT_ADMIN_TOKEN
```

The live test accepts no URL or API key in its body, which prevents it from
becoming an SSRF proxy. Use a separate administration token:

```bash
curl -fsS -X POST \
  -H "Authorization: Bearer $COPILOT_ADMIN_TOKEN" \
  http://127.0.0.1:8081/v1/llm/test
```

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

Then in `.env`:

```bash
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://vllm:8000/v1
LLM_MODEL=Qwen/Qwen2.5-32B-Instruct
LLM_API_KEY=not-needed-for-this-local-server
```

Anything speaking the OpenAI chat-completions shape works with no code change:
vLLM, SGLang, TGI, llama.cpp, Ollama, LM Studio, NVIDIA NIM, OpenRouter.
Anthropic has a separate adapter in `services/copilot/app/llm.py`; adding
another provider is one class and one registry entry.

For an internal endpoint using a private CA, mount the CA bundle and use the
standard `SSL_CERT_FILE` environment variable. Keep `LLM_VERIFY_TLS=true`.
Disabling certificate verification is intended only for isolated development.

## Why local is the default

Incident telemetry is the most sensitive data most companies have that isn't
customer PII: internal hostnames, dependency topology, exact failure modes,
and — despite everyone's best efforts — credentials in log lines. The default
posture is that none of it crosses your network boundary. Point `LLM_BASE_URL`
at a hosted API if that's your call, but it should be a decision, not the
path of least resistance.

`COPILOT_REDACT_PII=true` runs a scrubber over tool results before they reach
the model regardless of where it runs. It catches emails, card-shaped numbers,
bearer tokens and AWS keys. It is a safety net, not a control.

## Cost control

- `COPILOT_MAX_ROWS_PER_TOOL` (default 200) caps every tool result. A model
  cannot pull a log stream into context, no matter how it phrases the call.
- `LLM_MAX_TOOL_STEPS` (default 12) bounds any single investigation.
- `COPILOT_DAILY_TOKEN_BUDGET` is enforced per-org; exceeded, the copilot
  disables itself and the console says so plainly.
- Every run is recorded in `copilot_runs` with tokens and latency. Cost per
  investigation is a query, not a surprise on a bill.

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
