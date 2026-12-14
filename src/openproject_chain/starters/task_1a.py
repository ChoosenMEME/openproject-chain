"""Aufgabe 1A: LangChain Standard-Agent mit MCP-Tools und eigenem @tool."""

from datetime import date

from langchain.agents import create_agent
from langchain_core.tools import tool

from workshop import emit_trace, get_llm, get_mcp_tools

PROMPT = """
Analysiere den aktuellen Stand meiner Bachelorarbeit.
Welche Aufgaben sind abgeschlossen, welche sind offen, welches Betreuerfeedback liegt vor
und wie viele Tage bleiben noch bis zur nächsten Frist?
"""


# TODO: Ergänze den @tool-Decorator und einen klaren Docstring (inkl. Datumsformat YYYY-MM-DD).
def days_until(deadline_iso: str) -> int:
    return (date.fromisoformat(deadline_iso) - date.today()).days


mcp_tools = get_mcp_tools("work_packages", "comments")

# TODO: Erstelle den Agenten mit:
#       create_agent(model=get_llm(), tools=[*mcp_tools, days_until], system_prompt=...)
agent = None

# TODO: Führe den Agenten mit agent.invoke({"messages": [("user", PROMPT)]}) aus.
result = {"messages": []}

emit_trace(result["messages"])
