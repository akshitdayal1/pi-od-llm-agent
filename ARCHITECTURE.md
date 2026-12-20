# Architecture and design decisions

A small, fully local LLM agent for a Raspberry Pi 5 (8 GB). No cloud calls:
inference runs in Ollama on the same board, state is plain files, and the
whole agent is a few hundred lines of dependency-free Python.

## Components

```mermaid
flowchart TD
    subgraph GW["agent.py gateway · HTTP 127.0.0.1:8765"]
        P["system prompt<br/>rules + skill catalog + core memory + topic index"]
        L{loop · max 8 iters}
        P --> L
        L -->|TOOL: json| TR[run tool]
        TR -->|TOOL RESULT| L
        L -->|FINAL: answer| PUSH[push result out-of-band]
    end
    TASK[task · async 202] --> GW
    L -.-> OLL[Ollama 127.0.0.1:11434]
    OLL --- CHAT["chat model 4B · ~3.9 GB<br/>keep_alive 30m"]
    OLL --- FAST["Tev1 0.8B · ~1 GB<br/>keep_alive 60m · co-resident"]
    OLL --- DEC["Tev1 4B · ~4.5 GB<br/>never co-resident with chat"]
    TR --> SK["skills/&lt;name&gt;/ SKILL.md + tools.py"]
    SK --> MEM[memory: recall / remember]
    SK --> TRI[triage: decide via Tev1]
    TRI -.->|unload chat, load, unload| DEC
```

- **Gateway (`agent.py`)** — ThreadingHTTPServer bound to localhost only.
  `POST /task` returns `202` immediately and runs the task on a thread;
  the result is pushed back out-of-band. `GET /health` reports model,
  skills, and tools. A `--task` CLI mode runs one task synchronously.
- **Brain** — a 4B-class chat model in Ollama (name pinned in
  `~/pi-agent/model.txt`, default `qwen3.5:4b`), temperature 0.2,
  thinking off, 8K context, 600-token cap per reply. Small, cold, and
  deterministic beats big and creative for tool dispatch.
- **Skills** — folders under `skills/`, each with `SKILL.md` (first line
  becomes the catalog summary injected into the prompt) and `tools.py`
  exposing `register() -> {name: (description, fn)}`. Skills cannot shadow
  core tools. Adding a capability = dropping in a folder, no gateway edit.
- **Memory** — files, not a database. `memory/MEMORY.md` (core facts,
  capped at 2.5 KB) and `memory/INDEX.md` (topic list) are injected into
  every task; topic files are pulled on demand with the `recall` tool and
  written with `remember`. Memory files are operator data and are **not**
  part of this repo.
- **Core tools** — `shell_exec` (allowlisted command prefixes only, no
  pipes/chaining/redirects), `read_file` (absolute paths, denylist for
  credential files), `pihole_stats`, and `message_muse` (escalation to a
  larger external agent / the operator when stuck or needing approval).

## The Tev1 decision model

Tev1 is a *decision* model, not a chat model. Instead of generating text,
it answers a fixed question about a short input and returns calibrated
probabilities, via Ollama's `/v1/systemone` endpoint. Two question types:

- **choice** — pick one of N criteria; returns the choice, a confidence,
  and the full probability distribution.
- **noul** — yes/no; returns P(yes) as a float.

Why a separate decision model at all? Most agent-adjacent work on a home
server is not conversation, it's triage: *is this log line an alert? is
this DNS name tunneling-shaped? which bucket does this domain belong in?*
A chat model answers those slowly, verbosely, and with uncalibrated
confidence. Tev1 answers in about a second with a number you can
threshold, log, and alert on. The `decide` tool wraps it so the chat
model can also delegate classification instead of guessing.

Two sizes, two jobs:

| Model | Resident size | Role | Latency |
|---|---|---|---|
| `tev1:0.8b` | ~1 GB | fast path: log/alert yes-no triage | ~1 s |
| `tev1:4b-q4_K_M` | ~4.5 GB | accurate path: open classification | ~1–2 min incl. swap |

In local testing the 0.8B matched the 4B on alert-style triage
(5/6 vs 6/6) but was weaker on open classification, so `fast=true` is
restricted to yes/no triage and the 4B handles choice questions.

## Model residency and eviction policy

The binding constraint is 8 GB of RAM shared with everything else on the
board (DNS filter, OS, page cache). Resident footprints:

- chat model 4B: ~3.9 GB
- Tev1 4B: ~4.5 GB
- Tev1 0.8B: ~1 GB

**Hard rule: the two 4B models must never be resident at the same time.**
3.9 + 4.5 GB plus KV cache and OS overhead exceeds RAM; early experiments
with co-residency wedged the board hard enough to need watchdog resets.
This is enforced explicitly, not left to Ollama's own eviction:

1. **Chat model** is loaded with `keep_alive: 30m` — it stays warm across
   a burst of tasks, then Ollama evicts it after 30 idle minutes.
2. **Tev1 0.8B** is loaded with `keep_alive: 60m`. At ~1 GB it can live
   alongside the chat model permanently, which is what makes the fast
   triage path ~1 s instead of a model swap.
3. **Tev1 4B is never kept alive.** The `decide` tool performs a manual
   swap: unload the chat model (`keep_alive: 0` via `/api/generate`)
   *before* the decision call, run the call, then unload Tev1 4B
   *before returning* — including on the error path. The next chat task
   pays a cold reload; that latency is the accepted price of the
   accurate path, and it is why the fast path exists.

So eviction is: TTL-based for the two models that fit together,
explicit unload-before-load for the one that doesn't. No LRU guessing,
no reliance on the runtime to make room under pressure — by the time
the kernel is reclaiming, a Pi is already swapping or wedged.

## Safety decisions

- **Localhost-only HTTP.** The gateway binds `127.0.0.1`; remote access
  goes through whatever tunnel/agent link the operator already trusts.
  There is no auth layer because there is no network exposure.
- **Allowlist, not blocklist, for shell.** One simple command per call,
  prefix-matched against read-only diagnostics plus two specific service
  restarts. Shell metacharacters (`; | & $ \` > <`) are rejected outright.
- **Escalation over improvisation.** Anything off-allowlist routes to
  `message_muse` for approval instead of the model finding a workaround.
- **Verbatim reporting.** The prompt requires tool numbers to be copied
  exactly into the final answer — small models paraphrase figures into
  wrong figures, so the rule is mechanical, not stylistic.
- **systemd sandboxing** (`pi-agent.service`): `ProtectSystem=strict`,
  `ProtectHome=read-only` with a single `ReadWritePaths` for the agent
  directory, `PrivateTmp`. `NoNewPrivileges` is deliberately omitted
  because the DNS-filter tools need `sudo -n` for status/restart.
- **Bounded everything**: 8 loop iterations, 600 output tokens, 3 KB
  tool results, 4 KB file reads, timeouts on every subprocess and HTTP
  call. A wedged model or command degrades to an error message, not a
  hung service.

## What was deliberately not built

- **No vector store / embeddings.** Core memory + an index + on-demand
  topic recall fits in an 8K context and is debuggable with `cat`.
- **No streaming.** Tasks are async with a pushed result; nobody watches
  tokens arrive from a headless board.
- **No framework.** The tool protocol is two regexes (`TOOL:` / `FINAL:`)
  because 4B models follow a rigid text format more reliably than
  structured function-calling schemas, and failures are visible in logs.
- **No cloud fallback.** If the local model can't do it, the agent
  escalates to a human/external agent rather than silently spending
  API calls or leaking home-network data.
