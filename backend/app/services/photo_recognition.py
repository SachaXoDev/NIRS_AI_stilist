"""Zero-shot suggestions for one garment using the already-loaded CLIP encoders."""
from __future__ import annotations

import base64
import binascii
import re
from io import BytesIO
from enum import Enum
from typing import Any

from app.schemas import Category, PhotoSuggestion

SNEAKER_TITLE = re.compile(r"\b(?:кроссов\w*|кед\w*|sneakers?|trainers?)\b", re.IGNORECASE)

MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTO_SIDE = 1600
PHOTO_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}

class UnsupportedPhoto(Enum):
    ONE_PIECE = "one_piece"


_ONE_PIECE_LABEL = "a dress, jumpsuit or one-piece garment"


# A short vocabulary, not a catalog lookup. Labels describe visible types only.
_TYPES: tuple[tuple[Category | None, str, str], ...] = (
    ("shoes", "Кеды или кроссовки", "sneakers or trainers"),
    ("shoes", "Туфли", "low-cut dress shoes without an ankle shaft"),
    ("shoes", "Ботинки или сапоги", "ankle boots or knee-high boots"),
    ("shoes", "Сандалии", "open toe sandals"),
    ("outerwear", "Жакет", "tailored blazer or suit jacket"),
    ("outerwear", "Пальто", "long coat or trench coat"),
    ("outerwear", "Куртка", "casual jacket or puffer jacket"),
    ("tops", "Футболка или топ", "t-shirt or sleeveless top"),
    ("tops", "Рубашка или блуза", "button-up shirt or blouse"),
    ("tops", "Свитер", "knit sweater, cardigan or sweatshirt"),
    ("bottoms", "Брюки или джинсы", "trousers, pants or jeans"),
    ("bottoms", "Юбка", "skirt"),
    ("bottoms", "Шорты", "shorts"),
    ("accessories", "Сумка", "handbag, tote, backpack or purse"),
    ("accessories", "Шарф или платок", "scarf or neckerchief"),
    ("accessories", "Ремень", "a clothing belt"),
    ("accessories", "Головной убор", "hat or cap"),
    (None, "", "a person wearing a whole outfit with several garments"),
    (None, "", _ONE_PIECE_LABEL),
    (None, "", "an animal, a pet or a face"),
    (None, "", "a room, landscape, food or vehicle"),
    (None, "", "a document, screenshot, or an indistinct abstract image"),
)
_CATEGORY_NAMES: dict[Category, tuple[str, str]] = {
    "shoes": ("Обувь", "a pair of shoes"),
    "outerwear": ("Верхняя одежда", "a jacket or coat"),
    "tops": ("Верх", "a top garment"),
    "bottoms": ("Брюки или юбка", "a bottom garment"),
    "accessories": ("Аксессуар", "a fashion accessory"),
}
_COLORS = (
    ("Чёрный", "black"), ("Белый", "white"), ("Серый", "gray"), ("Бежевый", "beige"),
    ("Коричневый", "brown"), ("Синий", "blue"), ("Голубой", "light blue"), ("Зелёный", "green"),
    ("Красный", "red"), ("Розовый", "pink"), ("Жёлтый", "yellow"), ("Оранжевый", "orange"),
    ("Фиолетовый", "purple"), ("Разноцветный", "multicolored"),
)


class InvalidPhoto(ValueError):
    pass


def decode_query_image(value: str) -> Any:
    header, separator, encoded = value.partition(",")
    media_type = header.removeprefix("data:").removesuffix(";base64")
    if not separator or media_type not in PHOTO_FORMATS or header != f"data:{media_type};base64":
        raise InvalidPhoto("Передайте фото JPEG, PNG или WebP в формате data URL.")
    if len(encoded) > 4 * ((MAX_PHOTO_BYTES + 2) // 3):
        raise InvalidPhoto("Размер фото не должен превышать 10 МБ.")
    try:
        photo = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise InvalidPhoto("Не удалось прочитать данные фотографии.") from exc
    if len(photo) > MAX_PHOTO_BYTES:
        raise InvalidPhoto("Размер фото не должен превышать 10 МБ.")
    return decode_photo(photo, media_type)


def decode_photo(photo: bytes | bytearray, media_type: str) -> Any:
    from PIL import Image, ImageOps

    try:
        with Image.open(BytesIO(photo), formats=list(PHOTO_FORMATS.values())) as opened:
            if opened.format != PHOTO_FORMATS[media_type] or getattr(opened, "is_animated", False):
                raise InvalidPhoto("Загрузите одно фото в формате JPEG, PNG или WebP.")
            if opened.width * opened.height > 25_000_000:
                raise InvalidPhoto("Слишком большое разрешение фотографии.")
            if opened.format == "JPEG":
                opened.draft("RGB", (MAX_PHOTO_SIDE, MAX_PHOTO_SIDE))
            image = ImageOps.exif_transpose(opened)
            image.thumbnail((MAX_PHOTO_SIDE, MAX_PHOTO_SIDE))
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                background = Image.new("RGBA", rgba.size, "white")
                background.alpha_composite(rgba)
                image = background
            return image.convert("RGB")
    except (OSError, Image.DecompressionBombError) as exc:
        raise InvalidPhoto("Не удалось открыть фотографию.") from exc


class PhotoRecognizer:
    """Called under the engine's model lock; lazily cache only label vectors, never user images."""

    def __init__(self, embedder: Any) -> None:
        self._embedder = embedder
        self._type_vectors = None
        self._color_vectors: dict[str, Any] = {}

    def classify(self, image: Any) -> tuple[Any, Any, int]:
        if self._type_vectors is None:
            self._type_vectors = self._embedder.encode_visual_text([
                f"A photo of {label}." for _, _, label in _TYPES
            ])
        vector = self._embedder.encode_images([image])[0]
        scores = self._type_vectors @ vector
        return vector, scores, int(scores.argmax())

    @staticmethod
    def _is_one_piece(scores: Any, best: int) -> bool:
        if _TYPES[best][2] != _ONE_PIECE_LABEL or scores[best] < 0.19:
            return False
        return scores[best] - max(score for index, score in enumerate(scores) if index != best) >= 0.018

    def search_signature(self, image: Any) -> tuple[Any, Category | UnsupportedPhoto | None, bool]:
        vector, scores, best = self.classify(image)
        category, _, label = _TYPES[best]
        if self._is_one_piece(scores, best):
            return vector, UnsupportedPhoto.ONE_PIECE, False
        if category is None or scores[best] < 0.19:
            return vector, None, False
        if scores[best] - max(score for score, (slot, _, _) in zip(scores, _TYPES) if slot is None) < 0.018:
            return vector, None, False
        return vector, category, label == "sneakers or trainers"

    def suggest(self, image: Any) -> PhotoSuggestion | UnsupportedPhoto | None:
        vector, scores, best = self.classify(image)
        if self._is_one_piece(scores, best):
            return UnsupportedPhoto.ONE_PIECE
        category, title, label = _TYPES[best]
        competing = max(score for score, (other, _, _) in zip(scores, _TYPES) if other != category)
        # Heuristics on cosine similarity, not calibrated probabilities.
        if category is None or scores[best] < 0.19 or scores[best] - competing < 0.018:
            return None
        if any(
            other == category and index != best and scores[best] - scores[index] < 0.012
            for index, (other, _, _) in enumerate(_TYPES)
        ):
            title, label = _CATEGORY_NAMES[category]

        if label not in self._color_vectors:
            self._color_vectors[label] = self._embedder.encode_visual_text([
                f"A photo of {label}. The item is {color}." for _, color in _COLORS
            ])
        colors = self._color_vectors[label] @ vector
        # Offer the top color even when shades score closely; the user can edit it.
        color = _COLORS[int(colors.argmax())][0]
        return PhotoSuggestion(title=title, category=category, color=color)
