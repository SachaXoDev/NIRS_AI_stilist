"""Interactive ShukBot demo. Run from backend/ with uvicorn scripts.kt2_guest_ui:app."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import ValidationError

from app.kt2_api import AskRequest, AskResponse, Citation, DemoSettings, QwenAnswerModel
from app.kt2_search import BM25Index
from app.services.llm.base import LLMError
from scripts.kt2_guest_run import GENERIC_PROMPT, REFUSAL, answer, load_documents


@asynccontextmanager
async def lifespan(app: FastAPI):
    corpus = Path(__file__).resolve().parents[1] / "kt2_data" / "guest_shukbot" / "corpus.json"
    app.state.index = BM25Index(load_documents(corpus))
    app.state.llm = QwenAnswerModel(DemoSettings())
    yield


app = FastAPI(title="КТ-2 · Гостевой корпус ShukBot", lifespan=lifespan)


@app.get("/", include_in_schema=False)
async def demo() -> FileResponse:
    return FileResponse(Path(__file__).with_name("kt2_guest_ui.html"), media_type="text/html")


@app.post("/api/ask", response_model=AskResponse)
async def ask(payload: AskRequest, request: Request) -> AskResponse:
    llm = request.app.state.llm
    hits = request.app.state.index.search(payload.question)
    if not hits:
        return AskResponse(answer=REFUSAL, refused=True, sources=[], hits=[], model=llm.model)
    try:
        result = await answer(payload.question, hits, llm, GENERIC_PROMPT)
    except (LLMError, ValidationError, ValueError) as exc:
        raise HTTPException(502, "Локальная модель не вернула корректный ответ. Попробуйте ещё раз.") from exc
    passages = [Citation.from_hit(hit) for hit in hits]
    by_id = {passage.id: passage for passage in passages}
    return AskResponse(answer=result["answer"], refused=result["refused"],
                       sources=[by_id[source] for source in result["cited"]], hits=passages, model=llm.model)
