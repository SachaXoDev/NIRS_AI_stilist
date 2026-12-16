"""Точка входа: `uvicorn app.main:app --port 8000` (из каталога backend/)."""
from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import admin, auth, chats, recommend, wardrobe
from app.config import Settings, get_settings
from app.rag.base import RagEngine
from app.rag.factory import build_engine
from app.rag.wardrobe_rag_engine import WardrobeRagEngine
from app.services.llm.base import LLMClient
from app.services.auth import DEMO_OWNER_ID, AuthService
from app.services.llm.factory import build_llm
from app.services.orchestrator import StylistService
from app.services.photo_vision import build_photo_vision
from app.services.product_text import build_product_reader
from app.storage.app_store import DEMO_USER_ID, AppStore, load_base_capsule, load_wardrobe_file

API_VERSION = "0.3.0"
logger = logging.getLogger(__name__)


def _seed_demo_wardrobe(engine: RagEngine, settings: Settings, user_id: str = DEMO_USER_ID) -> None:
    """Демо-пользователь с базовой капсулой — чтобы запрос с одним `query` сразу работал."""
    if engine.get_items(user_id):
        return
    items = load_wardrobe_file(settings.seed_wardrobe_path) if settings.seed_wardrobe_path else load_base_capsule()
    report = engine.sync(user_id, items)
    logger.info(
        "Seeded demo wardrobe: %s items in %.0f ms (encoded %s texts, %s images)",
        report.get("indexed_count"), report.get("timings_ms", {}).get("total_ms", 0.0),
        report.get("encoded_text_count", "?"), report.get("encoded_image_count", "?"),
    )


def create_app(
    settings: Settings | None = None,
    *,
    llm: LLMClient | None = None,
    engine: RagEngine | None = None,
) -> FastAPI:
    """Фабрика приложения. `llm` и `engine` можно подменить — так устроены тесты."""
    settings = settings or get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    store = AppStore(settings.database_path)
    engine = engine or build_engine(settings, store)
    _seed_demo_wardrobe(engine, settings)
    outfit_llm = llm or build_llm(settings)
    conversation_llm = None
    if llm is None and settings.llm_provider == "openai" and settings.llm_conversation_model:
        conversation_llm = build_llm(settings.model_copy(update={"llm_model": settings.llm_conversation_model}))
    # Маршрутизация намерений — только основная модель: у FallbackLLM берём её без запасной.
    routing_llm = getattr(conversation_llm or outfit_llm, "primary", None)
    service = StylistService(
        settings=settings, store=store, engine=engine, llm=outfit_llm, conversation_llm=conversation_llm,
        routing_llm=routing_llm,
    )

    app = FastAPI(
        title=settings.app_name,
        version=API_VERSION,
        description=(
            "Бэкенд AI-стилиста 12 STOREEZ | AI LOOKBOOK: оркестрация RAG-пайплайна, "
            "интеграция LLM и валидация структурированного ответа."
        ),
    )
    app.state.settings = settings
    app.state.service = service
    app.state.accounts = store.accounts
    app.state.auth = AuthService(store.accounts, seed_demo_accounts=settings.demo_accounts)
    if app.state.auth.created_demo_accounts:
        # Первый запуск: у Елены та же базовая капсула, что интерфейс показывал ей раньше.
        # Гардероб, уже сохранённый под её номером, не трогаем.
        _seed_demo_wardrobe(engine, settings, DEMO_OWNER_ID)
    app.state.photo_recognizer = engine.recognize_photo if isinstance(engine, WardrobeRagEngine) else None
    app.state.photo_vision = build_photo_vision(settings)
    app.state.product_reader = build_product_reader(settings)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth.router)
    app.include_router(chats.router)
    app.include_router(recommend.router)
    app.include_router(wardrobe.router)
    app.include_router(admin.router)

    @app.get("/health", tags=["service"], summary="Проверка живости и текущая конфигурация")
    def health() -> dict:
        provider, model = service.llm_info
        return {
            "status": "ok",
            "version": API_VERSION,
            "llm": {
                "provider": provider,
                "model": model,
                "fallback_model": settings.llm_fallback_model or None,
            },
            "retrieval": service.engine_info(),
            "photo_vision_model": settings.photo_vision_model or None,
        }

    return app


def __getattr__(name: str) -> FastAPI:
    """`uvicorn app.main:app` получает приложение лениво: импорт модуля (например, из тестов)
    не должен грузить модели и создавать файлы в рабочем каталоге."""
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
