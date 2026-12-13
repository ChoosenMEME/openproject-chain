"""Automated design-system compliance checks against DESIGN.md and design.css."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from openproject_chain.client_web.app import create_client_app
from openproject_chain.config import ClientSettings, ServerSettings
from openproject_chain.server.app import create_server_app
from openproject_chain.server.database import ServerDatabase
from openproject_chain.server.security import hash_password
from tests.unit.test_server_api import _FakeProvisioner

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "src" / "openproject_chain" / "ui" / "templates"

_STYLE_BLOCK_RE = re.compile(r"<style[^>]*>(.*?)</style>", re.DOTALL | re.IGNORECASE)
_STYLE_ATTR_RE = re.compile(r'style\s*=\s*"([^"]*)"', re.IGNORECASE)
_HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_FORBIDDEN_FRAMEWORKS = (
    "tailwind",
    "bootstrap.min",
    "bootstrap.css",
    "bootstrap.js",
    "fonts.googleapis.com",
    "unpkg.com",
    "jsdelivr",
)


def test_all_templates_conform_to_design_system() -> None:
    html_files = list(TEMPLATES_DIR.rglob("*.html"))
    assert len(html_files) >= 10

    for html_file in html_files:
        text = html_file.read_text(encoding="utf-8")
        lower = text.lower()

        # No competing CSS frameworks or external CDNs
        for forbidden in _FORBIDDEN_FRAMEWORKS:
            assert forbidden not in lower, f"{html_file} references forbidden {forbidden!r}"

        # No emojis as functional icons
        assert not _EMOJI_RE.search(text), f"{html_file} contains Unicode emoji characters"

        # No inline hex color values inside <style> blocks or style="..." attributes
        for style_block in _STYLE_BLOCK_RE.findall(text):
            assert not _HEX_COLOR_RE.search(style_block), (
                f"{html_file} <style> contains hardcoded hex color"
            )
        for style_attr in _STYLE_ATTR_RE.findall(text):
            assert not _HEX_COLOR_RE.search(style_attr), (
                f"{html_file} style attribute contains hardcoded hex color"
            )


def test_static_design_css_served_identically_by_server_and_client(tmp_path: Path) -> None:
    master_css = (REPO_ROOT / "design" / "design.css").read_bytes()

    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        data_dir=tmp_path,
    )
    server_app = create_server_app(
        server_settings,
        database=ServerDatabase(server_settings.server_db_path),
        provisioner=_FakeProvisioner(),
    )
    client_app = create_client_app(
        ClientSettings(_env_file=None, data_dir=tmp_path / "client")  # type: ignore[call-arg]
    )

    for app in (server_app, client_app):
        tc = TestClient(app)
        res = tc.get("/static/design.css")
        assert res.status_code == 200
        assert res.content == master_css
        assert tc.get("/static/app.js").status_code == 200


def test_rendered_auth_pages_use_design_css_once_and_accessible_labels(tmp_path: Path) -> None:
    server_settings = ServerSettings(
        _env_file=None,  # type: ignore[call-arg]
        instructor_password_hash=hash_password("pw", iterations=1_000),
        session_secret_key="sec",
        data_dir=tmp_path,
    )
    server_client = TestClient(
        create_server_app(
            server_settings,
            database=ServerDatabase(server_settings.server_db_path),
            provisioner=_FakeProvisioner(),
        )
    )
    login_html = server_client.get("/instructor/login").text
    assert login_html.count('/static/design.css"') == 1
    assert 'data-theme="light"' in login_html
    assert 'label for="username"' in login_html
    assert 'label for="password"' in login_html
    assert 'class="ds-icon"' in login_html


def test_client_login_and_settings_templates_have_zero_inline_styles() -> None:
    for rel in ("client/login.html", "client/settings.html"):
        text = (TEMPLATES_DIR / rel).read_text(encoding="utf-8")
        assert 'style="' not in text, f"{rel} must not use inline style attributes"
        if rel == "client/settings.html":
            assert 'type="password"' in text
        assert 'class="ds-input"' in text


def test_package_relative_ui_assets_load_from_arbitrary_cwd(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    app = create_client_app(
        ClientSettings(_env_file=None, data_dir=tmp_path / "c")  # type: ignore[call-arg]
    )
    tc = TestClient(app)
    assert tc.get("/").status_code == 200
    assert tc.get("/static/design.css").status_code == 200
