"""Layout de celular (etapa 3 do modo remoto): a página aberta num celular pelo
modo remoto, com toque e teclado virtual, sem mudar nada no desktop.

Parte dos testes lê o index.html e o style.css; parte roda funções do web/app.js
no Node com um DOM de mentira (como tests/test_multi_device.py)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.remote import remote_allowed
from app.server import create_app
from app.storage import StorageManager
from conftest import FakeBackend, WordTokenizer

ROOT = Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "web" / "style.css").read_text(encoding="utf-8")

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


# -- página e servidor ---------------------------------------------------------------


def test_viewport_and_home_screen_tags():
    viewport = re.search(r'<meta name="viewport" content="([^"]+)"', HTML).group(1)
    for part in ("width=device-width", "initial-scale=1", "viewport-fit=cover", "interactive-widget=resizes-content"):
        assert part in viewport, part
    assert "maximum-scale" not in viewport and "user-scalable" not in viewport  # zoom continua possível
    for needle in ('<meta name="theme-color" content="#0d0e0b">', 'name="apple-mobile-web-app-capable"',
                   'name="apple-mobile-web-app-status-bar-style"', '<link rel="apple-touch-icon" href="/icon.png">',
                   '<link rel="manifest" href="/static/manifest.json">'):
        assert needle in HTML, needle
    manifest = json.loads((ROOT / "web" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "AI Dungeon Classic" and manifest["display"] == "standalone"
    assert manifest["icons"][0]["src"] == "/icon.png"
    assert "serviceWorker" not in SOURCE  # a rede local é HTTP puro


def test_icon_and_manifest_are_served_and_allowed_for_paired_devices(tmp_path):
    app = create_app(AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"), backend=FakeBackend([]),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "saves", recycle=False))
    client = TestClient(app)
    icon = client.get("/icon.png")
    assert icon.status_code == 200 and icon.headers["content-type"] == "image/png"
    assert icon.content.startswith(b"\x89PNG")
    assert client.get("/static/manifest.json").json()["short_name"]
    # a guarda do modo remoto deixa o celular pareado buscar os dois
    assert remote_allowed("GET", "/icon.png") and remote_allowed("GET", "/static/manifest.json")
    assert not remote_allowed("POST", "/icon.png")


def test_input_and_menu_markup():
    assert 'id="input"' in HTML and 'enterkeyhint="send"' in HTML
    assert 'id="btn-menu" class="phone-only"' in HTML
    # cada item do menu clica num botão do topo que existe (ou abre a folha Opções)
    targets = re.findall(r'data-menu="([^"]+)"', HTML)
    assert set(targets) == {"btn-new", "btn-load", "btn-memory", "options", "btn-assistant", "btn-reasoning",
                            "btn-context", "btn-models", "btn-debug", "btn-remote"}
    for target in targets:
        if target != "options":
            assert f'id="{target}"' in HTML, target
    # no aparelho remoto, Remoto some do menu como some do topo
    assert '<button type="button" data-menu="btn-remote" class="pc-only">' in HTML
    # rótulo curto no celular, nome inteiro para leitores de tela
    for bid, name in (("btn-continue", "Continuar"), ("btn-retry", "Tentar de novo"), ("btn-undo", "Desfazer"),
                      ("btn-edit", "Editar")):
        tag = re.search(rf'<button type="button" id="{bid}"[^>]*>', HTML).group(0)
        assert f'aria-label="{name}"' in tag
    assert 'id="notice-text"' in HTML and 'id="notice-close"' in HTML and 'id="new-text"' in HTML
    assert 'id="tr-bubble-original"' in HTML and 'id="tr-bubble-tools"' in HTML


# -- CSS ---------------------------------------------------------------------------------


def media_blocks(css):
    """[(condição do @media, texto do bloco)], com chaves aninhadas."""
    blocks = []
    for match in re.finditer(r"@media ([^{]+)\{", css):
        depth, i = 1, match.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        blocks.append((match.group(1).strip(), css[match.end():i - 1]))
    return blocks


def test_every_hover_rule_only_applies_with_a_mouse():
    """No toque, um :hover fica "preso" depois do toque: todo :hover mora dentro
    de @media (hover: hover)."""
    total = len(re.findall(r":hover", CSS))
    inside = sum(len(re.findall(r":hover", body)) for cond, body in media_blocks(CSS) if cond == "(hover: hover)")
    assert total > 0 and inside == total


def test_phone_queries_match_between_css_and_js():
    assert 'window.matchMedia("(max-width: 560px)")' in SOURCE
    assert 'window.matchMedia("(pointer: coarse)")' in SOURCE
    conditions = [cond for cond, _ in media_blocks(CSS)]
    assert "(max-width: 560px)" in conditions and "(pointer: coarse)" in conditions
    phone_or_touch = dict(media_blocks(CSS))["(max-width: 560px), (pointer: coarse)"]
    # iOS dá zoom em campos com fonte menor que 16 px
    assert 'input:not([type="checkbox"]):not([type="radio"]), select, textarea { font-size: 16px !important; }' in phone_or_touch
    assert "var(--app-h, 100dvh)" in phone_or_touch
    touch = "\n".join(body for cond, body in media_blocks(CSS) if cond == "(pointer: coarse)")
    assert "min-height: 44px" in touch and "-webkit-tap-highlight-color: transparent" in touch
    assert ".story .versions .ver-btn { min-width: 44px; min-height: 44px;" in touch


def test_phone_layer_only_touches_the_desktop_through_media_queries():
    """Fora das media queries, o que entrou para o celular só existe escondido
    (.phone-only, .label-short, folhas com [hidden]) ou não ocupa espaço (.new-text)."""
    tail = CSS[CSS.index("/* ==== celular e toque"):]
    top_level = tail
    for _, body in media_blocks(tail):
        top_level = top_level.replace(body, "")
    assert ".phone-only { display: none; }" in top_level and ".label-short { display: none; }" in top_level
    assert "margin-bottom: -2rem;" in top_level  # a pílula não muda a altura da coluna


# -- JavaScript ------------------------------------------------------------------------------


def test_code_driven_focus_goes_through_auto_focus():
    """Foco dado pelo código sobe o teclado do celular por cima da narração."""
    assert "input.focus()" not in SOURCE.replace("if (node && !coarsePointer.matches) node.focus();", "")
    for name in ("generate", "setMode", "openMemoryDialog", "restoreInput", "init"):
        assert "autoFocus(" in function(name), name


@needs_node
def test_auto_focus_skips_touch_screens():
    out = run_js(["autoFocus"], """
const calls = [];
const coarsePointer = { matches: false };
const node = { focus() { calls.push('focus'); } };
""", """
autoFocus(node);
coarsePointer.matches = true;
autoFocus(node);
autoFocus(null);
console.log(JSON.stringify(calls));
""")
    assert out == ["focus"]


LAYER_STUBS = """
const log = [];
const classes = { 'left-panel': new Set(), 'right-panel': new Set() };
const hiddenOf = { 'menu-sheet': true, 'options-sheet': true };
const $ = (id) => id in classes
  ? { classList: { contains: (c) => classes[id].has(c), remove: (c) => classes[id].delete(c) } }
  : { get hidden() { return hiddenOf[id]; }, set hidden(v) { hiddenOf[id] = v; }, setAttribute() {} };
const PANELS = { left: { el: 'left-panel' }, right: { el: 'right-panel' } };
const SHEETS = ['menu-sheet', 'options-sheet'];
const state = { ignorePop: false };
let touch = true;
function touchLayout() { return touch; }
function updatePanelButtons() {}
const history = {
  state: null, entries: 1,
  pushState(s) { this.state = s; this.entries += 1; log.push('push'); },
  back() { log.push('back'); },
};
// simula o navegador: o history.back() chega depois, como popstate
function arrive() { history.state = null; onPopState(); }
"""


@needs_node
def test_back_gesture_closes_the_open_layer_with_a_single_history_entry():
    out = run_js(["layerOpen", "closeSheets", "closeLayers", "syncLayerHistory", "onPopState"], LAYER_STUBS, """
const out = {};
classes['right-panel'].add('open'); syncLayerHistory();
hiddenOf['menu-sheet'] = false; syncLayerHistory();  // outra folha por cima: nada de entrada nova
out.opened = log.slice();
// gesto de voltar: fecha tudo, sem history.back() extra
log.length = 0; arrive(); syncLayerHistory();
out.gesture = { log: log.slice(), right: classes['right-panel'].has('open'), menu: hiddenOf['menu-sheet'] };
// fechada pelo ×: a entrada que sobrou sai, e o popstate dela não fecha mais nada
classes['left-panel'].add('open'); syncLayerHistory();
log.length = 0; classes['left-panel'].delete('open'); syncLayerHistory();
out.closedByButton = { log: log.slice(), ignoring: state.ignorePop };
classes['right-panel'].add('open');  // abriu outra antes de o back() chegar
arrive();
out.reopened = { log: log.slice(), right: classes['right-panel'].has('open'), marked: Boolean(history.state) };
// no desktop (mouse e tela larga) o histórico não é tocado
touch = false; log.length = 0; history.state = null;
classes['left-panel'].add('open'); syncLayerHistory();
out.desktop = log.slice();
console.log(JSON.stringify(out));
""")
    assert out["opened"] == ["push"]
    assert out["gesture"] == {"log": [], "right": False, "menu": True}
    assert out["closedByButton"] == {"log": ["back"], "ignoring": True}
    assert out["reopened"] == {"log": ["back", "push"], "right": True, "marked": True}
    assert out["desktop"] == []


@needs_node
def test_new_text_pill_instead_of_pulling_the_reader_down():
    out = run_js(["scrollToEnd", "nearBottom", "noteNewText"], """
const nodes = {
  main: { scrollTop: 0, scrollHeight: 2000, clientHeight: 600 },
  autoscroll: { checked: true },
  'new-text': { hidden: true },
};
const $ = (id) => nodes[id];
""", """
const out = {};
noteNewText(); out.reading = nodes['new-text'].hidden;  // leitor no alto: aparece a pílula
scrollToEnd(true); out.jumped = [nodes.main.scrollTop, nodes['new-text'].hidden];
noteNewText(); out.atEnd = nodes['new-text'].hidden;  // já no fim: nada
nodes.main.scrollTop = 0; nodes.autoscroll.checked = false;
noteNewText(); out.autoscrollOff = nodes['new-text'].hidden;  // rolagem automática desligada: nada
scrollToEnd(); out.offStays = nodes.main.scrollTop;
console.log(JSON.stringify(out));
""")
    assert out == {"reading": False, "jumped": [2000, True], "atEnd": True, "autoscrollOff": True, "offStays": 0}
    # a narração ao vivo gruda no fim só para quem já estava lá
    live = function("renderLiveStory")
    assert "const follow = nearBottom();" in live and "else noteNewText();" in live


def test_enter_on_touch_keyboards():
    bind = SOURCE[SOURCE.index("function bind() {"):SOURCE.index("async function loadInitialStory()")]
    keydown = bind[bind.index('input.addEventListener("keydown"'):bind.index('input.addEventListener("input", autosize);')]
    assert "if (coarsePointer.matches) {" in keydown
    assert 'if (state.mode === "story") return;' in keydown  # quebra de linha no modo Story
    assert "if (!input.value.trim()) {" in keydown  # Enter vazio não manda Continuar
    assert 'input.setAttribute("enterkeyhint", mode === "story" ? "enter" : "send");' in function("setMode")


def test_only_one_side_layer_at_a_time_on_narrow_screens():
    show = function("showView")
    assert 'if (open && narrowScreen.matches) {' in show
    assert '$(PANELS[side === "left" ? "right" : "left"].el).classList.remove("open");' in show
    assert "closeSheets();" in show


def test_info_notices_fade_on_phones_and_errors_stay():
    notice = function("showNotice")
    assert '$("notice-text").textContent = text;' in notice
    assert 'if (kind === "info" && phoneScreen.matches) noticeTimer = setTimeout(hideNotice, NOTICE_INFO_MS);' in notice
