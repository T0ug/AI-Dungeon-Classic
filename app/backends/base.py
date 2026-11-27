"""Interface entre o jogo e o motor de inferência.

O jogo conhece complete(prompt) -> texto (texto puro) e, no modo chat,
complete_chat(system, messages) -> texto. Backends de raw completion (llama.cpp,
KoboldCpp, LM Studio via /v1/completions) só implementam complete.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ..config import InferenceSettings


class BackendError(Exception):
    """Erro do backend com uma mensagem pronta para o jogador."""

    kind = "backend_error"

    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


class BackendUnavailable(BackendError):
    kind = "backend_unavailable"


class ModelNotFound(BackendError):
    kind = "model_not_found"


class BackendTimeout(BackendError):
    kind = "backend_timeout"


class StreamAborted(BackendError):
    """A geração foi interrompida pelo botão Parar (a conexão foi fechada)."""

    kind = "aborted"


@dataclass
class GenerationResult:
    text: str
    prompt_tokens: int | None = None  # contagem do próprio backend
    generated_tokens: int | None = None
    duration_s: float = 0.0  # tempo total da requisição
    eval_duration_s: float | None = None  # só a geração dos tokens
    done_reason: str | None = None
    # Raciocínio do modelo (think), só para exibir: nunca entra no contexto.
    reasoning: str = ""

    @property
    def tokens_per_second(self) -> float | None:
        if self.generated_tokens and self.eval_duration_s:
            return self.generated_tokens / self.eval_duration_s
        return None


@dataclass
class BackendStatus:
    reachable: bool
    model_available: bool
    backend: str
    model: str
    version: str | None = None
    models: list[str] = field(default_factory=list)
    message: str = ""


class CompletionBackend(Protocol):
    name: str

    def complete(
        self, prompt: str, model: str, settings: InferenceSettings, seed: int
    ) -> GenerationResult: ...

    def status(self, model: str) -> BackendStatus: ...


class ChatCompletionBackend(CompletionBackend, Protocol):
    """Backend que também aceita o modo chat (Ollama /api/chat, OpenAI, Claude, 9router).

    messages: [{"role": "user" | "assistant", "content": ...}], sem a mensagem de
    sistema, que vai em system. Usa as mesmas opções (e seed) de complete.
    """

    def complete_chat(
        self, system: str, messages: list[dict], model: str, settings: InferenceSettings, seed: int
    ) -> GenerationResult: ...
