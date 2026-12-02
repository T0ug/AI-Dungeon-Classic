"""Assistente de aventura: um segundo modelo, de chat, que conversa com o jogador e
monta ou ajusta a aventura para o narrador (docs/plano-assistente.md).

Este módulo não fala com o servidor nem com a rede: separa a proposta do texto da
resposta, valida o que o assistente propôs e cuida da conversa salva. Quem chama o
modelo e aplica as mudanças é o server.py (AssistantService, mais abaixo, recebe o
backend pronto).

A saída do assistente é dado, nunca comando: só os campos da lista, só valores
dentro dos limites, e nada muda na aventura sem o jogador clicar em Aplicar.
"""

from __future__ import annotations

import json
import math
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import PRESETS, InferenceSettings, preset_settings
from .output_processor import strip_reasoning
from .story import new_id, now_iso

# -- limites -------------------------------------------------------------------------

TEXT_LIMITS = {"title": 200, "context": 20000, "memory": 20000, "opening": 20000}
SYSTEM_PROMPT_LIMIT = 8000
REASON_LIMIT = 400

# Parâmetros da narração que o assistente pode mudar, com limites seguros: fora
# deles a narração degringola (temperatura alta), repete demais ou estoura o
# orçamento do prompt.
PARAM_LIMITS: dict[str, tuple[float, float]] = {
    "inference.temperature": (0.1, 1.5),
    "inference.top_p": (0.5, 1.0),
    "inference.repeat_penalty": (1.0, 1.3),
    "inference.num_predict": (40, 600),
    "generation.min_words": (0, 200),
}
INT_PARAMS = {"inference.num_predict", "generation.min_words"}
AGENCY_VALUES = ("off", "cut", "retry")

TEXT_FIELDS = ("title", "context", "memory", "opening")
ADJUST_FIELDS = (*TEXT_FIELDS, "prompt.system_prompt", *PARAM_LIMITS, "generation.player_agency")

LANGUAGE_MODES = ("en", "direct_pt", "argos", "llm")
# Presets de texto puro: o narrador só continua texto e não lê instrução de sistema.
RAW_PRESETS = tuple(name for name, data in PRESETS.items() if data["prompt"]["mode"] != "chat")

MAX_MESSAGES = 200  # mensagens guardadas por conversa
HISTORY_CHARS = 16000  # quanto da conversa vai para o modelo a cada resposta
HISTORY_MESSAGES = 24
CORRECTION_TRIES = 2  # quantas vezes o assistente pode corrigir uma proposta inválida

_BLOCK_RE = re.compile(r"<proposta>\s*(.*?)\s*(?:</proposta>|$)", re.IGNORECASE | re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)
_SIZE_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*b(?![a-z])", re.IGNORECASE)


class ProposalError(ValueError):
    """A proposta do assistente não pode ser usada. errors: o que está errado, em
    frases curtas (voltam para o assistente corrigir e aparecem na Depuração)."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class StaleProposal(ValueError):
    """A aventura mudou depois da proposta (o jogador editou, outro aparelho aplicou)."""


# -- resposta do modelo -----------------------------------------------------------------


def split_reply(raw: str) -> tuple[str, str | None]:
    """Separa a conversa da proposta. Devolve (texto visível, bloco ou None).

    O raciocínio <think> sai antes; vale o último bloco <proposta> (um bloco sem
    fechamento vai até o fim: o modelo pode ter parado no meio)."""
    text, _ = strip_reasoning(raw or "")
    matches = list(_BLOCK_RE.finditer(text))
    if not matches:
        return text.strip(), None
    last = matches[-1]
    visible = (text[:matches[0].start()] + text[last.end():]).strip()
    return visible, last.group(1).strip()


def parse_block(block: str) -> dict[str, Any]:
    body = block.strip()
    fenced = _FENCE_RE.match(body)
    if fenced:
        body = fenced.group(1)
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end < start:
        raise ProposalError(["O bloco <proposta> precisa conter um objeto JSON entre chaves."])
    try:
        data = json.loads(body[start:end + 1])
    except ValueError as exc:
        raise ProposalError([f"JSON inválido no bloco <proposta>: {exc}."]) from None
    if not isinstance(data, dict):
        raise ProposalError(["O bloco <proposta> precisa ser um objeto JSON."])
    return data


def model_size_b(name: str) -> float | None:
    """Tamanho do modelo pelo nome (qwen3.5:4b, llama3.2:3b, qwen3.5_2b → 4, 3, 2)."""
    found = [float(m.group(1)) for m in _SIZE_RE.finditer(name or "")]
    return found[-1] if found else None


# -- catálogo (o que o assistente pode escolher) ------------------------------------------


@dataclass
class CatalogModel:
    backend: str
    model: str
    chat: bool  # o backend aceita chat e o modelo não é de texto puro
    size_b: float | None = None
    suggested_preset: str = ""


@dataclass
class Catalog:
    """Backends e modelos disponíveis agora. chat_backends: os que têm complete_chat."""

    models: list[CatalogModel] = field(default_factory=list)
    chat_backends: set[str] = field(default_factory=set)
    backends: set[str] = field(default_factory=set)
    listed: set[str] = field(default_factory=set)  # backends que responderam com a lista de modelos

    def find(self, backend: str, model: str) -> CatalogModel | None:
        return next((m for m in self.models if m.backend == backend and m.model == model), None)


def is_raw_model(model: str) -> bool:
    """GPT-2 do AI Dungeon e modelos base: não seguem instrução de sistema."""
    from .config import suggest_preset

    return suggest_preset(model, "ollama") in ("classic_2019", "modern_base")


def assistant_model_problem(catalog: Catalog, backend: str, model: str) -> str | None:
    """O assistente só roda em modelo de chat (precisa da instrução de sistema)."""
    if backend not in catalog.chat_backends:
        return "O assistente precisa de um backend de chat (Ollama, OpenAI, Claude ou 9router)."
    if not (model or "").strip():
        return "Escolha o modelo do assistente."
    if is_raw_model(model):
        return "Este modelo é de texto puro (GPT-2 ou base) e não segue instruções: escolha um modelo de chat."
    if backend in catalog.listed and not catalog.find(backend, model):
        return f"O modelo {model} não está disponível em {backend}."
    return None


# -- validação ---------------------------------------------------------------------------


def _text(value: Any, name: str, limit: int, errors: list[str]) -> str | None:
    if not isinstance(value, str):
        errors.append(f"{name} precisa ser texto.")
        return None
    if len(value) > limit:
        errors.append(f"{name} passou de {limit} caracteres ({len(value)}).")
        return None
    return value


def _param(name: str, value: Any, errors: list[str]) -> float | int | str | None:
    if name == "generation.player_agency":
        if value not in AGENCY_VALUES:
            errors.append(f"{name} precisa ser um de {', '.join(AGENCY_VALUES)}.")
            return None
        return value
    low, high = PARAM_LIMITS[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(f"{name} precisa ser um número.")
        return None
    if name in INT_PARAMS:
        if value != int(value):
            errors.append(f"{name} precisa ser um número inteiro.")
            return None
        value = int(value)
    if not low <= value <= high:
        errors.append(f"{name} precisa ficar entre {low:g} e {high:g} (veio {value:g}).")
        return None
    return value


def _reasons(data: dict[str, Any]) -> dict[str, str]:
    raw = data.get("motivos") or {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v)[:REASON_LIMIT] for k, v in raw.items() if isinstance(v, (str, int, float))}


def get_value(story, name: str) -> Any:
    """Valor atual de um campo da lista do ajuste (title, inference.temperature...)."""
    if name in TEXT_FIELDS:
        return getattr(story, name)
    section, key = name.split(".", 1)
    return getattr(getattr(story.settings, section), key)


def validate_adjustment(data: dict[str, Any], story) -> dict[str, Any]:
    """Proposta de ajuste durante o jogo → {"tipo", "changes": [{field, before, after, reason}]}.

    Só a lista ADJUST_FIELDS; "before" é o valor de agora (para Aplicar conferir que
    nada mudou no meio e para o Desfazer)."""
    errors: list[str] = []
    if data.get("tipo") not in (None, "ajuste"):
        errors.append('Durante o jogo, a proposta é do tipo "ajuste".')
    fields = data.get("campos")
    if not isinstance(fields, dict) or not fields:
        raise ProposalError(errors + ['Coloque as mudanças em "campos": {"nome do campo": novo valor}.'])
    reasons = _reasons(data)
    chat = story.settings.prompt.mode == "chat"
    num_ctx = story.settings.inference.num_ctx
    changes = []
    for name, value in fields.items():
        if name not in ADJUST_FIELDS:
            errors.append(f"O campo {name} não pode ser mudado pelo assistente. Campos aceitos: {', '.join(ADJUST_FIELDS)}.")
            continue
        if name in TEXT_FIELDS:
            value = _text(value, name, TEXT_LIMITS[name], errors)
        elif name == "prompt.system_prompt":
            if not chat:
                errors.append("Este narrador é de texto puro e não lê instrução de sistema: mude o contexto "
                              "permanente ou a memória em vez de prompt.system_prompt.")
                continue
            value = _text(value, name, SYSTEM_PROMPT_LIMIT, errors)
        else:
            value = _param(name, value, errors)
            # A mesma regra da criação: a resposta não pode comer metade do contexto, senão
            # sobra pouco para a história (no Classic 2019, 600 de 1024 tokens).
            if name == "inference.num_predict" and value is not None and value >= num_ctx // 2:
                errors.append(f"inference.num_predict grande demais para o contexto desta aventura ({num_ctx} "
                              f"tokens): use menos de {num_ctx // 2}.")
                continue
        if value is None:
            continue
        before = get_value(story, name)
        if value == before:
            continue  # nada muda neste campo
        changes.append({"field": name, "before": before, "after": value, "reason": reasons.get(name, "")})
    if errors:
        raise ProposalError(errors)
    if not changes:
        raise ProposalError(["A proposta não muda nada: todos os valores já são os de agora."])
    if any(c["field"] in ("context", "opening") for c in changes):
        after = {c["field"]: c["after"] for c in changes}
        if not after.get("context", story.context).strip() and not after.get("opening", story.opening).strip():
            raise ProposalError(["O contexto permanente e a abertura não podem ficar os dois vazios."])
    return {"tipo": "ajuste", "changes": changes}


def validate_creation(data: dict[str, Any], catalog: Catalog) -> dict[str, Any]:
    """Proposta de aventura nova → os campos do formulário Nova aventura, conferidos.

    Confere modelo e preset juntos: o preset é escolha do assistente, mas uma
    combinação que não funciona (preset de chat com narrador de texto puro, por
    exemplo) volta para ele corrigir."""
    errors: list[str] = []
    if data.get("tipo") not in (None, "aventura"):
        errors.append('Na criação, a proposta é do tipo "aventura".')
    out: dict[str, Any] = {"tipo": "aventura"}
    for name in TEXT_FIELDS:
        value = data.get(name, "")
        out[name] = _text(value if value is not None else "", name, TEXT_LIMITS[name], errors) or ""
    if not out["context"].strip() and not out["opening"].strip():
        errors.append("Escreva o contexto permanente ou a abertura (pelo menos um dos dois).")

    narrator = data.get("narrator")
    if not isinstance(narrator, dict):
        narrator = {}
        errors.append('Informe o narrador: "narrator": {"backend", "model", "preset"}.')
    backend = str(narrator.get("backend") or "")
    model = str(narrator.get("model") or "").strip()
    preset = str(narrator.get("preset") or "")
    if backend not in catalog.backends:
        errors.append(f"Backend do narrador desconhecido: {backend or '(vazio)'}. Use um de: {', '.join(sorted(catalog.backends))}.")
    elif not model:
        errors.append("Informe o modelo do narrador.")
    elif backend in catalog.listed and not catalog.find(backend, model):
        errors.append(f"O modelo {model} não está instalado em {backend}; escolha um da lista de modelos disponíveis.")
    if preset not in PRESETS:
        errors.append(f"Preset desconhecido: {preset or '(vazio)'}. Use um de: {', '.join(PRESETS)}.")
    chat_preset = preset in PRESETS and preset not in RAW_PRESETS
    if preset in PRESETS and backend in catalog.backends and model:
        if chat_preset and (backend not in catalog.chat_backends or is_raw_model(model)):
            errors.append(f"O preset {preset} é de chat, mas o narrador {model} é de texto puro: "
                          "use classic_2019 (GPT-2) ou modern_base (modelo base).")
        if preset == "classic_2019" and not re.search(r"aidungeon|gpt-?2", model, re.IGNORECASE):
            errors.append("classic_2019 é só para o GPT-2 do AI Dungeon.")
        if preset == "api_chat" and backend not in ("openai", "anthropic", "9router"):
            errors.append("api_chat é para narradores por API (OpenAI, Claude, 9router).")
    out["narrator"] = {"backend": backend, "model": model, "preset": preset}
    out["preset_reason"] = str(data.get("preset_reason") or data.get("motivo_preset") or "")[:REASON_LIMIT]

    mode = data.get("language_mode", "en")
    if mode not in LANGUAGE_MODES:
        errors.append(f"language_mode precisa ser um de {', '.join(LANGUAGE_MODES)}.")
        mode = "en"
    texts_language = data.get("texts_language", "pt" if mode == "direct_pt" else "en")
    if texts_language not in ("en", "pt"):
        errors.append("texts_language precisa ser en ou pt.")
        texts_language = "en"
    if mode == "direct_pt" and not chat_preset and preset in PRESETS:
        errors.append("Português direto precisa de um narrador e preset de chat.")
    if mode == "en" and texts_language == "pt":
        errors.append("Com narração em inglês, os textos precisam estar em inglês (ou escolha direct_pt, argos ou llm).")
    out["language_mode"] = mode
    out["texts_language"] = texts_language
    if mode == "llm":
        translator = data.get("translator") or {}
        tb, tm = str(translator.get("backend") or ""), str(translator.get("model") or "").strip()
        if tb not in catalog.chat_backends or not tm:
            errors.append('Com tradução por IA, informe "translator": {"backend", "model"} de um modelo de chat.')
        out["translator"] = {"backend": tb, "model": tm}

    system_prompt = data.get("system_prompt")
    if system_prompt not in (None, ""):
        if not chat_preset:
            errors.append("Narrador de texto puro não lê instrução de sistema: deixe system_prompt vazio.")
        else:
            out["system_prompt"] = _text(system_prompt, "system_prompt", SYSTEM_PROMPT_LIMIT, errors)

    params = data.get("parametros") or {}
    if not isinstance(params, dict):
        errors.append('"parametros" precisa ser um objeto.')
        params = {}
    clean = {}
    for name, value in params.items():
        if name not in PARAM_LIMITS and name != "generation.player_agency":
            errors.append(f"O parâmetro {name} não pode ser escolhido pelo assistente.")
            continue
        checked = _param(name, value, errors)
        if checked is not None:
            clean[name] = checked
    if preset in PRESETS and "inference.num_predict" in clean:
        num_ctx = preset_settings(preset).inference.num_ctx
        if clean["inference.num_predict"] >= num_ctx // 2:
            errors.append(f"inference.num_predict grande demais para o contexto do preset ({num_ctx} tokens).")
    out["parametros"] = clean
    if errors:
        raise ProposalError(errors)
    return out


def creation_to_new_story(proposal: dict[str, Any]) -> dict[str, Any]:
    """Proposta de aventura → corpo de POST /api/stories (o formulário faz o mesmo)."""
    mode = proposal["language_mode"]
    narrator = proposal["narrator"]
    body: dict[str, Any] = {
        "title": proposal["title"], "context": proposal["context"], "opening": proposal["opening"],
        "memory": proposal["memory"], "backend": narrator["backend"], "model": narrator["model"],
        "preset": narrator["preset"], "language": proposal["texts_language"],
        "narration_language": "pt" if mode == "direct_pt" else "en",
        "translate": mode in ("argos", "llm"), "translation_engine": "llm" if mode == "llm" else "argos",
    }
    if mode == "llm":
        body["translation_backend"] = proposal["translator"]["backend"]
        body["translation_model"] = proposal["translator"]["model"]
    if proposal.get("system_prompt"):
        body["system_prompt"] = proposal["system_prompt"]
    inference, generation = {}, {}
    for name, value in proposal.get("parametros", {}).items():
        section, key = name.split(".", 1)
        (inference if section == "inference" else generation)[key] = value
    if inference:
        body["inference"] = inference
    if generation:
        body["generation"] = generation
    return body


# -- conversa ------------------------------------------------------------------------------


def new_conversation(backend: str, model: str) -> dict[str, Any]:
    return {"backend": backend, "model": model, "messages": [], "applied": [], "updated_at": now_iso()}


def message(role: str, content: str, **extra) -> dict[str, Any]:
    return {"id": new_id(), "role": role, "content": content, "at": now_iso(), **extra}


def trim_conversation(conversation: dict[str, Any]) -> None:
    """Guarda as MAX_MESSAGES mais recentes (a conversa nunca cresce sem limite).

    As mais antigas saem sem resumo: o modelo só vê as últimas que cabem, e o
    resultado das decisões antigas já está nos campos da aventura, que ele recebe
    inteiros. Os ajustes aplicados por elas saem junto: sem o cartão, não há
    Desfazer para eles, e a lista também não cresce sem limite."""
    messages = conversation.get("messages") or []
    if len(messages) > MAX_MESSAGES:
        conversation["messages"] = messages[-MAX_MESSAGES:]
        kept = {item.get("id") for item in conversation["messages"]}
        if conversation.get("applied"):
            conversation["applied"] = [e for e in conversation["applied"] if e.get("message_id") in kept]


def history_for_model(conversation: dict[str, Any], max_chars: int = HISTORY_CHARS) -> list[dict[str, str]]:
    """O que o modelo vê da conversa: as mensagens mais recentes que couberem em
    max_chars (a mais nova vai sempre). As respostas do assistente vão com o bloco
    <proposta> original (raw), para ele saber o que já propôs; as correções
    automáticas não entram."""
    picked: list[dict[str, str]] = []
    total = 0
    for item in reversed(conversation.get("messages") or []):
        if item.get("role") not in ("user", "assistant"):
            continue
        content = item.get("raw") or item.get("content") or ""
        if item.get("role") == "assistant" and item.get("status") in ("aplicada", "descartada", "desfeita"):
            content += f"\n\n[Situação desta proposta: {item['status']} pelo jogador.]"
        if picked and (total + len(content) > max_chars or len(picked) >= HISTORY_MESSAGES):
            break
        picked.append({"role": item["role"], "content": content})
        total += len(content)
    picked.reverse()
    while picked and picked[0]["role"] != "user":
        picked.pop(0)  # a conversa enviada começa pelo jogador
    return picked


def find_message(conversation: dict[str, Any], message_id: str) -> dict[str, Any]:
    for item in conversation.get("messages") or []:
        if item.get("id") == message_id:
            return item
    raise KeyError(message_id)


ASSISTANT_NUM_CTX = 8192  # contexto do assistente no Ollama (APIs: o do modelo)
ASSISTANT_NUM_PREDICT = 1500  # uma proposta de aventura inteira cabe com folga
CHARS_PER_TOKEN = 3.0  # estimativa conservadora (português e JSON gastam mais tokens)


def estimate_tokens(chars: int) -> int:
    """Tokens de um texto pelo tamanho (sem o tokenizador do modelo; arredonda para cima)."""
    return math.ceil(max(chars, 0) / CHARS_PER_TOKEN)


def assistant_inference(backend: str, num_ctx: int | None = None) -> InferenceSettings:
    """Parâmetros do assistente: respostas pensadas, sem os stops do narrador.

    num_ctx: no Ollama, com o mesmo modelo do narrador, o mesmo contexto do
    narrador. O Ollama recarrega o modelo quando o contexto pedido muda; com
    tamanhos diferentes, cada troca entre narrador e assistente seria uma recarga."""
    if backend != "ollama":
        num_ctx = 200000
    return InferenceSettings(temperature=0.6, top_p=0.95, top_k=40, repeat_penalty=1.0, repeat_last_n=0,
                             num_ctx=num_ctx or ASSISTANT_NUM_CTX, num_predict=ASSISTANT_NUM_PREDICT, stop=[],
                             keep_alive="30m", think=False)


def history_budget(backend: str, system: str, num_ctx: int | None = None) -> int:
    """Quantos caracteres da conversa cabem junto com a instrução e a resposta.

    No Ollama, um prompt maior que o contexto perde o começo, e o começo é a
    instrução do assistente: a conversa enviada encolhe para caber. Nas APIs o
    contexto é grande e vale o limite de sempre."""
    if backend != "ollama":
        return HISTORY_CHARS
    inference = assistant_inference(backend, num_ctx)
    free_tokens = inference.num_ctx - inference.num_predict - len(system) / CHARS_PER_TOKEN - 300  # margem do template
    return max(1500, min(HISTORY_CHARS, int(free_tokens * CHARS_PER_TOKEN)))


# -- resposta ao vivo e Parar ----------------------------------------------------------------


class AssistantStopped(Exception):
    """O jogador apertou Parar na resposta do assistente."""


class AssistantFeed:
    """Resposta do assistente sendo escrita, por conversa (aventura ou rascunho),
    para a página mostrar enquanto espera (GET /api/assistant-live)."""

    MAX_CHARS = 60_000

    def __init__(self):
        self._lock = threading.Lock()
        self.version = 0
        self._items: dict[str, dict[str, Any]] = {}
        self._stops: dict[str, threading.Event] = {}

    def begin(self, key: str, backend: str = "") -> threading.Event:
        with self._lock:
            self.version += 1
            self._items[key] = {"active": True, "text": "", "note": "", "backend": backend}
            stop = self._stops[key] = threading.Event()
            return stop

    def waiting_backend(self, key: str) -> str | None:
        """O backend de uma resposta que já começou e ainda não escreveu nada; None
        fora disso. É quando a página avisa da fila do Ollama (GET /api/assistant-live)."""
        with self._lock:
            item = self._items.get(key)
            if item is not None and item["active"] and not item["text"] and not item["note"]:
                return item.get("backend") or ""
            return None

    def add(self, key: str, piece: str) -> None:
        with self._lock:
            item = self._items.get(key)
            if item is not None and len(item["text"]) < self.MAX_CHARS:
                item["text"] += piece
                self.version += 1

    def note(self, key: str, text: str) -> None:
        with self._lock:
            item = self._items.get(key)
            if item is not None:
                item["note"] = text
                self.version += 1

    def end(self, key: str) -> None:
        with self._lock:
            item = self._items.get(key)
            if item is not None:
                item["active"] = False
                self.version += 1
            self._stops.pop(key, None)

    def stop(self, key: str) -> bool:
        with self._lock:
            event = self._stops.get(key)
        if event is None:
            return False
        event.set()
        return True

    def snapshot(self, key: str) -> dict[str, Any]:
        with self._lock:
            item = self._items.get(key) or {"active": False, "text": "", "note": ""}
            text, _ = strip_reasoning(item["text"])
            visible, _ = split_reply(text)
            # Enquanto escreve o bloco, a página mostra só a conversa e um aviso.
            writing_block = "<proposta" in item["text"].lower()
            return {"version": self.version, "active": item["active"], "text": visible,
                    "note": "montando a proposta…" if writing_block and item["active"] else item["note"]}


# -- uma resposta do assistente ---------------------------------------------------------------


@dataclass
class Reply:
    message: dict[str, Any]
    hidden: list[dict[str, Any]]  # correções automáticas (só na Depuração)


def run_reply(backend, backend_id: str, model: str, system: str, history: list[dict[str, str]],
              validate: Callable[[dict[str, Any]], dict[str, Any]], *, stop: threading.Event | None = None,
              on_piece: Callable[[str], None] | None = None, seed: int = 0, num_ctx: int | None = None) -> Reply:
    """Pede uma resposta ao modelo e confere a proposta, se vier uma.

    Proposta inválida volta para o modelo com os erros (no máximo CORRECTION_TRIES
    vezes); se ainda falhar, a conversa segue sem proposta e o erro fica na mensagem.

    A mensagem guarda, para a Depuração: raw (a resposta bruta; depois de uma
    correção, com o bloco corrigido no lugar), first_raw (a primeira resposta, quando
    a correção a mudou) e usage (tokens enviados e recebidos em todas as chamadas,
    contados pelo backend ou estimados pelo tamanho quando ele não informa).
    """
    inference = assistant_inference(backend_id, num_ctx)
    streaming = getattr(backend, "supports_stream", False)
    usage: dict[str, Any] = {"prompt": 0, "completion": 0, "calls": 0, "estimated": False, "backend": backend_id}

    def ask(messages: list[dict[str, str]]) -> str:
        kwargs = {}
        if streaming:
            def on_stream(kind: str, text: str) -> None:
                if stop is not None and stop.is_set():
                    raise AssistantStopped()
                if kind == "content" and on_piece:
                    on_piece(text)
            kwargs["on_stream"] = on_stream
        result = backend.complete_chat(system, messages, model, inference, seed, **kwargs)
        if stop is not None and stop.is_set():
            raise AssistantStopped()
        text = result.text or ""
        usage["calls"] += 1
        sent = result.prompt_tokens
        if sent is None:
            sent = estimate_tokens(len(system) + sum(len(m.get("content") or "") for m in messages))
        received = result.generated_tokens
        if received is None:
            received = estimate_tokens(len(text))
        usage["estimated"] = usage["estimated"] or result.prompt_tokens is None or result.generated_tokens is None
        usage["prompt"] += sent
        usage["completion"] += received
        return text

    messages = list(history)
    raw = ask(messages)
    first_raw = raw
    visible, block = split_reply(raw)
    hidden: list[dict[str, Any]] = []
    proposal = None
    error = None
    tries = 0
    while block is not None:
        try:
            proposal = validate(parse_block(block))
            error = None
            break
        except ProposalError as exc:
            error = exc.errors
            if tries >= CORRECTION_TRIES:
                break
            tries += 1
            fix = ("[Mensagem automática do jogo, não do jogador] A proposta não pôde ser usada:\n- "
                   + "\n- ".join(exc.errors)
                   + "\nResponda só com o bloco <proposta> corrigido, completo, sem repetir a conversa.")
            hidden.append({"role": "user", "content": fix, "errors": exc.errors})
            messages = [*messages, {"role": "assistant", "content": raw}, {"role": "user", "content": fix}]
            if on_piece:
                on_piece("")
            raw_fix = ask(messages)
            hidden.append({"role": "assistant", "content": raw_fix})
            _, block = split_reply(raw_fix)
            if block is not None:
                raw = _replace_block(raw, raw_fix)  # o histórico guarda a versão corrigida
    if not visible and proposal is not None:
        visible = "Montei a proposta abaixo."
    extra: dict[str, Any] = {"raw": raw, "usage": usage}
    if raw != first_raw:
        extra["first_raw"] = first_raw  # o bloco original, antes da correção
    if proposal is not None:
        extra.update(proposal=proposal, status="nova")
    elif error:
        extra["proposal_error"] = error
        visible = (visible + "\n\n" if visible else "") + (
            "(Não consegui montar uma proposta válida desta vez. Peça de novo ou diga o que quer mudar.)")
    return Reply(message=message("assistant", visible, **extra), hidden=hidden)


def _replace_block(raw: str, fixed: str) -> str:
    """O texto original com o bloco corrigido no lugar (é o que fica no histórico)."""
    _, block = split_reply(fixed)
    visible, _ = split_reply(raw)
    return f"{visible}\n\n<proposta>\n{block}\n</proposta>" if block is not None else raw
