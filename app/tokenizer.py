"""Contagem de tokens para o orçamento do prompt.

Para o GPT-2 o tiktoken com o encoding "gpt2" é o mesmo BPE do modelo, então
a contagem é exata. Para outros modelos (Qwen etc.) não há tokenizer local:
usa-se uma estimativa que conta tokens a mais, para o prompt nunca passar do
num_ctx (o Ollama cortaria o começo sem avisar). O painel de depuração mostra
a contagem real informada pelo backend, para comparar.
"""

from __future__ import annotations

import math
import os
from functools import lru_cache
from typing import Protocol

from .config import PROJECT_ROOT

# Guarda o arquivo do encoding dentro do projeto: o setup.bat baixa uma vez e
# depois tudo funciona sem internet.
os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(PROJECT_ROOT / ".cache" / "tiktoken"))

TOKENIZER_NAMES = ("gpt2", "approx")


class Tokenizer(Protocol):
    name: str
    exact: bool

    def count(self, text: str) -> int: ...


class TiktokenTokenizer:
    exact = True

    def __init__(self, encoding: str = "gpt2"):
        import tiktoken

        self.name = f"tiktoken:{encoding}"
        self._enc = tiktoken.get_encoding(encoding)

    def count(self, text: str) -> int:
        return len(self._enc.encode(text, disallowed_special=()))


class ApproximateTokenizer:
    """Estimativa por caracteres. 3 caracteres/token superestima texto em inglês
    (que costuma ficar perto de 4), o que deixa margem de segurança."""

    exact = False

    def __init__(self, chars_per_token: float = 3.0, calibrated: bool = False):
        self.chars_per_token = chars_per_token
        kind = "calibrado" if calibrated else "aproximado"
        self.name = f"{kind} ({chars_per_token:.3g} caracteres/token)"

    def count(self, text: str) -> int:
        return math.ceil(len(text) / self.chars_per_token)


# Calibração da estimativa: a contagem real vem do backend (prompt_eval_count no
# Ollama). Guardamos medida × CALIBRATION_SAFETY, para a estimativa continuar
# contando a mais; descer é imediato (texto que rende menos caracteres por token,
# como português) e subir é gradual.
CALIBRATION_SAFETY = 0.92
CALIBRATION_MIN_TOKENS = 100
CALIBRATION_RANGE = (2.0, 5.0)


def calibrate_chars_per_token(current: float, prompt_chars: int, real_tokens: int | None) -> float:
    """Novo valor de chars_per_token depois de uma geração (current 0 = sem calibração)."""
    if not real_tokens or real_tokens < CALIBRATION_MIN_TOKENS or prompt_chars <= 0:
        return current
    low, high = CALIBRATION_RANGE
    safe = min(high, max(low, prompt_chars / real_tokens * CALIBRATION_SAFETY))
    if current <= 0 or safe < current:
        return round(safe, 3)
    return round(current + 0.3 * (safe - current), 3)


def tokenizer_from_settings(name: str, chars_per_token: float = 0.0) -> Tokenizer:
    """Tokenizer de uma aventura: a estimativa usa a calibração, se houver."""
    if name == "approx" and chars_per_token > 0:
        return ApproximateTokenizer(chars_per_token, calibrated=True)
    return get_tokenizer(name)


@lru_cache(maxsize=None)
def get_tokenizer(name: str = "gpt2") -> Tokenizer:
    if name == "approx":
        return ApproximateTokenizer()
    try:
        return TiktokenTokenizer(name)
    except Exception:  # sem pacote ou sem o arquivo do encoding em cache
        return ApproximateTokenizer()
