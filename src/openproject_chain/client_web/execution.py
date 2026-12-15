"""Local subprocess lifecycle and code-version-aware task results."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openproject_chain.client_web.workspace import ParticipantWorkspace
from openproject_chain.config import ClientSettings
from openproject_chain.schemas.api import ClientBootstrapResponse, TaskId


@dataclass
class TaskExecution:
    task_id: TaskId
    code_hash: str
    status: str = "running"
    stdout: str = ""
    stderr: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    duration_sec: float = 0.0
    stale: bool = False
    reset_stale: bool = False


class TaskExecutor:
    def __init__(self, settings: ClientSettings, workspace: ParticipantWorkspace) -> None:
        self.settings = settings
        self.workspace = workspace
        self._running: dict[TaskId, asyncio.subprocess.Process] = {}
        self._active: set[TaskId] = set()
        self._stopping: set[TaskId] = set()
        self._results: dict[TaskId, TaskExecution] = {}

    def latest(self, task_id: TaskId) -> TaskExecution | None:
        result = self._results.get(task_id)
        if result is None:
            path = self.settings.data_dir / f"task_{task_id.lower()}_latest.json"
            if path.exists():
                result = TaskExecution(**json.loads(path.read_text(encoding="utf-8")))
                self._results[task_id] = result
        if result is not None:
            result.stale = result.reset_stale or (
                result.code_hash != self.workspace.read(task_id)[1]
            )
        return result

    def mark_stale_due_to_reset(self, task_id: TaskId) -> None:
        """Mark the latest execution for a task as stale after a project reset."""
        result = self.latest(task_id)
        if result is not None:
            result.reset_stale = True
            result.stale = True
            self.save(result)

    def is_running(self, task_id: TaskId) -> bool:
        return task_id in self._active

    def save(self, result: TaskExecution) -> None:
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self._results[result.task_id] = result
        (self.settings.data_dir / f"task_{result.task_id.lower()}_latest.json").write_text(
            json.dumps(result.__dict__, ensure_ascii=False, default=str), encoding="utf-8"
        )

    async def stop(self, task_id: TaskId) -> bool:
        process = self._running.get(task_id)
        if process is None or process.returncode is not None:
            return False
        self._stopping.add(task_id)
        process.terminate()
        return True

    async def run(
        self,
        task_id: TaskId,
        bootstrap: ClientBootstrapResponse,
        openproject_api_key: str,
        *,
        timeout_sec: float | None = None,
        thread_id: str | None = None,
        resume_decision: bool | None = None,
    ) -> TaskExecution:
        if task_id in self._active:
            raise RuntimeError("Diese Aufgabe wird bereits ausgeführt.")
        effective_timeout = self.settings.task_timeout_sec if timeout_sec is None else timeout_sec
        _code, code_hash, _mtime = self.workspace.read(task_id)
        result = TaskExecution(task_id=task_id, code_hash=code_hash)
        self._results[task_id] = result
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self._active.add(task_id)
        start = time.perf_counter()
        event_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix=f"task-{task_id.lower()}-",
                suffix=".jsonl",
                dir=self.settings.data_dir,
                delete=False,
            ) as event_file:
                event_path = Path(event_file.name)
            env = os.environ.copy()
            env.update(
                {
                    "WORKSHOP_TASK_ID": task_id,
                    "WORKSHOP_WORKSPACE_DIR": str(self.workspace.path.resolve()),
                    "WORKSHOP_EVENT_FILE": str(event_path),
                    "WORKSHOP_PROJECT_ID": str(bootstrap.openproject.project_id),
                    "WORKSHOP_OPENPROJECT_BASE_URL": bootstrap.openproject.base_url,
                    "WORKSHOP_MCP_URL": bootstrap.openproject.mcp_url,
                    "WORKSHOP_MCP_TRANSPORT": bootstrap.openproject.mcp_transport,
                    "WORKSHOP_OPENPROJECT_API_KEY": openproject_api_key,
                    "WORKSHOP_LLM_API_KEY": self.settings.llm_api_key,
                    "WORKSHOP_LLM_BASE_URL": self.settings.llm_base_url,
                    "WORKSHOP_LLM_MODEL": self.settings.llm_model,
                    "WORKSHOP_LLM_TEMPERATURE": str(self.settings.llm_temperature),
                    "WORKSHOP_LLM_STRUCTURED_OUTPUT_METHOD": (
                        self.settings.llm_structured_output_method
                    ),
                    "WORKSHOP_SCENARIO_DATE": bootstrap.scenario.current_date.isoformat(),
                    "WORKSHOP_REMAINING_WORKDAYS": str(bootstrap.scenario.remaining_workdays),
                    "WORKSHOP_HOURS_PER_WORKDAY": str(bootstrap.scenario.hours_per_workday),
                    "WORKSHOP_CHECKPOINT_PATH": str(self.settings.checkpoints_db_path.resolve()),
                    "WORKSHOP_SIDE_EFFECTS_PATH": str(self.settings.side_effects_db_path.resolve()),
                    "WORKSHOP_ALLOW_APPLY": (
                        "true" if task_id == "2C" and resume_decision is True else "false"
                    ),
                }
            )
            if thread_id is not None:
                env["WORKSHOP_THREAD_ID"] = thread_id
            if resume_decision is not None:
                env["WORKSHOP_RESUME_DECISION"] = str(resume_decision).lower()
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "openproject_chain.client_web.worker",
                str(self.workspace.file(task_id).resolve()),
                cwd=str(Path.cwd()),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._running[task_id] = process
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(), timeout=effective_timeout
                )
            except TimeoutError:
                process.kill()
                stdout, stderr = await process.communicate()
                result.status = "timeout"
            result.stdout = stdout.decode("utf-8", errors="replace")[-30_000:]
            result.stderr = stderr.decode("utf-8", errors="replace")[-30_000:]
            for secret in (openproject_api_key, self.settings.llm_api_key):
                if secret:
                    result.stdout = result.stdout.replace(secret, "[geschützt]")
                    result.stderr = result.stderr.replace(secret, "[geschützt]")
            if event_path.exists():
                for line in event_path.read_text(encoding="utf-8").splitlines():
                    try:
                        for secret in (openproject_api_key, self.settings.llm_api_key):
                            if secret:
                                line = line.replace(secret, "[geschützt]")
                        result.events.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            executed = next(
                (
                    event.get("data", {}).get("hash")
                    for event in result.events
                    if event.get("kind") == "executed_code"
                ),
                None,
            )
            if isinstance(executed, str):
                result.code_hash = executed
            if result.status == "running":
                if task_id in self._stopping:
                    result.status = "aborted"
                else:
                    result.status = "completed" if process.returncode == 0 else "error"
            result.stale = result.code_hash != self.workspace.read(task_id)[1]
            result.duration_sec = round(time.perf_counter() - start, 3)
            self.save(result)
            return result
        finally:
            result.duration_sec = round(time.perf_counter() - start, 3)
            self._running.pop(task_id, None)
            self._active.discard(task_id)
            self._stopping.discard(task_id)
            if event_path is not None:
                event_path.unlink(missing_ok=True)
