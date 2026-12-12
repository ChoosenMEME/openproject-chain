"""CLI entrypoint for OpenProject-Chain."""

from __future__ import annotations

import typer

from openproject_chain import __version__

app = typer.Typer(name="openproject-chain", help="OpenProject-Chain workshop CLI.")


@app.callback()
def main() -> None:
    """OpenProject-Chain workshop CLI."""


@app.command()
def version() -> None:
    """Print the installed OpenProject-Chain version."""
    typer.echo(__version__)


if __name__ == "__main__":
    app()
