"""Smoke test for the sandbox layer — no LLM/API key needed.
Run inside the api container:  docker compose exec api python scripts/sandbox_smoke.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings
from app.sandbox.docker_sandbox import DockerSandbox

ws_container = os.path.join(settings.workspace_root, "_smoke")
os.makedirs(ws_container, exist_ok=True)
ws_host = os.path.join(settings.host_workspace_root, "_smoke")

sb = DockerSandbox("smoketest0000", ws_host, settings.host_repo_path or None)
print("starting sandbox ...")
cid = sb.start()
print("container:", cid[:12])
try:
    code, out = sb.run_command("echo hello-from-sandbox && uname -m")
    assert code == 0 and "hello-from-sandbox" in out, (code, out)
    print("run_command OK:", out.strip())

    code, out = sb.write_file("/workspace/x/test.txt", "sandbox write ✓\n")
    assert code == 0, (code, out)
    print("write_file OK:", out)

    code, out = sb.read_file("/workspace/x/test.txt")
    assert code == 0 and "sandbox write" in out, (code, out)
    print("read_file OK:", out.strip())

    code, out = sb.list_dir("/workspace")
    assert code == 0, (code, out)
    print("list_dir OK")

    code, out = sb.list_dir("/workspace/repo")
    print(f"repo mount ({'OK' if code == 0 else 'MISSING'}):")
    print(out[:300])

    # repo must be read-only
    code, out = sb.run_command("touch /workspace/repo/_should_fail 2>&1")
    assert code != 0, "repo mount is writable — must be read-only!"
    print("repo read-only OK")

    # network must be disabled by default
    code, out = sb.run_command("python3 -c \"import socket;socket.create_connection(('1.1.1.1',80),3)\" 2>&1")
    assert code != 0, "network reachable — should be disabled!"
    print("network isolation OK")

    # timeout must kill hung commands
    code, out = sb.run_command("sleep 999", timeout=2)
    assert code == 124, (code, out)
    print("timeout enforcement OK")
finally:
    sb.destroy()
    print("sandbox destroyed")

print("\nALL SANDBOX CHECKS PASSED")
