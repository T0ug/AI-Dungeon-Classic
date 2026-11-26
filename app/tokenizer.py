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

    def __init__(self, chars_per_token: float = 3.0):
        self.chars_per_token = chars_per_token
        self.name = f"aproximado ({chars_per_token:g} caracteres/token)"

    def count(self, text: str) -> int:
        return math.ceil(len(text) / self.chars_per_token)


@lru_cache(maxsize=None)
def get_tokenizer(name: str = "gpt2") -> Tokenizer:
    if name == "approx":
        return ApproximateTokenizer()
    try:
        return TiktokenTokenizer(name)
    except Exception:  # sem pacote ou sem o arquivo do encoding em cache
        return ApproximateTokenizer()
