"""Правка образа: оценка возвращённого образа, «обувь другую», праздничные поводы."""
from __future__ import annotations

import pytest

from app.services.analysis import analyze_query
from app.services.followup import classify_followup
from app.storage.app_store import load_base_capsule

OFFICE = ["item-2", "item-12", "item-20", "item-35"]  # блейзер, блуза, костюмные брюки, дерби


@pytest.fixture(scope="module")
def wardrobe():
    return [item.model_dump(by_alias=True, mode="json") for item in load_base_capsule()]


def _card(item_ids):
    return {"sender": "assistant", "text": "В образ вошли: …", "hasOutfit": True, "itemIds": item_ids}


def _ask(client, query, wardrobe, history):
    response = client.post("/api/recommend-outfit", json={
        "query": query, "wardrobe": wardrobe, "user_id": "u-followups", "history": history,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_restored_outfit_has_a_real_match_score(client, wardrobe):
    history = [{"sender": "user", "text": "Подбери образ в офис."}, _card(OFFICE)]
    edited = _ask(client, "Замени обувь", wardrobe, history)
    edited_ids = [item["id"] for item in edited["suggestedOutfit"]["items"]]
    history += [{"sender": "user", "text": "Замени обувь"}, _card(edited_ids)]
    restored = _ask(client, "Верни предыдущий образ", wardrobe, history)
    assert [item["id"] for item in restored["suggestedOutfit"]["items"]] == OFFICE
    assert restored["suggestedOutfit"]["matchScore"] > 0, "в сохранённых образах не должно быть «0%»"


@pytest.mark.parametrize("query, slot", [
    ("А обувь другую можно?", "shoes"), ("Сумку другую подбери", "accessories"), ("Давай брюки другие", "bottoms"),
])
def test_other_after_the_garment_is_a_replacement(query, slot):
    follow_up = classify_followup(query)
    assert follow_up is not None and (follow_up.kind, follow_up.slot) == ("replace", slot)


@pytest.mark.parametrize("query", ["Обувь другого цвета у меня есть?", "Другие варианты?", "Обувь удобная, спасибо"])
def test_other_without_a_replacement_request_is_not_an_edit(query):
    follow_up = classify_followup(query)
    assert follow_up is None or follow_up.kind != "replace"


@pytest.mark.parametrize("query", [
    "Что надеть на свадьбу подруги?", "Образ на выпускной", "Собери образ на корпоратив", "Иду на банкет",
])
def test_festive_occasions_are_not_treated_as_casual(query):
    assert analyze_query(query).occasion == "evening"
