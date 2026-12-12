"""Configurable OpenAI-compatible LLM client factory for Tasks 1A through 2C."""

from __future__ import annotations

from typing import Any, Literal, cast

from langchain_core.runnables import Runnable
from langchain_openai import ChatOpenAI
from openai import OpenAI
from pydantic import BaseModel, SecretStr

from openproject_chain.config import ClientSettings


def _require_llm_api_key(settings: ClientSettings) -> str:
    api_key = settings.llm_api_key.strip()
    if not api_key or api_key == "your_llm_api_key":
        raise ValueError("LLM_API_KEY is not configured. Set a valid API key in .env.client.")
    return api_key


def create_openai_client(settings: ClientSettings) -> OpenAI:
    """Create a raw OpenAI SDK client for Task 1A (without LangChain)."""
    api_key = _require_llm_api_key(settings)
    return OpenAI(
        api_key=api_key,
        base_url=settings.llm_base_url,
    )


def create_chat_model(
    settings: ClientSettings,
    *,
    temperature: float | None = None,
) -> ChatOpenAI:
    """Create a LangChain ChatOpenAI instance using ClientSettings."""
    api_key = _require_llm_api_key(settings)
    effective_temp = settings.llm_temperature if temperature is None else temperature
    return ChatOpenAI(
        model=settings.llm_model,
        api_key=SecretStr(api_key),
        base_url=settings.llm_base_url,
        temperature=effective_temp,
    )


def create_structured_chat_model(
    settings: ClientSettings,
    schema: type[BaseModel],
    *,
    temperature: float | None = None,
) -> Runnable[Any, Any]:
    """Create a ChatOpenAI runnable bound to a Pydantic structured output schema."""
    chat_model = create_chat_model(settings, temperature=temperature)
    method = cast(
        Literal["function_calling", "json_mode", "json_schema"],
        settings.llm_structured_output_method,
    )
    return chat_model.with_structured_output(
        schema,
        method=method,
    )
