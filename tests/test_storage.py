import json

import pytest

from app.storage import StorageManager, StoryNotFound


def test_save_and_load_roundtrip(tmp_path, make_engine, story):
    engine, _ = make_engine([" a door.", "It is dark."])
    engine.start(story)
    engine.act(story, "do", "enter")
    story.settings.inference.temperature = 0.7

    storage = StorageManager(tmp_path)
    storage.save(story)
    loaded = storage.load(story.id)

    assert loaded.to_dict() == story.to_dict()
    assert loaded.settings.inference.temperature == 0.7
    assert loaded.turns[-1].action_formatted == "\n> You enter.\n"


def test_full_history_is_kept_beyond_context(tmp_path, make_engine, story):
    responses = [" a door."] + [f"Event number {i} happens." for i in range(12)]
    story.settings.generation.similarity_threshold = 1.0  # respostas de teste são parecidas
    engine, _ = make_engine(responses)
    engine.start(story)
    for i in range(12):
        engine.act(story, "do", f"step {i}")
    storage = StorageManager(tmp_path)
    storage.save(story)
    assert len(storage.load(story.id).turns) == 13


def test_list_and_latest(tmp_path, story):
    from app.engine import create_story

    storage = StorageManager(tmp_path)
    older = create_story("Velha", context="A.")
    older.updated_at = "2020-01-01T00:00:00.000+00:00"
    storage.save(older)
    storage.save(story)
    items = storage.list()
    assert [i["title"] for i in items] == ["Teste", "Velha"]
    assert storage.latest().id == story.id


def test_save_is_valid_json_without_temp_files(tmp_path, story):
    storage = StorageManager(tmp_path)
    path = storage.save(story)
    json.loads(path.read_text(encoding="utf-8"))
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


def test_invalid_or_missing_id(tmp_path):
    storage = StorageManager(tmp_path)
    with pytest.raises(StoryNotFound):
        storage.load("../../etc/passwd")
    with pytest.raises(StoryNotFound):
        storage.load("0" * 32)


def test_delete_moves_out_of_the_list_without_destroying(tmp_path, story):
    storage = StorageManager(tmp_path, recycle=False)  # sem mexer na Lixeira de verdade
    storage.save(story)
    where = storage.delete(story.id)
    assert storage.list() == []
    kept = list((tmp_path / ".apagadas").glob(f"{story.id}-*.json"))
    assert len(kept) == 1 and where.endswith(".apagadas")
    assert json.loads(kept[0].read_text(encoding="utf-8"))["title"] == "Teste"
    with pytest.raises(StoryNotFound):
        storage.delete(story.id)


def test_delete_uses_recycle_bin_when_available(tmp_path, story, monkeypatch):
    import app.storage as storage_module

    calls = []

    def fake_recycle(path):
        calls.append(path)
        path.unlink()
        return True

    monkeypatch.setattr(storage_module, "send_to_recycle_bin", fake_recycle)
    storage = StorageManager(tmp_path)
    storage.save(story)
    assert storage.delete(story.id) == "Lixeira do Windows"
    assert calls and not (tmp_path / ".apagadas").exists()


def test_old_save_with_missing_fields_loads(tmp_path):
    (tmp_path / ("a" * 32 + ".json")).write_text(
        json.dumps({"id": "a" * 32, "title": "Antiga", "turns": [{"mode": "do", "action_raw": "x",
                    "action_formatted": "\n> You x.\n", "result_raw": "", "result": "Ok.", "extra": 1}]}),
        encoding="utf-8",
    )
    loaded = StorageManager(tmp_path).load("a" * 32)
    assert loaded.settings.inference.num_ctx == 1024
    assert loaded.turns[0].result == "Ok."
