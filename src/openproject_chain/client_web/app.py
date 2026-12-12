"""FastAPI application stub for the local participant client web UI."""

from __future__ import annotations

from fastapi import FastAPI

from openproject_chain import __version__

app = FastAPI(title="OpenProject-Chain Client", version=__version__)


@app.get("/health")
def health() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok", "service": "client", "version": __version__}
