"""Reference metadata survives removal of visible WP prefixes."""

from openproject_chain.domain.work_package_refs import (
    add_ref_marker,
    clean_subject,
    extract_ref,
)


def test_legacy_subject_and_hidden_marker_roundtrip() -> None:
    assert clean_subject("[WP-04] Literatur prüfen") == "Literatur prüfen"
    assert extract_ref("[WP-04] Literatur prüfen") == "WP-04"
    description = add_ref_marker("Bestehender Text", "WP-04")
    assert extract_ref("Literatur prüfen", description) == "WP-04"
    assert add_ref_marker(description, "WP-04") == description
