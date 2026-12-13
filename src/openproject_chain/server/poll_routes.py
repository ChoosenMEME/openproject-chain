"""REST + SSE endpoints for the live poll module (client and instructor)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from pydantic import ValidationError
from sse_starlette.sse import EventSourceResponse

from openproject_chain.schemas.polls import (
    ClientPollOut,
    InvalidAnswerError,
    PollAnswerRequest,
    PollCreate,
    PollImportRequest,
    PollRecord,
    PollResults,
    PollUpdate,
)
from openproject_chain.server.database import ParticipantRecord
from openproject_chain.server.poll_service import PollService
from openproject_chain.server.polls import (
    PollLockedError,
    PollNotFoundError,
    PollNotOpenError,
)


def to_http_error(exc: Exception) -> HTTPException:
    """Map poll domain errors to HTTP errors."""
    if isinstance(exc, PollNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, PollNotOpenError | PollLockedError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, InvalidAnswerError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, ValidationError):
        msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        return HTTPException(status_code=422, detail=msg)
    raise exc


def register_poll_api(
    fastapi_app: FastAPI,
    service: PollService,
    require_client: Callable[..., ParticipantRecord],
    require_instructor: Callable[..., str],
) -> None:
    """Register /api/v1/client/polls* and /api/v1/instructor/polls* routes."""

    # ---- client -----------------------------------------------------------------------

    @fastapi_app.get("/api/v1/client/polls", response_model=list[ClientPollOut])
    def client_list_polls(
        participant: ParticipantRecord = Depends(require_client),  # noqa: B008
    ) -> list[ClientPollOut]:
        """Open polls (plus closed polls with released results) with the caller's own answer."""
        return service.client_list(participant.id)

    @fastapi_app.put("/api/v1/client/polls/{poll_id}/answer")
    async def client_submit_answer(
        poll_id: int,
        body: PollAnswerRequest,
        participant: ParticipantRecord = Depends(require_client),  # noqa: B008
    ) -> dict[str, Any]:
        """Create or update the caller's answer while the poll is open."""
        try:
            poll = service.repo.get(poll_id)
            if poll.status == "draft":
                raise PollNotFoundError(f"Umfrage {poll_id} nicht gefunden.")
            stored = await service.submit(poll_id, participant.id, body.answer)
        except (PollNotFoundError, PollNotOpenError, InvalidAnswerError) as exc:
            raise to_http_error(exc) from exc
        return {"poll_id": poll_id, "answer": stored, "answered": True}

    @fastapi_app.get("/api/v1/client/polls/{poll_id}/results", response_model=PollResults)
    def client_poll_results(
        poll_id: int,
        _participant: ParticipantRecord = Depends(require_client),  # noqa: B008
    ) -> PollResults:
        """Return aggregated results if the instructor released them."""
        try:
            poll = service.repo.get(poll_id)
        except PollNotFoundError as exc:
            raise to_http_error(exc) from exc
        if poll.status == "draft":
            raise to_http_error(PollNotFoundError(f"Umfrage {poll_id} nicht gefunden."))
        results = service.client_results(poll)
        if results is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Die Ergebnisse sind noch nicht freigegeben.",
            )
        return results

    # ---- instructor -------------------------------------------------------------------

    @fastapi_app.get("/api/v1/instructor/polls", response_model=list[PollRecord])
    def instructor_list_polls(
        _instructor: str = Depends(require_instructor),
    ) -> list[PollRecord]:
        """List all polls."""
        return service.repo.list_polls()

    @fastapi_app.post(
        "/api/v1/instructor/polls",
        response_model=PollRecord,
        status_code=status.HTTP_201_CREATED,
    )
    async def instructor_create_poll(
        body: PollCreate,
        _instructor: str = Depends(require_instructor),
    ) -> PollRecord:
        """Create a poll (status draft)."""
        return await service.create(body)

    # Registered before /{poll_id} routes so the literal paths win.
    @fastapi_app.get("/api/v1/instructor/polls/events")
    async def instructor_poll_events(
        request: Request,
        _instructor: str = Depends(require_instructor),
    ) -> EventSourceResponse:
        """Dedicated SSE stream for the instructor / presentation view."""

        async def _generator() -> AsyncIterator[dict[str, str]]:
            async with service.instructor_bus.subscribe() as queue:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield {"event": payload.event, "data": payload.model_dump_json()}
                    except TimeoutError:
                        continue

        return EventSourceResponse(_generator(), ping=15)

    @fastapi_app.post(
        "/api/v1/instructor/polls/import",
        response_model=list[PollRecord],
        status_code=status.HTTP_201_CREATED,
    )
    def instructor_import_polls(
        body: PollImportRequest,
        _instructor: str = Depends(require_instructor),
    ) -> list[PollRecord]:
        """Bulk-create polls (as drafts) from a JSON body."""
        return service.repo.import_polls(body.polls)

    @fastapi_app.get("/api/v1/instructor/polls/{poll_id}", response_model=PollRecord)
    def instructor_get_poll(
        poll_id: int,
        _instructor: str = Depends(require_instructor),
    ) -> PollRecord:
        """Return a single poll."""
        try:
            return service.repo.get(poll_id)
        except PollNotFoundError as exc:
            raise to_http_error(exc) from exc

    @fastapi_app.patch("/api/v1/instructor/polls/{poll_id}", response_model=PollRecord)
    async def instructor_update_poll(
        poll_id: int,
        body: PollUpdate,
        _instructor: str = Depends(require_instructor),
    ) -> PollRecord:
        """Partially update a poll."""
        try:
            return await service.update(poll_id, body.model_dump(exclude_unset=True))
        except (PollNotFoundError, PollLockedError, ValidationError) as exc:
            raise to_http_error(exc) from exc

    @fastapi_app.delete("/api/v1/instructor/polls/{poll_id}")
    async def instructor_delete_poll(
        poll_id: int,
        _instructor: str = Depends(require_instructor),
    ) -> dict[str, Any]:
        """Delete a poll and its answers."""
        try:
            await service.delete(poll_id)
        except PollNotFoundError as exc:
            raise to_http_error(exc) from exc
        return {"deleted": True, "poll_id": poll_id}

    @fastapi_app.post("/api/v1/instructor/polls/{poll_id}/{action}", response_model=PollRecord)
    async def instructor_poll_action(
        poll_id: int,
        action: Literal["open", "close", "reset"],
        _instructor: str = Depends(require_instructor),
    ) -> PollRecord:
        """Open, close or reset (delete answers, back to draft) a poll."""
        try:
            if action == "open":
                return await service.open(poll_id)
            if action == "close":
                return await service.close(poll_id)
            return await service.reset(poll_id)
        except PollNotFoundError as exc:
            raise to_http_error(exc) from exc

    @fastapi_app.get("/api/v1/instructor/polls/{poll_id}/results", response_model=PollResults)
    def instructor_poll_results(
        poll_id: int,
        _instructor: str = Depends(require_instructor),
    ) -> PollResults:
        """Return aggregated results (always, regardless of release state)."""
        try:
            return service.repo.aggregate(poll_id)
        except PollNotFoundError as exc:
            raise to_http_error(exc) from exc

    @fastapi_app.get("/api/v1/instructor/polls/{poll_id}/export")
    def instructor_export_poll(
        poll_id: int,
        format: Literal["json", "csv"] = "json",  # noqa: A002
        _instructor: str = Depends(require_instructor),
    ) -> Response:
        """Download results as JSON or CSV."""
        try:
            if format == "csv":
                body = service.repo.export_csv(poll_id)
                media = "text/csv; charset=utf-8"
            else:
                body = json.dumps(service.repo.export_json(poll_id), ensure_ascii=False, indent=2)
                media = "application/json"
        except PollNotFoundError as exc:
            raise to_http_error(exc) from exc
        return Response(
            content=body,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="poll-{poll_id}.{format}"'},
        )
