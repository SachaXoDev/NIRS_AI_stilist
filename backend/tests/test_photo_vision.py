"""Vision-модель отвечает за вещь только тогда, когда локальный CLIP отказался, и умеет отказываться сама."""
import asyncio
import json
from io import BytesIO

import httpx
import pytest
from PIL import Image

from app.config import Settings
from app.services.photo_recognition import UnsupportedPhoto
from app.services.photo_vision import PhotoVision, _suggestion
from app.services.product_text import build_product_reader

PATH = "/api/wardrobe/recognize"


def _photo(size: tuple[int, int] = (48, 64)) -> Image.Image:
    return Image.new("RGB", size, "white")


def _vision(answer: str | None, *, status: int = 200, sent: list | None = None) -> PhotoVision:
    def handler(request: httpx.Request) -> httpx.Response:
        if sent is not None:
            sent.append(json.loads(request.content))
        if answer is None:
            return httpx.Response(status, json={"error": "provider is down"})
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    return PhotoVision(
        base_url="https://vision.test/v1", api_key="key", model="vision-1",
        transport=httpx.MockTransport(handler),
    )


def test_vision_request_carries_the_photo_and_asks_for_json():
    sent: list = []
    vision = _vision(json.dumps({
        "title": "Бежевый тренчкот", "category": "outerwear", "color": "Бежевый", "material": None,
    }), sent=sent)

    suggestion = asyncio.run(vision.suggest(_photo()))

    assert suggestion is not None
    assert (suggestion.title, suggestion.category, suggestion.color) == ("Бежевый тренчкот", "outerwear", "Бежевый")
    assert suggestion.material is None and suggestion.season is None and suggestion.brand is None
    body = sent[0]
    assert body["response_format"] == {"type": "json_object"}
    parts = body["messages"][-1]["content"]
    assert parts[-1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize("answer", [
    json.dumps({"title": None, "category": None, "color": None, "material": None}),
    json.dumps({"title": "Платье", "category": "dresses", "color": "Синий", "material": None}),
    json.dumps({"title": "", "category": "tops", "color": "Белый", "material": None}),
    json.dumps({"title": "Кот", "category": None, "color": "Рыжий", "material": None}),
    "На фото пальто.",
    "[]",
])
def test_vision_abstains_without_a_single_garment_in_a_known_slot(answer):
    assert asyncio.run(_vision(answer).suggest(_photo())) is None


def test_vision_failure_is_not_an_error_for_the_user():
    assert asyncio.run(_vision(None, status=503).suggest(_photo())) is None


def test_only_materials_visible_in_a_photo_are_kept():
    def parse(material: str) -> str | None:
        answer = json.dumps({"title": "Джинсы", "category": "bottoms", "color": "Синий", "material": material})
        suggestion = asyncio.run(_vision(answer).suggest(_photo()))
        return suggestion.material if suggestion else None

    assert parse("Деним") == "Деним"
    assert parse("100% шерсть") is None


def test_long_model_answers_are_bounded():
    answer = json.dumps({"title": "Т" * 400, "category": "tops", "color": "Ц" * 400, "material": None})
    suggestion = asyncio.run(_vision(answer).suggest(_photo()))
    assert len(suggestion.title) == 100 and len(suggestion.color) == 48


def test_suggestion_parser_ignores_non_objects():
    assert _suggestion(json.dumps(["title"])) is None
    assert _suggestion(None) is None


def test_photo_endpoint_answers_from_vision_when_clip_is_unavailable(make_client):
    client = make_client()
    client.app.state.photo_vision = _vision(json.dumps({
        "title": "Карамельное пальто", "category": "outerwear", "color": "Карамельный", "material": None,
    }))
    photo = BytesIO()
    _photo().save(photo, format="PNG")

    response = client.post(PATH, headers={"Content-Type": "image/png"}, content=photo.getvalue())

    assert response.status_code == 200
    suggestion = response.json()["suggestion"]
    assert suggestion["title"] == "Карамельное пальто" and suggestion["category"] == "outerwear"


def test_photo_endpoint_keeps_the_503_without_any_recognizer(client):
    photo = BytesIO()
    _photo().save(photo, format="PNG")
    response = client.post(PATH, headers={"Content-Type": "image/png"}, content=photo.getvalue())
    assert response.status_code == 503


def test_category_alone_is_sufficient_for_photo_search():
    content = '{"category":"shoes"}'
    assert _suggestion(content) is None
    assert _suggestion(content, require_title=False).category == "shoes"


def test_vision_explains_one_piece_garments_instead_of_staying_silent():
    assert _suggestion('{"one_piece": true, "title": null, "category": null}') is UnsupportedPhoto.ONE_PIECE
    assert _suggestion('{"unsupported_kind": "one_piece"}') is UnsupportedPhoto.ONE_PIECE
    # Поиску по фото категория не нужна: для него цельная вещь — пустой результат.
    assert _suggestion('{"one_piece": true}', require_title=False) is None


def test_one_piece_flag_must_be_a_real_boolean():
    answer = '{"one_piece": "yes", "title": "Пальто", "category": "outerwear"}'
    suggestion = _suggestion(answer)
    assert suggestion is not None and suggestion.title == "Пальто"


def test_photo_endpoint_explains_one_piece_reported_by_vision(make_client):
    client = make_client()
    client.app.state.photo_vision = _vision(json.dumps({"one_piece": True, "title": None, "category": None}))
    photo = BytesIO()
    _photo().save(photo, format="PNG")

    response = client.post(PATH, headers={"Content-Type": "image/png"}, content=photo.getvalue())

    assert response.status_code == 200
    assert response.json() == {"suggestion": None, "unsupported_kind": "one_piece"}


def test_label_reader_stays_local_unless_explicitly_allowed():
    remote = Settings(_env_file=None, llm_provider="openai", llm_base_url="https://provider.test/v1", llm_model="m")
    assert build_product_reader(remote) is None
    assert build_product_reader(remote.model_copy(update={"product_reader_allow_remote": True})) is not None
    local = remote.model_copy(update={"llm_base_url": "http://127.0.0.1:11434/v1"})
    assert build_product_reader(local) is not None
