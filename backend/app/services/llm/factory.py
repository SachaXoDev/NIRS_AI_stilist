from __future__ import annotations

import json

from app.config import Settings
from app.services.llm.base import LLMClient
from app.services.llm.fallback import FallbackLLM
from app.services.llm.mock import MockLLM
from app.services.llm.openai_compat import OpenAICompatLLM


def _extra_body(raw: str) -> dict:
    if not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"LLM_EXTRA_BODY должен быть JSON-объектом: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("LLM_EXTRA_BODY должен быть JSON-объектом")
    return value


def _build_fallback(settings: Settings) -> LLMClient | None:
    if not settings.llm_fallback_model.strip() or not settings.llm_fallback_base_url.strip():
        return None
    return OpenAICompatLLM(
        base_url=settings.llm_fallback_base_url,
        api_key=settings.llm_fallback_api_key,
        model=settings.llm_fallback_model,
        timeout_s=settings.llm_fallback_timeout_s,
        json_mode=settings.llm_json_mode,
        outfit_schema=settings.llm_fallback_outfit_schema,
        extra_body=_extra_body(settings.llm_fallback_extra_body),
    )


def build_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider == "openai":
        primary = OpenAICompatLLM(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            timeout_s=settings.llm_timeout_s,
            json_mode=settings.llm_json_mode,
            outfit_schema=settings.llm_outfit_schema,
            extra_body=_extra_body(settings.llm_extra_body),
        )
        fallback = _build_fallback(settings)
        return FallbackLLM(primary, fallback) if fallback is not None else primary
    return MockLLM(stream_delay_s=settings.mock_stream_delay_s)
