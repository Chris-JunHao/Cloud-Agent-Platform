"""Per-task event bus.

Why: SSE clients may connect *after* the task started (the demo script does
exactly this), so we keep the full event history and replay it before tailing
live events. Terminal events close all subscriber streams.
"""
import asyncio
import time
from typing import AsyncIterator, Dict, List, Set

TERMINAL_EVENTS = {"task_completed", "task_failed"}


class TaskEventBus:
    def __init__(self) -> None:
        self.history: List[dict] = []
        self._subscribers: Set[asyncio.Queue] = set()
        self._closed = False

    async def publish(self, event_type: str, **data) -> dict:
        event = {"type": event_type, "ts": round(time.time(), 3), **data}
        self.history.append(event)
        for q in list(self._subscribers):
            q.put_nowait(event)
        if event_type in TERMINAL_EVENTS:
            self._closed = True
        return event

    async def subscribe(self) -> AsyncIterator[dict]:
        """Replay history, then tail live events until a terminal event."""
        q: asyncio.Queue = asyncio.Queue()
        # Register before replay so no event published mid-replay is lost;
        # duplicates are impossible because publish() appends to history first
        # and we snapshot history length here.
        self._subscribers.add(q)
        try:
            snapshot = list(self.history)
            for event in snapshot:
                yield event
                if event["type"] in TERMINAL_EVENTS:
                    return
            if self._closed:
                return
            while True:
                event = await q.get()
                # Skip events already replayed from the snapshot.
                if event in snapshot:
                    continue
                yield event
                if event["type"] in TERMINAL_EVENTS:
                    return
        finally:
            self._subscribers.discard(q)


class EventHub:
    """task_id -> TaskEventBus registry."""

    def __init__(self) -> None:
        self._buses: Dict[str, TaskEventBus] = {}

    def bus(self, task_id: str) -> TaskEventBus:
        if task_id not in self._buses:
            self._buses[task_id] = TaskEventBus()
        return self._buses[task_id]


hub = EventHub()
