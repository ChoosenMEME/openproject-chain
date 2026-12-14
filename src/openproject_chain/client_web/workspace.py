"""Persistent local participant files, separate from packaged starter resources."""

from __future__ import annotations

import hashlib
from importlib import resources
from pathlib import Path

from openproject_chain.schemas.api import TASK_IDS, TaskId


def task_filename(task_id: TaskId) -> str:
    if task_id not in TASK_IDS:
        raise ValueError(f"Unknown task: {task_id}")
    return f"task_{task_id.lower()}.py"


class ParticipantWorkspace:
    def __init__(self, path: Path) -> None:
        self.path = path

    def starter(self, task_id: TaskId) -> str:
        return (
            resources.files("openproject_chain")
            .joinpath("starters", task_filename(task_id))
            .read_text(encoding="utf-8")
        )

    def file(self, task_id: TaskId) -> Path:
        return self.path / task_filename(task_id)

    def initialize(self) -> None:
        self.path.mkdir(parents=True, exist_ok=True)
        for task_id in TASK_IDS:
            path = self.file(task_id)
            try:
                with path.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(self.starter(task_id))
            except FileExistsError:
                pass

    def read(self, task_id: TaskId) -> tuple[str, str, float]:
        path = self.file(task_id)
        data = path.read_bytes()
        return data.decode("utf-8"), hashlib.sha256(data).hexdigest(), path.stat().st_mtime

    def reset(self, task_id: TaskId) -> None:
        """Called only after the web route has received explicit confirmation."""
        self.file(task_id).write_text(self.starter(task_id), encoding="utf-8", newline="\n")
