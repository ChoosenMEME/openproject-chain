"""Aufgabe 2C: menschliche Freigabe mit Checkpoint."""

from langgraph.types import interrupt

from workshop import build_graph, checkpointer


def approval(state):
    # TODO: Frage mit interrupt(...) nach einer Freigabe.
    pass


graph = build_graph(approval=approval)
# TODO: Kompiliere mit graph.compile(checkpointer=checkpointer).
