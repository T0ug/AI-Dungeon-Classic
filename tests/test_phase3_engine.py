"""Raw Baseline, Strict Player Agency, presets e backends por aventura."""

import random

import pytest

from app.config import preset_settings, suggest_preset
from app.engine import StoryEngine, create_story
from app.output_processor import apply_player_agency, find_agency_violations, split_sentences
from app.tokenizer import ApproximateTokenizer
from conftest import FakeBackend

# -- Strict Player Agency -------------------------------------------------------


def test_split_sentences_respects_quotes():
    text = 'He says "Stop. Now!" You nod.\nA bell rings'
    assert [s for _, s in split_sentences(text)] == ['He says "Stop. Now!"', "You nod.", "A bell rings"]
    start, sentence = split_sentences("First. Second.")[1]
    assert "First. Second."[start:].startswith(sentence)


def test_plan_examples():
    assert find_agency_violations("You hear footsteps behind you.") == []
    found = find_agency_violations("The road splits. You decide to abandon your quest and return home.")
    assert [r for _, _, r in found] == ["decidiu pelo jogador"]


def test_invented_player_speech():
    found = find_agency_violations('The guard frowns. You say "I will pay you double."', '\n> You look at the guard.\n')
    assert found and found[0][2] == "falou pelo jogador"
    found = find_agency_violations('"Fine," you reply, smiling.', "\n> You wait.\n")
    assert found and found[0][2] == "falou pelo jogador"


def test_echo_of_player_action_is_allowed():
    assert find_agency_violations('You say "Who are you?" The man smiles.', '\n> You say "Who are you?"\n') == []
    assert find_agency_violations("You decide to rest for the night.", "\n> You decide to rest.\n") == []


def test_decision_inside_dialogue_is_allowed():
    assert find_agency_violations('"You decide your own fate," the witch says.') == []


def test_apply_modes():
    text = "The door opens. You decide to go home."
    assert apply_player_agency(text, "", "off") == (text, None, None)
    kept, note, rejection = apply_player_agency(text, "", "cut")
    assert kept == "The door opens." and "agência" in note and rejection is None
    _, _, rejection = apply_player_agency(text, "", "retry")
    assert "decidiu pelo jogador" in rejection
    _, _, rejection = apply_player_agency("You decide to leave.", "", "cut")
    assert rejection and "primeira frase" in rejection


def test_engine_agency_cut_and_retry(make_engine, story):
    story.settings.generation.player_agency = "cut"
    engine, _ = make_engine([" a door.", "The hall is dark. You decide to leave the tower."])
    engine.start(story)
    report = engine.act(story, "do", "look around")
    assert report.accepted and story.turns[-1].result == "The hall is dark."
    assert any("agência" in n for n in story.turns[-1].metrics["notes"])

    story.settings.generation.player_agency = "retry"
    engine.backend_for(story).responses = ["You agree to marry the queen.", "A crow caws."]
    report = engine.act(story, "do", "wait")
    assert report.retries == 1 and story.turns[-1].result == "A crow caws."


def test_agency_off_by_default(make_engine, story):
    assert story.settings.generation.player_agency == "off"
    engine, _ = make_engine([" a door.", "You decide to go home."])
    engine.start(story)
    engine.act(story, "do", "think")
    assert story.turns[-1].result == "You decide to go home."


# -- Raw Baseline ---------------------------------------------------------------


def test_raw_baseline_is_the_same_sample_before_processing(make_engine, story):
    story.settings.generation.raw_baseline = True
    raw = " a door.\n> You open it.\nIt creaks."
    engine, backend = make_engine([raw])
    report = engine.start(story)
    assert len(backend.calls) == 1  # nenhuma chamada extra
    call = backend.calls[0]
    assert call["settings"].stop == []  # gera tudo e corta depois, como em 2019
    assert call["settings"].temperature == story.settings.inference.temperature
    assert story.settings.inference.stop == [">", "<|endoftext|>"]  # configuração não muda
    turn = story.turns[0]
    assert turn.result == " a door."
    assert turn.baseline["text"] == raw and turn.baseline["seed"] == call["seed"] == turn.seed
    assert report.baseline == turn.baseline


def test_raw_baseline_is_first_attempt_when_harness_retries(make_engine, story):
    story.settings.generation.raw_baseline = True
    engine, backend = make_engine(["> You run away.", " a door."])
    report = engine.start(story)
    assert report.retries == 1
    assert story.turns[0].baseline["text"] == "> You run away."
    assert story.turns[0].baseline["seed"] == backend.calls[0]["seed"]
    assert story.turns[0].result == " a door."


def test_raw_baseline_never_enters_context(make_engine, story):
    story.settings.generation.raw_baseline = True
    engine, backend = make_engine([" a door.\n> You SECRET.", "It opens.", " More."])
    engine.start(story)
    engine.act(story, "do", "open it")
    assert "SECRET" not in backend.calls[1]["prompt"]
    assert "SECRET" not in story.full_text()


def test_baseline_reported_even_when_all_attempts_fail(make_engine, story):
    story.settings.generation.raw_baseline = True
    story.settings.generation.max_retries = 0
    engine, _ = make_engine(["> You leave."])
    report = engine.start(story)
    assert not report.accepted and report.baseline["text"] == "> You leave."
    assert story.turns == []


def test_no_baseline_when_disabled(make_engine, story):
    engine, backend = make_engine([" a door."])
    engine.start(story)
    assert backend.calls[0]["settings"].stop == [">", "<|endoftext|>"]
    assert story.turns[0].baseline is None


# -- presets, backends e tokenizer por aventura ---------------------------------


def test_presets():
    classic = preset_settings("classic_2019")
    modern = preset_settings("modern_base")
    assert classic.context.memory_turns == 8 and classic.context.tokenizer == "gpt2"
    assert modern.inference.num_ctx == 4096 and modern.context.tokenizer == "approx"
    assert modern.context.max_prompt_tokens + modern.inference.num_predict <= modern.inference.num_ctx
    assert suggest_preset("aidungeon:latest") == "classic_2019"
    assert suggest_preset("hf.co/someone/Qwen3-1.7B-Base-GGUF") == "modern_base"


def test_create_story_with_backend_and_preset():
    story = create_story("x", "Ctx.", "Open", model="qwen3:0.6b", preset="modern_base", backend="openai_compat")
    assert story.backend == "openai_compat" and story.settings.preset == "modern_base"
    with pytest.raises(ValueError):
        create_story("x", "Ctx.", model="m", preset="nope")


def test_backend_registry_and_tokenizer_per_story():
    # modern_base tem tamanho mínimo (25 palavras): a continuação vazia encerra.
    ollama, compat = FakeBackend([" from ollama."]), FakeBackend([" from compat.", ""])
    engine = StoryEngine({"ollama": ollama, "openai_compat": compat}, rng=random.Random(1))
    a = create_story("a", "Ctx.", "Open", model="aidungeon")
    b = create_story("b", "Ctx.", "Open", model="qwen", preset="modern_base", backend="openai_compat")
    engine.start(a)
    report = engine.start(b)
    assert a.turns[0].result == " from ollama." and b.turns[0].result == " from compat."
    assert len(compat.calls) == 2 and len(ollama.calls) == 1  # Classic 2019 não continua
    assert compat.calls[0]["model"] == "qwen"
    assert report.tokenizer.startswith("aproximado")
    assert b.turns[0].metrics["backend"] == "fake" and b.turns[0].metrics["preset"] == "modern_base"

    b.backend = "nope"
    with pytest.raises(Exception) as err:
        engine.start(create_story("c", "Ctx.", backend="nope"))
    assert "Backend desconhecido" in str(err.value)


def test_approximate_tokenizer_overestimates():
    tok = ApproximateTokenizer()
    assert tok.count("abcdef") == 2 and not tok.exact
