"""Português direto: API, transições, edição e persistência sem usar tradutores reais."""

import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.server import create_app
from app.storage import StorageManager
from conftest import FakeBackend, FakeChatBackend, FakeTranslator, WordTokenizer


@pytest.fixture
def direct_app(tmp_path):
    backend = FakeChatBackend()
    translator = FakeTranslator()
    storage = StorageManager(tmp_path / "saves")
    app = create_app(AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"), backend=backend,
                     tokenizer=WordTokenizer(), storage=storage, translation=translator)
    return TestClient(app), backend, translator, storage


PT_NEW = {"title": "Portão", "context": "Você é uma viajante diante de uma torre.",
          "opening": "O portão está fechado.", "memory": "Você não tem a chave.",
          "model": "qwen3.5:2b", "language": "pt", "narration_language": "pt"}
EN_NEW = {"title": "Gate", "context": "You are a traveler outside a tower.",
          "opening": "The gate is shut.", "model": "qwen3.5:2b"}


def create(client, backend, body=PT_NEW, response="Um sino toca ao longe."):
    backend.responses = [response]
    out = client.post("/api/stories", json=body)
    assert out.status_code == 200, out.text
    assert out.json()["report"]["accepted"]
    return out.json()["story"]


def test_direct_portuguese_never_calls_translator_and_survives_export_import(direct_app):
    client, backend, translator, storage = direct_app
    story = create(client, backend)
    assert story["context"] == PT_NEW["context"] and story["sources"] == {}
    assert story["field_languages"] == {"context": "pt", "opening": "pt", "memory": "pt"}
    assert story["settings"]["prompt"]["language"] == "pt"
    assert story["turns"][0]["result_language"] == "pt" and translator.calls == []

    backend.responses = ["Uma luz surge na janela."]
    data = client.post(f"/api/stories/{story['id']}/act", json={"mode": "do", "text": "olho para a janela"}).json()
    last = data["story"]["turns"][-1]
    assert "olho para a janela" in last["action_formatted"] and "> You" not in last["action_formatted"]
    assert last["action_language"] == last["result_language"] == "pt" and translator.calls == []
    assert data["display"] is None

    exported = client.get(f"/api/stories/{story['id']}/export?format=json").json()
    imported = client.post("/api/stories/import", json=exported).json()["story"]
    assert imported["id"] != story["id"]
    assert imported["field_languages"] == story["field_languages"]
    assert storage.load(imported["id"]).turns[-1].result_language == "pt"


def test_english_to_direct_to_argos_preserves_native_portuguese(direct_app):
    client, backend, translator, _ = direct_app
    story = create(client, backend, EN_NEW, "A bell rings in the tower.")
    settings_url = f"/api/stories/{story['id']}/settings"
    out = client.put(settings_url, json={"prompt": {"language": "pt"}, "translation": {"enabled": False}})
    assert out.status_code == 200
    backend.responses = ["Uma sombra cruza a janela."]
    data = client.post(f"/api/stories/{story['id']}/act", json={"mode": "do", "text": "observo a torre"}).json()
    portuguese = data["story"]["turns"][-1]
    assert portuguese["result_language"] == "pt" and translator.calls == []

    data = client.put(settings_url, json={"prompt": {"language": "en"},
                                         "translation": {"enabled": True, "engine": "argos"}}).json()
    assert data["story"]["turns"][-1] == portuguese
    assert any(u["language"] == "pt" and u["pt"] == portuguese["result"] for u in data["display"])
    assert all(portuguese["result"] not in call[0] for call in translator.calls)
    assert all("observo a torre" not in call[0] for call in translator.calls)

    translator.calls.clear()
    backend.responses = ["The lantern goes dark."]
    data = client.post(f"/api/stories/{story['id']}/act", json={"mode": "do", "text": "aguardo"}).json()
    last = data["story"]["turns"][-1]
    assert last["action_language"] == last["result_language"] == "en"
    assert last["action_raw"] == "aguardo" and last["input_translation"] == "[en]aguardo"
    assert translator.calls[0][1:3] == ("pt", "en")
    assert all(portuguese["result"] not in call[0] for call in translator.calls)


def test_retry_keeps_action_language_and_changes_only_result_language(direct_app):
    client, backend, translator, _ = direct_app
    story = create(client, backend, EN_NEW, "A bell rings.")
    backend.responses = ["A guard watches from the wall."]
    original = client.post(f"/api/stories/{story['id']}/act", json={"mode": "do", "text": "watch the wall"}).json()["story"]["turns"][-1]
    client.put(f"/api/stories/{story['id']}/settings", json={"prompt": {"language": "pt"}})
    backend.responses = ["Uma bandeira se agita sobre a muralha."]
    last = client.post(f"/api/stories/{story['id']}/retry").json()["story"]["turns"][-1]
    assert last["action_formatted"] == original["action_formatted"]
    assert last["action_language"] == "en" and last["result_language"] == "pt"
    assert translator.calls == []


def test_native_portuguese_fields_and_turn_edits_skip_translation(direct_app):
    client, backend, translator, _ = direct_app
    story = create(client, backend)
    sid, tid = story["id"], story["turns"][0]["id"]
    client.put(f"/api/stories/{sid}/settings", json={"prompt": {"language": "en"},
                                                   "translation": {"enabled": True}})
    translator.calls.clear()
    data = client.patch(f"/api/stories/{sid}", json={"memory": "Você perdeu o mapa.",
                                                   "opening": "O portão continua fechado.", "language": "pt"}).json()
    assert data["story"]["memory"] == "Você perdeu o mapa."
    assert data["story"]["field_languages"]["opening"] == "pt"
    data = client.put(f"/api/stories/{sid}/turns/{tid}", json={"result_pt": "O sino fica em silêncio."}).json()
    assert data["story"]["turns"][0]["result"].strip() == "O sino fica em silêncio."
    assert data["story"]["turns"][0]["result_language"] == "pt" and translator.calls == []


def test_direct_edits_preserve_unchanged_english_and_tag_changed_fields(direct_app):
    client, backend, translator, _ = direct_app
    story = create(client, backend, EN_NEW, "A bell rings.")
    sid, tid = story["id"], story["turns"][0]["id"]
    client.put(f"/api/stories/{sid}/settings", json={"prompt": {"language": "pt"}})
    data = client.patch(f"/api/stories/{sid}", json={"context": story["context"], "memory": "Você perdeu o mapa.",
                                                   "language": "pt"}).json()
    assert data["story"]["field_languages"]["context"] == "en"
    assert data["story"]["field_languages"]["memory"] == "pt"
    data = client.put(f"/api/stories/{sid}/turns/{tid}", json={"result": "O sino fica em silêncio.",
                                                            "result_language": "pt"}).json()
    assert data["story"]["turns"][0]["result_language"] == "pt" and translator.calls == []


def test_canonical_opening_and_language_only_edit_bypass_translation(direct_app):
    client, backend, translator, _ = direct_app
    story = create(client, backend, {**EN_NEW, "memory": "No."}, "A bell rings.")
    sid = story["id"]
    client.put(f"/api/stories/{sid}/settings", json={"translation": {"enabled": True}})
    translator.calls.clear()

    data = client.patch(f"/api/stories/{sid}", json={"opening": "O portão está fechado.",
                                                   "language": "pt", "canonical": True}).json()
    assert data["story"]["opening"] == "O portão está fechado."
    assert data["story"]["field_languages"]["opening"] == "pt"
    assert all(call[1:3] == ("en", "pt") for call in translator.calls)
    assert all("O portão está fechado." not in call[0] for call in translator.calls)

    translator.calls.clear()
    data = client.patch(f"/api/stories/{sid}", json={"memory": "No.", "language": "pt", "canonical": True}).json()
    assert data["story"]["memory"] == "No."
    assert data["story"]["field_languages"]["memory"] == "pt" and translator.calls == []


def test_preset_keeps_direct_language_and_invalid_combinations_do_not_save(direct_app):
    client, backend, translator, storage = direct_app
    story = create(client, backend)
    url = f"/api/stories/{story['id']}/settings"
    data = client.put(url, json={"reset_to_preset": "local_chat"}).json()
    assert data["story"]["settings"]["prompt"]["language"] == "pt"
    for patch in ({"reset_to_preset": "classic_2019"}, {"translation": {"enabled": True}}):
        response = client.put(url, json=patch)
        assert response.status_code == 400 and "Português direto" in response.json()["error"]
        saved = storage.load(story["id"]).settings
        assert saved.prompt.language == "pt" and saved.prompt.mode == "chat" and not saved.translation.enabled
    assert client.put(url, json={"prompt": {"language": "fr"}}).status_code == 422
    assert translator.calls == []


@pytest.mark.parametrize("patch", [{"translate": True}, {"preset": "classic_2019"}])
def test_invalid_direct_new_story_fails_before_generation_or_translation(direct_app, patch):
    client, backend, translator, storage = direct_app
    response = client.post("/api/stories", json={**PT_NEW, **patch})
    assert response.status_code == 400 and "Português direto" in response.json()["error"]
    assert backend.calls == [] and translator.calls == [] and storage.list() == []


def test_direct_mode_rejects_backend_without_chat(tmp_path):
    backend = FakeBackend()
    translator = FakeTranslator()
    app = create_app(AppConfig(saves_dir=tmp_path), backend=backend, tokenizer=WordTokenizer(),
                     storage=StorageManager(tmp_path), translation=translator)
    response = TestClient(app).post("/api/stories", json=PT_NEW)
    assert response.status_code == 400 and "backend" in response.json()["error"]
    assert backend.calls == [] and translator.calls == []
