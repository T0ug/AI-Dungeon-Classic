"""Provedores de API (OpenAI, Claude, 9router), chaves e tradução PT↔EN."""

import json
import os
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import secret_store
from app.backends import AnthropicClient, BackendError, OllamaClient, OpenAIChatClient
from app.backends.chat import _refused_param
from app.config import AppConfig, InferenceSettings, TranslationSettings, suggest_preset
from app.providers import ProviderStore
from app.server import create_app
from app.storage import StorageManager
from app.story import Turn
from app.translation import ArgosLibrary, ArgosTranslator, build_display, fill_translations, units
from app.translation.service import LLMTranslator, TranslationService
from app.translation.text import keep_fragment, translate_preserving_layout
from conftest import FakeBackend, FakeTranslator, WordTokenizer

# -- chaves --------------------------------------------------------------------


def test_secret_roundtrip_and_hint():
    stored = secret_store.encrypt("sk-test-123456789")
    assert "sk-test" not in stored
    assert secret_store.decrypt(stored) == "sk-test-123456789"
    assert secret_store.encrypt("") == "" and secret_store.decrypt("") == ""
    assert secret_store.hint("sk-test-123456789") == "sk-…6789"


def test_provider_store(tmp_path, monkeypatch):
    path = tmp_path / "providers.json"
    store = ProviderStore(path)
    store.update("openai", api_key="sk-abc-0000-1111")
    assert "sk-abc" not in path.read_text()  # gravado criptografado
    public = {p["id"]: p for p in ProviderStore(path).public()}
    assert public["openai"]["has_key"] and public["openai"]["key_hint"] == "sk-…1111"
    assert "api_key" not in public["openai"]
    assert public["9router"]["base_url"] == "http://localhost:20128/v1"

    store.update("openai", api_key="")
    assert ProviderStore(path).api_key("openai") == ("", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    assert ProviderStore(path).api_key("anthropic") == ("sk-ant-env", "ambiente")
    with pytest.raises(ValueError):
        store.update("9router", base_url="localhost:20128")
    store.update("9router", base_url="http://127.0.0.1:20129/v1/")
    assert ProviderStore(path).base_url("9router") == "http://127.0.0.1:20129/v1"


# -- OpenAI / 9router ----------------------------------------------------------


def openai_reply(text="The door opens.", **extra):
    body = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 6}}
    body.update(extra)
    return httpx.Response(200, json=body)


def test_openai_story_request():
    seen = {}

    def handler(request):
        seen["url"], seen["auth"] = str(request.url), request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return openai_reply()

    client = OpenAIChatClient("https://api.openai.com/v1", "sk-x", transport=httpx.MockTransport(handler))
    result = client.complete("You stand at the gate.\n> You knock.\n", "gpt-test", InferenceSettings(num_predict=100), seed=5)
    body = seen["body"]
    assert seen["url"] == "https://api.openai.com/v1/chat/completions" and seen["auth"] == "Bearer sk-x"
    assert body["messages"][0]["role"] == "system" and "narrator" in body["messages"][0]["content"]
    assert body["messages"][1] == {"role": "user", "content": "You stand at the gate.\n> You knock.\n"}
    assert body["max_completion_tokens"] == 1024 and "max_tokens" not in body
    assert body["temperature"] == 0.4 and body["stop"] == [">", "<|endoftext|>"] and body["seed"] == 5
    assert result.text == "The door opens." and result.generated_tokens == 6 and result.prompt_tokens == 40


def test_openai_drops_refused_parameters():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "temperature" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported value: 'temperature' does not support 0.4 with this model. Only the default (1) value is supported."}})
        if "stop" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'stop' is not supported with this model."}})
        return openai_reply("It works.")

    client = OpenAIChatClient("https://api.openai.com/v1", "k", transport=httpx.MockTransport(handler))
    assert client.complete("x\n", "o-model", InferenceSettings(), 1).text == "It works."
    assert len(bodies) == 3
    client.complete("x\n", "o-model", InferenceSettings(), 1)  # lembra o que tirou
    assert len(bodies) == 4 and "temperature" not in bodies[-1] and "stop" not in bodies[-1]


def test_refused_param_detection():
    assert _refused_param("Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead.") == "max_tokens"
    assert _refused_param("`temperature` and `top_p` cannot both be specified for this model.") == "temperature"
    assert _refused_param("model not found") is None


def test_ninerouter_is_openai_compatible_without_key():
    seen = {}

    def handler(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "cc/claude-sonnet"}, {"id": "gpt-mini"}]})
        seen["body"], seen["auth"] = json.loads(request.content), request.headers.get("authorization")
        return openai_reply("Done.")

    client = OpenAIChatClient("http://localhost:20128/v1", "", name="9router", label="9router",
                              require_key=False, transport=httpx.MockTransport(handler))
    assert client.configured()
    assert client.list_models() == ["cc/claude-sonnet", "gpt-mini"]
    client.complete("x", "cc/claude-sonnet", InferenceSettings(), 1)
    assert "max_tokens" in seen["body"] and "max_completion_tokens" not in seen["body"]
    assert seen["auth"] is None


def test_openai_filters_non_chat_models_and_needs_key():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": i} for i in
                                                  ("gpt-5", "text-embedding-3-small", "whisper-1", "o4-mini", "dall-e-3")]})

    assert OpenAIChatClient("https://api.openai.com/v1", "k", transport=httpx.MockTransport(handler)).list_models() == ["gpt-5", "o4-mini"]
    no_key = OpenAIChatClient("https://api.openai.com/v1", "")
    with pytest.raises(BackendError):
        no_key.complete("x", "gpt-5", InferenceSettings(), 1)
    assert not no_key.status("gpt-5").reachable


def test_chat_continuation_gets_leading_space():
    client = OpenAIChatClient("https://api.openai.com/v1", "k", transport=httpx.MockTransport(lambda r: openai_reply("a rusty door.")))
    assert client.complete("As you approach, you notice", "m", InferenceSettings(), 1).text == " a rusty door."
    assert client.complete("You knock.\n", "m", InferenceSettings(), 1).text == "a rusty door."


def test_errors_are_readable():
    client = OpenAIChatClient("https://api.openai.com/v1", "bad", transport=httpx.MockTransport(
        lambda r: httpx.Response(401, json={"error": {"message": "Incorrect API key"}})))
    with pytest.raises(BackendError) as err:
        client.complete("x", "m", InferenceSettings(), 1)
    assert "chave" in err.value.user_message


# -- Claude ---------------------------------------------------------------------


def test_anthropic_request_and_models():
    seen = {}

    def handler(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "claude-x-1", "display_name": "Claude X"}]})
        seen["headers"], seen["body"] = request.headers, json.loads(request.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "A storm rolls in."}],
                                         "stop_reason": "end_turn", "usage": {"input_tokens": 30, "output_tokens": 5}})

    client = AnthropicClient("sk-ant", transport=httpx.MockTransport(handler))
    result = client.complete("Story.\n> You wait.\n", "claude-x-1", InferenceSettings(temperature=1.6), 9)
    body = seen["body"]
    assert seen["headers"]["x-api-key"] == "sk-ant" and seen["headers"]["anthropic-version"] == "2023-06-01"
    assert "narrator" in body["system"] and body["messages"] == [{"role": "user", "content": "Story.\n> You wait.\n"}]
    assert body["temperature"] == 1.0 and body["stop_sequences"] == [">", "<|endoftext|>"] and "seed" not in body
    assert result.text == "A storm rolls in." and result.generated_tokens == 5
    assert client.list_models_labeled() == [{"id": "claude-x-1", "label": "Claude X"}]
    assert client.chat("Translate.", "Olá", "claude-x-1") == "A storm rolls in."


# -- Ollama como tradutor ------------------------------------------------------------


def test_ollama_chat_disables_thinking_and_retries_without_it():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "think" in body:
            return httpx.Response(400, json={"error": "think value is not supported for this model"})
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "Olá, mundo."}})

    client = OllamaClient(transport=httpx.MockTransport(handler))
    assert client.chat("sys", "Hello, world.", "qwen3:1.7b") == "Olá, mundo."
    assert bodies[0]["think"] is False and "think" not in bodies[1]


# -- tradução: texto e blocos ----------------------------------------------------------


def test_keep_fragment_and_layout():
    assert keep_fragment("e você nota", "and you notice.") == "and you notice"
    assert keep_fragment("Fim.", "End.") == "End."
    out = translate_preserving_layout(" A b. C d.\nE f.", lambda sents: [s.upper() for s in sents])
    assert out == " A B. C D.\nE F."


def make_turn(mode, action, result, tid):
    return Turn(mode=mode, action_raw="", action_formatted=action, result_raw="", result=result, id=tid)


def test_display_units_group_like_the_screen(story):
    story.turns = [
        make_turn("start", "", " a door.", "t0"),
        make_turn("do", "\n> You open it.\n", "It creaks.", "t1"),
        make_turn("continue", "", " A bat flies out.", "t2"),
        make_turn("story", "\nA dragon lands.", " It roars.", "t3"),
    ]
    got = [(u["kind"], u["turn_ids"], u["en"]) for u in units(story)]
    assert got == [
        ("narr", ["opening", "t0"], story.opening + " a door."),
        ("act", ["t1"], "> You open it."),
        ("narr", ["t1", "t2"], "It creaks. A bat flies out."),
        ("narr", ["t3"], "A dragon lands. It roars."),
    ]


def test_fill_translations_caches_and_prunes(story):
    story.turns = [make_turn("start", "", " a door.", "t0"), make_turn("do", "\n> You open it.\n", "It creaks.", "t1")]
    calls = []

    def fake(text):
        calls.append(text)
        return f"PT({text})"

    assert fill_translations(story, fake) == 3
    display = build_display(story)
    assert display[1]["pt"] == "> PT(You open it.)"  # o marcador fica fora da tradução
    assert fill_translations(story, fake) == 0  # tudo em cache
    story.turns.append(make_turn("continue", "", " It is dark.", "t2"))
    assert fill_translations(story, fake) == 1  # só o parágrafo que mudou
    assert len(story.translations) == 3  # a tradução antiga do parágrafo saiu


def test_llm_translator_uses_chat_backend():
    class Chat:
        def chat(self, system, user, model, temperature=0.2, max_tokens=2048):
            assert "Brazilian Portuguese" in system and model == "m1"
            return '"Você abre a porta."'

    tr = LLMTranslator({"x": Chat(), "compat": object()})
    assert tr.translate(" You open the door.", "en", "pt", "x", "m1") == " Você abre a porta."
    with pytest.raises(ValueError):
        tr.translate("x", "en", "pt", "compat", "m1")
    with pytest.raises(ValueError):
        tr.translate("x", "en", "pt", "x", "")


def test_argos_library_installs_package_archive(tmp_path):
    archive = tmp_path / "translate-pb_en-1_9.argosmodel"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("translate-pb_en-1_9/model/model.bin", b"bin")
        zf.writestr("translate-pb_en-1_9/model/config.json", "{}")
        zf.writestr("translate-pb_en-1_9/sentencepiece.model", b"sp")
        zf.writestr("translate-pb_en-1_9/stanza/tokenize.pt", b"skip")
    downloads = tmp_path / "lib" / "_downloads"
    downloads.mkdir(parents=True)
    os.replace(archive, downloads / archive.name)
    lib = ArgosLibrary(tmp_path / "lib")  # adota o pacote já baixado
    assert lib.installed("pt>en") and not lib.installed("en>pt")
    assert not (tmp_path / "lib" / "pb_en" / "stanza").exists()
    assert not (downloads / archive.name).exists()
    with pytest.raises(ValueError):
        ArgosTranslator(lib).translate("hello", "en", "pt")  # en>pt não baixado
    lib.remove()
    assert not lib.installed("pt>en")


REAL_TRANSLATORS = Path(os.environ.get("APPDATA", "")) / "AI Dungeon Classic" / "translators"


@pytest.mark.skipif(not (REAL_TRANSLATORS / "pb_en" / "model" / "model.bin").is_file(), reason="tradutores não baixados")
def test_real_argos_translation():
    tr = ArgosTranslator(ArgosLibrary(REAL_TRANSLATORS))
    assert tr.translate("abro a porta devagar", "pt", "en").lower().startswith("i open the door")
    assert tr.translate("Você entra na taverna e vê", "pt", "en").endswith("see")
    assert "porta" in tr.translate("The door opens.", "en", "pt").lower()


def test_suggest_preset_for_chat_backends():
    assert suggest_preset("gpt-5", "openai") == "api_chat"
    assert suggest_preset("claude-x", "anthropic") == "api_chat"
    assert suggest_preset("aidungeon", "ollama") == "classic_2019"
    assert suggest_preset("wayfarer-2-12b:latest", "ollama") == "wayfarer"
    assert suggest_preset("impish-3b", "ollama") == "local_chat"


# -- servidor: provedores e tradução de ponta a ponta -------------------------------


@pytest.fixture
def translated_app(tmp_path):
    backend = FakeBackend([" a door.", "The door creaks open.", "It is dark inside."])
    translator = FakeTranslator()
    app = create_app(AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"), backend=backend,
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "saves"), translation=translator)
    return TestClient(app), backend, translator


def test_play_in_portuguese(translated_app):
    client, backend, translator = translated_app
    body = {"title": "Torre", "context": "Você é um mago.", "opening": "Você chega à torre e nota",
            "language": "pt", "translate": True}
    data = client.post("/api/stories", json=body).json()
    story = data["story"]
    assert story["context"] == "[en]Você é um mago." and story["sources"]["context"] == "Você é um mago."
    assert backend.calls[0]["prompt"].startswith("[en]Você é um mago.")
    assert data["display"][0]["pt"].startswith("[pt]")

    data = client.post(f"/api/stories/{story['id']}/act", json={"mode": "do", "text": "abro a porta"}).json()
    last = data["story"]["turns"][-1]
    assert last["action_raw"] == "abro a porta" and last["input_translation"] == "[en]abro a porta"
    assert backend.calls[-1]["prompt"].endswith("\n> You [en]abro a porta.\n")
    kinds = [(u["kind"], u["pt"]) for u in data["display"]]
    assert kinds[1] == ("act", "> [pt]You [en]abro a porta.")
    assert all(pt for _, pt in kinds)

    # continuar não traduz entrada nenhuma
    calls = len(translator.calls)
    data = client.post(f"/api/stories/{story['id']}/act", json={"mode": "continue"}).json()
    assert all(c[1:3] == ("en", "pt") for c in translator.calls[calls:])

    turn_id = data["story"]["turns"][1]["id"]
    data = client.put(f"/api/stories/{story['id']}/turns/{turn_id}", json={"result_pt": "A porta range."}).json()
    assert data["story"]["turns"][1]["result"] == "[en]A porta range."

    assert client.post("/api/translate", json={"text": "Hello", "src": "en", "tgt": "pt",
                                               "story_id": story["id"]}).json() == {"text": "[pt]Hello"}


def test_turning_translation_on_translates_history(translated_app):
    client, _, _ = translated_app
    story = client.post("/api/stories", json={"title": "T", "context": "You are a knight.",
                                              "opening": "You see"}).json()["story"]
    assert client.get(f"/api/stories/{story['id']}").json()["display"] is None
    data = client.put(f"/api/stories/{story['id']}/settings",
                      json={"translation": {"enabled": True, "engine": "argos"}}).json()
    assert data["story"]["settings"]["translation"]["enabled"] is True
    assert data["display"] and all(u["pt"] for u in data["display"])
    # aplicar outro preset não desliga a tradução
    data = client.put(f"/api/stories/{story['id']}/settings", json={"reset_to_preset": "api_chat"}).json()
    assert data["story"]["settings"]["translation"]["enabled"] is True
    assert data["story"]["settings"]["preset"] == "api_chat"


def test_translation_failure_is_a_warning_not_a_lost_turn(tmp_path):
    class Broken(FakeTranslator):
        def translate(self, text, src, tgt, settings):
            raise ValueError("tradutor quebrado")

    app = create_app(AppConfig(saves_dir=tmp_path, data_dir=tmp_path / "d"), backend=FakeBackend([" a door."]),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path), translation=Broken())
    client = TestClient(app)
    data = client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see",
                                             "translate": True}).json()
    assert data["story"]["turns"][0]["result"] == " a door."
    assert "Tradução" in data["error"]
    # mas a ação em português não é enviada sem tradução
    res = client.post(f"/api/stories/{data['story']['id']}/act", json={"mode": "do", "text": "abro"})
    assert res.status_code == 400


def test_restarts_ollama_when_it_disappears(tmp_path):
    from app.backends import BackendUnavailable

    class FlakyBackend(FakeBackend):
        def complete(self, prompt, model, settings, seed):
            if not self.calls:
                self.calls.append("caiu")
                raise BackendUnavailable("Ollama fechado")
            return super().complete(prompt, model, settings, seed)

    class Manager:
        started = 0

        def ensure_running(self):
            Manager.started += 1
            return "bundled"

        def info(self):
            return {"mode": "bundled"}

    app = create_app(AppConfig(saves_dir=tmp_path, data_dir=tmp_path / "d"), backend=FlakyBackend([" a door."]),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path), ollama_manager=Manager())
    data = TestClient(app).post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see"}).json()
    assert data["story"]["turns"][0]["result"] == " a door." and Manager.started == 1


def test_provider_endpoints_never_return_keys(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "gpt-5"}]})

    backends = {"ollama": FakeBackend(),
                "openai": OpenAIChatClient("https://api.openai.com/v1", "sk-1", transport=httpx.MockTransport(handler))}
    app = create_app(AppConfig(saves_dir=tmp_path, data_dir=tmp_path / "d"), backends=backends,
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path))
    client = TestClient(app)
    test = client.post("/api/providers/openai/test").json()
    assert test == {"ok": True, "count": 1, "sample": ["gpt-5"], "error": None}

    listing = client.put("/api/providers/anthropic", json={"api_key": "sk-ant-secret-9999"}).json()
    assert "sk-ant-secret" not in json.dumps(listing)
    anthropic = next(p for p in listing if p["id"] == "anthropic")
    assert anthropic["has_key"] and anthropic["key_hint"] == "sk-…9999"
    assert app.state.backends["anthropic"].configured()
    described = {b["id"]: b for b in client.get("/api/backends").json()["backends"]}
    assert described["openai"]["kind"] == "chat" and described["openai"]["models"] == ["gpt-5"]
    assert client.put("/api/providers/nope", json={}).status_code == 404
