"""Painel Raciocínio: think em streaming no Ollama, limite de raciocínio e isolamento do contexto."""

import json
import random

import httpx
from fastapi.testclient import TestClient

from app.backends import OllamaClient
from app.backends.base import GenerationResult
from app.config import AppConfig, InferenceSettings
from app.engine import StoryEngine, create_story
from app.output_processor import extract_reasoning
from app.server import LiveFeed, create_app
from app.storage import StorageManager
from app.story import Story

from conftest import FakeChatBackend, WordTokenizer


def ndjson(*chunks):
    return "".join(json.dumps(c) + "\n" for c in chunks).encode()


def chunk(thinking="", content="", done=False, **extra):
    return {"message": {"role": "assistant", "thinking": thinking, "content": content}, "done": done, **extra}


def mock_ollama(*responses):
    """Cada requisição a /api/chat recebe a próxima resposta da lista: bytes (200) ou (status, texto)."""
    sent = []
    queue = list(responses)

    def handler(request):
        sent.append(json.loads(request.content))
        item = queue.pop(0)
        if isinstance(item, tuple):
            return httpx.Response(item[0], text=item[1])
        return httpx.Response(200, content=item)

    return OllamaClient("http://ollama", transport=httpx.MockTransport(handler)), sent


def think_settings(**kw):
    return InferenceSettings(num_ctx=8192, num_predict=150, stop=[], think=True, think_budget=kw.pop("budget", 1024), **kw)


# -- backend Ollama -----------------------------------------------------------------


def test_think_streams_reasoning_separately_from_narration():
    client, sent = mock_ollama(ndjson(
        chunk(thinking="The guard "), chunk(thinking="should answer."),
        chunk(content='"A raid," '), chunk(content="he says."),
        chunk(done=True, done_reason="stop", prompt_eval_count=300, eval_count=40, eval_duration=4_000_000_000),
    ))
    events = []
    result = client.complete_chat("sys", [{"role": "user", "content": "> You ask."}], "qwen3:4b", think_settings(), 1,
                                  on_stream=lambda kind, text: events.append((kind, text)))
    assert result.text == '"A raid," he says.'
    assert result.reasoning == "The guard should answer."
    assert result.prompt_tokens == 300 and result.done_reason == "stop"
    assert sent[0]["think"] is True and sent[0]["stream"] is True
    assert sent[0]["options"]["num_predict"] == 150 + 1024  # raciocínio + narração no mesmo num_predict
    assert [k for k, _ in events] == ["thinking", "thinking", "content", "content"]


def test_reasoning_over_budget_falls_back_to_direct_narration():
    long_thinking = [chunk(thinking=f"t{i} ") for i in range(20)]
    client, sent = mock_ollama(
        ndjson(*long_thinking, chunk(done=True)),
        ndjson(chunk(content="The gate opens."), chunk(done=True, done_reason="stop", prompt_eval_count=200)),
    )
    events = []
    result = client.complete_chat("sys", [{"role": "user", "content": "x"}], "qwen3:4b", think_settings(budget=5), 1,
                                  on_stream=lambda kind, text: events.append(kind))
    assert result.text == "The gate opens."
    assert result.reasoning.startswith("t0 t1 t2 t3 t4 t5") and "passou de 5 tokens" in result.reasoning
    assert sent[1]["think"] is False and sent[1]["options"]["num_predict"] == 150
    assert "note" in events


def test_model_without_thinking_narrates_directly():
    client, sent = mock_ollama(
        (400, '{"error":"\\"llama3\\" does not support thinking"}'),
        ndjson(chunk(content="Rain falls."), chunk(done=True, done_reason="stop")),
    )
    result = client.complete_chat("sys", [{"role": "user", "content": "x"}], "llama3", think_settings(), 1)
    assert result.text == "Rain falls." and "não tem raciocínio" in result.reasoning
    assert "think" not in sent[1]


def test_only_thinking_without_narration_falls_back():
    client, sent = mock_ollama(
        ndjson(chunk(thinking="hmm"), chunk(done=True, done_reason="length")),
        ndjson(chunk(content="A crow calls."), chunk(done=True, done_reason="stop")),
    )
    result = client.complete_chat("sys", [{"role": "user", "content": "x"}], "qwen3:4b", think_settings(), 1)
    assert result.text == "A crow calls." and result.reasoning.startswith("hmm")
    assert sent[1]["think"] is False


def test_narration_after_thinking_is_capped_at_num_predict():
    client, _ = mock_ollama(ndjson(chunk(thinking="ok"), *[chunk(content=f"w{i} ") for i in range(10)], chunk(done=True)))
    settings = InferenceSettings(num_ctx=8192, num_predict=3, stop=[], think=True, think_budget=100)
    result = client.complete_chat("sys", [{"role": "user", "content": "x"}], "qwen3:4b", settings, 1)
    assert result.text == "w0 w1 w2 " and result.done_reason == "length"


def test_think_off_without_listener_keeps_single_request():
    client, sent = mock_ollama(json.dumps({"message": {"content": "Hi."}, "done": True}).encode())
    result = client.complete_chat("sys", [{"role": "user", "content": "x"}], "qwen3:4b",
                                  InferenceSettings(num_ctx=8192, num_predict=150, stop=[]), 1)
    assert result.text == "Hi." and sent[0]["stream"] is False and sent[0]["think"] is False


def test_capped_narration_still_reads_the_prompt_count():
    client, _ = mock_ollama(ndjson(chunk(thinking="ok"), *[chunk(content=f"w{i} ") for i in range(6)],
                                   chunk(done=True, done_reason="length", prompt_eval_count=321, eval_count=9)))
    settings = InferenceSettings(num_ctx=8192, num_predict=3, stop=[], think=True, think_budget=100)
    result = client.complete_chat("sys", [{"role": "user", "content": "x"}], "qwen3:4b", settings, 1)
    assert result.text == "w0 w1 w2 " and result.prompt_tokens == 321 and result.done_reason == "length"


# -- motor --------------------------------------------------------------------------


def test_context_reserves_the_reasoning_budget():
    backend = ThinkingChatBackend([])
    engine = StoryEngine(backend, WordTokenizer(), rng=random.Random(1))
    story = create_story(title="T", context="Ctx.", opening="You see", model="qwen3:4b", preset="local_chat")
    inference, ctx = story.settings.inference, story.settings.context
    plain = engine.preview(story).budget
    assert plain == min(ctx.max_prompt_tokens, inference.num_ctx - inference.num_predict)
    inference.think = True
    assert engine.preview(story).budget == min(
        ctx.max_prompt_tokens, inference.num_ctx - inference.num_predict - inference.think_budget)
    assert engine.preview(story).budget < plain
    # backend sem streaming (sem raciocínio) não reserva nada
    other = StoryEngine(FakeChatBackend([]), WordTokenizer(), rng=random.Random(1))
    assert other.preview(story).budget == plain


class ThinkingChatBackend(FakeChatBackend):
    """Responde com raciocínio separado e transmite os pedaços quando pedem."""

    supports_stream = True

    def complete_chat(self, system, messages, model, settings, seed, on_stream=None):
        self.calls.append({"system": system, "messages": [dict(m) for m in messages], "settings": settings})
        text = self.responses.pop(0)
        reasoning = f"secret plan {len(self.calls)}"
        if on_stream:
            on_stream("thinking", reasoning)
            on_stream("content", text)
        return GenerationResult(text=text, prompt_tokens=200, generated_tokens=7, duration_s=0.1,
                                eval_duration_s=0.05, done_reason="stop", reasoning=reasoning)


def test_reasoning_is_saved_but_never_enters_the_context():
    backend = ThinkingChatBackend([" The tower door creaks open.", " A cold wind answers."])
    engine = StoryEngine(backend, WordTokenizer(), rng=random.Random(1))
    events = []
    engine.stream_listener = events.append
    story = create_story(title="T", context="You are a wizard.", opening="You arrive and notice",
                         model="qwen3:4b", preset="local_chat")
    engine.start(story)
    assert story.turns[0].reasoning == "secret plan 1"
    report = engine.act(story, "do", "open the door")
    assert report.attempts[0].reasoning == "secret plan 2"
    # o raciocínio do turno anterior não aparece em nenhuma mensagem enviada
    sent = json.dumps(backend.calls[1]["messages"]) + backend.calls[1]["system"]
    assert "secret plan" not in sent
    assert "secret plan" not in engine.preview(story).prompt
    assert {"type": "attempt", "label": "tentativa 1"} in events
    assert {"type": "thinking", "text": "secret plan 2"} in events


def test_inline_think_tags_become_reasoning():
    assert extract_reasoning("<think>\nplan A\n</think>\n\nThe door opens.") == "plan A"
    assert extract_reasoning("No reasoning here.") == ""
    backend = FakeChatBackend(["<think>check the guard</think> The guard nods."])
    engine = StoryEngine(backend, WordTokenizer(), rng=random.Random(1))
    story = create_story(title="T", context="Ctx.", opening="You see", model="qwen3:4b", preset="local_chat")
    engine.start(story)
    assert story.turns[0].reasoning == "check the guard"
    assert "check the guard" not in story.turns[0].result


def test_old_turn_without_reasoning_loads():
    data = create_story(title="T", context="C", opening="O").to_dict()
    data["turns"] = [{"mode": "do", "action_raw": "x", "action_formatted": "\n> You x.\n", "result_raw": "",
                      "result": "Ok."}]
    assert Story.from_dict(data).turns[0].reasoning == ""


# -- servidor -----------------------------------------------------------------------


def test_live_feed_groups_events_by_attempt():
    live = LiveFeed()
    live.begin("s1", think=True)
    for event in ({"type": "attempt", "label": "tentativa 1"}, {"type": "thinking", "text": "a"},
                  {"type": "thinking", "text": "b"}, {"type": "content", "text": "Hi."},
                  {"type": "attempt", "label": "tentativa 2"}, {"type": "note", "text": "limite"}):
        live.event(event)
    snap = live.snapshot()
    assert snap["active"] and snap["story_id"] == "s1"
    assert snap["attempts"][0] == {"label": "tentativa 1", "thinking": "ab", "content": "Hi.", "note": ""}
    assert snap["attempts"][1]["note"] == "limite"
    live.end()
    assert not live.snapshot()["active"] and live.snapshot()["version"] > snap["version"]


def test_live_endpoint_and_think_setting(tmp_path):
    backend = ThinkingChatBackend([" The door opens."])
    app = create_app(AppConfig(saves_dir=tmp_path / "s", data_dir=tmp_path / "d"), backend=backend,
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "s"))
    client = TestClient(app)
    data = client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see",
                                             "model": "qwen3:4b", "preset": "local_chat"}).json()
    story = data["story"]
    assert story["turns"][0]["reasoning"] == "secret plan 1"
    live = client.get("/api/live").json()
    assert live["story_id"] == story["id"] and not live["active"]
    assert live["attempts"][0]["thinking"] == "secret plan 1"
    assert client.get(f"/api/live?v={live['version']}").json() == {"version": live["version"], "unchanged": True}

    updated = client.put(f"/api/stories/{story['id']}/settings",
                         json={"inference": {"think": True, "think_budget": 512}}).json()["story"]
    assert updated["settings"]["inference"]["think"] is True
    assert updated["settings"]["inference"]["think_budget"] == 512
    assert client.put(f"/api/stories/{story['id']}/settings",
                      json={"inference": {"think_budget": 2}}).status_code == 422
    too_big = client.put(f"/api/stories/{story['id']}/settings", json={"inference": {"think_budget": 8000}})
    assert too_big.status_code == 400 and "raciocínio" in too_big.json()["error"]


def test_retry_after_ollama_restart_resets_the_live_panel(tmp_path):
    from app.backends import BackendUnavailable

    class Flaky(ThinkingChatBackend):
        failed = False

        def complete_chat(self, *args, **kwargs):
            if not Flaky.failed:
                Flaky.failed = True
                raise BackendUnavailable("fora do ar")
            return super().complete_chat(*args, **kwargs)

    class Manager:
        def ensure_running(self):
            return "system"

    app = create_app(AppConfig(saves_dir=tmp_path / "s", data_dir=tmp_path / "d"), backend=Flaky([" The door opens."]),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "s"), ollama_manager=Manager())
    client = TestClient(app)
    client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see", "model": "qwen3:4b",
                                      "preset": "local_chat"})
    attempts = client.get("/api/live").json()["attempts"]
    assert [a["label"] for a in attempts] == ["tentativa 1"] and attempts[0]["thinking"]


def test_player_speech_with_question_or_capital_is_caught():
    from app.output_processor import apply_player_agency

    action = '\n> You look around.\n'
    for text in ('"Who goes there?" you ask the guard.', '"Hi!" you shout.', '"Hi." You say.'):
        assert apply_player_agency(text, action, "retry")[2], text
    # NPC continua livre para perguntar e exclamar
    for text in ('"Who goes there?" the guard asks.', '"Halt!" The guard raises his spear.'):
        assert apply_player_agency(text, action, "retry")[2] is None, text


def test_raw_mode_streams_narration():
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        body = "".join(json.dumps(c) + "\n" for c in (
            {"response": " a rusty", "done": False}, {"response": " door.", "done": False},
            {"response": "", "done": True, "done_reason": "stop", "prompt_eval_count": 50, "eval_count": 4}))
        return httpx.Response(200, content=body.encode())

    client = OllamaClient("http://ollama", transport=httpx.MockTransport(handler))
    pieces = []
    result = client.complete("You see", "aidungeon", InferenceSettings(), 1, on_stream=lambda k, t: pieces.append((k, t)))
    assert result.text == " a rusty door." and result.prompt_tokens == 50 and result.done_reason == "stop"
    assert pieces == [("content", " a rusty"), ("content", " door.")]
    assert sent[0]["stream"] is True and sent[0]["raw"] is True


def test_engine_announces_the_action_for_the_live_story():
    backend = ThinkingChatBackend([" The tower door creaks open.", " A cold wind answers.", " Rain falls."])
    engine = StoryEngine(backend, WordTokenizer(), rng=random.Random(1))
    events = []
    engine.stream_listener = events.append
    story = create_story(title="T", context="You are a wizard.", opening="You arrive and notice",
                         model="qwen3:4b", preset="local_chat")
    engine.start(story)
    engine.act(story, "do", "open the door")
    engine.retry(story)
    actions = [e for e in events if e["type"] == "action"]
    assert actions[0] == {"type": "action", "mode": "start", "text": "", "replace": False}
    assert actions[1]["mode"] == "do" and actions[1]["text"].strip() == "> You open the door." and not actions[1]["replace"]
    assert actions[2]["mode"] == "do" and actions[2]["replace"] is True


def test_live_feed_keeps_the_action():
    live = LiveFeed()
    live.begin("s1", think=False)
    live.event({"type": "action", "mode": "say", "text": '\n> You say "Hi."\n', "replace": False})
    live.event({"type": "attempt", "label": "tentativa 1"})
    live.event({"type": "content", "text": "The guard nods."})
    snap = live.snapshot()
    assert snap["action"] == {"mode": "say", "text": '\n> You say "Hi."\n', "replace": False}
    assert snap["attempts"][0]["content"] == "The guard nods."
    live.begin("s1", think=False)
    assert live.snapshot()["action"] is None


def test_passage_key_uses_javascript_trim():
    from app.translation import passage_key

    # \x85 e \x1f não são cortados pelo trim() do JS; ﻿ é
    assert passage_key("Hi.\x85") != passage_key("Hi.")
    assert passage_key("﻿Hi.") == passage_key("Hi.")
