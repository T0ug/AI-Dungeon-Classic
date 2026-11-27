"""Etapa 2 do assistente de aventura: Nova aventura → Com IA (web/app.js e index.html).

As funções do app.js rodam no Node com stubs, como em test_multi_device.py."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")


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


BACKENDS = [
    {"id": "ollama", "label": "Ollama", "configured": True, "reachable": True,
     "models": ["aidungeon:latest", "qwen3.5:4b", "llama3.2:3b", "qwen3-base:8b"]},
    {"id": "openai_compat", "label": "/v1/completions", "configured": True, "reachable": True, "models": ["local"]},
    {"id": "openai", "label": "OpenAI", "configured": True, "reachable": True, "models": ["gpt-test"]},
    {"id": "anthropic", "label": "Claude", "configured": False, "reachable": False, "models": []},
]

STUBS = """
const CHAT_CAPABLE = new Set(["ollama", "openai", "anthropic", "9router"]);
function backendLabel(b) { return b.label; }
""" + "\n".join(function(n) for n in ("suggestPreset",))


@needs_node
def test_assistant_models_are_chat_only_and_ordered_as_planned():
    out = run_js(["isChatModelName", "assistantModelOptions"], STUBS, f"""
const backends = {json.dumps(BACKENDS)};
const pick = (narrator) => assistantModelOptions(backends, narrator).map((o) => o.value);
console.log(JSON.stringify({{
  sameAsNarrator: pick({{ backend: 'ollama', model: 'llama3.2:3b' }}),
  gpt2Narrator: pick({{ backend: 'ollama', model: 'aidungeon:latest' }}),
}}));
""")
    # GPT-2, modelo base, /v1/completions e API sem chave nunca aparecem
    assert out["gpt2Narrator"] == ["openai|gpt-test", "ollama|qwen3.5:4b", "ollama|llama3.2:3b"]
    # o mesmo modelo do narrador vem primeiro, depois API, depois os outros locais
    assert out["sameAsNarrator"] == ["ollama|llama3.2:3b", "openai|gpt-test", "ollama|qwen3.5:4b"]


@needs_node
def test_two_different_local_models_get_a_warning():
    out = run_js(["isChatModelName", "assistantModelHint"], STUBS, """
console.log(JSON.stringify({
  clash: assistantModelHint({ backend: 'ollama', model: 'qwen3.5:4b' }, { backend: 'ollama', model: 'llama3.2:3b' }),
  same: assistantModelHint({ backend: 'ollama', model: 'qwen3.5:4b' }, { backend: 'ollama', model: 'qwen3.5:4b' }),
  api: assistantModelHint({ backend: 'openai', model: 'gpt-test' }, { backend: 'ollama', model: 'llama3.2:3b' }),
  gpt2: assistantModelHint({ backend: 'ollama', model: 'qwen3.5:4b' }, { backend: 'ollama', model: 'aidungeon:latest' }),
  none: assistantModelHint(null, null),
}));
""")
    assert "disputam a memória da placa de vídeo" in out["clash"]
    assert out["same"] == "" and out["api"] == ""
    assert "disputam" in out["gpt2"]  # GPT-2 também é carregado pelo Ollama
    assert "Nenhum modelo de chat" in out["none"]


@needs_node
def test_summary_rows_explain_the_proposal():
    proposal = {
        "language_mode": "direct_pt", "preset_reason": "Modelo de 4B: o Qwen 3.5 Narrativa vai melhor.",
        "new_story": {"title": "A torre", "model": "qwen3.5:4b", "backend": "ollama", "preset": "qwen35_narrative",
                      "system_prompt": "x" * 300, "context": "Você é Mira.", "opening": "A maré recua e você",
                      "memory": "", "inference": {"temperature": 0.85, "num_predict": 200},
                      "generation": {"player_agency": "cut"}},
    }
    out = run_js(["proposalSummaryRows"], 'const LANGUAGE_MODE_LABELS = {direct_pt: "português direto"};', f"""
console.log(JSON.stringify(proposalSummaryRows({json.dumps(proposal)}, {{ qwen35_narrative: 'Qwen 3.5 — Narrativa (16k)' }})));
""")
    rows = dict(out)
    assert rows["Narrador"] == "qwen3.5:4b (ollama) · Qwen 3.5 — Narrativa (16k)"
    assert rows["Por que este preset"].startswith("Modelo de 4B")
    assert rows["Idioma"] == "português direto"
    assert rows["Instrução do narrador"].endswith("…") and len(rows["Instrução do narrador"]) == 161
    assert rows["Parâmetros"] == "temperatura 0.85; até 200 tokens por resposta; Strict Player Agency: cut"
    assert "Memória" not in rows  # campo vazio não aparece


@needs_node
def test_new_story_body_carries_the_assistant_conversation_and_parameters():
    raw = {"title": "T", "context": "C", "opening": "O", "memory": "", "backend": "ollama", "model": "qwen3.5:4b",
           "preset": "qwen35_narrative", "language": "en", "language_mode": "en",
           "assistant_draft": "ab" * 16,
           "assistant_params": json.dumps({"inference": {"temperature": 0.85}, "generation": {"min_words": 30}})}
    out = run_js(["newStoryBody"], "", f"console.log(JSON.stringify(newStoryBody({json.dumps(raw)})));")
    assert out["assistant_draft"] == "ab" * 16
    assert out["inference"] == {"temperature": 0.85} and out["generation"] == {"min_words": 30}
    plain = run_js(["newStoryBody"], "", f"console.log(JSON.stringify(newStoryBody({json.dumps({**raw, 'assistant_draft': '', 'assistant_params': ''})})));")
    assert "assistant_draft" not in plain and "inference" not in plain


def test_form_has_manual_and_ai_modes():
    for needle in ('data-new-mode="manual"', 'data-new-mode="ai"', 'id="nm-ai"', 'id="nm-manual"', 'id="as-model"',
                   'id="as-chat"', 'id="as-live"', 'id="as-card"', 'id="as-review"', 'id="as-input"', 'id="as-send"',
                   'id="as-reset"', 'name="assistant_draft"', 'name="assistant_params"', 'id="nm-from-ai"',
                   'id="nm-manual-actions"'):
        assert needle in HTML, needle
    # os campos de sempre continuam dentro do bloco Manual
    manual = HTML[HTML.index('<div id="nm-manual">'):HTML.index('id="nm-manual-actions"')]
    for name in ('name="title"', 'name="context"', 'name="opening"', 'name="memory"', 'name="preset"',
                 'name="system_prompt"', 'id="nm-language-mode"'):
        assert name in manual, name
    assert manual.count("<div") == manual.count("</div>") + 1  # o bloco abre aqui e fecha antes das ações


def test_wiring_of_the_creation_flow():
    assert "if (body.assistant_draft) clearAssistantDraft();" in function("startNewStory")
    assert "setNewMode(state.assist.mode);" in function("openNewDialog")
    fill = function("fillFormFromProposal")
    for needle in ('$("sc-scenario").value = "custom"', 'fillPicker("nm-model", body.backend, body.model)',
                   "form.elements.preset.value = body.preset", 'form.elements.system_prompt_changed.value = body.system_prompt ? "1" : ""',
                   "form.elements.assistant_draft.value", '$("nm-from-ai").hidden = false'):
        assert needle in fill, needle
    send = function("sendAssistantMessage")
    assert '"/api/assistant/drafts"' in send and "/messages`" in send and "fillFormFromProposal(out.message.proposal)" in send
    assert re.search(r"localStorage\.setItem\(ASSIST_DRAFT_KEY", send)
