"""Converte a entrada do jogador no texto que entra no prompt.

Formato igual ao play.py original: uma ação vira "\\n> You open the door.\\n".
O modelo foi ajustado com esse marcador, então ele não é enfeite.
"""

from __future__ import annotations

import re
from enum import Enum

from .text_utils import first_to_second_person, standardize_punctuation


class Mode(str, Enum):
    DO = "do"
    SAY = "say"
    STORY = "story"
    CONTINUE = "continue"
    START = "start"  # geração da abertura; não é digitada pelo jogador


PLAYER_MODES = {Mode.DO, Mode.SAY, Mode.STORY, Mode.CONTINUE}

# Palavras que já indicam o sujeito; nesses casos não se acrescenta "You".
# Diferença: o original testava se "I" aparecia nos 6 primeiros caracteres,
# então "Inspect it" virava "Inspect it." em vez de "You inspect it.".
_SUBJECT_WORDS = {
    "you", "you're", "youre", "you've", "you'd", "you'll", "your", "yours", "yourself",
    "i", "i'm", "im", "i've", "ive", "i'd", "i'll", "my", "mine", "myself",
    "we", "we're", "our", "us",
}

_ENDS_SENTENCE_RE = re.compile(r"[.!?][\"')\]]*$")


class EmptyActionError(ValueError):
    """A ação está vazia num modo que exige texto."""


def _first_word(text: str) -> str:
    match = re.match(r"[A-Za-z']+", text)
    return match.group(0).lower() if match else ""


def format_do(text: str, language: str = "en") -> str:
    text = standardize_punctuation(text).strip()
    if not text:
        raise EmptyActionError("Digite uma ação.")
    if text.startswith('"'):
        # Como no original: começar com aspas é uma fala.
        return format_say(text, language=language)
    if language != "pt" and _first_word(text) not in _SUBJECT_WORDS:
        text = "You " + text[0].lower() + text[1:]
    if not _ENDS_SENTENCE_RE.search(text):
        text += "."
    if language != "pt":
        text = first_to_second_person(text)
    return f"\n> {text}\n"


def format_say(text: str, language: str = "en") -> str:
    """Diferença: o original não punha a fala atrás do marcador ">" (bug em
    play.py: 'You say' era concatenado sem "\\n> "). Aqui a fala usa o mesmo
    marcador das ações e ganha ponto final se não tiver pontuação."""
    text = standardize_punctuation(text).strip()
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        text = text[1:-1].strip()
    text = text.strip('"').strip()
    if not text:
        raise EmptyActionError("Digite o que seu personagem diz.")
    if text[-1] not in ".!?,;:-":
        text += "."
    speaker = "Você diz" if language == "pt" else "You say"
    return f'\n> {speaker} "{text}"\n'


def format_story(text: str) -> str:
    """Trecho narrativo escrito pelo jogador, sem marcador de ação."""
    text = standardize_punctuation(text).strip()
    if not text:
        raise EmptyActionError("Escreva o trecho da história.")
    return "\n" + text


def format_action(mode: Mode | str, text: str = "", language: str = "en") -> str:
    mode = Mode(mode)
    if mode is Mode.DO:
        return format_do(text, language=language)
    if mode is Mode.SAY:
        return format_say(text, language=language)
    if mode is Mode.STORY:
        return format_story(text)
    if mode is Mode.CONTINUE:
        return ""  # nenhum marcador vazio
    raise ValueError(f"Modo não aceito como ação: {mode.value}")
