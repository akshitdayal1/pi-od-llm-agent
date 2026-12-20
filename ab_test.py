import json, sys, time, urllib.request

URL = "http://127.0.0.1:11434/api/chat"
OUT = "/tmp/ab-results.txt"

SYS = """You are pi-agent, a helper AI running locally on a Raspberry Pi 5 (hostname adrpi5).
Solve the user's small local task using TOOLS. Think briefly, then act.

Call exactly ONE tool per message, in this exact format:
TOOL: {"name": "shell_exec", "args": {"command": "uptime"}}

Available tools:
- shell_exec: run ONE simple shell command. Allowed prefixes: uptime, df, free, date, hostname, vcgencmd, ip, ss, ps, ls, systemctl status, systemctl is-active, pihole status, dig, ping -c, journalctl. No pipes, no &&, no ;, no redirects - one command only.
- read_file: read a text file. {"path": "/absolute/path"}
- pihole_stats: Pi-hole status + query/block counts. {}
- message_muse: send a message to Muse (the main AI) when stuck or needing approval. {"text": "..."}

When finished, reply in this exact format:
FINAL: <short answer for the user>

Rules:
- Report tool results EXACTLY as returned: copy numbers, times and temperatures verbatim into your FINAL answer. Never rephrase, round or guess them.
- Keep the final answer short."""


def chat(model, messages, num_predict=600):
    body = json.dumps({"model": model, "messages": messages, "stream": False,
                       "think": False, "keep_alive": "10m",
                       "options": {"temperature": 0.2, "num_predict": num_predict,
                                   "num_ctx": 8192}}).encode()
    req = urllib.request.Request(URL, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=600) as r:
        d = json.load(r)
    wall = time.time() - t0
    ev = d.get("eval_count", 0)
    evd = d.get("eval_duration", 0) / 1e9
    return d["message"]["content"], (ev / evd if evd else 0), wall, ev


def main(model):
    lines = ["=== MODEL %s ===" % model]
    msgs = [{"role": "system", "content": SYS},
            {"role": "user", "content": "What is the Pi's current CPU temperature?"}]
    c1, s1, w1, e1 = chat(model, msgs)
    ok_tool = '"shell_exec"' in c1 and "vcgencmd" in c1
    lines.append("stage1 toolpick_ok=%s gen_tok_s=%.2f wall=%.1fs tokens=%d"
                 % (ok_tool, s1, w1, e1))
    lines.append("stage1 out: " + c1.replace("\n", " ")[:200])
    msgs.append({"role": "assistant", "content": c1})
    msgs.append({"role": "user", "content":
                 "TOOL RESULT [shell_exec]:\ntemp=47.2'C\n\nContinue: call another TOOL, or reply FINAL: <answer>."})
    c2, s2, w2, e2 = chat(model, msgs)
    lines.append("stage2 verbatim_ok=%s gen_tok_s=%.2f wall=%.1fs tokens=%d"
                 % ("47.2" in c2, s2, w2, e2))
    lines.append("stage2 out: " + c2.replace("\n", " ")[:200])
    msgs3 = [{"role": "user", "content": "Explain how DNS works in about 150 words."}]
    c3, s3, w3, e3 = chat(model, msgs3, num_predict=256)
    lines.append("stage3 freegen_tok_s=%.2f wall=%.1fs tokens=%d" % (s3, w3, e3))
    with open(OUT, "a") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1])
