"""Monta o prompt dentro do orçamento de tokens.

Ordem: contexto permanente, memória, abertura (enquanto a regra permitir),
últimos N pares ação/resultado e a ação atual. Quando falta espaço, sai
primeiro a abertura e depois os pares mais antigos, sempre inteiros.
O contexto permanente e a ação atual nunca são cortados: se não couberem,
ContextTooLarge é levantado com uma mensagem para o jogador.

No modo chat a seleção (abertura e turnos) é a mesma; muda só o que é contado:
render(abertura_incluída, turnos) devolve o texto das mensagens (com a
instrução de sistema), e é ele que precisa caber no orçamento.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .action_formatter import Mode
from .config import ContextSettings
from .story import Turn
from .tokenizer import Tokenizer


class ContextTooLarge(Exception):
    def __init__(self, message: str, tokens: int, budget: int):
        super().__init__(message)
        self.user_message = message
        self.tokens = tokens
        self.budget = budget


@dataclass
class BuiltContext:
    prompt: str
    prompt_tokens: int
    budget: int
    included_turns: list[int] = field(default_factory=list)
    dropped_turns: list[dict] = field(default_factory=list)
    opening_included: bool = False
    opening_note: str | None = None
    warnings: list[str] = field(default_factory=list)
    tokenizer: str = ""
    tokenizer_exact: bool = True
    # O prompt em texto puro termina em quebra de linha? (decide o separador
    # inicial do resultado; no modo chat, prompt vira a versão legível das mensagens)
    after_newline: bool = True
    # Modo chat: instrução de sistema e mensagens enviadas ao backend.
    system: str | None = None
    messages: list[dict] | None = None


def join_prompt(header: str, body: str) -> str:
    body = body.lstrip("\n")
    prompt = f"{header}\n\n{body}" if header and body else header + body
    # prompt_replace do original: tira um espaço final, que atrapalha o BPE.
    if prompt.endswith(" "):
        prompt = prompt[:-1]
    return prompt


class ContextManager:
    def __init__(self, tokenizer: Tokenizer):
        self.tokenizer = tokenizer

    def build(
        self,
        *,
        context: str,
        memory: str,
        opening: str,
        turns: list[Turn],
        action: str,
        settings: ContextSettings,
        num_ctx: int,
        num_predict: int,
        render: Callable[[bool, list[int]], str] | None = None,
    ) -> BuiltContext:
        budget = min(settings.max_prompt_tokens, num_ctx - num_predict)
        if budget <= 0:
            raise ContextTooLarge(
                f"num_predict ({num_predict}) não cabe em num_ctx ({num_ctx}).", 0, budget
            )

        header = "\n\n".join(part.strip() for part in (context, memory) if part.strip())
        count = self.tokenizer.count

        base_tokens = count(render(False, []) if render else join_prompt(header, action))
        if base_tokens > budget:
            what = "A instrução (system), o contexto permanente" if render else "O contexto permanente"
            raise ContextTooLarge(
                f"{what}, a memória e a ação atual somam {base_tokens} tokens, "
                f"acima do limite de {budget}. Encurte algum deles.",
                base_tokens,
                budget,
            )

        # O turno de abertura (mode "start") pertence à abertura, como o
        # story_start do original, e sai do prompt junto com ela.
        opening_section = opening
        candidates = list(range(len(turns)))
        if turns and turns[0].mode == Mode.START.value:
            opening_section = opening + turns[0].result
            candidates = candidates[1:]

        if settings.memory_turns > 0:
            window = candidates[-settings.memory_turns :]
        else:
            window = []
        dropped = [
            {"index": i, "reason": f"fora da janela de {settings.memory_turns} turnos"}
            for i in candidates
            if i not in window
        ]

        opening_note = None
        include_opening = bool(opening_section.strip())
        if include_opening and 0 <= settings.keep_opening_turns <= len(candidates):
            include_opening = False
            opening_note = f"removida após {settings.keep_opening_turns} turnos (regra do original)"

        while True:
            body = (opening_section if include_opening else "") + "".join(
                turns[i].action_formatted + turns[i].result for i in window
            ) + action
            prompt = join_prompt(header, body)
            tokens = count(render(include_opening, list(window)) if render else prompt)
            if tokens <= budget:
                break
            if include_opening:
                include_opening = False
                opening_note = "removida: não coube no orçamento de tokens"
                continue
            dropped.append({"index": window.pop(0), "reason": "orçamento de tokens"})

        warnings = []
        if not self.tokenizer.exact:
            warnings.append(f"Contagem de tokens aproximada ({self.tokenizer.name}).")
        if candidates and candidates[-1] not in window:
            warnings.append("O turno mais recente não coube no contexto.")

        return BuiltContext(
            prompt=prompt,
            prompt_tokens=tokens,
            budget=budget,
            included_turns=list(window),
            dropped_turns=sorted(dropped, key=lambda d: d["index"]),
            opening_included=include_opening,
            opening_note=opening_note,
            warnings=warnings,
            tokenizer=self.tokenizer.name,
            tokenizer_exact=self.tokenizer.exact,
            after_newline=prompt.endswith("\n"),
        )
