"""Entry point for executing one local participant file in a child process."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import Any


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

    if task_id == "2C":
        app = result.get("app")
        if app is None:
            raise ValueError("Kompiliere den Graphen als 'app' mit einem Checkpointer.")
        thread_id = os.environ["WORKSHOP_THREAD_ID"]
        config = {"configurable": {"thread_id": thread_id}}
        decision = os.environ.get("WORKSHOP_RESUME_DECISION")
        if decision is None:
            from workshop import initial_state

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
            },
        )
    elif "result" in result:
        value: Any = result["result"]
        if task_id == "2A":
            from langchain_core.runnables import RunnableSequence

            chain = result.get("chain")
            _event(
                "chain_structure",
                {
                    "is_lcel_sequence": isinstance(chain, RunnableSequence),
                    "step_count": len(chain.steps) if isinstance(chain, RunnableSequence) else 0,
                },
            )
        if task_id == "2B" and "app" in result:
            graph = result["app"].get_graph()
            decide = result.get("decide")
            if callable(decide):
                from langgraph.graph import END

                cases = [
                    decide({"valid": True, "revisions": 0}) == END,
                    decide({"valid": False, "revisions": 0}) == "revise",
                    decide({"valid": False, "revisions": 3}) == "revise",
                    decide({"valid": False, "revisions": 4}) == END,
                ]
                _event("routing_check", {"passed": all(cases), "cases": cases})
            _event(
                "graph_edges",
                [{"from": edge.source, "to": edge.target} for edge in graph.edges],
            )
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        _event("final_state", value)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback

        traceback.print_exc()
        sys.exit(1)
