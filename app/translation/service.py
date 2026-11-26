"""Escolhe o tradutor de cada aventura: o local (Argos) ou um modelo de IA."""

from __future__ import annotations

from ..config import TranslationSettings
from ..text_utils import standardize_punctuation
from .argos import ArgosLibrary, ArgosTranslator
from .text import TranslationError, keep_fragment

LANG_NAMES = {"en": "English", "pt": "Brazilian Portuguese"}

LLM_SYSTEM = (
    "You are a literary translator for a text adventure game. Translate the user's text from "
    "{src} to {tgt}. Keep the meaning, the tone, the second person, names, line breaks, quotation "
    "marks and any leading '>' markers. If the text ends in the middle of a sentence, leave it "
    "unfinished. Output only the translation, with no notes or explanations."
)


class LLMTranslator:
    """Tradução por um modelo de chat: Ollama (/api/chat), OpenAI, Claude ou 9router."""

    def __init__(self, backends: dict):
        self.backends = backends

    def translate(self, text: str, src: str, tgt: str, backend: str, model: str) -> str:
        if not text.strip():
            return text
        client = self.backends.get(backend)
        if client is None or not hasattr(client, "chat"):
            raise TranslationError(f"O backend '{backend}' não serve para traduzir. Escolha Ollama, OpenAI, Claude ou 9router.")
        if not model:
            raise TranslationError("Escolha o modelo do tradutor em Configurações → Tradução.")
        lead = text[: len(text) - len(text.lstrip())]
        trail = text[len(text.rstrip()):]
        body = text.strip()
        system = LLM_SYSTEM.format(src=LANG_NAMES.get(src, src), tgt=LANG_NAMES.get(tgt, tgt))
        out = standardize_punctuation(client.chat(system, body, model, temperature=0.2,
                                                  max_tokens=max(512, len(body))).strip())
        # alguns modelos embrulham a resposta em aspas
        if len(out) > 1 and out[0] == out[-1] == '"' and not body.startswith('"'):
            out = out[1:-1].strip()
        return lead + keep_fragment(body, out) + trail


class TranslationService:
    def __init__(self, library: ArgosLibrary, backends: dict):
        self.library = library
        self.argos = ArgosTranslator(library)
        self.llm = LLMTranslator(backends)

    def translate(self, text: str, src: str, tgt: str, settings: TranslationSettings) -> str:
        if not text or not text.strip() or src == tgt:
            return text
        if settings.engine == "llm":
            return self.llm.translate(text, src, tgt, settings.backend, settings.model)
        return self.argos.translate(text, src, tgt)

    def problem(self, settings: TranslationSettings) -> str | None:
        """Mensagem se a tradução não pode rodar agora; None se está tudo pronto."""
        if settings.engine == "llm":
            if not settings.model:
                return "Escolha o modelo do tradutor em Configurações → Tradução."
            return None
        if not self.library.status()["installed"]:
            return "O tradutor local ainda não foi baixado. Abra Modelos → Tradutores e clique em Baixar."
        return None
