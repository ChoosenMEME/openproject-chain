"""1 – Den KI-Agenten beobachten. Diese Datei ist bereits lauffähig."""

from langchain.agents import create_agent

from workshop import emit_trace, get_llm, get_mcp_tools

PROMPT = "Welche Arbeitspakete meiner Bachelorarbeit sind noch offen?"
agent = create_agent(
    model=get_llm(),
    tools=get_mcp_tools("work_packages", "comments"),
    system_prompt="Nutze die Werkzeuge. Nenne nur belegbare Projektdaten.",
)
result = agent.invoke({"messages": [("user", PROMPT)]})
emit_trace(result["messages"])
