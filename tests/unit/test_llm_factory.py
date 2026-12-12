"""Unit tests for configurable LLM client factory."""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_openai import ChatOpenAI
from openai import OpenAI
from pydantic import BaseModel

from openproject_chain.clients.llm_factory import (
    create_chat_model,
    create_openai_client,
    create_structured_chat_model,
)
from openproject_chain.config import ClientSettings


class _DummySchema(BaseModel):
    answer: str


def test_llm_factory_creates_clients(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LLM_API_KEY", "sk-test-123")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.com/v1")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.1")

    settings = ClientSettings()

    raw_client = create_openai_client(settings)
    assert isinstance(raw_client, OpenAI)
    assert str(raw_client.base_url).rstrip("/") == "https://llm.example.com/v1"

    chat = create_chat_model(settings)
    assert isinstance(chat, ChatOpenAI)
    assert chat.model_name == "gpt-4o-mini"
    assert chat.temperature == 0.1

    structured = create_structured_chat_model(settings, _DummySchema, temperature=0.0)
    assert hasattr(structured, "invoke")


def test_llm_factory_missing_api_key_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LLM_API_KEY", "your_llm_api_key")
    settings = ClientSettings()

    with pytest.raises(ValueError, match="LLM_API_KEY"):
        create_openai_client(settings)
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        create_chat_model(settings)
