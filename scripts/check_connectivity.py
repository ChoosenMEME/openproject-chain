"""Pre-flight connectivity check for OpenProject 18 REST, MCP, and LLM backend."""

from __future__ import annotations

import asyncio
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from openproject_chain.clients.llm_factory import create_openai_client
from openproject_chain.clients.openproject_mcp import AuthScheme, OpenProjectMCPClient
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.config import get_client_settings, get_server_settings

app = typer.Typer(name="check-connectivity", help="Verify OpenProject REST, MCP, and LLM access.")
console = Console()


async def _check_mcp(
    mcp_url: str,
    api_key: str,
    auth_scheme: AuthScheme,
) -> tuple[bool, str]:
    client = OpenProjectMCPClient(
        mcp_url=mcp_url,
        api_key=api_key,
        auth_scheme=auth_scheme,
    )
    tools = await client.list_tools()
    return True, f"{len(tools)} MCP-Tools verfügbar"


@app.command()
def main(
    check_llm: bool = typer.Option(
        False,
        "--check-llm",
        help="Also verify configured LLM endpoint (LLM_BASE_URL / LLM_API_KEY).",
    ),
    auth_scheme: Annotated[
        AuthScheme,
        typer.Option(
            "--auth-scheme",
            help="OpenProject auth scheme: bearer (default) or basic.",
        ),
    ] = "bearer",
) -> None:
    """Run connectivity checks against OpenProject 18 REST, MCP, and optional LLM."""
    server_settings = get_server_settings()
    client_settings = get_client_settings()
    api_key = (
        client_settings.openproject_api_key.strip()
        or server_settings.openproject_api_key.strip()
    )

    rows: list[tuple[str, bool, str]] = []

    if not api_key:
        rows.append(("OpenProject REST v3", False, "Kein API-Key konfiguriert"))
        rows.append(("OpenProject MCP", False, "Kein API-Key konfiguriert"))
    else:
        try:
            with OpenProjectRESTClient(
                base_url=server_settings.openproject_base_url,
                api_key=api_key,
                auth_scheme=auth_scheme,
            ) as rest_client:
                user = rest_client.get_current_user()
                user_name = str(user.get("name") or user.get("login") or "OK")
                rows.append(("OpenProject REST v3", True, f"Verbunden als {user_name}"))
        except Exception as exc:
            rows.append(("OpenProject REST v3", False, str(exc)))

        try:
            ok, detail = asyncio.run(
                _check_mcp(server_settings.openproject_mcp_url, api_key, auth_scheme)
            )
            rows.append(("OpenProject MCP", ok, detail))
        except Exception as exc:
            rows.append(("OpenProject MCP", False, str(exc)))

    if check_llm:
        client_settings = get_client_settings()
        try:
            llm_client = create_openai_client(client_settings)
            models = llm_client.models.list()
            count = len(list(models))
            rows.append(("LLM Backend", True, f"{count} Modelle erreichbar"))
        except Exception as exc:
            rows.append(("LLM Backend", False, str(exc)))

    table = Table(title="OpenProject-Chain Pre-Flight Check")
    table.add_column("Dienst", style="bold")
    table.add_column("Status")
    table.add_column("Detail")
    all_ok = True
    for service, ok, detail in rows:
        status_label = "[green]OK[/green]" if ok else "[red]FEHLER[/red]"
        if not ok:
            all_ok = False
        table.add_row(service, status_label, detail)
    console.print(table)

    if not all_ok:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
