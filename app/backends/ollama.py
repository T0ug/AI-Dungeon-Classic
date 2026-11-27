"""Cliente do Ollama.

Texto puro (preset Classic e modelos base): /api/generate com raw: true, sem
system prompt nem template; o texto vai direto ao modelo. Modo chat (modelos
de chat, opcional): /api/chat com mensagens, e o Ollama aplica o template.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from contextlib import contextmanager
from typing import Any

import httpcore
import httpx

from ..config import InferenceSettings
from .base import (
    BackendError,
    BackendStatus,
    BackendTimeout,
    BackendUnavailable,
    GenerationResult,
    ModelNotFound,
    StreamAborted,
)


class _TrackingBackend(httpcore.SyncBackend):
    """Guarda os sockets abertos para o botão Parar poder derrubá-los: fechar o
    cliente HTTP não interrompe uma leitura bloqueada (Ollama lendo o prompt), mas
    shutdown() no socket sim, e o Ollama percebe a desconexão e cancela."""

    def __init__(self):
        super().__init__()
        self.streams: list[Any] = []
        self.aborted = False

    def connect_tcp(self, *args, **kwargs):
        stream = super().connect_tcp(*args, **kwargs)
        self.streams.append(stream)
        if self.aborted:  # Parar chegou antes de a conexão abrir
            self.shutdown_all()
        return stream

    def shutdown_all(self) -> None:
        self.aborted = True
        for stream in self.streams:
            sock = getattr(stream, "_sock", None)
            if sock is None:
                continue
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.streams.clear()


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
        self._transport = transport
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)
        # Gerações usam uma conexão só delas: o botão Parar fecha essa conexão
        # (e a próxima geração ganha outra). Status, listas e tradução ficam no _client.
        self._streams_lock = threading.Lock()
        self._streams: list[dict[str, Any]] = []
        self._gen_client: httpx.Client | None = None
        self._gen_backend: _TrackingBackend | None = None

    def _new_generation_client(self) -> httpx.Client:
        """Cliente das gerações. Sem transporte de teste, os sockets são rastreados
        para o Parar derrubá-los (veja _TrackingBackend)."""
        if self._transport is not None:
            self._gen_backend = None
            return httpx.Client(base_url=self.base_url, timeout=self._client.timeout, transport=self._transport)
        transport = httpx.HTTPTransport()
        backend = _TrackingBackend()
        try:
            transport._pool._network_backend = backend  # noqa: SLF001 - sem API pública para isso
            self._gen_backend = backend
        except AttributeError:  # outra versão do httpcore: o Parar vale no próximo pedaço
            self._gen_backend = None
        return httpx.Client(base_url=self.base_url, timeout=self._client.timeout, transport=transport)

    @contextmanager
    def _generation_stream(self, path: str, payload: dict[str, Any]):
        """Streaming de uma geração que abort_generation() interrompe na hora: também
        enquanto o Ollama lê o prompt ou espera na fila, antes de qualquer pedaço."""
        with self._streams_lock:
            if self._gen_client is None:
                self._gen_client = self._new_generation_client()
            entry: dict[str, Any] = {"client": self._gen_client, "backend": self._gen_backend, "aborted": False}
            self._streams.append(entry)
        try:
            try:
                with entry["client"].stream("POST", path, json=payload, timeout=self._timeout(payload)) as response:
                    yield response, entry
            except (httpx.HTTPError, httpx.StreamError, RuntimeError) as exc:
                if entry["aborted"]:
                    raise StreamAborted("Geração interrompida.") from exc
                raise
        finally:
            with self._streams_lock:
                if entry in self._streams:
                    self._streams.remove(entry)

    def abort_generation(self) -> int:
        """Botão Parar: fecha a conexão das gerações em andamento."""
        with self._streams_lock:
            entries = list(self._streams)
            clients = {id(e["client"]): e["client"] for e in entries}
            backends = {id(e["backend"]): e["backend"] for e in entries if e.get("backend") is not None}
            if entries:
                self._gen_client = None  # a próxima geração abre outra conexão
                self._gen_backend = None
            for entry in entries:
                entry["aborted"] = True
        for backend in backends.values():
            backend.shutdown_all()  # destrava a leitura e o Ollama cancela a geração
        for client in clients.values():
            try:
                client.close()
            except Exception:  # noqa: BLE001 - fechar é o melhor esforço
                pass
        return len(entries)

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

    def _timeout(self, payload: dict[str, Any]) -> httpx.Timeout:
        timeout = self._client.timeout
        if payload.get("options", {}).get("num_ctx", 0) > 8192 and timeout.read is not None:
            # Um histórico de ~9k tokens levou 173 s em CPU no teste de 16k.
            # A primeira avaliação precisa de margem além dos 180 s normais;
            # mantém os limites de conexão/escrita e timeouts maiores do usuário.
            timeout = httpx.Timeout(
                connect=timeout.connect, read=max(timeout.read, 300.0),
                write=timeout.write, pool=timeout.pool,
            )
        return timeout

    def _post(self, path: str, payload: dict[str, Any]) -> httpx.Response:
        timeout = self._timeout(payload)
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

    def complete(self, prompt: str, model: str, settings: InferenceSettings, seed: int,
                 on_stream=None) -> GenerationResult:
        """Texto puro. Com on_stream, a resposta vem em streaming: on_stream("content",
        pedaço) recebe cada pedaço, para a página mostrar a narração sendo escrita."""
        payload = self.build_payload(prompt, model, settings, seed)
        started = time.perf_counter()
        if on_stream is not None:
            payload["stream"] = True
            text, data = self._stream_generate(payload, model, on_stream)
            return self._result(data, text, time.perf_counter() - started)
        response = self._post("/api/generate", payload)
        elapsed = time.perf_counter() - started
        data = self._check(response, model)
        return self._result(data, data.get("response", ""), elapsed)

    def _stream_generate(self, payload: dict[str, Any], model: str, emit) -> tuple[str, dict[str, Any]]:
        text, final = "", {}
        try:
            with self._generation_stream("/api/generate", payload) as (response, entry):
                if response.status_code >= 400:
                    response.read()
                    self._check(response, model)
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                    except ValueError as exc:
                        raise BackendError("O Ollama devolveu uma resposta que não é JSON.") from exc
                    if data.get("error"):
                        raise BackendError(f"Ollama: {data['error']}")
                    if data.get("response"):
                        text += data["response"]
                        emit("content", data["response"])
                    if data.get("done"):
                        final = data
                        break
        except httpx.TimeoutException as exc:
            raise BackendTimeout(
                "O Ollama demorou demais para responder. O modelo pode estar carregando; tente de novo."
            ) from exc
        except httpx.TransportError as exc:
            raise self._unavailable() from exc
        if entry["aborted"]:
            raise StreamAborted("Geração interrompida.")
        return text, final

    # O motor só passa on_stream a backends que declaram suporte.
    supports_stream = True
    # Depois do limite da narração, quantos pedaços ainda lemos (sem usar) para
    # pegar a contagem real do prompt no pedaço final.
    CAPPED_EXTRA_CHUNKS = 24

    def complete_chat(self, system: str, messages: list[dict], model: str, settings: InferenceSettings,
                      seed: int, on_stream=None) -> GenerationResult:
        """Modo chat: POST /api/chat com as mensagens e as mesmas opções do complete.

        Com settings.think ou on_stream, a resposta vem em streaming: on_stream(kind,
        texto) recebe cada pedaço do raciocínio ("thinking") e da narração ("content").
        """
        if settings.think or on_stream is not None:
            return self._stream_chat(system, messages, model, settings, seed, on_stream)
        payload = self.build_chat_payload(system, messages, model, settings, seed)
        started = time.perf_counter()
        response = self._post("/api/chat", payload)
        if response.status_code == 400 and "think" in response.text.lower():
            payload.pop("think")  # modelo que não aceita o parâmetro
            response = self._post("/api/chat", payload)
        elapsed = time.perf_counter() - started
        data = self._check(response, model)
        return self._result(data, (data.get("message") or {}).get("content") or "", elapsed)

    # -- streaming e raciocínio ------------------------------------------------

    def _stream_once(self, payload: dict[str, Any], model: str, emit, think_cap: int | None,
                     content_cap: int | None) -> dict[str, Any]:
        """Uma requisição em streaming. Para de ler (e o Ollama cancela a geração)
        quando o raciocínio passa de think_cap pedaços ou a narração de content_cap.

        Devolve {thinking, content, final, stopped, refused_think, first, last}.
        """
        out: dict[str, Any] = {"thinking": "", "content": "", "final": {}, "stopped": None,
                               "refused_think": False, "first": None, "last": None, "chunks": 0}
        thinking_chunks = content_chunks = 0
        capped_extra = 0  # pedaços lidos e descartados depois do limite da narração
        try:
            with self._generation_stream("/api/chat", payload) as (response, entry):
                if response.status_code >= 400:
                    response.read()
                    if response.status_code == 400 and "think" in response.text.lower() and "think" in payload:
                        out["refused_think"] = True  # modelo sem raciocínio
                        return out
                    self._check(response, model)
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                    except ValueError as exc:
                        raise BackendError("O Ollama devolveu uma resposta que não é JSON.") from exc
                    if data.get("error"):
                        raise BackendError(f"Ollama: {data['error']}")
                    message = data.get("message") or {}
                    now = time.perf_counter()
                    if out["stopped"] == "length":
                        # Narração já no limite: só esperamos o pedaço final, que traz a
                        # contagem real do prompt (usada na calibração). Sem esperar muito.
                        if data.get("done"):
                            out["final"] = {k: v for k, v in data.items() if k != "done_reason"}
                            break
                        capped_extra += 1
                        if capped_extra > self.CAPPED_EXTRA_CHUNKS:
                            break
                        continue
                    if message.get("thinking"):
                        thinking_chunks += 1
                        out["thinking"] += message["thinking"]
                        emit("thinking", message["thinking"])
                    if message.get("content"):
                        content_chunks += 1
                        out["content"] += message["content"]
                        emit("content", message["content"])
                    if message.get("thinking") or message.get("content"):
                        out["first"] = out["first"] or now
                        out["last"] = now
                        out["chunks"] += 1
                    if data.get("done"):
                        out["final"] = data
                        break
                    if think_cap is not None and thinking_chunks > think_cap and not content_chunks:
                        out["stopped"] = "think_budget"
                        break
                    if content_cap is not None and content_chunks >= content_cap:
                        out["stopped"] = "length"
        except httpx.TimeoutException as exc:
            raise BackendTimeout(
                "O Ollama demorou demais para responder. O modelo pode estar carregando; tente de novo."
            ) from exc
        except httpx.TransportError as exc:
            raise self._unavailable() from exc
        if entry["aborted"]:
            raise StreamAborted("Geração interrompida.")
        return out

    def _stream_chat(self, system: str, messages: list[dict], model: str, settings: InferenceSettings,
                     seed: int, on_stream) -> GenerationResult:
        emit = on_stream or (lambda kind, text: None)
        payload = self.build_chat_payload(system, messages, model, settings, seed)
        payload["stream"] = True
        think = settings.think
        budget = max(1, settings.think_budget)
        if think:
            # O Ollama conta raciocínio e narração no mesmo num_predict.
            payload["think"] = True
            payload["options"]["num_predict"] = settings.num_predict + budget
        started = time.perf_counter()
        out = self._stream_once(payload, model, emit, budget if think else None,
                                settings.num_predict if think else None)
        reasoning = out["thinking"]
        note = None
        if out["refused_think"]:
            note = "este modelo não tem raciocínio (think); narrando direto" if think else ""
        elif think and out["stopped"] == "think_budget":
            note = f"o raciocínio passou de {budget} tokens; narrando sem raciocínio"
        elif think and not out["content"].strip():
            note = "o modelo só raciocinou e não narrou; narrando sem raciocínio"
        if note is not None:
            if note:
                emit("note", note)
                reasoning = f"{reasoning}\n\n[{note}]" if reasoning else f"[{note}]"
            if out["refused_think"]:
                payload.pop("think", None)  # o Ollama recusa o parâmetro para esse modelo
            else:
                payload["think"] = False
            payload["options"]["num_predict"] = settings.num_predict
            out = self._stream_once(payload, model, emit, None, None)
        final = out["final"]
        eval_ns = final.get("eval_duration")
        if not eval_ns and out["first"] and out["last"] and out["last"] > out["first"]:
            eval_ns = (out["last"] - out["first"]) * 1e9  # geração interrompida: estima pelo relógio
        return GenerationResult(
            text=out["content"],
            prompt_tokens=final.get("prompt_eval_count"),
            generated_tokens=final.get("eval_count") or out["chunks"] or None,
            duration_s=time.perf_counter() - started,
            eval_duration_s=eval_ns / 1e9 if eval_ns else None,
            done_reason=final.get("done_reason") or out["stopped"],
            reasoning=reasoning,
        )

    def list_models(self) -> list[str]:
        tags = self._client.get("/api/tags", timeout=5.0).json()
        return sorted(m.get("name", "") for m in tags.get("models", []))

    # -- chat simples (tradução) ---------------------------------------------

    def _loaded_context(self, model: str) -> int | None:
        """num_ctx com que o modelo já está carregado (None se não estiver)."""
        try:
            loaded = self._client.get("/api/ps", timeout=5.0).json().get("models", [])
        except (httpx.HTTPError, ValueError):
            return None
        for m in loaded:
            if _same_model(model, m.get("name", "")) or _same_model(model, m.get("model", "")):
                return m.get("context_length") or None
        return None

    def chat(self, system: str, user: str, model: str, temperature: float = 0.2, max_tokens: int = 2048) -> str:
        options: dict[str, Any] = {"temperature": temperature, "num_predict": max_tokens}
        # Traduzir com o mesmo modelo que narra: um num_ctx diferente faria o
        # Ollama recarregar o modelo (e perder o cache do prompt da história).
        loaded_ctx = self._loaded_context(model)
        if loaded_ctx:
            options["num_ctx"] = loaded_ctx
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": False,  # modelos de raciocínio (qwen3...) respondem direto
            "keep_alive": "30m",
            "options": options,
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

    def translate_prompt(self, prompt: str, model: str, max_tokens: int = 1024, on_stream=None,
                         cancelled=None) -> str:
        """Modelo de tradução (TranslateGemma...): uma única mensagem de usuário, sem
        system, com o prompt oficial já montado. Roda na CPU (num_gpu 0) para não
        tirar o narrador da GPU, com decodificação gulosa (temperature 0).

        on_stream(pedaço) recebe a tradução enquanto ela é escrita; cancelled()
        devolvendo True interrompe a leitura (e o Ollama cancela a geração).
        """
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
            "keep_alive": "30m",
            "options": {"temperature": 0, "num_predict": max_tokens, "num_ctx": 4096, "num_gpu": 0},
        }
        text, done_reason = "", None
        try:
            with self._client.stream("POST", "/api/chat", json=body, timeout=httpx.Timeout(30.0, read=600.0)) as response:
                if response.status_code == 404:
                    raise ModelNotFound(f"O modelo '{model}' não foi encontrado no Ollama. Baixe em Modelos.")
                if response.status_code >= 400:
                    response.read()
                    raise BackendError(f"O Ollama recusou a tradução ({response.status_code}): {response.text[:200]}")
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                    except ValueError as exc:
                        raise BackendError("O Ollama devolveu uma resposta que não é JSON.") from exc
                    if data.get("error"):
                        raise BackendError(f"Ollama: {data['error']}")
                    piece = (data.get("message") or {}).get("content") or ""
                    if piece:
                        text += piece
                        if on_stream is not None:
                            on_stream(piece)
                    if data.get("done"):
                        done_reason = data.get("done_reason")
                        break
                    if cancelled is not None and cancelled():
                        break
        except httpx.TimeoutException as exc:
            raise BackendTimeout("O Ollama demorou demais para traduzir.") from exc
        except httpx.TransportError as exc:
            raise self._unavailable() from exc
        if done_reason == "length":
            # uma tradução cortada não pode ser guardada como se estivesse pronta
            raise BackendError("A tradução foi cortada: o trecho não coube no limite do modelo.")
        return text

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
