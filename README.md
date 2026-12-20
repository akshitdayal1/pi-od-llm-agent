# pi-od-llm-agent

A local LLM agent running on a Raspberry Pi 5 (8GB), built around a small on-device model with skill-based tools for memory and triage.

- `agent.py` — main agent loop
- `skills/` — memory and triage skills (SKILL.md + tools.py)
- `pi-agent.service` — systemd unit
- `ab_test.py`, `decide_demo.py` — model A/B test and decision demo

Note: the agent memory files are not included in this repo.
