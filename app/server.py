"""API HTTP (FastAPI) e entrega da interface web."""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import asdict
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .backends import (
    AnthropicClient,
    BackendError,
    BackendUnavailable,
    OllamaClient,
    OpenAIChatClient,
    OpenAICompatClient,
)
from .config import (
    PRESET_LABELS,
    PRESETS,
    PROJECT_ROOT,
    AppConfig,
    StorySettings,
    TranslationSettings,
    preset_settings,
    suggest_preset,
)
from .context_manager import ContextTooLarge
from .engine import GenerationReport, NothingToUndo, StoryEngine, TurnNotFound, create_story
from .model_library import ModelLibrary
from .ollama_manager import MODE_LABELS
from .paths import user_data_dir
from .providers import PROVIDERS, ProviderStore
from .scenarios import compose, list_scenarios
from .storage import StorageManager, StoryNotFound
from .story import Story, new_id
from .tokenizer import get_tokenizer
from .translation import (
    ArgosLibrary,
    TranslationError,
    TranslationService,
    build_display,
    fill_translations,
    passage_key,
)
from .translation.display import key as display_unit_key
from .translation.display import pending_units, translate_unit, wanted_keys
from .translation.service import narration_only
from .translation.display import js_trim

_TURN_MODES = {"do", "say", "story", "continue", "start"}
WEB_DIR = PROJECT_ROOT / "web"


def story_from_import(data) -> Story:
    """Valida um JSON exportado pelo jogo e devolve a aventura."""
    def text(value) -> bool:
        return isinstance(value, str)

    ok = (
        isinstance(data, dict)
        and text(data.get("title"))
        and all(text(data.get(k, "")) for k in ("context", "opening", "memory"))
        and isinstance(data.get("turns", []), list)
        and all(
            isinstance(t, dict) and t.get("mode") in _TURN_MODES
            and text(t.get("action_formatted")) and text(t.get("result"))
            for t in data.get("turns", [])
        )
    )
    if not ok:
        raise ValueError("Esse arquivo não é uma aventura exportada pelo AI Dungeon Classic.")
    try:
        return Story.from_dict(data)
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError(f"Aventura inválida: {exc}") from None


# -- corpos das requisições ------------------------------------------------------


class NewStoryIn(BaseModel):
    title: str = Field("", max_length=200)
    context: str = Field("", max_length=20000)
    opening: str = Field("", max_length=20000)
    memory: str = Field("", max_length=20000)
    backend: str = Field("ollama", max_length=40)
    model: str | None = Field(None, max_length=200)
    preset: str | None = Field(None, max_length=40)
    language: Literal["en", "pt"] = "en"  # idioma em que contexto/abertura/memória foram escritos
    narration_language: Literal["en", "pt"] = "en"  # idioma da geração, independente dos campos
    translate: bool = False  # jogar em português (tradução PT↔EN ligada)
    translation_engine: Literal["argos", "llm"] = "argos"
    translation_backend: str = Field("ollama", max_length=40)
    translation_model: str = Field("", max_length=200)


class ActIn(BaseModel):
    mode: Literal["do", "say", "story", "continue"]
    text: str = Field("", max_length=5000)


class InferenceIn(BaseModel):
    temperature: float | None = Field(None, ge=0, le=5)
    top_p: float | None = Field(None, ge=0, le=1)
    top_k: int | None = Field(None, ge=0, le=1000)
    repeat_penalty: float | None = Field(None, ge=0, le=5)
    repeat_last_n: int | None = Field(None, ge=-1, le=2_000_000)
    num_ctx: int | None = Field(None, ge=64, le=2_000_000)
    num_predict: int | None = Field(None, ge=1, le=8192)
    stop: list[str] | None = Field(None, max_length=16)
    keep_alive: str | None = Field(None, max_length=20)
    think: bool | None = None
    think_budget: int | None = Field(None, ge=16, le=32768)


class ContextIn(BaseModel):
    max_prompt_tokens: int | None = Field(None, ge=16, le=2_000_000)
    memory_turns: int | None = Field(None, ge=0, le=500)
    keep_opening_turns: int | None = Field(None, ge=-1, le=500)
    tokenizer: Literal["gpt2", "approx"] | None = None
    trim_turns: int | None = Field(None, ge=1, le=100)


class GenerationIn(BaseModel):
    max_retries: int | None = Field(None, ge=0, le=10)
    similarity_threshold: float | None = Field(None, ge=0, le=1)
    check_internal_repetition: bool | None = None
    raw_baseline: bool | None = None
    player_agency: Literal["off", "cut", "retry"] | None = None
    min_words: int | None = Field(None, ge=0, le=2000)
    max_extensions: int | None = Field(None, ge=0, le=10)


class PromptIn(BaseModel):
    mode: Literal["raw", "chat"] | None = None
    language: Literal["en", "pt"] | None = None
    system_prompt: str | None = Field(None, max_length=4000)


class TranslationIn(BaseModel):
    enabled: bool | None = None
    engine: Literal["argos", "llm"] | None = None
    backend: str | None = Field(None, max_length=40)
    model: str | None = Field(None, max_length=200)


class SettingsIn(BaseModel):
    reset_to_preset: str | None = None
    backend: str | None = Field(None, max_length=40)
    model: str | None = Field(None, min_length=1, max_length=200)
    inference: InferenceIn | None = None
    context: ContextIn | None = None
    generation: GenerationIn | None = None
    translation: TranslationIn | None = None
    prompt: PromptIn | None = None


class StoryPatchIn(BaseModel):
    title: str | None = Field(None, max_length=200)
    context: str | None = Field(None, max_length=20000)
    memory: str | None = Field(None, max_length=20000)
    opening: str | None = Field(None, max_length=20000)
    language: Literal["en", "pt"] = "en"
    canonical: bool = False  # edição explícita do original, sem tradução nem inferência de idioma


class TurnEditIn(BaseModel):
    action: str | None = Field(None, max_length=5000)
    result: str | None = Field(None, max_length=20000)
    action_pt: str | None = Field(None, max_length=5000)  # com tradução: substitui o inglês
    result_pt: str | None = Field(None, max_length=20000)
    action_language: Literal["en", "pt"] | None = None
    result_language: Literal["en", "pt"] | None = None
    discard_after: bool = False
    # Versão (Tentar de novo) que o formulário mostrava; outra ativa = edição recusada.
    version: int | None = Field(None, ge=0)


class VersionIn(BaseModel):
    index: int = Field(ge=0, le=100_000)


class TranslateIn(BaseModel):
    text: str = Field(max_length=20000)
    src: Literal["en", "pt"]
    tgt: Literal["en", "pt"]
    story_id: str | None = None  # usa o tradutor da aventura; sem ela, o local


class PassageTranslateIn(BaseModel):
    """Traduzir um trecho da tela (clique), com o tradutor escolhido no balão."""
    text: str = Field(min_length=1, max_length=20000)
    tgt: Literal["pt", "en"] = "pt"
    engine: Literal["argos", "llm"] = "argos"
    backend: str = Field("ollama", max_length=40)
    model: str = Field("", max_length=200)


PASSAGE_TRANSLATIONS_MAX = 2000


class LiveFeed:
    """Raciocínio e narração da geração em andamento, para o painel Raciocínio.

    O motor manda os pedaços (StoryEngine.stream_listener); a página consulta
    GET /api/live enquanto espera. Nada disso entra na história nem no contexto.
    """

    MAX_CHARS = 200_000

    def __init__(self):
        self._lock = threading.Lock()
        self.version = 0
        self.story_id: str | None = None
        self.active = False
        self.think = False
        self.attempts: list[dict[str, str]] = []
        # Ação da geração em andamento, para a página mostrá-la na história.
        self.action: dict | None = None

    def begin(self, story_id: str, think: bool) -> None:
        with self._lock:
            self.version += 1
            self.story_id, self.active, self.think, self.attempts = story_id, True, think, []
            self.action = None

    def end(self) -> None:
        with self._lock:
            self.version += 1
            self.active = False

    def event(self, event: dict) -> None:
        with self._lock:
            kind = event.get("type")
            if kind == "action":
                self.action = {"mode": event.get("mode", ""), "text": event.get("text", ""),
                               "replace": bool(event.get("replace"))}
                self.version += 1
                return
            if kind == "attempt" or not self.attempts:
                self.attempts.append({"label": event.get("label", "tentativa 1"), "thinking": "", "content": "",
                                      "note": ""})
                if kind == "attempt":
                    self.version += 1
                    return
            current = self.attempts[-1]
            if kind in ("thinking", "content") and len(current[kind]) < self.MAX_CHARS:
                current[kind] += event.get("text", "")
            elif kind == "note":
                current["note"] = event.get("text", "")
            self.version += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {"version": self.version, "story_id": self.story_id, "active": self.active,
                    "think": self.think, "action": dict(self.action) if self.action else None,
                    "attempts": [dict(a) for a in self.attempts]}


class TranslationFeed:
    """Tradução em andamento (bloco da história ou trecho clicado), para a página
    mostrar o português sendo escrito enquanto o modelo traduz."""

    def __init__(self):
        self._lock = threading.Lock()
        self.version = 0
        self._next = 0
        # Uma entrada por tradução em andamento: o bloco da história e um trecho
        # clicado podem correr juntos sem misturar o texto um do outro.
        self.streams: dict[int, dict] = {}

    def begin(self, story_id: str, key: str) -> int:
        with self._lock:
            self._next += 1
            self.version += 1
            self.streams[self._next] = {"story_id": story_id, "key": key, "text": ""}
            return self._next

    def add(self, token: int, piece: str) -> None:
        with self._lock:
            stream = self.streams.get(token)
            if stream is not None and len(stream["text"]) < 200_000:
                stream["text"] += piece
                self.version += 1

    def end(self, token: int) -> None:
        with self._lock:
            if self.streams.pop(token, None) is not None:
                self.version += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {"version": self.version, "streams": [dict(s) for s in self.streams.values()]}


class ProviderIn(BaseModel):
    base_url: str | None = Field(None, max_length=300)
    api_key: str | None = Field(None, max_length=500)


class PullIn(BaseModel):
    source: str = Field(min_length=1, max_length=200)
    alias: str | None = Field(None, max_length=100)


class DeleteModelIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ComposeIn(BaseModel):
    scenario: str = Field(max_length=40)
    character: str = Field(max_length=40)
    name: str = Field("", max_length=60)
    items: list[str] | None = Field(None, max_length=12)
    prompt_index: int | None = Field(None, ge=0)


def _filename(title: str, ext: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_title).strip("-").lower() or "aventura"
    return f"{slug[:60]}.{ext}"


def apply_settings(settings: StorySettings, patch: SettingsIn) -> StorySettings:
    if patch.reset_to_preset:
        if patch.reset_to_preset not in PRESETS:
            raise ValueError(f"Preset desconhecido: {patch.reset_to_preset}")
        # Trocar de preset não desliga a tradução; o formato do prompt muda junto.
        translation = settings.translation
        language = settings.prompt.language
        settings = preset_settings(patch.reset_to_preset)
        settings.translation = translation
        settings.prompt.language = language
    for section in ("inference", "context", "generation", "translation", "prompt"):
        values = getattr(patch, section)
        if values is None:
            continue
        target = getattr(settings, section)
        for key, value in values.model_dump(exclude_none=True).items():
            setattr(target, key, value)
    if settings.inference.num_predict >= settings.inference.num_ctx:
        raise ValueError("num_predict precisa ser menor que num_ctx.")
    if settings.inference.think and settings.inference.num_predict + settings.inference.think_budget >= settings.inference.num_ctx:
        raise ValueError("num_predict + limite do raciocínio precisa ser menor que num_ctx.")
    validate_narration_language(settings)
    return settings


def validate_narration_language(settings: StorySettings, backend=None) -> None:
    if settings.prompt.language not in ("en", "pt"):
        raise ValueError("Idioma da narração inválido; use en ou pt.")
    if settings.prompt.language != "pt":
        return
    if settings.translation.enabled:
        raise ValueError("Português direto não usa tradutor. Desligue a tradução ou escolha narração em inglês.")
    if settings.prompt.mode != "chat":
        raise ValueError("Português direto exige o formato Chat com instrução e um modelo de chat.")
    if backend is not None and not hasattr(backend, "complete_chat"):
        raise ValueError("Este backend não aceita chat; Português direto exige um backend com suporte a chat.")


def _join(*messages: str | None) -> str | None:
    text = " ".join(m for m in messages if m)
    return text or None


# -- aplicação -------------------------------------------------------------------


def create_app(
    config: AppConfig | None = None,
    backend=None,
    tokenizer=None,
    storage: StorageManager | None = None,
    backends: dict | None = None,
    ollama_manager=None,
    library: ModelLibrary | None = None,
    translation: TranslationService | None = None,
    providers: ProviderStore | None = None,
) -> FastAPI:
    """backend/tokenizer/translation fixos servem para os testes. Sem eles, cada
    aventura usa o backend e o tokenizer das suas configurações."""
    config = config or AppConfig.from_env()
    data_dir = config.data_dir or user_data_dir()
    providers = providers or ProviderStore(data_dir / "providers.json", defaults={"openai_compat": config.compat_url})

    def make_backend(pid: str):
        key, _ = providers.api_key(pid)
        url = providers.base_url(pid)
        timeout = config.request_timeout
        if pid == "openai":
            return OpenAIChatClient(url, key, name="openai", label="OpenAI", timeout=timeout)
        if pid == "anthropic":
            return AnthropicClient(key, url, timeout=timeout)
        if pid == "9router":
            return OpenAIChatClient(url, key, name="9router", label="9router", require_key=False, timeout=timeout)
        if pid == "openai_compat":
            return OpenAICompatClient(url, api_key=key or config.compat_key, timeout=timeout,
                                      send_extras=config.compat_extras)
        raise ValueError(pid)

    if backends is None:
        if backend is not None:
            backends = {"ollama": backend}
        else:
            backends = {"ollama": OllamaClient(config.ollama_url, timeout=config.request_timeout)}
            for pid in ("openai_compat", "openai", "anthropic", "9router"):
                backends[pid] = make_backend(pid)
    storage = storage or StorageManager(config.saves_dir)
    engine = StoryEngine(backends, tokenizer)
    gpt2 = tokenizer or get_tokenizer("gpt2")
    translation = translation or TranslationService(ArgosLibrary(data_dir / "translators"), backends)
    model_cache: dict[str, tuple[float, dict]] = {}

    def backend_or_400(name: str):
        if name not in backends:
            raise ValueError(f"Backend desconhecido: {name}. Disponíveis: {', '.join(backends)}")
        return backends[name]

    if library is None and hasattr(backends.get("ollama"), "pull"):
        library = ModelLibrary(backends["ollama"])

    def library_or_503() -> ModelLibrary:
        if library is None:
            raise HTTPException(503, "O gerenciamento de modelos precisa do backend Ollama.")
        return library

    app = FastAPI(title="AI Dungeon Classic", version=__version__)
    lock = threading.Lock()
    app.state.lock = lock
    app.state.engine = engine
    app.state.storage = storage
    app.state.backends = backends

    @contextmanager
    def exclusive():
        """Uma operação por vez: impede gerações simultâneas no mesmo histórico."""
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "Já existe uma geração em andamento. Aguarde.")
        # Um Parar antigo não vale para esta operação; um Parar que chegar a partir
        # daqui (ainda traduzindo a entrada, antes da geração) vale.
        engine.cancel_requested.clear()
        try:
            yield
        finally:
            lock.release()

    live = LiveFeed()
    app.state.live = live
    tfeed = TranslationFeed()
    engine.stream_listener = live.event

    def run_generation(story: Story, operation):
        """Roda a geração; se o Ollama sumiu (por exemplo, o outro programa que o
        mantinha aberto foi fechado), inicia um e tenta de novo uma vez.
        O raciocínio e a narração em andamento vão para o painel (GET /api/live)."""
        live.begin(story.id, story.settings.inference.think)
        try:
            try:
                return operation()
            except BackendUnavailable:
                if ollama_manager is None or story.backend != "ollama":
                    raise
                if ollama_manager.ensure_running() not in ("external", "system", "bundled"):
                    raise
                live.begin(story.id, story.settings.inference.think)  # a tentativa que falhou sai do painel
                return operation()
        finally:
            live.end()

    @app.post("/api/stop")
    def stop_generation():
        """Botão Parar: interrompe a geração em andamento. Fora da trava de geração
        (que está com a própria geração). No raciocínio nada é salvo; no meio da
        narração, o trecho já escrito vira o resultado do turno."""
        running = lock.locked() or live.active
        if running:
            engine.cancel_requested.set()
            # fecha a conexão da geração na hora (mesmo lendo o prompt ou na fila)
            for client in backends.values():
                if hasattr(client, "abort_generation"):
                    client.abort_generation()
        return {"stopping": running}

    @app.get("/api/live")
    def live_view(v: int = -1):
        """Geração em andamento (painel Raciocínio). Com v igual à versão atual,
        responde só {"version", "unchanged": true}, para a consulta frequente sair barata."""
        if v == live.version:
            return {"version": v, "unchanged": True}
        return live.snapshot()

    # -- tradução --------------------------------------------------------------

    def tr(settings: TranslationSettings, text: str, src: str, tgt: str, on_stream=None) -> str:
        if on_stream is None:
            return translation.translate(text, src, tgt, settings)
        return translation.translate(text, src, tgt, settings, on_stream=on_stream)

    ARGOS_FOR_ACTS = ("O TranslateGemma traduz só a narração. Para traduzir as ações na tela, baixe o "
                      "Argos em Modelos → Tradutores.")

    def act_settings(settings: TranslationSettings) -> TranslationSettings | None:
        """Quem traduz as ações do jogador na tela. Com o TranslateGemma (só
        narração), o Argos; sem o Argos baixado, ninguém (None): as ações ficam
        no original, nunca vão para o modelo de narração."""
        if not narration_only(settings):
            return settings
        if translation.library.status()["installed"]:
            return TranslationSettings(enabled=True, engine="argos")
        return None

    def refresh_display(story: Story) -> str | None:
        """Traduz o que falta para exibir. Falha vira aviso: a jogada já valeu.

        Com o TranslateGemma (lento, na CPU), a narração não é traduzida aqui: a
        resposta da jogada volta já, e a página pede a tradução em seguida, que
        aparece em tempo real (POST /translate + GET /api/translate-live)."""
        settings = story.settings.translation
        if not settings.enabled:
            return None
        try:
            acts = act_settings(settings)
            fill_translations(story, lambda text: tr(settings, text, "en", "pt"),
                              translate_act=(lambda text: tr(acts, text, "en", "pt")) if acts else None,
                              narration=not narration_only(settings), acts=acts is not None)
        except Exception as exc:  # noqa: BLE001 - nunca perder uma jogada por causa da tradução
            return f"Tradução: {getattr(exc, 'user_message', None) or exc}"
        if acts is None and pending_units(story, narration=False):
            return ARGOS_FOR_ACTS
        return None

    def payload(story: Story, report: GenerationReport | None = None, error: str | None = None):
        return {
            "story": story.to_dict(),
            "report": report.to_dict() if report else None,
            "error": error,
            "display": build_display(story) if story.settings.translation.enabled else None,
        }

    # -- erros -----------------------------------------------------------------

    @app.exception_handler(BackendError)
    async def _backend_error(request: Request, exc: BackendError):
        return JSONResponse(status_code=503, content={"error": exc.user_message, "kind": exc.kind})

    @app.exception_handler(ContextTooLarge)
    async def _context_error(request: Request, exc: ContextTooLarge):
        return JSONResponse(
            status_code=422,
            content={"error": exc.user_message, "kind": "context_too_large", "tokens": exc.tokens, "budget": exc.budget},
        )

    @app.exception_handler(StoryNotFound)
    @app.exception_handler(TurnNotFound)
    async def _not_found(request: Request, exc: LookupError):
        return JSONResponse(status_code=404, content={"error": str(exc), "kind": "not_found"})

    @app.exception_handler(ValueError)
    async def _bad_request(request: Request, exc: ValueError):
        kind = "nothing_to_undo" if isinstance(exc, NothingToUndo) else (
            "translation" if isinstance(exc, TranslationError) else "invalid")
        return JSONResponse(status_code=400, content={"error": str(exc), "kind": kind})

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException):
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail, "kind": "http"})

    # -- status, backends e presets -----------------------------------------------

    @app.get("/api/status")
    def status(backend: str = "ollama", model: str | None = None):
        st = backend_or_400(backend).status(model or config.model)
        return {
            "app_version": __version__,
            "backend": st.backend,
            "reachable": st.reachable,
            "model": st.model,
            "model_available": st.model_available,
            "backend_version": st.version,
            "message": st.message,
            "tokenizer": gpt2.name,
            "tokenizer_exact": gpt2.exact,
            "busy": lock.locked(),
        }

    def describe_backend(name: str, client, refresh: bool) -> dict:
        configured = client.configured() if hasattr(client, "configured") else True
        info = {
            "id": name,
            "label": getattr(client, "label", name),
            "kind": getattr(client, "kind", "completion"),
            "url": getattr(client, "base_url", ""),
            "configured": configured,
            "reachable": False,
            "models": [],
            "labels": {},
            "error": None,
        }
        if not configured:
            info["error"] = f"Configure a chave de API em Modelos → Provedores."
            return info
        cached = model_cache.get(name)
        if name != "ollama" and cached and not refresh and time.time() - cached[0] < 60:
            return {**info, **cached[1]}
        try:
            if hasattr(client, "list_models_labeled"):
                labeled = client.list_models_labeled()
            else:
                labeled = [{"id": m, "label": m} for m in client.list_models()]
            found = {"reachable": True, "models": [m["id"] for m in labeled],
                     "labels": {m["id"]: m["label"] for m in labeled}, "error": None}
        except Exception as exc:  # noqa: BLE001 - qualquer falha vira "fora do ar"
            found = {"reachable": False, "models": [], "labels": {},
                     "error": getattr(exc, "user_message", None) or str(exc)[:200]}
        model_cache[name] = (time.time(), found)
        return {**info, **found}

    @app.get("/api/backends")
    def list_backends(refresh: bool = False):
        """Backends e os modelos que cada um oferece (para os seletores de modelo)."""
        return {
            "backends": [describe_backend(name, client, refresh) for name, client in backends.items()],
            "default_model": config.model,
        }

    @app.get("/api/presets")
    def presets(model: str | None = None, backend: str = "ollama"):
        return {
            "presets": [{"id": k, "label": PRESET_LABELS.get(k, k), "settings": v} for k, v in PRESETS.items()],
            "suggested": suggest_preset(model or "", backend) if (model or backend != "ollama") else "classic_2019",
        }

    # -- provedores de API -------------------------------------------------------

    @app.get("/api/providers")
    def list_providers():
        return providers.public()

    @app.put("/api/providers/{pid}")
    def update_provider(pid: str, body: ProviderIn):
        if pid not in PROVIDERS:
            raise HTTPException(404, f"Provedor desconhecido: {pid}")
        providers.update(pid, body.base_url, body.api_key)
        backends[pid] = make_backend(pid)
        model_cache.pop(pid, None)
        return providers.public()

    @app.post("/api/providers/{pid}/test")
    def test_provider(pid: str):
        if pid not in backends:
            raise HTTPException(404, f"Provedor desconhecido: {pid}")
        info = describe_backend(pid, backends[pid], refresh=True)
        return {"ok": info["reachable"], "count": len(info["models"]), "sample": info["models"][:6],
                "error": info["error"]}

    # -- aventuras --------------------------------------------------------------

    @app.get("/api/stories")
    def list_stories():
        return storage.list()

    @app.get("/api/stories/latest")
    def latest_story():
        story = storage.latest()
        return payload(story) if story else {"story": None, "report": None, "error": None, "display": None}

    @app.get("/api/stories/{story_id}")
    def get_story(story_id: str):
        return payload(storage.load(story_id))

    @app.post("/api/stories")
    def new_story(body: NewStoryIn):
        with exclusive():
            backend_or_400(body.backend)
            model = (body.model or config.model).strip()
            tsettings = TranslationSettings(enabled=body.translate, engine=body.translation_engine,
                                            backend=body.translation_backend, model=body.translation_model)
            texts = {"context": body.context, "opening": body.opening, "memory": body.memory}
            story = create_story(
                body.title, texts["context"], texts["opening"], texts["memory"],
                model=model, preset=body.preset or suggest_preset(model, body.backend), backend=body.backend,
            )
            story.settings.translation = tsettings
            story.settings.prompt.language = body.narration_language
            validate_narration_language(story.settings, backend_or_400(story.backend))
            if body.language == "pt" and tsettings.enabled:
                story.sources = {k: v for k, v in texts.items() if v.strip()}
                texts = {k: tr(tsettings, v, "pt", "en") for k, v in texts.items()}
                engine.update_story(story, **texts)
                field_language = "en"
            else:
                field_language = body.language
            story.field_languages = {name: field_language for name in texts}
            try:
                report = run_generation(story, lambda: engine.start(story))  # ContextTooLarge sobe antes de salvar
            except BackendError as exc:
                # A aventura fica salva; o jogador pode gerar a abertura depois com Continuar.
                storage.save(story)
                return payload(story, error=exc.user_message)
            warning = refresh_display(story)
            storage.save(story)
            return payload(story, report, _join(None if report.accepted else report.message, warning))

    @app.post("/api/stories/{story_id}/act")
    def act(story_id: str, body: ActIn):
        with exclusive():
            story = storage.load(story_id)
            validate_narration_language(story.settings, backend_or_400(story.backend))
            text, typed = body.text, None
            if story.settings.translation.enabled and body.mode != "continue" and text.strip():
                typed = text
                text = tr(story.settings.translation, text, "pt", "en")
            report = run_generation(story, lambda: engine.act(story, body.mode, text))
            warning = None
            if report.accepted:
                if typed is not None and story.turns:
                    story.turns[-1].action_raw = typed
                    story.turns[-1].input_translation = text
                warning = refresh_display(story)
                storage.save(story)
            return payload(story, report, _join(None if report.accepted else report.message, warning))

    @app.post("/api/stories/{story_id}/retry")
    def retry(story_id: str):
        with exclusive():
            story = storage.load(story_id)
            validate_narration_language(story.settings, backend_or_400(story.backend))
            report = run_generation(story, lambda: engine.retry(story))
            warning = None
            if report.accepted:
                warning = refresh_display(story)
                storage.save(story)
            return payload(story, report, _join(None if report.accepted else report.message, warning))

    @app.post("/api/stories/{story_id}/undo")
    def undo(story_id: str):
        with exclusive():
            story = storage.load(story_id)
            engine.undo(story)
            warning = refresh_display(story)
            storage.save(story)
            return payload(story, error=warning)

    @app.delete("/api/stories/{story_id}")
    def delete_story(story_id: str):
        """Tira a aventura da lista. Ela vai para a Lixeira do Windows (dá para restaurar)."""
        with exclusive():
            where = storage.delete(story_id)
            return {"deleted": story_id, "where": where, "stories": storage.list()}

    translating = threading.Lock()  # uma tradução da história por vez

    @app.post("/api/stories/{story_id}/translate")
    def translate_story(story_id: str):
        """Traduz os blocos que ainda não têm tradução, mostrando cada um em tempo
        real (GET /api/translate-live).

        Roda fora da trava de geração: o jogador pode mandar a próxima ação enquanto
        a narração anterior é traduzida. Só a leitura e a gravação esperam a trava,
        e a gravação junta as traduções na versão mais recente da aventura."""
        if not storage.exists(story_id):
            raise StoryNotFound(f"Aventura não encontrada: {story_id}")
        if not translating.acquire(blocking=False):
            raise HTTPException(409, "Já há uma tradução em andamento.")
        warning = None
        try:
            if not lock.acquire(timeout=900):
                raise HTTPException(409, "A geração em andamento não terminou.")
            try:
                snapshot = storage.load(story_id)
            finally:
                lock.release()
            settings = snapshot.settings.translation
            done: dict[str, str] = {}
            if settings.enabled:
                acts = act_settings(settings)
                # O mais novo primeiro (é o que o jogador está esperando) e no máximo
                # um bloco lento por pedido: cada um é gravado assim que termina, e a
                # página pede o próximo. Ações pelo Argos são rápidas e vão todas.
                for unit in reversed(pending_units(snapshot, acts=acts is not None)):
                    k = display_unit_key(unit["en"])
                    unit_settings = acts if unit["kind"] == "act" else settings
                    token = tfeed.begin(story_id, k)
                    try:
                        done[k] = translate_unit(unit, lambda text, s=unit_settings, t=token: tr(
                            s, text, "en", "pt", on_stream=lambda piece: tfeed.add(t, piece)))
                    except Exception as exc:  # noqa: BLE001 - o que já foi traduzido é gravado
                        warning = f"Tradução: {getattr(exc, 'user_message', None) or exc}"
                        break
                    finally:
                        tfeed.end(token)
                    if unit_settings.engine == "llm":
                        break  # um bloco lento por pedido
                if acts is None and pending_units(snapshot, narration=False):
                    warning = warning or ARGOS_FOR_ACTS
            if not lock.acquire(timeout=900):
                raise HTTPException(409, "A geração em andamento não terminou; a tradução não foi guardada.")
            try:
                story = storage.load(story_id)
                wanted = wanted_keys(story)
                story.translations.update({k: v for k, v in done.items() if k in wanted})
                if story.settings.translation.enabled:
                    # o que ainda faltar (ações novas pelo Argos; nada lento aqui)
                    warning = warning or refresh_display(story)
                storage.save(story)
                return payload(story, error=warning)
            finally:
                lock.release()
        finally:
            translating.release()

    @app.get("/api/translate-live")
    def translate_live(v: int = -1):
        """Tradução em andamento (texto parcial), para a página mostrá-la sendo escrita."""
        if v == tfeed.version:
            return {"version": v, "unchanged": True}
        return tfeed.snapshot()

    @app.put("/api/stories/{story_id}/settings")
    def update_settings(story_id: str, body: SettingsIn):
        with exclusive():
            story = storage.load(story_id)
            before = (story.backend, story.model)
            if body.backend is not None:
                backend_or_400(body.backend)
                story.backend = body.backend
            if body.model is not None:
                story.model = body.model.strip()
            story.settings = apply_settings(story.settings, body)
            if (story.backend, story.model) != before:
                # Outro modelo, outro tokenizer: a estimativa volta a ser conservadora.
                story.settings.context.chars_per_token = 0.0
            validate_narration_language(story.settings, backend_or_400(story.backend))
            story.touch()
            warning = refresh_display(story)
            storage.save(story)
            return payload(story, error=warning)

    @app.patch("/api/stories/{story_id}")
    def update_story(story_id: str, body: StoryPatchIn):
        """Título, contexto permanente, memória e abertura (em inglês ou português)."""
        with exclusive():
            story = storage.load(story_id)
            fields = body.model_dump(exclude_none=True, exclude={"language", "canonical"})
            for name in ("context", "memory", "opening"):
                if name not in fields:
                    continue
                if fields[name] == getattr(story, name) and not body.canonical:
                    # O formulário pode enviar um campo antigo sem alterá-lo após mudar o idioma.
                    continue
                target_language = story.field_languages.get(name, "en")
                if (not body.canonical and body.language == "pt" and story.settings.translation.enabled
                        and target_language == "en" and fields[name].strip()):
                    story.sources[name] = fields[name]
                    fields[name] = tr(story.settings.translation, fields[name], "pt", "en")
                    story.field_languages[name] = "en"
                else:
                    story.sources.pop(name, None)
                    story.field_languages[name] = body.language
            warning = engine.update_story(story, **fields)
            warning = _join(warning, refresh_display(story))
            storage.save(story)
            return payload(story, error=warning)

    @app.put("/api/stories/{story_id}/turns/{turn_id}/version")
    def select_version(story_id: str, turn_id: str, body: VersionIn):
        """Escolhe qual resposta guardada (Tentar de novo) vale para o turno."""
        with exclusive():
            story = storage.load(story_id)
            engine.select_version(story, turn_id, body.index)
            warning = refresh_display(story)
            storage.save(story)
            return payload(story, error=warning)

    @app.put("/api/stories/{story_id}/turns/{turn_id}")
    def edit_turn(story_id: str, turn_id: str, body: TurnEditIn):
        with exclusive():
            story = storage.load(story_id)
            try:
                previous = story.turns[story.find_turn(turn_id)]
            except KeyError:
                raise TurnNotFound(f"Turno não encontrado: {turn_id}") from None
            if body.version is not None and body.version != previous.active_version:
                raise HTTPException(409, "A resposta deste turno foi trocada por outra versão. Abra a edição de novo.")
            action, result = body.action, body.result
            action_language = body.action_language or previous.action_language
            result_language = body.result_language or previous.result_language
            if body.action_pt and body.action_pt.strip():
                if story.settings.translation.enabled and previous.action_language == "en":
                    action = tr(story.settings.translation, body.action_pt, "pt", "en")
                    action_language = "en"
                else:
                    action, action_language = body.action_pt, "pt"
            if body.result_pt and body.result_pt.strip():
                if story.settings.translation.enabled and previous.result_language == "en":
                    result = tr(story.settings.translation, body.result_pt, "pt", "en")
                    result_language = "en"
                else:
                    result, result_language = body.result_pt, "pt"
            edited = engine.edit_turn(story, turn_id, action, result, body.discard_after)
            if action is not None:
                edited.action_language = action_language
            if result is not None:
                edited.result_language = result_language
            warning = refresh_display(story)
            storage.save(story)
            return payload(story, error=warning)

    @app.get("/api/stories/{story_id}/preview")
    def preview(story_id: str):
        """Próximo prompt (como num Continuar), sem chamar o modelo."""
        built = engine.preview(storage.load(story_id))
        return {**asdict(built), "prompt_mode": "chat" if built.messages is not None else "raw"}

    @app.get("/api/stories/{story_id}/context")
    def context_view(story_id: str):
        """Painel Contexto: trechos que o modelo recebe, com tokens e o que ficou de fora."""
        return engine.context_report(storage.load(story_id))

    @app.get("/api/stories/{story_id}/export")
    def export(story_id: str, format: Literal["txt", "json"] = "txt"):
        story = storage.load(story_id)
        if format == "json":
            content = json.dumps(story.to_dict(), ensure_ascii=False, indent=2)
            media = "application/json"
        else:
            content = story.transcript()
            media = "text/plain; charset=utf-8"
        name = _filename(story.title, format)
        headers = {"Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{quote(name)}"}
        return Response(content=content, media_type=media, headers=headers)

    @app.post("/api/stories/import")
    def import_story(body: dict):
        """Importa uma aventura exportada em JSON (por exemplo, de outra máquina)."""
        with exclusive():
            story = story_from_import(body)
            existing = {item["id"] for item in storage.list()}
            if not re.fullmatch(r"[0-9a-f]{32}", story.id) or story.id in existing:
                story.id = new_id()
            story.touch()
            storage.save(story)
            return payload(story)

    # -- tradutores --------------------------------------------------------------

    @app.post("/api/translate")
    def translate_text(body: TranslateIn):
        settings = storage.load(body.story_id).settings.translation if body.story_id else TranslationSettings()
        return {"text": tr(settings, body.text, body.src, body.tgt)}

    @app.post("/api/stories/{story_id}/passages/translate")
    def translate_passage(story_id: str, body: PassageTranslateIn):
        """Traduz um trecho clicado na tela e guarda a tradução na aventura.

        Vale também para aventuras em inglês direto: a tradução é só para ler,
        nunca entra no prompt. A tradução roda fora do bloqueio de geração; só a
        gravação espera a geração em andamento terminar.
        """
        # 404 antes de gastar tempo traduzindo, sem abrir o arquivo: no Windows uma
        # leitura fora da trava pode fazer o os.replace de uma geração terminando falhar.
        if not storage.exists(story_id):
            raise StoryNotFound(f"Aventura não encontrada: {story_id}")
        settings = TranslationSettings(enabled=True, engine=body.engine, backend=body.backend, model=body.model)
        problem = translation.problem(settings)
        if problem:
            raise TranslationError(problem)
        src = "en" if body.tgt == "pt" else "pt"
        text = js_trim(body.text)  # mesmo corte da página, para a chave bater
        is_action = text.startswith(">")
        if is_action and narration_only(settings):
            # ação do jogador: o TranslateGemma traduz só a narração
            if not translation.library.status()["installed"]:
                raise TranslationError(ARGOS_FOR_ACTS)
            settings = TranslationSettings(enabled=True, engine="argos")
        token = tfeed.begin(story_id, passage_key(text))
        stream = lambda piece: tfeed.add(token, piece)  # noqa: E731
        try:
            if is_action:
                out = "> " + tr(settings, text[1:].strip(), src, body.tgt, on_stream=stream).strip()
            else:
                out = tr(settings, text, src, body.tgt, on_stream=stream).strip()
        finally:
            tfeed.end(token)
        label = "Argos (local)" if settings.engine == "argos" else f"{backends[settings.backend].label if settings.backend in backends else settings.backend} · {settings.model}"
        entry = {"text": out, "translator": label, "tgt": body.tgt}
        k = passage_key(text)
        if not lock.acquire(timeout=900):
            raise HTTPException(409, "A geração em andamento não terminou; a tradução não foi guardada.")
        try:
            story = storage.load(story_id)
            story.passage_translations.pop(k, None)
            story.passage_translations[k] = entry
            while len(story.passage_translations) > PASSAGE_TRANSLATIONS_MAX:
                story.passage_translations.pop(next(iter(story.passage_translations)))
            storage.save(story)
        finally:
            lock.release()
        return {"key": k, **entry}

    @app.get("/api/translators")
    def translators():
        return translation.library.status()

    @app.post("/api/translators/download")
    def translators_download():
        translation.library.start_download()
        return translation.library.status()

    @app.post("/api/translators/remove")
    def translators_remove():
        translation.library.remove()
        return translation.library.status()

    # -- Ollama e modelos -----------------------------------------------------

    @app.get("/api/ollama")
    def ollama_info():
        info = ollama_manager.info() if ollama_manager else {
            "mode": "unknown", "label": MODE_LABELS["unknown"], "exe": None, "managed": False,
            "error": None, "log": None,
        }
        client = backends.get("ollama")
        st = client.status(config.model) if client else None
        info.update(reachable=bool(st and st.reachable), version=st.version if st else None,
                    url=getattr(client, "base_url", None))
        return info

    @app.post("/api/ollama/start")
    def ollama_start():
        """Tenta de novo iniciar o Ollama (quando o jogo gerencia o Ollama)."""
        if ollama_manager is None:
            raise HTTPException(400, "Este modo não gerencia o Ollama; abra o Ollama manualmente.")
        ollama_manager.ensure_running()
        return ollama_info()

    @app.get("/api/models")
    def models():
        lib = library_or_503()
        installed = lib.installed()
        return {
            "installed": installed,
            "catalog": lib.catalog(installed),
            "job": lib.job.to_dict() if lib.job else None,
        }

    @app.post("/api/models/pull")
    def pull_model(body: PullIn):
        return library_or_503().start_pull(body.source, body.alias).to_dict()

    @app.get("/api/models/pull")
    def pull_status():
        job = library_or_503().job
        return job.to_dict() if job else None

    @app.post("/api/models/pull/cancel")
    def pull_cancel():
        job = library_or_503().cancel()
        return job.to_dict() if job else None

    @app.post("/api/models/delete")
    def delete_model(body: DeleteModelIn):
        library_or_503().delete(body.name)
        return models()

    # -- cenários -------------------------------------------------------------

    @app.get("/api/scenarios")
    def scenarios():
        return list_scenarios()

    @app.post("/api/scenarios/compose")
    def compose_scenario(body: ComposeIn):
        return compose(body.scenario, body.character, body.name, body.items, body.prompt_index)

    # -- interface ------------------------------------------------------------

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        icon = PROJECT_ROOT / "assets" / "icon.ico"
        if not icon.is_file():
            raise HTTPException(404, "sem ícone")
        return FileResponse(icon, media_type="image/x-icon")

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    return app
