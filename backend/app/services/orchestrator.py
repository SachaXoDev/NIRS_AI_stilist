"""Оркестрация пайплайна стилиста (схема из `rag/INTEGRATION.md`).

    синхронизация → фильтр повода и погоды → поиск кандидатов → LLM выбирает ID
    → проверка выбора движком → (исправление LLM) → детерминированная сборка как фолбэк

Гарантии для фронтенда:
* в образ попадают только реальные вещи из гардероба пользователя, прошедшие проверку слотов;
* если обязательной категории нет, образ не выдаётся за законченный: приходит текст с
  объяснением и `missingSlots`;
* поле `source` честно говорит, кто собрал ответ: `llm`, `mock`, `fallback` или `none`.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, AsyncIterator

from app.config import Settings
from app.rag.base import (
    CORE_SLOTS,
    SLOTS,
    AnchorRejected,
    RagEngine,
    RagEngineError,
    RetrievalOutcome,
    RetrievalQuery,
    SelectionCheck,
)
from app.rag.wardrobe_rag_engine import WardrobeRagEngine
from app.schemas import (
    CATEGORY_LABELS_RU,
    CATEGORY_ORDER,
    OutfitAlternative,
    OutfitLook,
    RecommendContext,
    RecommendRequest,
    ReplyLanguage,
    RecommendResponse,
    ResponseMeta,
    RuntimeSettings,
    WardrobeItem,
)
from app.services.analysis import (
    QueryAnalysis, accepted_outfit_alternative, accepts_alternative, analyze_query, is_actionable_advice,
    is_generic_advice, is_outfit_query, is_outfit_retry, is_outfit_revision, latest_outfit_alternative,
    outfit_request_text, outfit_revision,
    small_talk_reply, starts_new_topic,
)
from app.services.editing import (
    NOTHING_TO_EDIT_TEXT, LastCard, OutfitEditor, edit_comment, find_last_card, merge_context, restyle_edit,
)
from app.services.followup import FollowUp, classify_followup, followup_in_dialogue, mentioned_garments
from app.services.llm.base import LLMClient, LLMError, last_llm_use, record_llm_use
from app.services.photo_recognition import SNEAKER_TITLE, InvalidPhoto, UnsupportedPhoto, decode_query_image
from app.services.photo_vision import PhotoVision
from app.services.prompts import PromptContext, build_conversation_messages, build_messages, build_repair_messages
from app.services.scoring import MATCH_SCORE_METHOD, match_score
from app.services.styling import styling_comment
from app.services.suitability import (
    FROST_CRITICAL_SLOTS, frost_gap_text, is_severe_frost,
    running_unsuitable_reason, unsuitable_reason,
)
from app.services.textutils import normalize
from app.services.validation import (
    MAX_TEXT_CHARS,
    ConversationText,
    DraftParseError,
    LanguageChange,
    SlotReplacement,
    parse_conversation,
    parse_draft,
    wrong_reply_script,
)
from app.storage.app_store import DEMO_USER_ID, AppStore

logger = logging.getLogger(__name__)

RUNTIME_SETTINGS_KEY = "runtime_settings"
CONVERSATION_ERROR = "Не удалось получить ответ стилиста. Попробуйте отправить вопрос ещё раз."
LANGUAGE_ACK: dict[ReplyLanguage, str] = {
    "ru": "Хорошо, буду отвечать по-русски.",
    "en": "Sure, I’ll reply in English.",
    "de": "Gern, ich antworte auf Deutsch.",
    "fr": "Bien sûr, je répondrai en français.",
    "es": "Claro, responderé en español.",
    "it": "Certo, risponderò in italiano.",
}
LANGUAGE_ERROR: dict[ReplyLanguage, str] = {
    "ru": CONVERSATION_ERROR,
    "en": "I couldn’t prepare a reply. Please try again.",
    "de": "Ich konnte keine Antwort vorbereiten. Bitte versuche es erneut.",
    "fr": "Je n’ai pas pu préparer une réponse. Réessayez, s’il vous plaît.",
    "es": "No pude preparar una respuesta. Inténtalo de nuevo.",
    "it": "Non sono riuscita a preparare una risposta. Riprova.",
}
STALE_OFFER_TEXT = "Это предложение уже не актуально. Повторите или уточните запрос на подбор."
DECLINED_OFFER_TEXT = "Хорошо, без замены. Исходные требования остаются в силе."
EMPTY_WARDROBE_TEXT = (
    "В вашем гардеробе пока нет вещей. Добавьте хотя бы верх, низ и обувь — "
    "или загрузите базовую капсулу, и я соберу образ."
)
_FALLBACK_SVG = {
    "tops": "/clothes/shirt.svg",
    "bottoms": "/clothes/palazzo.svg",
    "outerwear": "/clothes/blazer.svg",
    "shoes": "/clothes/loafers.svg",
    "accessories": "/clothes/tote.svg",
}

# Событие стрима: (имя события, полезная нагрузка)
StreamEvent = tuple[str, dict[str, Any]]


@dataclass
class _Prepared:
    ctx: PromptContext
    messages: list[dict[str, str]]
    runtime: RuntimeSettings
    debug: bool
    started: float
    warnings: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    # Вещи прошлой карточки, если новый образ — её переработка («потеплее», «наряднее»)
    previous: list[WardrobeItem] | None = None


@dataclass
class _Conversation:
    messages: list[dict[str, str]]
    text_retry_messages: list[dict[str, str]] | None
    runtime: RuntimeSettings
    reply_language: ReplyLanguage | None
    generic_advice: bool
    offer_pending: bool
    allow_cta: bool
    actionable_advice: bool
    started: float
    card: LastCard | None = None
    edit_allowed: bool = False
    unresolved_edit: bool = False
    model_intent: bool = False


@dataclass
class _Generation:
    items: list[WardrobeItem]
    attempts: int
    source: str
    text: str = ""


class StylistService:
    def __init__(
        self, settings: Settings, store: AppStore, engine: RagEngine, llm: LLMClient,
        *, conversation_llm: LLMClient | None = None, routing_llm: LLMClient | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._engine = engine
        self._llm = llm
        self._conversation_llm = conversation_llm or llm
        # Маршрутизацию намерений доверяем только основной модели: слабая запасная модель
        # уводит подбор в текстовый совет, поэтому её ответ на этот вопрос не считается решением.
        self._routing_llm = routing_llm or self._conversation_llm
        self._offer_key = secrets.token_bytes(32)

    # --- настройки куратора -------------------------------------------------------

    def get_runtime_settings(self) -> RuntimeSettings:
        defaults = {
            "mode": self._settings.rag_mode,
            "alpha": self._settings.rag_alpha,
            "visual_weight": self._settings.rag_visual_weight,
            "temperature": self._settings.llm_temperature,
            "persona_prompt": self._settings.persona_prompt,
        }
        stored = self._store.get_json(RUNTIME_SETTINGS_KEY) or {}
        try:
            return RuntimeSettings.model_validate({**defaults, **stored})
        except ValueError:
            logger.warning("Stored runtime settings are invalid; using defaults")
            return RuntimeSettings.model_validate(defaults)

    def update_runtime_settings(self, patch: dict[str, Any]) -> RuntimeSettings:
        current = self.get_runtime_settings().model_dump()
        current.update({key: value for key, value in patch.items() if value is not None})
        updated = RuntimeSettings.model_validate(current)
        self._store.set_json(RUNTIME_SETTINGS_KEY, updated.model_dump())
        return updated

    @property
    def llm_info(self) -> tuple[str, str]:
        return self._llm.provider, self._llm.model

    @property
    def engine_name(self) -> str:
        return self._engine.name

    def engine_info(self) -> dict[str, Any]:
        return self._engine.info()

    # --- гардероб -----------------------------------------------------------------

    async def sync_wardrobe(self, user_id: str, items: list[WardrobeItem]) -> dict[str, Any]:
        # Кодирование и индексация — блокирующие операции: уводим их из event loop.
        return await asyncio.to_thread(self._engine.sync, user_id, items)

    async def get_wardrobe(self, user_id: str) -> list[WardrobeItem]:
        return await asyncio.to_thread(self._engine.get_items, user_id)

    async def similar_photo(
        self, user_id: str, image: Any, vision: PhotoVision | None, *, allowed_ids: set[str] | None = None,
    ) -> list[dict[str, str | float]]:
        engine = self._engine
        if not isinstance(engine, WardrobeRagEngine):
            raise RagEngineError("Поиск по фото недоступен: нужен движок wardrobe_rag.")
        vector, category, sneakers = await asyncio.to_thread(engine.photo_search_signature, image)
        if category is UnsupportedPhoto.ONE_PIECE:
            return []
        if category is None and vision is not None:
            suggestion = await vision.suggest(image, require_title=False)
            if suggestion is not None:
                category = suggestion.category
                sneakers = category == "shoes" and bool(SNEAKER_TITLE.search(suggestion.title or ""))
        if category is None:
            return []
        return await asyncio.to_thread(
            engine.rank_photo, user_id, vector, category, sneakers=sneakers, allowed_ids=allowed_ids,
        )

    async def _recommend_photo(self, request: RecommendRequest, vision: PhotoVision | None) -> RecommendResponse:
        try:
            image = await asyncio.to_thread(decode_query_image, request.query_image or "")
        except InvalidPhoto as exc:
            return RecommendResponse(text=str(exc), source="rules")
        user_id, items, _ = await self.load_wardrobe(request, {}, [])
        hits = await self.similar_photo(user_id, image, vision, allowed_ids={item.id for item in items})
        return RecommendResponse(
            text=("Нашла похожие вещи в вашем гардеробе." if hits else
                  "Не нашла похожих вещей. Попробуйте загрузить отдельное фото одежды или обуви."),
            referenced_item_ids=[str(hit["id"]) for hit in hits],
            source="rules", meta=self._meta(),
        )

    # --- рекомендация -------------------------------------------------------------

    def _detailed_selection(self, query: str) -> bool:
        if self._engine.name != "wardrobe_rag":
            return False
        from wardrobe_rag.query_attributes import is_detailed_selection

        return is_detailed_selection(query)

    def _uses_wardrobe(self, request: RecommendRequest, prior_request: str | None) -> bool:
        context = request.context
        return bool(
            prior_request or request.anchor_item_id or request.query_image or request.mode
            or (context and (context.occasion or context.weather or context.vibe))
            or is_outfit_query(request.query)
            or self._detailed_selection(request.query)
        )

    def _accepted_alternative(self, request: RecommendRequest) -> tuple[str, OutfitAlternative] | None:
        if self._engine.name == "wardrobe_rag" and not (request.anchor_item_id or request.query_image or request.context):
            if request.chat_action in {"accept_alternative", "decline_alternative"}:
                offer = latest_outfit_alternative(request.history)
                if offer and request.offer_token and request.offer_token == offer[1].token:
                    return offer if self._valid_offer(request, *offer) else None
                return None
            if request.chat_action:
                return None
            accepted = accepted_outfit_alternative(request.query, request.history)
            if accepted and self._valid_offer(request, *accepted):
                return accepted
        return None

    def _declined_alternative(self, request: RecommendRequest) -> tuple[str, OutfitAlternative] | None:
        if len(request.history) < 4 or not is_outfit_retry(request.query):
            return None
        user, reply = request.history[-2:]
        if (user.sender != "user" or user.chat_action != "decline_alternative" or reply.sender != "assistant"
                or reply.has_outfit or reply.item_ids or reply.outfit_alternative):
            return None
        candidate = latest_outfit_alternative(request.history, before=len(request.history) - 2)
        if candidate and user.offer_token and user.offer_token == candidate[1].token:
            return candidate if self._valid_offer(request, *candidate) else None
        return None

    def _offer_token(self, user_id: str, query: str, offer: OutfitAlternative) -> str:
        payload = json.dumps([user_id, query, offer.model_dump(mode="json", exclude={"token"}, exclude_none=True)],
                             ensure_ascii=False, sort_keys=True).encode()
        nonce = offer.token[:16] if offer.token else secrets.token_hex(8)
        return nonce + hmac.new(self._offer_key, nonce.encode() + payload, hashlib.sha256).hexdigest()[:48]

    def _valid_offer(self, request: RecommendRequest, query: str, offer: OutfitAlternative) -> bool:
        expected = self._offer_token(request.user_id or DEMO_USER_ID, query, offer)
        return offer.token is not None and hmac.compare_digest(offer.token, expected)

    async def recommend(self, request: RecommendRequest, *, vision: PhotoVision | None = None) -> RecommendResponse:
        if request.query_image is not None:
            return await self._recommend_photo(request, vision)
        prior_request, accepted = _last_outfit_request(request), self._accepted_alternative(request)
        prepared = await self._prepare(request, prior_request, accepted)
        if isinstance(prepared, RecommendResponse):
            return prepared
        if isinstance(prepared, _Conversation):
            response = await self._answer_conversation(prepared)
            if isinstance(response, RecommendResponse):
                return response
            prepared = await self._model_search(request, prepared, response)
            if isinstance(prepared, RecommendResponse):
                return prepared
        generation = await self._generate(prepared)
        return self._build_response(prepared, generation)

    async def recommend_stream(
        self, request: RecommendRequest, *, vision: PhotoVision | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Диалог: status → delta* → result. Для подбора добавляется диагностика поиска."""
        if request.query_image is not None:
            yield "status", {"stage": "retrieval"}
            response = await self._recommend_photo(request, vision)
            yield "delta", {"text": response.text}
            yield "result", _dump(response)
            return
        prior_request, accepted = _last_outfit_request(request), self._accepted_alternative(request)
        model_routing = self._route_with_model(request) and not is_outfit_retry(request.query)
        follow_up = self._follow_up(request, find_last_card(request.history)) if model_routing else None
        rules_edit = isinstance(follow_up, FollowUp) and follow_up.kind in ("add", "replace", "warmer", "cold_feedback")
        if request.chat_action == "search_wardrobe" or (
            request.chat_action != "decline_alternative"
            and (accepted or (request.chat_action is None and (
                rules_edit or (not model_routing and self._uses_wardrobe(request, prior_request))
            )))
        ):
            yield "status", {"stage": "retrieval"}
        prepared = await self._prepare(request, prior_request, accepted)
        if isinstance(prepared, _Conversation):
            yield "status", {"stage": "generation", "scope": "conversation"}
            response = await self._answer_conversation(prepared)
            if isinstance(response, RecommendResponse):
                yield "delta", {"text": response.text}
                yield "result", _dump(response)
                return
            yield "status", {"stage": "retrieval"}
            prepared = await self._model_search(request, prepared, response)
        if isinstance(prepared, RecommendResponse):
            if "retrievalMs" in prepared.timings and prepared.retrieval is not None:
                yield "retrieval", prepared.retrieval
            yield "delta", {"text": prepared.text}
            yield "result", _dump(prepared)
            return

        yield "retrieval", _retrieval_payload(prepared.ctx.outcome, full=prepared.debug)
        yield "status", {"stage": "generation", "scope": "outfit"}

        raw_parts: list[str] = []
        stream_error: str | None = None
        llm_started = time.perf_counter()
        try:
            async for chunk in self._llm.stream(
                prepared.messages, context=prepared.ctx,
                temperature=prepared.runtime.temperature,
            ):
                raw_parts.append(chunk)
        except LLMError as exc:
            stream_error = str(exc)
            logger.warning("LLM stream failed: %s", exc)
        prepared.timings["llmMs"] = _ms_since(llm_started)

        yield "status", {"stage": "validation"}
        generation = await self._generate(
            prepared, first_raw="".join(raw_parts), first_error=stream_error
        )
        response = self._build_response(prepared, generation)
        yield "delta", {"text": response.text}
        yield "result", _dump(response)

    # --- шаги пайплайна -----------------------------------------------------------

    def _meta(
        self, *, attempts: int = 0, revision: str = "", occasion: str = "", searched: bool = True,
        llm: LLMClient | None = None,
    ) -> ResponseMeta:
        # Клиент с запасной моделью отмечает, кто ответил на самом деле; иначе — настроенная модель.
        provider, model = last_llm_use() or ((llm.provider, llm.model) if llm else self.llm_info)
        return ResponseMeta(
            llm_provider=provider,
            llm_model=model,
            llm_attempts=attempts,
            retriever=self._engine.name if searched else None,
            wardrobe_revision=revision,
            occasion=occasion,
            match_score_method=MATCH_SCORE_METHOD if searched else "",
        )

    def _route_with_model(self, request: RecommendRequest) -> bool:
        return (self._settings.llm_intent_routing and self._conversation_llm.provider != "mock"
                and not (request.context or request.anchor_item_id or request.query_image or request.mode))

    async def _prepare(
        self, request: RecommendRequest, prior_request: str | None,
        accepted: tuple[str, OutfitAlternative] | None,
    ) -> _Prepared | _Conversation | RecommendResponse:
        started = time.perf_counter()
        runtime = self.get_runtime_settings()
        if request.chat_action == "search_wardrobe":
            return await self._search(request, request.query, request.context, runtime, started)
        if request.chat_action and not accepted:
            return RecommendResponse(text=STALE_OFFER_TEXT, source="rules", meta=self._meta(searched=False))
        if request.chat_action == "decline_alternative":
            return RecommendResponse(text=DECLINED_OFFER_TEXT, source="rules", meta=self._meta(searched=False))

        if not accepted and is_generic_advice(request.query) and not self._uses_wardrobe(request, prior_request):
            return self._conversation(request, runtime, started, model_intent=self._route_with_model(request))

        context = request.context
        effective_query = request.query
        if not (request.anchor_item_id or request.query_image or context):
            if declined := self._declined_alternative(request):
                query, offer = declined
                return await self._search(request, query, offer.context, runtime, started)
            effective_query = outfit_request_text(request.query, request.history)
            if is_outfit_retry(request.query):
                latest = latest_outfit_alternative(request.history)
                if latest and self._valid_offer(request, *latest):
                    effective_query, offer = latest
                    context = offer.context
        alternative = None
        if accepted:
            effective_query, alternative = accepted
            context = alternative.context
            prior_request = None  # This continues the offer, not an older completed card.

        # Правка последней карточки или вопрос о ней — отдельная ветка: остальной образ не трогаем.
        card = None if alternative else find_last_card(request.history)
        model_routing = self._route_with_model(request) and not (accepted or is_outfit_retry(request.query))
        follow_up = None if alternative else self._follow_up(request, card)
        if isinstance(follow_up, RecommendResponse):
            return follow_up
        if follow_up is not None and follow_up.kind == "restore":
            return await OutfitEditor(self).restore(request, card, started)
        if follow_up is not None and card is not None:
            if follow_up.kind != "ask_item" or not model_routing:
                return await OutfitEditor(self).run(request, follow_up, card, runtime, started)
        if model_routing:
            return self._conversation(
                request, runtime, started, card=card, model_intent=True,
                unresolved_edit=follow_up is not None and follow_up.kind == "ask_item",
            )

        if not alternative and not self._uses_wardrobe(request, prior_request):
            return self._conversation(request, runtime, started)

        return await self._search(request, effective_query, context, runtime, started,
                                  prior_request=prior_request, card=card, alternative=alternative)

    async def _model_search(
        self, request: RecommendRequest, conversation: _Conversation, decision: SlotReplacement | None,
    ) -> _Prepared | RecommendResponse:
        if decision is not None:
            assert conversation.card is not None
            return await OutfitEditor(self).run(
                request, FollowUp(kind="replace", slot=decision.slot, operation="replace"),
                conversation.card, conversation.runtime, conversation.started, model_replacement=decision.replacement or "",
            )
        return await self._search(request, request.query, request.context, conversation.runtime, conversation.started)

    async def _search(
        self, request: RecommendRequest, effective_query: str, context: RecommendContext | None,
        runtime: RuntimeSettings, started: float, *, prior_request: str | None = None,
        card: LastCard | None = None, alternative: OutfitAlternative | None = None,
    ) -> _Prepared | RecommendResponse:
        occasion, warmer = outfit_revision(request.query, prior_request)
        if occasion and not (context and context.occasion):
            context = (context or RecommendContext()).model_copy(update={"occasion": occasion})

        timings: dict[str, float] = {}
        warnings: list[str] = []
        user_id, items, exclude = await self.load_wardrobe(request, timings, warnings)
        analysis = analyze_query(effective_query, context, items)
        if prior_request and card is not None and not starts_new_topic(request.query) and not request.query_image:
            analysis = merge_context(request.model_copy(update={"context": context}), card, items)
        elif prior_request and analysis.temperature_c is None:
            analysis.temperature_c = analyze_query(prior_request).temperature_c
        unsuitable = {item.id: reason for item in items if (reason := unsuitable_reason(item, analysis))}

        def alternative_unavailable() -> RecommendResponse:
            assert alternative is not None
            return RecommendResponse(
                text="Предложенная вещь больше недоступна или не подходит под условия. "
                     "Укажите другую замену или повторите исходный запрос.",
                missing_slots=[alternative.slot], warnings=_unique(warnings),
                timings={**timings, "totalMs": _ms_since(started)},
                meta=self._meta(occasion=analysis.occasion_label, searched=False),
            )

        if alternative:
            from wardrobe_rag.query_attributes import query_conditions, required_type_in_slot

            if not any(required_type_in_slot(c, alternative.slot) for c in query_conditions(effective_query)):
                return alternative_unavailable()
            if not any(item.id == alternative.item_id and item.category == alternative.slot
                       and item.id not in unsuitable and item.id not in exclude for item in items):
                return alternative_unavailable()

        if not items:
            timings["totalMs"] = _ms_since(started)
            return RecommendResponse(
                text=EMPTY_WARDROBE_TEXT,
                source="none",
                missing_slots=list(CORE_SLOTS),
                warnings=_unique(warnings),
                timings=timings,
                meta=self._meta(),
            )

        known_ids = {item.id for item in items}
        anchor = alternative.item_id if alternative else request.anchor_item_id or next(iter(analysis.anchor_item_ids), None)
        if anchor is not None and anchor not in known_ids:
            if alternative:
                return alternative_unavailable()
            warnings.append(f"Якорной вещи {anchor} нет в гардеробе — подбор без неё")
            anchor = None
        if anchor in unsuitable:
            warnings.append(f"Якорная вещь {anchor} не подходит: {unsuitable[anchor]}. Подбор без неё.")
            anchor = None
        if unsuitable:
            warnings.append(f"Исключено вещей по поводу или погоде: {len(unsuitable)}")
            exclude.extend(unsuitable)

        query = RetrievalQuery(
            user_id=user_id,
            query=effective_query,
            mode=request.mode or runtime.mode,
            alpha=request.alpha if request.alpha is not None else runtime.alpha,
            visual_weight=(
                request.visual_weight if request.visual_weight is not None else runtime.visual_weight
            ),
            occasion=(analysis.occasion if analysis.occasion in {"beach", "running"}
                      else (context.occasion if context else None)),
            weather=context.weather if context else None,
            vibe=context.vibe if context else None,
            anchor_item_id=anchor,
            alternative_slot=alternative.slot if alternative else None,
            exclude_item_ids=exclude,
            query_image=request.query_image,
            require_outerwear=warmer,
            temperature_c=analysis.temperature_c,
        )
        phase = time.perf_counter()
        try:
            outcome = await asyncio.to_thread(self._engine.retrieve, query)
        except AnchorRejected as exc:
            if alternative:
                return alternative_unavailable()
            warnings.append(
                f"Якорная вещь {anchor} не подходит под ограничения запроса (например, по погоде), "
                f"подбор выполнен без неё: {exc}"
            )
            if anchor is not None:
                query.exclude_item_ids.append(anchor)
            query.anchor_item_id = None
            outcome = await asyncio.to_thread(self._engine.retrieve, query)
        timings["retrievalMs"] = _ms_since(phase)
        warnings.extend(outcome.warnings)

        assembly: SelectionCheck | None = None
        if not outcome.missing_slots:
            assembly = await asyncio.to_thread(self._engine.assemble, outcome)
            problems = _activity_errors(assembly.items, analysis)
            if problems:
                assembly = replace(assembly, valid=False, complete=False, violations=[*assembly.violations, *problems])
            warnings.extend(assembly.warnings)
        if assembly is None or not assembly.complete:
            # Не выдаём неполный комплект за законченный образ.
            missing = outcome.missing_slots or (assembly.missing_slots if assembly else [])
            if assembly is not None:
                warnings.extend(assembly.violations)
            timings["totalMs"] = _ms_since(started)
            eligible = [item for item in items if item.id not in exclude]
            gap, replacement = _missing_requested_types(outcome, missing, eligible) if not alternative else ("", None)
            offer = None
            if replacement:
                offer = OutfitAlternative(
                    item_id=replacement.id, slot=replacement.category, context=context,
                    query=effective_query if request.chat_action == "search_wardrobe" or effective_query != request.query else None,
                )
                offer.token = self._offer_token(user_id, effective_query, offer)
            return RecommendResponse(
                text=gap or _incomplete_text(missing, outcome,
                                             unsuitable_slots={item.category for item in items if item.id in unsuitable}),
                outfit_alternative=offer,
                source="none",
                missing_slots=missing,
                warnings=_unique(warnings),
                timings=timings,
                meta=self._meta(revision=outcome.revision, occasion=analysis.occasion_label),
                retrieval=_retrieval_payload(outcome, full=True) if request.debug else None,
            )

        ctx = PromptContext(
            query=effective_query,
            analysis=analysis,
            outcome=outcome,
            assembly=assembly,
            history=request.history,
            generate_comment=self._settings.llm_intent_routing and self._llm.provider != "mock",
        )
        previous = None
        if prior_request and card is not None:
            current = {item.id: item for item in items}
            # Сравниваем только если прошлый образ целиком есть в текущем гардеробе.
            if all(item_id in current for item_id in card.item_ids):
                previous = [current[item_id] for item_id in card.item_ids]
        return _Prepared(
            ctx=ctx,
            messages=build_messages(ctx, runtime.persona_prompt),
            runtime=runtime,
            debug=request.debug,
            started=started,
            warnings=warnings,
            timings=timings,
            previous=previous,
        )

    def _follow_up(
        self, request: RecommendRequest, card: LastCard | None
    ) -> FollowUp | RecommendResponse | None:
        """Правка/вопрос о последней карточке, готовый ответ «нечего менять» или None — обычный путь."""
        follow_up = classify_followup(request.query)
        if follow_up is not None and follow_up.kind == "restore":
            return follow_up
        if card is not None and follow_up is not None and follow_up.kind == "warmer":
            return follow_up  # «потеплее образ» — правка, даже если слово «образ» похоже на новый подбор
        if starts_new_topic(request.query) or self._detailed_selection(request.query):
            return None  # «подбери образ…», «с чем носить…» — прошлая карточка ни при чём
        if follow_up is None and card is not None and len(request.history) >= card.index + 3:
            follow_up = followup_in_dialogue(request.query, request.history, len(request.history))
        if follow_up is None or card is not None:
            return follow_up
        if any(message.has_outfit for message in request.history):
            return None  # карточка была, но клиент не прислал ID: прежнее поведение без правки по ID
        if follow_up.slot is None:
            return None  # «мне будет комфортно?» без образа — обычный разговор
        return RecommendResponse(
            text=NOTHING_TO_EDIT_TEXT, source="none",
            timings={"totalMs": 0.0}, meta=self._meta(searched=False),
        )

    async def load_wardrobe(
        self, request: RecommendRequest, timings: dict[str, float], warnings: list[str]
    ) -> tuple[str, list[WardrobeItem], list[str]]:
        """Синхронизировать присланный снимок и вернуть (user_id, вещи запроса, исключённые id)."""
        user_id = request.user_id or DEMO_USER_ID
        if request.wardrobe is not None:
            phase = time.perf_counter()
            report = await self.sync_wardrobe(user_id, request.wardrobe)
            timings["syncMs"] = _ms_since(phase)
            warnings.extend(report.get("warnings", []))

        items = await self.get_wardrobe(user_id)
        exclude: list[str] = []
        if request.wardrobe is None and request.wardrobe_ids:
            wanted = set(request.wardrobe_ids)
            unknown = sorted(wanted - {item.id for item in items})
            if unknown:
                warnings.append(
                    f"{len(unknown)} из {len(wanted)} id нет в синхронизированном гардеробе "
                    f"пользователя ({', '.join(unknown[:5])}): передайте вещи целиком в поле "
                    "wardrobe или вызовите POST /api/wardrobe/sync"
                )
            exclude = [item.id for item in items if item.id not in wanted]
            items = [item for item in items if item.id in wanted]
        return user_id, items, exclude

    def _conversation(
        self, request: RecommendRequest, runtime: RuntimeSettings, started: float,
        *, card: LastCard | None = None, model_intent: bool = False,
        unresolved_edit: bool = False,
    ) -> _Conversation:
        last = request.history[-1] if request.history else None
        advice = is_generic_advice(request.query)
        new_topic = starts_new_topic(request.query) and not is_outfit_retry(request.query)
        pending = (not new_topic and bool(last and last.sender == "assistant" and last.outfit_alternative)) or (
            accepts_alternative(request.query) and any(turn.outfit_alternative for turn in request.history)
        )
        edit_allowed = bool(model_intent and card and card.index == len(request.history) - 1
                            and not (advice or pending or new_topic))

        def messages(*, text_only: bool = False) -> list[dict[str, str]]:
            return build_conversation_messages(
                request.query, request.history, runtime.persona_prompt, reply_language=request.reply_language,
                search_allowed=not (advice or pending or unresolved_edit), text_only=text_only,
                model_intent=model_intent, edit_allowed=edit_allowed, model_name=self._conversation_llm.model,
            )
        return _Conversation(
            messages=messages(),
            text_retry_messages=messages(text_only=True) if advice or request.reply_language else None,
            reply_language=request.reply_language, generic_advice=advice,
            runtime=runtime, started=started, offer_pending=pending,
            allow_cta=not (pending or unresolved_edit) and not small_talk_reply(request.query)
            and not accepts_alternative(request.query),
            actionable_advice=is_actionable_advice(request.query),
            card=card, edit_allowed=edit_allowed,
            unresolved_edit=unresolved_edit,
            model_intent=model_intent,
        )

    @staticmethod
    def _rules_allow_search(prepared: _Conversation) -> bool:
        """Без модели запрос считается подбором, только если он действительно про образ."""
        query = prepared.messages[-1]["content"] if prepared.messages else ""
        return is_outfit_query(query) and not (prepared.offer_pending or prepared.unresolved_edit)

    async def _first_decision(self, prepared: _Conversation) -> str | None:
        """Сырой ответ модели на разговорный запрос; None — подбираем образ по правилам."""
        decision_llm = self._routing_llm if prepared.model_intent else self._conversation_llm
        record_llm_use(decision_llm.provider, decision_llm.model)
        try:
            return await decision_llm.complete(
                prepared.messages, context=None, temperature=prepared.runtime.temperature,
            )
        except LLMError as exc:
            if prepared.model_intent and self._rules_allow_search(prepared):
                logger.warning("Маршрутизация намерений недоступна (%s); подбираем образ по правилам", exc)
                return None
            if decision_llm is self._conversation_llm:
                raise
            logger.warning("Маршрутизация намерений недоступна (%s); отвечает запасная модель", exc)
            return await self._conversation_llm.complete(
                prepared.messages, context=None, temperature=prepared.runtime.temperature,
            )

    async def _answer_conversation(self, prepared: _Conversation) -> RecommendResponse | SlotReplacement | None:
        """Return a reply, a checked edit intent, or an argument-free request to search."""
        llm_started = time.perf_counter()
        warnings: list[str] = []
        source = "mock" if self._conversation_llm.provider == "mock" else "llm"
        attempts = 1
        language = None
        cta = False
        try:
            raw = await self._first_decision(prepared)
            if raw is None:
                return None
            decision = parse_conversation(raw)
            wrong_script = isinstance(decision, ConversationText) and source == "llm" and (
                wrong_reply_script(decision.text, prepared.reply_language)
            )
            if wrong_script or (decision is None and prepared.generic_advice):
                assert prepared.text_retry_messages is not None
                attempts += 1
                raw = await self._conversation_llm.complete(
                    prepared.text_retry_messages, context=None, temperature=prepared.runtime.temperature,
                )
                decision = parse_conversation(raw)
                if not isinstance(decision, ConversationText):
                    raise DraftParseError("Ожидался только текстовый ответ")
                if wrong_reply_script(decision.text, prepared.reply_language):
                    raise DraftParseError("Письменность ответа не соответствует выбранному языку")
            if isinstance(decision, LanguageChange):
                language = decision.language
                text, source = LANGUAGE_ACK[language], "rules"
            elif isinstance(decision, ConversationText):
                text = decision.text
                cta = prepared.allow_cta and (
                    prepared.actionable_advice if decision.can_search_wardrobe is None else decision.can_search_wardrobe
                )
            elif isinstance(decision, SlotReplacement):
                query = normalize(prepared.messages[-1]["content"])
                phrase = normalize(decision.replacement or "")
                if not prepared.edit_allowed or (phrase and not re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", query)):
                    raise DraftParseError("Правка не соответствует текущей реплике или карточке")
                if phrase:
                    if self._engine.name != "wardrobe_rag":
                        raise DraftParseError("Движок не поддерживает проверку условий замены")
                    from wardrobe_rag.query_attributes import query_conditions

                    conditions = query_conditions(f"замени на {phrase}", decision.slot)
                    if not any(c.slot == decision.slot and not c.preferred and not c.exclude for c in conditions):
                        text = "Уточните, на какой тип вещи заменить текущую."
                        source = "rules"
                    else:
                        return decision
                elif mentioned_garments(query):
                    text = "Уточните, какая именно вещь нужна взамен."
                    source = "rules"
                else:
                    return decision
            elif prepared.offer_pending:
                text = "Подтвердите актуальное предложение или уточните новый запрос на подбор."
                source = "rules"
            elif prepared.unresolved_edit:
                text = "Уточните, какую вещь изменить в текущем образе и на что её заменить."
                source = "rules"
            else:
                return None
        except (LLMError, DraftParseError) as exc:
            logger.warning("Conversation LLM failed: %s", exc)
            text = ""
        if not text:
            source = "fallback"
            warnings.append("Языковая модель не вернула ответ на разговорный запрос")
            text = LANGUAGE_ERROR[prepared.reply_language] if prepared.reply_language else CONVERSATION_ERROR
        return RecommendResponse(
            text=text, source=source, warnings=warnings,
            reply_language=language, can_search_wardrobe=cta,
            timings={"llmMs": _ms_since(llm_started), "totalMs": _ms_since(prepared.started)},
            meta=self._meta(attempts=attempts, searched=False, llm=self._conversation_llm),
        )

    async def _review(
        self, raw: str, ctx: PromptContext
    ) -> tuple[list[WardrobeItem], list[str], str]:
        """Разобрать ответ LLM и проверить выбранные id движком поиска."""
        try:
            draft = parse_draft(raw)
        except DraftParseError as exc:
            return [], [str(exc)], ""
        if draft.outfit is None or not draft.outfit.item_ids:
            return [], ["выбери вещи в outfit.item_ids"], ""
        check = await asyncio.to_thread(
            self._engine.validate_selection, draft.outfit.item_ids, ctx.outcome
        )
        if check.stale:
            raise RagEngineError(
                "Гардероб изменился, пока стилист подбирал образ. Повторите запрос."
            )
        errors = list(check.violations)
        errors.extend(_activity_errors(check.items, ctx.analysis))
        if check.missing_slots:
            errors.append(
                "в образе не заполнены обязательные слоты: " + ", ".join(check.missing_slots)
            )
        return check.items, errors, draft.text[:MAX_TEXT_CHARS] if ctx.generate_comment and not errors else ""

    async def _generate(
        self,
        prepared: _Prepared,
        *,
        first_raw: str | None = None,
        first_error: str | None = None,
    ) -> _Generation:
        """Генерация с проверкой: попытка → (исправление)* → детерминированный фолбэк."""
        ctx = prepared.ctx
        provider = self._llm.provider
        messages = prepared.messages
        max_attempts = 1 + self._settings.llm_max_repairs
        attempts = 0
        raw = first_raw
        llm_down = first_error is not None
        llm_started = time.perf_counter()
        spent_before = prepared.timings.get("llmMs", 0.0)

        try:
            while attempts < max_attempts and not llm_down:
                attempts += 1
                if raw is None:
                    try:
                        raw = await self._llm.complete(
                            messages, context=ctx, temperature=prepared.runtime.temperature
                        )
                    except LLMError as exc:
                        logger.warning("LLM call failed: %s", exc)
                        llm_down = True
                        break
                items, errors, text = await self._review(raw, ctx)
                if not errors:
                    source = "mock" if provider == "mock" else "llm"
                    return _Generation(_sort_items(items), attempts, source, text)
                logger.info("LLM draft rejected (attempt %d): %s", attempts, errors)
                messages = build_repair_messages(prepared.messages, raw, errors)
                raw = None
        finally:
            # Время, проведённое в LLM и проверках сверх стрима
            prepared.timings["llmMs"] = spent_before + _ms_since(llm_started)

        prepared.warnings.append(
            "LLM недоступна — образ собран детерминированно, без модели"
            if llm_down
            else "Ответ LLM не прошёл проверку — образ собран детерминированно, без модели"
        )
        check = await asyncio.to_thread(
            self._engine.validate_selection, [item.id for item in ctx.assembly.items], ctx.outcome,
        )
        if not check.complete:
            raise RagEngineError("Гардероб изменился, пока стилист подбирал образ. Повторите запрос.")
        if _activity_errors(check.items, ctx.analysis):
            raise RagEngineError("Резервный комплект не подходит для пробежки. Повторите запрос.")
        return _Generation(_sort_items(check.items), attempts, "fallback")

    def _build_response(self, prepared: _Prepared, generation: _Generation) -> RecommendResponse:
        ctx = prepared.ctx
        outcome = ctx.outcome
        prepared.timings["totalMs"] = _ms_since(prepared.started)
        common: dict[str, Any] = {
            "source": generation.source,
            "warnings": _unique(prepared.warnings),
            "timings": {key: round(value, 1) for key, value in prepared.timings.items()},
            "meta": self._meta(
                attempts=generation.attempts,
                revision=outcome.revision,
                occasion=ctx.analysis.occasion_label,
            ),
            "retrieval": _retrieval_payload(outcome, full=True) if prepared.debug else None,
        }

        items = [with_image(item) for item in generation.items]
        edit = restyle_edit(prepared.previous, items) if prepared.previous is not None else None
        text = (edit_comment(prepared.previous, items, edit) if prepared.previous is not None and edit is not None
                else generation.text or styling_comment(items, ctx.analysis))
        outfit = OutfitLook(
            id=f"outfit-{uuid.uuid4().hex[:12]}",
            title=f"Образ · {ctx.analysis.occasion_label}",
            description=text,
            occasion=ctx.analysis.occasion_label,
            items=items,
            stylist_reasoning="",
            match_score=match_score(generation.items, outcome),
            confidence_tips=[],
        )
        return RecommendResponse(
            text=text,
            suggested_outfit=outfit,
            referenced_item_ids=[item.id for item in items],
            edit=edit,
            **common,
        )


def _last_outfit_request(request: RecommendRequest) -> str | None:
    """Короткую правку связываем только с запросами, для которых была карточка."""
    if not request.history or not is_outfit_revision(request.query):
        return None
    previous = None
    for user, reply in zip(request.history, request.history[1:]):
        if user.sender == "user" and reply.sender == "assistant" and reply.has_outfit:
            if previous is None or is_outfit_query(user.text):
                previous = user.text
    return previous


def _activity_errors(items: list[WardrobeItem], analysis: QueryAnalysis) -> list[str]:
    return [f"{item.title}: {reason}" for item in items if (reason := running_unsuitable_reason(item, analysis))]


def _missing_requested_types(
    outcome: RetrievalOutcome, missing: list[str], items: list[WardrobeItem],
) -> tuple[str, WardrobeItem | None]:
    if outcome.engine != "wardrobe_rag":
        return "", None
    from wardrobe_rag.constraints import item_violations
    from wardrobe_rag.query_attributes import attribute_violations, query_conditions
    from wardrobe_rag.schemas import QueryContext, RetrievalRequest, WardrobeItem as IndexedItem

    conditions = query_conditions(outcome.query)
    requested = tuple(c for c in conditions if c.kind == "type" and c.slot in missing
                      and not c.preferred and not c.exclude)
    if not requested:
        return "", None
    labels = "; ".join(dict.fromkeys(" или ".join((c.value, *c.alternatives)) for c in requested))
    text = f"В гардеробе не нашла вещей под требование: {labels}."
    slots = {c.slot for c in requested}
    if len(missing) == len(slots) == 1 and outcome.anchor_item_id is None:
        other = tuple(c for c in conditions if c not in requested)
        context = QueryContext.model_validate(outcome.context)
        request = RetrievalRequest(user_id=outcome.user_id, query=outcome.query, context=context)
        for item in items:
            if item.category not in slots:
                continue
            indexed = IndexedItem.model_validate(item.model_dump(by_alias=True))
            if attribute_violations(indexed, requested) and not item_violations(indexed, request, context, conditions=other):
                return f"{text} Хотите собрать образ с другой вещью из гардероба: «{item.title}»?", item
    return f"{text} Добавьте подходящую вещь или скажите, чем её можно заменить.", None


def _incomplete_text(
    missing: list[str], outcome: RetrievalOutcome, *, unsuitable_slots: set[str],
) -> str:
    if not missing:
        return (
            "Не получилось собрать из гардероба образ, который подходит под запрос. "
            "Попробуйте уточнить условия или добавить вещи."
        )
    labels = ", ".join(CATEGORY_LABELS_RU[slot] for slot in missing)
    if set(missing) & set(outcome.diagnostics.get("attribute_blocked_slots", [])):
        return (f"Не могу подтвердить, что вещи в этих категориях подходят под условия запроса: {labels}. "
                "Проверьте характеристики в гардеробе или уточните, какое условие можно смягчить.")
    if set(missing) & unsuitable_slots or outcome.context.get("occasion") == "beach":
        text = f"Не могу собрать подходящий образ для этого повода и погоды. Не хватает подходящих вещей: {labels}."
    else:
        text = f"Пока не могу собрать законченный образ: в гардеробе не хватает — {labels}."
    temperature = outcome.context.get("temperature_c")
    frost_slots = set(missing) & FROST_CRITICAL_SLOTS
    if frost_slots and temperature is not None and is_severe_frost(temperature):
        return f"{frost_gap_text(temperature, frost_slots)} Для улицы я бы не заменял их демисезонными вещами."
    if outcome.context.get("occasion") == "running":
        running_labels = {"tops": "спортивного верха", "bottoms": "бегового низа", "shoes": "беговых кроссовок",
                          "outerwear": "подходящей верхней одежды", "accessories": "подходящих аксессуаров"}
        gaps = ", ".join(running_labels[slot] for slot in missing)
        return f"Не могу собрать образ для пробежки: в гардеробе не хватает {gaps} под эти условия."
    if "outerwear" in missing and temperature is not None:
        text += f" При {temperature:+g}°C без верхней одежды не обойтись."
    elif "outerwear" in missing:
        text += " По погоде нужен верхний слой."
    return text + " Добавьте недостающее — и я подберу комплект."


def _retrieval_payload(outcome: RetrievalOutcome, *, full: bool) -> dict[str, Any]:
    """Диагностика поиска: целиком (панель защиты) или краткая сводка без самих вещей."""
    if full:
        return outcome.diagnostics
    keys = (
        "engine", "mode", "alpha", "visual_weight", "rrf_c", "required_slots", "missing_slots",
        "context", "anchor_item_id", "timings_ms", "wardrobe_revision", "model_fingerprint",
        "score_method",
    )
    summary = {key: outcome.diagnostics[key] for key in keys if key in outcome.diagnostics}
    summary["candidate_ids_by_slot"] = {
        slot: [candidate.item.id for candidate in outcome.candidates_by_slot.get(slot, [])]
        for slot in SLOTS
    }
    return summary


def _sort_items(items: list[WardrobeItem]) -> list[WardrobeItem]:
    order = {category: index for index, category in enumerate(CATEGORY_ORDER)}
    return sorted(items, key=lambda item: order.get(item.category, len(order)))


def with_image(item: WardrobeItem) -> WardrobeItem:
    """Как и мок на фронте, гарантируем картинку: пустой imageUrl → векторный силуэт категории."""
    if item.image_url and item.image_url.strip():
        return item
    return item.model_copy(update={"image_url": _FALLBACK_SVG[item.category]})


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _ms_since(started: float) -> float:
    return (time.perf_counter() - started) * 1000


def _dump(response: RecommendResponse) -> dict[str, Any]:
    return response.model_dump(by_alias=True, exclude_none=True)
