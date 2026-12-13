"""Poll service: repository operations plus SSE fan-out to clients and instructor."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from openproject_chain.schemas.api import SSEEventPayload
from openproject_chain.schemas.polls import (
    ClientPollOut,
    PollCreate,
    PollRecord,
    PollResults,
)
from openproject_chain.server.polls import PollNotFoundError, PollRepository
from openproject_chain.server.sse import SSEBroadcaster

PollEvent = Literal["poll_opened", "poll_closed", "poll_results_updated"]


class PollService:
    """Orchestrates poll state changes and publishes SSE events.

    ``client_bus`` is the existing participant stream (/api/v1/client/events);
    ``instructor_bus`` feeds the dedicated presentation stream.
    """

    def __init__(
        self,
        repo: PollRepository,
        client_bus: SSEBroadcaster,
        instructor_bus: SSEBroadcaster,
    ) -> None:
        self.repo = repo
        self.client_bus = client_bus
        self.instructor_bus = instructor_bus

    async def _publish(
        self,
        event: PollEvent,
        poll: PollRecord,
        *,
        to_clients: bool = True,
        message: str | None = None,
    ) -> None:
        try:
            results: PollResults | None = self.repo.aggregate(poll.id)
        except PollNotFoundError:
            results = None
        payload = SSEEventPayload(
            event=event,
            poll_id=poll.id,
            message=message,
            answered_count=results.answered_count if results else None,
            participant_count=results.participant_count if results else None,
            timestamp=datetime.now(UTC),
        )
        await self.instructor_bus.broadcast(payload)
        if to_clients:
            await self.client_bus.broadcast(payload)

    # ---- instructor actions -----------------------------------------------------------

    async def create(self, data: PollCreate) -> PollRecord:
        """Create a poll (draft)."""
        return self.repo.create(data)

    async def update(self, poll_id: int, patch: dict[str, Any]) -> PollRecord:
        """Update a poll and tell viewers to refresh their results."""
        poll = self.repo.update(poll_id, patch)
        await self._publish("poll_results_updated", poll, to_clients=poll.status != "draft")
        return poll

    async def delete(self, poll_id: int) -> None:
        """Delete a poll; connected clients are told it is gone."""
        poll = self.repo.get(poll_id)
        self.repo.delete(poll_id)
        await self._publish("poll_closed", poll)

    async def open(self, poll_id: int) -> PollRecord:
        """Open a poll for answers."""
        poll = self.repo.set_status(poll_id, "open")
        await self._publish("poll_opened", poll, message=f"Neue Umfrage: {poll.title}")
        return poll

    async def close(self, poll_id: int) -> PollRecord:
        """Close a poll; no more answers are accepted."""
        poll = self.repo.set_status(poll_id, "closed")
        await self._publish("poll_closed", poll)
        return poll

    async def reset(self, poll_id: int) -> PollRecord:
        """Remove all answers and return the poll to draft."""
        poll = self.repo.reset(poll_id)
        await self._publish("poll_closed", poll)
        return poll

    async def set_results_visible(self, poll_id: int, visible: bool) -> PollRecord:
        """Show or hide results for participants and the presentation view."""
        return await self.update(poll_id, {"show_results_to_clients": visible})

    # ---- client actions ---------------------------------------------------------------

    async def submit(self, poll_id: int, participant_id: int, answer: Any) -> Any:
        """Store an answer and notify the instructor (and clients if results are released)."""
        stored = self.repo.submit_answer(poll_id, participant_id, answer)
        poll = self.repo.get(poll_id)
        await self._publish("poll_results_updated", poll, to_clients=poll.show_results_to_clients)
        return stored

    # ---- client views -----------------------------------------------------------------

    def client_visible(self, poll: PollRecord) -> bool:
        """Participants see open polls, and closed polls only when results are released."""
        return poll.status == "open" or (poll.status == "closed" and poll.show_results_to_clients)

    def client_results(self, poll: PollRecord) -> PollResults | None:
        """Return results only when released and the poll is not a draft."""
        if poll.status == "draft" or not poll.show_results_to_clients:
            return None
        return self.repo.aggregate(poll.id)

    def client_view(self, poll: PollRecord, participant_id: int) -> ClientPollOut:
        """Build the participant-specific poll view."""
        answer = self.repo.get_answer(poll.id, participant_id)
        return ClientPollOut(
            **poll.model_dump(exclude={"answered_count"}),
            my_answer=answer,
            answered=answer is not None,
            results=self.client_results(poll),
        )

    def client_list(self, participant_id: int) -> list[ClientPollOut]:
        """All polls currently visible to a participant."""
        return [
            self.client_view(p, participant_id)
            for p in self.repo.list_polls(("open", "closed"))
            if self.client_visible(p)
        ]
