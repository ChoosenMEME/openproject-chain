"""Entry point for executing one local participant file in a child process."""

from __future__ import annotations

import hashlib
import operator
import os
import sys
from pathlib import Path
from typing import Annotated, Any, Literal, get_args, get_origin, get_type_hints


def _check_task1a(result: dict[str, Any]) -> dict[str, bool]:
    from langchain.agents import create_agent
    from langchain_core.tools import BaseTool

    days_tool = result.get("days_until")
    is_tool = isinstance(days_tool, BaseTool)
    has_desc = bool(isinstance(days_tool, BaseTool) and (days_tool.description or "").strip())
    agent = result.get("agent")
    used_create_agent = (
        result.get("create_agent") is create_agent
        and agent is not None
        and hasattr(agent, "invoke")
    )
    return {
        "days_until_is_tool": is_tool,
        "days_until_has_description": has_desc,
        "used_create_agent": used_create_agent,
    }


def _check_task1b(result: dict[str, Any]) -> dict[str, bool]:
    from langchain_core.prompts import ChatPromptTemplate
    from pydantic import BaseModel

    rec_cls = result.get("Recommendation")
    fields_valid = False
    if isinstance(rec_cls, type) and issubclass(rec_cls, BaseModel):
        hints = get_type_hints(rec_cls)
        rec_ok = hints.get("recommendation") is str
        prio_hint = hints.get("priority")
        prio_ok = get_origin(prio_hint) is Literal and set(get_args(prio_hint)) == {
            "hoch",
            "mittel",
            "niedrig",
        }
        scope_ok = hints.get("action_required") is bool
        fields_valid = rec_ok and prio_ok and scope_ok

    used_prompt = isinstance(result.get("prompt"), ChatPromptTemplate)
    return {
        "fields_valid": fields_valid,
        "used_chat_prompt_template": used_prompt,
    }


def _check_task2a(result: dict[str, Any]) -> tuple[dict[str, bool], list[dict[str, Any]]]:
    import networkx as nx

    plan_state = result.get("PlanState")
    has_add_reducer = False
    if isinstance(plan_state, type):
        hints = get_type_hints(plan_state, include_extras=True)
        history_hint = hints.get("history")
        has_add_reducer = get_origin(history_hint) is Annotated and operator.add in getattr(
            history_hint, "__metadata__", ()
        )

    app = result.get("app")
    edges_payload: list[dict[str, Any]] = []
    is_linear = False
    if app is not None and hasattr(app, "get_graph"):
        graph = app.get_graph()
        edges_payload = [
            {
                "from": edge.source,
                "to": edge.target,
                "conditional": bool(edge.conditional),
            }
            for edge in graph.edges
        ]
        digraph = nx.DiGraph()
        for edge in graph.edges:
            digraph.add_edge(edge.source, edge.target)
        is_linear = (
            nx.is_directed_acyclic_graph(digraph)
            and digraph.has_node("generate")
            and digraph.has_node("validate")
            and nx.has_path(digraph, "__start__", "generate")
            and nx.has_path(digraph, "generate", "validate")
            and nx.has_path(digraph, "validate", "__end__")
        )
    return {"has_add_reducer": has_add_reducer, "is_linear": is_linear}, edges_payload


def main() -> None:
    task_id = os.environ["WORKSHOP_TASK_ID"]
    source = Path(sys.argv[1]).resolve()
    workspace = Path(os.environ["WORKSHOP_WORKSPACE_DIR"]).resolve()
    if source.parent != workspace or source.name != f"task_{task_id.lower()}.py":
        raise ValueError("Nur die ausgewählte Aufgabendatei darf ausgeführt werden.")
    from workshop import _event  # imported after environment configuration

    code = source.read_bytes()
    _event("executed_code", {"hash": hashlib.sha256(code).hexdigest()})
    result: dict[str, Any] = {"__file__": str(source), "__name__": "__main__"}
    exec(compile(code, str(source), "exec"), result)

    if task_id == "1A":
        _event("task1a_check", _check_task1a(result))
    elif task_id == "1B":
        _event("task1b_check", _check_task1b(result))
    elif task_id == "2A":
        check_payload, edges_payload = _check_task2a(result)
        _event("task2a_check", check_payload)
        if edges_payload:
            _event("graph_edges", edges_payload)
    elif task_id == "2B" and "app" in result:
        graph = result["app"].get_graph()
        decide = result.get("decide")
        if callable(decide):
            from langgraph.graph import END

            cases = [
                decide({"valid": True, "revisions": 0}) == END,
                decide({"valid": False, "revisions": 2}) == END,
                decide({"valid": False, "revisions": 1}) == "revise",
            ]
            _event("routing_check", {"passed": all(cases), "cases": cases})
        _event(
            "graph_edges",
            [
                {
                    "from": edge.source,
                    "to": edge.target,
                    "conditional": bool(edge.conditional),
                }
                for edge in graph.edges
            ],
        )

    if task_id == "2C":
        app = result.get("app")
        if app is None or getattr(app, "checkpointer", None) is None:
            raise ValueError(
                "Kompiliere den Graphen als 'app' mit checkpointer=get_checkpointer()."
            )
        thread_id = os.environ["WORKSHOP_THREAD_ID"]
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 16}
        decision = os.environ.get("WORKSHOP_RESUME_DECISION")
        if decision is None:
            from workshop.simple import initial_state

            output = app.invoke(initial_state(), config=config)
        else:
            from langgraph.types import Command

            output = app.invoke(Command(resume=decision == "true"), config=config)
        _event("final_state", output)
        snapshot = app.get_state(config)
        _event(
            "checkpoint",
            {
                "thread_id": thread_id,
                "checkpoint_id": snapshot.config.get("configurable", {}).get("checkpoint_id"),
                "values": snapshot.values,
                "interrupts": [str(item) for task in snapshot.tasks for item in task.interrupts],
                "interrupt_payloads": [
                    getattr(item, "value", item)
                    for task in snapshot.tasks
                    for item in task.interrupts
                ],
            },
        )
    elif "result" in result:
        value: Any = result["result"]
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        _event("final_state", value)


def _extract_leaf_exceptions(exc: BaseException) -> list[BaseException]:
    """Flatten BaseExceptionGroup trees into their leaf exceptions."""
    if isinstance(exc, BaseExceptionGroup):
        leaves: list[BaseException] = []
        for sub in exc.exceptions:
            leaves.extend(_extract_leaf_exceptions(sub))
        return leaves or [exc]
    return [exc]


def _format_exception_summary(exc: BaseException) -> str:
    """Return a concise single-line summary even for nested ExceptionGroups."""
    leaves = _extract_leaf_exceptions(exc)
    parts: list[str] = []
    for leaf in leaves:
        text = str(leaf).strip()
        parts.append(f"{type(leaf).__name__}: {text}" if text else type(leaf).__name__)
    return "; ".join(dict.fromkeys(parts))


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:
        import traceback

        traceback.print_exc()
        summary = _format_exception_summary(exc)
        print(f"ERROR_SUMMARY: {summary}", file=sys.stderr, flush=True)
        try:
            import workshop

            workshop._event("error", {"type": type(exc).__name__, "message": summary})
        except Exception:
            pass
        sys.exit(1)
