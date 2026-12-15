"""2 – Aus Betreuerfeedback strukturierte Empfehlungen erstellen."""

from typing import Literal

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel

from workshop import emit, get_llm, project


class Recommendation(BaseModel):
    recommendation: str
    priority: Literal["hoch", "mittel", "niedrig"]
    action_required: bool


prompt = ChatPromptTemplate.from_messages(
    [
        ("system", "Bewerte Feedback. Ohne konkreten Auftrag ist action_required=False."),
        ("human", "Arbeitspaket: {work_package}\nKommentar: {comment_body}"),
    ]
)

# TODO: Verbinde den Prompt mit einem Modell, das Recommendation zurückgibt.
chain = None

if chain is not None:
    for comment in project.get_comments():
        result = chain.invoke(
            {"work_package": comment.work_package_title, "comment_body": comment.body}
        )
        emit(result, source=comment)
