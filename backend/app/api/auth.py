"""Вход, регистрация, гостевой пропуск и управление ролями."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.api.deps import bearer_token, get_auth, get_service, require_account, require_admin, require_principal
from app.schemas import AuthResponse, AuthUser, LoginRequest, MeResponse, RegisterRequest, RoleUpdate
from app.services.auth import AuthError, AuthService, Principal
from app.services.orchestrator import StylistService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])


def _session(issued: tuple[str, Principal]) -> AuthResponse:
    token, principal = issued
    return AuthResponse(token=token, user=AuthUser(**principal.public()))


async def _call(function, *args):
    # Хеширование пароля занимает десятки миллисекунд — не держим им цикл событий.
    try:
        return await run_in_threadpool(function, *args)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


@router.post("/register", response_model=AuthResponse, summary="Создать аккаунт и сразу войти")
async def register(payload: RegisterRequest, auth: AuthService = Depends(get_auth)) -> AuthResponse:
    return _session(await _call(auth.register, payload.email, payload.password, payload.name))


@router.post("/login", response_model=AuthResponse, summary="Войти по почте и паролю")
async def login(payload: LoginRequest, auth: AuthService = Depends(get_auth)) -> AuthResponse:
    return _session(await _call(auth.login, payload.email, payload.password))


@router.post("/guest", response_model=AuthResponse, summary="Гостевой пропуск со случайным номером")
async def guest(auth: AuthService = Depends(get_auth)) -> AuthResponse:
    return _session(await _call(auth.guest))


@router.post("/logout", status_code=204, summary="Отозвать пропуск")
async def logout(
    request: Request, auth: AuthService = Depends(get_auth), service: StylistService = Depends(get_service)
) -> Response:
    """Повторный выход и выход с уже недействительным пропуском тоже дают 204."""
    token = bearer_token(request)
    departed_guest = await run_in_threadpool(auth.logout, token) if token else None
    if departed_guest is not None:
        # Снимок гардероба гостя попадал в индекс на время чата — стираем его.
        try:
            await service.sync_wardrobe(departed_guest.id, [])
        except Exception:  # noqa: BLE001 — выход не должен падать из-за очистки индекса
            logger.warning("Could not clear the wardrobe of %s", departed_guest.id, exc_info=True)
    return Response(status_code=204)


@router.get("/me", response_model=MeResponse, summary="Кто вошёл")
async def me(principal: Principal = Depends(require_principal)) -> MeResponse:
    return MeResponse(user=AuthUser(**principal.public()))


@router.delete("/me", status_code=204, summary="Удалить свой аккаунт со всеми данными")
async def delete_me(
    user: Principal = Depends(require_account), auth: AuthService = Depends(get_auth),
    service: StylistService = Depends(get_service),
) -> Response:
    """Стирает гардероб, переписку, избранное и все пропуска аккаунта. Отменить нельзя."""
    await service.sync_wardrobe(user.id, [])
    await _call(auth.delete_account, user.id)
    return Response(status_code=204)


@router.get("/users", response_model=list[AuthUser], summary="Список аккаунтов (только администратор)")
async def list_users(
    _: Principal = Depends(require_admin), auth: AuthService = Depends(get_auth)
) -> list[AuthUser]:
    return [AuthUser(**user) for user in await _call(auth.list_users)]


@router.put("/users/{user_id}/role", response_model=AuthUser, summary="Сменить роль (только администратор)")
async def set_role(
    user_id: str, payload: RoleUpdate, admin: Principal = Depends(require_admin),
    auth: AuthService = Depends(get_auth),
) -> AuthUser:
    if user_id == admin.id and payload.role != "admin":
        raise HTTPException(status_code=409, detail="Нельзя снять права администратора с самого себя.")
    return AuthUser(**await _call(auth.set_role, user_id, payload.role))
