"""Запасная модель: чат не падает при сбое основной, а `meta` показывает, кто ответил."""
import asyncio
from types import SimpleNamespace
from typing import AsyncIterator

import pytest

from app.config import Settings
from app.schemas import RuntimeSettings
from app.services.llm.base import LLMError, last_llm_use
from app.services.llm.fallback import FallbackLLM
from app.services.llm.factory import build_llm
from app.services.llm.openai_compat import OpenAICompatLLM
from app.services.orchestrator import StylistService, _Conversation


class StubLLM:
    provider = "stub"

    def __init__(self, model: str, answers: list) -> None:
        self.model = model
        self._answers = list(answers)
        self.calls = 0

    def _next(self):
        self.calls += 1
        if not self._answers:
            raise LLMError("no answers left")
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def complete(self, messages, *, context, temperature) -> str:
        return self._next()

    async def stream(self, messages, *, context, temperature) -> AsyncIterator[str]:
        answer = self._next()
        # Список позволяет задать обрыв посреди потока: ["half", LLMError(...)].
        for chunk in (answer if isinstance(answer, list) else answer.split(" ")):
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


def _client(primary: StubLLM, secondary: StubLLM) -> FallbackLLM:
    return FallbackLLM(primary, secondary)


def test_complete_switches_to_the_fallback_and_reports_it():
    primary = StubLLM("primary", [LLMError("connection reset")])
    secondary = StubLLM("secondary", ['{"text": "ok"}'])

    async def scenario():
        return await _client(primary, secondary).complete([], context=None, temperature=0.2), last_llm_use()

    answer, used = asyncio.run(scenario())
    assert answer == '{"text": "ok"}'
    assert used == ("stub", "secondary")
    assert (primary.calls, secondary.calls) == (1, 1)


def test_complete_keeps_the_primary_when_it_answers():
    primary = StubLLM("primary", ['{"text": "primary"}'])
    secondary = StubLLM("secondary", ['{"text": "secondary"}'])

    async def scenario():
        return await _client(primary, secondary).complete([], context=None, temperature=0.2), last_llm_use()

    answer, used = asyncio.run(scenario())
    assert answer == '{"text": "primary"}'
    assert used == ("stub", "primary")
    assert secondary.calls == 0


def test_stream_switches_before_the_first_chunk():
    primary = StubLLM("primary", [LLMError("HTTP 502")])
    secondary = StubLLM("secondary", ["a b c"])

    async def scenario():
        return [chunk async for chunk in _client(primary, secondary).stream([], context=None, temperature=0.2)]

    assert asyncio.run(scenario()) == ["a", "b", "c"]
    assert (primary.calls, secondary.calls) == (1, 1)


def test_stream_does_not_mix_two_models_after_the_first_chunk():
    primary = StubLLM("primary", [["half", LLMError("stream broke")]])
    secondary = StubLLM("secondary", ["other model"])

    async def scenario():
        return [chunk async for chunk in _client(primary, secondary).stream([], context=None, temperature=0.2)]

    with pytest.raises(LLMError):
        asyncio.run(scenario())
    assert secondary.calls == 0


def test_both_models_failing_surfaces_the_fallback_error():
    primary = StubLLM("primary", [LLMError("primary down")])
    secondary = StubLLM("secondary", [LLMError("fallback down")])

    with pytest.raises(LLMError, match="fallback down"):
        asyncio.run(_client(primary, secondary).complete([], context=None, temperature=0.2))


def _settings(**overrides) -> Settings:
    return Settings(_env_file=None, llm_provider="openai", llm_base_url="https://primary.test/v1",
                    llm_model="primary-1", **overrides)


def _conversation(query: str) -> _Conversation:
    return _Conversation(
        messages=[{"role": "user", "content": query}], text_retry_messages=None,
        runtime=RuntimeSettings(mode="hybrid", alpha=0.65, visual_weight=0.35, temperature=0.2,
                                persona_prompt="Ты — стилист 12 STOREEZ."),
        reply_language=None, generic_advice=False, offer_pending=False, allow_cta=False,
        actionable_advice=False, started=0.0, model_intent=True,
    )


def _routing(primary: StubLLM, conversation: StubLLM) -> SimpleNamespace:
    return SimpleNamespace(_routing_llm=primary, _conversation_llm=conversation,
                           _rules_allow_search=StylistService._rules_allow_search)


def test_routing_failure_searches_the_wardrobe_for_outfit_requests():
    service = _routing(StubLLM("primary", [LLMError("primary down")]), StubLLM("secondary", ["never used"]))
    assert asyncio.run(StylistService._first_decision(service, _conversation("Подбери образ в офис"))) is None


def test_routing_failure_keeps_small_talk_and_advice_with_the_fallback_model():
    for query in ("Привет! Что умеешь?", "С чем носить тренч?"):
        conversation = StubLLM("secondary", ['{"text": "ответ"}'])
        service = _routing(StubLLM("primary", [LLMError("primary down")]), conversation)
        assert asyncio.run(StylistService._first_decision(service, _conversation(query))) == '{"text": "ответ"}'
        assert conversation.calls == 1


def test_routing_uses_the_primary_model_when_it_answers():
    conversation = StubLLM("secondary", ["never used"])
    service = _routing(StubLLM("primary", ['{"text": "primary"}']), conversation)
    assert asyncio.run(StylistService._first_decision(service, _conversation("Подбери образ в офис"))) == '{"text": "primary"}'
    assert conversation.calls == 0


def test_factory_wraps_only_when_a_fallback_is_configured():
    assert isinstance(build_llm(_settings()), OpenAICompatLLM)

    with_fallback = build_llm(_settings(
        llm_fallback_base_url="http://127.0.0.1:11434/v1", llm_fallback_model="qwen3:4b-instruct",
    ))
    assert isinstance(with_fallback, FallbackLLM)
    assert with_fallback.model == "primary-1"
    assert with_fallback._secondary.model == "qwen3:4b-instruct"


def test_factory_ignores_a_fallback_model_without_a_url():
    assert isinstance(build_llm(_settings(llm_fallback_model="qwen3:4b-instruct")), OpenAICompatLLM)
