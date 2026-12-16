"""Переписка и избранное на сервере."""
from __future__ import annotations

from tests.conftest import sign_in

OUTFIT = {"id": "look-1", "title": "Офис", "occasion": "Деловой выход", "matchScore": 88,
          "items": [{"id": "it-1", "title": "Белая рубашка", "category": "tops"}]}


def _chat(chat_id="c-1", updated="Только что", **extra):
    return {
        "id": chat_id, "title": "Образ в офис", "createdAt": "2026-12-16T09:00:00.000Z", "updatedAt": updated,
        "replyLanguage": "ru",
        "messages": [
            {"id": "m-1", "sender": "user", "text": "Подбери образ в офис", "timestamp": "09:00"},
            {"id": "m-2", "sender": "assistant", "text": "Собрала образ", "timestamp": "09:01",
             "suggestedOutfit": OUTFIT, "itemIds": ["it-1"], "editedOutfit": False,
             "outfitAlternative": {"itemId": "it-9", "slot": "shoes", "token": "sig"},
             "canSearchWardrobe": True, "chatAction": "search_wardrobe", "offerToken": "sig",
             "diagnostics": {"source": "llm"}},
        ],
        **extra,
    }


def test_chat_survives_a_new_login_from_another_browser(secure_client):
    first_browser = sign_in(secure_client)
    saved = secure_client.put("/api/chats/c-1", headers=first_browser, json=_chat(autoTitlePending=True))
    assert saved.status_code == 200 and saved.json() == _chat(autoTitlePending=True)
    secure_client.post("/api/auth/logout", headers=first_browser)

    second_browser = sign_in(secure_client)
    assert secure_client.get("/api/chats", headers=second_browser).json() == [_chat(autoTitlePending=True)]


def test_put_replaces_the_whole_chat_and_last_saved_comes_first(secure_client):
    headers = sign_in(secure_client)
    secure_client.put("/api/chats/c-1", headers=headers, json=_chat(updated="23:59"))
    secure_client.put("/api/chats/c-2", headers=headers, json=_chat("c-2", updated="10:00"))
    assert [chat["id"] for chat in secure_client.get("/api/chats", headers=headers).json()] == ["c-2", "c-1"]
    renamed = {**_chat(updated="00:01"), "title": "Новое название", "messages": []}
    secure_client.put("/api/chats/c-1", headers=headers, json=renamed)

    chats = secure_client.get("/api/chats", headers=headers).json()
    assert [chat["id"] for chat in chats] == ["c-1", "c-2"]
    assert chats[0]["title"] == "Новое название" and chats[0]["messages"] == []


def test_deleted_chat_is_gone_from_the_server(secure_client):
    headers = sign_in(secure_client)
    secure_client.put("/api/chats/c-1", headers=headers, json=_chat())
    assert secure_client.delete("/api/chats/c-1", headers=headers).status_code == 204
    assert secure_client.get("/api/chats", headers=headers).json() == []
    assert secure_client.delete("/api/chats/c-1", headers=headers).status_code == 204  # повторное удаление


def test_chats_and_saved_outfits_are_private_to_the_account(secure_client):
    elena, daria = sign_in(secure_client), sign_in(secure_client, "daria@12storeez.com")
    secure_client.put("/api/chats/c-1", headers=elena, json=_chat())
    secure_client.put("/api/saved-outfits", headers=elena, json=[OUTFIT])

    assert secure_client.get("/api/chats", headers=daria).json() == []
    assert secure_client.get("/api/saved-outfits", headers=daria).json() == []
    # Тот же id диалога у другого аккаунта — отдельный диалог; удаление чужого ничего не трогает.
    secure_client.put("/api/chats/c-1", headers=daria, json={**_chat(), "title": "Дарьин"})
    secure_client.delete("/api/chats/c-1", headers=daria)
    assert secure_client.get("/api/chats", headers=elena).json()[0]["title"] == "Образ в офис"


def test_saved_outfits_are_replaced_as_a_whole(secure_client):
    headers = sign_in(secure_client)
    assert secure_client.get("/api/saved-outfits", headers=headers).json() == []
    second = {**OUTFIT, "id": "look-2", "title": "Прогулка"}
    assert secure_client.put("/api/saved-outfits", headers=headers, json=[OUTFIT, second]).json() == [OUTFIT, second]
    assert secure_client.put("/api/saved-outfits", headers=headers, json=[second]).status_code == 200
    assert secure_client.get("/api/saved-outfits", headers=sign_in(secure_client)).json() == [second]
    assert secure_client.put("/api/saved-outfits", headers=headers, json=[]).json() == []


def test_invalid_chats_are_rejected(secure_client):
    headers = sign_in(secure_client)
    put = lambda chat_id, body: secure_client.put(f"/api/chats/{chat_id}", headers=headers, json=body).status_code  # noqa: E731
    assert put("c-1", {"title": "Без сообщений"}) == 422                       # нет обязательных полей
    assert put("c-1", {**_chat(), "id": "c-other"}) == 422                      # id в теле ≠ id в адресе
    assert put("c-1", {**_chat(), "messages": [{"sender": "robot", "text": "x", "timestamp": "1"}]}) == 422
    assert put("bad id!", _chat("bad id!")) == 422
    assert secure_client.put("/api/saved-outfits", headers=headers, json={"not": "a list"}).status_code == 422
    assert secure_client.put("/api/saved-outfits", headers=headers, json=["text"]).status_code == 422
    assert secure_client.get("/api/chats", headers=headers).json() == []


def test_chat_id_may_come_from_the_address_only(secure_client):
    headers = sign_in(secure_client)
    body = _chat()
    del body["id"]
    assert secure_client.put("/api/chats/thread-1765870000000", headers=headers, json=body).json()["id"] == "thread-1765870000000"


def test_attached_photo_is_never_stored(secure_client):
    headers = sign_in(secure_client)
    chat = _chat()
    chat["messages"][0]["queryImage"] = "data:image/jpeg;base64,AAAA"
    stored = secure_client.put("/api/chats/c-1", headers=headers, json=chat).json()
    assert "queryImage" not in stored["messages"][0]
    assert "queryImage" not in secure_client.get("/api/chats", headers=headers).text
