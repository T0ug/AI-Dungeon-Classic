"""Aba Modelos, gerenciador do Ollama e importação de aventuras."""

import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import ollama_manager as om
from app.backends import BackendError, ModelNotFound, OllamaClient
from app.config import AppConfig
from app.model_library import ModelLibrary, LibraryError, same_model
from app.server import create_app
from app.storage import StorageManager
from conftest import FakeBackend, WordTokenizer


class FakeOllama:
    """Cliente com pull roteirizado; registra copy/delete."""

    def __init__(self, installed=None, lines=None, error=None, gate=None):
        self.models = list(installed or [])
        self.lines = lines or [
            {"status": "pulling manifest"},
            {"status": "pulling abc", "digest": "sha256:abc", "total": 1000, "completed": 250},
            {"status": "pulling abc", "digest": "sha256:abc", "total": 1000, "completed": 1000},
            {"status": "pulling def", "digest": "sha256:def", "total": 10, "completed": 10},
            {"status": "verifying sha256 digest"},
            {"status": "writing manifest"},
            {"status": "success"},
        ]
        self.error = error
        self.gate = gate
        self.calls = []

    def list_models_detailed(self):
        return [{"name": n, "size": 1, "modified_at": None, "family": None, "parameter_size": None,
                 "quantization": None} for n in self.models]

    def pull(self, source, on_progress, should_stop):
        self.calls.append(("pull", source))
        for line in self.lines:
            if self.gate:
                self.gate.wait(2)
            if should_stop():
                return
            on_progress(line)
        if self.error:
            raise self.error
        self.models.append(source)

    def copy(self, source, destination):
        self.calls.append(("copy", source, destination))
        self.models.append(destination if ":" in destination else f"{destination}:latest")

    def delete(self, name):
        self.calls.append(("delete", name))
        self.models = [m for m in self.models if not same_model(m, name)]


def wait_done(job, timeout=3):
    end = time.time() + timeout
    while not job.done and time.time() < end:
        time.sleep(0.01)
    assert job.done


# -- ModelLibrary --------------------------------------------------------------


def test_pull_with_alias_renames_and_tracks_progress():
    client = FakeOllama()
    lib = ModelLibrary(client)
    job = lib.start_pull("hf.co/user/repo:Q8_0", alias="MeuModelo")
    wait_done(job)
    assert job.error is None and job.status == "concluído"
    assert job.total == 1010 and job.completed == 1010 and job.to_dict()["percent"] == 100.0
    assert client.calls == [("pull", "hf.co/user/repo:Q8_0"), ("copy", "hf.co/user/repo:Q8_0", "meumodelo"),
                            ("delete", "hf.co/user/repo:Q8_0")]
    assert [m["name"] for m in lib.installed()] == ["meumodelo:latest"]


def test_pull_without_alias_keeps_name():
    client = FakeOllama()
    job = ModelLibrary(client).start_pull("qwen3:1.7b")
    wait_done(job)
    assert client.calls == [("pull", "qwen3:1.7b")]


def test_catalog_marks_installed_by_alias_or_source():
    lib = ModelLibrary(FakeOllama(installed=["aidungeon:latest", "hf.co/mradermacher/Qwen3-1.7B-Base-GGUF:Q4_K_M"]))
    flags = {c["id"]: c["installed"] for c in lib.catalog()}
    assert flags == {"aidungeon": True, "qwen3-1.7b-base": False, "wayfarer-2-12b": False,
                     "impish-llama-3b": False, "qwen3-1.7b-base-q4": True}


def test_validation_and_single_job():
    gate = threading.Event()
    lib = ModelLibrary(FakeOllama(installed=["aidungeon:latest"], gate=gate))
    with pytest.raises(LibraryError):
        lib.start_pull("rm -rf /")
    with pytest.raises(LibraryError):
        lib.start_pull("x", alias="Nome Com Espaço")
    with pytest.raises(LibraryError) as err:
        lib.start_pull("hf.co/a/b:Q8_0", alias="aidungeon")
    assert "Já existe" in str(err.value)
    job = lib.start_pull("hf.co/a/b:Q8_0", alias="novo")
    with pytest.raises(LibraryError):
        lib.start_pull("outro")
    with pytest.raises(LibraryError):
        lib.delete("novo")  # está sendo baixado
    gate.set()
    wait_done(job)


def test_cancel():
    gate = threading.Event()
    client = FakeOllama(gate=gate)
    lib = ModelLibrary(client)
    job = lib.start_pull("hf.co/a/b:Q8_0", alias="x")
    lib.cancel()
    gate.set()
    wait_done(job)
    assert job.cancelled and job.status == "cancelado"
    assert ("copy", "hf.co/a/b:Q8_0", "x") not in client.calls


def test_backend_error_is_reported():
    job = ModelLibrary(FakeOllama(error=BackendError("sem espaço"))).start_pull("a:b")
    wait_done(job)
    assert job.error == "sem espaço" and job.status == "erro"


# -- OllamaClient: pull/copy/delete -------------------------------------------


def test_client_pull_stream_copy_delete():
    seen = []

    def handler(request):
        body = json.loads(request.content) if request.content else {}
        seen.append((request.method, request.url.path, body))
        if request.url.path == "/api/pull":
            lines = [{"status": "pulling manifest"}, {"status": "success"}]
            return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())
        if request.url.path == "/api/delete" and body.get("model") == "missing":
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(200, json={})

    client = OllamaClient(transport=httpx.MockTransport(handler))
    got = []
    client.pull("qwen3:1.7b", got.append, lambda: False)
    assert [g["status"] for g in got] == ["pulling manifest", "success"]
    assert seen[0][2]["model"] == "qwen3:1.7b" and seen[0][2]["stream"] is True
    client.copy("a", "b")
    assert seen[-1] == ("POST", "/api/copy", {"source": "a", "destination": "b"})
    client.delete("a")
    assert seen[-1][0] == "DELETE" and seen[-1][2]["model"] == "a"
    with pytest.raises(ModelNotFound):
        client.delete("missing")


def test_client_pull_error_line():
    def handler(request):
        return httpx.Response(200, content=b'{"status":"pulling manifest"}\n{"error":"file does not exist"}\n')

    with pytest.raises(BackendError) as err:
        OllamaClient(transport=httpx.MockTransport(handler)).pull("x", lambda d: None, lambda: False)
    assert "file does not exist" in err.value.user_message


# -- OllamaManager -------------------------------------------------------------


def test_manager_uses_running_ollama(monkeypatch):
    manager = om.OllamaManager(bundled_exe=None)
    monkeypatch.setattr(manager, "is_running", lambda: True)
    assert manager.ensure_running() == "external"
    assert manager.info()["managed"] is False


def test_manager_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(om, "SYSTEM_OLLAMA", tmp_path / "nao-existe.exe")
    monkeypatch.setattr(om.shutil, "which", lambda name: None)
    monkeypatch.delenv("AIDC_OLLAMA_EXE", raising=False)
    manager = om.OllamaManager(bundled_exe=tmp_path / "ollama" / "ollama.exe")
    monkeypatch.setattr(manager, "is_running", lambda: False)
    assert manager.ensure_running() == "missing" and "Instale" in manager.error


def test_manager_starts_bundled_and_stops(monkeypatch, tmp_path):
    bundled = tmp_path / "ollama" / "ollama.exe"
    bundled.parent.mkdir()
    bundled.write_bytes(b"")
    monkeypatch.setattr(om, "SYSTEM_OLLAMA", tmp_path / "nao-existe.exe")
    monkeypatch.setattr(om.shutil, "which", lambda name: None)
    monkeypatch.delenv("AIDC_OLLAMA_EXE", raising=False)

    class FakeProcess:
        returncode = None
        terminated = False

        def poll(self):
            return None if not self.terminated else 0

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

    started = {}

    def fake_popen(args, env=None, **kwargs):
        started["args"], started["host"] = args, env["OLLAMA_HOST"]
        return FakeProcess()

    monkeypatch.setattr(om.subprocess, "Popen", fake_popen)
    manager = om.OllamaManager("http://127.0.0.1:11434", bundled_exe=bundled, log_path=tmp_path / "o.log")
    calls = iter([False, False, True])
    monkeypatch.setattr(manager, "is_running", lambda: next(calls, True))
    assert manager.ensure_running(timeout=5) == "bundled"
    assert started == {"args": [str(bundled), "serve"], "host": "127.0.0.1:11434"}
    assert manager.info()["managed"] is True
    process = manager.process
    manager.stop()
    assert process.terminated and manager.info()["managed"] is False


def test_system_ollama_preferred_over_bundled(monkeypatch, tmp_path):
    system = tmp_path / "sys" / "ollama.exe"
    system.parent.mkdir()
    system.write_bytes(b"")
    bundled = tmp_path / "b" / "ollama.exe"
    bundled.parent.mkdir()
    bundled.write_bytes(b"")
    monkeypatch.setattr(om, "SYSTEM_OLLAMA", system)
    monkeypatch.delenv("AIDC_OLLAMA_EXE", raising=False)
    assert om.OllamaManager(bundled_exe=bundled).find_exe() == (system, "system")


def test_prefer_bundled_for_testing(monkeypatch, tmp_path):
    system = tmp_path / "sys" / "ollama.exe"
    system.parent.mkdir()
    system.write_bytes(b"")
    bundled = tmp_path / "b" / "ollama.exe"
    bundled.parent.mkdir()
    bundled.write_bytes(b"")
    monkeypatch.setattr(om, "SYSTEM_OLLAMA", system)
    monkeypatch.delenv("AIDC_OLLAMA_EXE", raising=False)
    monkeypatch.setenv("AIDC_OLLAMA_PREFER", "bundled")
    assert om.OllamaManager(bundled_exe=bundled).find_exe() == (bundled, "bundled")


# -- API: modelos, Ollama e importação ------------------------------------------


@pytest.fixture
def api(tmp_path):
    fake = FakeOllama(installed=["aidungeon:latest"])
    backend = FakeBackend([" a door."])
    app = create_app(AppConfig(saves_dir=tmp_path), backend=backend, tokenizer=WordTokenizer(),
                     storage=StorageManager(tmp_path), library=ModelLibrary(fake))
    return TestClient(app), fake


def test_models_api(api):
    client, fake = api
    data = client.get("/api/models").json()
    assert [m["name"] for m in data["installed"]] == ["aidungeon:latest"]
    assert {c["id"]: c["installed"] for c in data["catalog"]}["aidungeon"] is True
    job = client.post("/api/models/pull", json={"source": "hf.co/mradermacher/Qwen3-1.7B-Base-GGUF:Q8_0",
                                                "alias": "qwen3-1.7b-base"}).json()
    assert job["alias"] == "qwen3-1.7b-base"
    for _ in range(100):
        if client.get("/api/models/pull").json()["done"]:
            break
        time.sleep(0.01)
    names = [m["name"] for m in client.get("/api/models").json()["installed"]]
    assert "qwen3-1.7b-base:latest" in names
    data = client.post("/api/models/delete", json={"name": "qwen3-1.7b-base"}).json()
    assert "qwen3-1.7b-base:latest" not in [m["name"] for m in data["installed"]]
    assert client.post("/api/models/pull", json={"source": "bad name!"}).status_code == 400


def test_ollama_info_without_manager(api):
    client, _ = api
    info = client.get("/api/ollama").json()
    assert info["mode"] == "unknown" and info["reachable"] is True
    assert client.post("/api/ollama/start").status_code == 400


def test_import_story(api):
    client, _ = api
    story = client.post("/api/stories", json={"title": "Torre", "context": "Ctx.", "opening": "You see"}).json()["story"]
    exported = client.get(f"/api/stories/{story['id']}/export?format=json").json()

    again = client.post("/api/stories/import", json=exported).json()["story"]
    assert again["id"] != story["id"]  # já existia: ganha outro id
    assert again["turns"] == story["turns"] and again["title"] == "Torre"
    assert len(client.get("/api/stories").json()) == 2

    assert client.post("/api/stories/import", json={"foo": 1}).status_code == 400
    bad_turn = {**exported, "turns": [{"mode": "hack", "action_formatted": "", "result": ""}]}
    assert client.post("/api/stories/import", json=bad_turn).status_code == 400
