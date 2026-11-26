"""Backends de chat por API: OpenAI, Claude (Anthropic) e 9router.

Essas APIs não oferecem texto puro. No modo chat (preset api_chat) a história
vai como conversa estruturada (complete_chat); no modo texto puro, inteira numa
mensagem, com uma instrução de narrador (complete). O resultado passa pelo
mesmo pós-processamento dos modelos locais (corte no ">", frase incompleta...).

Os modelos novos recusam alguns parâmetros (por exemplo temperature ou stop
nos modelos de raciocínio da OpenAI). Quando a API recusa um parâmetro, o
cliente tenta de novo sem ele e lembra disso para aquele modelo.
"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from ..config import InferenceSettings
from .base import BackendError, BackendStatus, BackendTimeout, BackendUnavailable, GenerationResult, ModelNotFound

STORY_SYSTEM = (
    "You are the narrator of a classic text adventure in the style of AI Dungeon (2019). "
    "The user message contains the story so far, written in second person. Lines starting "
    "with '>' are the player's actions. Continue the story from exactly where the text stops: "
    "if it ends in the middle of a sentence, finish that sentence. Write only what happens "
    "next, about {words} words of plain prose in English. Never write the player's next action, "
    "never start a line with '>', never decide or speak for the player, and do not add "
    "commentary, titles, markdown or quotation marks around your answer."
)

# Parâmetros que podemos tirar se a API recusar.
_OPTIONAL = ("temperature", "top_p", "stop", "stop_sequences", "seed")


_REFUSAL_WORDS = ("unsupported", "not supported", "does not support", "unrecognized", "unknown",
                  "not allowed", "only the default", "cannot both", "extra inputs", "invalid")


def _refused_param(message: str) -> str | None:
    """Qual parâmetro a API recusou. Usa o que aparece primeiro na mensagem:
    "Unsupported parameter: 'max_tokens' ... use 'max_completion_tokens'" → max_tokens."""
    lower = message.lower()
    if not any(w in lower for w in _REFUSAL_WORDS):
        return None
    found = [(lower.find(p), -len(p), p) for p in _OPTIONAL + ("max_completion_tokens", "max_tokens") if p in lower]
    return min(found)[2] if found else None


class ChatBackend:
    """Base comum. As subclasses implementam _send(model, system, messages, opts)."""

    kind = "chat"
    name = "chat"
    label = "chat"

    def __init__(self, base_url: str, api_key: str = "", timeout: float = 180.0,
                 transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._transport = transport
        self._dropped: dict[str, set[str]] = {}
        self._client = self._make_client()

    def _make_client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=self.timeout, headers=self._headers(),
                            transport=self._transport)

    def _headers(self) -> dict[str, str]:
        return {}

    def configured(self) -> bool:
        return bool(self.api_key)

    def _missing_key(self) -> BackendError:
        return BackendError(f"Configure a chave de API de {self.label} em Modelos → Provedores.")

    # -- história ------------------------------------------------------------

    @staticmethod
    def _story_opts(settings: InferenceSettings, seed: int) -> dict[str, Any]:
        return {
            "temperature": settings.temperature,
            "stop": [s for s in settings.stop if s.strip()][:4],
            "seed": seed,
            # Folga para terminar a frase (e para o raciocínio de modelos que pensam antes).
            "max_tokens": max(settings.num_predict * 3, 1024),
        }

    def complete(self, prompt: str, model: str, settings: InferenceSettings, seed: int) -> GenerationResult:
        """Texto puro: a história inteira numa mensagem de usuário."""
        words = max(20, round(settings.num_predict * 0.75))
        system = STORY_SYSTEM.format(words=words)
        result = self.complete_chat(system, [{"role": "user", "content": prompt}], model, settings, seed)
        # O chat devolve a continuação sem o espaço que a separa da frase anterior.
        if prompt and not prompt[-1].isspace() and result.text[:1].isalnum():
            result.text = " " + result.text
        return result

    def complete_chat(self, system: str, messages: list[dict], model: str, settings: InferenceSettings,
                      seed: int) -> GenerationResult:
        """Modo chat: instrução de sistema + conversa estruturada (mesmos opts de complete)."""
        started = time.perf_counter()
        text, usage, finish = self._send(model, system, list(messages), self._story_opts(settings, seed))
        elapsed = time.perf_counter() - started
        return GenerationResult(
            text=text,
            prompt_tokens=usage.get("prompt"),
            generated_tokens=usage.get("completion"),
            duration_s=elapsed,
            eval_duration_s=elapsed if usage.get("completion") else None,
            done_reason=finish,
        )

    # -- tradução e outros usos ----------------------------------------------

    def chat(self, system: str, user: str, model: str, temperature: float = 0.2, max_tokens: int = 2048) -> str:
        text, _, _ = self._send(model, system, [{"role": "user", "content": user}],
                                {"temperature": temperature, "max_tokens": max_tokens})
        return text

    # -- transporte ------------------------------------------------------------

    def _request(self, path: str, body: dict) -> dict:
        try:
            response = self._client.post(path, json=body)
        except httpx.TimeoutException as exc:
            raise BackendTimeout(f"{self.label} demorou demais para responder.") from exc
        except httpx.TransportError as exc:
            raise BackendUnavailable(f"Não foi possível conectar a {self.label} em {self.base_url}.") from exc
        if response.status_code in (401, 403):
            raise BackendError(f"{self.label} recusou a chave de API ({response.status_code}). Confira em Modelos → Provedores.")
        if response.status_code == 404:
            raise ModelNotFound(f"{self.label}: modelo ou endereço não encontrado ({self._error_text(response)}).")
        if response.status_code == 429:
            raise BackendError(f"{self.label}: limite de uso ou de créditos atingido ({self._error_text(response)}).")
        if response.status_code >= 400:
            raise _ParamError(response.status_code, self._error_text(response))
        try:
            return response.json()
        except ValueError as exc:
            raise BackendError(f"{self.label} devolveu uma resposta que não é JSON.") from exc

    @staticmethod
    def _error_text(response: httpx.Response) -> str:
        try:
            data = response.json()
            err = data.get("error", data)
            if isinstance(err, dict):
                err = err.get("message") or err
            return str(err)[:300]
        except ValueError:
            return response.text[:300]

    def _with_retries(self, model: str, build, path: str) -> dict:
        """Envia; se a API recusar um parâmetro opcional, tira e tenta de novo (até 3 vezes)."""
        dropped = self._dropped.setdefault(model, set())
        for _ in range(4):
            body = build(dropped)
            try:
                return self._request(path, body)
            except _ParamError as exc:
                param = _refused_param(exc.message)
                if not param or param in dropped:
                    raise BackendError(f"{self.label} recusou a requisição ({exc.status}): {exc.message}") from None
                dropped.add(param)
        raise BackendError(f"{self.label} recusou a requisição depois de ajustar os parâmetros.")

    def _send(self, model: str, system: str, messages: list[dict], opts: dict) -> tuple[str, dict, str | None]:
        raise NotImplementedError

    def list_models(self) -> list[str]:
        return [m["id"] for m in self.list_models_labeled()]

    def list_models_labeled(self) -> list[dict]:
        raise NotImplementedError

    def status(self, model: str) -> BackendStatus:
        if not self.configured():
            return BackendStatus(False, False, self.name, model, message=self._missing_key().user_message)
        try:
            names = self.list_models()
        except BackendError as exc:
            return BackendStatus(False, False, self.name, model, message=exc.user_message)
        available = model in names or not names
        return BackendStatus(True, available, self.name, model, models=names,
                             message="" if available else f"{self.label} não lista o modelo '{model}'.")


class _ParamError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------------


_OPENAI_NON_CHAT = re.compile(
    r"embedding|tts|whisper|dall-e|image|audio|realtime|transcribe|moderation|search|computer-use|codex|sora",
    re.IGNORECASE,
)


class OpenAIChatClient(ChatBackend):
    """OpenAI e servidores compatíveis com /v1/chat/completions (como o 9router)."""

    def __init__(self, base_url: str = "https://api.openai.com/v1", api_key: str = "", *,
                 name: str = "openai", label: str = "OpenAI", require_key: bool = True,
                 timeout: float = 180.0, transport: httpx.BaseTransport | None = None):
        self.name, self.label, self.require_key = name, label, require_key
        self.official = "api.openai.com" in base_url
        super().__init__(base_url, api_key, timeout, transport)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def configured(self) -> bool:
        return bool(self.api_key) or not self.require_key

    def _send(self, model, system, messages, opts):
        if not self.configured():
            raise self._missing_key()
        # A OpenAI usa max_completion_tokens; servidores compatíveis costumam aceitar só max_tokens.
        token_param = "max_completion_tokens" if self.official else "max_tokens"

        def build(dropped):
            body: dict[str, Any] = {"model": model, "messages": [{"role": "system", "content": system}, *messages]}
            other = "max_tokens" if token_param == "max_completion_tokens" else "max_completion_tokens"
            body[other if token_param in dropped else token_param] = opts["max_tokens"]
            if "temperature" not in dropped and opts.get("temperature") is not None:
                body["temperature"] = min(max(opts["temperature"], 0.0), 2.0)
            if "stop" not in dropped and opts.get("stop"):
                body["stop"] = opts["stop"]
            if "seed" not in dropped and opts.get("seed") is not None:
                body["seed"] = opts["seed"]
            return body

        data = self._with_retries(model, build, "/chat/completions")
        try:
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise BackendError(f"{self.label} devolveu uma resposta fora do formato esperado.") from exc
        usage = data.get("usage") or {}
        return text, {"prompt": usage.get("prompt_tokens"), "completion": usage.get("completion_tokens")}, choice.get("finish_reason")

    def list_models_labeled(self) -> list[dict]:
        if not self.configured():
            raise self._missing_key()
        try:
            response = self._client.get("/models", timeout=15.0)
        except httpx.TransportError as exc:
            raise BackendUnavailable(f"Não foi possível conectar a {self.label} em {self.base_url}.") from exc
        if response.status_code in (401, 403):
            raise BackendError(f"{self.label} recusou a chave de API.")
        if response.status_code >= 400:
            raise BackendError(f"{self.label}: erro {response.status_code} ao listar modelos.")
        ids = [m.get("id", "") for m in (response.json().get("data") or []) if m.get("id")]
        if self.official:  # a lista da OpenAI traz embeddings, áudio, imagem...
            ids = [i for i in ids if not _OPENAI_NON_CHAT.search(i)]
        return [{"id": i, "label": i} for i in sorted(set(ids))]


class AnthropicClient(ChatBackend):
    """Claude pela Messages API (/v1/messages)."""

    name = "anthropic"
    label = "Claude"
    VERSION = "2023-06-01"

    def __init__(self, api_key: str = "", base_url: str = "https://api.anthropic.com",
                 timeout: float = 180.0, transport: httpx.BaseTransport | None = None):
        super().__init__(base_url, api_key, timeout, transport)

    def _headers(self) -> dict[str, str]:
        headers = {"anthropic-version": self.VERSION}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        return headers

    def _send(self, model, system, messages, opts):
        if not self.configured():
            raise self._missing_key()

        def build(dropped):
            body: dict[str, Any] = {"model": model, "system": system, "messages": messages,
                                    "max_tokens": opts["max_tokens"]}
            if "temperature" not in dropped and opts.get("temperature") is not None:
                body["temperature"] = min(max(opts["temperature"], 0.0), 1.0)
            if "stop_sequences" not in dropped and opts.get("stop"):
                body["stop_sequences"] = opts["stop"]
            return body

        data = self._with_retries(model, build, "/v1/messages")
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        usage = data.get("usage") or {}
        return text, {"prompt": usage.get("input_tokens"), "completion": usage.get("output_tokens")}, data.get("stop_reason")

    def list_models_labeled(self) -> list[dict]:
        if not self.configured():
            raise self._missing_key()
        try:
            response = self._client.get("/v1/models", params={"limit": 1000}, timeout=15.0)
        except httpx.TransportError as exc:
            raise BackendUnavailable(f"Não foi possível conectar a {self.label}.") from exc
        if response.status_code in (401, 403):
            raise BackendError(f"{self.label} recusou a chave de API.")
        if response.status_code >= 400:
            raise BackendError(f"{self.label}: erro {response.status_code} ao listar modelos.")
        models = response.json().get("data") or []
        return [{"id": m["id"], "label": m.get("display_name") or m["id"]} for m in models if m.get("id")]
