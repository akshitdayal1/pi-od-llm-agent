import json
import os
import urllib.request

SYSTEMONE_URL = "http://127.0.0.1:11434/v1/systemone"
GENERATE_URL = "http://127.0.0.1:11434/api/generate"
DECIDE_MODEL = "tev1:4b-q4_K_M"
FAST_MODEL = "tev1:0.8b"
BASE_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def _unload(model):
    try:
        body = json.dumps({"model": model, "keep_alive": 0}).encode()
        req = urllib.request.Request(GENERATE_URL, data=body,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()
    except Exception:
        pass


def _chat_model():
    try:
        with open(os.path.join(BASE_DIR, "model.txt")) as f:
            return f.read().strip()
    except Exception:
        return "qwen3.5:4b"


def _ask(model, text, q, keep_alive=None):
    payload = {"model": model, "state": text, "questions": {"q": q}}
    if keep_alive:
        payload["keep_alive"] = keep_alive
    body = json.dumps(payload).encode()
    req = urllib.request.Request(SYSTEMONE_URL, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


def _format(d):
    ans = (d.get("answers") or {}).get("q", {})
    if ans.get("type") == "choice":
        probs = ans.get("probabilities", {})
        ranked = sorted(probs.items(), key=lambda kv: -kv[1])
        return "Decision: %s (confidence %.2f). All probabilities: %s" % (
            ans.get("choice"), ans.get("confidence", 0),
            ", ".join("%s=%.3f" % kv for kv in ranked))
    if ans.get("type") == "noul":
        return "Probability YES: %.3f" % ans.get("noul", -1)
    return "ERROR: unexpected answer: %s" % str(ans)[:200]


def decide(args):
    text = (args.get("text") or "").strip()
    question = (args.get("question") or "").strip()
    choices = args.get("choices") or []
    fast = bool(args.get("fast"))
    if not text or not question:
        return "ERROR: text and question required"
    if choices:
        q = {"type": "choice", "instructions": question,
             "criteria": {str(c): None for c in choices}}
    else:
        q = {"type": "noul", "instructions": question}
    if fast:
        # The 0.8B is small enough (~1GB) to live alongside the chat model,
        # so no swap is needed and it answers in ~1s. It tested as accurate
        # as the 4B on log/alert triage (5/6 vs 6/6), weaker on open
        # classification - use fast only for alert-style yes/no triage.
        try:
            return _format(_ask(FAST_MODEL, text, q, keep_alive="60m"))
        except Exception as e:
            return "ERROR: decision model call failed: %s" % e
    # RAM rule for this 8GB Pi: the 4B decision model (~4.5GB resident) and
    # the chat model (~3.9GB) must NEVER be resident at the same time - the
    # overlap wedged the Pi twice on 2026-10-29. Unload the chat model
    # before the call and the decision model before returning.
    _unload(_chat_model())
    try:
        d = _ask(DECIDE_MODEL, text, q)
    except Exception as e:
        _unload(DECIDE_MODEL)
        return "ERROR: decision model call failed: %s" % e
    _unload(DECIDE_MODEL)
    return _format(d)


def register():
    return {
        "decide": ("ask a decision model a fixed question about a short text. "
                   "Default: the accurate 4B model - with choices it picks one "
                   "and reports probabilities; without choices it returns the "
                   "probability of YES. Slow (~1-2 min with the model swap). "
                   "Pass fast=true for log/alert triage yes/no questions: the "
                   "small resident model answers in ~1s. "
                   "Args: {'text': '...', 'question': '...', 'choices': ['a', 'b'], 'fast': true}",
                   decide),
    }
