"""API HTTP (FastAPI) e entrega da interface web."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import asdict
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request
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
    CHAT_BACKENDS,
    PRESET_GUIDE,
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
from .remote import RemoteController, RemoteGuard, is_remote_request
from .assistant import (
    TEXT_FIELDS as ASSISTANT_TEXT_FIELDS,
    AssistantFeed,
    AssistantStopped,
    Catalog,
    CatalogModel,
    ProposalError,
    StaleProposal,
    assistant_inference,
    assistant_model_problem,
    creation_to_new_story,
    estimate_tokens,
    find_message,
    get_value,
    history_budget,
    history_for_model,
    is_raw_model,
    message as assistant_message,
    model_size_b,
    new_conversation,
    run_reply,
    trim_conversation,
    validate_adjustment,
    validate_creation,
)
from .assistant_prompts import build_system_prompt
from .scenarios import compose, list_scenarios
from .storage import StorageManager, StoryNotFound
from .story import Story, new_id, now_iso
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


# Tamanho máximo da instrução do narrador: a do Qwen 3.5 já passa de 2000
# caracteres, e o assistente de aventura escreve instruções sob medida.
SYSTEM_PROMPT_MAX = 8000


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
    # Opcionais, por cima do preset: a instrução do narrador (modo chat) e
    # parâmetros da narração, escritos pelo jogador ou pelo assistente de aventura.
    system_prompt: str | None = Field(None, max_length=SYSTEM_PROMPT_MAX)
    inference: "InferenceIn | None" = None
    generation: "GenerationIn | None" = None
    # Rascunho da conversa de criação com o assistente: vira a conversa da aventura.
    assistant_draft: str | None = Field(None, max_length=64)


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
    system_prompt: str | None = Field(None, max_length=SYSTEM_PROMPT_MAX)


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


# NewStoryIn usa InferenceIn e GenerationIn, definidos depois dela.
NewStoryIn.model_rebuild()


class StoryPatchIn(BaseModel):
    title: str | None = Field(None, max_length=200)
    context: str | None = Field(None, max_length=20000)
    memory: str | None = Field(None, max_length=20000)
    opening: str | None = Field(None, max_length=20000)
    language: Literal["en", "pt"] = "en"
    canonical: bool = False  # edição explícita do original, sem tradução nem inferência de idioma


class ExpectIn(BaseModel):
    """O que o aparelho tinha na tela ao pedir uma operação que apaga ou troca
    turnos (Desfazer, Tentar de novo, editar, trocar de versão). Se a aventura
    já não é essa (outro aparelho jogou no meio), a operação é recusada.
    Opcional: sem estes campos, vale como sempre."""
    expect_turns: int | None = Field(None, ge=0, le=1_000_000)  # quantos turnos a aventura tinha
    expect_last: str | None = Field(None, max_length=64)  # id do último turno (null = nenhum turno)


class TurnEditIn(ExpectIn):
    action: str | None = Field(None, max_length=5000)
    result: str | None = Field(None, max_length=20000)
    action_pt: str | None = Field(None, max_length=5000)  # com tradução: substitui o inglês
    result_pt: str | None = Field(None, max_length=20000)
    action_language: Literal["en", "pt"] | None = None
    result_language: Literal["en", "pt"] | None = None
    discard_after: bool = False
    # Versão (Tentar de novo) que o formulário mostrava; outra ativa = edição recusada.
    version: int | None = Field(None, ge=0)


class VersionIn(ExpectIn):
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
        # Backend do narrador: com o Ollama ocupado narrando, o assistente no mesmo
        # Ollama pode esperar na fila (GET /api/assistant-live avisa).
        self.backend: str | None = None
        self.attempts: list[dict[str, str]] = []
        # Ação da geração em andamento, para a página mostrá-la na história.
        self.action: dict | None = None

    def begin(self, story_id: str, think: bool, backend: str | None = None) -> None:
        with self._lock:
            self.version += 1
            self.story_id, self.active, self.think, self.attempts = story_id, True, think, []
            self.backend = backend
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


# -- vários aparelhos na mesma aventura ----------------------------------------------

STALE_MESSAGE = "A aventura mudou em outro aparelho. A tela foi atualizada; confira e tente de novo."
BUSY_MESSAGE = "Já existe uma geração em andamento. Aguarde."


class StaleStory(Exception):
    """Desfazer, refazer ou editar pedido com base numa aventura que já mudou."""


class GenerationBusy(Exception):
    """A trava de geração está com outra operação (deste ou de outro aparelho)."""


def check_expected(story: Story, body: ExpectIn | None) -> None:
    """Recusa a operação quando a aventura não é mais a que o aparelho mostrava:
    um aparelho desatualizado não desfaz nem descarta turnos que o outro criou.
    Só confere o que foi enviado (expect_last: null quer dizer "sem turnos")."""
    if body is None:
        return
    sent = body.model_fields_set
    last = story.turns[-1].id if story.turns else None
    if "expect_turns" in sent and body.expect_turns is not None and body.expect_turns != len(story.turns):
        raise StaleStory
    if "expect_last" in sent and body.expect_last != last:
        raise StaleStory


class StorySync:
    """O que cada aparelho consulta (GET /api/sync) para acompanhar os outros: a
    revisão de cada aventura, que sobe a cada gravação; a aventura gravada por
    último; e qual aventura está com a trava de geração.

    Tudo na memória. Nada aqui lê os arquivos de save nem depende de updated_at.
    """

    def __init__(self):
        self._lock = threading.Lock()
        # As contagens partem da hora em que o jogo abriu: uma página que ficou
        # aberta enquanto o jogo era fechado e aberto de novo nunca encontra, por
        # coincidência, o mesmo número que já tinha e deixa de se atualizar.
        self._base = int(time.time() * 1000)
        self._revs: dict[str, int] = {}
        self.seq = self._base  # sobe a cada gravação ou remoção de qualquer aventura
        self.latest: dict[str, str] | None = None
        self.latest_seq: int | None = None  # quanto valia seq quando ela foi gravada
        # Aventura da operação que está com a trava de geração (None: nenhuma, ou
        # uma operação sem aventura própria, como importar).
        self.busy_story_id: str | None = None

    def rev(self, story_id: str) -> int:
        with self._lock:
            return self._revs.get(story_id, self._base)

    def _bump(self, story_id: str) -> int:
        self.seq += 1
        self._revs[story_id] = self._revs.get(story_id, self._base) + 1
        return self._revs[story_id]

    def saved(self, story: Story) -> int:
        with self._lock:
            rev = self._bump(story.id)
            self.latest, self.latest_seq = {"id": story.id, "title": story.title}, self.seq
            return rev

    def touched(self, story_id: str) -> int:
        """Mudou algo da aventura que não é o save dela (a conversa do assistente):
        quem a tem aberta busca de novo, mas ela não vira "a aventura em uso"."""
        with self._lock:
            return self._bump(story_id)

    def deleted(self, story_id: str) -> None:
        with self._lock:
            # Quem está com ela aberta percebe a mudança e descobre que ela não existe mais.
            self._bump(story_id)
            if self.latest and self.latest["id"] == story_id:
                self.latest = self.latest_seq = None

    def view(self, story_id: str | None) -> dict:
        with self._lock:
            return {"rev": self._revs.get(story_id, self._base) if story_id else 0, "seq": self.seq,
                    "latest": dict(self.latest) if self.latest else None, "latest_seq": self.latest_seq}


class TrackedStorage:
    """O StorageManager do jogo, contando cada gravação e cada remoção no
    StorySync. O servidor só fala com as aventuras por aqui: geração, tradução
    da história e tradução de um trecho gravam todas pelo mesmo caminho, e
    nenhuma mudança escapa dos outros aparelhos."""

    def __init__(self, inner: StorageManager, sync: StorySync):
        self._inner = inner
        self._sync = sync

    def save(self, story: Story):
        path = self._inner.save(story)
        self._sync.saved(story)  # só depois de gravado: quem vir a revisão nova já lê o arquivo novo
        return path

    def delete(self, story_id: str) -> str:
        where = self._inner.delete(story_id)
        self._sync.deleted(story_id)
        return where

    def save_assistant(self, story_id: str, data: dict) -> None:
        self._inner.save_assistant(story_id, data)
        self._sync.touched(story_id)  # os outros aparelhos veem a conversa nova

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _QuietSync(logging.Filter):
    """Tira GET /api/sync do registro de acessos: cada página aberta consulta a
    cada 2 segundos, e o app.log cresceria sem parar com linhas iguais."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        return not (isinstance(args, tuple) and len(args) >= 3 and str(args[2]).startswith("/api/sync"))


_QUIET_SYNC = _QuietSync()


class ProviderIn(BaseModel):
    base_url: str | None = Field(None, max_length=300)
    api_key: str | None = Field(None, max_length=500)


class RemoteIn(BaseModel):
    enabled: bool | None = None  # liga ou desliga o acesso pela rede local
    rotate: bool = False  # troca o segredo: desconecta todos os aparelhos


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


# -- assistente de aventura (docs/plano-assistente.md) ------------------------------


class AssistantModelIn(BaseModel):
    backend: str = Field(max_length=40)
    model: str = Field(min_length=1, max_length=200)


class AssistantMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    # Na primeira mensagem de uma aventura sem conversa: o modelo do assistente.
    backend: str | None = Field(None, max_length=40)
    model: str | None = Field(None, max_length=200)


class AssistantMessageRef(BaseModel):
    message_id: str = Field(min_length=1, max_length=64)


class AssistantUndoIn(BaseModel):
    apply_id: str = Field(min_length=1, max_length=64)


class AssistantStopIn(BaseModel):
    key: str = Field(min_length=1, max_length=64)  # id da aventura ou do rascunho


class AssistantBusy(Exception):
    """O assistente desta conversa ainda está respondendo."""


ASSISTANT_BUSY_MESSAGE = "O assistente ainda está respondendo a mensagem anterior. Aguarde ou aperte Parar."
GENERATING_MESSAGE = "A narração está em andamento: aplique o ajuste quando ela terminar."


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
    remote: RemoteController | None = None,
) -> FastAPI:
    """backend/tokenizer/translation fixos servem para os testes. Sem eles, cada
    aventura usa o backend e o tokenizer das suas configurações.
    remote é o controlador do modo remoto (desktop.py e run.py criam um); sem
    ele, o jogo só atende esta máquina."""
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
    sync = StorySync()
    # Toda gravação passa a contar para a sincronização entre aparelhos.
    storage = TrackedStorage(storage or StorageManager(config.saves_dir), sync)
    logging.getLogger("uvicorn.access").addFilter(_QUIET_SYNC)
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

    # Sem /docs, /redoc e /openapi.json: ninguém usa, e seriam mais páginas expostas.
    app = FastAPI(title="AI Dungeon Classic", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    # Guarda de acesso, antes de qualquer rota: pela porta remota só passa aparelho
    # pareado e só para as rotas de jogo; pela local, recusa Host e Origin de fora.
    app.add_middleware(RemoteGuard)
    app.state.remote = None
    if remote is not None:
        remote.attach(app)  # o segundo servidor entrega esta mesma aplicação
    lock = threading.Lock()
    app.state.lock = lock
    app.state.engine = engine
    app.state.storage = storage
    app.state.backends = backends
    app.state.sync = sync

    @contextmanager
    def exclusive(story_id: str | None = None):
        """Uma operação por vez: impede gerações simultâneas no mesmo histórico.
        story_id é a aventura da operação: os outros aparelhos que a têm aberta
        ficam sabendo (GET /api/sync) desde já, mesmo antes de a geração começar
        (por exemplo, enquanto a entrada do jogador ainda é traduzida)."""
        if not lock.acquire(blocking=False):
            raise GenerationBusy
        sync.busy_story_id = story_id
        # Um Parar antigo não vale para esta operação; um Parar que chegar a partir
        # daqui (ainda traduzindo a entrada, antes da geração) vale.
        engine.cancel_requested.clear()
        try:
            yield
        finally:
            sync.busy_story_id = None  # antes de soltar: trava livre nunca aparece com aventura
            lock.release()

    live = LiveFeed()
    app.state.live = live
    tfeed = TranslationFeed()
    engine.stream_listener = live.event

    def run_generation(story: Story, operation):
        """Roda a geração; se o Ollama sumiu (por exemplo, o outro programa que o
        mantinha aberto foi fechado), inicia um e tenta de novo uma vez.
        O raciocínio e a narração em andamento vão para o painel (GET /api/live)."""
        live.begin(story.id, story.settings.inference.think, story.backend)
        try:
            try:
                return operation()
            except BackendUnavailable:
                if ollama_manager is None or story.backend != "ollama":
                    raise
                if ollama_manager.ensure_running() not in ("external", "system", "bundled"):
                    raise
                live.begin(story.id, story.settings.inference.think, story.backend)  # a tentativa que falhou sai do painel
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

    @app.get("/api/sync")
    def sync_view(story: str | None = Query(None, max_length=64), rev: int | None = None, seq: int | None = None):
        """O que mudou desde a última consulta? Cada página pergunta a cada 2 segundos
        para acompanhar os outros aparelhos; por isso é barata: só memória, sem
        abrir arquivo e sem esperar a trava de geração.

        rev é a revisão da aventura pedida (sobe a cada gravação dela) e seq conta
        as gravações e remoções de todas. Com story e rev iguais aos atuais e nada
        em andamento, responde só {"unchanged": true, "rev"}; quem também manda
        seq só recebe isso se nenhuma outra aventura mudou. latest é a aventura
        gravada por último neste processo, e latest_seq, o seq daquela gravação
        (a página compara com o seq de quando abriu a aventura dela)."""
        busy = lock.locked()
        view = sync.view(story)
        if story is not None and not busy and rev == view["rev"] and (seq is None or seq == view["seq"]):
            return {"unchanged": True, "rev": view["rev"]}
        return {
            "rev": view["rev"],
            "busy": busy,
            "busy_story_id": sync.busy_story_id if busy else None,
            "live_version": live.version,
            "translate_version": tfeed.version,
            "latest": view["latest"],
            "seq": view["seq"],
            "latest_seq": view["latest_seq"],
        }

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

    def payload(story: Story, report: GenerationReport | None = None, error: str | None = None,
                rev: int | None = None):
        """rev é a revisão desta cópia da aventura: a página a guarda e pergunta a
        GET /api/sync se já existe outra. Quem leu o arquivo fora da trava de
        geração passa a revisão que viu ANTES de ler (assim, no pior caso, a
        página busca de novo; nunca fica com uma cópia velha achando que é a atual)."""
        return {
            "story": story.to_dict(),
            "report": report.to_dict() if report else None,
            "error": error,
            "display": build_display(story) if story.settings.translation.enabled else None,
            "rev": sync.rev(story.id) if rev is None else rev,
            # conversa do assistente de aventura (arquivo próprio, ao lado do save)
            "assistant": storage.load_assistant(story.id),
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

    @app.exception_handler(GenerationBusy)
    async def _busy(request: Request, exc: GenerationBusy):
        return JSONResponse(status_code=409, content={"error": BUSY_MESSAGE, "kind": "busy"})

    @app.exception_handler(StaleStory)
    async def _stale(request: Request, exc: StaleStory):
        return JSONResponse(status_code=409, content={"error": STALE_MESSAGE, "kind": "stale"})

    @app.exception_handler(AssistantBusy)
    async def _assistant_busy(request: Request, exc: AssistantBusy):
        return JSONResponse(status_code=409, content={"error": ASSISTANT_BUSY_MESSAGE, "kind": "assistant_busy"})

    @app.exception_handler(StaleProposal)
    async def _stale_proposal(request: Request, exc: StaleProposal):
        message = (f"A aventura mudou depois desta proposta (campo: {exc}). "
                   "Peça de novo ao assistente para ele olhar a versão de agora.")
        return JSONResponse(status_code=409, content={"error": message, "kind": "stale_proposal"})

    # -- status, backends e presets -----------------------------------------------

    @app.get("/api/status")
    def status(request: Request, backend: str = "ollama", model: str | None = None):
        st = backend_or_400(backend).status(model or config.model)
        return {
            "remote_client": is_remote_request(request),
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
            # guide: para que serve, o que faz e quando evitar (o mesmo texto que o assistente lê),
            # mostrado embaixo dos seletores de preset.
            "presets": [{"id": k, "label": PRESET_LABELS.get(k, k), "settings": v, "guide": PRESET_GUIDE.get(k, {})}
                        for k, v in PRESETS.items()],
            "suggested": suggest_preset(model or "", backend) if (model or backend != "ollama") else "classic_2019",
        }

    # -- modo remoto -------------------------------------------------------------

    def remote_or_400() -> RemoteController:
        controller = app.state.remote
        if controller is None:
            raise HTTPException(400, "Este modo de abrir o jogo não oferece o acesso pela rede local.")
        return controller

    @app.get("/api/remote")
    def remote_status():
        """Painel Remoto (só no PC: a guarda recusa estas rotas pela porta remota)."""
        controller = app.state.remote
        if controller is None:
            return {"available": False, "enabled": False, "running": False, "port": None, "urls": [],
                    "pair_urls": [], "qr_svg": None, "error": None, "note": None}
        return {"available": True, **controller.status()}

    @app.post("/api/remote")
    def remote_update(body: RemoteIn):
        """{"enabled": true|false} liga ou desliga; {"rotate": true} troca o segredo
        de pareamento (todo aparelho precisa abrir o link novo)."""
        controller = remote_or_400()
        if body.rotate:
            controller.rotate()
        if body.enabled is not None:
            controller.set_enabled(body.enabled)
        return {"available": True, **controller.status()}

    @app.get("/api/remote-client")
    def remote_client(request: Request):
        """A página pergunta se foi aberta por outro aparelho, para esconder o que só vale no PC."""
        return {"remote": is_remote_request(request)}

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
        items = storage.list()
        if not items:
            return {"story": None, "report": None, "error": None, "display": None, "rev": None}
        return get_story(items[0]["id"])

    @app.get("/api/stories/{story_id}")
    def get_story(story_id: str):
        rev = sync.rev(story_id)  # antes de ler: ver payload()
        return payload(storage.load(story_id), rev=rev)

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
            sync.busy_story_id = story.id  # a trava agora tem aventura (ver exclusive)
            story.settings.translation = tsettings
            story.settings.prompt.language = body.narration_language
            extra = SettingsIn(
                inference=body.inference, generation=body.generation,
                prompt=PromptIn(system_prompt=body.system_prompt) if body.system_prompt is not None else None,
            )
            if extra.inference or extra.generation or extra.prompt:
                # Por cima do preset: o que o jogador (ou o assistente) escreveu no formulário.
                story.settings = apply_settings(story.settings, extra)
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
                adopt_draft(story, body.assistant_draft)
                return payload(story, error=exc.user_message)
            warning = refresh_display(story)
            storage.save(story)
            adopt_draft(story, body.assistant_draft)
            return payload(story, report, _join(None if report.accepted else report.message, warning))

    def adopt_draft(story: Story, draft_id: str | None) -> None:
        """A conversa de criação (Com IA) vira a conversa da aventura: o assistente
        continua de onde parou, já sabendo o que combinou com o jogador."""
        if not draft_id:
            return
        try:
            draft = storage.load_draft(draft_id)
        except StoryNotFound:
            return
        if draft is None:
            return
        conversation = {k: v for k, v in draft.items() if k not in ("id", "kind")}
        conversation["created_from_draft"] = draft_id
        storage.save_assistant(story.id, conversation)
        storage.delete_draft(draft_id)

    @app.post("/api/stories/{story_id}/act")
    def act(story_id: str, body: ActIn):
        with exclusive(story_id):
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
    def retry(story_id: str, body: ExpectIn | None = None):
        with exclusive(story_id):
            story = storage.load(story_id)
            check_expected(story, body)
            validate_narration_language(story.settings, backend_or_400(story.backend))
            report = run_generation(story, lambda: engine.retry(story))
            warning = None
            if report.accepted:
                warning = refresh_display(story)
                storage.save(story)
            return payload(story, report, _join(None if report.accepted else report.message, warning))

    @app.post("/api/stories/{story_id}/undo")
    def undo(story_id: str, body: ExpectIn | None = None):
        with exclusive(story_id):
            story = storage.load(story_id)
            check_expected(story, body)
            engine.undo(story)
            warning = refresh_display(story)
            storage.save(story)
            return payload(story, error=warning)

    @app.delete("/api/stories/{story_id}")
    def delete_story(story_id: str):
        """Tira a aventura da lista. Ela vai para a Lixeira do Windows (dá para restaurar)."""
        with exclusive(story_id):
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

    # Mudar configurações e textos de uma aventura passa sempre por estas duas
    # funções: as rotas de Configurações e de Memória/Editar, e o assistente de
    # aventura (docs/plano-assistente.md), aplicam do mesmo jeito. Quem chama já
    # está com a trava de geração e grava a aventura depois.

    def change_settings(story: Story, patch: SettingsIn) -> str | None:
        """Aplica só o que veio em patch (modelo, backend, preset, parâmetros,
        tradução, formato do prompt). Devolve um aviso da tradução, se houver."""
        before = (story.backend, story.model)
        if patch.backend is not None:
            backend_or_400(patch.backend)
            story.backend = patch.backend
        if patch.model is not None:
            story.model = patch.model.strip()
        story.settings = apply_settings(story.settings, patch)
        if (story.backend, story.model) != before:
            # Outro modelo, outro tokenizer: a estimativa volta a ser conservadora.
            story.settings.context.chars_per_token = 0.0
        validate_narration_language(story.settings, backend_or_400(story.backend))
        story.touch()
        return refresh_display(story)

    def edit_story_fields(story: Story, fields: dict[str, str], language: str = "en",
                          canonical: bool = False) -> str | None:
        """Título, contexto permanente, memória e abertura. language é o idioma em
        que o texto veio; com a tradução ligada, português vira inglês (o original
        fica em sources). canonical: o texto já é o original, sem tradução."""
        fields = dict(fields)
        for name in ("context", "memory", "opening"):
            if name not in fields:
                continue
            if fields[name] == getattr(story, name) and not canonical:
                # O formulário pode enviar um campo antigo sem alterá-lo após mudar o idioma.
                continue
            target_language = story.field_languages.get(name, "en")
            if (not canonical and language == "pt" and story.settings.translation.enabled
                    and target_language == "en" and fields[name].strip()):
                story.sources[name] = fields[name]
                fields[name] = tr(story.settings.translation, fields[name], "pt", "en")
                story.field_languages[name] = "en"
            else:
                story.sources.pop(name, None)
                story.field_languages[name] = language
        warning = engine.update_story(story, **fields)
        return _join(warning, refresh_display(story))

    @app.put("/api/stories/{story_id}/settings")
    def update_settings(story_id: str, body: SettingsIn):
        """Só os campos enviados mudam: cada aparelho manda o que o jogador alterou
        nele, e o resto fica como o outro aparelho deixou."""
        with exclusive(story_id):
            story = storage.load(story_id)
            warning = change_settings(story, body)
            storage.save(story)
            return payload(story, error=warning)

    @app.patch("/api/stories/{story_id}")
    def update_story(story_id: str, body: StoryPatchIn):
        """Título, contexto permanente, memória e abertura (em inglês ou português)."""
        with exclusive(story_id):
            story = storage.load(story_id)
            fields = body.model_dump(exclude_none=True, exclude={"language", "canonical"})
            warning = edit_story_fields(story, fields, body.language, body.canonical)
            storage.save(story)
            return payload(story, error=warning)

    # -- assistente de aventura (docs/plano-assistente.md) -------------------------
    # Roda em paralelo com o narrador: a resposta do assistente não pega a trava de
    # geração (a conversa fica num arquivo próprio, ver storage.py). Só Aplicar e
    # Desfazer mudam a aventura, e esses pegam a trava pelo instante de gravar.

    afeed = AssistantFeed()
    replying: set[str] = set()  # conversas com uma resposta em andamento
    replying_lock = threading.Lock()
    conversation_locks: dict[str, threading.Lock] = {}

    def conversation_lock(key: str) -> threading.Lock:
        """Ler, mudar e gravar uma conversa sem perder a mudança de outro pedido."""
        with replying_lock:
            return conversation_locks.setdefault(key, threading.Lock())

    @contextmanager
    def one_reply(key: str):
        with replying_lock:
            if key in replying:
                raise AssistantBusy
            replying.add(key)
        try:
            yield
        finally:
            with replying_lock:
                replying.discard(key)

    def assistant_catalog() -> Catalog:
        """Modelos de agora: o que o assistente pode escolher para narrar e para ele."""
        catalog = Catalog(chat_backends={n for n, c in backends.items() if hasattr(c, "complete_chat")})
        for name, client in backends.items():
            info = describe_backend(name, client, False)
            if not info["configured"]:
                continue  # API sem chave: nem aparece
            catalog.backends.add(name)
            if not info["reachable"]:
                continue
            catalog.listed.add(name)
            for model in info["models"]:
                chat = name in catalog.chat_backends and not is_raw_model(model)
                catalog.models.append(CatalogModel(name, model, chat, model_size_b(model), suggest_preset(model, name)))
        return catalog

    def check_assistant_model(catalog: Catalog, backend: str, model: str) -> None:
        problem = assistant_model_problem(catalog, backend, model)
        if problem:
            raise HTTPException(400, problem)

    def assistant_num_ctx(story: Story | None, backend_id: str, model: str) -> int | None:
        """Mesmo modelo do narrador no Ollama: mesmo contexto, senão o Ollama recarrega
        o modelo a cada troca entre narrador e assistente (ver assistant_inference)."""
        if (story is not None and backend_id == "ollama" and story.backend == "ollama"
                and story.model == model):
            return max(story.settings.inference.num_ctx, 4096)
        return None

    def assistant_request(kind: str, catalog: Catalog, story: Story | None, conversation: dict,
                          backend_id: str, model: str) -> tuple[str, list[dict[str, str]], int | None]:
        """Instrução, conversa que cabe e contexto do Ollama de uma resposta do
        assistente. A resposta e a Depuração (GET /api/assistant/preview) usam a mesma conta."""
        report = None
        if story is not None:
            try:
                report = engine.context_report(story)
            except Exception:  # noqa: BLE001 - sem o relatório, o assistente ainda vê os campos
                logging.getLogger(__name__).warning("relatório de contexto indisponível", exc_info=True)
        system = build_system_prompt(kind, catalog, story, report)
        num_ctx = assistant_num_ctx(story, backend_id, model)
        history = history_for_model(conversation, history_budget(backend_id, system, num_ctx))
        return system, history, num_ctx

    def converse(key: str, kind: str, text: str, load, save, story: Story | None = None) -> dict:
        """Uma pergunta do jogador e a resposta do assistente, gravadas na conversa."""
        catalog = assistant_catalog()
        with one_reply(key):
            with conversation_lock(key):
                conversation = load()
                check_assistant_model(catalog, conversation["backend"], conversation["model"])
                conversation.setdefault("messages", []).append(assistant_message("user", text))
                trim_conversation(conversation)
                save(conversation)
            backend_id, model = conversation["backend"], conversation["model"]
            system, history, num_ctx = assistant_request(kind, catalog, story, conversation, backend_id, model)
            if kind == "criacao":
                def validate(data):
                    proposal = validate_creation(data, catalog)
                    proposal["new_story"] = creation_to_new_story(proposal)
                    return proposal
            else:
                def validate(data):
                    return validate_adjustment(data, story)
            stop = afeed.begin(key, backend_id)
            try:
                reply = run_reply(backends[backend_id], backend_id, model, system, history, validate,
                                  stop=stop, on_piece=lambda piece: afeed.add(key, piece), num_ctx=num_ctx)
                answer = reply.message
                if reply.hidden:
                    answer["debug"] = reply.hidden  # correções automáticas: só na Depuração
            except AssistantStopped:
                answer = assistant_message("assistant", "(Resposta interrompida.)", stopped=True)
            except BackendError as exc:
                answer = assistant_message(
                    "assistant", "(O modelo do assistente não respondeu: " + exc.user_message + ")", failed=True)
            finally:
                afeed.end(key)
            with conversation_lock(key):
                conversation = load()  # a versão de agora (Aplicar pode ter mudado um status no meio)
                conversation.setdefault("messages", []).append(answer)
                trim_conversation(conversation)
                conversation["updated_at"] = answer["at"]
                save(conversation)
            return {"message": answer, "conversation": conversation}

    def text_language(story: Story) -> str:
        """Os textos do assistente vêm no idioma do narrador (ver assistant_prompts)."""
        return "pt" if story.settings.prompt.language == "pt" else "en"

    def apply_values(story: Story, values: dict, languages: dict | None = None,
                     sources: dict | None = None) -> str | None:
        """Muda os campos da lista do ajuste pelas mesmas funções de Configurações e
        Memória. languages/sources: no Desfazer, o idioma e o original de antes."""
        warning = None
        texts = {k: v for k, v in values.items() if k in ASSISTANT_TEXT_FIELDS}
        if texts:
            language = text_language(story)
            by_language: dict[str, dict] = {}
            for name, value in texts.items():
                by_language.setdefault((languages or {}).get(name, language), {})[name] = value
            for lang, fields in by_language.items():
                warning = _join(warning, edit_story_fields(story, fields, lang, canonical=True))
            for name, source in (sources or {}).items():
                if source:
                    story.sources[name] = source
        sections: dict[str, dict] = {"inference": {}, "generation": {}, "prompt": {}}
        for name, value in values.items():
            if "." in name:
                section, key = name.split(".", 1)
                sections[section][key] = value
        if any(sections.values()):
            patch = SettingsIn(
                inference=InferenceIn(**sections["inference"]) if sections["inference"] else None,
                generation=GenerationIn(**sections["generation"]) if sections["generation"] else None,
                prompt=PromptIn(**sections["prompt"]) if sections["prompt"] else None,
            )
            warning = _join(warning, change_settings(story, patch))
        return warning

    # rascunhos (Nova aventura → Com IA)

    def load_draft_or_404(draft_id: str) -> dict:
        draft = storage.load_draft(draft_id)
        if draft is None:
            raise HTTPException(404, "Esta conversa de criação não existe mais.")
        return draft

    @app.post("/api/assistant/drafts")
    def assistant_new_draft(body: AssistantModelIn):
        check_assistant_model(assistant_catalog(), body.backend, body.model)
        draft = {"id": new_id(), "kind": "criacao", **new_conversation(body.backend, body.model.strip())}
        storage.save_draft(draft["id"], draft)
        return {"draft": draft}

    @app.get("/api/assistant/drafts/{draft_id}")
    def assistant_get_draft(draft_id: str):
        return {"draft": load_draft_or_404(draft_id)}

    @app.delete("/api/assistant/drafts/{draft_id}")
    def assistant_delete_draft(draft_id: str):
        storage.delete_draft(draft_id)
        return {"deleted": draft_id}

    @app.put("/api/assistant/drafts/{draft_id}/model")
    def assistant_draft_model(draft_id: str, body: AssistantModelIn):
        check_assistant_model(assistant_catalog(), body.backend, body.model)
        with conversation_lock(draft_id):
            draft = load_draft_or_404(draft_id)
            draft["backend"], draft["model"] = body.backend, body.model.strip()
            storage.save_draft(draft_id, draft)
        return {"draft": draft}

    @app.post("/api/assistant/drafts/{draft_id}/messages")
    def assistant_draft_message(draft_id: str, body: AssistantMessageIn):
        load_draft_or_404(draft_id)
        out = converse(draft_id, "criacao", body.text, lambda: load_draft_or_404(draft_id),
                       lambda data: storage.save_draft(draft_id, data))
        return {"message": out["message"], "draft": out["conversation"]}

    # conversa de uma aventura (durante o jogo)

    def load_conversation(story_id: str) -> dict:
        conversation = storage.load_assistant(story_id)
        if conversation is None:
            raise HTTPException(400, "Escolha o modelo do assistente antes de conversar.")
        return conversation

    @app.get("/api/stories/{story_id}/assistant")
    def assistant_get(story_id: str):
        if not storage.exists(story_id):
            raise StoryNotFound(f"Aventura não encontrada: {story_id}")
        return {"assistant": storage.load_assistant(story_id), "rev": sync.rev(story_id)}

    @app.put("/api/stories/{story_id}/assistant/model")
    def assistant_story_model(story_id: str, body: AssistantModelIn):
        if not storage.exists(story_id):
            raise StoryNotFound(f"Aventura não encontrada: {story_id}")
        check_assistant_model(assistant_catalog(), body.backend, body.model)
        with conversation_lock(story_id):
            conversation = storage.load_assistant(story_id) or new_conversation(body.backend, body.model.strip())
            conversation["backend"], conversation["model"] = body.backend, body.model.strip()
            storage.save_assistant(story_id, conversation)
        return {"assistant": conversation}

    @app.post("/api/stories/{story_id}/assistant/messages")
    def assistant_story_message(story_id: str, body: AssistantMessageIn):
        story = storage.load(story_id)  # fora da trava: só lê
        if storage.load_assistant(story_id) is None and body.backend and body.model:
            assistant_story_model(story_id, AssistantModelIn(backend=body.backend, model=body.model))
        out = converse(story_id, "ajuste", body.text, lambda: load_conversation(story_id),
                       lambda data: storage.save_assistant(story_id, data), story=story)
        return {"message": out["message"], "assistant": out["conversation"]}

    @contextmanager
    def story_change(story_id: str):
        """Aplicar e Desfazer: com a narração em andamento, esperam ela terminar."""
        try:
            with exclusive(story_id):
                yield
        except GenerationBusy:
            raise HTTPException(409, GENERATING_MESSAGE) from None

    @app.post("/api/stories/{story_id}/assistant/apply")
    def assistant_apply(story_id: str, body: AssistantMessageRef):
        with story_change(story_id), conversation_lock(story_id):
            conversation = load_conversation(story_id)
            try:
                item = find_message(conversation, body.message_id)
            except KeyError:
                raise HTTPException(404, "Esta proposta não existe mais.") from None
            proposal = item.get("proposal") or {}
            if proposal.get("tipo") != "ajuste":
                raise HTTPException(400, "Esta mensagem não tem uma proposta de ajuste.")
            if item.get("status") != "nova":
                raise HTTPException(409, f"Esta proposta já foi {item.get('status')}.")
            story = storage.load(story_id)
            changed = [c["field"] for c in proposal["changes"] if get_value(story, c["field"]) != c["before"]]
            if changed:
                item["status"] = "desatualizada"
                storage.save_assistant(story_id, conversation)
                raise StaleProposal(", ".join(changed))
            entry = {"id": new_id(), "message_id": item["id"], "at": now_iso(),
                     "changes": [{"field": c["field"], "before": c["before"], "after": c["after"],
                                  "before_language": story.field_languages.get(c["field"], "en"),
                                  "before_source": story.sources.get(c["field"])} for c in proposal["changes"]]}
            warning = apply_values(story, {c["field"]: c["after"] for c in proposal["changes"]})
            storage.save(story)
            item["status"], item["apply_id"] = "aplicada", entry["id"]
            conversation.setdefault("applied", []).append(entry)
            storage.save_assistant(story_id, conversation)
            return payload(story, error=warning)

    @app.post("/api/stories/{story_id}/assistant/undo")
    def assistant_undo(story_id: str, body: AssistantUndoIn):
        with story_change(story_id), conversation_lock(story_id):
            conversation = load_conversation(story_id)
            entry = next((e for e in conversation.get("applied", []) if e.get("id") == body.apply_id), None)
            if entry is None:
                raise HTTPException(404, "Este ajuste não existe mais.")
            if entry.get("undone"):
                raise HTTPException(409, "Este ajuste já foi desfeito.")
            story = storage.load(story_id)
            changed = [c["field"] for c in entry["changes"] if get_value(story, c["field"]) != c["after"]]
            if changed:
                raise StaleProposal(", ".join(changed))
            texts = [c for c in entry["changes"] if c["field"] in ASSISTANT_TEXT_FIELDS]
            warning = apply_values(story, {c["field"]: c["before"] for c in entry["changes"]},
                                   languages={c["field"]: c.get("before_language", "en") for c in texts},
                                   sources={c["field"]: c.get("before_source") for c in texts})
            storage.save(story)
            entry["undone"] = now_iso()
            try:
                find_message(conversation, entry["message_id"])["status"] = "desfeita"
            except KeyError:
                pass  # a mensagem já saiu da conversa (limite de mensagens)
            storage.save_assistant(story_id, conversation)
            return payload(story, error=warning)

    @app.post("/api/stories/{story_id}/assistant/discard")
    def assistant_discard(story_id: str, body: AssistantMessageRef):
        with conversation_lock(story_id):
            conversation = load_conversation(story_id)
            try:
                item = find_message(conversation, body.message_id)
            except KeyError:
                raise HTTPException(404, "Esta proposta não existe mais.") from None
            if item.get("status") == "nova":
                item["status"] = "descartada"
                storage.save_assistant(story_id, conversation)
        return {"assistant": conversation}

    # resposta sendo escrita e Parar

    @app.get("/api/assistant-live")
    def assistant_live(key: str = Query(max_length=64), v: int = -1):
        waiting = afeed.waiting_backend(key)
        # Esperando a primeira palavra, a resposta vai inteira a cada consulta (é pequena):
        # a fila pode mudar sem a versão do texto mudar.
        if v == afeed.version and waiting is None:
            return {"version": v, "unchanged": True}
        snapshot = afeed.snapshot(key)
        # Assistente e narração no mesmo Ollama: sem OLLAMA_NUM_PARALLEL, o Ollama atende
        # um pedido por vez, e o assistente só começa quando a narração terminar.
        snapshot["queued"] = waiting == "ollama" and live.active and live.backend == "ollama"
        return snapshot

    @app.get("/api/assistant/preview")
    def assistant_preview(backend: str = Query(max_length=40), model: str = Query("", max_length=200),
                          story_id: str | None = Query(None, max_length=64),
                          draft_id: str | None = Query(None, max_length=64), full: bool = True):
        """O que o assistente recebe agora, sem chamar o modelo: a instrução, a conversa
        que cabe e a estimativa de tokens. É a Depuração do assistente e o aviso de
        custo dos assistentes por API. Com story_id, a instrução de ajuste daquela
        aventura; sem, a de criação (com draft_id, com a conversa do rascunho)."""
        if backend not in backends:
            raise HTTPException(400, f"Backend desconhecido: {backend}")
        model = model.strip()
        story = storage.load(story_id) if story_id else None
        if story is not None:
            conversation = storage.load_assistant(story.id) or new_conversation(backend, model)
        else:
            conversation = (storage.load_draft(draft_id) if draft_id else None) or new_conversation(backend, model)
        kind = "ajuste" if story is not None else "criacao"
        system, history, num_ctx = assistant_request(kind, assistant_catalog(), story, conversation, backend, model)
        inference = assistant_inference(backend, num_ctx)
        tokens = {"system": estimate_tokens(len(system)),
                  "history": estimate_tokens(sum(len(m["content"]) for m in history)),
                  "reply_max": inference.num_predict,
                  "context": inference.num_ctx if backend == "ollama" else None}
        tokens["total"] = tokens["system"] + tokens["history"]
        out = {"kind": kind, "backend": backend, "model": model, "api": backend in CHAT_BACKENDS,
               "tokens": tokens, "messages_sent": len(history)}
        if full:
            out["system"] = system
            out["messages"] = history
        return out

    @app.post("/api/assistant/stop")
    def assistant_stop(body: AssistantStopIn):
        return {"stopping": afeed.stop(body.key)}

    @app.put("/api/stories/{story_id}/turns/{turn_id}/version")
    def select_version(story_id: str, turn_id: str, body: VersionIn):
        """Escolhe qual resposta guardada (Tentar de novo) vale para o turno."""
        with exclusive(story_id):
            story = storage.load(story_id)
            check_expected(story, body)
            engine.select_version(story, turn_id, body.index)
            warning = refresh_display(story)
            storage.save(story)
            return payload(story, error=warning)

    @app.put("/api/stories/{story_id}/turns/{turn_id}")
    def edit_turn(story_id: str, turn_id: str, body: TurnEditIn):
        with exclusive(story_id):
            story = storage.load(story_id)
            # Antes de tudo (até de procurar o turno): com a aventura mudada, o aviso
            # certo é esse, e nada é traduzido nem alterado.
            check_expected(story, body)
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
            data = story.to_dict()
            conversation = storage.load_assistant(story_id)
            if conversation is not None:
                data["assistant"] = conversation  # a conversa com o assistente vai junto (o .txt não leva)
            content = json.dumps(data, ensure_ascii=False, indent=2)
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
            conversation = body.get("assistant") if isinstance(body, dict) else None
            if isinstance(conversation, dict) and isinstance(conversation.get("messages"), list):
                storage.save_assistant(story.id, conversation)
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
            rev = sync.rev(story_id)  # a página que pediu não precisa buscar a aventura por causa disto
        finally:
            lock.release()
        return {"key": k, **entry, "rev": rev}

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

    @app.get("/icon.png", include_in_schema=False)
    def icon_png():
        """Ícone para a tela inicial do celular (apple-touch-icon e manifest):
        o .ico não serve para isso no iOS nem no Android."""
        icon = PROJECT_ROOT / "assets" / "icon.png"
        if not icon.is_file():
            raise HTTPException(404, "sem ícone")
        return FileResponse(icon, media_type="image/png")

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    return app
