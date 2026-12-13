"""Разбор ответа LLM и проверка его формы.

В подборе модель возвращает ID, а поисковый движок проверяет выбор. Текст
подбора строится из проверенных вещей. Свободный текст используется только в диалоге.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal
from unicodedata import name

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.schemas import Category, ReplyLanguage

LANGUAGE_NAMES: dict[ReplyLanguage, str] = {
    "ru": "Russian", "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian",
}

_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
# Reasoning-модели (в т.ч. Qwen3) могут прислать размышления перед ответом.
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
MAX_TEXT_CHARS = 1200


def wrong_reply_script(text: str, language: ReplyLanguage | None) -> bool:
    """Catch obvious script switches without mistaking a brand or quoted term for the reply language."""
    if language is None:
        return False
    scripts = [name(char, "").partition(" ")[0] for char in text if char.isalpha()]
    expected = "CYRILLIC" if language == "ru" else "LATIN"
    return len(scripts) >= 3 and scripts.count(expected) * 2 < len(scripts)


class OutfitDraft(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    item_ids: list[str] = Field(
        default_factory=list, validation_alias=AliasChoices("item_ids", "itemIds", "items")
    )

    @field_validator("item_ids", mode="before")
    @classmethod
    def _coerce_ids(cls, value: Any) -> Any:
        if value is None:
            return []
        if isinstance(value, (str, int)):
            return [str(value)]
        if not isinstance(value, list):
            raise ValueError("ожидается список ID вещей")
        ids = []
        for entry in value:
            if isinstance(entry, dict):
                entry = entry.get("id")
            if entry is not None and str(entry).strip():
                ids.append(str(entry).strip())
        return ids


class StylistDraft(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = ""
    outfit: OutfitDraft | None = None

    @field_validator("text", mode="before")
    @classmethod
    def _text_to_str(cls, value: Any) -> Any:
        return "" if value is None else str(value).strip()


class DraftParseError(ValueError):
    pass


@dataclass(frozen=True)
class ConversationText:
    text: str
    can_search_wardrobe: bool | None


@dataclass(frozen=True)
class LanguageChange:
    language: ReplyLanguage


class _LanguageAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["set_language"]
    language: ReplyLanguage



class SlotReplacement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["replace_slot"]
    slot: Category
    replacement: str | None = Field(default=None, max_length=100, pattern=r"^[^\W\d_]+(?:[ -][^\W\d_]+)*$")


ConversationDecision = ConversationText | LanguageChange | SlotReplacement | None

def parse_conversation(raw: str) -> ConversationDecision:
    """None is the exact, argument-free wardrobe search action."""
    text = _FENCE_RE.sub("", _THINK_RE.sub("", raw).strip()).strip()
    try:
        pairs = json.loads(text, object_pairs_hook=lambda fields: fields)
    except ValueError as exc:
        raise DraftParseError("Разговорная модель вернула невалидный JSON") from exc
    # The hook preserves duplicate fields and distinguishes objects from arrays.
    if not isinstance(pairs, list) or not all(isinstance(pair, tuple) for pair in pairs):
        raise DraftParseError("Ожидался JSON-объект")
    data = dict(pairs)
    if len(data) != len(pairs):
        raise DraftParseError("Разговорная модель вернула повторяющиеся поля")
    if "action" in data:
        if pairs == [("action", "search_wardrobe")]:
            return None
        if data["action"] == "set_language":
            try:
                return LanguageChange(_LanguageAction.model_validate(data).language)
            except ValidationError as exc:
                raise DraftParseError("Недопустимое действие смены языка") from exc
        if data["action"] == "replace_slot":
            try:
                return SlotReplacement.model_validate(data)
            except ValidationError as exc:
                raise DraftParseError("Недопустимое действие правки образа") from exc
        raise DraftParseError("Недопустимое действие разговорной модели")
    if isinstance(reply := data.get("text"), str) and reply.strip():
        cta = data.get("can_search_wardrobe")
        return ConversationText(reply.strip()[:MAX_TEXT_CHARS], cta if isinstance(cta, bool) else None)
    raise DraftParseError("Ответ разговорной модели не содержит текста")


def parse_draft(raw: str) -> StylistDraft:
    """Достать JSON из ответа модели: терпим <think>-блоки, ```-ограждения и текст вокруг."""
    text = _FENCE_RE.sub("", _THINK_RE.sub("", raw).strip())
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise DraftParseError("ответ не содержит JSON-объекта")
    try:
        data = json.loads(text[start : end + 1])
    except ValueError as exc:
        raise DraftParseError(f"невалидный JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise DraftParseError("ожидался JSON-объект")
    try:
        return StylistDraft.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise DraftParseError(f"JSON не соответствует схеме: {problems}") from exc
