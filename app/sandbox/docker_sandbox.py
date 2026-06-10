"""Docker sandbox: one disposable container per agent run.

Security model (MVP): the *container* is the isolation boundary.
 - fresh container per task, destroyed afterwards (no state leaks between runs)
 - CPU / memory / pids limits
 - network disabled by default
 - all capabilities dropped, no-new-privileges
 - the host is only exposed through two explicit bind mounts:
     /workspace       per-task scratch dir (rw)
     /workspace/repo  the target repository (ro)

We intentionally do NOT validate file paths the agent touches: anything it can
reach inside the container is already sacrificial. Production should swap this
class for a microVM-backed implementation (Firecracker/Kata) — see README.

TODO: stream long-running command output incrementally instead of buffering.
"""
import base64
import os
import shlex
import uuid
from typing import Optional, Tuple

import docker

from app.config import settings

LABEL = "cloud-agent-platform"


class SandboxError(Exception):
    pass


class DockerSandbox:
    def __init__(self, task_id: str, host_workspace_dir: str, host_repo_dir: Optional[str]):
        self.task_id = task_id
        self.host_workspace_dir = host_workspace_dir
        self.host_repo_dir = host_repo_dir
        self.container = None
        self._client = docker.from_env()

    # -- lifecycle -----------------------------------------------------------

    @staticmethod
    def _docker_path(p: str) -> str:
        """Normalize to forward slashes.
        Docker Desktop (and dockerd) requires forward slashes in bind-mount
        source paths even on Windows hosts; backslashes are rejected silently."""
        return p.replace("\\", "/")

    def start(self) -> str:
        self._ensure_image()
        ws_host = self._docker_path(self.host_workspace_dir)
        volumes = {
            ws_host: {"bind": "/workspace", "mode": "rw"},
        }
        if self.host_repo_dir:
            # Read-only: the agent can analyze the repo but never mutate it.
            repo_host = self._docker_path(self.host_repo_dir)
            volumes[repo_host] = {"bind": "/workspace/repo", "mode": "ro"}

        self.container = self._client.containers.run(
            settings.sandbox_image,
            command=["sleep", "infinity"],  # keep-alive; work happens via exec
            detach=True,
            network_disabled=not settings.sandbox_network_enabled,
            mem_limit=settings.sandbox_memory_limit,
            nano_cpus=int(settings.sandbox_cpu_limit * 1e9),
            pids_limit=256,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            volumes=volumes,
            working_dir="/workspace",
            labels={LABEL: self.task_id},
            name=f"agent-sandbox-{self.task_id[:8]}-{uuid.uuid4().hex[:6]}",
        )
        return self.container.id

    def destroy(self) -> None:
        if self.container is not None:
            try:
                self.container.remove(force=True)
            except docker.errors.NotFound:
                pass
            self.container = None

    def _ensure_image(self) -> None:
        try:
            self._client.images.get(settings.sandbox_image)
            return
        except docker.errors.ImageNotFound:
            pass
        # Retry once: a just-started daemon can fail the first pull transiently.
        for attempt in (1, 2):
            try:
                self._client.images.pull(settings.sandbox_image)
                return
            except docker.errors.DockerException:
                if attempt == 2:
                    raise SandboxError(
                        f"Could not pull sandbox image '{settings.sandbox_image}'. "
                        f"Pull it manually: docker pull {settings.sandbox_image}"
                    )

    # -- tool primitives -----------------------------------------------------

    def run_command(self, command: str, timeout: Optional[int] = None) -> Tuple[int, str]:
        """Run a shell command. Timeout is enforced INSIDE the container via
        coreutils `timeout`, so a hung command can't stall the agent loop."""
        t = timeout or settings.tool_timeout_seconds
        return self._exec(f"timeout {int(t)} sh -c {shlex.quote(command)}")

    def read_file(self, path: str) -> Tuple[int, str]:
        # head -c caps output so a huge file can't blow up the LLM context.
        limit = settings.tool_output_max_chars * 4  # truncated again upstream
        return self._exec(f"head -c {limit} {shlex.quote(path)}")

    def write_file(self, path: str, content: str) -> Tuple[int, str]:
        # base64 round-trip: avoids every shell-quoting edge case in `content`.
        b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")
        parent = os.path.dirname(path) or "."
        cmd = (
            f"mkdir -p {shlex.quote(parent)} && "
            f"printf %s {shlex.quote(b64)} | base64 -d > {shlex.quote(path)}"
        )
        code, out = self._exec(cmd)
        if code == 0:
            out = f"Wrote {len(content)} bytes to {path}"
        return code, out

    def list_dir(self, path: str) -> Tuple[int, str]:
        return self._exec(f"ls -la {shlex.quote(path)}")

    def _exec(self, shell_command: str) -> Tuple[int, str]:
        if self.container is None:
            raise SandboxError("Sandbox is not running")
        exit_code, output = self.container.exec_run(
            ["sh", "-c", shell_command], demux=False
        )
        text = (output or b"").decode("utf-8", errors="replace")
        if exit_code == 124:
            text += "\n[ERROR] Command timed out inside the sandbox."
        return exit_code, text


def cleanup_orphans() -> int:
    """Remove sandbox containers left over from a previous crash."""
    client = docker.from_env()
    removed = 0
    for c in client.containers.list(all=True, filters={"label": LABEL}):
        try:
            c.remove(force=True)
            removed += 1
        except docker.errors.APIError:
            pass
    return removed
