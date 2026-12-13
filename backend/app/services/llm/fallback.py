"""Запасная модель на случай сбоя основной.

Основной провайдер может быть недоступен (обрыв связи, таймаут, HTTP-ошибка, пустой ответ).
Чтобы чат не падал, клиент переключается на запасную модель — обычно локальную Ollama.
`meta` ответа показывает модель, которая реально ответила (см. `llm.base.record_llm_use`).
"""
from __future__ import annotations

import logging
from typing import AsyncIterator

from app.services.llm.base import LLMClient, LLMError, Messages, record_llm_use
from app.services.prompts import PromptContext

logger = logging.getLogger(__name__)


class FallbackLLM:
    def __init__(self, primary: LLMClient, secondary: LLMClient) -> None:
        self._primary = primary
        self._secondary = secondary

    @property
    def primary(self) -> LLMClient:
        return self._primary

    @property
    def provider(self) -> str:
        return self._primary.provider

    @property
    def model(self) -> str:
        return self._primary.model

    async def complete(
        self, messages: Messages, *, context: PromptContext | None, temperature: float
    ) -> str:
        record_llm_use(self._primary.provider, self._primary.model)
        try:
            return await self._primary.complete(messages, context=context, temperature=temperature)
        except LLMError as exc:
            logger.warning("Основная модель недоступна (%s); отвечает запасная %s", exc, self._secondary.model)
        record_llm_use(self._secondary.provider, self._secondary.model)
        return await self._secondary.complete(messages, context=context, temperature=temperature)

    async def stream(
        self, messages: Messages, *, context: PromptContext | None, temperature: float
    ) -> AsyncIterator[str]:
        record_llm_use(self._primary.provider, self._primary.model)
        emitted = False
        try:
            async for chunk in self._primary.stream(messages, context=context, temperature=temperature):
                emitted = True
                yield chunk
            return
        except LLMError as exc:
            # После первых чанков переключаться нельзя: ответ склеится из двух моделей.
            if emitted:
                raise
            logger.warning("Основная модель недоступна (%s); отвечает запасная %s", exc, self._secondary.model)
        record_llm_use(self._secondary.provider, self._secondary.model)
        async for chunk in self._secondary.stream(messages, context=context, temperature=temperature):
            yield chunk
