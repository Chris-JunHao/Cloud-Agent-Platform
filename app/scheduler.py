"""Task lifecycle + in-memory scheduler.

State machine:  pending -> running -> completed | failed

An asyncio.Queue plus N worker coroutines gives us bounded concurrency without
Redis/Celery — acceptable for a single-node MVP (trade-off documented in the
README: tasks are lost on restart; production wants a durable queue).

TODO: persist tasks to SQLite so a restart doesn't lose history.
"""
import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, Optional

from app.agent.loop import AgentRunner
from app.config import settings
from app.events import hub
from app.llm.client import LLMClient
from app.sandbox.docker_sandbox import DockerSandbox
import os


@dataclass
class Task:
    id: str
    prompt: str
    status: str = "pending"  # pending | running | completed | failed
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    result: Optional[str] = None
    error: Optional[str] = None
    tokens_used: int = 0
    iterations: int = 0

    def to_dict(self) -> dict:
        return {
            "task_id": self.id,
            "prompt": self.prompt,
            "status": self.status,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "result": self.result,
            "error": self.error,
            "tokens_used": self.tokens_used,
            "iterations": self.iterations,
        }


class TaskManager:
    def __init__(self) -> None:
        self.tasks: Dict[str, Task] = {}
        self._queue: asyncio.Queue = asyncio.Queue()
        self._workers = []
        self._llm: Optional[LLMClient] = None

    def start(self) -> None:
        # LLM client is created lazily per-submit if this fails (missing key
        # shouldn't prevent the server from booting and serving the UI).
        try:
            self._llm = LLMClient()
        except Exception:
            self._llm = None
        for i in range(settings.max_concurrent_tasks):
            self._workers.append(asyncio.create_task(self._worker(i)))

    async def submit(self, prompt: str) -> Task:
        task = Task(id=uuid.uuid4().hex[:12], prompt=prompt)
        self.tasks[task.id] = task
        await hub.bus(task.id).publish("task_queued", task_id=task.id, prompt=prompt)
        await self._queue.put(task.id)
        return task

    def get(self, task_id: str) -> Optional[Task]:
        return self.tasks.get(task_id)

    async def _worker(self, worker_id: int) -> None:
        while True:
            task_id = await self._queue.get()
            task = self.tasks[task_id]
            bus = hub.bus(task_id)
            task.status = "running"
            await bus.publish("task_started", worker=worker_id)
            try:
                # Wall-clock cap on the entire run — last line of defense
                # against a slow-burning loop that stays under other budgets.
                result = await asyncio.wait_for(
                    self._execute(task), timeout=settings.task_timeout_seconds
                )
                task.status = "completed"
                task.result = result
                task.finished_at = time.time()
                await bus.publish(
                    "task_completed",
                    result=result,
                    tokens_used=task.tokens_used,
                    iterations=task.iterations,
                )
            except asyncio.TimeoutError:
                task.status = "failed"
                task.error = f"Task exceeded wall-clock limit ({settings.task_timeout_seconds}s)"
                task.finished_at = time.time()
                await bus.publish("task_failed", error=task.error)
            except Exception as e:
                task.status = "failed"
                task.error = f"{type(e).__name__}: {e}"
                task.finished_at = time.time()
                await bus.publish("task_failed", error=task.error)

    async def _execute(self, task: Task) -> str:
        if self._llm is None:
            self._llm = LLMClient()  # raises with a clear message if key missing
        bus = hub.bus(task.id)

        # Per-task workspace on the host, bind-mounted into the sandbox.
        container_ws = os.path.join(settings.workspace_root, task.id)
        os.makedirs(container_ws, exist_ok=True)
        host_ws = os.path.join(settings.host_workspace_root, task.id)

        sandbox = DockerSandbox(
            task_id=task.id,
            host_workspace_dir=host_ws,
            host_repo_dir=settings.host_repo_path or None,
        )
        await bus.publish("sandbox_creating", image=settings.sandbox_image)
        container_id = await asyncio.to_thread(sandbox.start)
        await bus.publish("sandbox_ready", container_id=container_id[:12])

        runner = AgentRunner(llm=self._llm, sandbox=sandbox, bus=bus)
        try:
            result = await runner.run(task.prompt)
            return result
        finally:
            task.tokens_used = runner.tokens_used
            task.iterations = runner.iterations
            await asyncio.to_thread(sandbox.destroy)
            await bus.publish("sandbox_destroyed")


manager = TaskManager()
