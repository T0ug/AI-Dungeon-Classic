"""Remoção do raciocínio <think> e tamanho mínimo da resposta (continuação automática)."""

import random

from app.action_formatter import Mode, format_action
from app.engine import EXTENSION_MARK, StoryEngine
from app.output_processor import process_output, strip_reasoning
from conftest import FakeBackend, FakeChatBackend, WordTokenizer

NOTE = "raciocínio <think> removido"

# -- <think> ---------------------------------------------------------------------


def test_complete_think_blocks_are_removed_across_lines_and_case():
    out = process_output("<think>\nThe player wants\nto open it.\n</think>\n\nThe door creaks open.")
    assert out.text == "The door creaks open." and NOTE in out.notes
    out = process_output("The hall is dark. <THINKING>plan:\nmore</Thinking> A bat flies past.")
    assert out.text == "The hall is dark. A bat flies past." and NOTE in out.notes


def test_unclosed_think_cuts_to_the_end():
    out = process_output("The door opens. <think>Now I should describe")
    assert out.text == "The door opens." and NOTE in out.notes


def test_stray_closing_tag_discards_everything_before_it():
    out = process_output("so the player opens the door, I'll narrate</think>\nThe door opens.")
    assert out.text == "The door opens." and NOTE in out.notes
    text, removed = strip_reasoning("a</thinking>b</think> It rains.")
    assert removed and text == "It rains."


def test_reasoning_is_removed_before_the_marker_cut():
    # o ">" das tags (e de dentro do raciocínio) não pode cortar a resposta
    out = process_output("<think>if x > 2 then... </think>The door opens.")
    assert out.text == "The door opens."
    assert NOTE in out.notes and "cortado no marcador '>'" not in out.notes
    # um ">" depois do raciocínio continua cortando
    out = process_output("<think>hmm</think>It opens.\n> You go inside.")
    assert out.text == "It opens." and out.notes[:2] == [NOTE, "cortado no marcador '>'"]


def test_text_without_reasoning_is_untouched():
    out = process_output(" a door.", after_newline=False)
    assert out.text == " a door." and NOTE not in out.notes
    assert strip_reasoning("You think about it.") == ("You think about it.", False)


def test_reasoning_reaches_the_engine(make_engine, story):
    engine, _ = make_engine(["<think>open it</think> a door.", "<think>x</think>The door opens."])
    engine.start(story)
    report = engine.act(story, "do", "open it")
    assert story.turns[-1].result == "The door opens."
    assert NOTE in report.attempts[0].notes


# -- tamanho mínimo: texto puro ----------------------------------------------------------


def started(make_engine, story, responses, min_words, max_extensions=2):
    engine, backend = make_engine([" a door."] + responses)
    engine.start(story)  # Classic 2019: min_words 0, nenhuma continuação
    assert len(backend.calls) == 1
    story.settings.generation.min_words = min_words
    story.settings.generation.max_extensions = max_extensions
    return engine, backend


def test_short_answer_is_continued_in_the_same_turn(make_engine, story):
    engine, backend = started(make_engine, story, ["It is dark.", " A bat flies past you."], min_words=5)
    report = engine.act(story, "do", "look around")
    first, second = backend.calls[1], backend.calls[2]
    assert second["prompt"] == first["prompt"] + "It is dark."  # prompt original + texto aceito
    assert second["seed"] != first["seed"]
    turn = story.turns[-1]
    assert len(story.turns) == 2 and turn.result == "It is dark. A bat flies past you."
    assert turn.result_raw == "It is dark." + EXTENSION_MARK.format(n=1) + " A bat flies past you."
    ext = turn.metrics["extensions"]
    assert [(e["seed"], e["raw"], e["processed"]) for e in ext] == [(second["seed"], " A bat flies past you.",
                                                                     " A bat flies past you.")]
    assert report.extensions == ext and report.result == turn.result
    assert report.retries == 0 and turn.seed == first["seed"]


def test_missing_separator_is_added(make_engine, story):
    engine, _ = started(make_engine, story, ["It is dark.", "A bat flies past you."], min_words=5)
    engine.act(story, "do", "look around")
    assert story.turns[-1].result == "It is dark. A bat flies past you."


def test_empty_continuation_stops_and_short_answer_is_accepted(make_engine, story):
    engine, backend = started(make_engine, story, ["It is dark.", "> You run away."], min_words=20)
    report = engine.act(story, "do", "look around")
    assert report.accepted and len(backend.calls) == 3
    turn = story.turns[-1]
    assert turn.result == "It is dark."
    assert turn.metrics["extensions"][0]["processed"] == ""
    assert any("resposta curta aceita" in n for n in turn.metrics["notes"])


def test_extensions_are_limited(make_engine, story):
    engine, backend = started(make_engine, story, ["Dark.", " Cold.", " Wet."], min_words=10, max_extensions=2)
    engine.act(story, "do", "look around")
    assert len(backend.calls) == 4  # abertura + 1 + 2 continuações
    assert story.turns[-1].result == "Dark. Cold. Wet."
    assert len({c["seed"] for c in backend.calls[1:]}) == 3


def test_long_enough_answer_is_not_continued(make_engine, story):
    engine, backend = started(make_engine, story, ["The hall is dark and very quiet."], min_words=5)
    engine.act(story, "do", "look around")
    assert len(backend.calls) == 2 and story.turns[-1].metrics["extensions"] == []


def test_continuation_must_fit_num_ctx(make_engine, story):
    engine, backend = started(make_engine, story, ["It is dark."], min_words=20)
    formatted = format_action("do", "look around")
    built = engine._build(story, story.turns, Mode.DO, formatted)
    inference = story.settings.inference
    inference.num_ctx = built.prompt_tokens + inference.num_predict + 1  # o prompt cabe, a continuação não
    engine.act(story, "do", "look around")
    assert len(backend.calls) == 2
    notes = story.turns[-1].metrics["notes"]
    assert any("num_ctx" in n for n in notes) and any("resposta curta" in n for n in notes)


def test_rejected_attempts_are_retried_before_extending(make_engine, story):
    engine, backend = started(make_engine, story, ["", "It is dark.", " A bat flies past you."], min_words=5)
    report = engine.act(story, "do", "look around")
    assert report.retries == 1 and story.turns[-1].result == "It is dark. A bat flies past you."
    assert backend.calls[3]["prompt"] == backend.calls[2]["prompt"] + "It is dark."


def test_modern_base_preset_continues_short_answers(tokenizer):
    from app.engine import create_story

    backend = FakeBackend([" a door.", " It is locked."] + [""])
    engine = StoryEngine(backend, tokenizer, rng=random.Random(3))
    story = create_story("x", "You are a thief.", "You reach the vault and see", model="qwen3-1.7b-base",
                         preset="modern_base")
    assert story.settings.generation.min_words == 25
    engine.start(story)
    assert story.turns[0].result == " a door. It is locked."
    assert len(backend.calls) == 3


# -- tamanho mínimo: chat ------------------------------------------------------------------


def test_chat_continuation_sends_partial_answer_and_continue_request(story):
    backend = FakeChatBackend(["a door.", "It is dark.", "A bat flies past you."])
    engine = StoryEngine(backend, WordTokenizer(), rng=random.Random(5))
    story.settings.prompt.mode = "chat"
    engine.start(story)
    story.settings.generation.min_words = 5
    engine.act(story, "do", "look around")
    first, second = backend.calls[1], backend.calls[2]
    assert second["system"] == first["system"]
    assert second["messages"] == first["messages"] + [
        {"role": "assistant", "content": "It is dark."},
        {"role": "user", "content": "(Continue.)"},
    ]
    assert story.turns[-1].result == "It is dark. A bat flies past you."
    assert story.turns[-1].metrics["extensions"][0]["seed"] == second["seed"]
