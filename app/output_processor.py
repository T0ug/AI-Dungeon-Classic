"""Pós-processamento determinístico da geração (result_replace do original)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .text_utils import (
    cut_trailing_action,
    cut_trailing_sentence,
    fix_unclosed_quotes,
    get_similarity,
    repeated_sentence,
    standardize_punctuation,
)

END_TOKENS = ("<|endoftext|>",)

# Raciocínio de modelos de chat (qwen3, qwen3.5, DeepSeek-R1...): <think>…</think>.
_REASONING_BLOCK = re.compile(r"<\s*(think|thinking)\s*>.*?<\s*/\s*\1\s*>", re.IGNORECASE | re.DOTALL)
_REASONING_OPEN = re.compile(r"<\s*(?:think|thinking)\s*>", re.IGNORECASE)
_REASONING_CLOSE = re.compile(r"<\s*/\s*(?:think|thinking)\s*>", re.IGNORECASE)
# Tag sem o ">" no fim do texto: o servidor parou no stop ">" da própria tag.
_REASONING_TRUNCATED = re.compile(r"<\s*(/?)\s*(?:think|thinking)\s*$", re.IGNORECASE)


@dataclass
class ProcessedOutput:
    text: str
    notes: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()


@dataclass
class ValidationSettings:
    similarity_threshold: float = 0.90
    check_internal_repetition: bool = True


def _leading_whitespace(raw: str, after_newline: bool) -> str:
    """Mantém um separador no começo só quando o prompt não terminou em quebra.

    Num CONTINUE o modelo escreve " that there is no one around." e o espaço
    precisa ficar para a frase colar no texto anterior.
    """
    if after_newline:
        return ""
    lead = raw[: len(raw) - len(raw.lstrip())]
    if not lead:
        return ""
    return "\n" if "\n" in lead else " "


def _strip_reasoning(text: str) -> tuple[str, bool, bool]:
    """strip_reasoning, devolvendo também se o raciocínio estava no começo."""
    out = text
    at_start = bool(_REASONING_OPEN.match(out.lstrip()))
    out = _REASONING_BLOCK.sub("", out)
    closes = list(_REASONING_CLOSE.finditer(out))
    if closes:
        out = out[closes[-1].end():]
        at_start = True
    opening = _REASONING_OPEN.search(out)
    if opening:
        out = out[: opening.start()]
    truncated = _REASONING_TRUNCATED.search(out)
    if truncated:
        # "<think" cortado pelo stop ">": o resto seria raciocínio. Um "</think"
        # cortado quer dizer que tudo antes dele já era raciocínio.
        out = "" if truncated.group(1) else out[: truncated.start()]
    if out == text:
        return text, False, False
    if at_start:
        out = out.lstrip()
    return out, True, at_start


def strip_reasoning(text: str) -> tuple[str, bool]:
    """Tira o raciocínio <think>…</think> (ou <thinking>…</thinking>).

    Blocos completos saem inteiros; uma tag de fechamento solta (a abertura
    ficou antes do texto recebido) descarta tudo até ela; uma abertura sem
    fechamento corta dali até o fim, mesmo sem o ">" (o servidor parou no stop
    ">" da própria tag). Devolve (texto, houve_remoção).
    Quando o raciocínio estava no começo, o texto que sobra perde os espaços
    e quebras iniciais (eram só a separação do bloco).
    """
    out, removed, _ = _strip_reasoning(text)
    return out, removed


def extract_reasoning(raw: str) -> str:
    """Raciocínio escrito no próprio texto (<think>…</think>), sem as tags.

    Para o painel Raciocínio, quando o backend não separa o raciocínio da resposta.
    """
    blocks = [_REASONING_OPEN.sub("", _REASONING_CLOSE.sub("", m.group(0))).strip()
              for m in _REASONING_BLOCK.finditer(raw)]
    return "\n\n".join(b for b in blocks if b)


def process_output(raw: str, after_newline: bool = True, language: str = "en") -> ProcessedOutput:
    """Aplica, nesta ordem:

    0. remoção do raciocínio <think>…</think> (antes do ">", que aparece nas tags);
    1. corte no marcador ">" (ação inventada) e em tokens de fim;
    2. aspas tipográficas -> retas, remoção de # e * (como o original);
    3. espaços e linhas em branco normalizados;
    4. frase incompleta do final removida;
    5. aspas não fechadas tratadas;
    6. última linha removida se for uma ação do jogador ("You ask...").
    """
    notes: list[str] = []
    text, removed, at_start = _strip_reasoning(raw)
    if removed:
        notes.append("raciocínio <think> removido")

    cut_at = text.find(">")
    if cut_at >= 0:
        notes.append("cortado no marcador '>'")
        text = text[:cut_at]
    for token in END_TOKENS:
        pos = text.find(token)
        if pos >= 0:
            notes.append(f"cortado em {token}")
            text = text[:pos]

    lead = _leading_whitespace(text, after_newline)
    if removed and at_start and not after_newline and not lead and text[:1] and (
        text[0].isalnum() or text[0] in "\"'“‘"
    ):
        # O separador inicial saiu junto com o raciocínio; sem ele a resposta
        # colaria na frase anterior ("noticea door"). Mesma regra do modo chat.
        lead = " "
    text = standardize_punctuation(text)
    text = text.replace("#", "").replace("*", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{2,}", "\n", text)
    text = text.strip()

    before = text
    text = cut_trailing_sentence(text)
    if text != before:
        notes.append("frase incompleta removida do final")

    before = text
    text = fix_unclosed_quotes(text)
    if text != before:
        notes.append("aspas não fechadas tratadas")

    before = text
    # A regra legada de última linha é específica do inglês. Em PT, as falas
    # são verificadas pela agência com a ação original para preservar ecos autorizados.
    text = (cut_trailing_action(text) if language != "pt" else text).rstrip()
    if text != before:
        notes.append("ação do jogador removida da última linha")

    if not text:
        return ProcessedOutput("", notes)
    return ProcessedOutput(lead + text, notes)


# ---------------------------------------------------------------------------
# Strict Player Agency (experimental)

_SPEECH_VERBS = (
    "say|says|said|ask|asks|asked|reply|replies|replied|answer|answers|answered|"
    "shout|shouts|shouted|yell|yells|yelled|whisper|whispers|whispered|tell|tells|told|"
    "exclaim|exclaims|exclaimed|respond|responds|responded|mutter|mutters|muttered|"
    "scream|screams|screamed|call out|calls out|called out"
)
_DECISION_VERBS = (
    "decide|decides|decided|choose|chooses|chose|agree|agrees|agreed|refuse|refuses|refused|"
    "resolve|resolves|resolved|promise|promises|promised|swear|swears|swore|vow|vows|vowed|"
    "give up|gives up|gave up|abandon|abandons|abandoned|accept|accepts|accepted|"
    "volunteer|volunteers|volunteered"
)
_ADVERB = r"(?:\w+ly\s+|then\s+|finally\s+|also\s+)?"
_SPEECH_AFTER_YOU = re.compile(rf"\byou\s+{_ADVERB}({_SPEECH_VERBS})\b", re.IGNORECASE)
_SPEECH_BEFORE_YOU = re.compile(rf"\"\s*,?\s*you\s+{_ADVERB}({_SPEECH_VERBS})\b", re.IGNORECASE)
_DECISION = re.compile(rf"\byou\s+{_ADVERB}({_DECISION_VERBS})\b", re.IGNORECASE)
_LEADING_SPEECH = re.compile(rf"\s*you\s+{_ADVERB}({_SPEECH_VERBS})\b", re.IGNORECASE)
_PT_ADVERB = r"(?:(?:então|agora|finalmente|também|\w+mente)\s+)?"
_PT_SPEECH_VERBS = r"(?:diz|disse|fala|falou|pergunta|perguntou|responde|respondeu|grita|gritou|sussurra|sussurrou|murmura|murmurou)"
_PT_SPEECH = re.compile(rf"\bvoc[eê]\s+{_PT_ADVERB}{_PT_SPEECH_VERBS}\b", re.IGNORECASE)
_PT_LEADING_SPEECH = re.compile(rf"\s*voc[eê]\s+{_PT_ADVERB}{_PT_SPEECH_VERBS}\b", re.IGNORECASE)
_PT_SPEECH_INVERTED = re.compile(rf'"\s*[,—-]?\s*{_PT_SPEECH_VERBS}\s+voc[eê]\b', re.IGNORECASE)
_PT_DECISION = re.compile(
    rf"\bvoc[eê]\s+{_PT_ADVERB}(decide|decidiu|escolhe|escolheu|aceita|aceitou|concorda|concordou|"
    r"recusa|recusou|promete|prometeu|desiste|desistiu|abandona|abandonou)\b", re.IGNORECASE,
)


def split_sentences(text: str) -> list[tuple[int, str]]:
    """Frases com a posição inicial. Não quebra dentro de aspas."""
    sentences: list[tuple[int, str]] = []
    n = len(text)
    start = 0
    inside = False
    i = 0

    def push(end: int) -> None:
        chunk = text[start:end]
        if chunk.strip():
            sentences.append((start + len(chunk) - len(chunk.lstrip()), chunk.strip()))

    while i < n:
        ch = text[i]
        end = None
        if ch == "\n":
            end, inside = i + 1, False  # falas não atravessam linhas
        elif ch == '"':
            # aspa de fechamento logo depois de . ! ? termina a frase, a menos que a
            # frase continue em minúscula ("Who goes there?" you ask.): aí a fala e
            # o verbo de fala ficam juntos, para a agência do jogador enxergar os dois.
            following = text[i + 1 :].lstrip(" \t")[:1]
            if (inside and i > 0 and text[i - 1] in ".!?" and (i + 1 >= n or text[i + 1].isspace())
                    and not following.islower()):
                end = i + 1
            inside = not inside
        elif ch in ".!?" and not inside:
            j = i + 1
            while j < n and text[j] in ".!?')":
                j += 1
            if j >= n or text[j].isspace():
                end = j
        if end is not None:
            push(end)
            start = i = end
            continue
        i += 1
    push(n)
    return sentences


def _outside_quotes(sentence: str) -> str:
    return re.sub(r'"[^"]*"?', '""', sentence)


def find_agency_violations(text: str, action: str = "", language: str = "en") -> list[tuple[int, str, str]]:
    """Frases em que o modelo parece falar ou decidir pelo jogador.

    Heurística: "You say "..."" com uma fala que o jogador não escreveu, e
    "you decide / choose / agree / refuse..." quando o verbo não veio da ação.
    Devolve (posição, frase, motivo).
    """
    action_lower = action.lower()
    found: list[tuple[int, str, str]] = []
    sentences = split_sentences(text)
    for index, (start, sentence) in enumerate(sentences):
        quotes = re.findall(r'"([^"]+)"?', sentence)
        # Só a narração conta: "Did you say herbs?" dentro da fala de um NPC não
        # é o jogador falando. As aspas viram "" para "...", you say continuar casando.
        outside = _outside_quotes(sentence)
        speech = (_SPEECH_AFTER_YOU.search(outside) or _SPEECH_BEFORE_YOU.search(outside))
        if language == "pt":
            speech = speech or _PT_SPEECH.search(outside) or _PT_SPEECH_INVERTED.search(outside)
        if quotes and not speech and not outside.replace('"', "").strip() and index + 1 < len(sentences):
            # Frase que é só uma fala, seguida de "You say." / "Você diz." na frase seguinte.
            following = _outside_quotes(sentences[index + 1][1])
            speech = _LEADING_SPEECH.match(following) or (language == "pt" and _PT_LEADING_SPEECH.match(following))
        if quotes and speech:
            spoken_by_player = any(q.strip().lower()[:40] in action_lower for q in quotes if q.strip())
            if not spoken_by_player:
                found.append((start, sentence, "falou pelo jogador"))
                continue
        match = _DECISION.search(outside)
        if language == "pt":
            match = match or _PT_DECISION.search(outside)
        if match and match.group(1).lower().split()[0][:4] not in action_lower:
            found.append((start, sentence, "decidiu pelo jogador"))
    return found


def apply_player_agency(text: str, action: str, mode: str, language: str = "en") -> tuple[str, str | None, str | None]:
    """Aplica o Strict Player Agency. Devolve (texto, nota, motivo_de_rejeição)."""
    if mode == "off":
        return text, None, None
    violations = find_agency_violations(text, action, language=language)
    if not violations:
        return text, None, None
    start, sentence, reason = violations[0]
    if mode == "retry":
        return text, None, f"o modelo {reason}: {sentence[:70]!r}"
    kept = text[:start].rstrip()
    if not kept.strip():
        return "", None, f"o modelo {reason} já na primeira frase: {sentence[:70]!r}"
    return kept, f"agência do jogador: removido a partir de {sentence[:50]!r} ({reason})", None


def find_rejection(
    text: str,
    previous_results: list[str],
    settings: ValidationSettings,
) -> str | None:
    """Motivo para rejeitar o resultado, ou None se ele pode entrar na história."""
    if not text.strip():
        return "resposta vazia após o processamento"
    for previous in previous_results:
        if not previous.strip():
            continue
        ratio = get_similarity(text.strip(), previous.strip())
        if ratio > settings.similarity_threshold:
            return f"muito parecida com o resultado anterior (similaridade {ratio:.2f})"
    if settings.check_internal_repetition:
        repeated = repeated_sentence(text)
        if repeated:
            return f"frase repetida dentro da resposta: {repeated[:60]!r}"
    return None
