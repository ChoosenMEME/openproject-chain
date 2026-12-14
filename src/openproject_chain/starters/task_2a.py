"""Aufgabe 2A: Verbinde die vorbereiteten Schritte mit LCEL."""

from langchain_core.runnables import RunnablePassthrough

from workshop import choose_method, create_plan, create_question, project, validate_plan

context = project.get_context()

chain = (
    RunnablePassthrough.assign(method=choose_method)
    # TODO: Ergänze mit | die Forschungsfrage.
    # TODO: Ergänze mit | den Projektplan.
    # TODO: Ergänze mit | den Validierungsbericht.
)

result = chain.invoke({"context": context})
print(result)
