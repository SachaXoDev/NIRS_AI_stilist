"""Vision-модель как запасной распознаватель вещи по фото.

Локальный CLIP (`photo_recognition.PhotoRecognizer`) считает первым и работает офлайн. Если он
отказался — на реальных фото он отказывается почти всегда, потому что zero-shot не отличает
пальто на манекене от платья, — фото уходит vision-модели провайдера. Модель отвечает только
тем, что видно на снимке; состав, бренд и сезон по фото не выдумываются.
"""
from __future__ import annotations

import base64
import json
import logging
from io import BytesIO
from typing import Any

import httpx

from app.config import Settings
from app.schemas import Category, PhotoSuggestion
from app.services.photo_recognition import UnsupportedPhoto

logger = logging.getLogger(__name__)

MAX_VISION_SIDE = 768
JPEG_QUALITY = 85
CATEGORIES: tuple[str, ...] = ("tops", "bottoms", "outerwear", "shoes", "accessories")
# Материалы, которые действительно читаются по снимку; всё остальное — выдумывание состава.
VISIBLE_MATERIALS: frozenset[str] = frozenset({"Деним", "Кожа", "Трикотаж"})
MAX_TITLE = 100
MAX_COLOR = 48

_SYSTEM_PROMPT = """You identify the ONE main garment or accessory in a photo for a wardrobe app.
Answer with a single JSON object: {"title": string|null, "category": string|null, "color": string|null, "material": string|null, "one_piece": boolean}.

title — short Russian name of the item including its type, e.g. «Бежевый тренчкот», «Тёмно-синие джинсы».
Name the garment type itself (пальто, тренч, куртка, джинсы, кеды, сумка…); never answer with a category
word such as «верхняя одежда», «рубашка или блуза» or «верх».
No brand, no marketing words, no sentences, at most 60 characters.
category — exactly one of: tops, bottoms, outerwear, shoes, accessories.
color — one Russian colour word of the main item, e.g. «Чёрный», «Бежевый», «Тёмно-синий».
material — only «Деним», «Кожа» or «Трикотаж» when the photo makes it obvious; otherwise null.
one_piece — true only for a dress, jumpsuit, overall, robe or another garment that has no separate top
and bottom. Coats, jackets, cardigans, sweaters, trousers, skirts and accessories are never one-piece.
Never guess composition, brand or season.

For a one-piece garment set one_piece to true and the other four fields to null.
Return all fields as null when the photo shows no garment at all: a person in a full outfit with
several items, an animal, a room, a landscape, a document, a screenshot or anything indistinct."""


class PhotoVision:
    def __init__(self, *, base_url: str, api_key: str, model: str, timeout_s: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.model = model
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Content-Type": "application/json"}
        if api_key:
            self._headers["Authorization"] = f"Bearer {api_key}"
        self._timeout = httpx.Timeout(timeout_s, connect=min(10.0, timeout_s))
        self._transport = transport

    async def suggest(self, image: Any, *, require_title: bool = True) -> PhotoSuggestion | UnsupportedPhoto | None:
        try:
            payload = {
                "model": self.model,
                "temperature": 0,
                "max_tokens": 200,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": [
                        {"type": "text", "text": "Что за вещь на фото?"},
                        {"type": "image_url", "image_url": {"url": _data_url(image)}},
                    ]},
                ],
            }
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
                response = await client.post(self._url, headers=self._headers, json=payload)
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"]
            return _suggestion(content, require_title=require_title)
        except Exception as exc:  # распознавание не должно ронять запрос: вернём «не распознали»
            logger.warning("Vision photo recognition failed: %r", exc)
            return None


def build_photo_vision(settings: Settings) -> PhotoVision | None:
    if settings.llm_provider != "openai" or not settings.photo_vision_model.strip():
        return None
    return PhotoVision(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        model=settings.photo_vision_model,
        timeout_s=settings.photo_vision_timeout_s,
    )


def _data_url(image: Any) -> str:
    prepared = image.convert("RGB")
    prepared.thumbnail((MAX_VISION_SIDE, MAX_VISION_SIDE))
    buffer = BytesIO()
    prepared.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned[:limit] or None


def _suggestion(content: Any, *, require_title: bool = True) -> PhotoSuggestion | UnsupportedPhoto | None:
    if not isinstance(content, str) or not content.strip():
        return None
    try:
        data = json.loads(content)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    # Цельную вещь нельзя сохранить в гардеробе: объясняем это пользователю, а не молчим.
    # Поиску по фото категория не нужна — для него это просто «ничего не нашли».
    if data.get("one_piece") is True or data.get("unsupported_kind") == UnsupportedPhoto.ONE_PIECE.value:
        return UnsupportedPhoto.ONE_PIECE if require_title else None
    category = data.get("category")
    title = _text(data.get("title"), MAX_TITLE)
    # Без типа вещи и категории suggestion не несёт пользы, а смешивать их из разных источников нельзя.
    if category not in CATEGORIES or (require_title and not title):
        return None
    material = _text(data.get("material"), MAX_COLOR)
    return PhotoSuggestion(
        title=title,
        category=category,  # type: ignore[arg-type]  # проверено по CATEGORIES
        color=_text(data.get("color"), MAX_COLOR),
        material=material if material in VISIBLE_MATERIALS else None,
    )
