"""O que aparece na tela quando a tradução está ligada.

A história é agrupada em blocos iguais aos parágrafos da interface: a abertura
com a continuação gerada, cada ação "> …", cada resultado com as continuações
seguintes, separando blocos quando o idioma muda. Cada bloco inglês é traduzido
inteiro (uma continuação que começa no meio de uma frase não sai traduzida solta)
e a tradução fica guardada na aventura
(story.translations), indexada pelo texto em inglês.
"""

from __future__ import annotations

import hashlib

from ..story import Story


def key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]


# Os espaços que String.prototype.trim() do JavaScript tira. O str.strip() do
# Python tira outros (\x1c-\x1f, \x85) e não tira ﻿: a chave precisa ser igual
# à de web/app.js (passageKey), então os dois lados cortam o mesmo conjunto.
JS_WHITESPACE = (
    "\t\n\v\f\r              "
    "    　﻿"
)


def js_trim(text: str) -> str:
    return text.strip(JS_WHITESPACE)


def passage_key(text: str) -> str:
    """Chave da tradução sob demanda de um trecho da tela.

    FNV-1a de 32 bits sobre os bytes UTF-8 + o tamanho em bytes: web/app.js
    (passageKey) calcula a mesma chave para achar a tradução ao redesenhar.
    """
    data = js_trim(text).encode("utf-8")
    h = 0x811C9DC5
    for byte in data:
        h = ((h ^ byte) * 0x01000193) & 0xFFFFFFFF
    return f"{len(data)}-{h:08x}"


def units(story: Story) -> list[dict]:
    result: list[dict] = []
    current: dict | None = None

    def close() -> None:
        nonlocal current
        if current and current["en"].strip():
            result.append(current)
        current = None

    def append(text: str, turn_id: str, language: str) -> None:
        nonlocal current
        if current is not None and current["language"] != language:
            close()
        if current is None:
            current = {"kind": "narr", "turn_ids": [], "en": "", "language": language}
        if turn_id not in current["turn_ids"]:
            current["turn_ids"].append(turn_id)
        current["en"] += text

    if story.opening:
        append(story.opening, "opening", story.field_languages.get("opening", "en"))
    for turn in story.turns:
        if turn.mode in ("do", "say"):
            close()
            result.append({"kind": "act", "turn_ids": [turn.id], "en": turn.action_formatted.strip(),
                           "language": turn.action_language})
            append(turn.result.lstrip(), turn.id, turn.result_language)
        elif turn.mode == "story":
            close()
            append(turn.action_formatted.lstrip("\n"), turn.id, turn.action_language)
            append(turn.result, turn.id, turn.result_language)
        else:  # start e continue seguem no mesmo parágrafo
            append(turn.result, turn.id, turn.result_language)
    close()
    return result


def build_display(story: Story) -> list[dict]:
    """Blocos com a tradução guardada (pt fica None enquanto não houver)."""
    # A chave "en" permanece por compatibilidade da interface; language indica a origem real.
    return [{**u, "key": key(u["en"]), "pt": u["en"] if u["language"] == "pt" else story.translations.get(key(u["en"]))}
            for u in units(story)]


def translate_unit(unit: dict, translate) -> str:
    text = unit["en"]
    if unit["kind"] == "act" and text.startswith(">"):
        return "> " + translate(text[1:].strip()).strip()
    return translate(text).strip()


def _inactive_version_keys(story: Story) -> set[str]:
    """Chaves dos blocos que as versões guardadas (Tentar de novo) formariam.

    A tradução de uma versão que saiu de cena continua guardada: voltar a ela
    com ‹ › não traduz de novo. Só mantém o que já existe; não traduz versões
    inativas. Cada versão é aplicada por um instante e o turno sempre volta à ativa.
    """
    keys: set[str] = set()
    for turn in story.turns:
        if len(turn.versions) < 2:
            continue
        active = turn.version_snapshot()
        try:
            for index, version in enumerate(turn.all_versions()):
                if index == turn.active_version:
                    continue
                turn.apply_version(version)
                keys |= {key(u["en"]) for u in units(story) if u["language"] == "en" and turn.id in u["turn_ids"]}
        finally:
            turn.apply_version(active)
    return keys


def wanted_keys(story: Story) -> set[str]:
    """Blocos em inglês que a tela mostra agora (e os das versões guardadas)."""
    return {key(u["en"]) for u in units(story) if u["language"] == "en"} | _inactive_version_keys(story)


def pending_units(story: Story, narration: bool = True, acts: bool = True) -> list[dict]:
    """Blocos em inglês ainda sem tradução (sem a narração ou sem as ações, se pedido)."""
    return [u for u in units(story) if u["language"] == "en" and key(u["en"]) not in story.translations
            and (narration if u["kind"] != "act" else acts)]


def fill_translations(story: Story, translate, translate_act=None, narration: bool = True,
                      acts: bool = True) -> int:
    """Traduz os blocos que faltam e descarta traduções que não aparecem mais.

    translate(texto_em_inglês) -> português; translate_act, se dado, cuida das
    ações do jogador. Com narration=False a narração fica pendente (traduzida
    depois, em tempo real). Devolve quantos blocos traduziu.
    """
    done = 0
    for unit in pending_units(story, narration=narration, acts=acts):
        fn = translate_act if (translate_act is not None and unit["kind"] == "act") else translate
        story.translations[key(unit["en"])] = translate_unit(unit, fn)
        done += 1
    wanted = wanted_keys(story)
    for k in list(story.translations):
        if k not in wanted:
            del story.translations[k]
    return done
