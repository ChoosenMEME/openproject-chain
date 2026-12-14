"""Local participant files survive startup and reset only when requested."""

from __future__ import annotations

from pathlib import Path

from openproject_chain.client_web.workspace import ParticipantWorkspace
from openproject_chain.schemas.api import TASK_IDS


def test_workspace_initialization_preserves_edits_and_reset(tmp_path: Path) -> None:
    workspace = ParticipantWorkspace(tmp_path / "workspace")
    workspace.initialize()
    assert {path.name for path in workspace.path.glob("*.py")} == {
        f"task_{task_id.lower()}.py" for task_id in TASK_IDS
    }
    path = workspace.file("1B")
    first_code, first_hash, first_mtime = workspace.read("1B")
    assert "with_structured_output" in first_code
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write("print('mine')\n")
    workspace.initialize()
    code, changed_hash, _ = workspace.read("1B")
    assert code == "print('mine')\n"
    assert changed_hash != first_hash
    workspace.reset("1B")
    assert workspace.read("1B")[0] == first_code
    assert first_mtime > 0
