"""Aufgabe 1A: vorbereiteter MCP-Agent."""

from workshop import agent, tools

prompt = """
Analysiere den aktuellen Stand meiner Bachelorarbeit.
Welche Aufgaben sind abgeschlossen?
Welche Aufgaben sind noch offen?
Welches Betreuerfeedback liegt vor?
"""

answer = agent(
    prompt,
    tools=[tools.get_work_packages, tools.get_comments],
)

print(answer)
