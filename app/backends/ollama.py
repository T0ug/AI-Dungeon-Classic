"""Cliente do Ollama.

Texto puro (preset Classic e modelos base): /api/generate com raw: true, sem
system prompt nem template; o texto vai direto ao modelo. Modo chat (modelos
de chat, opcional): /api/chat com mensagens, e o Ollama aplica o template.
"""

from __future__ import annotations

import json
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


def _same_model(wanted: str, available: str) -> bool:
    if ":" not in wanted:
        return available == wanted or available == f"{wanted}:latest"
    return available == wanted


class OllamaClient:
    name = "ollama"
    label = "Ollama"

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        timeout: float = 180.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._client.close()

    @staticmethod
    def build_options(settings: InferenceSettings, seed: int) -> dict[str, Any]:
        return {
            "temperature": settings.temperature,
            "top_p": settings.top_p,
            "top_k": settings.top_k,
            "repeat_penalty": settings.repeat_penalty,
            "repeat_last_n": settings.repeat_last_n,
            # Enviado sempre: o Modelfile do aidungeon define num_ctx 900.
            "num_ctx": settings.num_ctx,
            "num_predict": settings.num_predict,
            "stop": list(settings.stop),
            "seed": seed,
        }

    @classmethod
    def build_payload(cls, prompt: str, model: str, settings: InferenceSettings, seed: int) -> dict[str, Any]:
        return {
            "model": model,
            "prompt": prompt,
            "raw": True,
            "stream": False,
            "keep_alive": settings.keep_alive,
            "options": cls.build_options(settings, seed),
        }

    @classmethod
    def build_chat_payload(cls, system: str, messages: list[dict], model: str, settings: InferenceSettings,
                           seed: int) -> dict[str, Any]:
        full = ([{"role": "system", "content": system}] if system else []) + list(messages)
        return {
            "model": model,
            "messages": full,
            "stream": False,
            "think": False,  # modelos de raciocínio (qwen3...) respondem direto
            "keep_alive": settings.keep_alive,
            "options": cls.build_options(settings, seed),
        }

    def _unavailable(self) -> BackendUnavailable:
        return BackendUnavailable(
            f"Não foi possível conectar ao Ollama em {self.base_url}. "
            "Abra o Ollama (ou rode 'ollama serve') e tente de novo."
        )

    def _post(self, path: str, payload: dict[str, Any]) -> httpx.Response:
        timeout = self._client.timeout
        if payload.get("options", {}).get("num_ctx", 0) > 8192 and timeout.read is not None:
            # Um histórico de ~9k tokens levou 173 s em CPU no teste de 16k.
            # A primeira avaliação precisa de margem além dos 180 s normais;
            # mantém os limites de conexão/escrita e timeouts maiores do usuário.
            timeout = httpx.Timeout(
                connect=timeout.connect, read=max(timeout.read, 300.0),
                write=timeout.write, pool=timeout.pool,
            )
        try:
            return self._client.post(path, json=payload, timeout=timeout)
        except httpx.TimeoutException as exc:
            raise BackendTimeout(
                "O Ollama demorou demais para responder. O modelo pode estar carregando; tente de novo."
            ) from exc
        except httpx.TransportError as exc:
            raise self._unavailable() from exc

    def _check(self, response: httpx.Response, model: str) -> dict[str, Any]:
        if response.status_code == 404:
            raise ModelNotFound(
                f"O modelo '{model}' não foi encontrado no Ollama. Confira com 'ollama list'."
            )
        if response.status_code >= 400:
            try:
                detail = response.json().get("error", response.text)
            except ValueError:
                detail = response.text
            raise BackendError(f"O Ollama recusou a requisição ({response.status_code}): {detail}")

        try:
            return response.json()
        except ValueError as exc:
            raise BackendError("O Ollama devolveu uma resposta que não é JSON.") from exc

    @staticmethod
    def _result(data: dict[str, Any], text: str, elapsed: float) -> GenerationResult:
        eval_ns = data.get("eval_duration")
        return GenerationResult(
            text=text,
            prompt_tokens=data.get("prompt_eval_count"),
            generated_tokens=data.get("eval_count"),
            duration_s=elapsed,
            eval_duration_s=eval_ns / 1e9 if eval_ns else None,
            done_reason=data.get("done_reason"),
        )

    def complete(self, prompt: str, model: str, settings: InferenceSettings, seed: int) -> GenerationResult:
        payload = self.build_payload(prompt, model, settings, seed)
        started = time.perf_counter()
        response = self._post("/api/generate", payload)
        elapsed = time.perf_counter() - started
        data = self._check(response, model)
        return self._result(data, data.get("response", ""), elapsed)

    def complete_chat(self, system: str, messages: list[dict], model: str, settings: InferenceSettings,
                      seed: int) -> GenerationResult:
        """Modo chat: POST /api/chat com as mensagens e as mesmas opções do complete."""
        payload = self.build_chat_payload(system, messages, model, settings, seed)
        started = time.perf_counter()
        response = self._post("/api/chat", payload)
        if response.status_code == 400 and "think" in response.text.lower():
            payload.pop("think")  # modelo que não aceita o parâmetro
            response = self._post("/api/chat", payload)
        elapsed = time.perf_counter() - started
        data = self._check(response, model)
        return self._result(data, (data.get("message") or {}).get("content") or "", elapsed)

    def list_models(self) -> list[str]:
        tags = self._client.get("/api/tags", timeout=5.0).json()
        return sorted(m.get("name", "") for m in tags.get("models", []))

    # -- chat simples (tradução) ---------------------------------------------

    def chat(self, system: str, user: str, model: str, temperature: float = 0.2, max_tokens: int = 2048) -> str:
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": False,  # modelos de raciocínio (qwen3...) respondem direto
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        for attempt in range(2):
            try:
                response = self._client.post("/api/chat", json=body)
            except httpx.TimeoutException as exc:
                raise BackendTimeout("O Ollama demorou demais para traduzir.") from exc
            except httpx.TransportError as exc:
                raise self._unavailable() from exc
            if response.status_code == 400 and attempt == 0 and "think" in response.text.lower():
                body.pop("think")  # modelo que não aceita o parâmetro
                continue
            break
        if response.status_code == 404:
            raise ModelNotFound(f"O modelo '{model}' não foi encontrado no Ollama.")
        if response.status_code >= 400:
            raise BackendError(f"O Ollama recusou a tradução ({response.status_code}): {response.text[:200]}")
        return (response.json().get("message") or {}).get("content", "")

    # -- gerenciamento de modelos (aba Modelos) --------------------------------

    def list_models_detailed(self) -> list[dict[str, Any]]:
        try:
            tags = self._client.get("/api/tags", timeout=10.0).json()
        except (httpx.TransportError, ValueError) as exc:
            raise self._unavailable() from exc
        result = []
        for m in tags.get("models", []):
            details = m.get("details") or {}
            result.append({
                "name": m.get("name", ""),
                "size": m.get("size"),
                "modified_at": m.get("modified_at"),
                "family": details.get("family"),
                "parameter_size": details.get("parameter_size"),
                "quantization": details.get("quantization_level"),
            })
        return sorted(result, key=lambda m: m["name"])

    def pull(self, source: str, on_progress, should_stop) -> None:
        """Baixa um modelo (nome da biblioteca do Ollama ou hf.co/usuario/repo:quant).

        on_progress recebe cada linha de progresso do Ollama; should_stop() cancela.
        """
        body = {"model": source, "name": source, "stream": True}
        try:
            with self._client.stream("POST", "/api/pull", json=body,
                                     timeout=httpx.Timeout(30.0, read=None)) as response:
                if response.status_code >= 400:
                    response.read()
                    raise BackendError(f"O Ollama recusou o download: {response.text[:200]}")
                for line in response.iter_lines():
                    if should_stop():
                        return
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if data.get("error"):
                        raise BackendError(f"Ollama: {data['error']}")
                    on_progress(data)
        except httpx.TransportError as exc:
            raise self._unavailable() from exc

    def copy(self, source: str, destination: str) -> None:
        try:
            response = self._client.post("/api/copy", json={"source": source, "destination": destination})
        except httpx.TransportError as exc:
            raise self._unavailable() from exc
        if response.status_code >= 400:
            raise BackendError(f"O Ollama não copiou {source} para {destination}: {response.text[:200]}")

    def delete(self, name: str) -> None:
        try:
            response = self._client.request("DELETE", "/api/delete", json={"model": name, "name": name})
        except httpx.TransportError as exc:
            raise self._unavailable() from exc
        if response.status_code == 404:
            raise ModelNotFound(f"O modelo '{name}' não está instalado.")
        if response.status_code >= 400:
            raise BackendError(f"O Ollama não removeu '{name}': {response.text[:200]}")

    def status(self, model: str) -> BackendStatus:
        try:
            version = self._client.get("/api/version", timeout=5.0).json().get("version")
            tags = self._client.get("/api/tags", timeout=5.0).json()
        except (httpx.TransportError, ValueError):
            return BackendStatus(
                reachable=False,
                model_available=False,
                backend=self.name,
                model=model,
                message=self._unavailable().user_message,
            )
        names = [m.get("name", "") for m in tags.get("models", [])]
        available = any(_same_model(model, n) for n in names)
        message = "" if available else (
            f"O Ollama está rodando, mas o modelo '{model}' não está instalado."
        )
        return BackendStatus(
            reachable=True,
            model_available=available,
            backend=self.name,
            model=model,
            version=version,
            models=names,
            message=message,
        )
