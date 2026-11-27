"""Escolhe o tradutor de cada aventura: o local (Argos) ou um modelo de IA."""

from __future__ import annotations

from ..config import TranslationSettings
from ..text_utils import standardize_punctuation
from .argos import ArgosLibrary, ArgosTranslator
from ..output_processor import split_sentences
from .text import TranslationError, keep_fragment

LANG_NAMES = {"en": "English", "pt": "Brazilian Portuguese"}

LLM_SYSTEM = (
    "You are a literary translator for a text adventure game. Translate the user's text from "
    "{src} to {tgt}. Keep the meaning, the tone, the second person, names, line breaks, quotation "
    "marks and any leading '>' markers. If the text ends in the middle of a sentence, leave it "
    "unfinished. Output only the translation, with no notes or explanations."
)

# TranslateGemma (Google): formato oficial da página do modelo no Ollama. Uma única
# mensagem de usuário, sem system, com nome e código de cada idioma e DUAS linhas
# em branco antes do texto. O modelo só traduz: neste jogo ele cuida da narração.
TRANSLATEGEMMA_LANGS = {"en": ("English", "en"), "pt": ("Portuguese", "pt-BR")}
TRANSLATEGEMMA_PROMPT = (
    "You are a professional {src} ({src_code}) to {tgt} ({tgt_code}) translator. Your goal is to accurately "
    "convey the meaning and nuances of the original {src} text while adhering to {tgt} grammar, vocabulary, "
    "and cultural sensitivities.\n"
    "Produce only the {tgt} translation, without any additional explanations or commentary. "
    "Please translate the following {src} text into {tgt}:\n\n\n{text}"
)


def is_translation_model(model: str) -> bool:
    """Modelo feito só para traduzir (formato próprio, sem instrução de sistema)."""
    return "translategemma" in (model or "").lower()


def narration_only(settings: TranslationSettings) -> bool:
    """O tradutor de IA desta aventura cuida só da narração (inglês → português)?

    Com o TranslateGemma, o que o jogador escreve em português vai para o inglês
    pelo Argos: o modelo de IA traduz só as respostas do narrador.
    """
    return settings.engine == "llm" and is_translation_model(settings.model)


# O TranslateGemma foi treinado com entradas de ~2K tokens: um parágrafo longo
# (abertura + vários Continuar) vai em pedaços, quebrados em linhas e frases.
CHUNK_CHARS = 1500


def chunk_for_translation(body: str, limit: int = CHUNK_CHARS) -> list[tuple[str, str]]:
    """Pedaços de até ~limit caracteres, cada um com o separador que vinha depois
    dele ("\n", " " ou ""), para remontar o texto com o mesmo desenho."""
    pieces: list[list[str]] = []
    lines = body.split("\n")
    for index, line in enumerate(lines):
        sep = "\n" if index < len(lines) - 1 else ""
        if len(line) <= limit:
            pieces.append([line, sep])
            continue
        current = ""
        for _, sentence in split_sentences(line):
            if current and len(current) + 1 + len(sentence) > limit:
                pieces.append([current, " "])
                current = sentence
            else:
                current = f"{current} {sentence}" if current else sentence
        pieces.append([current, sep])
    merged: list[list[str]] = []
    for text, sep in pieces:  # junta pedaços pequenos vizinhos (menos chamadas)
        if merged and len(merged[-1][0]) + len(merged[-1][1]) + len(text) <= limit:
            merged[-1][0] += merged[-1][1] + text
            merged[-1][1] = sep
        else:
            merged.append([text, sep])
    return [(text, sep) for text, sep in merged]


def translategemma_prompt(text: str, src: str, tgt: str) -> str:
    src_name, src_code = TRANSLATEGEMMA_LANGS[src]
    tgt_name, tgt_code = TRANSLATEGEMMA_LANGS[tgt]
    return TRANSLATEGEMMA_PROMPT.format(src=src_name, src_code=src_code, tgt=tgt_name, tgt_code=tgt_code, text=text)


class LLMTranslator:
    """Tradução por um modelo de chat: Ollama (/api/chat), OpenAI, Claude ou 9router."""

    def __init__(self, backends: dict):
        self.backends = backends

    def translate(self, text: str, src: str, tgt: str, backend: str, model: str, on_stream=None) -> str:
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
        if is_translation_model(model):
            if not hasattr(client, "translate_prompt"):
                raise TranslationError(f"O {model} roda pelo Ollama. Escolha o backend Ollama para ele.")
            parts = chunk_for_translation(body)
            translated = []
            for index, (chunk, sep) in enumerate(parts):
                if chunk.strip():
                    done = client.translate_prompt(translategemma_prompt(chunk, src, tgt), model,
                                                   max_tokens=max(256, len(chunk)), on_stream=on_stream).strip()
                else:
                    done = chunk
                translated.append(done + sep)
                if on_stream is not None and sep and index < len(parts) - 1:
                    on_stream(sep)
            out = "".join(translated)
        else:
            system = LLM_SYSTEM.format(src=LANG_NAMES.get(src, src), tgt=LANG_NAMES.get(tgt, tgt))
            out = client.chat(system, body, model, temperature=0.2, max_tokens=max(512, len(body)))
            if on_stream is not None:
                on_stream(out)
        out = standardize_punctuation(out.strip())
        # alguns modelos embrulham a resposta em aspas
        if len(out) > 1 and out[0] == out[-1] == '"' and not body.startswith('"'):
            out = out[1:-1].strip()
        return lead + keep_fragment(body, out) + trail


class TranslationService:
    def __init__(self, library: ArgosLibrary, backends: dict):
        self.library = library
        self.argos = ArgosTranslator(library)
        self.llm = LLMTranslator(backends)

    def translate(self, text: str, src: str, tgt: str, settings: TranslationSettings, on_stream=None) -> str:
        if not text or not text.strip() or src == tgt:
            return text
        if settings.engine == "llm":
            if narration_only(settings) and tgt != "pt":
                # O que o jogador escreve (português → inglês) fica com o Argos.
                if not self.library.status()["installed"]:
                    raise TranslationError(
                        "O TranslateGemma traduz só a narração. Para o que você escreve em português ir para o "
                        "inglês, baixe o Argos em Modelos → Tradutores.")
                return self.argos.translate(text, src, tgt)
            return self.llm.translate(text, src, tgt, settings.backend, settings.model, on_stream=on_stream)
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
