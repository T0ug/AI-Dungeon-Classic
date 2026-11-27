"""Peças de teste: backend com respostas roteirizadas e tokenizer previsível."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.backends.base import BackendStatus, GenerationResult  # noqa: E402
from app.engine import StoryEngine, create_story  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path_factory, monkeypatch):
    """Chaves, tradutores e logs dos testes nunca vão para o %APPDATA% real."""
    monkeypatch.setenv("AIDC_DATA_DIR", str(tmp_path_factory.mktemp("data")))
    for var in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "NINEROUTER_API_KEY"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def never_listen_on_the_network(monkeypatch):
    """Nenhum teste abre porta para a rede: o Firewall do Windows perguntaria ao
    usuário. O modo remoto de verdade só é testado em 127.0.0.1."""
    from app import remote

    real_bind = remote.bind_listener

    def loopback_only(host, ports):
        assert host == "127.0.0.1", f"teste tentou abrir porta em {host!r}; use 127.0.0.1 ou o NullListener"
        return real_bind(host, ports)

    monkeypatch.setattr(remote, "bind_listener", loopback_only)
    for var in ("AIDC_REMOTE_HOST", "AIDC_REMOTE_PORT"):
        monkeypatch.delenv(var, raising=False)


class FakeBackend:
    """Devolve as respostas na ordem dada e guarda as chamadas recebidas."""

    name = "fake"
    label = "Backend de teste"
    base_url = "http://fake"

    def __init__(self, responses=None, error: Exception | None = None, models=None):
        self.responses = list(responses or [])
        self.error = error
        self.calls: list[dict] = []
        self.models = models if models is not None else ["aidungeon:latest"]

    def list_models(self):
        if self.error:
            raise self.error
        return list(self.models)

    def complete(self, prompt, model, settings, seed):
        self.calls.append({"prompt": prompt, "model": model, "settings": settings, "seed": seed})
        if self.error:
            raise self.error
        if not self.responses:
            raise AssertionError("FakeBackend sem respostas roteirizadas")
        text = self.responses.pop(0)
        return GenerationResult(
            text=text, prompt_tokens=10, generated_tokens=5, duration_s=0.1, eval_duration_s=0.05,
            done_reason="stop",
        )

    def status(self, model):
        return BackendStatus(reachable=True, model_available=True, backend="fake", model=model)


class FakeChatBackend(FakeBackend):
    """Como o FakeBackend, mas também aceita o modo chat (complete_chat)."""

    name = "fakechat"

    def complete_chat(self, system, messages, model, settings, seed):
        self.calls.append({"system": system, "messages": [dict(m) for m in messages], "model": model,
                           "settings": settings, "seed": seed, "chat": True})
        if self.error:
            raise self.error
        if not self.responses:
            raise AssertionError("FakeChatBackend sem respostas roteirizadas")
        return GenerationResult(text=self.responses.pop(0), prompt_tokens=20, generated_tokens=7,
                                duration_s=0.1, eval_duration_s=0.05, done_reason="stop")


class FakeTranslator:
    """Tradução previsível: marca o texto com o idioma de destino."""

    class _Library:
        def status(self):
            return {"installed": True, "packages": [], "job": None, "credit": ""}

    def __init__(self):
        self.calls = []
        self.library = self._Library()

    def translate(self, text, src, tgt, settings, on_stream=None):
        self.calls.append((text, src, tgt, settings.engine))
        if not text.strip():
            return text
        lead = text[: len(text) - len(text.lstrip())]
        return f"{lead}[{tgt}]{text.strip()}"


class WordTokenizer:
    """1 token por palavra: deixa os testes de orçamento fáceis de calcular."""

    name = "palavras"
    exact = True

    def count(self, text: str) -> int:
        return len(text.split())


@pytest.fixture
def tokenizer():
    return WordTokenizer()


@pytest.fixture
def make_engine(tokenizer):
    def _make(responses=None, error=None):
        backend = FakeBackend(responses, error)
        return StoryEngine(backend, tokenizer, rng=random.Random(1234)), backend

    return _make


@pytest.fixture
def story():
    return create_story(
        title="Teste",
        context="You are Arthur, a wizard living in the kingdom of Eldoria. You have a staff and a spellbook.",
        opening="You arrive at an abandoned tower deep inside a mysterious forest. As you approach the entrance, you notice",
    )
