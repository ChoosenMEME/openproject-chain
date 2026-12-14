"""Aufgabe 1B: Betreuerkommentare mit ChatPromptTemplate und Pydantic auswerten."""

from typing import Literal

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from workshop import emit, get_llm, project

comments = project.get_comments()


class Recommendation(BaseModel):
    recommendation: str = Field(description="Konkrete nächste Aktion in einem Satz")
    priority: Literal["hoch", "mittel", "niedrig"] = Field(
        description="Dringlichkeit für die Abgabe"
    )
    # TODO: Ergänze needs_scope_change: bool = Field(description=...)


# TODO: Erstelle prompt = ChatPromptTemplate.from_messages([...]) mit System- und Human-Nachricht.
#       Hinweis: Prüfe im System-Prompt auch, ob ein Kommentar echtes fachliches Feedback ist
#       (bei scherzhaften oder informellen Kommentaren: priority="niedrig",
#       needs_scope_change=False).
prompt = None

# TODO: Verbinde prompt | get_llm().with_structured_output(Recommendation).
chain = None

for comment in comments:
    # TODO: Rufe chain.invoke(...) mit work_package und comment_body auf.
    result = None
    if result is not None:
        emit(result, source=comment)
