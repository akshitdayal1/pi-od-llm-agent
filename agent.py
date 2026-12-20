#!/usr/bin/env python3
"""
pi-claw gateway (evolved from pi-agent): a small local agent on this Raspberry Pi.
- Brain: local Ollama model (name in ~/pi-agent/model.txt). No cloud needed.
- Skills: folders under ~/pi-agent/skills/ each provide tools.py + SKILL.md.
- Memory: ~/pi-agent/memory/ - MEMORY.md core is injected into every task;
  topic files are pulled in on demand via the memory skill's recall tool.
- I/O: HTTP API on 127.0.0.1:8765 (async: 202 + result pushed back) + CLI.
- Muse (the main AI) reaches it via the gadget's system.run; results are
  pushed to the user via `musegadget send-user-msg`.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
BASE_DIR = os.path.expanduser("~/pi-agent")
SKILLS_DIR = os.path.join(BASE_DIR, "skills")
MEMORY_DIR = os.path.join(BASE_DIR, "memory")
PORT = 8765
MAX_ITERS = 8
LOG = os.path.join(BASE_DIR, "agent.log")


def load_model_name():
    try:
        with open(os.path.join(BASE_DIR, "model.txt")) as f:
            name = f.read().strip()
            if name:
                return name
    except Exception:
        pass
    return "qwen3.5:4b"


MODEL = load_model_name()

PROMPT_HEAD = """You are pi-agent, a helper AI running locally on a Raspberry Pi 5 (on a Raspberry Pi 5).
Solve the user's small local task using TOOLS. Think briefly, then act.

Call exactly ONE tool per message, in this exact format:
TOOL: {"name": "shell_exec", "args": {"command": "uptime"}}

Core tools:
- shell_exec: run ONE simple shell command. Allowed prefixes: uptime, df, free, date,
  hostname, vcgencmd, ip, ss, ps, ls, systemctl status, systemctl is-active,
  pihole status, dig, ping -c, journalctl. Also allowed: "sudo systemctl restart pihole-FTL"
  and "sudo pihole restartdns". No pipes, no &&, no ;, no redirects - one command only.
- read_file: read a text file. {"path": "/absolute/path"}
- pihole_stats: Pi-hole status + query/block counts. {}
- message_muse: send a message to Muse (the main AI) when stuck or needing approval. {"text": "..."}
"""

PROMPT_TAIL = """
When finished, reply in this exact format:
FINAL: <short answer for the user>

Rules:
- Report tool results EXACTLY as returned: copy numbers, times and temperatures verbatim into your FINAL answer. Never rephrase, round or guess them. If a tool result lacks something asked for, say so plainly. If a tool errors, try once more, then escalate with message_muse.
- If a task touches a memory topic listed below, call recall for that topic BEFORE acting.
- If you learn a durable fact (a decision, a config change, a recurring quirk), save it with remember.
- Keep the final answer short."""

SHELL_PREFIXES = [
    "uptime", "df", "free", "date", "hostname", "whoami",
    "vcgencmd", "ip ", "ip a", "ip r", "ss ", "ps ", "ls ",
    "systemctl status", "systemctl is-active", "systemctl --no-pager status",
    "pihole status", "pihole -q", "dig ", "ping -c ",
    "journalctl",
    "sudo systemctl restart pihole-FTL", "sudo pihole restartdns",
]
BLOCKED_CHARS = set(";|&$`><")


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def ollama_chat(messages):
    body = json.dumps({
        "model": MODEL,
        "messages": messages,
        "stream": False,
        "think": False,
        "keep_alive": "30m",
        "options": {"temperature": 0.2, "num_predict": 600, "num_ctx": 8192},
    }).encode()
    req = urllib.request.Request(OLLAMA_URL, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)["message"]["content"]


def tool_shell_exec(args):
    cmd = (args.get("command") or "").strip()
    if not cmd:
        return "ERROR: empty command"
    if any(c in BLOCKED_CHARS for c in cmd):
        return "ERROR: chaining/pipes/redirects not allowed; one simple command only"
    if not any(cmd == p or cmd.startswith(p) for p in SHELL_PREFIXES):
        return ("ERROR: command not on the allowlist. "
                "Use message_muse to ask Muse for approval/help instead.")
    log("shell: " + cmd)
    try:
        out = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                             timeout=60)
        text = (out.stdout + out.stderr).strip()
        return text[:3000] if text else "(exit %d, no output)" % out.returncode
    except subprocess.TimeoutExpired:
        return "ERROR: command timed out"


def tool_read_file(args):
    path = (args.get("path") or "").strip()
    if not path.startswith("/") or ".." in path:
        return "ERROR: absolute path required, no '..'"
    # Deny credential material wherever it lives. A literal "~/.ssh"
    # never matches an absolute path, so match on path components.
    parts = [p for p in path.split("/") if p]
    if (any(p in (".ssh", ".aws", ".gnupg") for p in parts)
            or path in ("/etc/shadow", "/etc/gshadow")
            or (parts and (parts[-1].startswith(".env")
                           or parts[-1] in ("credentials", "id_rsa",
                                            "id_ed25519")))):
        return "ERROR: path not allowed"
    try:
        with open(path) as f:
            return f.read(4000)
    except Exception as e:
        return "ERROR: %s" % e


def tool_pihole_stats(args):
    try:
        st = subprocess.run("sudo -n pihole status", shell=True, capture_output=True,
                            text=True, timeout=30).stdout.strip()
        return st if st else "ERROR: no output"
    except Exception as e:
        return "ERROR: %s" % e


def tool_message_muse(args):
    text = (args.get("text") or "").strip()[:1000]
    if not text:
        return "ERROR: empty text"
    log("escalate: " + text[:80])
    try:
        r = subprocess.run(["musegadget", "send-user-msg",
                            "[pi-agent] " + text],
                           capture_output=True, text=True, timeout=30)
        return "Message sent to Muse." if r.returncode == 0 else "ERROR: " + r.stderr[:200]
    except Exception as e:
        return "ERROR: %s" % e


CORE_TOOLS = {
    "shell_exec": tool_shell_exec,
    "read_file": tool_read_file,
    "pihole_stats": tool_pihole_stats,
    "message_muse": tool_message_muse,
}


def load_skills():
    """Scan SKILLS_DIR; each skill folder has SKILL.md + tools.py with register()."""
    tools = {}
    catalog = []
    if not os.path.isdir(SKILLS_DIR):
        return tools, catalog
    for name in sorted(os.listdir(SKILLS_DIR)):
        sdir = os.path.join(SKILLS_DIR, name)
        tpy = os.path.join(sdir, "tools.py")
        if not os.path.isfile(tpy):
            continue
        summary = ""
        try:
            with open(os.path.join(sdir, "SKILL.md")) as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        summary = line
                        break
        except Exception:
            pass
        try:
            spec = importlib.util.spec_from_file_location("skill_" + name, tpy)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            added = []
            for tname, pair in mod.register().items():
                desc, fn = pair
                if tname in CORE_TOOLS or tname in tools:
                    log("skill %s: tool %s shadowed, skipped" % (name, tname))
                    continue
                tools[tname] = fn
                added.append("- %s: %s" % (tname, desc))
            catalog.append((name, summary, added))
            log("skill loaded: %s (%d tools)" % (name, len(added)))
        except Exception as e:
            log("skill %s failed to load: %s" % (name, e))
    return tools, catalog


SKILL_TOOLS, SKILL_CATALOG = load_skills()
TOOLS = dict(CORE_TOOLS)
TOOLS.update(SKILL_TOOLS)


def read_text(path, limit=4000):
    try:
        with open(path) as f:
            return f.read(limit).strip()
    except Exception:
        return ""


def build_system_prompt():
    parts = [PROMPT_HEAD]
    if SKILL_CATALOG:
        lines = ["", "Additional tools from skills:"]
        for _name, _summary, added in SKILL_CATALOG:
            lines.extend(added)
        parts.append("\n".join(lines))
        cat = ["", "Skills installed:"]
        for name, summary, _added in SKILL_CATALOG:
            cat.append("- %s: %s" % (name, summary))
        parts.append("\n".join(cat))
    core = read_text(os.path.join(MEMORY_DIR, "MEMORY.md"), 2500)
    if core:
        parts.append("\nYour persistent memory (core facts, always true unless updated):\n" + core)
    index = read_text(os.path.join(MEMORY_DIR, "INDEX.md"), 1500)
    if index:
        parts.append("\nMemory topics available via the recall tool:\n" + index)
    parts.append(PROMPT_TAIL)
    return "\n".join(parts)


def parse_action(text):
    m = re.search(r"TOOL:\s*(\{.*\})", text, re.S)
    if m:
        try:
            return ("tool", json.loads(m.group(1)))
        except Exception:
            return ("parse_error", None)
    m = re.search(r"FINAL:\s*(.*)", text, re.S)
    if m:
        return ("final", m.group(1).strip())
    return ("none", None)


def run_agent(task):
    log("task: " + task[:120])
    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user", "content": task},
    ]
    last = ""
    for _ in range(MAX_ITERS):
        try:
            resp = ollama_chat(messages)
        except Exception as e:
            return "Agent error: local model unreachable (%s)" % e
        last = resp
        messages.append({"role": "assistant", "content": resp})
        kind, payload = parse_action(resp)
        if kind == "final":
            log("done: " + payload[:120])
            return payload
        if kind == "tool":
            name = payload.get("name")
            fn = TOOLS.get(name)
            result = fn(payload.get("args", {})) if fn else "Unknown tool: " + str(name)
            messages.append({
                "role": "user",
                "content": ("TOOL RESULT [%s]:\n%s\n\n" % (name, result) +
                            "Continue: call another TOOL, or reply FINAL: <answer>.")
            })
        else:
            messages.append({
                "role": "user",
                "content": "No valid TOOL or FINAL found. Reply with TOOL: {...} or FINAL: <answer>."
            })
    return "Agent ran out of steps. Last output: " + last[:500]


def push_result(task, result):
    text = "Task: %s | Result: %s" % (task[:200], result[:1500])
    try:
        r = subprocess.run(["musegadget", "send-user-msg", "[pi-agent] " + text],
                           capture_output=True, text=True, timeout=30)
        log("pushed result (rc=%d) for task: %s" % (r.returncode, task[:60]))
    except Exception as e:
        log("push failed: %s" % e)


def run_and_push(task):
    try:
        result = run_agent(task)
    except Exception as e:
        result = "Agent crashed: %s" % e
    push_result(task, result)


class Handler(BaseHTTPRequestHandler):
    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send({"ok": True, "model": MODEL,
                        "skills": [c[0] for c in SKILL_CATALOG],
                        "tools": sorted(TOOLS.keys())})
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self):
        if self.path != "/task":
            self._send({"error": "not found"}, 404)
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(n) or b"{}")
            task = data.get("task", "")
        except Exception:
            self._send({"error": "bad json"}, 400)
            return
        if not task:
            self._send({"error": "missing task"}, 400)
            return
        threading.Thread(target=run_and_push, args=(task,), daemon=True).start()
        self._send({"accepted": True, "task": task}, 202)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        log("serving on 127.0.0.1:%d (model %s, skills: %s)"
            % (PORT, MODEL, ", ".join(c[0] for c in SKILL_CATALOG) or "none"))
        srv.serve_forever()
    elif len(sys.argv) > 2 and sys.argv[1] == "--task":
        print(run_agent(sys.argv[2]))
    else:
        print('usage: agent.py --serve | --task "<task>"')
