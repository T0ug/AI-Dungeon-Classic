"""Português direto preserva a entrada, o idioma histórico e o orçamento real."""

import random

import pytest

from app.config import QWEN_NARRATIVE_SYSTEM_PROMPT, preset_settings
from app.context_manager import ContextTooLarge
from app.engine import StoryEngine, create_story, render_messages
from app.storage import StorageManager
from app.story import Story
from app.tokenizer import ApproximateTokenizer
from conftest import FakeChatBackend


def portuguese_story():
    story = create_story(
        "A torre", context="Você está diante de uma torre trancada.",
        opening="Uma lanterna ilumina o portão.", memory="A chave está com o guarda.",
        model="qwen3.5:2b", preset="qwen35_narrative",
    )
    story.settings.prompt.language = "pt"
    return story


def engine_with(*responses):
    backend = FakeChatBackend(responses)
    return StoryEngine(backend, ApproximateTokenizer(), rng=random.Random(3)), backend


def test_direct_portuguese_sends_original_action_and_localized_system_to_chat():
    story = portuguese_story()
    engine, backend = engine_with("A madeira está fria e úmida sob seus dedos.")

    report = engine.act(story, "do", "Eu toco a madeira com minha mão")

    assert report.accepted and len(backend.calls) == 1
    call = backend.calls[0]
    assert call["chat"] and call["settings"].num_predict == 150
    assert "português" in call["system"].lower()
    assert "Write in English" not in call["system"]
    assert story.context in call["system"] and story.memory in call["system"]
    assert call["messages"][-1] == {
        "role": "user", "content": "> Eu toco a madeira com minha mão."
    }
    assert not story.settings.translation.enabled
    turn = story.turns[-1]
    assert turn.action_raw == "Eu toco a madeira com minha mão"
    assert turn.action_language == turn.result_language == "pt"
    assert not turn.input_translation


def test_portuguese_start_continue_and_say_use_localized_instructions():
    story = portuguese_story()
    engine, backend = engine_with(
        "O vento balança a chama e traz o cheiro da chuva.",
        "Passos ecoam do outro lado do portão.",
        'O guarda pergunta: "Qual é o seu nome?"',
    )

    assert engine.start(story).accepted
    opening_request = backend.calls[0]["messages"][-1]["content"]
    assert story.opening in opening_request
    assert "Continue this opening" not in opening_request
    assert "abertura" in opening_request.lower()
    assert engine.act(story, "continue").accepted
    continue_request = backend.calls[1]["messages"][-1]["content"]
    assert "história" in continue_request.lower()
    assert "story" not in continue_request.lower()
    assert engine.act(story, "say", "Posso entrar?").accepted
    assert backend.calls[2]["messages"][-1]["content"] == '> Você diz "Posso entrar?"'
    assert all(turn.action_language == turn.result_language == "pt" for turn in story.turns)


def test_language_instruction_counts_toward_budget_and_context_panel():
    story = portuguese_story()
    story.settings.prompt.system_prompt = "Descreva detalhes sensoriais da cena."
    story.opening = ""
    engine, _ = engine_with()
    built = engine.preview(story)
    tokenizer = engine.tokenizer_for(story)

    assert "português" in built.system.lower()
    assert story.settings.prompt.system_prompt in built.system
    assert built.prompt_tokens == tokenizer.count(render_messages(built.system, built.messages))
    section = next(part for part in engine.context_report(story)["sections"] if part["kind"] == "system")
    assert "português" in section["text"].lower()
    assert section["tokens"] == tokenizer.count(section["text"])
    story.settings.context.max_prompt_tokens = built.prompt_tokens
    assert engine.preview(story).prompt_tokens == built.prompt_tokens
    story.settings.context.max_prompt_tokens -= 1
    with pytest.raises(ContextTooLarge):
        engine.preview(story)


def test_custom_portuguese_instruction_is_preserved_when_switching_to_english():
    story = portuguese_story()
    custom = "Narre com atmosfera de mistério. Escreva em português brasileiro."
    story.settings.prompt.system_prompt = custom
    engine, backend = engine_with(
        "A névoa esconde a base da torre.",
        "A pale light flickers behind the highest window.",
    )

    assert engine.act(story, "do", "observo a torre").accepted
    portuguese_system = backend.calls[-1]["system"]
    assert portuguese_system.startswith(custom)
    assert "português" in portuguese_system[len(custom):].lower()

    story.settings.prompt.language = "en"
    report = engine.act(story, "do", "look at the window")

    assert report.accepted
    english_call = backend.calls[-1]
    assert english_call["system"].startswith(custom)
    assert "english" in english_call["system"][len(custom):].lower()
    assert "português" not in english_call["system"][len(custom):].lower()
    assert story.settings.prompt.system_prompt == custom
    assert [turn.result_language for turn in story.turns] == ["pt", "en"]
    assert report.prompt_tokens == engine.tokenizer_for(story).count(
        render_messages(english_call["system"], english_call["messages"])
    )


def test_retry_after_switching_language_keeps_original_action_and_old_history(tmp_path):
    story = create_story(
        "Tower", context="You stand outside a locked tower.", opening="A lantern burns.",
        model="qwen3.5:2b", preset="qwen35_narrative",
    )
    engine, backend = engine_with(
        "The ground bears deep wagon tracks.",
        "The gate has a rusty iron lock.",
        "O metal está coberto de ferrugem, com marcas de ferramentas junto à fechadura.",
    )
    assert engine.act(story, "do", "look at the ground").accepted
    first_turn = story.turns[0].to_dict()
    assert engine.act(story, "do", "look at the gate").accepted
    old_action = story.turns[-1].action_formatted
    story.settings.prompt.language = "pt"

    report = engine.retry(story)

    assert report.accepted and len(story.turns) == 2
    assert story.turns[0].to_dict() == first_turn
    turn = story.turns[-1]
    assert turn.action_raw == "look at the gate" and turn.action_formatted == old_action
    assert turn.action_language == "en" and turn.result_language == "pt"
    assert "português" in backend.calls[-1]["system"].lower()
    assert backend.calls[-1]["messages"][-1]["content"] == old_action.strip()
    storage = StorageManager(tmp_path)
    storage.save(story)
    restored = storage.load(story.id)
    assert restored.to_dict() == story.to_dict()


def test_portuguese_agency_retries_invented_speech_but_accepts_perception():
    story = portuguese_story()
    engine, backend = engine_with(
        'Você diz "Eu aceito."',
        "Você ouve passos atrás da porta. A fechadura permanece imóvel.",
    )

    report = engine.act(story, "do", "observo a porta")

    assert report.accepted and report.retries == 1 and len(backend.calls) == 2
    assert report.attempts[0].rejection
    assert "Você ouve passos" in story.turns[-1].result
    assert report.extensions == []


def test_portuguese_agency_allows_player_authorized_speech():
    story = portuguese_story()
    engine, backend = engine_with('Você diz "Eu aceito." O guarda destranca o portão.')

    report = engine.act(story, "say", "Eu aceito.")

    assert report.accepted and report.retries == 0 and len(backend.calls) == 1
    assert "O guarda destranca o portão." in story.turns[-1].result


def test_old_story_without_language_metadata_defaults_to_english():
    story = portuguese_story()
    saved = story.to_dict()
    saved["settings"]["prompt"].pop("language")
    saved.pop("field_languages", None)
    saved["turns"] = [{
        "mode": "do", "action_raw": "listen", "action_formatted": "\n> You listen.\n",
        "result_raw": "You hear footsteps.", "result": "You hear footsteps.",
    }]

    restored = Story.from_dict(saved)

    assert restored.settings.prompt.language == "en"
    assert restored.settings.prompt.system_prompt == QWEN_NARRATIVE_SYSTEM_PROMPT
    assert restored.turns[0].action_language == restored.turns[0].result_language == "en"
    assert all(restored.field_languages.get(field, "en") == "en" for field in ("context", "opening", "memory"))
    assert preset_settings("classic_2019").prompt.language == "en"
