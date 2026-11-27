"""Preset Qwen direto: histórico, orçamento, persistência e geração limitada."""

import json
import random

import httpx
import pytest

from app.backends import OllamaClient
from app.config import (
    QWEN_NARRATIVE_SYSTEM_PROMPT, StorySettings, _LEGACY_QWEN_SYSTEM_PROMPT,
    preset_settings,
)
from app.engine import StoryEngine, create_story, render_messages
from app.storage import StorageManager
from app.story import Turn
from app.tokenizer import ApproximateTokenizer
from conftest import FakeChatBackend


def narrative_story():
    return create_story(
        "Torre", context="You are a traveler standing outside a locked tower.",
        opening="A lantern hangs beside the gate.", memory="You do not have the gate key.",
        model="qwen3.5:2b", preset="qwen35_narrative",
    )


def test_narrative_history_exceeds_eight_turns_and_respects_token_budget(tmp_path):
    story = narrative_story()
    story.turns = [
        Turn(mode="do", action_raw=f"inspect stone {i}",
             action_formatted=f"\n> You inspect stone {i}.\n", result_raw="",
             result=f"Stone {i} has a shallow mark beside its edge.")
        for i in range(20)
    ]
    tokenizer = ApproximateTokenizer()
    engine = StoryEngine(FakeChatBackend(), tokenizer)
    full = engine.preview(story)
    assert full.budget == 15000 and full.prompt_tokens <= full.budget
    assert full.included_turns == list(range(20)) and full.opening_included
    assert full.system.startswith(QWEN_NARRATIVE_SYSTEM_PROMPT)
    assert story.context in full.system and story.memory in full.system

    # Reserva exatamente o espaço das três últimas duplas + pedido para continuar.
    # O limite por tokens deve prevalecer sobre a janela de 100 turnos.
    last_three = full.messages[-7:]
    story.settings.context.max_prompt_tokens = tokenizer.count(render_messages(full.system, last_three))
    trimmed = engine.preview(story)
    assert trimmed.messages == last_three and trimmed.included_turns == [17, 18, 19]
    assert not trimmed.opening_included and trimmed.prompt_tokens <= trimmed.budget
    assert all(d["reason"].startswith("orçamento de tokens") for d in trimmed.dropped_turns)

    storage = StorageManager(tmp_path)
    storage.save(story)
    loaded = storage.load(story.id)
    assert len(loaded.turns) == 20  # sair do prompt não apaga o histórico salvo
    assert loaded.to_dict() == story.to_dict()


def test_narrative_preset_survives_save_load_and_is_independent(tmp_path):
    story = narrative_story()
    storage = StorageManager(tmp_path)
    storage.save(story)
    settings = storage.load(story.id).settings
    assert settings.to_dict() == story.settings.to_dict()
    assert settings.prompt.mode == "chat" and settings.prompt.system_prompt == QWEN_NARRATIVE_SYSTEM_PROMPT
    assert (settings.inference.num_ctx, settings.inference.num_predict) == (16384, 150)
    assert (settings.context.max_prompt_tokens, settings.context.memory_turns) == (15000, 100)
    assert settings.context.keep_opening_turns == -1 and settings.context.tokenizer == "approx"
    assert (settings.generation.max_retries, settings.generation.player_agency) == (2, "retry")
    assert (settings.generation.min_words, settings.generation.max_extensions) == (0, 0)
    settings.prompt.system_prompt = "Custom instruction."
    assert preset_settings("qwen35_narrative").prompt.system_prompt == QWEN_NARRATIVE_SYSTEM_PROMPT


def test_narrative_calls_ollama_directly_with_budget_and_retries_without_extensions():
    bodies = []
    responses = ['You say "Let me in."', "The gate remains shut. A lantern glows beside it."]

    def handler(request):
        assert request.url.path == "/api/chat"
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": responses.pop(0)}, "done_reason": "stop"})

    backend = OllamaClient(transport=httpx.MockTransport(handler))
    try:
        story = narrative_story()
        engine = StoryEngine(backend, ApproximateTokenizer(), rng=random.Random(7))
        report = engine.act(story, "do", "look at the gate")
    finally:
        backend.close()

    assert report.accepted and report.retries == 1 and report.extensions == []
    assert len(bodies) == 2 and len(story.turns) == 1
    assert "falou pelo jogador" in report.attempts[0].rejection
    assert story.turns[-1].result == "The gate remains shut. A lantern glows beside it."
    assert bodies[0]["messages"] == bodies[1]["messages"]
    assert bodies[0]["options"]["seed"] != bodies[1]["options"]["seed"]
    for body in bodies:
        assert body["model"] == "qwen3.5:2b" and body["think"] is False
        assert body["options"]["num_ctx"] == 16384 and body["options"]["num_predict"] == 150
        assert ">" not in body["options"]["stop"]
        assert body["messages"][0]["role"] == "system"
        assert body["messages"][0]["content"].startswith(QWEN_NARRATIVE_SYSTEM_PROMPT)


def test_narrative_rejection_exhausts_three_attempts_without_committing_turn():
    story = narrative_story()
    backend = FakeChatBackend(['You say "Let me in."'] * 3)
    report = StoryEngine(backend, ApproximateTokenizer()).act(story, "do", "look at the gate")
    assert not report.accepted and report.retries == 2
    assert len(backend.calls) == 3 and report.extensions == [] and story.turns == []


@pytest.mark.parametrize("old_limit, expected", [(250, 150), (160, 160), (100, 100)])
def test_old_qwen_save_migrates_only_the_previous_default_output_limit(old_limit, expected):
    saved = preset_settings("qwen35_narrative").to_dict()
    saved["prompt"].pop("language", None)
    saved["inference"]["num_predict"] = old_limit
    saved["prompt"]["system_prompt"] = "My custom narrator instruction."

    restored = StorySettings.from_dict(saved)

    assert restored.inference.num_predict == expected
    assert restored.prompt.language == "en"
    assert restored.prompt.system_prompt == "My custom narrator instruction."
    # Loading must not mutate the imported dictionary.
    assert saved["inference"]["num_predict"] == old_limit
    assert "language" not in saved["prompt"]


def test_explicit_new_qwen_limit_and_other_preset_limits_are_preserved():
    current = preset_settings("qwen35_narrative").to_dict()
    current["inference"]["num_predict"] = 250
    assert current["prompt"]["language"] == "en"
    assert StorySettings.from_dict(current).inference.num_predict == 250

    local_chat = preset_settings("local_chat").to_dict()
    local_chat["prompt"].pop("language", None)
    assert StorySettings.from_dict(local_chat).inference.num_predict == 250


def test_old_qwen_save_updates_default_instruction_and_keeps_new_save_choices():
    saved = preset_settings("qwen35_narrative").to_dict()
    saved["prompt"].pop("language", None)
    saved["prompt"]["system_prompt"] = _LEGACY_QWEN_SYSTEM_PROMPT
    saved["inference"]["num_predict"] = 250

    migrated = StorySettings.from_dict(saved)

    assert migrated.prompt.system_prompt == QWEN_NARRATIVE_SYSTEM_PROMPT
    assert migrated.inference.num_predict == 150
    saved["prompt"]["language"] = "en"
    explicit = StorySettings.from_dict(saved)
    assert explicit.prompt.system_prompt == _LEGACY_QWEN_SYSTEM_PROMPT
    assert explicit.inference.num_predict == 250
