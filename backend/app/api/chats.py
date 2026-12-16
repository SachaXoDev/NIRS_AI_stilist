"""Переписка и избранное на сервере — только для своего аккаунта; у гостя ничего не хранится.

Диалог сохраняется целиком, как его держит интерфейс: кто сохранил последним, тот и прав.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Request, Response
from starlette.concurrency import run_in_threadpool

from app.api.deps import require_account
from app.schemas import StoredChat
from app.services.auth import Principal
from app.storage.accounts import AccountStore

router = APIRouter(prefix="/api", tags=["chats"])

MAX_CHATS = 200
MAX_SAVED_OUTFITS = 200
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024  # диалог или список избранного целиком
_PHOTO_FIELDS = ("queryImage", "query_image")  # фото из чата на сервере не хранится
ChatId = Path(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._:-]+$")


def _accounts(request: Request) -> AccountStore:
    return request.app.state.accounts


def _check_size(payload: Any) -> None:
    if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Слишком большой объём данных для сохранения.")


@router.get("/chats", summary="Диалоги пользователя: сначала сохранённые последними")
async def list_chats(
    user: Principal = Depends(require_account), accounts: AccountStore = Depends(_accounts)
) -> list[dict[str, Any]]:
    return await run_in_threadpool(accounts.list_chats, user.id)


@router.put("/chats/{chat_id}", summary="Сохранить диалог целиком")
async def put_chat(
    chat: StoredChat, chat_id: str = ChatId, user: Principal = Depends(require_account),
    accounts: AccountStore = Depends(_accounts),
) -> dict[str, Any]:
    if chat.id is not None and chat.id != chat_id:
        raise HTTPException(status_code=422, detail="id диалога в теле не совпадает с адресом запроса.")
    payload = chat.model_dump(mode="json", exclude_none=True)
    payload["id"] = chat_id
    for message in payload["messages"]:
        for field in _PHOTO_FIELDS:
            message.pop(field, None)
    _check_size(payload)
    is_new = not await run_in_threadpool(accounts.has_chat, user.id, chat_id)
    if is_new and await run_in_threadpool(accounts.count_chats, user.id) >= MAX_CHATS:
        raise HTTPException(status_code=409, detail=f"Можно хранить не больше {MAX_CHATS} диалогов.")
    await run_in_threadpool(accounts.put_chat, user.id, chat_id, payload)
    return payload


@router.delete("/chats/{chat_id}", status_code=204, summary="Удалить диалог")
async def delete_chat(
    chat_id: str = ChatId, user: Principal = Depends(require_account),
    accounts: AccountStore = Depends(_accounts),
) -> Response:
    await run_in_threadpool(accounts.delete_chat, user.id, chat_id)
    return Response(status_code=204)


@router.get("/saved-outfits", summary="Избранные образы пользователя")
async def get_saved_outfits(
    user: Principal = Depends(require_account), accounts: AccountStore = Depends(_accounts)
) -> list[dict[str, Any]]:
    return await run_in_threadpool(accounts.get_saved_outfits, user.id)


@router.put("/saved-outfits", summary="Заменить список избранного целиком")
async def put_saved_outfits(
    outfits: list[dict[str, Any]] = Body(max_length=MAX_SAVED_OUTFITS),
    user: Principal = Depends(require_account), accounts: AccountStore = Depends(_accounts),
) -> list[dict[str, Any]]:
    _check_size(outfits)
    await run_in_threadpool(accounts.put_saved_outfits, user.id, outfits)
    return outfits
