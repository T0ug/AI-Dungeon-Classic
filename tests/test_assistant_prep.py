"""Etapa 0 do assistente de aventura (docs/plano-assistente.md): a instrução do
narrador e parâmetros na criação, instrução até 8000 caracteres e as funções
únicas de aplicar configurações e textos."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import QWEN_NARRATIVE_SYSTEM_PROMPT, AppConfig
from app.server import SYSTEM_PROMPT_MAX, create_app
from app.storage import StorageManager
from conftest import FakeChatBackend, WordTokenizer

ROOT = Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
SERVER = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")

CHAT_STORY = {"title": "Torre", "context": "You are Arthur, a wizard.", "opening": "You arrive at a tower and notice",
              "model": "qwen3.5:4b", "preset": "qwen35_narrative"}


@pytest.fixture
def client(tmp_path):
    backend = FakeChatBackend([" a door half open."] * 10)
    app = create_app(AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"), backend=backend,
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "saves", recycle=False))
    return TestClient(app)


def test_new_story_takes_the_narrator_instruction_and_parameters(client):
    custom = "You are a grim narrator. Short, cold sentences."
    data = client.post("/api/stories", json={**CHAT_STORY, "system_prompt": custom,
                                             "inference": {"temperature": 0.95, "num_predict": 120},
                                             "generation": {"min_words": 20, "player_agency": "cut"}}).json()
    settings = data["story"]["settings"]
    assert settings["prompt"]["system_prompt"] == custom and settings["prompt"]["mode"] == "chat"
    assert settings["inference"]["temperature"] == 0.95 and settings["inference"]["num_predict"] == 120
    assert settings["generation"]["min_words"] == 20 and settings["generation"]["player_agency"] == "cut"
    # o resto continua sendo o do preset
    assert settings["preset"] == "qwen35_narrative" and settings["inference"]["num_ctx"] == 16384


def test_without_extras_the_preset_decides(client):
    settings = client.post("/api/stories", json=CHAT_STORY).json()["story"]["settings"]
    assert settings["prompt"]["system_prompt"] == QWEN_NARRATIVE_SYSTEM_PROMPT
    assert settings["inference"]["temperature"] == 0.7


def test_invalid_parameters_refuse_the_new_story(client):
    response = client.post("/api/stories", json={**CHAT_STORY, "inference": {"num_predict": 20000}})
    assert response.status_code == 422  # fora do limite da rota
    response = client.post("/api/stories", json={**CHAT_STORY, "inference": {"num_ctx": 512, "num_predict": 600}})
    assert response.status_code == 400 and "num_predict" in response.json()["error"]
    assert client.get("/api/stories").json() == []  # nada foi criado


def test_narrator_instruction_goes_up_to_8000_characters(client):
    assert SYSTEM_PROMPT_MAX == 8000
    long = "x" * SYSTEM_PROMPT_MAX
    story = client.post("/api/stories", json={**CHAT_STORY, "system_prompt": long}).json()["story"]
    assert story["settings"]["prompt"]["system_prompt"] == long
    too_long = "x" * (SYSTEM_PROMPT_MAX + 1)
    assert client.post("/api/stories", json={**CHAT_STORY, "system_prompt": too_long}).status_code == 422
    sid = story["id"]
    assert client.put(f"/api/stories/{sid}/settings", json={"prompt": {"system_prompt": long}}).status_code == 200
    assert client.put(f"/api/stories/{sid}/settings", json={"prompt": {"system_prompt": too_long}}).status_code == 422
    for name in ("prompt.system_prompt", "system_prompt"):
        assert re.search(rf'<textarea name="{re.escape(name)}"[^>]*maxlength="8000"', HTML), name


def test_routes_apply_through_the_shared_functions():
    """Configurações, Memória/Editar e (na etapa 1) o assistente aplicam do mesmo jeito."""
    settings_route = SERVER[SERVER.index("def update_settings("):SERVER.index("def update_story(")]
    patch_route = SERVER[SERVER.index("def update_story("):SERVER.index("def select_version(")]
    assert "change_settings(story, body)" in settings_route
    assert "edit_story_fields(story, fields, body.language, body.canonical)" in patch_route


def test_patch_and_settings_still_work_after_the_refactor(client):
    sid = client.post("/api/stories", json=CHAT_STORY).json()["story"]["id"]
    story = client.patch(f"/api/stories/{sid}", json={"memory": "You fear spiders.", "title": "Torre 2"}).json()["story"]
    assert story["memory"] == "You fear spiders." and story["title"] == "Torre 2"
    assert story["field_languages"]["memory"] == "en"
    story = client.put(f"/api/stories/{sid}/settings", json={"model": "outro:7b", "inference": {"temperature": 0.5}}).json()["story"]
    assert story["model"] == "outro:7b" and story["settings"]["inference"]["temperature"] == 0.5
    assert story["settings"]["context"]["chars_per_token"] == 0.0  # outro modelo: estimativa volta a ser conservadora
    bad = client.put(f"/api/stories/{sid}/settings", json={"backend": "nao-existe"})
    assert bad.status_code == 400


# -- formulário Nova aventura -------------------------------------------------------------


def function(name):
    start = SOURCE.index(f"function {name}(")
    if SOURCE[max(0, start - 6):start] == "async ":
        start -= 6
    return SOURCE[start:SOURCE.index("\n}\n", start) + 2]


def run_js(names, setup, expression):
    script = setup + "\n" + "\n".join(function(name) for name in names)
    script += "\n(async () => {\n" + expression + "\n})().catch(e => { console.error(e); process.exit(1); });"
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
    return json.loads(result.stdout)


@needs_node
def test_new_story_body_sends_the_instruction_only_when_the_player_changed_it():
    base = {"title": "T", "context": "C", "opening": "O", "memory": "", "backend": "ollama", "model": "qwen3.5:4b",
            "preset": "qwen35_narrative", "language": "en", "language_mode": "en", "system_prompt": "do preset"}
    out = run_js(["newStoryBody"], "", f"""
console.log(JSON.stringify({{
  untouched: newStoryBody({json.dumps({**base, "system_prompt_changed": ""})}),
  changed: newStoryBody({json.dumps({**base, "system_prompt": "meu narrador", "system_prompt_changed": "1"})}),
}}));
""")
    assert "system_prompt" not in out["untouched"]
    assert out["changed"]["system_prompt"] == "meu narrador"


@needs_node
def test_narrator_instruction_field_follows_the_preset():
    out = run_js(["presetIsChat", "presetSystemPrompt", "syncNarratorPrompt"], """
const state = { presets: [
  { id: 'classic_2019', settings: { prompt: { mode: 'raw', system_prompt: 'raw prompt' } } },
  { id: 'qwen35_narrative', settings: { prompt: { mode: 'chat', system_prompt: 'qwen prompt' } } },
] };
const field = (value) => ({ value });
const form = { elements: { preset: field('qwen35_narrative'), system_prompt: field(''), system_prompt_changed: field('') } };
const nodes = { 'new-form': form, 'nm-system-label': { hidden: true }, 'nm-system-actions': { hidden: true } };
const $ = (id) => nodes[id];
function refreshPresetGuides() {}  // o guia do preset tem teste próprio (test_assistant_extras_ui.py)
const snap = () => ({ label: nodes['nm-system-label'].hidden, reset: nodes['nm-system-actions'].hidden,
  text: form.elements.system_prompt.value });
""", """
const out = {};
syncNarratorPrompt(); out.chat = snap();
form.elements.preset.value = 'classic_2019'; syncNarratorPrompt(); out.raw = snap();
form.elements.preset.value = 'qwen35_narrative'; form.elements.system_prompt.value = 'meu';
form.elements.system_prompt_changed.value = '1'; syncNarratorPrompt(); out.edited = snap();
console.log(JSON.stringify(out));
""")
    assert out["chat"] == {"label": False, "reset": True, "text": "qwen prompt"}
    assert out["raw"]["label"] is True  # narrador de texto puro não lê instrução de sistema
    assert out["edited"] == {"label": False, "reset": False, "text": "meu"}  # o que o jogador escreveu fica
