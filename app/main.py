"""HTTP API layer: task submission, status, and real-time SSE event stream.

TODO: add authentication before exposing this beyond localhost.
"""
import asyncio
import json

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.events import hub
from app.sandbox.docker_sandbox import cleanup_orphans
from app.scheduler import manager

app = FastAPI(title="Cloud Agent Platform (MVP)")


class TaskRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=20_000)


@app.on_event("startup")
async def startup() -> None:
    # Crash hygiene: remove sandbox containers orphaned by a previous run.
    removed = await asyncio.to_thread(cleanup_orphans)
    if removed:
        print(f"[startup] removed {removed} orphaned sandbox container(s)")
    manager.start()


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok"}


@app.post("/api/tasks", status_code=202)
async def create_task(req: TaskRequest) -> dict:
    task = await manager.submit(req.prompt)
    return {"task_id": task.id, "status": task.status}


@app.get("/api/tasks")
async def list_tasks() -> list:
    return [t.to_dict() for t in manager.tasks.values()]


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: str) -> dict:
    task = manager.get(task_id)
    if task is None:
        raise HTTPException(404, "task not found")
    return task.to_dict()


@app.get("/api/tasks/{task_id}/events")
async def stream_events(task_id: str) -> StreamingResponse:
    """SSE stream: replays full history, then tails live events until the task
    reaches a terminal state. Safe to connect at any point in the lifecycle."""
    if manager.get(task_id) is None:
        raise HTTPException(404, "task not found")

    async def gen():
        async for event in hub.bus(task_id).subscribe():
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/")
async def index() -> FileResponse:
    return FileResponse("static/index.html")


app.mount("/static", StaticFiles(directory="static"), name="static")
