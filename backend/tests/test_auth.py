"""Вход и защита данных: пропуск, изоляция аккаунтов, демо-аккаунты, гость."""
from __future__ import annotations

import sqlite3

import pytest

from app.services.auth import LoginThrottle, hash_password, verify_password
from tests.conftest import guest_pass, sign_in

ITEM = {"id": "it-1", "title": "Белая рубашка", "category": "tops", "color": "белый", "season": "all",
        "style": ["business"], "tags": ["рубашка"], "imageUrl": ""}
OTHER = {**ITEM, "id": "it-2", "title": "Синие джинсы", "category": "bottoms", "color": "синий"}


def _register(client, email="new@example.com", password="secret12", name="Новая"):
    return client.post("/api/auth/register", json={"email": email, "password": password, "name": name})


# --- пароли и пропуск ---------------------------------------------------------------------


def test_password_is_hashed_with_a_salt_and_verified():
    first, second = hash_password("password123"), hash_password("password123")
    assert first != second and "password123" not in first
    assert verify_password("password123", first) and not verify_password("Password123", first)
    assert not verify_password("password123", "not-a-hash")


def test_database_holds_neither_passwords_nor_tokens(secure_client, settings):
    token = secure_client.post(
        "/api/auth/login", json={"email": "elena@12storeez.com", "password": "password123"}
    ).json()["token"]
    dump = "\n".join(sqlite3.connect(settings.database_path).iterdump())
    assert "password123" not in dump and "adminpassword" not in dump and token not in dump


# --- регистрация, вход, выход ---------------------------------------------------------------


def test_register_returns_token_and_user_and_signs_in(secure_client):
    body = _register(secure_client, email="  New@Example.com ").json()
    assert body["user"] == {"id": body["user"]["id"], "name": "Новая", "email": "new@example.com", "role": "user"}
    assert body["user"]["id"].startswith("user-") and len(body["token"]) >= 40
    me = secure_client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['token']}"})
    assert me.status_code == 200 and me.json() == {"user": body["user"]}


@pytest.mark.parametrize("payload, status", [
    ({"email": "elena@12storeez.com", "password": "another1", "name": "Двойник"}, 409),
    ({"email": "ELENA@12storeez.com", "password": "another1", "name": "Двойник"}, 409),
    ({"email": "not-an-email", "password": "secret12", "name": "Имя"}, 422),
    ({"email": "short@example.com", "password": "12345", "name": "Имя"}, 422),
    ({"email": "nopass@example.com", "name": "Имя"}, 422),
])
def test_register_rejects_bad_input(secure_client, payload, status):
    assert secure_client.post("/api/auth/register", json=payload).status_code == status


def test_login_does_not_reveal_which_part_is_wrong(secure_client):
    wrong_password = secure_client.post(
        "/api/auth/login", json={"email": "elena@12storeez.com", "password": "nope-nope"})
    unknown_email = secure_client.post(
        "/api/auth/login", json={"email": "ghost@example.com", "password": "password123"})
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()


def test_logout_revokes_the_token(secure_client):
    headers = sign_in(secure_client)
    assert secure_client.get("/api/auth/me", headers=headers).status_code == 200
    assert secure_client.post("/api/auth/logout", headers=headers).status_code == 204
    assert secure_client.get("/api/auth/me", headers=headers).status_code == 401
    assert secure_client.get("/api/wardrobe", headers=headers).status_code == 401
    assert secure_client.post("/api/auth/logout", headers=headers).status_code == 204  # повторный выход


def test_two_sessions_of_one_account_are_independent(secure_client):
    first, second = sign_in(secure_client), sign_in(secure_client)
    secure_client.post("/api/auth/logout", headers=first)
    assert secure_client.get("/api/auth/me", headers=second).status_code == 200


def test_throttle_blocks_after_repeated_failures_and_resets_on_success():
    throttle = LoginThrottle(limit=3, window_s=60)
    for _ in range(3):
        assert not throttle.blocked("a@b.c")
        throttle.fail("a@b.c")
    assert throttle.blocked("a@b.c") and not throttle.blocked("other@b.c")
    throttle.reset("a@b.c")
    assert not throttle.blocked("a@b.c")


def test_login_is_throttled_after_many_wrong_passwords(secure_client):
    for _ in range(8):
        assert secure_client.post(
            "/api/auth/login", json={"email": "daria@12storeez.com", "password": "wrong-one"}).status_code == 401
    blocked = secure_client.post(
        "/api/auth/login", json={"email": "daria@12storeez.com", "password": "password123"})
    assert blocked.status_code == 429


# --- без пропуска данные закрыты --------------------------------------------------------------


@pytest.mark.parametrize("method, path, kwargs", [
    ("get", "/api/wardrobe", {}),
    ("get", "/api/wardrobe?user_id=user-elena", {}),
    ("post", "/api/wardrobe/sync", {"json": {"user_id": "user-elena", "items": []}}),
    ("get", "/api/wardrobe/base-capsule", {}),
    ("post", "/api/wardrobe/recognize", {"content": b"x", "headers": {"content-type": "image/jpeg"}}),
    ("post", "/api/wardrobe/similar", {"content": b"x", "headers": {"content-type": "image/jpeg"}}),
    ("post", "/api/recommend-outfit", {"json": {"query": "Образ в офис", "user_id": "user-elena"}}),
    ("post", "/api/recommend-outfit/stream", {"json": {"query": "Образ в офис"}}),
    ("get", "/api/chats", {}),
    ("put", "/api/chats/c-1", {"json": {}}),
    ("delete", "/api/chats/c-1", {}),
    ("get", "/api/saved-outfits", {}),
    ("put", "/api/saved-outfits", {"json": []}),
    ("get", "/api/auth/me", {}),
    ("get", "/api/auth/users", {}),
])
def test_requests_without_a_token_get_401(secure_client, method, path, kwargs):
    assert getattr(secure_client, method)(path, **kwargs).status_code == 401
    kwargs = {**kwargs, "headers": {**kwargs.get("headers", {}), "Authorization": "Bearer made-up-token"}}
    assert getattr(secure_client, method)(path, **kwargs).status_code == 401


def test_health_and_curator_settings_stay_open(secure_client):
    assert secure_client.get("/health").status_code == 200
    assert secure_client.get("/api/admin/settings").status_code == 200


# --- каждый видит только своё -----------------------------------------------------------------


def test_user_id_from_the_request_is_ignored(secure_client):
    elena, daria = sign_in(secure_client), sign_in(secure_client, "daria@12storeez.com")
    assert secure_client.post(
        "/api/wardrobe/sync", headers=elena, json={"user_id": "user-daria", "items": [ITEM]}).status_code == 200
    assert secure_client.post("/api/wardrobe/sync", headers=daria, json={"items": [OTHER]}).status_code == 200

    mine = secure_client.get("/api/wardrobe", headers=elena).json()
    assert mine["userId"] == "user-elena" and [item["id"] for item in mine["items"]] == ["it-1"]
    # Чужой номер в запросе не открывает чужой гардероб — и не меняет его.
    spoofed = secure_client.get("/api/wardrobe?user_id=user-daria", headers=elena).json()
    assert spoofed == mine
    theirs = secure_client.get("/api/wardrobe", headers=daria).json()
    assert theirs["userId"] == "user-daria" and [item["id"] for item in theirs["items"]] == ["it-2"]


def test_stylist_searches_the_wardrobe_of_the_token_owner(secure_client):
    elena, daria = sign_in(secure_client), sign_in(secure_client, "daria@12storeez.com")
    secure_client.post("/api/wardrobe/sync", headers=elena, json={"items": [ITEM, OTHER]})
    # Дарья подставляет номер Елены: стилист всё равно смотрит в гардероб Дарьи, а он пуст.
    answer = secure_client.post(
        "/api/recommend-outfit", headers=daria, json={"query": "Подбери образ", "user_id": "user-elena"}).json()
    assert answer.get("suggestedOutfit") is None
    assert not {"it-1", "it-2"} & set(answer.get("referencedItemIds", []))
    assert [item["id"] for item in secure_client.get("/api/wardrobe", headers=elena).json()["items"]] == ["it-1", "it-2"]


# --- демо-аккаунты и гардероб Елены --------------------------------------------------------------


def test_demo_accounts_exist_with_their_roles(secure_client):
    users = {}
    for email, password in [("elena@12storeez.com", "password123"), ("admin@12storeez.com", "adminpassword"),
                            ("daria@12storeez.com", "password123")]:
        user = secure_client.post("/api/auth/login", json={"email": email, "password": password}).json()["user"]
        users[user["id"]] = user["role"]
    assert users == {"user-elena": "user", "admin-alex": "admin", "user-daria": "user"}


def test_elena_keeps_the_wardrobe_saved_before_accounts_existed(make_client):
    # До входа интерфейс синхронизировал гардероб Елены под номером user-elena.
    before = make_client(auth_required=False, demo_accounts=False)
    assert before.post("/api/wardrobe/sync", json={"user_id": "user-elena", "items": [ITEM, OTHER]}).status_code == 200
    # Тот же сервер после включения входа: та же база и тот же индекс.
    after = make_client(auth_required=True, demo_accounts=True)
    items = after.get("/api/wardrobe", headers=sign_in(after)).json()["items"]
    assert [item["id"] for item in items] == ["it-1", "it-2"]


def test_on_a_clean_server_elena_starts_with_the_capsule_and_others_with_nothing(secure_client, capsule_json):
    elena = secure_client.get("/api/wardrobe", headers=sign_in(secure_client)).json()["items"]
    assert [item["id"] for item in elena] == [item["id"] for item in capsule_json]
    daria = secure_client.get("/api/wardrobe", headers=sign_in(secure_client, "daria@12storeez.com")).json()
    assert daria["items"] == []


def test_an_emptied_wardrobe_is_not_refilled_on_restart(make_client):
    first = make_client(auth_required=True, demo_accounts=True)
    first.post("/api/wardrobe/sync", headers=sign_in(first), json={"items": []})
    second = make_client(auth_required=True, demo_accounts=True)
    assert second.get("/api/wardrobe", headers=sign_in(second)).json()["items"] == []


def test_demo_accounts_are_created_once(make_client):
    first = make_client(auth_required=True, demo_accounts=True)
    assert _register(first).status_code == 200
    second = make_client(auth_required=True, demo_accounts=True)  # перезапуск сервера
    admin = sign_in(second, "admin@12storeez.com", "adminpassword")
    emails = [user["email"] for user in second.get("/api/auth/users", headers=admin).json()]
    assert sorted(emails) == ["admin@12storeez.com", "daria@12storeez.com", "elena@12storeez.com", "new@example.com"]


# --- гость ------------------------------------------------------------------------------------


def test_guest_gets_a_random_id_and_no_stored_wardrobe(secure_client):
    one = secure_client.post("/api/auth/guest").json()
    two = secure_client.post("/api/auth/guest").json()
    assert one["user"]["role"] == "guest" and one["user"]["id"].startswith("guest-")
    assert one["user"]["id"] != two["user"]["id"] and len(one["user"]["id"]) >= 30
    headers = {"Authorization": f"Bearer {one['token']}"}
    assert secure_client.get("/api/wardrobe", headers=headers).status_code == 403
    assert secure_client.post("/api/wardrobe/sync", headers=headers, json={"items": [ITEM]}).status_code == 403
    assert secure_client.get("/api/chats", headers=headers).status_code == 403
    assert secure_client.get("/api/saved-outfits", headers=headers).status_code == 403
    assert secure_client.get("/api/wardrobe/base-capsule", headers=headers).status_code == 200


def test_guest_chat_works_with_the_wardrobe_snapshot(secure_client, capsule_json):
    headers = guest_pass(secure_client)
    answer = secure_client.post(
        "/api/recommend-outfit", headers=headers, json={"query": "Подбери образ в офис", "wardrobe": capsule_json})
    assert answer.status_code == 200
    outfit = answer.json()["suggestedOutfit"]
    assert outfit and {item["id"] for item in outfit["items"]} <= {item["id"] for item in capsule_json}


def test_guest_wardrobe_is_wiped_on_logout(secure_client, capsule_json):
    session = secure_client.post("/api/auth/guest").json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    secure_client.post("/api/recommend-outfit", headers=headers, json={"query": "Образ", "wardrobe": capsule_json})
    service = secure_client.app.state.service
    assert service._engine.get_items(session["user"]["id"])
    assert secure_client.post("/api/auth/logout", headers=headers).status_code == 204
    assert service._engine.get_items(session["user"]["id"]) == []


# --- роли -------------------------------------------------------------------------------------


def test_only_admin_lists_users_and_changes_roles(secure_client):
    elena, admin = sign_in(secure_client), sign_in(secure_client, "admin@12storeez.com", "adminpassword")
    assert secure_client.get("/api/auth/users", headers=elena).status_code == 403
    assert secure_client.put("/api/auth/users/user-daria/role", headers=elena, json={"role": "admin"}).status_code == 403

    listed = secure_client.get("/api/auth/users", headers=admin).json()
    assert {user["id"] for user in listed} == {"user-elena", "admin-alex", "user-daria"}
    assert all(set(user) == {"id", "name", "email", "role"} for user in listed)

    changed = secure_client.put("/api/auth/users/user-daria/role", headers=admin, json={"role": "admin"})
    assert changed.status_code == 200 and changed.json()["role"] == "admin"
    assert secure_client.get("/api/auth/me", headers=sign_in(secure_client, "daria@12storeez.com")).json()["user"]["role"] == "admin"
    assert secure_client.put("/api/auth/users/admin-alex/role", headers=admin, json={"role": "user"}).status_code == 409
    assert secure_client.put("/api/auth/users/nobody/role", headers=admin, json={"role": "user"}).status_code == 404


# --- режим без обязательного входа (локальные прогоны) ---------------------------------------------


def test_without_required_auth_a_bad_token_is_still_rejected(client):
    assert client.get("/api/wardrobe?user_id=u1").status_code == 200
    assert client.get("/api/wardrobe?user_id=u1", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/chats").status_code == 401  # новые запросы без пропуска не работают никогда


# --- стилист под пропуском: то же поведение, что и раньше ------------------------------------------


def test_signed_in_chat_edit_and_stream_work_on_the_stored_wardrobe(secure_client, capsule_json):
    headers = sign_in(secure_client)
    assert secure_client.post("/api/wardrobe/sync", headers=headers, json={"items": capsule_json}).status_code == 200
    first = secure_client.post("/api/recommend-outfit", headers=headers, json={"query": "Подбери образ в офис"}).json()
    ids = [item["id"] for item in first["suggestedOutfit"]["items"]]
    assert ids and set(ids) <= {item["id"] for item in capsule_json}

    history = [{"sender": "user", "text": "Подбери образ в офис"},
               {"sender": "assistant", "text": first["text"], "hasOutfit": True, "itemIds": ids}]
    edited = secure_client.post(
        "/api/recommend-outfit", headers=headers, json={"query": "Замени обувь", "history": history}).json()
    assert edited["edit"]["keptItemIds"] and set(edited["edit"]["keptItemIds"]) < set(ids)

    with secure_client.stream(
        "POST", "/api/recommend-outfit/stream", headers=headers, json={"query": "Образ на прогулку"}
    ) as stream:
        body = "".join(stream.iter_text())
    assert stream.status_code == 200 and "event: result" in body and "event: error" not in body


def test_account_can_delete_itself_with_all_data(secure_client):
    session = secure_client.post(
        "/api/auth/register", json={"email": "gone@example.com", "password": "secret12", "name": "Временный"}).json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    secure_client.post("/api/wardrobe/sync", headers=headers, json={"items": [ITEM]})
    secure_client.put("/api/saved-outfits", headers=headers, json=[{"id": "look"}])
    assert secure_client.delete("/api/auth/me", headers=headers).status_code == 204

    assert secure_client.get("/api/auth/me", headers=headers).status_code == 401
    assert secure_client.post(
        "/api/auth/login", json={"email": "gone@example.com", "password": "secret12"}).status_code == 401
    assert secure_client.app.state.service._engine.get_items(session["user"]["id"]) == []
    # Почта свободна; у нового аккаунта с ней нет старых данных.
    again = secure_client.post(
        "/api/auth/register", json={"email": "gone@example.com", "password": "secret12", "name": "Новый"}).json()
    assert secure_client.get(
        "/api/saved-outfits", headers={"Authorization": f"Bearer {again['token']}"}).json() == []
    assert secure_client.delete("/api/auth/me", headers=guest_pass(secure_client)).status_code == 403
