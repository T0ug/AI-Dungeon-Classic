"""Funções de texto portadas do AI Dungeon 2 original (story/utils.py).

Referência: latitudegames/AIDungeon, branch develop (arquivado em 2020).
A intenção de cada função é a mesma do original. Onde o original tinha um bug
evidente, a correção está marcada com um comentário "Diferença:".
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

# ---------------------------------------------------------------------------
# Pontuação


def standardize_punctuation(text: str) -> str:
    """Troca aspas tipográficas e crases por aspas retas (igual ao original)."""
    return (
        text.replace("’", "'")
        .replace("‘", "'")
        .replace("`", "'")
        .replace("“", '"')
        .replace("”", '"')
    )


def get_similarity(a: str, b: str) -> float:
    """Similaridade entre dois textos (0..1), como em story/utils.py."""
    return SequenceMatcher(None, a, b).ratio()


# ---------------------------------------------------------------------------
# Primeira pessoa -> segunda pessoa

# Mesma tabela do original (first_to_second_mappings), sem duplicatas e com as
# expressões de várias palavras antes das palavras isoladas.
_FIRST_TO_SECOND: list[tuple[str, str]] = [
    ("wasn't I", "weren't you"),
    ("was I", "were you"),
    ("am I", "are you"),
    ("I am", "you are"),
    ("I was", "you were"),
    ("I'm", "you're"),
    ("Im", "you're"),
    ("I've", "you've"),
    ("Ive", "you've"),
    ("I'd", "you'd"),
    ("I'll", "you'll"),
    ("we're", "you're"),
    ("myself", "yourself"),
    ("mine", "yours"),
    ("my", "your"),
    ("our", "your"),
    ("me", "you"),
    ("us", "you"),
    ("we", "you"),
    ("I", "you"),
]

_PRONOUN_LOOKUP = {src.lower(): dst for src, dst in _FIRST_TO_SECOND}
# As formas com o pronome "I" viram minúsculas ("I am" -> "you are"); o início
# de frase é corrigido depois por capitalize_first_letters, como no original.
_I_FORMS = {src.lower() for src, _ in _FIRST_TO_SECOND if src.lower().split()[0] in {"i", "i'm", "im", "i've", "ive", "i'd", "i'll"}}

_PRONOUN_RE = re.compile(
    r"(?<![\w'])(?:"
    + "|".join(re.escape(src).replace(r"\ ", r"\s+") for src, _ in _FIRST_TO_SECOND)
    + r")(?![\w'])",
    re.IGNORECASE,
)


def _replace_pronoun(match: re.Match[str]) -> str:
    found = match.group(0)
    key = re.sub(r"\s+", " ", found).lower()
    repl = _PRONOUN_LOOKUP[key]
    if key not in _I_FORMS and found[0].isupper():
        repl = repl[0].upper() + repl[1:]
    return repl


def replace_outside_quotes(text: str, fn) -> str:
    """Aplica fn apenas fora das aspas duplas, preservando as falas.

    Um trecho depois de uma aspa que nunca fecha conta como fala.
    """
    parts = text.split('"')
    for i in range(0, len(parts), 2):
        parts[i] = fn(parts[i])
    return '"'.join(parts)


def capitalize_first_letters(text: str) -> str:
    """Maiúscula no começo do texto e depois de . ? ! (regex do original)."""

    def cap(match: re.Match[str]) -> str:
        word = match.group(0)
        return word[0].upper() + word[1:]

    return re.sub(r"((?<=[.?!]\s)(\w+)|(^\w+))", cap, text)


def first_to_second_person(text: str) -> str:
    """Converte "I search my bag" em "You search your bag" fora das aspas.

    Diferença: o original usava regex sem escape na substituição e podia
    inserir barras invertidas ("you\\?"); aqui a troca é feita por palavra.
    """
    text = standardize_punctuation(text)
    text = replace_outside_quotes(text, lambda part: _PRONOUN_RE.sub(_replace_pronoun, part))
    return capitalize_first_letters(text)


# ---------------------------------------------------------------------------
# Corte do final da geração

# Fim de frase: . ! ? seguidos, opcionalmente, de uma aspa ou parêntese.
_SENTENCE_END_RE = re.compile(r"[.!?]+[\"')\]]*")


def cut_trailing_sentence(text: str) -> str:
    """Remove a frase incompleta do final.

    Corta depois do último sinal de fim de frase. Se não houver nenhum, o texto
    fica como está (mesmo comportamento do original).
    Diferença: o original cortava antes da aspa de fechamento em 'says "Hi."',
    o que depois fazia cut_trailing_quotes apagar a fala inteira.
    """
    last_end = None
    for match in _SENTENCE_END_RE.finditer(text):
        last_end = match.end()
    if last_end is None or last_end <= 0:
        return text
    return text[:last_end]


def fix_unclosed_quotes(text: str) -> str:
    """Trata aspas ímpares.

    Se a última fala aberta termina em pontuação de fim de frase, fecha a aspa.
    Caso contrário, corta a partir da última aspa (comportamento do original).
    Diferença: o original sempre cortava a partir da última aspa.
    """
    if text.count('"') % 2 == 0:
        return text
    last_quote = text.rfind('"')
    spoken = text[last_quote + 1 :].rstrip()
    if spoken and spoken[-1] in ".!?":
        return text.rstrip() + '"'
    return text[:last_quote].rstrip()


def cut_trailing_action(text: str) -> str:
    """Remove a última linha se ela parece uma ação do jogador.

    Como o original: só age quando há mais de uma linha e a última contém
    "you ask" ou "you say". Diferença: o texto entre aspas (fala de outro
    personagem, como "Why do you ask?") não conta.
    """
    lines = text.split("\n")
    last_line = re.sub(r'"[^"]*"?', '""', lines[-1])
    if len(lines) > 1 and re.search(r"\b[Yy]ou (ask|say)\b", last_line):
        return "\n".join(lines[:-1])
    return text


# ---------------------------------------------------------------------------
# Repetição

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def repeated_sentence(text: str, min_words: int = 4) -> str | None:
    """Devolve a primeira frase (com min_words ou mais) que aparece duas vezes."""
    seen: set[str] = set()
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        norm = re.sub(r"\W+", " ", sentence.lower()).strip()
        if len(norm.split()) < min_words:
            continue
        if norm in seen:
            return sentence.strip()
        seen.add(norm)
    return None
