"""Stand-in for the `claude` CLI in tests. Behaviour comes from FAKE_CLAUDE_MODE."""
import json
import os
import sys

prompt = sys.stdin.read()
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "w", encoding="utf-8") as fh:
        json.dump({"argv": sys.argv[1:], "prompt": prompt, "cwd": os.getcwd()}, fh)

mode = os.environ.get("FAKE_CLAUDE_MODE", "valid")
n_details = int(os.environ.get("FAKE_CLAUDE_DETAILS", "0"))
usage = {"input_tokens": 3, "cache_creation_input_tokens": 900, "cache_read_input_tokens": 0, "output_tokens": 120}
card = {
    "title": "Crispy chilli oil noodles",
    "topic": "cooking",
    "summary": "A quick noodle recipe \u2014 ready in ten minutes.",
    "details": ["200 g wheat noodles", "60 ml oil"],
    "keep": True,
    "reason": "clear recipe with quantities",
    "language": "English",
}
if n_details:
    card["details"] = [f"point {i}" for i in range(1, n_details + 1)]
if os.environ.get("FAKE_CLAUDE_TOPIC"):
    card["topic"] = os.environ["FAKE_CLAUDE_TOPIC"]
if mode == "valid":
    out = {"type": "result", "is_error": False, "result": "", "structured_output": card, "usage": usage}
elif mode == "fenced":
    out = {"type": "result", "is_error": False, "result": "```json\n" + json.dumps(card) + "\n```", "usage": usage}
elif mode == "missing_optional":
    out = {"type": "result", "is_error": False, "usage": usage,
           "structured_output": {k: card[k] for k in ("title", "topic", "summary", "keep")}}
elif mode == "missing_required":
    out = {"type": "result", "is_error": False, "usage": usage,
           "structured_output": {k: card[k] for k in ("topic", "summary", "keep")}}
elif mode == "long":
    c = dict(card, title="T" * 90, topic="Street Food / Noodles", details="one\ntwo")
    out = {"type": "result", "is_error": False, "structured_output": c, "usage": usage}
elif mode == "truncated":
    sys.stdout.write('{"type": "result", "structured_output": {"title": "Crispy')
    sys.exit(0)
elif mode == "garbage":
    sys.stdout.write("Sorry, I can't help with that.")
    sys.exit(0)
elif mode == "error":
    out = {"type": "result", "is_error": True, "result": "Not logged in", "usage": usage}
    sys.stdout.write(json.dumps(out))
    sys.exit(1)
sys.stdout.write(json.dumps(out))
