# pi-od-llm-agent

A fully local LLM agent running on a Raspberry Pi 5 (8 GB). No cloud, no
API keys, no framework — a few hundred lines of dependency-free Python, a
4B chat model for tool dispatch, and a Tev1 decision model for fast
probabilistic triage, all served by Ollama on the same board.

It runs small home-server tasks (diagnostics, DNS-filter status, log and
alert triage), remembers durable facts in plain files, and escalates to a
human or a larger external agent when a task is outside its allowlist.

## Why

- **Local-first**: home-network data (logs, DNS, hostnames) never leaves
  the board. Inference, memory, and tools are all on-device.
- **Right-sized models**: conversation is the expensive way to answer
  "is this an alert?" A decision model returns a calibrated probability
  in ~1 s; the chat model is reserved for planning and tool use.
- **Boring state**: memory is Markdown files you can read, edit, and
  back up with `cp`. Skills are folders you drop in.

## How it works

```mermaid
flowchart TD
    T[task] --> G["agent.py gateway<br/>127.0.0.1:8765 · async 202"]
    G --> P["prompt = rules + skill catalog<br/>+ core memory + topic index"]
    P --> L{agent loop<br/>max 8 iters}
    L -->|TOOL: json| TOOLS[core + skill tools]
    TOOLS -->|TOOL RESULT| L
    L -->|FINAL: answer| OUT[pushed to operator]
    L -.-> O[Ollama]
    O --- C["chat 4B<br/>keep_alive 30m"]
    O --- F["Tev1 0.8B<br/>resident · ~1s triage"]
    O --- D["Tev1 4B<br/>manual swap only"]
```

Full design rationale — components, the Tev1 decision model, the
model-residency/eviction policy for 8 GB of RAM, safety decisions, and
what was deliberately not built — is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Models

| Model | Job | Residency |
|---|---|---|
| `qwen3.5:4b` (pinned in `model.txt`) | chat / tool dispatch | `keep_alive 30m` |
| `tev1:0.8b` | fast yes/no triage, ~1 s | `keep_alive 60m`, co-resident |
| `tev1:4b-q4_K_M` | accurate classification | manual swap, never co-resident with chat |

**Hard rule:** the two 4B models (~3.9 GB + ~4.5 GB) must never be in RAM
together on an 8 GB board. The `decide` tool unloads the chat model
before loading Tev1 4B and unloads Tev1 before returning. See
ARCHITECTURE.md for the full eviction policy.

## Layout

- `agent.py` — gateway, agent loop, core tools (allowlisted shell,
  file read, DNS-filter stats, escalation)
- `skills/memory/` — `recall` / `remember` over Markdown topic files
- `skills/triage/` — `decide`: typed questions to Tev1, choice or yes/no,
  with probabilities
- `pi-agent.service` — systemd unit with sandboxing
- `ab_test.py` — model A/B harness (tool-pick, verbatim-report, generation)
- `decide_demo.py` — Tev1 decision-model demo

The agent's memory files are operator data and are not in this repo;
create `~/pi-agent/memory/MEMORY.md` and `INDEX.md` locally.

## Run it

```bash
# prerequisites: Raspberry Pi 5 (8 GB), Ollama with the models above
mkdir -p ~/pi-agent/{skills,memory}
cp -r agent.py skills ~/pi-agent/
echo qwen3.5:4b > ~/pi-agent/model.txt

python3 ~/pi-agent/agent.py --task "check disk space and uptime"
python3 ~/pi-agent/agent.py --serve        # HTTP on 127.0.0.1:8765
curl -s localhost:8765/health
curl -s -X POST localhost:8765/task -d '{"task":"is the DNS filter up?"}'
```

Or install `pi-agent.service` (adjust user/paths) and let systemd run it.

## Safety

Localhost-only HTTP, allowlisted shell commands with metacharacters
rejected, credential paths denylisted, bounded loop/tokens/timeouts, and
escalation instead of improvisation for anything off-allowlist. Details
in ARCHITECTURE.md.
