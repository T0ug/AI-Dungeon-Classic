"""Story Engine: liga formatador, contexto, backend e pós-processamento.

Só respostas aceitas entram em story.turns. Tentativas rejeitadas ficam apenas
no relatório da geração (painel de depuração).
"""

from __future__ import annotations

import random
import re
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from .action_formatter import PLAYER_MODES, EmptyActionError, Mode, format_action
from .backends.base import BackendError, CompletionBackend, GenerationResult, StreamAborted
from .config import AGENCY_MODES, preset_settings, system_prompt_for_language
from .context_manager import BuiltContext, ContextManager, ContextTooLarge
from .output_processor import (
    ValidationSettings,
    apply_player_agency,
    extract_reasoning,
    find_rejection,
    process_output,
)
from .story import Story, Turn
from .text_utils import standardize_punctuation
from .tokenizer import Tokenizer, calibrate_chars_per_token, tokenizer_from_settings

# Modo chat: instruções internas em inglês ou português conforme a narração.
CHAT_START = "(Start the story.)"
CHAT_CONTINUE_STORY = "(Continue the story.)"
CHAT_CONTINUE = "(Continue.)"
CHAT_OPENING = (
    "Continue this opening exactly where it stops. If it stops in the middle of a sentence, "
    "finish that sentence. Do not repeat the opening.\n\n"
)
CHAT_SETTING = "Story setting:"
CHAT_START_PT = "(Comece a história.)"
CHAT_CONTINUE_STORY_PT = "(Continue a história em português.)"
CHAT_CONTINUE_PT = "(Continue em português.)"
CHAT_OPENING_PT = (
    "Continue esta abertura de onde ela parou, em português brasileiro. "
    "Se ela terminar no meio de uma frase, complete essa frase. Não repita a abertura.\n\n"
)
# Separa, em result_raw, a saída bruta de cada continuação automática.
EXTENSION_MARK = "\n\n[continuação automática {n}]\n"


class GenerationCancelled(Exception):
    """O jogador apertou Parar: a leitura do streaming para e o Ollama cancela."""


class NothingToUndo(ValueError):
    pass


class TurnNotFound(LookupError):
    pass


def _clean_edit(text: str) -> str:
    text = standardize_punctuation(text.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def count_words(text: str) -> int:
    return len(text.split())


def render_messages(system: str | None, messages: list[dict]) -> str:
    """Versão legível das mensagens do modo chat (prompt guardado e depuração).

    Também é o texto contado no orçamento: os rótulos fazem as vezes dos
    marcadores de papel que o template de chat acrescenta.
    """
    parts = [f"[system]\n{system}"] if system else []
    parts += [f"[{m['role']}]\n{m['content']}" for m in messages]
    return "\n\n".join(parts)


def _join_parts(text: str, piece: str) -> str:
    """Junta uma continuação ao texto aceito, com um espaço se faltar separador."""
    if not text or text[-1:].isspace() or piece[:1].isspace():
        return text + piece
    return text + " " + piece


def _glue_start(text: str, after_newline: bool) -> str:
    """Modo chat: a resposta vem sem o espaço que a separa da frase anterior
    (abertura, Continuar, Story). Como em ChatBackend.complete."""
    if after_newline or not text or text[0].isspace():
        return text
    if text[0].isalnum() or text[0] in "\"'":
        return " " + text
    return text


@dataclass
class Attempt:
    seed: int
    raw: str
    processed: str
    notes: list[str]
    accepted: bool
    rejection: str | None
    prompt_tokens_backend: int | None
    generated_tokens: int | None
    tokens_per_second: float | None
    duration_s: float
    done_reason: str | None
    reasoning: str = ""  # raciocínio (think) desta tentativa; nunca entra no contexto


@dataclass
class GenerationReport:
    accepted: bool
    mode: str
    prompt: str
    prompt_tokens: int
    budget: int
    included_turns: list[int]
    dropped_turns: list[dict]
    opening_included: bool
    opening_note: str | None
    warnings: list[str]
    tokenizer: str
    attempts: list[Attempt] = field(default_factory=list)
    message: str | None = None
    baseline: dict[str, Any] | None = None
    prompt_mode: str = "raw"
    # Continuações automáticas (tamanho mínimo): {seed, raw, processed, ...}
    extensions: list[dict[str, Any]] = field(default_factory=list)
    result: str | None = None  # texto final aceito (com as continuações)
    # Parar foi apertado (em qualquer aparelho): ficou o trecho já narrado, ou nada.
    # A página que pediu a jogada avisa quando o Parar não foi dela.
    cancelled: bool = False

    @property
    def retries(self) -> int:
        return max(0, len(self.attempts) - 1)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["retries"] = self.retries
        return data


def create_story(
    title: str,
    context: str = "",
    opening: str = "",
    memory: str = "",
    model: str = "aidungeon",
    preset: str = "classic_2019",
    backend: str = "ollama",
) -> Story:
    context = standardize_punctuation(context).strip()
    opening = standardize_punctuation(opening).rstrip(" \t")
    if not context and not opening.strip():
        raise ValueError("Escreva o contexto permanente ou a abertura.")
    if not model.strip():
        raise ValueError("Escolha um modelo.")
    try:
        settings = preset_settings(preset)
    except KeyError as exc:
        raise ValueError(str(exc.args[0])) from None
    return Story(
        title=title.strip() or "Aventura sem título",
        context=context,
        opening=opening.lstrip(),
        memory=standardize_punctuation(memory).strip(),
        model=model.strip(),
        backend=backend,
        settings=settings,
    )


class StoryEngine:
    """backend: um backend só (usado por todas as aventuras) ou um dicionário
    {nome: backend}, escolhido por story.backend. tokenizer: fixo, ou None para
    usar o de cada aventura (settings.context.tokenizer)."""

    def __init__(
        self,
        backend: CompletionBackend | dict[str, CompletionBackend],
        tokenizer: Tokenizer | None = None,
        rng: random.Random | None = None,
    ):
        self.backends = backend if isinstance(backend, dict) else None
        self.single_backend = None if isinstance(backend, dict) else backend
        self.fixed_tokenizer = tokenizer
        self.rng = rng or random.Random()
        # Painel Raciocínio: recebe {"type": "attempt"|"thinking"|"content"|"note", ...}
        # durante a geração. O servidor instala um ouvinte; sem ele nada muda.
        self.stream_listener = None
        # Botão Parar: o servidor liga; cada pedaço transmitido confere e interrompe.
        self.cancel_requested = threading.Event()

    def _emit(self, event: dict[str, Any]) -> None:
        if self.stream_listener is not None:
            self.stream_listener(event)

    def backend_for(self, story: Story) -> CompletionBackend:
        if self.single_backend is not None:
            return self.single_backend
        try:
            return self.backends[story.backend]
        except KeyError:
            raise BackendError(f"Backend desconhecido: {story.backend}") from None

    def tokenizer_for(self, story: Story) -> Tokenizer:
        ctx = story.settings.context
        return self.fixed_tokenizer or tokenizer_from_settings(ctx.tokenizer, ctx.chars_per_token)

    def _calibrate(self, story: Story, built: BuiltContext, attempts: list["Attempt"]) -> None:
        """Ajusta a estimativa de tokens com a contagem real da primeira tentativa.

        Só vale para a estimativa ("approx"): o texto contado (built.prompt) é o
        mesmo que foi medido, então a razão já inclui as marcas do template de chat.
        """
        ctx = story.settings.context
        if self.fixed_tokenizer is not None or ctx.tokenizer != "approx":
            return
        real = next((a.prompt_tokens_backend for a in attempts if a.prompt_tokens_backend), None)
        ctx.chars_per_token = calibrate_chars_per_token(ctx.chars_per_token, len(built.prompt), real)

    # -- operações -----------------------------------------------------------

    def start(self, story: Story) -> GenerationReport:
        """Gera a continuação da abertura (o 'block' do start_new_story original)."""
        if story.turns:
            raise ValueError("A aventura já começou.")
        return self._run(story, [], Mode.START, "", "")

    def act(self, story: Story, mode: Mode | str, text: str = "") -> GenerationReport:
        mode = Mode(mode)
        if mode not in PLAYER_MODES:
            raise ValueError(f"Modo inválido: {mode.value}")
        if mode is Mode.CONTINUE and not story.turns:
            # Sem turnos (abertura ainda não gerada ou desfeita): continuar = gerar a abertura.
            return self.start(story)
        formatted = format_action(mode, text, language=story.settings.prompt.language)
        return self._run(story, story.turns, mode, text, formatted)

    def retry(self, story: Story) -> GenerationReport:
        """Gera de novo só o último resultado, mantendo a ação que o originou."""
        if not story.turns:
            raise NothingToUndo("Não há resultado para gerar de novo.")
        last = story.turns[-1]
        history = last.all_versions()  # a resposta atual e as anteriores continuam guardadas
        report = self._run(
            story,
            story.turns[:-1],
            Mode(last.mode),
            last.action_raw,
            last.action_formatted,
            replace_last=True,
            # evita repetir qualquer versão já gerada, não só a última
            avoid=[v["result"] for v in history if v.get("result")],
            action_language=last.action_language,
        )
        if report.accepted:
            new = story.turns[-1]
            new.input_translation = last.input_translation
            new.versions = history + [new.version_snapshot()]
            new.active_version = len(new.versions) - 1
        return report

    def select_version(self, story: Story, turn_id: str, index: int) -> Turn:
        """Troca a resposta de um turno por outra versão guardada. A escolhida passa
        a valer para o contexto; os turnos seguintes ficam como estão."""
        try:
            turn = story.turns[story.find_turn(turn_id)]
        except KeyError:
            raise TurnNotFound(f"Turno não encontrado: {turn_id}") from None
        versions = turn.all_versions()
        if not 0 <= index < len(versions):
            raise ValueError(f"Este turno tem {len(versions)} versão(ões); não existe a {index + 1}.")
        turn.versions = versions
        turn.apply_version(versions[index])
        turn.active_version = index
        story.touch()
        return turn

    def undo(self, story: Story) -> Turn:
        if not story.turns:
            raise NothingToUndo("Não há turno para desfazer.")
        turn = story.turns.pop()
        story.touch()
        return turn

    def edit_turn(
        self,
        story: Story,
        turn_id: str,
        action: str | None = None,
        result: str | None = None,
        discard_after: bool = False,
    ) -> Turn:
        """Altera a ação e/ou o resultado de um turno salvo.

        A ação editada é gravada como está (sem nova conversão de pessoa): o
        jogador edita o texto final. discard_after apaga os turnos seguintes.
        """
        try:
            index = story.find_turn(turn_id)
        except KeyError:
            raise TurnNotFound(f"Turno não encontrado: {turn_id}") from None
        turn = story.turns[index]

        if action is not None:
            text = _clean_edit(action)
            if turn.mode in (Mode.DO.value, Mode.SAY.value):
                text = re.sub(r"^>\s*", "", text)
                if not text:
                    raise EmptyActionError("A ação não pode ficar vazia.")
                turn.action_formatted = f"\n> {text}\n"
            elif turn.mode == Mode.STORY.value:
                if not text:
                    raise EmptyActionError("O trecho da história não pode ficar vazio.")
                turn.action_formatted = "\n" + text
            elif text:
                raise ValueError("Este turno não tem ação para editar.")

        if result is not None:
            text = _clean_edit(result)
            if not text and turn.mode != Mode.START.value:
                raise EmptyActionError("O resultado não pode ficar vazio. Use Desfazer para remover o turno.")
            # Mantém o separador inicial (" " ou "\n") de continuações, para a
            # frase continuar colada no texto anterior.
            lead = turn.result[: len(turn.result) - len(turn.result.lstrip())]
            turn.result = (lead + text) if text else ""

        turn.edited = True
        if discard_after:
            del story.turns[index + 1 :]
        story.touch()
        return turn

    def update_story(
        self,
        story: Story,
        title: str | None = None,
        context: str | None = None,
        memory: str | None = None,
        opening: str | None = None,
    ) -> str | None:
        """Atualiza título, contexto, memória ou abertura.

        Devolve um aviso se o contexto permanente e a memória já não cabem no
        orçamento (o texto é salvo mesmo assim; nada é cortado em silêncio).
        """
        if title is not None:
            story.title = title.strip() or "Aventura sem título"
        if context is not None:
            story.context = _clean_edit(context)
        if memory is not None:
            story.memory = _clean_edit(memory)
        if opening is not None:
            story.opening = standardize_punctuation(opening.replace("\r\n", "\n")).strip(" \t").lstrip("\n")
        story.touch()
        try:
            self.preview(story)
        except ContextTooLarge as exc:
            return exc.user_message
        return None

    def preview(self, story: Story) -> BuiltContext:
        """Prompt que seria enviado num Continuar, sem chamar o modelo."""
        if not story.turns:
            return self._build(story, [], Mode.START, "")
        return self._build(story, story.turns, Mode.CONTINUE, "")

    def context_report(self, story: Story) -> dict[str, Any]:
        """Painel Contexto: o que o modelo recebe agora, trecho a trecho, com tokens.

        Usa o mesmo prompt de um Continuar. Trechos fora do contexto vêm com o motivo.
        """
        tokenizer = self.tokenizer_for(story)
        inference, ctx = story.settings.inference, story.settings.context
        try:
            built, error = self.preview(story), None
        except ContextTooLarge as exc:
            built, error = None, exc.user_message
        included = set(built.included_turns) if built else set()
        dropped = {d["index"]: d["reason"] for d in (built.dropped_turns if built else [])}
        labels = {"do": "Do", "say": "Say", "story": "Story", "continue": "Continuar"}
        sections: list[dict[str, Any]] = []

        def add(kind, label, text, inside, reason=None, index=None):
            sections.append({"kind": kind, "label": label, "text": text, "tokens": tokenizer.count(text),
                             "included": inside, "reason": None if inside else reason, "index": index})

        chat = self._chat(story)
        system = system_prompt_for_language(story.settings.prompt)
        if chat and system:
            add("system", "Instrução (system)", system, True)
        if story.context.strip():
            add("context", "Contexto permanente", story.context, True)
        if story.memory.strip():
            add("memory", "Memória", story.memory, True)
        start = story.turns[0] if story.turns and story.turns[0].mode == Mode.START.value else None
        opening = story.opening + (start.result if start else "")
        if opening.strip():
            add("opening", "Abertura", opening, bool(built and built.opening_included),
                built.opening_note if built else error)
        for index, turn in enumerate(story.turns):
            if turn.mode == Mode.START.value:
                continue
            add("turn", f"Turno {index} · {labels.get(turn.mode, turn.mode)}", turn.action_formatted + turn.result,
                index in included, dropped.get(index, error), index)
        return {
            "prompt_tokens": built.prompt_tokens if built else None,
            "budget": built.budget if built else min(ctx.max_prompt_tokens, inference.num_ctx - self.generation_reserve(story)),
            "num_ctx": inference.num_ctx,
            "num_predict": self.generation_reserve(story),
            "tokenizer": tokenizer.name,
            "exact": tokenizer.exact,
            "error": error,
            "warnings": built.warnings if built else [],
            "sections": sections,
            "prompt_mode": "chat" if chat else "raw",
            "language": story.settings.prompt.language,
        }

    # -- interno -------------------------------------------------------------

    @staticmethod
    def _chat(story: Story) -> bool:
        return story.settings.prompt.mode == "chat"

    def generation_reserve(self, story: Story) -> int:
        """Tokens reservados para o que o modelo gera: a resposta e, com o
        raciocínio ligado num backend que o suporta, o limite do raciocínio
        (o Ollama conta os dois no mesmo num_predict e na mesma janela)."""
        inference = story.settings.inference
        reserve = inference.num_predict
        if inference.think and self._chat(story):
            try:
                backend = self.backend_for(story)
            except BackendError:
                return reserve
            if getattr(backend, "supports_stream", False):
                reserve += max(1, inference.think_budget)
        return reserve

    def _build(self, story: Story, turns: list[Turn], mode: Mode, formatted: str) -> BuiltContext:
        if story.settings.prompt.language not in ("en", "pt"):
            raise ValueError("Idioma de narração inválido.")
        if story.settings.prompt.language == "pt":
            if not self._chat(story):
                raise ValueError("Português direto precisa do formato chat e de um modelo multilíngue.")
            if story.settings.translation.enabled:
                raise ValueError("Português direto não usa tradutor. Desligue a tradução.")
        inference = story.settings.inference
        common = dict(
            context=story.context,
            memory=story.memory,
            settings=story.settings.context,
            num_ctx=inference.num_ctx,
            num_predict=self.generation_reserve(story),
        )
        if mode is Mode.START:
            # A abertura é a "ação atual" da primeira geração: nunca é cortada.
            common.update(opening="", turns=[], action=story.opening)
        else:
            common.update(opening=story.opening, turns=turns, action=formatted)
        manager = ContextManager(self.tokenizer_for(story))
        if not self._chat(story):
            built = manager.build(**common)
            return self._mark_start_opening(built, story, mode)

        # Modo chat: mesma seleção de turnos e mesmo orçamento; o que é contado
        # (e enviado) são as mensagens, com a instrução de sistema.
        def render(include_opening: bool, window: list[int]) -> str:
            return render_messages(*self._chat_messages(story, turns, mode, formatted, include_opening, window))

        built = manager.build(**common, render=render)
        built.system, built.messages = self._chat_messages(
            story, turns, mode, formatted, built.opening_included, built.included_turns
        )
        built.prompt = render_messages(built.system, built.messages)
        return self._mark_start_opening(built, story, mode)

    @staticmethod
    def _mark_start_opening(built: BuiltContext, story: Story, mode: Mode) -> BuiltContext:
        """No START a abertura vai inteira como ação atual (ou mensagem do
        usuário, no chat): está no contexto, embora o ContextManager não a veja
        como abertura."""
        if mode is Mode.START:
            built.opening_included = bool(story.opening.strip())
            built.opening_note = None
        return built

    @staticmethod
    def _chat_action(mode: str, formatted: str, language: str = "en") -> str:
        """Mensagem de usuário de uma ação: "> You open the door." (Do/Say),
        o texto escrito (Story) ou um pedido para continuar (Continuar)."""
        if mode == Mode.CONTINUE.value:
            return CHAT_CONTINUE_STORY_PT if language == "pt" else CHAT_CONTINUE_STORY
        if mode in (Mode.DO.value, Mode.SAY.value):
            return re.sub(r"\s*\n\s*", " ", formatted).strip()
        return formatted.strip()

    def _chat_messages(
        self,
        story: Story,
        turns: list[Turn],
        mode: Mode,
        formatted: str,
        include_opening: bool,
        window: list[int],
    ) -> tuple[str, list[dict]]:
        """Instrução de sistema e conversa do modo chat.

        Sistema: system_prompt + contexto permanente e memória. Conversa: pedido
        de início e a abertura (se estiver no contexto), cada turno da janela
        como usuário (ação) e assistente (resultado), e a ação atual por último.
        Mensagens seguidas do mesmo papel são unidas.
        """
        header = "\n\n".join(part.strip() for part in (story.context, story.memory) if part.strip())
        language = story.settings.prompt.language
        system = system_prompt_for_language(story.settings.prompt)
        setting_label = "Contexto da história:" if language == "pt" else CHAT_SETTING
        if header:
            system = f"{system}\n\n{setting_label}\n{header}" if system else f"{setting_label}\n{header}"
        messages: list[dict] = []

        def add(role: str, content: str) -> None:
            content = content.strip()
            if not content:
                return
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"] += "\n\n" + content
            else:
                messages.append({"role": role, "content": content})

        if mode is Mode.START:
            opening = story.opening.rstrip()
            start = CHAT_START_PT if language == "pt" else CHAT_START
            opening_instruction = CHAT_OPENING_PT if language == "pt" else CHAT_OPENING
            add("user", opening_instruction + opening if opening.strip() else start)
            return system, messages

        opening = story.opening
        if turns and turns[0].mode == Mode.START.value:
            opening += turns[0].result
        if include_opening and opening.strip():
            add("user", CHAT_START_PT if language == "pt" else CHAT_START)
            add("assistant", opening)
        for i in window:
            turn = turns[i]
            add("user", self._chat_action(turn.mode, turn.action_formatted, turn.action_language))
            add("assistant", turn.result)
        add("user", self._chat_action(mode.value, formatted, language))
        return system, messages

    @staticmethod
    def _baseline(first: "Attempt") -> dict[str, Any]:
        """Raw Baseline: o texto bruto da primeira tentativa, antes de qualquer
        corte, rejeição ou nova tentativa. É o que o modelo entregaria sem harness."""
        return {
            "text": first.raw,
            "seed": first.seed,
            "stop": [],
            "generated_tokens": first.generated_tokens,
            "tokens_per_second": first.tokens_per_second,
            "duration_s": first.duration_s,
            "done_reason": first.done_reason,
        }

    def _run(
        self,
        story: Story,
        turns_before: list[Turn],
        mode: Mode,
        action_raw: str,
        action_formatted: str,
        replace_last: bool = False,
        avoid: list[str] | None = None,
        action_language: str | None = None,
    ) -> GenerationReport:
        settings = story.settings
        language = settings.prompt.language
        backend = self.backend_for(story)
        chat = self._chat(story)
        if chat and not hasattr(backend, "complete_chat"):
            label = getattr(backend, "label", backend.name)
            raise BackendError(
                f"O backend {label} só aceita texto puro, sem mensagens de chat. Em Depuração → "
                'Configurações → Formato do prompt, escolha "Texto puro (como em 2019)" ou aplique '
                'o preset "Modelo base moderno".'
            )
        built = self._build(story, turns_before, mode, action_formatted)
        # A página mostra a ação e a narração em andamento na história (só exibição).
        self._emit({"type": "action", "mode": mode.value, "text": action_formatted, "replace": replace_last})
        previous = [turns_before[-1].result] if turns_before else []
        previous += avoid or []
        validation = ValidationSettings(
            similarity_threshold=settings.generation.similarity_threshold,
            check_internal_repetition=settings.generation.check_internal_repetition,
        )
        agency = settings.generation.player_agency
        if agency not in AGENCY_MODES:
            agency = "off"
        after_newline = built.after_newline
        inference = settings.inference
        if settings.generation.raw_baseline:
            # Como o original de 2019: gera os num_predict tokens sem parar no ">"
            # e corta depois. Assim a saída bruta (baseline) e o resultado
            # processado vêm da mesma amostra. Uma segunda chamada com a mesma
            # seed não serve: o Ollama não devolve o mesmo texto. A lista vazia é
            # enviada de propósito; sem ela o Ollama usaria o stop do Modelfile.
            inference = replace(inference, stop=[])

        used_seeds: set[int] = set()

        def new_seed() -> int:
            seed = self.rng.randint(1, 2**31 - 1)
            while seed in used_seeds:
                seed = self.rng.randint(1, 2**31 - 1)
            used_seeds.add(seed)
            return seed

        partial = {"content": "", "thinking": ""}  # o que já chegou da tentativa em andamento

        def on_stream(kind: str, text: str) -> None:
            if kind in partial:
                partial[kind] += text
            self._emit({"type": kind, "text": text})
            if self.cancel_requested.is_set():
                raise GenerationCancelled()

        def generate(seed: int, prompt: str | None = None, extra: list[dict] | None = None):
            kwargs = {}
            if getattr(backend, "supports_stream", False):
                kwargs["on_stream"] = on_stream
            if chat:
                return backend.complete_chat(built.system, built.messages + (extra or []), story.model,
                                             inference, seed, **kwargs)
            return backend.complete(built.prompt if prompt is None else prompt, story.model, inference, seed,
                                    **kwargs)

        attempts: list[Attempt] = []
        accepted_result = None
        cancelled = False
        for number in range(1, 2 + max(0, settings.generation.max_retries)):
            if self.cancel_requested.is_set():
                cancelled = True
                break
            self._emit({"type": "attempt", "label": f"tentativa {number}"})
            seed = new_seed()
            partial["content"] = partial["thinking"] = ""
            started = time.perf_counter()
            try:
                result = generate(seed)
            except (GenerationCancelled, StreamAborted):
                # Parar: fica o que já foi narrado (se houver); no raciocínio, nada.
                cancelled = True
                if not partial["content"].strip():
                    break
                result = GenerationResult(text=partial["content"], duration_s=time.perf_counter() - started,
                                          done_reason="cancelled", reasoning=partial["thinking"])
            processed = process_output(result.text, after_newline=after_newline, language=language)
            if chat:
                processed.text = _glue_start(processed.text, after_newline)
            processed.text, note, rejection = apply_player_agency(processed.text, action_formatted,
                                                                  "cut" if cancelled and agency != "off" else agency,
                                                                  language=language)
            if note:
                processed.notes.append(note)
            if cancelled:
                processed.notes.append("interrompido pelo jogador (botão Parar)")
                # o jogador escolheu ficar com o trecho: só um texto vazio não vale
                # o trecho que sobrou do pós-processamento vale; vazio, nada é salvo
                rejection = None if processed.text.strip() else (rejection or "resposta vazia após o processamento")
            else:
                rejection = rejection or find_rejection(processed.text, previous, validation)
            attempts.append(
                Attempt(
                    seed=seed,
                    raw=result.text,
                    processed=processed.text,
                    notes=processed.notes,
                    accepted=rejection is None,
                    rejection=rejection,
                    prompt_tokens_backend=result.prompt_tokens,
                    generated_tokens=result.generated_tokens,
                    tokens_per_second=result.tokens_per_second,
                    duration_s=round(result.duration_s, 3),
                    done_reason=result.done_reason,
                    reasoning=result.reasoning or extract_reasoning(result.text),
                )
            )
            if rejection is None:
                accepted_result = (result, processed)
                break
            if cancelled:
                break

        self._calibrate(story, built, attempts)
        report = GenerationReport(
            accepted=accepted_result is not None,
            mode=mode.value,
            prompt=built.prompt,
            prompt_tokens=built.prompt_tokens,
            budget=built.budget,
            included_turns=built.included_turns,
            dropped_turns=built.dropped_turns,
            opening_included=built.opening_included,
            opening_note=built.opening_note,
            warnings=built.warnings,
            tokenizer=built.tokenizer,
            attempts=attempts,
            prompt_mode="chat" if chat else "raw",
            cancelled=cancelled,
        )
        if settings.generation.raw_baseline and attempts:
            report.baseline = self._baseline(attempts[0])

        if accepted_result is None and cancelled:
            report.message = "Geração interrompida. Nada foi salvo neste turno."
            return report
        if accepted_result is None:
            report.message = (
                f"O modelo não produziu um resultado utilizável em {len(attempts)} tentativa(s). "
                "Tente de novo ou mude a ação."
            )
            if all(not a.raw.strip() for a in attempts):
                if chat:
                    report.message += " O backend devolveu texto vazio em todas as tentativas."
                else:
                    report.message += (
                        " O backend devolveu texto vazio em todas as tentativas: modelos de chat ou de"
                        " raciocínio podem não funcionar como texto puro nesse backend (no Ollama, use o"
                        " backend Ollama em vez do /v1/completions, ou o formato de prompt"
                        ' "Chat com instrução").'
                    )
            return report

        result, processed = accepted_result
        notes = list(processed.notes)
        if cancelled:
            text, extensions = processed.text, []  # Parar: sem continuações automáticas
        else:
            text, extensions = self._extend(story, built, chat, inference, processed.text, action_formatted,
                                            agency, previous, validation, new_seed, generate, notes, partial)
        # As notas finais (continuações, resposta curta) também aparecem na
        # tentativa aceita do relatório, como no turno salvo.
        attempts[-1].notes = notes
        report.extensions = extensions
        report.result = text
        final = attempts[-1]
        result_raw = result.text + "".join(
            EXTENSION_MARK.format(n=i + 1) + ext["raw"] for i, ext in enumerate(extensions)
        )
        turn = Turn(
            mode=mode.value,
            action_raw=action_raw,
            action_formatted=action_formatted,
            result_raw=result_raw,
            result=text,
            action_language=action_language or language,
            result_language=language,
            reasoning="\n\n".join(
                part for part in [final.reasoning]
                + [f"[continuação {i + 1}]\n{e['reasoning']}" for i, e in enumerate(extensions) if e.get("reasoning")]
                if part
            ),
            seed=final.seed,
            prompt=built.prompt,
            metrics={
                "prompt_tokens": built.prompt_tokens,
                "prompt_tokens_backend": result.prompt_tokens,
                "generated_tokens": result.generated_tokens,
                "tokens_per_second": result.tokens_per_second,
                "duration_s": round(result.duration_s, 3),
                "eval_duration_s": result.eval_duration_s,
                "done_reason": result.done_reason,
                "retries": report.retries,
                "rejections": [a.rejection for a in attempts if a.rejection],
                "notes": notes,
                "included_turns": built.included_turns,
                "dropped_turns": built.dropped_turns,
                "opening_included": built.opening_included,
                "tokenizer": built.tokenizer,
                "backend": backend.name,
                "model": story.model,
                "preset": settings.preset,
                "player_agency": agency,
                "prompt_mode": report.prompt_mode,
                "extensions": extensions,
            },
        )
        turn.baseline = report.baseline
        if replace_last:
            story.turns[-1] = turn
        else:
            story.turns.append(turn)
        story.touch()
        return report

    def _extend(self, story, built, chat, inference, text, action_formatted, agency, previous, validation,
                new_seed, generate, notes, partial=None) -> tuple[str, list[dict[str, Any]]]:
        """Tamanho mínimo: continua o mesmo turno enquanto o texto tiver menos de
        min_words palavras, até max_extensions vezes. Texto puro: prompt original +
        texto aceito. Chat: as mesmas mensagens + a resposta parcial (assistente) +
        um pedido para continuar. Se continuar curto, o texto é aceito assim mesmo.

        Cada trecho passa pelas mesmas checagens de uma tentativa (find_rejection
        sobre o texto unido, e o trecho contra o texto já aceito); um trecho
        reprovado ou um erro do backend encerra as continuações e mantém o texto
        aceito até ali."""
        gen = story.settings.generation
        language = story.settings.prompt.language
        extensions: list[dict[str, Any]] = []
        if gen.min_words <= 0 or count_words(text) >= gen.min_words:
            return text, extensions
        tokenizer = self.tokenizer_for(story)
        while count_words(text) < gen.min_words and len(extensions) < max(0, gen.max_extensions):
            extra = None
            if chat:
                extra = [{"role": "assistant", "content": text.strip()},
                         {"role": "user", "content": CHAT_CONTINUE_PT if language == "pt" else CHAT_CONTINUE}]
                prompt = render_messages(built.system, built.messages + extra)
                cont_after_newline = False
            else:
                prompt = built.prompt + text
                cont_after_newline = prompt.endswith("\n")
            if tokenizer.count(prompt) + self.generation_reserve(story) > inference.num_ctx:
                notes.append("continuação automática não feita: o prompt não caberia em num_ctx")
                break
            seed = new_seed()
            self._emit({"type": "attempt", "label": f"continuação automática {len(extensions) + 1}"})
            if self.cancel_requested.is_set():
                break
            if partial is not None:
                partial["content"] = partial["thinking"] = ""
            started = time.perf_counter()
            try:
                result = generate(seed, prompt=prompt, extra=extra)
            except (GenerationCancelled, StreamAborted):
                # Parar no meio da continuação: fica o que ela já escreveu.
                raw = partial["content"] if partial is not None else ""
                if raw.strip():
                    piece = process_output(raw, after_newline=cont_after_newline, language=language)
                    piece.text, note, _ = apply_player_agency(piece.text, action_formatted,
                                                              "cut" if agency != "off" else agency, language=language)
                    if piece.text.strip():
                        extensions.append({
                            "seed": seed, "raw": raw, "processed": piece.text,
                            "notes": piece.notes + ([note] if note else []), "rejection": None,
                            "generated_tokens": None, "duration_s": round(time.perf_counter() - started, 3),
                            "done_reason": "cancelled", "reasoning": partial["thinking"] or extract_reasoning(raw),
                        })
                        text = _join_parts(text, piece.text)
                notes.append("continuação automática interrompida pelo jogador")
                break
            except BackendError as exc:
                extensions.append({
                    "seed": seed, "raw": "", "processed": "", "notes": [],
                    "rejection": f"erro do backend: {exc}", "error": str(exc),
                    "generated_tokens": None, "duration_s": 0.0, "done_reason": None,
                })
                notes.append(f"continuação automática falhou: {exc}")
                break
            piece = process_output(result.text, after_newline=cont_after_newline, language=language)
            piece.text, note, rejection = apply_player_agency(piece.text, action_formatted, agency, language=language)
            if note:
                piece.notes.append(note)
            if not rejection and not piece.is_empty:
                joined = _join_parts(text, piece.text)
                rejection = find_rejection(joined, previous, validation) or find_rejection(
                    piece.text, [text], validation)
            entry = {
                "seed": seed,
                "raw": result.text,
                "processed": "" if rejection else piece.text,
                "notes": piece.notes,
                "rejection": rejection,
                "generated_tokens": result.generated_tokens,
                "duration_s": round(result.duration_s, 3),
                "done_reason": result.done_reason,
                "reasoning": result.reasoning or extract_reasoning(result.text),
            }
            extensions.append(entry)
            if rejection or piece.is_empty:
                break
            text = joined
        used = sum(1 for e in extensions if e["processed"])
        if used:
            notes.append(f"{used} continuação(ões) automática(s): {count_words(text)} palavras no total")
        discarded = [e["rejection"] for e in extensions if e["rejection"] and not e.get("error")]
        if discarded:
            notes.append(f"continuação automática descartada: {discarded[-1]}")
        if count_words(text) < gen.min_words:
            notes.append(f"resposta curta aceita: {count_words(text)} palavras (mínimo {gen.min_words})")
        return text, extensions
