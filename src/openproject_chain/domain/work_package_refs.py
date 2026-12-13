"""Keep stable work-package references outside user-facing subjects."""

from __future__ import annotations

import re

_PREFIX_RE = re.compile(r"^\[(WP-\d+)\]\s*")
_MARKER_RE = re.compile(r"<!--\s*openproject-chain-ref:\s*(WP-\d+)\s*-->")


def clean_subject(subject: str) -> str:
    """Remove a legacy WP reference prefix from a work-package subject."""
    return _PREFIX_RE.sub("", subject.strip(), count=1)


def extract_ref(subject: str, description: str = "") -> str | None:
    """Read the stable reference from description metadata or a legacy subject."""
    marker = _MARKER_RE.search(description)
    if marker is not None:
        return marker.group(1)
    prefix = _PREFIX_RE.match(subject.strip())
    return prefix.group(1) if prefix is not None else None


def add_ref_marker(description: str, ref_id: str) -> str:
    """Append one hidden reference marker while preserving existing description text."""
    body = _MARKER_RE.sub("", description).rstrip()
    marker = f"<!-- openproject-chain-ref: {ref_id} -->"
    return f"{body}\n\n{marker}" if body else marker
