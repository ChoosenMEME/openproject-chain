"""Async SSE broadcaster for real-time task unlock and announcement events."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from openproject_chain.schemas.api import SSEEventPayload


class SSEBroadcaster:
    """In-memory pub/sub broadcaster fanning out SSE events to connected clients."""

    def __init__(self, max_queue_size: int = 64) -> None:
        self._max_queue_size = max_queue_size
        self._subscribers: set[asyncio.Queue[SSEEventPayload]] = set()

    @property
    def subscriber_count(self) -> int:
        """Return number of currently connected SSE subscribers."""
        return len(self._subscribers)

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[SSEEventPayload]]:
        """Register a subscriber queue for the lifetime of an SSE connection."""
        queue: asyncio.Queue[SSEEventPayload] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    async def broadcast(self, event: SSEEventPayload) -> int:
        """Broadcast an SSEEventPayload to all connected subscribers."""
        notified = 0
        for queue in list(self._subscribers):
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            try:
                queue.put_nowait(event)
                notified += 1
            except asyncio.QueueFull:  # pragma: no cover
                continue
        return notified
