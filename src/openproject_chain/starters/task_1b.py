"""Aufgabe 1B: Betreuerkommentare strukturiert auswerten."""

from pydantic import BaseModel

from workshop import emit, llm, project

comments = project.get_comments()


class Recommendation(BaseModel):
    # TODO: Ergänze recommendation und priority als Textfelder.
    pass


# TODO: Verwende llm.with_structured_output(Recommendation).
model = llm

for comment in comments:
    # TODO: Analysiere comment mit model.invoke(...).
    # TODO: Übermittle das Ergebnis mit emit(..., source=comment).
    pass
