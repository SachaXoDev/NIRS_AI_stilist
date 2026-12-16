from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from app.config import Settings
from app.services.auth import AuthService, Principal
from app.services.orchestrator import StylistService
from app.storage.app_store import DEMO_USER_ID


def get_service(request: Request) -> StylistService:
    return request.app.state.service


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_auth(request: Request) -> AuthService:
    return request.app.state.auth


def bearer_token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() or None if scheme.lower() == "bearer" else None


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def optional_principal(request: Request, auth: AuthService = Depends(get_auth)) -> Principal | None:
    """Кто делает запрос. None — только при `AUTH_REQUIRED=false` и запросе без пропуска."""
    token = bearer_token(request)
    if token is None:
        if request.app.state.settings.auth_required:
            raise _unauthorized("Нужен вход: передайте пропуск в заголовке Authorization: Bearer.")
        return None
    principal = auth.resolve(token)
    if principal is None:
        raise _unauthorized("Пропуск недействителен или истёк. Войдите заново.")
    return principal


def require_principal(request: Request, auth: AuthService = Depends(get_auth)) -> Principal:
    """Пропуск обязателен всегда — и аккаунта, и гостя."""
    token = bearer_token(request)
    principal = auth.resolve(token) if token else None
    if principal is None:
        raise _unauthorized("Нужен вход: передайте действующий пропуск в заголовке Authorization: Bearer.")
    return principal


def require_account(principal: Principal = Depends(require_principal)) -> Principal:
    """Только вошедший пользователь: у гостя на сервере ничего не хранится."""
    if principal.is_guest:
        raise HTTPException(status_code=403, detail="Гостю это недоступно: войдите или зарегистрируйтесь.")
    return principal


def require_admin(principal: Principal = Depends(require_account)) -> Principal:
    if principal.role != "admin":
        raise HTTPException(status_code=403, detail="Нужны права администратора.")
    return principal


def acting_user_id(principal: Principal | None, claimed: str | None) -> str:
    """Номер пользователя запроса: из пропуска; `claimed` из тела — только без обязательного входа."""
    return principal.id if principal is not None else (claimed or DEMO_USER_ID)


def storage_user_id(principal: Principal | None, claimed: str | None) -> str:
    """То же для запросов к сохранённому гардеробу: гостю они закрыты."""
    if principal is not None and principal.is_guest:
        raise HTTPException(
            status_code=403, detail="Гардероб гостя не хранится на сервере: он передаётся в запросе чата."
        )
    if principal is None and not claimed:
        raise HTTPException(status_code=422, detail="Не указан пользователь.")
    return acting_user_id(principal, claimed)
