"""Вход и сессии: кто делает запрос.

* Пароль хранится как `scrypt$n$r$p$соль$хеш` (стандартная библиотека, без зависимостей).
* Пропуск — случайная строка `secrets.token_urlsafe(32)`; в базе лежит только её SHA-256.
* Гость получает такой же пропуск, но не аккаунт: у него случайный номер `guest-…`,
  ничего не хранится на сервере, а гардероб живёт только в теле запроса чата.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from dataclasses import dataclass

from app.storage.accounts import AccountStore, UserRecord

ACCOUNT_TTL_S = 30 * 24 * 3600.0
GUEST_TTL_S = 24 * 3600.0
MIN_PASSWORD_LENGTH = 6
ROLES = ("user", "admin")

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s.]{2,}$")
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1

# Демо-аккаунты из интерфейса КТ-2: те же почты, пароли и номера. Номер Елены совпадает
# с тем, под которым её гардероб уже лежит на сервере, — так он остаётся за ней.
DEMO_OWNER_ID = "user-elena"
DEMO_ACCOUNTS = (
    ("user-elena", "elena@12storeez.com", "Елена Воронова", "user", "password123"),
    ("admin-alex", "admin@12storeez.com", "Александр Смирнов", "admin", "adminpassword"),
    ("user-daria", "daria@12storeez.com", "Дарья Романова", "user", "password123"),
)


class AuthError(Exception):
    """Ошибка входа или регистрации; `status` — код HTTP-ответа."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Principal:
    """Тот, от чьего имени выполняется запрос."""

    id: str
    name: str
    email: str
    role: str  # "user" | "admin" | "guest"

    @property
    def is_guest(self) -> bool:
        return self.role == "guest"

    def public(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name, "email": self.email, "role": self.role}


_PBKDF2_ROUNDS = 600_000
_HAS_SCRYPT = hasattr(hashlib, "scrypt")  # нет в сборках Python с LibreSSL


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt, secret = secrets.token_bytes(16), password.encode("utf-8")
    if _HAS_SCRYPT:
        digest = hashlib.scrypt(secret, salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
        return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"
    digest = hashlib.pbkdf2_hmac("sha256", secret, salt, _PBKDF2_ROUNDS)
    return f"pbkdf2${_PBKDF2_ROUNDS}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    secret = password.encode("utf-8")
    try:
        scheme, *params, salt, expected = stored.split("$")
        if scheme == "scrypt" and _HAS_SCRYPT:
            n, r, p = (int(value) for value in params)
            digest = hashlib.scrypt(secret, salt=base64.b64decode(salt), n=n, r=r, p=p)
        elif scheme == "pbkdf2":
            (rounds,) = params
            digest = hashlib.pbkdf2_hmac("sha256", secret, base64.b64decode(salt), int(rounds))
        else:
            return False
        return hmac.compare_digest(digest, base64.b64decode(expected))
    except (ValueError, TypeError):
        return False


# Проверяется при входе с несуществующей почтой, чтобы ответ занимал столько же времени.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(8))


def normalize_email(email: str) -> str:
    return email.strip().lower()


class LoginThrottle:
    """Не больше `limit` неудачных попыток входа на одну почту за `window_s` секунд."""

    def __init__(self, limit: int = 8, window_s: float = 600.0) -> None:
        self._limit = limit
        self._window_s = window_s
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        recent = [moment for moment in self._failures.get(key, []) if now - moment < self._window_s]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key, time.monotonic())) >= self._limit

    def fail(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._failures[key] = [*self._recent(key, now), now]

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


class AuthService:
    def __init__(self, accounts: AccountStore, *, seed_demo_accounts: bool = True) -> None:
        self._accounts = accounts
        self._throttle = LoginThrottle()
        self.created_demo_accounts = seed_demo_accounts and accounts.count_users() == 0
        if self.created_demo_accounts:
            for user_id, email, name, role, password in DEMO_ACCOUNTS:
                accounts.create_user(UserRecord(user_id, email, name, role, hash_password(password), time.time()))

    @staticmethod
    def _principal(user: UserRecord) -> Principal:
        return Principal(id=user.id, name=user.name, email=user.email, role=user.role)

    def _issue(self, principal: Principal) -> tuple[str, Principal]:
        token = secrets.token_urlsafe(32)
        ttl = GUEST_TTL_S if principal.is_guest else ACCOUNT_TTL_S
        self._accounts.create_session(token, principal.id, "guest" if principal.is_guest else "account", ttl)
        return token, principal

    def register(self, email: str, password: str, name: str) -> tuple[str, Principal]:
        email = normalize_email(email)
        if not _EMAIL_RE.match(email):
            raise AuthError(422, "Укажите почту в формате name@example.com.")
        if len(password) < MIN_PASSWORD_LENGTH:
            raise AuthError(422, f"Пароль должен быть не короче {MIN_PASSWORD_LENGTH} символов.")
        user = UserRecord(
            id=f"user-{secrets.token_hex(8)}", email=email, name=name.strip() or "Клиент", role="user",
            password_hash=hash_password(password), created_at=time.time(),
        )
        if not self._accounts.create_user(user):
            raise AuthError(409, "Пользователь с такой почтой уже зарегистрирован.")
        return self._issue(self._principal(user))

    def login(self, email: str, password: str) -> tuple[str, Principal]:
        email = normalize_email(email)
        if self._throttle.blocked(email):
            raise AuthError(429, "Слишком много попыток входа. Подождите несколько минут.")
        user = self._accounts.get_user_by_email(email)
        # Один и тот же ответ на неверную почту и неверный пароль: не подсказываем, что из них верно.
        if not verify_password(password, user.password_hash if user else _DUMMY_HASH) or user is None:
            self._throttle.fail(email)
            raise AuthError(401, "Неверная почта или пароль.")
        self._throttle.reset(email)
        return self._issue(self._principal(user))

    def guest(self) -> tuple[str, Principal]:
        return self._issue(Principal(id=f"guest-{secrets.token_hex(12)}", name="Гость", email="", role="guest"))

    def resolve(self, token: str) -> Principal | None:
        """Кому принадлежит пропуск; None — пропуск неизвестен, истёк или отозван."""
        session = self._accounts.get_session(token)
        if session is None:
            return None
        if session.kind == "guest":
            return Principal(id=session.user_id, name="Гость", email="", role="guest")
        user = self._accounts.get_user(session.user_id)
        return self._principal(user) if user else None

    def logout(self, token: str) -> Principal | None:
        """Отозвать пропуск. Возвращает гостя, чтобы вызывающий стёр его временные данные."""
        session = self._accounts.delete_session(token)
        if session is not None and session.kind == "guest":
            return Principal(id=session.user_id, name="Гость", email="", role="guest")
        return None

    def delete_account(self, user_id: str) -> None:
        self._accounts.delete_user(user_id)

    # --- управление аккаунтами (панель администратора) ------------------------------

    def list_users(self) -> list[dict[str, str]]:
        return [self._principal(user).public() for user in self._accounts.list_users()]

    def set_role(self, user_id: str, role: str) -> dict[str, str]:
        if role not in ROLES:
            raise AuthError(422, "Роль может быть user или admin.")
        if not self._accounts.set_role(user_id, role):
            raise AuthError(404, "Пользователь не найден.")
        return self._principal(self._accounts.get_user(user_id)).public()  # type: ignore[arg-type]
