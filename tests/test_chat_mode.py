"""Modo chat: montagem das mensagens, backends, engine, painel Contexto, presets e servidor."""

import json
import random
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.backends import AnthropicClient, BackendError, ModelNotFound, OllamaClient, OpenAIChatClient
from app.backends import OpenAICompatClient
from app.config import (
    DEFAULT_SYSTEM_PROMPT,
    PRESET_LABELS,
    AppConfig,
    InferenceSettings,
    StorySettings,
    preset_settings,
    suggest_preset,
)
from app.context_manager import ContextTooLarge
from app.engine import CHAT_OPENING, StoryEngine, create_story, render_messages
from app.server import create_app
from app.storage import StorageManager
from app.story import Story
from conftest import FakeBackend, FakeChatBackend, FakeTranslator, WordTokenizer

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def chat_story(story):
    story.settings.prompt.mode = "chat"
    story.settings.context.keep_opening_turns = -1  # como nos presets de chat
    story.memory = "You fear spiders."
    return story


def chat_engine(responses):
    backend = FakeChatBackend(responses)
    return StoryEngine(backend, WordTokenizer(), rng=random.Random(7)), backend


# -- montagem das mensagens ------------------------------------------------------------


def test_start_asks_to_continue_the_opening(chat_story):
    engine, backend = chat_engine(["a light in the window."])
    report = engine.start(chat_story)
    call = backend.calls[0]
    assert call["chat"] and call["system"] == (
        DEFAULT_SYSTEM_PROMPT + "\n\nStory setting:\n" + chat_story.context + "\n\n" + chat_story.memory
    )
    assert call["messages"] == [{"role": "user", "content": CHAT_OPENING + chat_story.opening}]
    # a abertura termina no meio da frase: o resultado ganha o espaço inicial
    assert chat_story.turns[0].result == " a light in the window."
    assert report.prompt_mode == "chat" and chat_story.turns[0].metrics["prompt_mode"] == "chat"
    assert chat_story.turns[0].prompt == render_messages(call["system"], call["messages"])
    assert chat_story.turns[0].prompt.startswith("[system]\n") and "\n\n[user]\n" in chat_story.turns[0].prompt


def test_conversation_order_with_every_mode(chat_story):
    engine, backend = chat_engine(["a door.", "The door opens.", "He nods.", "It roars.", "Rain falls.", "Done."])
    engine.start(chat_story)
    engine.act(chat_story, "do", "open the door")
    engine.act(chat_story, "say", "hello")
    engine.act(chat_story, "story", "A dragon lands.")
    engine.act(chat_story, "continue")
    engine.act(chat_story, "do", "run")
    opening = (chat_story.opening + " a door.").strip()
    assert backend.calls[1]["messages"] == [
        {"role": "user", "content": "(Start the story.)"},
        {"role": "assistant", "content": opening},
        {"role": "user", "content": "> You open the door."},
    ]
    assert backend.calls[-1]["messages"] == [
        {"role": "user", "content": "(Start the story.)"},
        {"role": "assistant", "content": opening},
        {"role": "user", "content": "> You open the door."},
        {"role": "assistant", "content": "The door opens."},
        {"role": "user", "content": '> You say "hello."'},
        {"role": "assistant", "content": "He nods."},
        {"role": "user", "content": "A dragon lands."},
        {"role": "assistant", "content": "It roars."},
        {"role": "user", "content": "(Continue the story.)"},
        {"role": "assistant", "content": "Rain falls."},
        {"role": "user", "content": "> You run."},
    ]
    # Story e Continuar continuam o texto: o resultado ganha o espaço, como no texto puro
    assert [t.result for t in chat_story.turns[3:5]] == [" It roars.", " Rain falls."]


def test_turn_window_and_opening_rule(chat_story):
    engine, backend = chat_engine(["a door.", "One.", "Two.", "Three."])
    engine.start(chat_story)
    chat_story.settings.context.memory_turns = 1
    chat_story.settings.context.keep_opening_turns = 1
    engine.act(chat_story, "do", "wait")
    engine.act(chat_story, "do", "wait more")
    engine.act(chat_story, "do", "leave")
    assert backend.calls[-1]["messages"] == [
        {"role": "user", "content": "> You wait more."},
        {"role": "assistant", "content": "Two."},
        {"role": "user", "content": "> You leave."},
    ]
    turn = chat_story.turns[-1]
    assert turn.metrics["included_turns"] == [2] and not turn.metrics["opening_included"]
    assert "(Start the story.)" not in turn.prompt


def test_chat_budget_counts_the_messages_and_the_instruction(chat_story):
    engine, backend = chat_engine(["a door.", "The hall is dark and silent.", "A cold wind blows.", "Steps."])
    engine.start(chat_story)
    engine.act(chat_story, "do", "go in")
    engine.act(chat_story, "do", "listen")
    tok = WordTokenizer()
    full = render_messages(*engine._chat_messages(chat_story, chat_story.turns, engine_mode("do"),
                                                  "\n> You wait.\n", True, [1, 2]))
    chat_story.settings.context.max_prompt_tokens = tok.count(full) - 1  # um token a menos que tudo
    report = engine.act(chat_story, "do", "wait")
    assert report.prompt_tokens == tok.count(report.prompt) <= report.budget
    assert not report.opening_included and report.included_turns == [1, 2]
    assert report.opening_note == "removida: não coube no orçamento de tokens"

    chat_story.settings.prompt.system_prompt = "word " * 5000
    with pytest.raises(ContextTooLarge) as err:
        engine.preview(chat_story)
    assert "instrução" in err.value.user_message


def engine_mode(value):
    from app.action_formatter import Mode

    return Mode(value)


def test_raw_mode_is_unchanged(make_engine, story):
    engine, backend = make_engine([" a door."])
    engine.start(story)
    assert story.settings.prompt.mode == "raw"
    assert backend.calls[0]["prompt"] == story.context + "\n\n" + story.opening
    assert story.turns[0].metrics["prompt_mode"] == "raw"


# -- engine em modo chat -----------------------------------------------------------------


def test_postprocessing_retry_edit_undo_and_agency_in_chat(chat_story):
    engine, backend = chat_engine([
        "a door.",
        "<think>The player opens it.</think>The door opens.\n> You walk in.",
        "You decide to go home.",
        "A ghost waits inside.",
    ])
    chat_story.settings.generation.player_agency = "retry"
    engine.start(chat_story)
    engine.act(chat_story, "do", "open it")
    turn = chat_story.turns[-1]
    assert turn.result == "The door opens."
    assert "raciocínio <think> removido" in turn.metrics["notes"] and "<think>" in turn.result_raw

    report = engine.retry(chat_story)
    assert report.retries == 1 and chat_story.turns[-1].result == "A ghost waits inside."
    assert backend.calls[2]["messages"] == backend.calls[1]["messages"] == backend.calls[3]["messages"]

    engine.edit_turn(chat_story, chat_story.turns[-1].id, result="A ghost floats inside.")
    built = engine.preview(chat_story)
    assert built.messages[-2] == {"role": "assistant", "content": "A ghost floats inside."}
    assert built.messages[-1] == {"role": "user", "content": "(Continue the story.)"}
    engine.undo(chat_story)
    assert engine.preview(chat_story).messages[-1]["content"] == "(Continue the story.)"


def test_raw_baseline_in_chat_mode(chat_story):
    engine, backend = chat_engine(["a door.\n> You go."])
    chat_story.settings.generation.raw_baseline = True
    engine.start(chat_story)
    assert backend.calls[0]["settings"].stop == []
    assert chat_story.turns[0].result == " a door." and chat_story.turns[0].baseline["text"] == "a door.\n> You go."


def test_backend_without_chat_gives_a_clear_error(chat_story):
    compat = OpenAICompatClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    engine = StoryEngine(compat, WordTokenizer())
    with pytest.raises(BackendError) as err:
        engine.start(chat_story)
    assert "Texto puro" in err.value.user_message and "/v1/completions" in err.value.user_message
    with pytest.raises(BackendError):
        StoryEngine(FakeBackend([" x."]), WordTokenizer()).start(chat_story)


def test_context_report_in_chat_mode(chat_story):
    engine, _ = chat_engine(["a door.", "It opens."])
    engine.start(chat_story)
    engine.act(chat_story, "do", "open it")
    data = engine.context_report(chat_story)
    assert data["prompt_mode"] == "chat"
    first = data["sections"][0]
    assert (first["kind"], first["label"], first["text"]) == ("system", "Instrução (system)", DEFAULT_SYSTEM_PROMPT)
    assert first["tokens"] == WordTokenizer().count(DEFAULT_SYSTEM_PROMPT) and first["included"]
    assert [s["kind"] for s in data["sections"]] == ["system", "context", "memory", "opening", "turn"]
    assert data["prompt_tokens"] == WordTokenizer().count(engine.preview(chat_story).prompt)

    chat_story.settings.prompt.mode = "raw"
    raw = engine.context_report(chat_story)
    assert raw["prompt_mode"] == "raw" and raw["sections"][0]["kind"] == "context"
    assert data["prompt_tokens"] > raw["prompt_tokens"] + first["tokens"] - 1


# -- backends --------------------------------------------------------------------------------


MESSAGES = [{"role": "user", "content": "(Start the story.)"},
            {"role": "assistant", "content": "You stand at the gate."},
            {"role": "user", "content": "> You knock."}]


def test_ollama_complete_chat_payload():
    seen = {}

    def handler(request):
        seen["url"], seen["body"] = str(request.url), json.loads(request.content)
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "The gate opens."},
                                         "prompt_eval_count": 80, "eval_count": 6, "eval_duration": 3_000_000_000,
                                         "done_reason": "stop"})

    settings = preset_settings("local_chat").inference
    result = OllamaClient(transport=httpx.MockTransport(handler)).complete_chat("Narrate.", MESSAGES, "qwen3.5:2b",
                                                                                settings, seed=11)
    body = seen["body"]
    assert seen["url"].endswith("/api/chat")
    assert body["messages"] == [{"role": "system", "content": "Narrate."}] + MESSAGES
    assert body["stream"] is False and body["think"] is False and body["keep_alive"] == "30m"
    assert "raw" not in body and "prompt" not in body
    assert body["options"] == {
        "temperature": 0.8, "top_p": 0.95, "top_k": 40, "repeat_penalty": 1.05, "repeat_last_n": 256,
        "num_ctx": 8192, "num_predict": 250, "stop": ["<|im_end|>", "<|eot_id|>", "<end_of_turn>"], "seed": 11,
    }
    assert result.text == "The gate opens." and result.prompt_tokens == 80 and result.generated_tokens == 6
    assert result.tokens_per_second == pytest.approx(2.0) and result.done_reason == "stop"


def test_ollama_complete_chat_retries_without_think_and_reports_errors():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "think" in body:
            return httpx.Response(400, json={"error": '"impish-3b" does not support thinking'})
        return httpx.Response(200, json={"message": {"content": "Ok."}, "eval_count": 1})

    result = OllamaClient(transport=httpx.MockTransport(handler)).complete_chat("s", MESSAGES, "impish-3b",
                                                                                InferenceSettings(), 3)
    assert result.text == "Ok." and len(bodies) == 2 and "think" not in bodies[1]
    assert bodies[1]["options"]["seed"] == 3

    missing = OllamaClient(transport=httpx.MockTransport(lambda r: httpx.Response(404, json={"error": "nope"})))
    with pytest.raises(ModelNotFound):
        missing.complete_chat("s", MESSAGES, "nope", InferenceSettings(), 1)


def test_openai_complete_chat_sends_structured_messages():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "It opens."}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 50, "completion_tokens": 3}})

    client = OpenAIChatClient("https://api.openai.com/v1", "k", transport=httpx.MockTransport(handler))
    result = client.complete_chat("Narrate.", MESSAGES, "gpt-test", preset_settings("api_chat").inference, 4)
    body = seen["body"]
    assert body["messages"] == [{"role": "system", "content": "Narrate."}] + MESSAGES
    # api_chat não manda stop (o ">" pararia dentro da tag <think>); o corte fica com process_output
    assert body["seed"] == 4 and "stop" not in body and body["temperature"] == 0.8
    assert body["max_completion_tokens"] == 1024
    assert result.text == "It opens." and result.generated_tokens == 3  # sem espaço extra: o engine decide


def test_anthropic_complete_chat_sends_structured_messages():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Rain."}], "stop_reason": "end_turn",
                                         "usage": {"input_tokens": 9, "output_tokens": 1}})

    client = AnthropicClient("sk-ant", transport=httpx.MockTransport(handler))
    result = client.complete_chat("Narrate.", MESSAGES, "claude-x", InferenceSettings(), 2)
    assert seen["body"]["system"] == "Narrate." and seen["body"]["messages"] == MESSAGES
    assert result.text == "Rain."


# -- presets, sugestões e saves antigos -----------------------------------------------------


def test_presets_prompt_modes_and_min_words():
    modes = {name: preset_settings(name).prompt.mode for name in PRESET_LABELS}
    assert modes == {"classic_2019": "raw", "modern_base": "raw", "local_chat": "chat", "wayfarer": "chat",
                     "api_chat": "chat", "qwen35_narrative": "chat"}
    words = {name: preset_settings(name).generation.min_words for name in PRESET_LABELS}
    assert words == {"classic_2019": 0, "modern_base": 25, "local_chat": 0, "wayfarer": 0, "api_chat": 0,
                     "qwen35_narrative": 0}
    assert PRESET_LABELS["local_chat"] == "Modelo de chat local (Ollama)"
    local = preset_settings("local_chat")
    inf, ctx = local.inference, local.context
    assert (inf.temperature, inf.top_p, inf.top_k, inf.repeat_penalty, inf.repeat_last_n) == (0.8, 0.95, 40, 1.05, 256)
    assert (inf.num_ctx, inf.num_predict) == (8192, 250)
    assert inf.stop == ["<|im_end|>", "<|eot_id|>", "<end_of_turn>"]
    assert (ctx.max_prompt_tokens, ctx.memory_turns, ctx.keep_opening_turns, ctx.tokenizer) == (7000, 30, -1, "approx")
    assert local.prompt.system_prompt.startswith("You're a masterful storyteller and gamemaster.")
    # o Classic 2019 continua igual ao de antes
    classic = preset_settings("classic_2019")
    assert classic.inference == InferenceSettings() and classic.generation.max_retries == 3


def test_suggest_preset_rules():
    cases = {
        ("aidungeon", "ollama"): "classic_2019",
        ("gpt2-xl", "ollama"): "classic_2019",
        ("wayfarer-2-12b:latest", "ollama"): "wayfarer",
        ("hf.co/LatitudeGames/Muse-12B-GGUF:Q4_K_M", "ollama"): "wayfarer",
        ("harbinger-24b", "ollama"): "wayfarer",
        ("hf.co/mradermacher/Qwen3-1.7B-Base-GGUF:Q8_0", "ollama"): "modern_base",
        ("qwen3.5:2b", "ollama"): "qwen35_narrative",
        ("Qwen3_5:2b", "ollama"): "qwen35_narrative",
        ("hf.co/example/Qwen3-5-2B-GGUF:Q4_K_M", "ollama"): "qwen35_narrative",
        ("qwen3.5-base", "ollama"): "modern_base",
        ("qwen3:0.6b", "ollama"): "local_chat",
        ("qwen3.5:2b", "openai_compat"): "modern_base",
        ("qwen3.5:2b", "openai"): "api_chat",
        ("qwen3.5:2b", "anthropic"): "api_chat",
        ("qwen3.5:2b", "9router"): "api_chat",
        ("llama3.2:3b-instruct", "ollama"): "local_chat",
        ("gpt-5", "openai"): "api_chat",
        ("claude-x", "anthropic"): "api_chat",
        ("cc/claude-sonnet", "9router"): "api_chat",
        ("qwen3:0.6b", "openai_compat"): "modern_base",  # /v1/completions não tem chat
        ("aidungeon", "openai_compat"): "classic_2019",
    }
    assert {k: suggest_preset(*k) for k in cases} == cases


@pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")
def test_js_suggest_preset_matches_python():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    start = source.index("function suggestPreset(")
    end = source.index("\n}\n", start) + 2
    cases = [["aidungeon", "ollama"], ["wayfarer-2-12b", "ollama"], ["Muse-12B", "ollama"], ["qwen3-1.7b-base", "ollama"],
             ["qwen3.5:2b", "ollama"], ["impish-3b", "ollama"], ["gpt-5", "openai"], ["x", "9router"],
             ["qwen3:0.6b", "openai_compat"], ["gpt2", "openai_compat"],
             ["Qwen3_5:2b", "ollama"], ["hf.co/example/Qwen3-5-2B-GGUF:Q4_K_M", "ollama"],
             ["qwen3.5-base", "ollama"], ["qwen3.5:2b", "openai_compat"],
             ["qwen3.5:2b", "openai"], ["qwen3.5:2b", "anthropic"], ["qwen3.5:2b", "9router"]]
    script = source[start:end] + f"\nconsole.log(JSON.stringify({json.dumps(cases)}.map(([m, b]) => suggestPreset(m, b))));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout
    assert json.loads(out) == [suggest_preset(m, b) for m, b in cases]


def test_old_saves_load_as_raw_without_min_words():
    old = {"preset": "wayfarer", "inference": {"temperature": 0.8}, "generation": {"max_retries": 3}}
    settings = StorySettings.from_dict(old)
    assert settings.prompt.mode == "raw" and settings.prompt.system_prompt == DEFAULT_SYSTEM_PROMPT
    assert settings.generation.min_words == 0 and settings.generation.max_extensions == 2
    story = Story.from_dict({"title": "Velha", "settings": old, "turns": []})
    assert story.settings.prompt.mode == "raw"


def test_new_story_with_chat_model_uses_local_chat(tokenizer):
    story = create_story("x", "Ctx.", "Open", model="qwen3:0.6b", preset=suggest_preset("qwen3:0.6b"))
    assert story.settings.preset == "local_chat" and story.settings.prompt.mode == "chat"


# -- servidor ---------------------------------------------------------------------------------


@pytest.fixture
def chat_app(tmp_path):
    backend = FakeChatBackend()
    app = create_app(AppConfig(saves_dir=tmp_path), backend=backend, tokenizer=WordTokenizer(),
                     storage=StorageManager(tmp_path), translation=FakeTranslator())
    return TestClient(app), backend


NEW = {"title": "Torre", "context": "You are Arthur, a wizard.", "opening": "You arrive at a tower and notice"}


def test_server_accepts_prompt_and_min_words_settings(chat_app):
    client, backend = chat_app
    backend.responses = [" a door."]
    story = client.post("/api/stories", json=NEW).json()["story"]  # aidungeon → Classic 2019, texto puro
    assert story["settings"]["prompt"]["mode"] == "raw" and "prompt" in backend.calls[0]

    patch = {"prompt": {"mode": "chat", "system_prompt": "Narrate briefly."},
             "generation": {"min_words": 12, "max_extensions": 3}}
    s = client.put(f"/api/stories/{story['id']}/settings", json=patch).json()["story"]["settings"]
    assert s["prompt"] == {"mode": "chat", "system_prompt": "Narrate briefly.", "language": "en"}
    assert s["generation"]["min_words"] == 12 and s["generation"]["max_extensions"] == 3

    backend.responses = ["The door opens wide and a cold draft rushes out of the dark hall."]
    data = client.post(f"/api/stories/{story['id']}/act", json={"mode": "do", "text": "open it"}).json()
    assert backend.calls[-1]["chat"] and backend.calls[-1]["system"].startswith("Narrate briefly.")
    assert data["report"]["prompt_mode"] == "chat" and data["report"]["prompt"].startswith("[system]\nNarrate briefly.")

    ctx = client.get(f"/api/stories/{story['id']}/context").json()
    assert ctx["prompt_mode"] == "chat" and ctx["sections"][0]["label"] == "Instrução (system)"
    preview = client.get(f"/api/stories/{story['id']}/preview").json()
    assert preview["messages"][-1] == {"role": "user", "content": "(Continue the story.)"}

    url = f"/api/stories/{story['id']}/settings"
    assert client.put(url, json={"prompt": {"mode": "json"}}).status_code == 422
    assert client.put(url, json={"prompt": {"system_prompt": "x" * 8001}}).status_code == 422  # limite: 8000
    assert client.put(url, json={"generation": {"min_words": -1}}).status_code == 422
    assert client.put(url, json={"generation": {"max_extensions": 11}}).status_code == 422


def test_applying_a_preset_switches_the_prompt_format_but_keeps_translation(chat_app):
    client, backend = chat_app
    backend.responses = [" a door."]
    story = client.post("/api/stories", json=NEW).json()["story"]
    url = f"/api/stories/{story['id']}/settings"
    client.put(url, json={"translation": {"enabled": True, "engine": "argos"}})
    s = client.put(url, json={"reset_to_preset": "local_chat"}).json()["story"]["settings"]
    assert s["preset"] == "local_chat" and s["prompt"]["mode"] == "chat" and s["translation"]["enabled"]
    s = client.put(url, json={"reset_to_preset": "classic_2019"}).json()["story"]["settings"]
    assert s["prompt"]["mode"] == "raw" and s["translation"]["enabled"]


@pytest.mark.parametrize("model,preset", [("qwen3:0.6b", "local_chat"), ("qwen3.5:2b", "qwen35_narrative")])
def test_new_story_with_chat_model_through_the_server(chat_app, model, preset):
    client, backend = chat_app
    backend.responses = ["a door."]
    data = client.post("/api/stories", json={**NEW, "model": model}).json()
    assert data["story"]["settings"]["preset"] == preset
    assert backend.calls[0]["chat"] and data["story"]["turns"][0]["result"] == " a door."
