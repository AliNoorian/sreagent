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

## Serving it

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
```

Anything speaking the OpenAI chat-completions shape works with no code change:
vLLM, SGLang, TGI, llama.cpp, Ollama, LM Studio, NVIDIA NIM, OpenRouter.
Anthropic and Bedrock have thin adapters in `services/copilot/app/llm.py`;
adding another is one class and one registry entry.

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
