#!/usr/bin/env python3
"""Cross-platform end-to-end demo for Cloud Agent Platform.

Submits "find all TODOs in this repo and write a report", streams every SSE
event live, then prints the generated report.  Pure stdlib — no extra packages.

Usage:
    python demo.py                          # default http://localhost:8000
    python demo.py http://localhost:8000    # explicit base URL

Requirements: the Docker Compose stack must already be running.
    macOS / Linux : docker compose up -d --build
    Windows (PS)  : powershell -ExecutionPolicy Bypass -File setup.ps1
"""
import http.client
import json
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Optional, Union

BASE: str = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BASE", "http://localhost:8000")

PROMPT = (
    "Read the repository mounted read-only at /workspace/repo, "
    "find every TODO comment in the source code (skip .git and any virtualenvs), "
    "and write a markdown report to /workspace/report.md. "
    "The report must list each TODO with file path, line number, and the comment text, "
    "plus a short summary at the top. "
    "When done, reply with a summary of your findings."
)


# ---------------------------------------------------------------------------
# HTTP helpers (stdlib only)
# ---------------------------------------------------------------------------

def _conn() -> http.client.HTTPConnection:
    parsed = urllib.parse.urlparse(BASE)
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return http.client.HTTPConnection(host, port, timeout=30)


def _request(method: str, path: str, body: Optional[dict] = None) -> Union[dict, bytes]:
    conn = _conn()
    headers: dict = {}
    data: Optional[bytes] = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    raw = resp.read()
    conn.close()
    if resp.status >= 400:
        raise RuntimeError(f"HTTP {resp.status} {resp.reason} for {method} {path}: {raw[:200]}")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _stream_sse(path: str) -> None:
    """Connect to the SSE endpoint and print events until task completes."""
    parsed = urllib.parse.urlparse(BASE)
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    # Socket timeout must outlast the entire task (TASK_TIMEOUT_SECONDS default 600s).
    conn = http.client.HTTPConnection(host, port, timeout=660)
    conn.request(
        "GET", path,
        headers={"Accept": "text/event-stream", "Cache-Control": "no-cache"},
    )
    resp = conn.getresponse()
    if resp.status != 200:
        conn.close()
        raise RuntimeError(f"SSE endpoint returned HTTP {resp.status} {resp.reason}")

    buf = ""
    try:
        while True:
            # Read small chunks so events are processed as they arrive.
            chunk = resp.read(256)
            if not chunk:
                break
            buf += chunk.decode("utf-8", errors="replace")
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                line = line.rstrip("\r")
                if not line.startswith("data: "):
                    continue
                payload = line[6:].strip()
                if not payload:
                    continue
                try:
                    event = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                _handle_event(event)
                if event.get("type") in ("task_completed", "task_failed"):
                    return
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Event printer
# ---------------------------------------------------------------------------

def _handle_event(e: dict) -> None:
    t = e.get("type", "unknown")
    if t == "iteration":
        _out(f"\n-- iteration {e['n']} (tokens used: {e['tokens_used']}) " + "-" * 30)
    elif t == "assistant_text":
        _out(f"[agent] {e['text']}")
    elif t == "tool_call":
        inp = json.dumps(e.get("input", {}), ensure_ascii=False)[:200]
        _out(f"[tool ] {e['tool']} {inp}")
    elif t == "tool_result":
        tag = "ERR " if e.get("is_error") else "ok  "
        prev = e.get("preview", "").replace("\n", " ")[:160]
        _out(f"[{tag}] {prev}")
    elif t == "task_completed":
        it  = e.get("iterations")
        tok = e.get("tokens_used")
        res = e.get("result", "")
        _out("\n" + "=" * 70)
        _out(f"TASK COMPLETED -- {it} iterations, {tok} tokens")
        _out("=" * 70)
        _out(res)
    elif t == "task_failed":
        print(f"\nTASK FAILED: {e.get('error')}", file=sys.stderr, flush=True)
        sys.exit(1)
    else:
        skip = {"type", "ts"}
        body = json.dumps({k: v for k, v in e.items() if k not in skip}, ensure_ascii=False)[:160]
        _out(f"[{t}] {body}")


def _out(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    # Line-buffered stdout prevents stalls on Windows in non-TTY mode.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)

    _out(f"==> Checking platform health at {BASE} ...")
    try:
        _request("GET", "/api/health")
    except Exception as exc:
        _out(f"  Platform not running or unreachable: {exc}")
        _out("  Start the stack first:")
        _out("    macOS / Linux : docker compose up -d --build")
        _out("    Windows (PS)  : powershell -ExecutionPolicy Bypass -File setup.ps1")
        sys.exit(1)

    _out("==> Submitting task ...")
    resp = _request("POST", "/api/tasks", {"prompt": PROMPT})
    task_id = resp["task_id"]  # type: ignore[index]
    _out(f"    task_id = {task_id}")

    _out("==> Streaming agent events (SSE) ...")
    _stream_sse(f"/api/tasks/{task_id}/events")

    # Print the report if the workspaces dir is accessible on the host.
    report = Path("workspaces") / task_id / "report.md"
    _out("")
    _out(f"==> Generated report ({report}):")
    _out("-" * 68)
    if report.exists():
        _out(report.read_text(encoding="utf-8"))
    else:
        _out("(report.md not found on host — check agent output above for its content)")
    _out("-" * 68)
    _out(f"Demo finished.  Web UI: {BASE}")


if __name__ == "__main__":
    main()
