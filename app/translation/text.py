"""Partes de texto comuns aos tradutores."""

from __future__ import annotations

import re

from ..output_processor import split_sentences
from ..text_utils import standardize_punctuation


class TranslationError(ValueError):
    """Tradução impossível agora (tradutor não baixado, modelo não escolhido...)."""


_END = re.compile(r"[.!?…][\"')\]]*$")


def ends_sentence(text: str) -> bool:
    return bool(_END.search(text.rstrip()))


def keep_fragment(source: str, translated: str) -> str:
    """Se a origem termina no meio de uma frase ("…e você nota"), tira o ponto
    final que o tradutor costuma inventar, para o modelo continuar a frase."""
    if source.strip() and not ends_sentence(source):
        return re.sub(r"[.!?…]+$", "", translated.rstrip())
    return translated


def split_for_translation(text: str) -> tuple[list[str], list[tuple[int, int]], list[str]]:
    """Quebra em frases preservando as linhas. Devolve (frases, faixas por linha, linhas)."""
    lines = text.split("\n")
    sentences: list[str] = []
    spans: list[tuple[int, int]] = []
    for line in lines:
        parts = [s for _, s in split_sentences(line)] if line.strip() else []
        spans.append((len(sentences), len(parts)))
        sentences.extend(parts)
    return sentences, spans, lines


def translate_preserving_layout(text: str, translate_sentences) -> str:
    """Traduz frase a frase (tradutor local) mantendo espaços iniciais, linhas e fragmentos."""
    if not text.strip():
        return text
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()):]
    body = text.strip()
    sentences, spans, lines = split_for_translation(body)
    translated = translate_sentences(sentences) if sentences else []
    out = [" ".join(translated[start:start + n]) if n else line for line, (start, n) in zip(lines, spans)]
    result = keep_fragment(body, standardize_punctuation("\n".join(out)))
    return lead + result + trail
