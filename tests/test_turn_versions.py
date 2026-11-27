"""Tentar de novo guarda todas as respostas como versões do turno; dá para voltar a qualquer uma."""

import random

from fastapi.testclient import TestClient

from app.config import AppConfig
from app.engine import StoryEngine, create_story
from app.server import create_app
from app.storage import StorageManager
from app.story import Story

from conftest import FakeBackend, WordTokenizer


def engine_with(responses):
    backend = FakeBackend(responses)
    return StoryEngine(backend, WordTokenizer(), rng=random.Random(1)), backend


def test_retry_keeps_every_previous_answer():
    engine, backend = engine_with([" a door.", " A goblin waves.", " A troll growls.", " A bat flies out."])
    story = create_story(title="T", context="Ctx.", opening="You see")
    engine.start(story)
    engine.act(story, "do", "look around")
    engine.retry(story)
    engine.retry(story)
    turn = story.turns[-1]
    assert [v["result"].strip() for v in turn.versions] == ["A goblin waves.", "A troll growls.", "A bat flies out."]
    assert turn.active_version == 2 and turn.result.strip() == "A bat flies out."
    # o prompt da nova tentativa não traz as versões antigas
    assert "goblin" not in backend.calls[-1]["prompt"] and "troll" not in backend.calls[-1]["prompt"]


def test_select_version_changes_what_enters_the_context():
    engine, backend = engine_with([" a door.", " A goblin waves.", " A troll growls.", " The goblin smiles."])
    story = create_story(title="T", context="Ctx.", opening="You see")
    engine.start(story)
    engine.act(story, "do", "look around")
    engine.retry(story)
    turn = engine.select_version(story, story.turns[-1].id, 0)
    assert turn.result.strip() == "A goblin waves." and turn.active_version == 0
    assert "goblin" in engine.preview(story).prompt and "troll" not in engine.preview(story).prompt
    # a próxima jogada parte da versão escolhida; as outras continuam guardadas
    engine.act(story, "do", "wave back")
    assert "goblin" in backend.calls[-1]["prompt"]
    assert len(story.turns[-2].versions) == 2


def test_editing_a_version_keeps_the_edit_when_switching():
    engine, _ = engine_with([" a door.", " A goblin waves.", " A troll growls."])
    story = create_story(title="T", context="Ctx.", opening="You see")
    engine.start(story)
    engine.act(story, "do", "look around")
    engine.retry(story)
    turn_id = story.turns[-1].id
    engine.edit_turn(story, turn_id, result="A troll growls loudly.")
    engine.select_version(story, turn_id, 0)
    engine.select_version(story, turn_id, 1)
    assert story.turns[-1].result.strip() == "A troll growls loudly." and story.turns[-1].edited


def test_versions_survive_save_and_old_saves_load():
    engine, _ = engine_with([" a door.", " A goblin waves.", " A troll growls."])
    story = create_story(title="T", context="Ctx.", opening="You see")
    engine.start(story)
    engine.act(story, "do", "look around")
    engine.retry(story)
    loaded = Story.from_dict(story.to_dict())
    assert [v["result"].strip() for v in loaded.turns[-1].versions] == ["A goblin waves.", "A troll growls."]
    assert loaded.turns[-1].active_version == 1
    old = story.to_dict()
    for t in old["turns"]:
        t.pop("versions"), t.pop("active_version")
    assert Story.from_dict(old).turns[-1].versions == []


def test_edit_refused_when_the_shown_version_changed(tmp_path):
    app = create_app(AppConfig(saves_dir=tmp_path / "s", data_dir=tmp_path / "d"),
                     backend=FakeBackend([" a door.", " A goblin waves.", " A troll growls."]),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "s"))
    client = TestClient(app)
    sid = client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see"}).json()["story"]["id"]
    client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "look around"})
    turn = client.post(f"/api/stories/{sid}/retry").json()["story"]["turns"][-1]  # versão 2 ativa
    client.put(f"/api/stories/{sid}/turns/{turn['id']}/version", json={"index": 0})
    stale = client.put(f"/api/stories/{sid}/turns/{turn['id']}", json={"result": "Edited.", "version": 1})
    assert stale.status_code == 409
    kept = client.get(f"/api/stories/{sid}").json()["story"]["turns"][-1]
    assert [v["result"].strip() for v in kept["versions"]] == ["A goblin waves.", "A troll growls."]
    ok = client.put(f"/api/stories/{sid}/turns/{turn['id']}", json={"result": "Edited.", "version": 0})
    assert ok.status_code == 200 and ok.json()["story"]["turns"][-1]["result"].strip() == "Edited."


def test_switching_versions_keeps_their_translations(tmp_path):
    from conftest import FakeTranslator

    translator = FakeTranslator()
    app = create_app(AppConfig(saves_dir=tmp_path / "s", data_dir=tmp_path / "d"),
                     backend=FakeBackend([" a door.", " A goblin waves.", " A troll growls."]),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "s"), translation=translator)
    client = TestClient(app)
    sid = client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see",
                                            "translate": True, "language": "en"}).json()["story"]["id"]
    client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "olho em volta"})
    turn = client.post(f"/api/stories/{sid}/retry").json()["story"]["turns"][-1]
    calls = len(translator.calls)
    for index in (0, 1, 0, 1):
        data = client.put(f"/api/stories/{sid}/turns/{turn['id']}/version", json={"index": index}).json()
        assert all(u["pt"] is not None for u in data["display"])
    assert len(translator.calls) == calls  # nenhuma tradução nova: as duas versões já estavam traduzidas


def test_select_version_endpoint(tmp_path):
    app = create_app(AppConfig(saves_dir=tmp_path / "s", data_dir=tmp_path / "d"),
                     backend=FakeBackend([" a door.", " A goblin waves.", " A troll growls."]),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "s"))
    client = TestClient(app)
    story = client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see"}).json()["story"]
    sid = story["id"]
    client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "look around"})
    data = client.post(f"/api/stories/{sid}/retry").json()["story"]
    turn = data["turns"][-1]
    assert len(turn["versions"]) == 2 and turn["active_version"] == 1
    back = client.put(f"/api/stories/{sid}/turns/{turn['id']}/version", json={"index": 0}).json()["story"]
    assert back["turns"][-1]["result"].strip() == "A goblin waves." and back["turns"][-1]["active_version"] == 0
    assert client.get(f"/api/stories/{sid}").json()["story"]["turns"][-1]["active_version"] == 0
    bad = client.put(f"/api/stories/{sid}/turns/{turn['id']}/version", json={"index": 5})
    assert bad.status_code == 400
    assert client.put(f"/api/stories/{sid}/turns/nope/version", json={"index": 0}).status_code == 404
