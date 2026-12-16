"""Гардероб на сервере: синхронизация полным снимком (контракт `rag/INTEGRATION.md`).

Все запросы требуют пропуск. Чей гардероб читать и менять, определяет пропуск, а не `user_id`
из запроса; сохранённого гардероба у гостя нет.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from app.api.deps import acting_user_id, get_service, optional_principal, storage_user_id
from app.rag.base import RagEngineError
from app.services.photo_recognition import UnsupportedPhoto
from app.schemas import PhotoRecognitionResponse, WardrobeItem, WardrobeResponse, WardrobeSyncRequest
from app.services.label_ocr import read_text
from app.services.auth import Principal
from app.services.orchestrator import StylistService
from app.services.photo_recognition import MAX_PHOTO_BYTES, PHOTO_FORMATS, InvalidPhoto, decode_photo
from app.services.product_text import suggest_from_text
from app.storage.app_store import load_base_capsule

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/wardrobe", tags=["wardrobe"], dependencies=[Depends(optional_principal)])


@router.post(
    "/sync",
    summary="Заменить гардероб пользователя полным снимком и переиндексировать",
    response_description=(
        "SyncResult: revision, indexed_count, image_count, added/updated/deleted/unchanged_count, "
        "warnings, timings_ms"
    ),
)
async def sync_wardrobe(
    payload: WardrobeSyncRequest, service: StylistService = Depends(get_service),
    principal: Principal | None = Depends(optional_principal),
) -> dict[str, Any]:
    """Повторный снимок идемпотентен; отсутствующие в нём вещи удаляются из индекса;
    пустой массив очищает гардероб только этого пользователя."""
    user_id = storage_user_id(principal, payload.user_id)
    try:
        return await service.sync_wardrobe(user_id, payload.items)
    except RagEngineError as exc:
        logger.warning("Wardrobe sync failed: %s", exc)
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("", response_model=WardrobeResponse, summary="Текущий снимок гардероба на сервере")
async def get_wardrobe(
    user_id: str | None = Query(default=None, max_length=200, description="Не используется: берётся из пропуска"),
    service: StylistService = Depends(get_service),
    principal: Principal | None = Depends(optional_principal),
) -> WardrobeResponse:
    user_id = storage_user_id(principal, user_id)
    return WardrobeResponse(user_id=user_id, items=await service.get_wardrobe(user_id))


@router.get("/base-capsule", response_model=list[WardrobeItem], summary="Базовая капсула бренда")
def base_capsule() -> list[WardrobeItem]:
    return load_base_capsule()


async def _uploaded_photo(request: Request) -> Any:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in PHOTO_FORMATS:
        raise HTTPException(status_code=422, detail="Загрузите фото в формате JPEG, PNG или WebP.")
    photo = bytearray()
    async for chunk in request.stream():
        if len(photo) + len(chunk) > MAX_PHOTO_BYTES:
            raise HTTPException(status_code=413, detail="Размер фото не должен превышать 10 МБ.")
        photo.extend(chunk)
    return await run_in_threadpool(decode_photo, photo, media_type)


@router.post("/similar", response_model=list[str], summary="Найти похожие вещи по фотографии")
async def similar_photo(
    request: Request,
    user_id: str | None = Query(default=None, max_length=200, description="Не используется: берётся из пропуска"),
    service: StylistService = Depends(get_service),
    principal: Principal | None = Depends(optional_principal),
) -> list[str]:
    user_id = acting_user_id(principal, user_id)
    try:
        image = await _uploaded_photo(request)
        hits = await service.similar_photo(user_id, image, request.app.state.photo_vision)
    except InvalidPhoto as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (RagEngineError, RuntimeError, ValueError) as exc:
        logger.warning("Photo search failed: %s", exc)
        raise HTTPException(status_code=503, detail="Поиск по фото временно недоступен.") from exc
    return [str(hit["id"]) for hit in hits]


@router.post(
    "/recognize",
    response_model=PhotoRecognitionResponse,
    summary="Предложить поля гардероба по фото вещи или бирки",
    openapi_extra={"requestBody": {"required": True, "content": {
        media_type: {"schema": {"type": "string", "format": "binary"}} for media_type in PHOTO_FORMATS
    }}},
)
async def recognize_photo(request: Request, label_only: bool = False) -> PhotoRecognitionResponse:
    recognizer = request.app.state.photo_recognizer
    vision = request.app.state.photo_vision
    if recognizer is None and vision is None and not label_only:
        raise HTTPException(status_code=503, detail="Модель распознавания фото недоступна.")
    try:
        image = await _uploaded_photo(request)
        lines = await run_in_threadpool(read_text, image, dense=True) if label_only else await run_in_threadpool(read_text, image)
        suggestion = await run_in_threadpool(recognizer, image) if recognizer is not None and not label_only else None
        # CLIP отказался — спрашиваем vision-модель; она тоже умеет отказываться.
        if suggestion is None and vision is not None and not label_only:
            suggestion = await vision.suggest(image)
    except InvalidPhoto as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (RuntimeError, ValueError) as exc:
        logger.exception("Photo inference failed")
        raise HTTPException(status_code=503, detail="Не удалось запустить распознавание фото.") from exc
    if suggestion is UnsupportedPhoto.ONE_PIECE:
        return PhotoRecognitionResponse(suggestion=None, unsupported_kind="one_piece")
    if lines and (text_suggestion := await suggest_from_text(lines, request.app.state.product_reader)):
        if suggestion:
            update = text_suggestion.model_dump(exclude_none=True)
            if not (text_suggestion.title and text_suggestion.category):
                # Don't pair a title from one source with a category from another.
                update.pop("title", None)
                update.pop("category", None)
            suggestion = suggestion.model_copy(update=update)
        else:
            suggestion = text_suggestion
    return PhotoRecognitionResponse(
        suggestion=suggestion,
        message=None if suggestion is not None or label_only else
        "Не удалось определить тип вещи. Сделайте фото одной вещи на простом фоне или добавьте её вручную.",
    )
