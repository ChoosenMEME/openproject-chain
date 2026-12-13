"""UI tests for live polls: instructor management, presentation mode, client pages, design rules."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from openproject_chain.client_web.app import create_client_app
from openproject_chain.client_web.session_store import WorkshopServerClient
from openproject_chain.config import ClientSettings
from tests.unit.test_client_web import _FakeWorkflowRunner, _ok_checker
from tests.unit.test_polls import MULTI, SCALE, SINGLE, TEXT, Env

_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_EXAMPLE = Path(__file__).resolve().parents[2] / "scripts" / "examples" / "polls.example.json"


def _login_ui(env: Env) -> TestClient:
    tc = TestClient(env.app)
    res = tc.post(
        "/instructor/login",
        data={"username": "instructor", "password": "pw"},
        follow_redirects=False,
    )
    assert res.status_code == 303
    return tc


def _form(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "title": "Frage 1",
        "question": "Was nun?",
        "poll_type": "single_choice",
        "options": "Ja\nNein\n\n",
        "scale_min": 1,
        "scale_max": 5,
        "max_length": 200,
    }
    data.update(overrides)
    return data


# ---- instructor management -------------------------------------------------------------


def test_instructor_pages_require_login(tmp_path: Path) -> None:
    env = Env(tmp_path)
    anon = TestClient(env.app)
    for path in ("/instructor/polls", "/instructor/polls/1/present"):
        res = anon.get(path, follow_redirects=False)
        assert res.status_code == 303
        assert res.headers["location"] == "/instructor/login"
    assert anon.post("/instructor/polls", data=_form(), follow_redirects=False).status_code == 303
    assert anon.get("/instructor/polls/table").status_code == 401
    assert anon.get("/instructor/polls/1/present/fragment").status_code == 401


def test_create_validate_and_manage_polls_via_ui(tmp_path: Path) -> None:
    env = Env(tmp_path)
    ui = _login_ui(env)

    page = ui.get("/instructor/polls")
    assert page.status_code == 200
    assert "Neue Frage anlegen" in page.text
    assert "Noch keine Fragen vorhanden" in page.text

    created = ui.post("/instructor/polls", data=_form(anonymous="1"), follow_redirects=True)
    assert created.status_code == 200
    assert "als Entwurf angelegt" in created.text
    poll = env.service.repo.list_polls()[0]
    assert poll.options == ["Ja", "Nein"]
    assert poll.anonymous is True

    # validation error keeps the input and shows the message
    bad = ui.post("/instructor/polls", data=_form(title="Mein Titel", options="nur eins"))
    assert bad.status_code == 422
    assert "Eingabe ungültig" in bad.text
    assert 'value="Mein Titel"' in bad.text

    # scale + open text creation
    ui.post(
        "/instructor/polls",
        data=_form(poll_type="scale", scale_min_label="schlecht", scale_max_label="gut"),
    )
    ui.post("/instructor/polls", data=_form(poll_type="open_text", max_length=50))
    kinds = [p.poll_type for p in env.service.repo.list_polls()]
    assert kinds == ["single_choice", "scale", "open_text"]
    assert env.service.repo.list_polls()[1].scale is not None

    # start / close / toggle results / reset / delete
    pid = poll.id
    ui.post(f"/instructor/polls/{pid}/open")
    assert env.service.repo.get(pid).status == "open"
    ui.post(f"/instructor/polls/{pid}/toggle-results", data={"visible": "true"})
    assert env.service.repo.get(pid).show_results_to_clients is True
    ui.post(f"/instructor/polls/{pid}/close")
    assert env.service.repo.get(pid).status == "closed"
    ui.post(f"/instructor/polls/{pid}/reset")
    assert env.service.repo.get(pid).status == "draft"
    res = ui.post(f"/instructor/polls/{pid}/delete", follow_redirects=True)
    assert "wurde gelöscht" in res.text
    assert len(env.service.repo.list_polls()) == 2
    missing = ui.post("/instructor/polls/999/open", follow_redirects=True)
    assert "nicht gefunden" in missing.text
    assert ui.post(f"/instructor/polls/{pid + 1}/unknown").status_code == 404

    table = ui.get("/instructor/polls/table")
    assert table.status_code == 200
    assert "Zurücksetzen" in table.text
    assert 'data-confirm="' in table.text
    assert "export?format=csv" in table.text


def test_import_upload_via_ui(tmp_path: Path) -> None:
    env = Env(tmp_path)
    ui = _login_ui(env)
    ok = ui.post(
        "/instructor/polls/import",
        files={"file": ("polls.json", _EXAMPLE.read_bytes(), "application/json")},
        follow_redirects=True,
    )
    assert "4 Frage(n) als Entwurf importiert" in ok.text
    assert len(env.service.repo.list_polls()) == 4

    bad = ui.post(
        "/instructor/polls/import",
        files={"file": ("x.json", io.BytesIO(b"{kaputt"), "application/json")},
        follow_redirects=True,
    )
    assert "Import fehlgeschlagen" in bad.text
    big = ui.post(
        "/instructor/polls/import",
        files={"file": ("big.json", b" " * (600 * 1024), "application/json")},
        follow_redirects=True,
    )
    assert "größer als 512 KB" in big.text
    assert len(env.service.repo.list_polls()) == 4


# ---- presentation mode -----------------------------------------------------------------


def test_present_mode_choice_bars_counter_and_navigation(tmp_path: Path) -> None:
    env = Env(tmp_path)
    ui = _login_ui(env)
    first = env.create(SINGLE, show_results_to_clients=True)
    second = env.create(TEXT, anonymous=True, show_results_to_clients=True)
    env.open(first)
    ada, _bob = env.participant("Ada"), env.participant("Bob")
    env.answer(ada, first, 0)

    page = ui.get(f"/instructor/polls/{first}/present")
    assert page.status_code == 200
    html = page.text
    assert "ds-sidebar" not in html
    assert "ds-present-question" in html
    assert "1 / 2" in html  # X / Y abgegeben
    assert "abgegeben" in html
    assert 'sse-connect="/api/v1/instructor/polls/events"' in html
    assert "poll-results" not in html
    assert 'class="ds-poll-fill" style="--value: 100.0"' in html
    assert "100,0 %" in html
    assert "tabular" not in html  # styling lives in design.css, not inline
    assert f"/instructor/polls/{second}/present" in html  # next question
    assert "data-present-next" in html
    assert "data-present-prev" not in html or "disabled" in html
    assert "Ergebnisse ausblenden" in html

    nxt = ui.get(f"/instructor/polls/{second}/present").text
    assert "data-present-prev" in nxt
    assert f"/instructor/polls/{first}/present" in nxt

    # hide results -> placeholder, redirect stays in presentation mode
    res = ui.post(
        f"/instructor/polls/{first}/toggle-results",
        data={"visible": "false", "next": f"/instructor/polls/{first}/present"},
        follow_redirects=False,
    )
    assert res.headers["location"] == f"/instructor/polls/{first}/present"
    hidden = ui.get(f"/instructor/polls/{first}/present/fragment")
    assert "ausgeblendet" in hidden.text
    assert "ds-poll-fill" not in hidden.text
    assert 'hx-swap-oob="true"' in hidden.text
    assert "Ergebnisse einblenden" in ui.get(f"/instructor/polls/{first}/present").text

    # open redirect protection
    evil = ui.post(
        f"/instructor/polls/{first}/open",
        data={"next": "https://evil.example/x"},
        follow_redirects=False,
    )
    assert evil.headers["location"].startswith("/instructor/polls?flash=")
    assert ui.get("/instructor/polls/999/present", follow_redirects=False).status_code == 303
    assert ui.get("/instructor/polls/999/present/fragment").status_code == 404


def test_present_mode_scale_average_and_text_cards(tmp_path: Path) -> None:
    env = Env(tmp_path)
    ui = _login_ui(env)
    scale = env.create(SCALE, show_results_to_clients=True)
    anon_text = env.create(TEXT, anonymous=True, show_results_to_clients=True)
    named_text = env.create(TEXT, anonymous=False, show_results_to_clients=True)
    for pid in (scale, anon_text, named_text):
        env.open(pid)
    users = [env.participant("Ada Lovelace"), env.participant("Bob Builder")]
    env.answer(users[0], scale, 5)
    env.answer(users[1], scale, 2)
    env.answer(users[0], anon_text, "Geheim")
    env.answer(users[0], named_text, "Offen")

    scale_html = ui.get(f"/instructor/polls/{scale}/present").text
    assert "Durchschnitt: 3,50" in scale_html
    assert "50,0 %" in scale_html

    anon_html = ui.get(f"/instructor/polls/{anon_text}/present").text
    assert "ds-grid" in anon_html and "ds-card" in anon_html
    assert "Geheim" in anon_html
    assert "Ada Lovelace" not in anon_html
    assert "Ada Lovelace" not in ui.get(f"/instructor/polls/{anon_text}/present/fragment").text

    named_html = ui.get(f"/instructor/polls/{named_text}/present").text
    assert "Offen" in named_html and "Ada Lovelace" in named_html


def test_present_draft_shows_start_hint(tmp_path: Path) -> None:
    env = Env(tmp_path)
    ui = _login_ui(env)
    pid = env.create(MULTI)
    html = ui.get(f"/instructor/polls/{pid}/present").text
    assert "noch nicht gestartet" in html
    assert "Starten" in html


# ---- client web interface --------------------------------------------------------------


def _client_env(tmp_path: Path) -> tuple[Env, TestClient]:
    env = Env(tmp_path)
    env.db.create_participant(
        display_name="Ada Lovelace", project_id=1001, project_name="Workshop Ada"
    )
    settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        data_dir=tmp_path / "client_data",
    )
    srv = WorkshopServerClient("http://workshop.test", transport=httpx.ASGITransport(app=env.app))
    app = create_client_app(
        settings,
        server_client=srv,
        workflow_runner=_FakeWorkflowRunner(),
        access_checker=_ok_checker,
    )
    tc = TestClient(app)
    res = tc.post(
        "/login",
        data={"display_name": "Ada Lovelace", "openproject_api_key": "secret"},
        follow_redirects=True,
    )
    assert res.status_code == 200
    return env, tc


def test_client_polls_page_badge_and_empty_state(tmp_path: Path) -> None:
    env, tc = _client_env(tmp_path)
    dash = tc.get("/dashboard").text
    assert 'href="/polls"' in dash
    assert 'id="poll-badge"' in dash
    assert 'hx-get="/polls/badge"' in dash
    assert 'sse-connect="/events/stream"' in dash
    assert "/static/vendor/htmx.min.js" in dash

    page = tc.get("/polls")
    assert page.status_code == 200
    assert "Keine aktive Umfrage" in page.text
    assert "hidden" in tc.get("/polls/badge").text

    first = env.create(SINGLE)
    env.create(TEXT)
    env.open(first)
    badge = tc.get("/polls/badge").text
    assert ">1</span>" in badge
    assert "1 offene, unbeantwortete Umfrage" in badge
    assert "load," not in badge  # no reload loop

    env.service.repo.set_status(env.create(MULTI), "open")
    assert ">2</span>" in tc.get("/polls/badge").text


def test_client_forms_for_all_four_types(tmp_path: Path) -> None:
    env, tc = _client_env(tmp_path)
    ids = [env.create(p) for p in (SINGLE, MULTI, SCALE, TEXT)]
    for pid in ids:
        env.open(pid)
    html = tc.get("/polls/fragment").text
    assert html.count("data-poll-answer-form") == 4
    assert 'type="radio" name="choice"' in html
    assert 'type="checkbox" name="choices"' in html
    assert 'type="radio" name="scale"' in html
    assert '<textarea id="poll-text-' in html
    assert html.count("<fieldset") == 3
    assert html.count("<legend>") == 3
    assert 'for="poll-text-' in html
    assert 'maxlength="20"' in html
    assert _HEX.search(html) is None


def test_client_answer_flow_update_and_validation_errors(tmp_path: Path) -> None:
    env, tc = _client_env(tmp_path)
    single = env.create(SINGLE)
    multi = env.create(MULTI)
    text = env.create(TEXT)
    for pid in (single, multi, text):
        env.open(pid)
    hx = {"HX-Request": "true"}

    ok = tc.post(
        f"/polls/{single}/answer", data={"poll_type": "single_choice", "choice": "1"}, headers=hx
    )
    assert ok.status_code == 200
    assert "Antwort gespeichert" in ok.text
    assert "Beantwortet" in ok.text
    assert "Antwort ändern" in ok.text
    assert ok.headers["hx-trigger"] == "poll-answered"
    assert re.search(r'value="1" required\s+checked', ok.text)

    change = tc.post(
        f"/polls/{single}/answer", data={"poll_type": "single_choice", "choice": "2"}, headers=hx
    )
    assert re.search(r'value="2" required\s+checked', change.text)
    assert env.service.repo.aggregate(single).answered_count == 1

    multi_ok = tc.post(
        f"/polls/{multi}/answer",
        data={"poll_type": "multiple_choice", "choices": ["0", "2"]},
        headers=hx,
    )
    assert "Antwort gespeichert" in multi_ok.text
    multi_empty = tc.post(
        f"/polls/{multi}/answer", data={"poll_type": "multiple_choice"}, headers=hx
    )
    assert 'role="alert"' in multi_empty.text
    assert "mindestens eine Option" in multi_empty.text

    too_long = tc.post(
        f"/polls/{text}/answer", data={"poll_type": "open_text", "text": "x" * 21}, headers=hx
    )
    assert "Eingabe ungültig" in too_long.text
    assert "x" * 21 in too_long.text  # input is preserved
    assert 'aria-invalid="true"' in too_long.text

    # without HTMX the form falls back to a redirect
    plain = tc.post(
        f"/polls/{single}/answer",
        data={"poll_type": "single_choice", "choice": "0"},
        follow_redirects=False,
    )
    assert plain.status_code == 303
    assert plain.headers["location"] == "/polls"
    # only the unanswered text poll remains in the badge
    assert ">1</span>" in tc.get("/polls/badge").text


def test_client_closed_poll_blocks_answers_and_shows_released_results(tmp_path: Path) -> None:
    env, tc = _client_env(tmp_path)
    pid = env.create(SINGLE, show_results_to_clients=True)
    env.open(pid)
    hx = {"HX-Request": "true"}
    tc.post(f"/polls/{pid}/answer", data={"poll_type": "single_choice", "choice": "0"}, headers=hx)

    live = tc.get("/polls/fragment").text
    assert "Ergebnisse" in live
    assert "ds-poll-fill" in live
    assert 'hx-trigger="sse:poll_results_updated"' in live

    env.instructor.post(f"/api/v1/instructor/polls/{pid}/close")
    closed = tc.get("/polls/fragment").text
    assert "Geschlossen" in closed
    assert "data-poll-answer-form" not in closed
    assert "ds-poll-fill" in closed

    blocked = tc.post(
        f"/polls/{pid}/answer", data={"poll_type": "single_choice", "choice": "1"}, headers=hx
    )
    assert "nicht geöffnet" in blocked.text
    assert env.service.repo.get_answer(pid, 1) == 0

    results = tc.get(f"/polls/{pid}/results")
    assert results.status_code == 200
    assert "100,0 %" in results.text

    env.instructor.patch(f"/api/v1/instructor/polls/{pid}", json={"show_results_to_clients": False})
    assert tc.get(f"/polls/{pid}/results").text.strip() == ""
    assert "Keine aktive Umfrage" in tc.get("/polls/fragment").text


def test_client_poll_pages_need_session_and_forward_poll_events(tmp_path: Path) -> None:
    env = Env(tmp_path)
    settings = ClientSettings(
        _env_file=None,  # type: ignore[call-arg]
        workshop_server_url="http://workshop.test",
        data_dir=tmp_path / "anon_client",
    )
    srv = WorkshopServerClient("http://workshop.test", transport=httpx.ASGITransport(app=env.app))
    anon = TestClient(create_client_app(settings, server_client=srv))
    assert anon.get("/polls", follow_redirects=False).status_code == 303
    assert anon.get("/polls/fragment").status_code == 401
    assert anon.get("/polls/1/results").status_code == 401
    assert anon.post("/polls/1/answer", data={}, follow_redirects=False).status_code == 303
    assert "hidden" in anon.get("/polls/badge").text


# ---- design system ---------------------------------------------------------------------


def test_poll_templates_and_css_follow_design_system() -> None:
    root = Path(__file__).resolve().parents[2]
    templates = root / "src" / "openproject_chain" / "ui" / "templates"
    poll_files = [
        *templates.glob("partials/poll_*.html"),
        templates / "client" / "polls.html",
        templates / "instructor" / "polls.html",
        templates / "instructor" / "poll_present.html",
    ]
    assert len(poll_files) >= 10
    for file in poll_files:
        text = file.read_text(encoding="utf-8")
        assert _HEX.search(text) is None, file
        for attr in re.findall(r'style="([^"]*)"', text):
            assert attr.startswith("--value:"), f"{file}: only data-driven --value allowed"
        assert "unpkg" not in text.lower()
        assert "jsdelivr" not in text.lower()

    css = (root / "design" / "design.css").read_text(encoding="utf-8")
    poll_css = css[css.index("v1.2 — Umfragen") :]
    assert _HEX.search(poll_css) is None
    assert "var(--accent)" in poll_css and "var(--accent-soft)" in poll_css
    assert "tabular-nums" in poll_css
    assert (root / "src/openproject_chain/ui/static/design.css").read_bytes() == (
        root / "design" / "design.css"
    ).read_bytes()
    assert (root / "src/openproject_chain/ui/static/vendor/htmx.min.js").is_file()


def test_example_file_is_valid_json_with_all_types() -> None:
    data = json.loads(_EXAMPLE.read_text(encoding="utf-8"))
    assert {p["poll_type"] for p in data["polls"]} == {
        "single_choice",
        "multiple_choice",
        "scale",
        "open_text",
    }
