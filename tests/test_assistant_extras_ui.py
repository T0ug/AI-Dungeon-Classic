"""Itens que faltavam do desenho do assistente, na página (web/app.js e index.html):
a Depuração de cada resposta, os tokens dos assistentes por API, "O que o assistente
recebe agora", o texto da fila do Ollama e o guia embaixo dos seletores de preset.

As funções do app.js rodam no Node com stubs, como em test_assistant_ui.py."""

from __future__ import annotations

import json
import re

from app.config import PRESET_GUIDE, PRESET_LABELS
from test_assistant_ui import HTML, ROOT, SOURCE, needs_node, run_js

QUEUED = re.search(r'const ASSIST_QUEUED_TEXT = (".*?");', SOURCE).group(1)

DOM = """
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.className = ''; this.textContent = ''; this.open = false; this.listeners = {}; }
  append(...nodes) { this.children.push(...nodes); }
  addEventListener(type, fn) { this.listeners[type] = fn; }
}
const document = { createElement: (tag) => new Node(tag) };
const tree = (node) => ({ tag: node.tag, cls: node.className, text: node.textContent, open: node.open,
  children: node.children.map(tree) });
const state = { debugOpen: new Set() };
const API_BACKENDS = new Set(["openai", "anthropic", "9router"]);
const ASSIST_QUEUED_TEXT = """ + QUEUED + ";\n"

CORRECTED = {
    "id": "m1", "role": "assistant", "content": "Aqui está.",
    "first_raw": 'Aqui está.\n<proposta>{"title": "X",}</proposta>',
    "raw": 'Aqui está.\n<proposta>{"title": "A torre"}</proposta>',
    "debug": [{"role": "user", "content": "[Mensagem automática]", "errors": ["JSON inválido no bloco <proposta>."]},
              {"role": "assistant", "content": '<proposta>{"title": "A torre"}</proposta>'}],
    "usage": {"prompt": 6234, "completion": 410, "calls": 2, "estimated": False, "backend": "openai"},
}


@needs_node
def test_tokens_are_written_the_brazilian_way():
    out = run_js(["formatTokens"], "", """
console.log(JSON.stringify([410, 999, 1500, 6000, 6234, 12500, null].map(formatTokens)));
""")
    assert out == ["410", "999", "1,5 mil", "6 mil", "6,2 mil", "13 mil", "?"]


@needs_node
def test_usage_shows_up_only_for_assistants_that_charge_per_token():
    out = run_js(["formatTokens", "usageText", "usageLine"], DOM, f"""
const m = {json.dumps(CORRECTED)};
const local = {{ ...m, usage: {{ ...m.usage, backend: 'ollama' }} }};
const guessed = {{ ...m, usage: {{ ...m.usage, estimated: true, calls: 1 }} }};
console.log(JSON.stringify({{
  api: usageLine(m), local: usageLine(local), guessed: usageLine(guessed), none: usageLine({{ role: 'assistant' }}),
  text: usageText(m.usage), guessedText: usageText(guessed.usage),
}}));
""")
    assert out["api"] == "6,2 mil tokens enviados e 410 recebidos"
    assert out["local"] == "" and out["none"] == ""  # Ollama não cobra: a contagem fica só na Depuração
    assert out["guessed"].startswith("≈ ")
    assert out["text"] == "6,2 mil tokens enviados e 410 recebidos em 2 chamadas (contagem do modelo)."
    assert "estimativa pelo tamanho do texto" in out["guessedText"] and "chamadas" not in out["guessedText"]


@needs_node
def test_debug_shows_the_first_answer_the_corrections_and_the_tokens():
    out = run_js(["formatTokens", "usageText", "usageLine", "assistantDebugSections", "assistantDebugSummary",
                  "assistantDebugNode", "assistantExtras", "el"], DOM, f"""
const m = {json.dumps(CORRECTED)};
state.debugOpen.add('m1');  // aberta antes de o chat ser redesenhado
const extras = assistantExtras(m).map(tree);
const failed = {{ id: 'm2', role: 'assistant', content: 'x', raw: 'x', proposal_error: ['O modelo não existe.'],
  debug: [{{ role: 'user', errors: ['a'] }}, {{ role: 'assistant', content: 'b' }},
          {{ role: 'user', errors: ['c'] }}, {{ role: 'assistant', content: 'd' }}] }};
console.log(JSON.stringify({{
  titles: assistantDebugSections(m).map((s) => s.title),
  summary: assistantDebugSummary(m), failedSummary: assistantDebugSummary(failed),
  extras,
  user: assistantExtras({{ role: 'user', content: 'oi' }}).length,
  stopped: assistantExtras({{ role: 'assistant', content: '(Resposta interrompida.)', stopped: true }}).length,
  plain: assistantDebugSections({{ raw: 'oi' }}).map((s) => s.title),
}}));
""")
    assert out["titles"] == [
        "Primeira resposta do modelo (bruta)",
        "Correção automática 1: o jogo devolveu estes erros ao modelo",
        "Resposta à correção 1 (bruta)",
        "Resposta final, com o bloco corrigido (bruta)",
        "Tokens",
    ]
    assert out["summary"] == "Depuração · 1 correção"
    assert out["failedSummary"] == "Depuração · 2 correções · proposta recusada"
    usage, details = out["extras"]
    assert usage["cls"] == "as-usage" and usage["text"].startswith("6,2 mil")
    assert details["tag"] == "details" and details["open"] is True  # continua aberta depois de redesenhar
    texts = [c["text"] for c in details["children"]]
    assert texts[0] == "Depuração · 1 correção" and CORRECTED["first_raw"] in texts
    errors = next(c for c in details["children"] if c["tag"] == "ul")
    assert [li["text"] for li in errors["children"]] == ["JSON inválido no bloco <proposta>."]
    assert out["user"] == 0 and out["stopped"] == 0  # pergunta do jogador e resposta interrompida: nada embaixo
    assert out["plain"] == ["Resposta do modelo (bruta)"]


@needs_node
def test_live_text_says_when_the_assistant_waits_for_the_narration():
    out = run_js(["liveBoxText"], DOM, """
console.log(JSON.stringify([liveBoxText({ text: '', queued: true }), liveBoxText({ text: '', queued: false }),
  liveBoxText({ text: 'Olá', queued: true })]));
""")
    assert out[0].startswith("na fila do Ollama") and "narração" in out[0]
    assert out[1] == "o assistente está pensando…" and out[2] == "Olá"


@needs_node
def test_preset_guide_reads_as_a_sentence():
    presets = [{"id": k, "label": PRESET_LABELS.get(k, k), "guide": v} for k, v in PRESET_GUIDE.items()]
    presets.append({"id": "sem_guia", "label": "Sem guia"})
    out = run_js(["lowerFirst", "presetGuideText"], "", f"""
const presets = {json.dumps(presets, ensure_ascii=False)};
console.log(JSON.stringify({{
  all: presets.map((p) => presetGuideText(p.id, presets)),
  unknown: presetGuideText('nada', presets), none: presetGuideText('qwen35_narrative', undefined),
}}));
""")
    texts = out["all"]
    assert texts[-1] == ""  # preset sem guia: nada embaixo do seletor
    for text in texts[:-1]:
        assert text.startswith("Para ") and " Evite " in text, text
    qwen = texts[list(PRESET_GUIDE).index("qwen35_narrative")]
    assert qwen.startswith("Para narradores de chat locais pequenos, de 2B a 4B")
    assert "Evite quando o jogador quer parágrafos longos" in qwen
    assert out["unknown"] == "" and out["none"] == ""


@needs_node
def test_cost_estimate_and_what_the_assistant_receives():
    out = run_js(["formatTokens", "costText", "previewQuery", "promptPreviewNodes", "el"], DOM + """
let choice = { backend: 'openai', model: 'gpt-test' };
const panelChoice = () => choice;
const assistantChoice = () => choice;
state.story = { id: 's1' };
state.assist = { draft: { id: 'd1' } };
""", """
const preview = { tokens: { system: 3100, history: 1000, total: 4100, reply_max: 1500, context: 8192 },
  system: 'Você é o assistente.', messages: [{ role: 'user', content: 'oi' }, { role: 'assistant', content: 'Olá!' }] };
const texts = promptPreviewNodes(preview).map((n) => n.textContent);
const panel = String(previewQuery('panel', false));
const creation = String(previewQuery('creation', true));
choice = null;
console.log(JSON.stringify({ cost: costText(preview.tokens), texts, panel, creation, none: previewQuery('panel', true) }));
""")
    assert "≈ 4,1 mil tokens" in out["cost"] and "até 1,5 mil" in out["cost"] and "cobra por token" in out["cost"]
    texts = out["texts"]
    assert texts[0].startswith("≈ 4,1 mil tokens por mensagem") and "Contexto do Ollama: 8,2 mil tokens." in texts[0]
    assert "Você é o assistente." in texts and "Jogador: oi" in texts and "Assistente: Olá!" in texts
    assert "Conversa enviada (2 mensagens, as mais recentes que cabem)" in texts
    assert out["panel"] == "backend=openai&model=gpt-test&full=0&story_id=s1"
    assert out["creation"] == "backend=openai&model=gpt-test&draft_id=d1"
    assert out["none"] is None


@needs_node
def test_panel_keeps_the_model_the_player_picked():
    """Achado na conferência: a narração começava, o painel era redesenhado e o seletor
    voltava para o modelo antigo da conversa; a mensagem seguinte ia para ele (uma API)."""
    out = run_js(["panelConvKey", "syncPanelModel", "fillPanelModels"], """
const select = { value: '', options: [] };
function fillOptions(sel, list) { sel.options = list.map(([value]) => ({ value })); sel.value = list[0][0]; }
const choices = ['ollama|llama3.2:3b', 'ollama|qwen3.5:4b', 'openai|gpt-test', 'anthropic|claude-x'];  // refazer a lista volta à 1ª
function assistantModelOptions() { return choices.map((value) => ({ value, label: value })); }
const nodes = { 'ap-model': select, 'assistant-panel': { hidden: false } };
const $ = (id) => nodes[id];
let costs = 0;
function updatePanelHint() {}
function refreshAssistantCost() { costs += 1; }
function loadAssistantPrompt() {}
const localStorage = { getItem: () => null };
const ASSIST_MODEL_KEY = 'modelo';
const state = { backends: [], story: { id: 'a' }, assistantConv: { backend: 'openai', model: 'gpt-test' },
  ap: { shownModel: null } };
""", """
const seen = {};
fillPanelModels(); syncPanelModel(); seen.opened = select.value;
select.value = 'ollama|qwen3.5:4b';          // o jogador troca e ainda não mandou nada
syncPanelModel(); seen.redrawn = select.value;  // a narração começou: o painel redesenha
fillPanelModels(); seen.reopened = select.value; // fechou e abriu o painel
state.assistantConv = { backend: 'anthropic', model: 'claude-x' };  // outro aparelho trocou
syncPanelModel(); seen.otherDevice = select.value; seen.costs = costs;
state.story = { id: 'b' }; state.assistantConv = { backend: 'openai', model: 'gpt-test' };  // outra aventura
syncPanelModel(); seen.otherStory = select.value;
state.assistantConv = null; select.value = 'ollama|qwen3.5:4b';  // aventura sem conversa ainda
syncPanelModel(); fillPanelModels(); seen.noConversation = select.value;
console.log(JSON.stringify(seen));
""")
    assert out == {"opened": "openai|gpt-test", "redrawn": "ollama|qwen3.5:4b", "reopened": "ollama|qwen3.5:4b",
                   "otherDevice": "anthropic|claude-x", "costs": 1, "otherStory": "openai|gpt-test",
                   "noConversation": "ollama|qwen3.5:4b"}


def test_page_has_the_new_places():
    for needle in ('id="as-cost"', 'id="ap-cost"', 'id="as-prompt"', 'id="ap-prompt"', 'id="nm-preset-guide"',
                   'id="preset-apply-guide"', "O que o assistente recebe agora"):
        assert needle in HTML, needle
    # a rota que a página chama passa pelo modo remoto (o celular também vê a Depuração)
    assert "assistant/preview" in (ROOT / "app" / "remote.py").read_text(encoding="utf-8")
