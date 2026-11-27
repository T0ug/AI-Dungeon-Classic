"""Monta o prompt dentro do orçamento de tokens.

Ordem: contexto permanente, memória, abertura (enquanto a regra permitir),
últimos N pares ação/resultado e a ação atual. Quando falta espaço, sai
primeiro a abertura e depois os pares mais antigos, sempre inteiros. Com
trim_turns > 1 os pares antigos saem em blocos, para o começo do prompt
se repetir de um turno para o outro e o backend reaproveitar o cache.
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

        # Corte em blocos: o começo da janela só anda em múltiplos de `step`
        # (posições contadas desde o primeiro turno), então ele fica parado por
        # vários turnos seguidos e o prefixo do prompt se repete.
        step = max(1, settings.trim_turns)
        if settings.memory_turns > 0:
            step = min(step, settings.memory_turns)  # a janela nunca fica vazia por causa do bloco
        block = f" (corte em blocos de {step} turnos)" if step > 1 else ""

        def aligned(start: int) -> int:
            return -(-start // step) * step

        total = len(candidates)
        if settings.memory_turns > 0:
            first = aligned(max(0, total - settings.memory_turns))
            window = candidates[first:]
        else:
            window = []
        dropped = [
            {"index": i, "reason": f"fora da janela de {settings.memory_turns} turnos{block}"}
            for i in candidates
            if i not in window
        ]

        opening_note = None
        include_opening = bool(opening_section.strip())
        if include_opening and 0 <= settings.keep_opening_turns <= len(candidates):
            include_opening = False
            opening_note = f"removida após {settings.keep_opening_turns} turnos (regra do original)"

        def measure(with_opening: bool, chosen: list[int]) -> tuple[str, int]:
            body = (opening_section if with_opening else "") + "".join(
                turns[i].action_formatted + turns[i].result for i in chosen
            ) + action
            text = join_prompt(header, body)
            return text, count(render(with_opening, list(chosen)) if render else text)

        prompt, tokens = measure(include_opening, window)
        if tokens > budget and include_opening:
            include_opening = False
            opening_note = "removida: não coube no orçamento de tokens"
            prompt, tokens = measure(False, window)
        if tokens > budget:
            # Menor corte que cabe (um turno por vez, como antes)...
            offset = total - len(window)
            cut = 0
            while tokens > budget:
                cut += 1
                prompt, tokens = measure(False, window[cut:])
            # ...arredondado para a fronteira de bloco seguinte, desde que isso
            # não tire o turno mais recente que cabia.
            target = aligned(offset + cut) - offset
            if target > cut and target < len(window):
                cut = target
                prompt, tokens = measure(False, window[cut:])
            dropped += [{"index": i, "reason": f"orçamento de tokens{block}"} for i in window[:cut]]
            window = window[cut:]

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
