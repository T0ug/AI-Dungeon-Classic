"""Corte de turnos em blocos, estimativa de tokens calibrada e tradução de trechos sob demanda."""

import random

from fastapi.testclient import TestClient

from app.backends.base import GenerationResult
from app.config import AppConfig, ContextSettings, StorySettings, preset_settings
from app.context_manager import ContextManager
from app.engine import StoryEngine, create_story
from app.server import create_app
from app.storage import StorageManager
from app.story import Story, Turn
from app.tokenizer import calibrate_chars_per_token, tokenizer_from_settings
from app.translation import passage_key

from conftest import FakeBackend, FakeChatBackend, FakeTranslator, WordTokenizer


def turn(i):
    return Turn(mode="do", action_raw=f"a{i}", action_formatted=f"\n> You act{i}.\n", result_raw="", result=f"Result{i}.")


def build(turns, settings):
    return ContextManager(WordTokenizer()).build(
        context="CTX.", memory="", opening="", turns=turns, action="\n> You wait.\n",
        settings=settings, num_ctx=100_000, num_predict=10,
    )


# -- corte em blocos -------------------------------------------------------------


def test_turn_window_moves_in_blocks():
    settings = ContextSettings(memory_turns=8, trim_turns=4, keep_opening_turns=0)
    starts = [build([turn(i) for i in range(n)], settings).included_turns[0] for n in range(9, 17)]
    # o começo da janela fica parado por 4 turnos seguidos e depois anda 4 de uma vez
    assert starts == [4, 4, 4, 4, 8, 8, 8, 8]
    for n in range(9, 17):
        built = build([turn(i) for i in range(n)], settings)
        assert 5 <= len(built.included_turns) <= 8
        assert built.included_turns[-1] == n - 1
        assert all("blocos de 4" in d["reason"] for d in built.dropped_turns)


def test_budget_trim_keeps_prompt_prefix_stable():
    # base: "CTX." + "> You wait." = 4 palavras; cada par = 4 palavras; cabem 6 pares
    settings = ContextSettings(max_prompt_tokens=4 + 4 * 6, memory_turns=50, trim_turns=3, keep_opening_turns=0)
    builds = [build([turn(i) for i in range(n)], settings) for n in range(7, 15)]
    assert [b.included_turns[0] for b in builds] == [3, 3, 3, 6, 6, 6, 9, 9]
    for n, built in zip(range(7, 15), builds):
        assert built.prompt_tokens <= built.budget
        assert built.included_turns[-1] == n - 1
    # dentro do mesmo bloco, o prompt anterior é prefixo do seguinte (sem a ação final)
    head = builds[0].prompt[: -len("\n> You wait.\n")]
    assert builds[1].prompt.startswith(head)


def test_block_never_drops_the_latest_turn_that_fits():
    # cabem só 3 pares, bloco de 4: arredondar tiraria tudo; fica o menor corte
    settings = ContextSettings(max_prompt_tokens=4 + 4 * 3, memory_turns=50, trim_turns=4, keep_opening_turns=0)
    built = build([turn(i) for i in range(8)], settings)
    assert built.included_turns == [5, 6, 7]


def test_trim_one_keeps_original_behavior():
    settings = ContextSettings(max_prompt_tokens=4 + 4 * 2 + 1, memory_turns=8, keep_opening_turns=0)
    built = build([turn(i) for i in range(6)], settings)
    assert built.included_turns == [4, 5]
    assert {d["reason"] for d in built.dropped_turns} == {"orçamento de tokens"}


def test_presets_and_old_saves_get_block_trimming():
    assert preset_settings("classic_2019").context.trim_turns == 1
    assert preset_settings("local_chat").context.trim_turns == 8
    assert preset_settings("qwen35_narrative").context.trim_turns == 10
    old = StorySettings.from_dict({"preset": "qwen35_narrative", "context": {"max_prompt_tokens": 15000}})
    assert old.context.trim_turns == 10
    kept = StorySettings.from_dict({"preset": "local_chat", "context": {"trim_turns": 2}})
    assert kept.context.trim_turns == 2
    assert StorySettings.from_dict({"preset": "classic_2019", "context": {}}).context.trim_turns == 1


# -- estimativa calibrada -----------------------------------------------------------


def test_calibration_rules():
    first = calibrate_chars_per_token(0, 4000, 1000)  # 4 caracteres/token medidos
    assert first == round(4 * 0.92, 3)
    # texto que rende menos caracteres por token: desce na hora
    assert calibrate_chars_per_token(first, 3000, 1000) == round(3 * 0.92, 3)
    # sobe aos poucos
    up = calibrate_chars_per_token(2.76, 4000, 1000)
    assert 2.76 < up < 3.68
    # prompts curtos ou sem contagem não mexem
    assert calibrate_chars_per_token(3.5, 200, 50) == 3.5
    assert calibrate_chars_per_token(3.5, 4000, None) == 3.5
    # limites
    assert calibrate_chars_per_token(0, 100_000, 1000) == 5.0


def test_tokenizer_from_settings_uses_calibration():
    assert tokenizer_from_settings("approx").count("x" * 30) == 10
    calibrated = tokenizer_from_settings("approx", 3.75)
    assert calibrated.count("x" * 30) == 8 and calibrated.name.startswith("calibrado")


class CountingChatBackend(FakeChatBackend):
    """Conta os tokens reais como 1 a cada 4 caracteres do texto das mensagens."""

    def complete_chat(self, system, messages, model, settings, seed):
        result = super().complete_chat(system, messages, model, settings, seed)
        chars = len(system) + sum(len(m["content"]) for m in messages)
        return GenerationResult(text=result.text, prompt_tokens=chars // 4, generated_tokens=7,
                                duration_s=0.1, eval_duration_s=0.05, done_reason="stop")


def test_engine_calibrates_after_generation():
    backend = CountingChatBackend([" The door creaks open.", " A cold wind blows."])
    engine = StoryEngine(backend, None, rng=random.Random(1))
    story = create_story(title="T", context="You are a wizard in a tower. " * 10, opening="You arrive and notice",
                         model="qwen3:4b", preset="local_chat")
    engine.start(story)
    calibrated = story.settings.context.chars_per_token
    assert 3.0 < calibrated < 4.0
    assert engine.tokenizer_for(story).name.startswith("calibrado")
    built = engine.preview(story)
    assert built.prompt_tokens < len(built.prompt) / 3  # estima menos que os 3 caracteres/token de antes


def test_exact_tokenizer_is_never_calibrated():
    backend = FakeBackend([" a door."])
    engine = StoryEngine(backend, None, rng=random.Random(1))
    story = create_story(title="T", context="Ctx. " * 50, opening="You see")
    engine.start(story)
    assert story.settings.context.chars_per_token == 0


# -- tradução de trechos sob demanda ----------------------------------------------


class PassageTranslator(FakeTranslator):
    def problem(self, settings):
        return None if settings.engine == "llm" or settings.model != "missing" else "sem tradutor"


def make_client(tmp_path, responses):
    translator = PassageTranslator()
    app = create_app(AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"),
                     backend=FakeBackend(responses), tokenizer=WordTokenizer(),
                     storage=StorageManager(tmp_path / "saves"), translation=translator)
    return TestClient(app), translator


def test_translate_passage_in_english_story(tmp_path):
    client, translator = make_client(tmp_path, [" a door."])
    story = client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see"}).json()["story"]
    assert story["settings"]["translation"]["enabled"] is False  # inglês direto
    url = f"/api/stories/{story['id']}/passages/translate"

    out = client.post(url, json={"text": "  You see a door.  ", "engine": "llm", "backend": "ollama",
                                 "model": "huihui_ai/qwen3-abliterated:4b"}).json()
    assert out["text"] == "[pt]You see a door."
    assert out["key"] == passage_key("You see a door.")
    assert "qwen3-abliterated" in out["translator"]
    assert translator.calls[-1] == ("You see a door.", "en", "pt", "llm")

    act = client.post(url, json={"text": "> You open the door.", "engine": "argos"}).json()
    assert act["text"] == "> [pt]You open the door." and act["translator"] == "Argos (local)"

    saved = client.get(f"/api/stories/{story['id']}").json()["story"]
    assert saved["passage_translations"][out["key"]]["text"] == "[pt]You see a door."
    # a tradução é só para a tela: o texto da aventura não muda
    assert saved["turns"][0]["result"] == " a door."


def test_passage_translation_reports_missing_translator(tmp_path):
    client, _ = make_client(tmp_path, [" a door."])
    story = client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see"}).json()["story"]
    res = client.post(f"/api/stories/{story['id']}/passages/translate",
                      json={"text": "You see.", "engine": "argos", "model": "missing"})
    assert res.status_code == 400 and res.json()["error"] == "sem tradutor"
    assert client.post("/api/stories/nope/passages/translate", json={"text": "x"}).status_code == 404


def test_passage_key_matches_known_values():
    # Os mesmos valores são calculados por passageKey em web/app.js.
    assert passage_key("") == "0-811c9dc5"
    assert passage_key("a") == "1-e40c292c"
    assert passage_key("  You see a door.\n") == passage_key("You see a door.")
    assert passage_key("ação").startswith("6-")


def test_ollama_translation_reuses_loaded_context():
    import json

    import httpx

    from app.backends import OllamaClient

    sent = []

    def handler(request):
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "qwen3:4b", "model": "qwen3:4b", "context_length": 8192}]})
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "Olá."}})

    client = OllamaClient("http://ollama", transport=httpx.MockTransport(handler))
    assert client.chat("sys", "Hello.", "qwen3:4b") == "Olá."
    assert sent[-1]["options"]["num_ctx"] == 8192  # mesmo num_ctx: o Ollama não recarrega o modelo
    client.chat("sys", "Hello.", "outro:1b")
    assert "num_ctx" not in sent[-1]["options"]


def test_npc_dialogue_with_you_is_not_player_speech():
    from app.output_processor import apply_player_agency

    action = '\n> You say "Good evening."\n'
    for npc in ('The guard squints. "Did you say herbs?" he asks.',
                '"Nobody you told about this will believe you," the guard mutters.',
                'The guard laughs. "Why do you ask?" he replies.'):
        assert apply_player_agency(npc, action, "retry")[2] is None, npc
    # o jogador falando de verdade continua sendo pego
    _, _, rejection = apply_player_agency('The guard waits. "I have nothing to hide," you say calmly.', action, "retry")
    assert rejection and "falou pelo jogador" in rejection
    _, _, rejection = apply_player_agency('You say "Let me in." The guard nods.', action, "retry")
    assert rejection


def test_last_line_npc_question_is_kept():
    from app.text_utils import cut_trailing_action

    assert cut_trailing_action('The guard sighs.\n"Why do you ask?"') == 'The guard sighs.\n"Why do you ask?"'
    assert cut_trailing_action("The guard sighs.\nYou ask him about the inn.") == "The guard sighs."


def test_old_story_without_passage_translations_loads():
    data = create_story(title="T", context="C", opening="O").to_dict()
    data.pop("passage_translations")
    assert Story.from_dict(data).passage_translations == {}
