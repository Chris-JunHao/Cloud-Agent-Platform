#!/usr/bin/env bash
# End-to-end demo: submit "find all TODOs in this repo and write a report",
# stream the agent's full trace live, then print the generated report.
# Requirements: docker compose stack running (docker compose up -d --build), curl, python3.
set -euo pipefail

BASE="${BASE:-http://localhost:8000}"

echo "==> Checking platform health at $BASE ..."
if ! curl -sf "$BASE/api/health" >/dev/null; then
  echo "Platform not running. Start it first:  docker compose up -d --build"
  exit 1
fi

PROMPT='Read the repository mounted read-only at /workspace/repo, find every TODO comment in the source code (skip .git and any virtualenvs), and write a markdown report to /workspace/report.md. The report must list each TODO with file path, line number, and the comment text, plus a short summary at the top. When done, reply with a summary of your findings.'

echo "==> Submitting task ..."
TASK_ID=$(curl -sf -X POST "$BASE/api/tasks" \
  -H 'Content-Type: application/json' \
  -d "{\"prompt\": $(python3 -c 'import json,sys;print(json.dumps(sys.argv[1]))' "$PROMPT")}" \
  | python3 -c 'import json,sys;print(json.load(sys.stdin)["task_id"])')
echo "    task_id = $TASK_ID"

echo "==> Streaming agent events (SSE) ..."
curl -sN "$BASE/api/tasks/$TASK_ID/events" | python3 -u -c '
import json, sys
# NOTE: keep this Python 3.9-compatible (macOS system python) — no quotes
# or backslashes inside f-string expressions.
for raw in sys.stdin:
    raw = raw.strip()
    if not raw.startswith("data: "):
        continue
    e = json.loads(raw[6:])
    t = e["type"]
    if t == "iteration":
        n, tok = e["n"], e["tokens_used"]
        print(f"\n-- iteration {n} (tokens used: {tok}) " + "-" * 30)
    elif t == "assistant_text":
        text = e["text"]
        print(f"[agent] {text}")
    elif t == "tool_call":
        tool, inp = e["tool"], json.dumps(e["input"], ensure_ascii=False)[:200]
        print(f"[tool ] {tool} {inp}")
    elif t == "tool_result":
        tag = "ERR " if e["is_error"] else "ok  "
        prev = e["preview"].replace("\n", " ")[:160]
        print(f"[{tag} ] {prev}")
    elif t == "task_completed":
        it, tok, res = e["iterations"], e["tokens_used"], e["result"]
        print("\n" + "=" * 70)
        print(f"TASK COMPLETED -- {it} iterations, {tok} tokens")
        print("=" * 70)
        print(res)
    elif t == "task_failed":
        err = e["error"]
        print(f"\nTASK FAILED: {err}")
        sys.exit(1)
    else:
        print(f"[{t}] " + json.dumps({k: v for k, v in e.items() if k not in ("type", "ts")})[:160])
'

REPORT="workspaces/$TASK_ID/report.md"
echo
echo "==> Generated report ($REPORT):"
echo "--------------------------------------------------------------------"
if [ -f "$REPORT" ]; then
  cat "$REPORT"
else
  echo "(report.md not found — check the agent output above for its location)"
fi
echo "--------------------------------------------------------------------"
echo "Demo finished. Web UI: $BASE"
