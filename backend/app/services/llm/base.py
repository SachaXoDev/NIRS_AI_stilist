"""Интерфейс LLM-клиента. Оркестратор знает только про него, а не про конкретного провайдера."""
from __future__ import annotations

from contextvars import ContextVar
from typing import AsyncIterator, Protocol

from app.services.prompts import PromptContext

Messages = list[dict[str, str]]

# Какая модель реально ответила в этом запросе. Нужна, когда клиент умеет переключаться на
# запасную модель: `meta` должен показывать ту, что дала ответ, а не настроенную основную.
_used: ContextVar[tuple[str, str] | None] = ContextVar("llm_used", default=None)


def record_llm_use(provider: str, model: str) -> None:
    _used.set((provider, model))


def last_llm_use() -> tuple[str, str] | None:
    return _used.get()


class LLMError(RuntimeError):
    """Провайдер недоступен или вернул ответ, который нельзя использовать."""


class LLMClient(Protocol):
    provider: str
    model: str

    async def complete(
        self, messages: Messages, *, context: PromptContext | None, temperature: float
    ) -> str:
        """Вернуть сырой текст ответа модели (ожидается JSON)."""
        ...

    def stream(
        self, messages: Messages, *, context: PromptContext | None, temperature: float
    ) -> AsyncIterator[str]:
        """То же, но чанками по мере генерации."""
        ...
