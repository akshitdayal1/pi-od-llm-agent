import os
import re
import time

MEMORY_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "memory"))
TOPICS_DIR = os.path.join(MEMORY_DIR, "topics")
INDEX = os.path.join(MEMORY_DIR, "INDEX.md")


def _topic_path(topic):
    t = re.sub(r"[^a-z0-9-]", "", (topic or "").lower().replace(" ", "-"))
    if not t:
        return None, None
    return t, os.path.join(TOPICS_DIR, t + ".md")


def recall(args):
    topic, path = _topic_path(args.get("topic"))
    if not path:
        return "ERROR: bad topic"
    if not os.path.isfile(path):
        avail = ""
        if os.path.isdir(TOPICS_DIR):
            avail = ", ".join(sorted(f[:-3] for f in os.listdir(TOPICS_DIR)
                                     if f.endswith(".md")))
        return "ERROR: no memory topic '%s'. Available: %s" % (topic, avail or "(none)")
    with open(path) as f:
        return f.read(4000)


def remember(args):
    topic, path = _topic_path(args.get("topic"))
    note = (args.get("note") or "").strip()
    if not path or not note:
        return "ERROR: topic and note required"
    os.makedirs(TOPICS_DIR, exist_ok=True)
    new = not os.path.isfile(path)
    with open(path, "a") as f:
        f.write("- [%s] %s\n" % (time.strftime("%Y-%m-%d"), note[:500]))
    if new:
        with open(INDEX, "a") as f:
            f.write("- %s: %s\n" % (topic, note[:70]))
    return "Saved to memory topic '%s'." % topic


def register():
    return {
        "recall": ("read a persistent-memory topic file for facts from earlier tasks. "
                   "{\"topic\": \"hardware\"}", recall),
        "remember": ("save a durable fact into a persistent-memory topic. "
                     "{\"topic\": \"hardware\", \"note\": \"...\"}", remember),
    }
