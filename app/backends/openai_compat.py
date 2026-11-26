"""Cliente genérico para servidores com /v1/completions (texto puro, não chat).

Serve para llama.cpp (llama-server), KoboldCpp, LM Studio, vLLM e outros que
imitam a API de completions da OpenAI. Só usa /v1/completions: nada de
/v1/chat/completions, mensagens ou system prompt.

Parâmetros como top_k e repeat_penalty não fazem parte da API oficial; os
servidores locais costumam aceitá-los. Para um servidor que recusa campos
desconhecidos, crie o cliente com send_extras=False (AIDC_COMPAT_EXTRAS=0).
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from ..config import InferenceSettings
from .base import (
    BackendError,
    BackendStatus,
    BackendTimeout,
    BackendUnavailable,
    GenerationResult,
    ModelNotFound,
)


class OpenAICompatClient:
    name = "openai_compat"
    label = "/v1/completions"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080/v1",
        api_key: str | None = None,
        timeout: float = 180.0,
        send_extras: bool = True,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.send_extras = send_extras
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout, headers=headers, transport=transport)

    def close(self) -> None:
        self._client.close()

    def build_payload(self, prompt: str, model: str, settings: InferenceSettings, seed: int) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "max_tokens": settings.num_predict,
            "temperature": settings.temperature,
            "top_p": settings.top_p,
            "seed": seed,
            "stream": False,
        }
        if settings.stop:
            payload["stop"] = list(settings.stop)[:4]  # limite da API da OpenAI
        if self.send_extras:
            payload.update(
                {
                    "top_k": settings.top_k,
                    "repeat_penalty": settings.repeat_penalty,  # llama.cpp, LM Studio
                    "repetition_penalty": settings.repeat_penalty,  # vLLM, KoboldCpp
                    "repeat_last_n": settings.repeat_last_n,  # llama.cpp
                }
            )
        return payload

    def _unavailable(self) -> BackendUnavailable:
        return BackendUnavailable(
            f"Não foi possível conectar ao servidor em {self.base_url}. "
            "Confira se o llama.cpp, KoboldCpp ou LM Studio está rodando com a API ligada."
        )

    def complete(self, prompt: str, model: str, settings: InferenceSettings, seed: int) -> GenerationResult:
        payload = self.build_payload(prompt, model, settings, seed)
        started = time.perf_counter()
        try:
            response = self._client.post("/completions", json=payload)
        except httpx.TimeoutException as exc:
            raise BackendTimeout("O servidor demorou demais para responder.") from exc
        except httpx.TransportError as exc:
            raise self._unavailable() from exc
        elapsed = time.perf_counter() - started

        if response.status_code in (401, 403):
            raise BackendError("O servidor recusou a chave de API (defina AIDC_COMPAT_KEY).")
        if response.status_code == 404:
            raise ModelNotFound(
                f"O servidor em {self.base_url} não encontrou /completions ou o modelo '{model}'."
            )
        if response.status_code >= 400:
            try:
                detail = response.json()
                detail = detail.get("error", detail)
                if isinstance(detail, dict):
                    detail = detail.get("message", detail)
            except ValueError:
                detail = response.text
            raise BackendError(f"O servidor recusou a requisição ({response.status_code}): {detail}")

        try:
            data = response.json()
            choice = data["choices"][0]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise BackendError("O servidor devolveu uma resposta fora do formato de /v1/completions.") from exc

        usage = data.get("usage") or {}
        generated = usage.get("completion_tokens")
        timings = data.get("timings") or {}  # llama.cpp informa o tempo da geração
        eval_ms = timings.get("predicted_ms")
        return GenerationResult(
            text=choice.get("text") or "",
            prompt_tokens=usage.get("prompt_tokens"),
            generated_tokens=generated,
            duration_s=elapsed,
            # sem timings, usa o tempo total (inclui o processamento do prompt)
            eval_duration_s=(eval_ms / 1000) if eval_ms else (elapsed if generated else None),
            done_reason=choice.get("finish_reason"),
        )

    def list_models(self) -> list[str]:
        data = self._client.get("/models", timeout=5.0).json()
        return [m.get("id", "") for m in data.get("data", []) if m.get("id")]

    def status(self, model: str) -> BackendStatus:
        try:
            names = self.list_models()
        except (httpx.TransportError, ValueError, AttributeError):
            return BackendStatus(
                reachable=False, model_available=False, backend=self.name, model=model,
                message=self._unavailable().user_message,
            )
        # Servidores de um modelo só (llama.cpp, KoboldCpp) ignoram o nome pedido.
        available = model in names or len(names) <= 1
        message = "" if available else f"O servidor não lista o modelo '{model}'. Disponíveis: {', '.join(names)}"
        return BackendStatus(
            reachable=True, model_available=available, backend=self.name, model=model, models=names, message=message,
        )
