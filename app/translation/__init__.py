"""Tradução PT↔EN: o jogador escreve e lê em português, o modelo só vê inglês."""

from .argos import CREDIT, PACKAGES, ArgosLibrary, ArgosTranslator
from .display import build_display, fill_translations, passage_key, units
from .service import TranslationService
from .text import TranslationError

__all__ = [
    "CREDIT",
    "PACKAGES",
    "ArgosLibrary",
    "ArgosTranslator",
    "TranslationError",
    "TranslationService",
    "build_display",
    "fill_translations",
    "passage_key",
    "units",
]
