import pytest
from fastapi.testclient import TestClient

from app.backends.base import BackendUnavailable
from app.config import AppConfig
from app.server import create_app
from app.storage import StorageManager
from conftest import FakeBackend, WordTokenizer

NEW = {
    "title": "Torre",
    "context": "You are Arthur, a wizard.",
    "opening": "You arrive at a tower and notice",
}


@pytest.fixture
def setup(tmp_path):
    backend = FakeBackend()
    storage = StorageManager(tmp_path)
    app = create_app(AppConfig(saves_dir=tmp_path), backend=backend, tokenizer=WordTokenizer(), storage=storage)
    return TestClient(app), backend, app


def test_full_turn_cycle(setup):
    client, backend, _ = setup
    backend.responses = [" a door.", "The door opens.", "A ghost appears."]
    data = client.post("/api/stories", json=NEW).json()
    story_id = data["story"]["id"]
    assert data["report"]["accepted"]
    assert data["story"]["turns"][0]["result"] == " a door."

    data = client.post(f"/api/stories/{story_id}/act", json={"mode": "do", "text": "open the door"}).json()
    assert data["story"]["turns"][-1]["action_formatted"] == "\n> You open the door.\n"

    data = client.post(f"/api/stories/{story_id}/retry").json()
    assert data["story"]["turns"][-1]["result"] == "A ghost appears."
    assert len(data["story"]["turns"]) == 2

    data = client.post(f"/api/stories/{story_id}/undo").json()
    assert len(data["story"]["turns"]) == 1

    latest = client.get("/api/stories/latest").json()
    assert latest["story"]["id"] == story_id and len(latest["story"]["turns"]) == 1


def test_rejected_generation_returns_message_and_keeps_story(setup):
    client, backend, _ = setup
    backend.responses = [" a door.", "", "", "", ""]
    story_id = client.post("/api/stories", json=NEW).json()["story"]["id"]
    res = client.post(f"/api/stories/{story_id}/act", json={"mode": "do", "text": "wait"})
    assert res.status_code == 200
    data = res.json()
    assert not data["report"]["accepted"] and data["error"]
    assert len(data["story"]["turns"]) == 1


def test_ollama_offline_returns_503(setup):
    client, backend, _ = setup
    backend.responses = [" a door."]
    story_id = client.post("/api/stories", json=NEW).json()["story"]["id"]
    backend.error = BackendUnavailable("Não foi possível conectar ao Ollama.")
    res = client.post(f"/api/stories/{story_id}/act", json={"mode": "do", "text": "wait"})
    assert res.status_code == 503
    assert res.json()["kind"] == "backend_unavailable"


def test_new_story_survives_offline_backend(setup):
    client, backend, _ = setup
    backend.error = BackendUnavailable("offline")
    data = client.post("/api/stories", json=NEW).json()
    assert data["error"] == "offline" and data["story"]["turns"] == []
    backend.error = None
    backend.responses = [" a door."]
    data = client.post(f"/api/stories/{data['story']['id']}/act", json={"mode": "continue"}).json()
    assert data["story"]["turns"][0]["mode"] == "start"


def test_concurrent_generation_is_blocked(setup):
    client, backend, app = setup
    backend.responses = [" a door."]
    story_id = client.post("/api/stories", json=NEW).json()["story"]["id"]
    app.state.lock.acquire()
    try:
        res = client.post(f"/api/stories/{story_id}/act", json={"mode": "continue"})
        assert res.status_code == 409
    finally:
        app.state.lock.release()


def test_settings_update_and_reset(setup):
    client, backend, _ = setup
    backend.responses = [" a door."]
    story_id = client.post("/api/stories", json=NEW).json()["story"]["id"]
    patch = {"inference": {"temperature": 0.8, "stop": [">"]}, "context": {"memory_turns": 20}}
    data = client.put(f"/api/stories/{story_id}/settings", json=patch).json()
    assert data["story"]["settings"]["inference"]["temperature"] == 0.8
    assert data["story"]["settings"]["inference"]["stop"] == [">"]
    assert data["story"]["settings"]["context"]["memory_turns"] == 20
    data = client.put(f"/api/stories/{story_id}/settings", json={"reset_to_preset": "classic_2019"}).json()
    assert data["story"]["settings"]["inference"]["temperature"] == 0.4


def test_settings_validation(setup):
    client, backend, _ = setup
    backend.responses = [" a door."]
    story_id = client.post("/api/stories", json=NEW).json()["story"]["id"]
    assert client.put(f"/api/stories/{story_id}/settings", json={"inference": {"top_p": 3}}).status_code == 422
    res = client.put(f"/api/stories/{story_id}/settings", json={"inference": {"num_predict": 2000, "num_ctx": 1024}})
    assert res.status_code == 400


def test_empty_action_and_unknown_story(setup):
    client, backend, _ = setup
    backend.responses = [" a door."]
    story_id = client.post("/api/stories", json=NEW).json()["story"]["id"]
    assert client.post(f"/api/stories/{story_id}/act", json={"mode": "say", "text": " "}).status_code == 400
    assert client.post(f"/api/stories/{'0' * 32}/undo").status_code == 404


def test_context_too_large_is_422(setup):
    client, _, _ = setup
    res = client.post("/api/stories", json={**NEW, "opening": "word " * 2000})
    assert res.status_code == 422 and res.json()["kind"] == "context_too_large"
    assert client.get("/api/stories").json() == []


def test_edit_turn_endpoint(setup):
    client, backend, _ = setup
    backend.responses = [" a door.", "The door opens.", "A ghost appears."]
    story = client.post("/api/stories", json=NEW).json()["story"]
    sid = story["id"]
    client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "open it"})
    story = client.post(f"/api/stories/{sid}/act", json={"mode": "continue"}).json()["story"]
    turn_id = story["turns"][1]["id"]

    data = client.put(f"/api/stories/{sid}/turns/{turn_id}", json={"result": "It is locked.", "discard_after": True}).json()
    assert [t["result"] for t in data["story"]["turns"]] == [" a door.", "It is locked."]
    assert data["story"]["turns"][1]["edited"] is True
    assert client.put(f"/api/stories/{sid}/turns/{'f' * 32}", json={"result": "x"}).status_code == 404
    assert client.put(f"/api/stories/{sid}/turns/{turn_id}", json={"result": ""}).status_code == 400


def test_patch_story_memory_and_preview(setup):
    client, backend, _ = setup
    backend.responses = [" a door."]
    sid = client.post("/api/stories", json=NEW).json()["story"]["id"]
    data = client.patch(f"/api/stories/{sid}", json={"memory": "You hate rats.", "title": "Outra"}).json()
    assert data["story"]["memory"] == "You hate rats." and data["story"]["title"] == "Outra"
    assert data["error"] is None
    preview = client.get(f"/api/stories/{sid}/preview").json()
    assert "You hate rats." in preview["prompt"]
    assert preview["prompt_tokens"] <= preview["budget"]
    data = client.patch(f"/api/stories/{sid}", json={"memory": "word " * 2000}).json()
    assert data["error"] and "Encurte" in data["error"]
    assert client.get(f"/api/stories/{sid}/preview").status_code == 422


def test_load_list_and_export(setup):
    client, backend, _ = setup
    backend.responses = [" a door.", " a bell."]
    first = client.post("/api/stories", json=NEW).json()["story"]["id"]
    second = client.post("/api/stories", json={**NEW, "title": "Segunda"}).json()["story"]["id"]
    items = client.get("/api/stories").json()
    # as duas são criadas no mesmo instante; a ordem por data é testada em test_storage
    assert {i["id"] for i in items} == {first, second}
    assert client.get(f"/api/stories/{first}").json()["story"]["title"] == "Torre"

    res = client.get(f"/api/stories/{first}/export?format=txt")
    assert res.status_code == 200 and "attachment" in res.headers["content-disposition"]
    assert "torre.txt" in res.headers["content-disposition"]
    assert "You arrive at a tower and notice a door." in res.text
    res = client.get(f"/api/stories/{first}/export?format=json")
    assert res.json()["id"] == first


def test_context_panel_report(setup):
    client, backend, _ = setup
    backend.responses = [" a door.", "The wind howls.", "A crow lands nearby.", "Rain begins to fall.",
                         "You hear distant bells.", "A merchant waves at you.", "The road splits in two.",
                         "Smoke rises from a chimney.", "A dog barks twice.", "The sun sets slowly.",
                         "Thunder rolls overhead."]
    sid = client.post("/api/stories", json={**NEW, "memory": "You fear rats."}).json()["story"]["id"]
    for i in range(10):
        client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": f"step {i}"})
    data = client.get(f"/api/stories/{sid}/context").json()
    kinds = [s["kind"] for s in data["sections"]]
    assert kinds[:3] == ["context", "memory", "opening"] and kinds.count("turn") == 10
    turns = [s for s in data["sections"] if s["kind"] == "turn"]
    assert [t["included"] for t in turns] == [False, False] + [True] * 8  # janela de 8 turnos
    assert "janela" in turns[0]["reason"] and turns[-1]["reason"] is None
    opening = data["sections"][2]
    assert not opening["included"] and "2 turnos" in opening["reason"]
    assert data["prompt_tokens"] <= data["budget"] and data["num_ctx"] == 1024
    assert all(s["tokens"] > 0 for s in data["sections"])


def test_delete_story_endpoint(tmp_path):
    backend = FakeBackend([" a door.", " a bell."])
    storage = StorageManager(tmp_path, recycle=False)
    client = TestClient(create_app(AppConfig(saves_dir=tmp_path), backend=backend,
                                   tokenizer=WordTokenizer(), storage=storage))
    first = client.post("/api/stories", json=NEW).json()["story"]["id"]
    second = client.post("/api/stories", json={**NEW, "title": "Segunda"}).json()["story"]["id"]
    data = client.delete(f"/api/stories/{first}").json()
    assert data["deleted"] == first and [s["id"] for s in data["stories"]] == [second]
    assert client.get(f"/api/stories/{first}").status_code == 404
    assert client.delete(f"/api/stories/{first}").status_code == 404


def test_scenario_endpoints(setup):
    client, _, _ = setup
    scenarios = client.get("/api/scenarios").json()
    assert any(s["id"] == "cyberpunk" for s in scenarios)
    out = client.post("/api/scenarios/compose", json={"scenario": "cyberpunk", "character": "hacker",
                                                      "name": "Kai", "items": ["a cyberdeck"], "prompt_index": 1}).json()
    assert out["context"] == "You are Kai, a hacker living in the neon-lit megacity of New Kowloon. You have a cyberdeck."
    assert out["prompt_index"] == 1
    assert client.post("/api/scenarios/compose", json={"scenario": "x", "character": "y"}).status_code == 400


def test_backends_models_and_model_switch(tmp_path):
    ollama = FakeBackend([" a door."], models=["aidungeon:latest", "qwen3:0.6b"])
    # o preset sugerido (modern_base) continua respostas curtas: "" encerra a continuação
    compat = FakeBackend([" a gate.", ""], error=None, models=["qwen3-1.7b-base"])
    app = create_app(AppConfig(saves_dir=tmp_path), backends={"ollama": ollama, "openai_compat": compat},
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path))
    client = TestClient(app)

    listing = client.get("/api/backends").json()
    assert [b["id"] for b in listing["backends"]] == ["ollama", "openai_compat"]
    assert listing["backends"][0]["models"] == ["aidungeon:latest", "qwen3:0.6b"]
    presets = client.get("/api/presets?model=qwen3:0.6b").json()
    assert presets["suggested"] == "local_chat"
    assert {p["id"] for p in presets["presets"]} == {"classic_2019", "modern_base", "local_chat", "wayfarer",
                                                     "api_chat", "qwen35_narrative"}

    data = client.post("/api/stories", json={**NEW, "backend": "openai_compat", "model": "qwen3-1.7b-base"}).json()
    story = data["story"]
    assert story["backend"] == "openai_compat" and story["settings"]["preset"] == "modern_base"
    assert compat.calls[0]["model"] == "qwen3-1.7b-base" and not ollama.calls

    patch = {"backend": "ollama", "model": "aidungeon", "reset_to_preset": "classic_2019",
             "generation": {"raw_baseline": True, "player_agency": "cut"}}
    data = client.put(f"/api/stories/{story['id']}/settings", json=patch).json()
    s = data["story"]
    assert s["backend"] == "ollama" and s["model"] == "aidungeon"
    assert s["settings"]["preset"] == "classic_2019" and s["settings"]["generation"]["raw_baseline"] is True
    assert s["settings"]["generation"]["player_agency"] == "cut"

    assert client.put(f"/api/stories/{story['id']}/settings", json={"backend": "nope"}).status_code == 400
    assert client.put(f"/api/stories/{story['id']}/settings",
                      json={"generation": {"player_agency": "always"}}).status_code == 422
    assert client.post("/api/stories", json={**NEW, "backend": "nope"}).status_code == 400
    assert client.get("/api/status?backend=openai_compat&model=qwen3-1.7b-base").json()["model"] == "qwen3-1.7b-base"


def test_status_and_index(setup):
    client, _, _ = setup
    st = client.get("/api/status").json()
    assert st["reachable"] and st["model_available"] and st["busy"] is False
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
