"""Contract tests for language controls without a browser or a running model."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")


def function(name):
    start = SOURCE.index(f"function {name}(")
    if SOURCE[max(0, start - 6):start] == "async ":
        start -= 6
    return SOURCE[start:SOURCE.index("\n}\n", start) + 2]


def run_js(names, setup, expression):
    # The tested functions use the same globals as app.js.
    script = setup + "\n" + "\n".join(function(name) for name in names)
    script += "\n(async () => {\n" + expression + "\n})().catch(e => { console.error(e); process.exit(1); });"
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
    return json.loads(result.stdout)


def test_language_controls_build_mutually_exclusive_requests():
    result = run_js(["languagePatch", "languageMode"], "", """
const modes = ['en', 'direct_pt', 'argos', 'llm'];
console.log(JSON.stringify(modes.map(mode => {
  const patch = languagePatch(mode, 'ollama', 'translator');
  return { mode: languageMode(patch), patch };
})));
""")
    assert [row["mode"] for row in result] == ["en", "direct_pt", "argos", "llm"]
    direct = result[1]["patch"]
    assert direct == {"prompt": {"language": "pt", "mode": "chat"}, "translation": {"enabled": False}}
    for row in [result[0], result[2], result[3]]:
        assert row["patch"]["prompt"]["language"] == "en"
    assert result[3]["patch"]["translation"] == {
        "enabled": True, "engine": "llm", "backend": "ollama", "model": "translator",
    }


@pytest.mark.parametrize("translated,expected_calls", [(False, []), (True, ["Old context."])])
def test_opening_mixed_memory_does_not_translate_portuguese_again(translated, expected_calls):
    setup = """
const calls = [];
const field = value => ({ value, disabled: false, focus() {} });
const elements = {
  title: field(''), memory: field(''), context: field(''),
  memory_language: field(''), context_language: field(''),
};
const submit = { disabled: false };
const nodes = {
  'memory-form': { elements, dataset: {}, querySelector() { return submit; } },
  'memory-lang': {}, 'memory-tokens': {}, 'memory-dialog': { show() {} },
};
const $ = id => nodes[id];
function showView() {}  // a Memória abre no painel direito (sem diálogo por cima da tela)
function autoFocus(node) { node.focus(); }  // no toque o app.js não dá o foco (teclado do celular)
const state = { story: {
  id: 'test', title: 'Title', memory: 'Memória em português.', context: 'Old context.',
  field_languages: { memory: 'pt', context: 'en' },
  settings: { prompt: { language: 'pt' }, translation: { enabled: TRANSLATED } },
} };
async function toPortuguese(text) { calls.push(text); return 'Contexto traduzido.'; }
async function showTokenInfo() {}
""".replace("TRANSLATED", json.dumps(translated))
    out = run_js(["translationOn", "narrationLanguage", "inputLanguage", "openMemoryDialog"], setup, """
await openMemoryDialog();
console.log(JSON.stringify({ calls, memory: elements.memory.value, context: elements.context.value,
  memoryLanguage: elements.memory_language.value, contextLanguage: elements.context_language.value,
  snapshot: state.memoryTarget, submitDisabled: submit.disabled }));
""")
    assert out["calls"] == expected_calls
    assert out["memory"] == "Memória em português."
    assert out["memoryLanguage"] == "pt"
    assert out["context"] == ("Contexto traduzido." if translated else "Old context.")
    assert out["contextLanguage"] == ("pt" if translated else "en")
    assert not out["submitDisabled"]


def test_saving_title_only_preserves_mixed_memory_and_context():
    out = run_js(["memoryPatches"], "", """
const snapshot = { title: 'Old', fields: {
  memory: { text: 'Lembre-se.', language: 'pt' }, context: { text: 'An old tower.', language: 'en' },
}};
const values = { title: 'New', ...snapshot.fields };
console.log(JSON.stringify(memoryPatches(snapshot, values)));
""")
    assert out == [{"title": "New"}]


def test_saving_mixed_edits_sends_only_changed_fields_with_their_languages():
    out = run_js(["memoryPatches"], "", """
const snapshot = { title: 'Title', fields: {
  memory: { text: 'Remember.', language: 'en' }, context: { text: 'Old tower.', language: 'en' },
}};
const values = { title: 'Title', memory: { text: 'Lembre-se.', language: 'pt' },
  context: { text: 'New tower.', language: 'en' } };
console.log(JSON.stringify(memoryPatches(snapshot, values)));
""")
    assert out == [
        {"language": "en", "context": "New tower."},
        {"language": "pt", "canonical": True, "memory": "Lembre-se."},
    ]


def test_memory_language_change_does_not_canonicalize_another_translated_field():
    out = run_js(["memoryPatches"], "", """
const snapshot = { title: 'Title', fields: {
  memory: { text: 'Remember.', language: 'en' }, context: { text: 'Torre antiga.', language: 'pt' },
}};
const values = { title: 'Title', memory: { text: 'Remember.', language: 'pt' },
  context: { text: 'Torre nova.', language: 'pt' } };
console.log(JSON.stringify(memoryPatches(snapshot, values)));
""")
    assert out == [
        {"language": "pt", "context": "Torre nova."},
        {"language": "pt", "canonical": True, "memory": "Remember."},
    ]


@pytest.mark.parametrize("mode,language,translate", [("direct_pt", "pt", False), ("argos", "en", True), ("llm", "en", True), ("en", "en", False)])
def test_new_story_keeps_field_language_separate_from_narration(mode, language, translate):
    raw = {"title": "Nova", "context": "Uma torre.", "opening": "A porta está fechada.", "memory": "",
           "backend": "ollama", "model": "qwen3.5_2b", "preset": "qwen35_narrative",
           "language": "pt", "language_mode": mode, "translation_backend": "ollama", "translation_model": "translator"}
    out = run_js(["newStoryBody"], "", f"console.log(JSON.stringify(newStoryBody({json.dumps(raw)})));")
    assert out["language"] == "pt"
    assert out["context"] == raw["context"] and out["opening"] == raw["opening"]
    assert out["narration_language"] == language and out["translate"] is translate
    assert out["translation_engine"] == ("llm" if mode == "llm" else "argos")


def test_switching_from_direct_portuguese_to_raw_preset_is_explicit():
    out = run_js(["narrationLanguage", "presetIsChat", "preservePresetLanguage"], """
const state = { story: { settings: { prompt: { language: 'pt' } } }, presets: [
  { id: 'classic_2019', settings: { prompt: { mode: 'raw' } } },
  { id: 'qwen35_narrative', settings: { prompt: { mode: 'chat' } } },
] };
""", """
const raw = { reset_to_preset: 'classic_2019' };
const chat = { reset_to_preset: 'qwen35_narrative' };
console.log(JSON.stringify({ rawNotice: preservePresetLanguage(raw, 'classic_2019'), raw,
  chatNotice: preservePresetLanguage(chat, 'qwen35_narrative'), chat }));
""")
    assert out["raw"]["prompt"]["language"] == "en"
    assert "Português direto foi desligado" in out["rawNotice"]
    assert out["chat"]["prompt"]["language"] == "pt"
    assert out["chatNotice"] == ""


@pytest.mark.parametrize("mode,language,translation", [("direct_pt", "pt", False), ("argos", "en", True)])
def test_settings_save_includes_language_mode(mode, language, translation):
    setup = """
const state = { story: { backend: 'ollama' } };
const CHAT_CAPABLE = new Set(['ollama', 'openai', 'anthropic', '9router']);
const fields = [
  { name: 'story.backend', type: 'select', value: 'ollama' },
  { name: 'story.model', type: 'text', value: 'qwen3.5_2b:latest' },
  { name: 'prompt.mode', type: 'select', value: 'chat' },
  { name: 'inference.num_predict', type: 'number', value: '150' },
  { name: 'translation.backend', type: 'select', value: 'ollama' },
  { name: 'translation.model', type: 'text', value: 'translator' },
];
const nodes = { 'settings-form': { elements: fields }, 'st-language-mode': { value: MODE } };
const $ = id => nodes[id];
""".replace("MODE", json.dumps(mode))
    out = run_js(["languagePatch", "readSettings"], setup, "console.log(JSON.stringify(readSettings()));")
    assert out["prompt"]["language"] == language
    assert out["translation"]["enabled"] is translation
    assert out["inference"]["num_predict"] == 150


def test_language_controls_exist_on_both_forms():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="st-language-mode"' in html
    assert 'id="nm-language-mode"' in html
    assert html.count('<option value="direct_pt">Português direto (sem tradutor)</option>') == 2
    assert 'Original (EN)' not in html


@pytest.mark.parametrize("mode,mentions_initial_translation", [("en", False), ("direct_pt", False), ("argos", True), ("llm", True)])
def test_new_story_hint_only_promises_translation_when_enabled(mode, mentions_initial_translation):
    setup = """
const state = { translators: { installed: true } };
const CHAT_CAPABLE = new Set(['ollama']);
const nodes = {
  'new-form': { elements: { language: { value: 'pt' }, backend: { value: 'ollama' }, preset: { value: 'qwen35_narrative' } } },
  'nm-language-mode': { value: MODE }, 'nm-translation': {}, 'nm-translation-hint': {},
};
const $ = id => nodes[id];
function toggleLlmFields() {}
function presetIsChat() { return true; }
""".replace("MODE", json.dumps(mode))
    out = run_js(["languageHint", "updateTranslationHint"], setup, """
updateTranslationHint();
console.log(JSON.stringify({ hint: nodes['nm-translation-hint'].textContent }));
""")
    assert ("textos iniciais em português serão traduzidos" in out["hint"]) is mentions_initial_translation
