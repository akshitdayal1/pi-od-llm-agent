import json, sys, time, urllib.request

URL = "http://127.0.0.1:11434/v1/systemone"
MODELS = [sys.argv[1]] if len(sys.argv) > 1 else ["tev1:0.8b", "tev1:4b-q4_K_M"]
DOMAINS = [
    ("chat.avatar.ext.hp.com", "telemetry"),
    ("graph.facebook.com", "user_service"),
    ("settings-win.data.microsoft.com", "telemetry"),
    ("ocsp.digicert.com", "infrastructure"),
]
QUESTIONS = {
    "is_telemetry": {"type": "noul", "instructions":
                     "Is this domain primarily used for device telemetry, analytics, or advertising tracking, rather than a user-facing service or core internet infrastructure?"},
    "category": {"type": "choice", "instructions":
                 "Which category best describes this domain's purpose?",
                 "criteria": {
                     "telemetry_tracking": "Device telemetry, analytics, or ad tracking",
                     "user_service": "A user-facing service or its API",
                     "infrastructure": "Core internet infrastructure such as DNS, certificates, or time sync",
                     "other": "None of the above"}},
}


def ask(model, domain):
    body = json.dumps({"model": model, "keep_alive": "1m",
                       "state": "Domain name seen in a home network's DNS queries: " + domain,
                       "questions": QUESTIONS}).encode()
    req = urllib.request.Request(URL, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.load(r)
    ms = (time.time() - t0) * 1000
    a = d.get("answers", {})
    tel = a.get("is_telemetry", {}).get("noul", -1)
    cat = a.get("category", {})
    return ms, tel, cat.get("choice"), cat.get("confidence", 0)


for model in MODELS:
    print("=== %s ===" % model)
    for domain, truth in DOMAINS:
        ms, tel, cat, conf = ask(model, domain)
        print("%-36s truth=%-12s telemetry_p=%.3f category=%s (conf %.2f) %6.0f ms"
              % (domain, truth, tel, cat, conf, ms))
