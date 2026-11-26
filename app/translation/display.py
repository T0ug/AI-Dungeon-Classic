"""O que aparece na tela quando a tradução está ligada.

A história é agrupada em blocos iguais aos parágrafos da interface: a abertura
com a continuação gerada, cada ação "> …", cada resultado com as continuações
seguintes. Cada bloco é traduzido inteiro (uma continuação que começa no meio
de uma frase não sai traduzida solta) e a tradução fica guardada na aventura
(story.translations), indexada pelo texto em inglês.
"""

from __future__ import annotations

import hashlib

from ..story import Story


def key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]


def units(story: Story) -> list[dict]:
    result: list[dict] = []
    current: dict | None = None

    def close() -> None:
        nonlocal current
        if current and current["en"].strip():
            result.append(current)
        current = None

    if story.opening:
        current = {"kind": "narr", "turn_ids": ["opening"], "en": story.opening}
    for turn in story.turns:
        if turn.mode in ("do", "say"):
            close()
            result.append({"kind": "act", "turn_ids": [turn.id], "en": turn.action_formatted.strip()})
            current = {"kind": "narr", "turn_ids": [turn.id], "en": turn.result.lstrip()}
        elif turn.mode == "story":
            close()
            current = {"kind": "narr", "turn_ids": [turn.id], "en": turn.action_formatted.lstrip("\n") + turn.result}
        else:  # start e continue seguem no mesmo parágrafo
            if current is None:
                current = {"kind": "narr", "turn_ids": [], "en": ""}
            current["turn_ids"].append(turn.id)
            current["en"] += turn.result
    close()
    return result


def build_display(story: Story) -> list[dict]:
    """Blocos com a tradução guardada (pt fica None enquanto não houver)."""
    return [{**u, "pt": story.translations.get(key(u["en"]))} for u in units(story)]


def _translate_unit(unit: dict, translate) -> str:
    text = unit["en"]
    if unit["kind"] == "act" and text.startswith(">"):
        return "> " + translate(text[1:].strip()).strip()
    return translate(text).strip()


def fill_translations(story: Story, translate) -> int:
    """Traduz os blocos que faltam e descarta traduções que não aparecem mais.

    translate(texto_em_inglês) -> português. Devolve quantos blocos traduziu.
    """
    current = units(story)
    wanted = {key(u["en"]) for u in current}
    done = 0
    for unit in current:
        k = key(unit["en"])
        if k not in story.translations:
            story.translations[k] = _translate_unit(unit, translate)
            done += 1
    for k in list(story.translations):
        if k not in wanted:
            del story.translations[k]
    return done
