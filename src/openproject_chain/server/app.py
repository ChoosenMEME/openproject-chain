"""FastAPI application stub for the workshop server."""

from __future__ import annotations

from fastapi import FastAPI

from openproject_chain import __version__

app = FastAPI(title="OpenProject-Chain Workshop Server", version=__version__)


@app.get("/health")
def health() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok", "service": "server", "version": __version__}
