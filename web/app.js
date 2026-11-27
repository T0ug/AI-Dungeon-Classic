"use strict";

// Estado da página. A história de verdade vive no servidor; aqui só há uma cópia.
const state = {
  story: null,
  display: null, // blocos traduzidos (quando a tradução está ligada)
  mode: "do",
  busy: false,
  editing: false,
  translating: false,
  lastReport: null,
  lastTurnIds: new Set(),
  editTarget: null,
  memoryTarget: null,
  scenarios: null,
  newDialogReady: false,
  composeIndex: null,
  composeCount: 1,
  composeSeq: 0,
  backends: [],
  defaultModel: "aidungeon",
  presets: [],
  translators: null,
  // Tradução sob demanda (clicar num trecho)
  passages: new Map(), // chave → { node, text } dos trechos em inglês na tela
  passageOriginal: new Set(), // chaves que o jogador pediu para ver no original
  passageCache: { storyId: null, entries: {} }, // traduções feitas nesta sessão
  bubbleKey: null,
  passageBusy: false,
  passageBatch: null,
};

const STORY_KEY = "aidc.storyId";
const ORIGINAL_KEY = "aidc.showOriginal";
const CUSTOM = "__custom__";
const CHAT_CAPABLE = new Set(["ollama", "openai", "anthropic", "9router"]);
const $ = (id) => document.getElementById(id);
const storyEl = $("story");
const input = $("input");

const PLACEHOLDERS = {
  en: {
    do: "O que você faz? (ex.: open the door)",
    say: "O que você diz? (ex.: Who are you?)",
    story: "Escreva o que acontece (ex.: Suddenly, a dragon lands.)",
  },
  pt: {
    do: "O que você faz? (ex.: abro a porta devagar)",
    say: "O que você diz? (ex.: Quem é você?)",
    story: "Escreva o que acontece (ex.: De repente, um dragão pousa.)",
  },
};
const MODE_LABEL = { do: "Do", say: "Say", story: "Story", continue: "Continuar", start: "abertura" };

class ApiError extends Error {
  constructor(message, status, data) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

async function api(method, url, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(url, options);
  } catch {
    throw new ApiError("O servidor do jogo não respondeu. Ele ainda está rodando?", 0, null);
  }
  let data = null;
  try { data = await res.json(); } catch { /* sem corpo */ }
  if (!res.ok) {
    let message = data && data.error;
    if (!message && data && Array.isArray(data.detail)) {
      message = "Valores inválidos: " + data.detail.map((d) => `${d.loc.slice(-1)[0]} (${d.msg})`).join("; ");
    }
    throw new ApiError(message || `Erro ${res.status}`, res.status, data);
  }
  return data;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function fillOptions(select, options) {
  select.replaceChildren(...options.map(([value, label, disabled]) => {
    const option = el("option", "", label);
    option.value = value;
    if (disabled) option.disabled = true;
    return option;
  }));
}

function translationOn() {
  const s = state.story && state.story.settings;
  return Boolean(s && s.translation && s.translation.enabled);
}

function narrationLanguage() {
  return state.story?.settings?.prompt?.language === "pt" ? "pt" : "en";
}

function inputLanguage() {
  return translationOn() ? "pt" : narrationLanguage();
}

function languageName(language) {
  return language === "pt" ? "português" : "inglês";
}

function languageMode(settings = {}) {
  if (settings.prompt?.language === "pt") return "direct_pt";
  const tr = settings.translation || {};
  return tr.enabled ? (tr.engine === "llm" ? "llm" : "argos") : "en";
}

function languagePatch(mode, backend, model) {
  if (mode === "direct_pt") return { prompt: { language: "pt", mode: "chat" }, translation: { enabled: false } };
  const translation = { enabled: mode === "argos" || mode === "llm" };
  if (translation.enabled) translation.engine = mode;
  if (mode === "llm" && backend !== undefined) translation.backend = backend;
  if (mode === "llm" && model !== undefined) translation.model = model;
  return { prompt: { language: "en" }, translation };
}

function languageHint(mode, settings) {
  const tr = settings?.translation || {};
  if (mode === "llm" && /translategemma/i.test(tr.model || "")) {
    return "Você escreve em português e o Argos leva para o inglês. O TranslateGemma traduz só a narração, "
      + "em tempo real (na CPU; um parágrafo leva cerca de 1 minuto) — dá para jogar enquanto ele traduz.";
  }
  if (mode === "direct_pt") return "Você escreve em português e o modelo narra em português, sem tradução. Os trechos anteriores mantêm o idioma original.";
  if (mode === "en") return "As próximas ações e respostas usam inglês. Os trechos anteriores mantêm o idioma original.";
  return "Você escreve e lê em português. O tradutor converte as novas ações para inglês e traduz os trechos em inglês para a tela.";
}

function presetIsChat(id) {
  const preset = state.presets.find((p) => p.id === id);
  return preset ? preset.settings?.prompt?.mode === "chat" : !["classic_2019", "modern_base"].includes(id);
}

function preservePresetLanguage(body, preset) {
  if (narrationLanguage() !== "pt") return "";
  body.prompt = { ...(body.prompt || {}), language: presetIsChat(preset) ? "pt" : "en" };
  return presetIsChat(preset) ? "" : " Português direto foi desligado: esse preset usa texto puro em inglês. O histórico anterior foi mantido.";
}

// ---- avisos e estado ocupado ------------------------------------------------

function showNotice(text, kind = "info") {
  const box = $("notice");
  box.textContent = text;
  box.className = `notice ${kind}`;
  box.hidden = false;
}

function hideNotice() {
  $("notice").hidden = true;
}

function setBusy(busy) {
  state.busy = busy;
  $("cursor").hidden = !busy;
  const hasStory = Boolean(state.story && state.story.id);
  const hasTurns = hasStory && state.story.turns.length > 0;
  for (const id of ["btn-new", "btn-empty-new", "btn-load", "btn-models"]) $(id).disabled = busy;
  for (const id of ["btn-continue", "btn-memory", "btn-edit", "btn-preview"]) $(id).disabled = busy || !hasStory;
  // Durante a geração, Enviar vira Parar.
  const send = $("btn-send");
  send.classList.toggle("stop", busy);
  send.textContent = busy ? (state.stopping ? "Parando…" : "Parar") : "Enviar";
  send.title = busy ? "Interrompe o modelo. Pensando: nada é salvo. Narrando: fica o trecho já escrito." : "";
  send.disabled = busy ? Boolean(state.stopping) : !hasStory;
  if (!busy) state.stopping = false;
  $("btn-retry").disabled = busy || !hasTurns;
  $("btn-undo").disabled = busy || !hasTurns;
  input.disabled = busy || !hasStory;
  $("raw-baseline").disabled = busy || !hasStory;
  $("quick-model").disabled = busy || !hasStory;
  $("quick-translation").disabled = busy || !hasStory;
  document.querySelectorAll(".mode").forEach((b) => (b.disabled = busy));
  if (busy) {
    state.reasoningView = "live"; // a nova geração aparece ao vivo no painel
    // um parágrafo traduzido pelo balão volta ao original enquanto recebe a prévia
    if (state.story && storyEl.querySelector("p.translated")) renderStory();
    startLivePoll();
    scrollToEnd(true);
  } else {
    clearLiveStory();
    if (state.passagesHeld) renderStory(); // a geração falhou: devolve as traduções
  }
  renderReasoning();
}

// ---- narração ao vivo na história ----------------------------------------------
// Enquanto o modelo escreve, a ação e a narração em andamento aparecem na própria
// história, no ritmo da geração (o raciocínio fica só no painel). É uma prévia:
// ao terminar, a história é redesenhada com o texto final, já pós-processado.

state.liveSpan = null;
const LIVE_WORD_START = /^[\w"'“‘(]/;

function joinLive(text, piece) {
  if (!text || !piece || /\s$/.test(text) || /^\s/.test(piece)) return text + piece;
  return LIVE_WORD_START.test(piece) ? `${text} ${piece}` : text + piece;
}

// Texto da tentativa em andamento (mais as continuações automáticas dela).
function liveNarration(live) {
  const attempts = live.attempts;
  let start = -1;
  for (let i = attempts.length - 1; i >= 0; i--) {
    if (attempts[i].label.startsWith("tentativa")) { start = i; break; }
  }
  if (start < 0) return { text: "", thinking: false, retry: false };
  let text = "";
  for (const a of attempts.slice(start)) text = joinLive(text, a.content);
  text = text.replace(/<think>[\s\S]*?(<\/think>|$)/gi, "").replace(/^\s+/, "");
  const last = attempts[attempts.length - 1];
  return { text, thinking: Boolean(last.thinking) && !last.content, retry: start > 0 };
}

function clearLiveStory() {
  const ghost = $("live-ghost");
  ghost.replaceChildren();
  ghost.hidden = true;
  if (state.liveSpan) state.liveSpan.remove();
  state.liveSpan = null;
  storyEl.querySelectorAll(".regenerating").forEach((n) => n.classList.remove("regenerating"));
}

function renderLiveStory() {
  const live = liveForStory();
  if (!state.busy || !live || !live.active || !live.action) {
    if (!state.busy) clearLiveStory();
    return;
  }
  const { text, thinking, retry } = liveNarration(live);
  const action = live.action;
  const ghost = $("live-ghost");
  const translated = translationOn() && state.display && !$("show-original").checked;
  ghost.replaceChildren();

  // Tentar de novo: o resultado antigo some enquanto o novo é escrito.
  let inlineTarget = null;
  const turns = state.story.turns || [];
  if (action.replace && turns.length) {
    const lastTurn = turns[turns.length - 1];
    const lastId = lastTurn.id;
    if (translated) {
      // Com tradução, um parágrafo junta vários turnos (abertura, Continuar...): só
      // some se for só deste turno; senão fica, e só o seletor de versões some.
      const unit = [...storyEl.querySelectorAll(":scope > p.narr")]
        .find((n) => (n.dataset.turns || "").split(" ").includes(lastId));
      if (unit && unit.dataset.turns === lastId && lastTurn.mode !== "story") unit.classList.add("regenerating");
      else if (unit) unit.querySelectorAll(`[data-versions-of="${lastId}"]`).forEach((n) => n.classList.add("regenerating"));
    } else {
      // Some só a resposta (e o baseline dela); a ação e o texto Story do jogador ficam.
      const old = [...storyEl.querySelectorAll(`[data-turn="${lastId}"], [data-versions-of="${lastId}"], [data-baseline-of="${lastId}"]`)]
        .filter((n) => !n.classList.contains("act") && !n.classList.contains("user-story"));
      old.forEach((n) => n.classList.add("regenerating"));
      const span = old.find((n) => n.tagName === "SPAN");
      if (span) inlineTarget = span.parentElement;
    }
  } else if (!translated && (action.mode === "continue" || action.mode === "start")) {
    // Continuar e abertura seguem no mesmo parágrafo, como na história final:
    // só se o último elemento for esse parágrafo (um baseline no meio abre outro).
    const lastEl = storyEl.lastElementChild;
    inlineTarget = lastEl && lastEl.matches("p.narr") ? lastEl : null;
  }

  if (!action.replace && (action.mode === "do" || action.mode === "say") && action.text.trim()) {
    ghost.append(el("p", "act", action.text.trim()));
  }
  let host = inlineTarget;
  if (!host) {
    host = el("p", "narr");
    if (!action.replace && action.mode === "story" && action.text.trim()) {
      host.append(el("span", "user-story", action.text.replace(/^\n/, "")));
    }
    ghost.append(host);
  }
  if (!state.liveSpan) state.liveSpan = el("span", "gen live");
  if (state.liveSpan.parentElement !== host) host.append(state.liveSpan);
  // No mesmo parágrafo, separa do texto anterior como a história final faz.
  const previous = host === inlineTarget ? [...host.childNodes].filter((n) => n !== state.liveSpan && !n.classList?.contains("regenerating")).map((n) => n.textContent).join("") : "";
  state.liveSpan.textContent = previous && !/\s$/.test(previous) && LIVE_WORD_START.test(text) ? ` ${text}` : text;

  const note = thinking ? "o modelo está pensando… (o raciocínio aparece no painel Raciocínio)"
    : retry && !text ? "a tentativa anterior foi rejeitada; gerando de novo…"
      : translated ? "prévia em inglês; a tradução aparece quando a narração terminar" : "";
  if (note) ghost.append(el("p", "live-note", note));
  ghost.hidden = !ghost.childNodes.length;
  scrollToEnd();
}

function scrollToEnd(force = false) {
  if (!force && !$("autoscroll").checked) return;
  const main = $("main");
  main.scrollTop = main.scrollHeight;
}

// ---- história ---------------------------------------------------------------

function renderStory() {
  const story = state.story;
  if (state.liveSpan) state.liveSpan.remove(); // volta no próximo renderLiveStory
  storyEl.replaceChildren();
  queueMicrotask(renderLiveStory); // a narração em andamento sobrevive a um redesenho
  state.passages = new Map();
  queueMicrotask(syncPassageBubble); // o balão segue o trecho redesenhado (ou fecha)
  $("empty").hidden = Boolean(story);
  $("story-title").textContent = story ? story.title : "";
  document.title = story ? `${story.title} · AI Dungeon Classic` : "AI Dungeon Classic";
  $("original-toggle").hidden = !translationOn();
  input.placeholder = PLACEHOLDERS[inputLanguage()][state.mode];
  $("story-language").hidden = !story;
  if (!story) return;
  $("story-language").textContent = languageHint(languageMode(story.settings), story.settings);
  if (translationOn() && state.display && !$("show-original").checked) {
    renderTranslated();
    return;
  }

  const known = state.lastTurnIds;
  const fresh = new Set();
  let block = null;
  const newBlock = () => {
    block = el("p", "narr");
    storyEl.append(block);
    return block;
  };
  const mark = (node, turn) => {
    node.dataset.turn = turn.id;
    if (turn.edited) node.classList.add("is-edited");
    return node;
  };
  const gen = (turn, text) => {
    const span = mark(el("span", "gen", text), turn);
    span.lang = turn.result_language || "en";
    span.title = `Texto original em ${languageName(span.lang)}`;
    if (known.size && !known.has(turn.id)) span.classList.add("fresh");
    fresh.add(turn.id);
    return span;
  };
  const showBaseline = $("raw-baseline").checked;
  const baseline = (turn) => {
    if (!showBaseline || !turn.baseline) return;
    storyEl.append(baselineBox(turn));
    block = null; // o texto seguinte começa num parágrafo novo, depois da comparação
  };

  if (story.opening) {
    const opening = el("span", "opening", story.opening);
    opening.lang = story.field_languages?.opening || "en";
    opening.title = `Abertura original em ${languageName(opening.lang)}`;
    opening.dataset.edit = "opening";
    newBlock().append(opening);
  }

  for (const turn of story.turns) {
    if (turn.mode === "do" || turn.mode === "say") {
      const action = mark(el("p", "act", turn.action_formatted.trim()), turn);
      action.lang = turn.action_language || "en";
      action.title = `Ação original em ${languageName(action.lang)}`;
      storyEl.append(action);
      newBlock().append(gen(turn, turn.result.replace(/^\s+/, "")));
    } else if (turn.mode === "story") {
      const action = mark(el("span", "user-story", turn.action_formatted.replace(/^\n/, "")), turn);
      action.lang = turn.action_language || "en";
      newBlock().append(action);
      block.append(gen(turn, turn.result));
    } else {
      // start e continue: o texto segue no mesmo parágrafo
      (block || newBlock()).append(gen(turn, turn.result));
    }
    if (hasVersions(turn)) block.append(versionControl(turn));
    baseline(turn);
  }
  state.lastTurnIds = fresh;
  decoratePassages();
}

// ---- versões de um turno (Tentar de novo guarda todas as respostas) -------------

function hasVersions(turn) {
  return Array.isArray(turn.versions) && turn.versions.length > 1;
}

function versionControl(turn) {
  const total = turn.versions.length;
  const index = Math.min(Math.max(turn.active_version || 0, 0), total - 1);
  const box = el("span", "versions");
  box.dataset.versionsOf = turn.id;
  box.title = "Respostas geradas para este turno. Tentar de novo guarda todas; a escolhida é a que entra no contexto.";
  const button = (label, target, hint) => {
    const b = el("button", "ver-btn", label);
    b.type = "button";
    b.title = hint;
    b.disabled = target < 0 || target >= total || state.busy;
    b.addEventListener("click", (e) => {
      e.stopPropagation(); // não abre a tradução nem a edição do trecho
      selectVersion(turn.id, target);
    });
    return b;
  };
  box.append(button("‹", index - 1, "Resposta anterior"), el("span", "ver-count", `${index + 1}/${total}`),
    button("›", index + 1, "Próxima resposta"));
  box.addEventListener("click", (e) => e.stopPropagation());
  return box;
}

async function selectVersion(turnId, index) {
  if (state.busy || !state.story || !state.story.id) return;
  if ($("edit-dialog").open && state.editTarget && state.editTarget.turnId === turnId) {
    // o formulário de edição mostra a versão atual deste turno: fecha antes de trocar
    if (!canLeave("right", null)) return;
    closeView("edit-dialog");
  }
  try {
    await mutate(() => api("PUT", `/api/stories/${state.story.id}/turns/${turnId}/version`, { index }));
  } catch { /* aviso já exibido */ }
}

function baselineBox(turn) {
  const b = turn.baseline;
  const box = el("div", b.error ? "baseline error" : "baseline");
  box.dataset.baselineOf = turn.id;
  const meta = b.error ? "raw baseline · erro" : `raw baseline · saída bruta da mesma geração · seed ${b.seed}`;
  box.append(el("span", "baseline-label", meta), el("p", "baseline-text", b.error || b.text));
  return box;
}

// ---- tradução sob demanda: clicar num trecho --------------------------------
// Como o "Traduzir" do Chrome: só muda o que aparece na tela. O texto original
// continua sendo o que o modelo recebe.

const PASSAGE_TRANSLATOR_KEY = "aidc.passageTranslator";

// Mesma chave de passage_key (app/translation/display.py): FNV-1a 32 bits + bytes.
function passageKey(text) {
  const bytes = new TextEncoder().encode(text.trim());
  let h = 0x811c9dc5;
  for (const b of bytes) h = Math.imul(h ^ b, 0x01000193) >>> 0;
  return `${bytes.length}-${h.toString(16).padStart(8, "0")}`;
}

function passageMap() {
  const story = state.story;
  if (!story) return {};
  if (state.passageCache.storyId !== story.id) state.passageCache = { storyId: story.id, entries: {} };
  // As traduções desta sessão valem mesmo se um payload antigo chegar depois.
  return { ...(story.passage_translations || {}), ...state.passageCache.entries };
}

function passageLanguage(node) {
  const langs = [node.lang, ...[...node.querySelectorAll("[lang]")].map((n) => n.lang)].filter(Boolean);
  return langs.length && langs.every((l) => l === "pt") ? "pt" : "en";
}

// Durante uma geração, o parágrafo que recebe a narração ao vivo (o último, e o
// do turno refeito no Tentar de novo) fica no original: a prévia em inglês entra
// nele. A tradução volta quando a página redesenha depois da geração.
function paragraphsInPlay() {
  if (!state.busy || !state.story) return new Set();
  const turns = state.story.turns || [];
  const held = new Set();
  const lastEl = storyEl.lastElementChild;
  if (lastEl && lastEl.matches("p.narr")) held.add(lastEl);
  if (turns.length) {
    storyEl.querySelectorAll(`[data-turn="${turns[turns.length - 1].id}"]`).forEach((n) => held.add(n.closest("p")));
  }
  return held;
}

function decoratePassages() {
  const map = passageMap();
  const held = paragraphsInPlay();
  state.passagesHeld = false;
  for (const node of storyEl.querySelectorAll(":scope > p.narr, :scope > p.act")) {
    // O seletor de versões ‹ 1/3 › não faz parte do texto do trecho.
    const controls = [...node.querySelectorAll(".versions")];
    const text = [...node.childNodes].filter((n) => !controls.includes(n)).map((n) => n.textContent).join("").trim();
    if (!text || passageLanguage(node) === "pt") continue;
    const key = passageKey(text);
    node.dataset.passage = key;
    state.passages.set(key, { node, text });
    const translatable = map[key] && !state.editing && !state.passageOriginal.has(key);
    if (translatable && held.has(node)) state.passagesHeld = true;
    if (translatable && !held.has(node)) {
      node.classList.add("translated");
      node.replaceChildren(el("span", node.classList.contains("act") ? "" : "gen", map[key].text), ...controls);
      node.title = `Traduzido por ${map[key].translator}. Clique para ver o original ou trocar o tradutor.`;
    } else if (!state.editing) {
      node.title = "Clique para traduzir este trecho";
    }
  }
}

function passageTranslators(select) {
  const argosReady = !state.translators || state.translators.installed;
  groupOptions(select, modelGroups((b) => CHAT_CAPABLE.has(b.id), "llm|", ""),
    [["argos", argosReady ? "Argos (local)" : "Argos — baixe em Modelos → Tradutores"]]);
  const tr = state.story?.settings?.translation || {};
  const fallback = tr.engine === "llm" && tr.model ? `llm|${tr.backend}|${tr.model}`
    : (argosReady ? "argos" : `llm|${state.story.backend}|${state.story.model}`);
  selectValue(select, localStorage.getItem(PASSAGE_TRANSLATOR_KEY) || fallback);
}

function bubbleStatus(text, kind = "") {
  const status = $("tr-bubble-status");
  status.textContent = text || "";
  status.className = `tr-bubble-status ${kind}`;
  status.hidden = !text;
}

function updatePassageBubble() {
  const entry = passageMap()[state.bubbleKey];
  const shown = entry && !state.passageOriginal.has(state.bubbleKey);
  $("tr-bubble-title").textContent = entry ? `Traduzido por ${entry.translator}` : "Traduzir para português";
  $("tr-bubble-go").textContent = entry ? "Traduzir de novo" : "Traduzir";
  $("tr-bubble-toggle").hidden = !entry;
  $("tr-bubble-toggle").textContent = shown ? "Mostrar original" : "Mostrar tradução";
  $("tr-bubble-all").textContent = state.passageBatch ? "Parar" : "Traduzir todos";
  for (const id of ["tr-bubble-go", "tr-bubble-toggle", "tr-bubble-translator"]) $(id).disabled = state.passageBusy;
}

function placePassageBubble(x, y) {
  const bubble = $("tr-bubble");
  const box = bubble.getBoundingClientRect();
  let top = y + 14;
  if (top + box.height > window.innerHeight - 8) top = Math.max(8, y - box.height - 14);
  const left = Math.min(Math.max(8, x - 40), window.innerWidth - box.width - 8);
  bubble.style.top = `${top}px`;
  bubble.style.left = `${left}px`;
}

function openPassageBubble(node, x, y) {
  state.bubbleKey = node.dataset.passage;
  storyEl.querySelectorAll(".passage-active").forEach((n) => n.classList.remove("passage-active"));
  node.classList.add("passage-active");
  passageTranslators($("tr-bubble-translator"));
  if (!state.passageBusy && !state.passageBatch) bubbleStatus("");
  updatePassageBubble();
  $("tr-bubble").hidden = false;
  placePassageBubble(x, y);
}

function closePassageBubble() {
  $("tr-bubble").hidden = true;
  state.bubbleKey = null;
  storyEl.querySelectorAll(".passage-active").forEach((n) => n.classList.remove("passage-active"));
}

function syncPassageBubble() {
  if ($("tr-bubble").hidden) return;
  const passage = state.passages.get(state.bubbleKey);
  if (!passage) {
    if (!state.passageBatch) closePassageBubble();
    return;
  }
  passage.node.classList.add("passage-active");
  updatePassageBubble();
}

async function translatePassage(key) {
  const passage = state.passages.get(key);
  if (!passage || !state.story) return;
  const value = $("tr-bubble-translator").value;
  localStorage.setItem(PASSAGE_TRANSLATOR_KEY, value);
  const [engine, backend, ...rest] = value.split("|");
  const body = { text: passage.text, tgt: "pt", engine: engine === "llm" ? "llm" : "argos" };
  if (engine === "llm") Object.assign(body, { backend, model: rest.join("|") });
  passage.node.classList.add("loading");
  state.passagesInFlight += 1;
  startTranslationPoll(); // o português aparece no parágrafo enquanto é escrito
  try {
    const out = await api("POST", `/api/stories/${state.story.id}/passages/translate`, body);
    passageMap(); // garante o cache desta aventura
    state.passageCache.entries[out.key] = { text: out.text, translator: out.translator, tgt: out.tgt };
    state.passageOriginal.delete(out.key);
  } finally {
    passage.node.classList.remove("loading");
    state.passagesInFlight = Math.max(0, state.passagesInFlight - 1);
    stopTranslationPoll();
  }
}

async function onPassageTranslate() {
  const key = state.bubbleKey;
  if (!key || state.passageBusy) return;
  state.passageBusy = true;
  bubbleStatus("Traduzindo…");
  updatePassageBubble();
  try {
    await translatePassage(key);
    bubbleStatus("");
  } catch (err) {
    bubbleStatus(err.message, "error");
  } finally {
    state.passageBusy = false;
    renderStory();
  }
}

function onPassageToggle() {
  const key = state.bubbleKey;
  if (!key) return;
  if (state.passageOriginal.has(key)) state.passageOriginal.delete(key);
  else state.passageOriginal.add(key);
  renderStory();
}

async function onPassageTranslateAll() {
  if (state.passageBatch) {
    state.passageBatch.stop = true;
    return;
  }
  state.passageOriginal.clear(); // "traduzir a página": tudo volta a aparecer traduzido
  const map = passageMap();
  const todo = [...state.passages.keys()].filter((k) => !map[k]);
  if (!todo.length) {
    bubbleStatus("Todos os trechos em inglês já estão traduzidos.");
    renderStory();
    return;
  }
  const batch = { stop: false };
  state.passageBatch = batch;
  state.passageBusy = true;
  updatePassageBubble();
  try {
    for (const [i, key] of todo.entries()) {
      if (batch.stop) {
        bubbleStatus(`Parado: ${i} de ${todo.length} trechos traduzidos.`);
        break;
      }
      bubbleStatus(`Traduzindo ${i + 1} de ${todo.length}…`);
      await translatePassage(key);
      renderStory();
    }
    if (!batch.stop) bubbleStatus(`${todo.length} trecho(s) traduzido(s).`);
  } catch (err) {
    bubbleStatus(err.message, "error");
  } finally {
    state.passageBatch = null;
    state.passageBusy = false;
    renderStory();
  }
}

// Com tradução: os blocos vêm prontos do servidor (parágrafos inteiros traduzidos).
function renderTranslated() {
  const story = state.story;
  const byId = Object.fromEntries(story.turns.map((t) => [t.id, t]));
  const known = state.lastTurnIds;
  const fresh = new Set();
  let pending = false;
  for (const unit of state.display) {
    const ids = unit.turn_ids;
    const last = ids[ids.length - 1];
    const text = unit.pt ?? unit.en;
    if (unit.pt == null) pending = true;
    const node = el("p", unit.kind === "act" ? "act" : "narr");
    const span = el("span", unit.kind === "act" ? "" : "gen", unit.kind === "act" ? text : text.replace(/^\s+/, ""));
    node.append(span);
    if (last === "opening") node.dataset.edit = "opening";
    else node.dataset.turn = last;
    node.dataset.turns = ids.join(" "); // todos os turnos deste parágrafo (narração ao vivo)
    if (unit.pt == null) node.classList.add("pending");
    if (unit.key) node.dataset.unitKey = unit.key; // a tradução em andamento aparece aqui
    if (ids.some((id) => byId[id] && byId[id].edited)) node.classList.add("is-edited");
    node.title = unit.en; // passe o mouse para ver o original
    for (const id of ids) {
      if (id === "opening") continue;
      fresh.add(id);
      if (known.size && !known.has(id) && unit.kind !== "act") span.classList.add("fresh");
    }
    if (unit.kind !== "act") {
      for (const id of ids) if (byId[id] && hasVersions(byId[id])) node.append(versionControl(byId[id]));
    }
    storyEl.append(node);
    if ($("raw-baseline").checked && unit.kind !== "act") {
      for (const id of ids) if (byId[id] && byId[id].baseline) storyEl.append(baselineBox(byId[id]));
    }
  }
  state.lastTurnIds = fresh;
  if (pending) ensureTranslations();
}

// Traduz os blocos pendentes. Roda também durante uma geração: com o TranslateGemma
// (lento, na CPU) a narração é traduzida depois da jogada, e o português aparece
// sendo escrito no parágrafo (GET /api/translate-live).
async function ensureTranslations() {
  if (state.translating || !state.story || !state.story.id) return;
  const storyId = state.story.id;
  const pendingKeys = () => new Set((state.display || []).filter((u) => u.pt == null).map((u) => u.key));
  const before = pendingKeys();
  state.translating = true;
  startTranslationPoll();
  let again = false;
  let retryLater = false;
  try {
    // O servidor traduz o bloco mais novo que falta e grava; a página pede o próximo.
    const data = await api("POST", `/api/stories/${storyId}/translate`);
    if (state.story && state.story.id === storyId) {
      // Só as traduções: não mexe no relatório da última geração, no formulário de
      // Configurações nem na rolagem (isto roda sozinho, depois de cada jogada).
      state.story.translations = data.story.translations;
      if (data.display) state.display = data.display;
      renderStory();
      const after = pendingKeys();
      again = !data.error && [...before].some((k) => !after.has(k)); // avançou: pede o próximo bloco
    }
    if (data.error) showNotice(data.error, "warn");
  } catch (err) {
    // 409: outra tradução (de outra aba ou de antes de recarregar) ainda roda.
    if (err.status === 409) retryLater = true;
    else showNotice(err.message, "error");
  } finally {
    state.translating = false;
    if (!retryLater) stopTranslationPoll();
    const pending = Boolean(state.story && state.story.id && state.display && state.display.some((u) => u.pt == null));
    // continua pelo próximo bloco; ou começa a aventura que entrou no lugar
    if (pending && (again || state.story.id !== storyId)) setTimeout(ensureTranslations, 0);
    else if (pending && retryLater) setTimeout(ensureTranslations, 3000);
  }
}

// ---- tradução em andamento (texto parcial) ---------------------------------------

let translationPoll = null;
let translationPollBusy = false;
state.translationVersion = -1;

function startTranslationPoll() {
  if (translationPoll) return;
  translationPoll = setInterval(pollTranslation, 400);
}

state.passagesInFlight = 0; // traduções de trecho (balão) em andamento

function stopTranslationPoll() {
  // A consulta serve à tradução da história e às do balão: só para quando nenhuma roda.
  if (state.translating || state.passagesInFlight > 0) return;
  clearInterval(translationPoll);
  translationPoll = null;
  storyEl.querySelectorAll(".translating").forEach((n) => n.classList.remove("translating"));
}

async function pollTranslation() {
  if (translationPollBusy) return;
  translationPollBusy = true;
  try {
    const d = await api("GET", `/api/translate-live?v=${state.translationVersion}`);
    if (!d.unchanged) {
      state.translationVersion = d.version;
      for (const s of d.streams || []) {
        if (s.text && state.story && s.story_id === state.story.id) showTranslationProgress(s.key, s.text);
      }
    }
  } catch { /* tenta de novo na próxima */ } finally {
    translationPollBusy = false;
  }
}

// Mostra o português parcial no parágrafo que está sendo traduzido.
function showTranslationProgress(key, text) {
  const node = storyEl.querySelector(`[data-unit-key="${key}"]`) || storyEl.querySelector(`[data-passage="${key}"]`);
  if (!node) return;
  let span = node.querySelector(":scope > .tr-progress");
  if (!span) {
    const controls = [...node.querySelectorAll(":scope > .versions")];
    span = el("span", "gen tr-progress");
    node.replaceChildren(span, ...controls);
  }
  node.classList.add("translating");
  span.textContent = text.replace(/^\s+/, "");
}

function applyPayload(data) {
  const previousId = state.story && state.story.id;
  state.story = data.story;
  // Memória e Editar pertencem a uma aventura: não podem salvar na próxima.
  if (previousId !== (state.story && state.story.id)) closeStoryForms();
  state.display = data.display || null;
  state.lastReport = data.report || null;
  if (state.story && state.story.id) localStorage.setItem(STORY_KEY, state.story.id);
  if (state.story && state.story.settings) $("raw-baseline").checked = Boolean(state.story.settings.generation.raw_baseline);
  renderStory();
  renderDebug(state.lastReport);
  fillSettings();
  fillQuickbar();
  refreshContext();
  setBusy(state.busy);
  scrollToEnd();
}

// Executa uma chamada que muda a história, cuidando do estado ocupado.
async function mutate(request, { okMessage, keepInput = true } = {}) {
  if (state.busy) return null;
  hideNotice();
  setBusy(true);
  try {
    const data = await request();
    state.busy = false;
    applyPayload(data);
    if (data.error) showNotice(data.error, "warn");
    else if (okMessage) showNotice(okMessage);
    if (!keepInput && !data.error) {
      input.value = "";
      autosize();
    }
    return data;
  } catch (err) {
    showNotice(err.message, "error");
    if (err.status === 0 || err.status >= 500) refreshStatus();
    throw err;
  } finally {
    setBusy(false);
  }
}

// ---- ações do jogador -------------------------------------------------------

async function generate(kind) {
  if (state.busy || !state.story) return;
  const text = input.value;
  if (kind === "act" && !text.trim()) kind = "continue"; // Enter vazio = continuar, como no original
  const id = state.story.id;
  const request = {
    retry: () => api("POST", `/api/stories/${id}/retry`),
    continue: () => api("POST", `/api/stories/${id}/act`, { mode: "continue", text: "" }),
    act: () => api("POST", `/api/stories/${id}/act`, { mode: state.mode, text }),
  }[kind];
  try {
    await mutate(request, { keepInput: kind !== "act" });
  } catch { /* aviso já exibido */ }
  input.focus();
}

// Botão Parar: o servidor interrompe a geração; a resposta da jogada chega em
// seguida (com o trecho já narrado, ou sem turno novo se o modelo só pensava).
async function stopGeneration() {
  if (!state.busy || state.stopping) return;
  state.stopping = true;
  setBusy(true);
  try {
    const r = await api("POST", "/api/stop");
    if (!r || !r.stopping) { // nada rodando no servidor: o botão volta a ser Parar
      state.stopping = false;
      setBusy(state.busy);
    }
  } catch (err) {
    state.stopping = false;
    setBusy(state.busy);
    showNotice(err.message, "error");
  }
}

async function undo() {
  if (!state.story) return;
  try {
    await mutate(() => api("POST", `/api/stories/${state.story.id}/undo`), { okMessage: "Último turno desfeito." });
  } catch { /* aviso já exibido */ }
}

function setMode(mode) {
  state.mode = mode;
  document.querySelectorAll(".mode").forEach((b) => {
    const active = b.dataset.mode === mode;
    b.classList.toggle("active", active);
    b.setAttribute("aria-checked", String(active));
  });
  input.placeholder = PLACEHOLDERS[inputLanguage()][mode];
  input.focus();
}

function autosize() {
  input.style.height = "auto";
  input.style.height = `${input.scrollHeight}px`;
}

// ---- edição -----------------------------------------------------------------

function toggleEditing(force) {
  state.editing = force !== undefined ? force : !state.editing;
  $("btn-edit").setAttribute("aria-pressed", String(state.editing));
  storyEl.classList.toggle("editing", state.editing);
  closePassageBubble();
  renderStory(); // a edição mostra sempre o texto original
  if (state.editing) showNotice("Modo de edição: clique num trecho da história para alterá-lo.");
  else hideNotice();
}

function displayTextFor(turnId) {
  if (!state.display) return "";
  const unit = state.display.find((u) => u.kind !== "act" && u.turn_ids.includes(turnId));
  return unit ? unit.pt || "" : "";
}

function openEditDialog(key) {
  const story = state.story;
  if (!story || state.busy) return;
  if (!canLeave("right", "edit-dialog")) return; // outro trecho com texto não salvo aberto
  const form = $("edit-form");
  let target;
  if (key === "opening") {
    const start = story.turns[0] && story.turns[0].mode === "start" ? story.turns[0] : null;
    target = {
      kind: "opening",
      turnId: start ? start.id : null,
      title: "Editar abertura",
      actionCaption: `Abertura original (${languageName(story.field_languages?.opening)})`,
      actionLanguage: story.field_languages?.opening || "en",
      action: story.opening,
      showResult: Boolean(start),
      resultCaption: `Continuação original (${languageName(start?.result_language)})`,
      resultLanguage: start?.result_language || "en",
      result: start ? start.result.trim() : "",
      later: start ? story.turns.length - 1 : 0,
    };
  } else {
    const index = story.turns.findIndex((t) => t.id === key);
    if (index < 0) return;
    const turn = story.turns[index];
    if (turn.mode === "start") return openEditDialog("opening");
    const hasAction = ["do", "say", "story"].includes(turn.mode);
    target = {
      kind: "turn",
      turnId: turn.id,
      title: `Editar turno ${index} (${MODE_LABEL[turn.mode]})`,
      hasAction,
      actionCaption: `${turn.mode === "story" ? "Trecho escrito por você" : "Ação (o marcador > é colocado automaticamente)"} · ${languageName(turn.action_language)}`,
      actionLanguage: turn.action_language || "en",
      action: turn.mode === "story" ? turn.action_formatted.replace(/^\n/, "") : turn.action_formatted.trim().replace(/^>\s*/, ""),
      showResult: true,
      resultCaption: `Resultado original (${languageName(turn.result_language)})`,
      resultLanguage: turn.result_language || "en",
      result: turn.result.trim(),
      later: story.turns.length - 1 - index,
    };
  }
  target.storyId = story.id;
  // a versão (Tentar de novo) que o formulário mostra: salvar só vale para ela
  const shown = story.turns.find((t) => t.id === target.turnId);
  target.version = shown ? shown.active_version || 0 : 0;
  delete form.dataset.dirty;
  state.editTarget = target;

  $("edit-title").textContent = target.title;
  $("edit-action-label").hidden = target.kind === "turn" && !target.hasAction;
  $("edit-action-caption").textContent = target.actionCaption;
  form.elements.action.value = target.action;
  form.elements.action_language.value = target.actionLanguage;
  $("edit-result-label").hidden = !target.showResult;
  $("edit-result-caption").textContent = target.resultCaption;
  form.elements.result.value = target.result;
  form.elements.result_language.value = target.resultLanguage;
  const pt = translationOn() && target.kind === "turn";
  $("edit-pt").hidden = !pt;
  form.elements.result_pt.value = "";
  $("edit-pt-shown").textContent = pt ? `Na tela: ${displayTextFor(target.turnId) || "(sem tradução ainda)"}` : "";
  $("edit-after").hidden = target.later === 0;
  $("edit-after-legend").textContent = `${target.later} turno(s) depois deste`;
  form.elements.after.value = "keep";
  $("edit-error").hidden = true;
  showView("edit-dialog");
  const first = target.kind === "turn" && !target.hasAction ? form.elements.result : form.elements.action;
  first.focus();
}

async function saveEdit(event) {
  event.preventDefault();
  const form = $("edit-form");
  const target = state.editTarget;
  if (!target || !state.story || state.story.id !== target.storyId) {
    closeView("edit-dialog"); // a aventura mudou desde que o formulário abriu
    return;
  }
  const current = target.turnId && state.story.turns.find((t) => t.id === target.turnId);
  if (current && (current.active_version || 0) !== target.version) {
    // Trocou a versão com o formulário aberto: salvar gravaria por cima da outra.
    $("edit-error").textContent = "A resposta exibida foi trocada por outra versão. Feche e abra a edição de novo.";
    $("edit-error").hidden = false;
    return;
  }
  if (state.busy) {
    $("edit-error").textContent = "Aguarde a geração em andamento terminar para salvar.";
    $("edit-error").hidden = false;
    return;
  }
  const id = state.story.id;
  const discard = target.later > 0 && form.elements.after.value === "discard";
  const action = form.elements.action.value;
  const result = form.elements.result.value;
  const resultPt = form.elements.result_pt.value.trim();
  const actionLanguage = form.elements.action_language.value;
  const resultLanguage = form.elements.result_language.value;
  const actionChanged = action.trim() !== target.action.trim() || actionLanguage !== target.actionLanguage;
  const resultChanged = result.trim() !== target.result.trim() || resultLanguage !== target.resultLanguage;

  const steps = [];
  if (target.kind === "opening") {
    if (actionChanged) steps.push(() => api("PATCH", `/api/stories/${id}`, { opening: action, language: actionLanguage, canonical: true }));
    if (target.turnId && (resultChanged || discard)) {
      const body = { discard_after: discard, version: target.version };
      if (resultChanged) Object.assign(body, { result, result_language: resultLanguage });
      steps.push(() => api("PUT", `/api/stories/${id}/turns/${target.turnId}`, body));
    }
  } else if (actionChanged || resultChanged || discard || resultPt) {
    const body = { discard_after: discard, version: target.version };
    if (resultPt) body.result_pt = resultPt;
    else if (resultChanged) Object.assign(body, { result, result_language: resultLanguage });
    if (target.hasAction && actionChanged) Object.assign(body, { action, action_language: actionLanguage });
    steps.push(() => api("PUT", `/api/stories/${id}/turns/${target.turnId}`, body));
  }
  if (!steps.length) {
    closeView("edit-dialog");
    return;
  }
  try {
    const saved = await mutate(async () => {
      let data;
      for (const step of steps) data = await step();
      return data;
    }, { okMessage: discard ? "Trecho salvo. Os turnos seguintes foram descartados." : "Trecho salvo." });
    if (saved) closeView("edit-dialog");
  } catch (err) {
    $("edit-error").textContent = err.message;
    $("edit-error").hidden = false;
  }
}

// ---- memória ----------------------------------------------------------------

async function showTokenInfo(target) {
  target.textContent = "";
  try {
    const p = await api("GET", `/api/stories/${state.story.id}/preview`);
    target.textContent = `Próximo prompt: ${p.prompt_tokens} de ${p.budget} tokens, com ${p.included_turns.length} turno(s) no contexto.`;
  } catch (err) {
    target.textContent = err.message;
  }
}

async function toPortuguese(text) {
  if (!text || !text.trim()) return "";
  const out = await api("POST", "/api/translate", { text, src: "en", tgt: "pt", story_id: state.story.id });
  return out.text;
}

async function openMemoryDialog() {
  const story = state.story;
  if (!story || !story.id) return;
  const form = $("memory-form");
  const translate = translationOn();
  delete form.dataset.dirty;
  const snapshot = { storyId: story.id, title: story.title || "", fields: {} };
  state.memoryTarget = snapshot;
  $("memory-lang").hidden = false;
  $("memory-lang").textContent = translate
    ? "Os campos traduzidos aparecem em português. Confira o idioma de cada campo; somente alterações serão salvas."
    : "Os textos são mantidos no idioma original. Se reescrever um campo em outro idioma, ajuste o seletor desse campo.";
  form.elements.title.value = story.title || "";
  for (const name of ["memory", "context"]) {
    form.elements[name].value = story[name] || "";
    form.elements[`${name}_language`].value = story[name] ? story.field_languages?.[name] || "en" : inputLanguage();
    form.elements[name].disabled = translate;
    form.elements[`${name}_language`].disabled = translate;
  }
  showView("memory-dialog");
  form.elements.memory.focus();
  showTokenInfo($("memory-tokens"));
  const submit = form.querySelector('[type="submit"]');
  submit.disabled = true;
  if (translate) {
    // mostra em português: o original que o jogador escreveu ou uma tradução
    for (const name of ["memory", "context"]) {
      if ((story.field_languages?.[name] || "en") === "pt") continue;
      const source = story.sources && story.sources[name];
      if (source) {
        form.elements[name].value = source;
        form.elements[`${name}_language`].value = "pt";
      }
      else if (story[name]) {
        try {
          const translated = await toPortuguese(story[name]);
          if (state.memoryTarget !== snapshot) return;
          form.elements[name].value = translated;
          form.elements[`${name}_language`].value = "pt";
        } catch { /* fica em inglês */ }
      } else {
        form.elements[`${name}_language`].value = "pt";
      }
    }
  }
  if (state.memoryTarget !== snapshot) return;
  for (const name of ["memory", "context"]) {
    snapshot.fields[name] = { text: form.elements[name].value, language: form.elements[`${name}_language`].value };
    form.elements[name].disabled = false;
    form.elements[`${name}_language`].disabled = false;
  }
  submit.disabled = false;
}

function memoryPatches(snapshot, values) {
  const patches = [];
  for (const language of ["en", "pt"]) {
    for (const canonical of [false, true]) {
      const patch = { language };
      if (canonical) patch.canonical = true;
      for (const name of ["memory", "context"]) {
        const before = snapshot.fields[name];
        const current = values[name];
        const changedLanguage = current.language !== before.language;
        if (current.language === language && changedLanguage === canonical && (current.text !== before.text || changedLanguage)) patch[name] = current.text;
      }
      if (Object.keys(patch).some((key) => key === "memory" || key === "context")) patches.push(patch);
    }
  }
  if (values.title !== snapshot.title) {
    if (!patches.length) patches.push({});
    patches[0].title = values.title;
  }
  return patches;
}

async function saveMemory(event) {
  event.preventDefault();
  const form = $("memory-form");
  const snapshot = state.memoryTarget;
  if (!snapshot || !snapshot.fields.memory || !snapshot.fields.context) return;
  if (!state.story || state.story.id !== snapshot.storyId) {
    closeView("memory-dialog"); // a aventura mudou desde que o formulário abriu
    return;
  }
  if (state.busy) {
    showNotice("Aguarde a geração em andamento terminar para salvar a memória.", "warn");
    return;
  }
  const values = { title: form.elements.title.value };
  for (const name of ["memory", "context"]) values[name] = {
    text: form.elements[name].value, language: form.elements[`${name}_language`].value,
  };
  const patches = memoryPatches(snapshot, values);
  closeView("memory-dialog");
  if (!patches.length) return;
  const id = state.story.id;
  try {
    const data = await mutate(async () => {
      let result;
      for (const patch of patches) result = await api("PATCH", `/api/stories/${id}`, patch);
      return result;
    });
    if (data && !data.error) {
      const info = el("span");
      await showTokenInfo(info);
      showNotice(`Memória salva. ${info.textContent}`);
    }
  } catch { /* aviso já exibido */ }
}

// ---- carregar, exportar e importar ------------------------------------------

function formatDate(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}

async function openLoadDialog() {
  const list = $("load-list");
  const current = state.story && state.story.id;
  list.replaceChildren(el("li", "empty-row", "Carregando…"));
  $("export-row").hidden = !current;
  if (current) {
    $("export-txt").href = `/api/stories/${current}/export?format=txt`;
    $("export-json").href = `/api/stories/${current}/export?format=json`;
  }
  showView("load-dialog");
  try {
    renderLoadList(await api("GET", "/api/stories"));
  } catch (err) {
    list.replaceChildren(el("li", "empty-row", err.message));
  }
}

function renderLoadList(items) {
  const list = $("load-list");
  const current = state.story && state.story.id;
  list.replaceChildren();
  if (!items.length) list.append(el("li", "empty-row", "Nenhuma aventura salva."));
  for (const item of items) {
    const isCurrent = item.id === current;
    const open = el("button", "open-btn");
    open.type = "button";
    open.append(
      el("span", isCurrent ? "current" : "", item.title + (isCurrent ? " (aberta)" : "")),
      el("span", "meta", `${item.turns} turno(s) · ${formatDate(item.updated_at)}`),
    );
    open.addEventListener("click", () => loadStory(item.id));
    const remove = el("button", "del-btn", "Apagar");
    remove.type = "button";
    remove.title = "Manda a aventura para a Lixeira do Windows";
    remove.addEventListener("click", () => deleteStory(item));
    const li = el("li");
    li.append(open, remove);
    list.append(li);
  }
}

async function deleteStory(item) {
  if (state.busy) return;
  const question = `Apagar a aventura "${item.title}"?\n\nEla vai para a Lixeira do Windows, de onde dá para restaurar.`;
  if (!window.confirm(question)) return;
  try {
    const result = await api("DELETE", `/api/stories/${item.id}`);
    if (state.story && state.story.id === item.id) {
      // era a aventura aberta: abre a mais recente que sobrou (ou a tela vazia)
      localStorage.removeItem(STORY_KEY);
      state.story = null;
      closeStoryForms();
      state.display = null;
      state.lastTurnIds = new Set();
      const latest = await api("GET", "/api/stories/latest");
      if (latest.story) applyPayload(latest);
      else {
        renderStory();
        renderDebug(null);
        fillQuickbar();
        setBusy(false);
      }
    }
    renderLoadList(result.stories);
    showNotice(`Aventura "${item.title}" apagada (foi para: ${result.where}).`);
  } catch (err) {
    showNotice(err.message, "error");
  }
}

async function loadStory(id) {
  if (state.busy) return;
  try {
    const data = await api("GET", `/api/stories/${id}`);
    closeView("load-dialog");
    state.lastTurnIds = new Set();
    toggleEditing(false);
    applyPayload(data);
    hideNotice();
    scrollToEnd(true);
    refreshStatus();
  } catch (err) {
    showNotice(err.message, "error");
  }
}

async function importStory(event) {
  const file = event.target.files[0];
  event.target.value = ""; // permite importar o mesmo arquivo de novo
  if (!file || state.busy) return;
  let data;
  try {
    data = JSON.parse(await file.text());
  } catch {
    showNotice("Esse arquivo não é um JSON válido.", "error");
    return;
  }
  try {
    const result = await api("POST", "/api/stories/import", data);
    closeView("load-dialog");
    state.lastTurnIds = new Set();
    toggleEditing(false);
    applyPayload(result);
    showNotice(`Aventura importada: ${result.story.title}.`);
    scrollToEnd(true);
  } catch (err) {
    showNotice(err.message, "error");
  }
}

// ---- backends e seletores de modelo -------------------------------------------

// Cópia de suggest_preset (app/config.py): mantenha as duas iguais.
function suggestPreset(model, backend) {
  const name = model || "";
  if (["openai", "anthropic", "9router"].includes(backend)) return "api_chat";
  if (/aidungeon|gpt-?2/i.test(name)) return "classic_2019";
  if (backend === "openai_compat") return "modern_base"; // só texto puro
  if (/wayfarer|latitudegames|muse|harbinger|hearthfire|equinox/i.test(name)) return "wayfarer";
  if (/base/i.test(name)) return "modern_base";
  if (backend === "ollama" && /qwen3[._-]5/i.test(name)) return "qwen35_narrative";
  return "local_chat";
}

function backendLabel(b) {
  if (!b.configured) return `${b.label} (sem chave)`;
  if (!b.reachable) return `${b.label} (fora do ar)`;
  return b.label;
}

async function loadMeta(refresh = false) {
  try {
    const [backends, presets] = await Promise.all([
      api("GET", `/api/backends${refresh ? "?refresh=1" : ""}`),
      api("GET", "/api/presets"),
    ]);
    state.backends = backends.backends;
    state.defaultModel = backends.default_model;
    state.presets = presets.presets;
  } catch {
    return; // as listas ficam como estavam; os campos aceitam texto livre
  }
  document.querySelectorAll(".backend-select").forEach((select) => {
    const value = select.value;
    const list = select.classList.contains("chat-only") ? state.backends.filter((b) => CHAT_CAPABLE.has(b.id)) : state.backends;
    fillOptions(select, list.map((b) => [b.id, backendLabel(b)]));
    if (value && list.some((b) => b.id === value)) select.value = value;
    if (select.dataset.picker) fillPicker(select.dataset.picker, select.value);
  });
  document.querySelectorAll(".preset-select").forEach((select) => {
    const value = select.value;
    fillOptions(select, state.presets.map((p) => [p.id, p.label]));
    if (value) select.value = value;
  });
  fillQuickbar();
}

function picker(id) {
  const root = $(id);
  return { select: root.querySelector(".model-select"), input: root.querySelector(".model-custom") };
}

function fillPicker(id, backendId, value) {
  const { select, input: box } = picker(id);
  const backend = state.backends.find((b) => b.id === backendId);
  const options = [];
  if (!backend) options.push(["", "—", true]);
  else if (!backend.configured) options.push(["", "configure a chave em Modelos → Provedores", true]);
  else if (!backend.reachable) options.push(["", `${backend.label} fora do ar`, true]);
  else if (!backend.models.length) options.push(["", "nenhum modelo encontrado", true]);
  for (const m of backend ? backend.models : []) {
    const label = backend.labels && backend.labels[m];
    options.push([m, label && label !== m ? `${label} — ${m}` : m]);
  }
  options.push([CUSTOM, "Outro (digitar)…"]);
  fillOptions(select, options);
  setPickerValue(id, value !== undefined ? value : box.value);
}

function setPickerValue(id, value) {
  const { select, input: box } = picker(id);
  const values = [...select.options].map((o) => o.value).filter((v) => v && v !== CUSTOM);
  const match = values.find((v) => v === value || v === `${value}:latest` || `${v}:latest` === value);
  if (match) {
    select.value = match;
    box.value = match;
    box.hidden = true;
  } else if (value) {
    select.value = CUSTOM;
    box.value = value;
    box.hidden = false;
  } else {
    const first = values[0] || "";
    select.value = first || CUSTOM;
    box.value = first;
    box.hidden = Boolean(first);
  }
}

function bindPicker(id, onChange) {
  const { select, input: box } = picker(id);
  select.addEventListener("change", () => {
    if (select.value === CUSTOM) {
      box.hidden = false;
      box.value = "";
      box.focus();
    } else {
      box.hidden = true;
      box.value = select.value;
    }
    if (onChange) onChange(box.value);
  });
  box.addEventListener("input", () => onChange && onChange(box.value));
}

// ---- troca rápida de modelo e tradutor (embaixo da caixa de texto) ------------

function groupOptions(select, groups, extra = []) {
  // groups: [{label, options: [[value, label]]}]; extra: opções soltas no começo
  select.replaceChildren();
  for (const [value, label] of extra) {
    const option = el("option", "", label);
    option.value = value;
    select.append(option);
  }
  for (const group of groups) {
    if (!group.options.length) continue;
    const node = document.createElement("optgroup");
    node.label = group.label;
    for (const [value, label] of group.options) {
      const option = el("option", "", label);
      option.value = value;
      node.append(option);
    }
    select.append(node);
  }
}

function modelGroups(filter, prefix, current) {
  // Lista os modelos de cada backend acessível; garante que o atual apareça.
  const groups = [];
  for (const b of state.backends.filter(filter)) {
    if (!b.configured || !b.reachable) continue;
    const options = b.models.map((m) => [`${prefix}${b.id}|${m}`, (b.labels && b.labels[m] !== m && b.labels[m]) || m]);
    groups.push({ id: b.id, label: b.label, options });
  }
  if (current) {
    const [backendId, model] = current.split("|").slice(-2);
    const exists = groups.some((g) => g.options.some(([v]) => v === current || v === `${current}:latest`));
    if (!exists && model) {
      let group = groups.find((g) => g.id === backendId);
      if (!group) {
        const b = state.backends.find((x) => x.id === backendId);
        group = { id: backendId, label: b ? b.label : backendId, options: [] };
        groups.push(group);
      }
      group.options.unshift([current, `${model} (atual)`]);
    }
  }
  return groups;
}

function selectValue(select, value) {
  const values = [...select.options].map((o) => o.value);
  select.value = values.includes(value) ? value : (values.includes(`${value}:latest`) ? `${value}:latest` : values[0]);
}

function fillQuickbar() {
  const story = state.story;
  const bar = $("quickbar");
  bar.hidden = !(story && story.id && story.settings);
  if (bar.hidden) return;
  const current = `${story.backend}|${story.model}`;
  const modelSelect = $("quick-model");
  groupOptions(modelSelect, modelGroups(() => true, "", current));
  selectValue(modelSelect, current);

  const tr = story.settings.translation || {};
  const argosReady = !state.translators || state.translators.installed;
  const trSelect = $("quick-translation");
  const trCurrent = narrationLanguage() === "pt" ? "direct_pt" : !tr.enabled ? "off" : (tr.engine === "llm" ? `llm|${tr.backend}|${tr.model}` : "argos");
  groupOptions(
    trSelect,
    modelGroups((b) => CHAT_CAPABLE.has(b.id), "llm|", trCurrent.startsWith("llm|") ? trCurrent : ""),
    [["off", "Inglês direto"], ["direct_pt", "Português direto (sem tradutor)"],
      ["argos", argosReady ? "Português com Argos" : "Português com Argos — baixe em Modelos"]],
  );
  selectValue(trSelect, trCurrent);
}

async function onQuickModelChange() {
  const story = state.story;
  const [backend, ...rest] = $("quick-model").value.split("|");
  const model = rest.join("|");
  if (!story || !model || (backend === story.backend && model === story.model)) return;
  const body = { backend, model };
  const preset = suggestPreset(model, backend);
  let message = `Modelo trocado para ${model}.`;
  if (preset !== story.settings.preset) {
    body.reset_to_preset = preset;
    const label = (state.presets.find((p) => p.id === preset) || {}).label || preset;
    message += ` Preset trocado para "${label}" (os parâmetros estão em Depuração → Configurações).`;
    message += preservePresetLanguage(body, preset);
  }
  await saveSettings(body, message);
}

async function onQuickTranslationChange() {
  const value = $("quick-translation").value;
  let patch;
  if (value === "direct_pt") {
    if (!CHAT_CAPABLE.has(state.story.backend) || !presetIsChat(suggestPreset(state.story.model, state.story.backend))) {
      showNotice("Português direto precisa de um modelo de chat. Escolha o Qwen ou outro modelo de chat primeiro.", "warn");
      fillQuickbar();
      return;
    }
    patch = languagePatch("direct_pt");
  } else if (value === "off" || value === "argos") patch = languagePatch(value === "off" ? "en" : "argos");
  else {
    const [, backend, ...rest] = value.split("|");
    patch = languagePatch("llm", backend, rest.join("|"));
  }
  const mode = value === "off" ? "en" : value.startsWith("llm|") ? "llm" : value;
  await saveSettings(patch, languageHint(mode, { translation: patch.translation }));
}

function toggleLlmFields(scope) {
  const engine = scope.querySelector(".language-mode") || scope.closest("form")?.querySelector(".language-mode");
  scope.querySelectorAll("[data-llm-only]").forEach((n) => (n.hidden = !engine || engine.value !== "llm"));
}

function updateSettingsLanguage() {
  const form = $("settings-form");
  const mode = $("st-language-mode").value;
  if (mode === "direct_pt") form.elements["prompt.mode"].value = "chat";
  $("st-language-hint").textContent = languageHint(mode);
  toggleLlmFields(form);
  toggleChatFields();
}

function toggleChatFields() {
  const mode = $("settings-form").elements["prompt.mode"];
  document.querySelectorAll("#settings-form [data-chat-only]").forEach((n) => (n.hidden = mode.value !== "chat"));
}

// ---- aba Modelos: modelos locais, provedores e tradutores ----------------------

let pullTimer = null;
let translatorTimer = null;

function formatBytes(bytes) {
  if (!bytes && bytes !== 0) return "";
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  return `${Math.round(bytes / 1e6)} MB`;
}

function modelsError(message) {
  $("models-error").textContent = message || "";
  $("models-error").hidden = !message;
}

function selectModelsTab(name) {
  document.querySelectorAll("[data-mtab]").forEach((t) => {
    const active = t.dataset.mtab === name;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll("[data-mpanel]").forEach((p) => (p.hidden = p.dataset.mpanel !== name));
  modelsError("");
  if (name === "local") refreshModels();
  else if (name === "providers") renderProviders();
  else refreshTranslators();
}

async function refreshOllamaLine() {
  try {
    const info = await api("GET", "/api/ollama");
    const parts = [info.reachable ? `Ollama ${info.version || ""}`.trim() : "Ollama fora do ar", info.label];
    if (info.url) parts.push(info.url);
    $("ollama-line").textContent = parts.join(" · ");
    $("btn-ollama-start").hidden = info.reachable || !["missing", "failed"].includes(info.mode);
    if (info.error && !info.reachable) modelsError(info.error);
    return info;
  } catch (err) {
    $("ollama-line").textContent = err.message;
    return null;
  }
}

function renderModels(data) {
  const installed = $("models-installed");
  installed.replaceChildren();
  if (!data.installed.length) installed.append(el("li", "empty-row", "Nenhum modelo instalado."));
  for (const model of data.installed) {
    const li = el("li");
    const info = el("div", "info");
    const meta = [formatBytes(model.size), model.family, model.parameter_size, model.quantization].filter(Boolean).join(" · ");
    info.append(el("div", "name", model.name), el("div", "meta", meta));
    const remove = el("button", "small-btn", "Remover");
    remove.type = "button";
    remove.addEventListener("click", () => removeModel(model.name));
    li.append(info, remove);
    installed.append(li);
  }

  const catalog = $("models-catalog");
  catalog.replaceChildren();
  const busy = data.job && !data.job.done;
  for (const entry of data.catalog) {
    const li = el("li");
    const info = el("div", "info");
    const presetLabel = (state.presets.find((p) => p.id === entry.preset) || {}).label || entry.preset;
    info.append(
      el("div", "name", entry.label),
      el("div", "desc", entry.description),
      el("div", "meta", `${formatBytes(entry.size_mb * 1e6)} · licença ${entry.license} · preset ${presetLabel} · nome no jogo: ${entry.alias}`),
    );
    li.append(info);
    if (entry.installed) li.append(el("span", "installed-tag", "instalado"));
    else {
      const button = el("button", "", "Baixar");
      button.type = "button";
      button.disabled = busy;
      button.addEventListener("click", () => startPull(entry.source, entry.alias));
      li.append(button);
    }
    catalog.append(li);
  }
  $("btn-custom-pull").disabled = busy;
  renderPull(data.job);
}

function renderPull(job) {
  const box = $("pull-box");
  box.hidden = !job || (job.done && !job.error && !job.cancelled && Date.now() / 1000 - job.finished_at > 8);
  if (!job) return;
  $("pull-title").textContent = job.alias ? `${job.source} → ${job.alias}` : job.source;
  $("btn-pull-cancel").hidden = job.done;
  $("pull-bar").style.width = `${job.percent ?? (job.done && !job.error ? 100 : 0)}%`;
  let status = job.status;
  if (job.total) status += ` · ${formatBytes(job.completed)} de ${formatBytes(job.total)} (${job.percent}%)`;
  if (job.error) status = `Erro: ${job.error}`;
  $("pull-status").textContent = status;
}

async function refreshModels() {
  const info = await refreshOllamaLine();
  if (info && !info.reachable) {
    $("models-installed").replaceChildren(el("li", "empty-row", "O Ollama não está respondendo."));
    $("models-catalog").replaceChildren();
    if (info.mode === "starting") setTimeout(() => $("models-dialog").open && refreshModels(), 2000);
    return;
  }
  try {
    const data = await api("GET", "/api/models");
    renderModels(data);
    if (data.job && !data.job.done) followPull();
  } catch (err) {
    modelsError(err.message);
  }
}

function followPull() {
  if (pullTimer) return;
  pullTimer = setInterval(async () => {
    let job;
    try {
      job = await api("GET", "/api/models/pull");
    } catch (err) {
      modelsError(err.message);
      return;
    }
    renderPull(job);
    if (!job || job.done) {
      clearInterval(pullTimer);
      pullTimer = null;
      await refreshModels();
      await loadMeta(true);
      if (job && !job.error && !job.cancelled) {
        showNotice(`Modelo ${job.alias || job.source} instalado. Escolha-o em Nova aventura ou em Configurações.`);
      }
    }
  }, 800);
}

async function startPull(source, alias) {
  modelsError("");
  try {
    const job = await api("POST", "/api/models/pull", { source, alias: alias || null });
    renderPull(job);
    document.querySelectorAll("#models-catalog button, #btn-custom-pull").forEach((b) => (b.disabled = true));
    followPull();
  } catch (err) {
    modelsError(err.message);
  }
}

async function removeModel(name) {
  if (!window.confirm(`Remover o modelo ${name}? O arquivo é apagado do Ollama e precisa ser baixado de novo para voltar a usar.`)) return;
  modelsError("");
  try {
    renderModels(await api("POST", "/api/models/delete", { name }));
    await loadMeta(true);
  } catch (err) {
    modelsError(err.message);
  }
}

async function renderProviders() {
  const box = $("providers-list");
  box.replaceChildren(el("p", "muted small", "Carregando…"));
  let providers;
  try {
    providers = await api("GET", "/api/providers");
  } catch (err) {
    box.replaceChildren(el("p", "form-error", err.message));
    return;
  }
  box.replaceChildren(...providers.map(providerCard));
}

function providerCard(p) {
  const card = el("div", "provider-card");
  card.append(el("h4", "", p.label), el("p", "muted small", p.help));
  const url = el("input");
  url.type = "text";
  url.value = p.base_url;
  url.spellcheck = false;
  const key = el("input");
  key.type = "password";
  key.autocomplete = "off";
  key.placeholder = p.has_key
    ? (p.key_source === "ambiente" ? `da variável de ambiente (${p.key_hint})` : `chave salva: ${p.key_hint}`)
    : (p.needs_key ? "cole a chave de API aqui" : "opcional");
  const urlLabel = el("label", "", "Endereço");
  urlLabel.append(url);
  const keyLabel = el("label", "", "Chave de API");
  keyLabel.append(key);
  const status = el("p", "muted small provider-status");
  const save = el("button", "primary", "Salvar");
  const test = el("button", "", "Testar");
  const actions = el("div", "inline-row");
  actions.append(save, test);
  if (p.has_key && p.key_source === "salva") {
    const remove = el("button", "", "Remover chave");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      if (!window.confirm(`Apagar a chave de ${p.label} salva neste computador?`)) return;
      try {
        await api("PUT", `/api/providers/${p.id}`, { api_key: "" });
        await loadMeta(true);
        renderProviders();
      } catch (err) {
        status.textContent = err.message;
      }
    });
    actions.append(remove);
  }
  for (const b of [save, test]) b.type = "button";

  const runTest = async () => {
    status.textContent = "Testando…";
    try {
      const r = await api("POST", `/api/providers/${p.id}/test`);
      status.textContent = r.ok
        ? `Funcionando: ${r.count} modelo(s)${r.sample.length ? ` (ex.: ${r.sample.slice(0, 3).join(", ")})` : ""}.`
        : `Não funcionou: ${r.error}`;
    } catch (err) {
      status.textContent = err.message;
    }
  };
  save.addEventListener("click", async () => {
    const body = {};
    if (url.value.trim() !== p.base_url) body.base_url = url.value.trim();
    if (key.value.trim()) body.api_key = key.value.trim();
    if (!Object.keys(body).length) return runTest();
    status.textContent = "Salvando…";
    try {
      await api("PUT", `/api/providers/${p.id}`, body);
      key.value = "";
      await loadMeta(true);
      await renderProviders();
      const fresh = [...$("providers-list").children].find((c) => c.querySelector("h4").textContent === p.label);
      if (fresh) fresh.querySelector("button:nth-of-type(2)").click(); // testa logo em seguida
    } catch (err) {
      status.textContent = err.message;
    }
  });
  test.addEventListener("click", runTest);
  card.append(urlLabel, keyLabel, actions, status);
  return card;
}

async function refreshTranslators() {
  let st;
  try {
    st = await api("GET", "/api/translators");
  } catch (err) {
    modelsError(err.message);
    return;
  }
  state.translators = st;
  const list = $("translator-list");
  list.replaceChildren(...st.packages.map((p) => {
    const li = el("li");
    const info = el("div", "info");
    info.append(el("div", "name", p.label), el("div", "meta", `${p.size_mb} MB · OPUS-MT · CC-BY 4.0`));
    li.append(info, p.installed ? el("span", "installed-tag", "instalado") : el("span", "meta", "não baixado"));
    return li;
  }));
  $("translator-credit").textContent = st.credit;
  const job = st.job;
  const running = job && !job.done;
  $("btn-translators-download").disabled = st.installed || running;
  $("btn-translators-remove").disabled = running || !st.packages.some((p) => p.installed);
  $("translator-box").hidden = !job || (job.done && !job.error);
  if (job) {
    $("translator-bar").style.width = `${job.percent ?? 0}%`;
    $("translator-status").textContent = job.error
      ? `Erro: ${job.error}`
      : `${job.status}${job.current ? ` · ${job.current}` : ""}${job.total ? ` · ${formatBytes(job.completed)} de ${formatBytes(job.total)}` : ""}`;
  }
  if (running && !translatorTimer) {
    translatorTimer = setInterval(async () => {
      await refreshTranslators();
      if (!state.translators.job || state.translators.job.done) {
        clearInterval(translatorTimer);
        translatorTimer = null;
        if (state.translators.installed) showNotice("Tradutores instalados. Ligue a tradução em Configurações ou em Nova aventura.");
      }
    }, 1000);
  }
}

async function openModelsDialog(tab = "local") {
  showView("models-dialog");
  if (!state.presets.length) await loadMeta();
  selectModelsTab(tab);
}

// ---- nova aventura e cenários -----------------------------------------------

function currentScenario() {
  return state.scenarios.find((s) => s.id === $("sc-scenario").value);
}

function currentCharacter() {
  const scenario = currentScenario();
  return scenario.characters.find((c) => c.id === $("sc-character").value);
}

function setLanguage(value) {
  const radio = document.querySelector(`#new-form input[name="language"][value="${value}"]`);
  if (radio) radio.checked = true;
}

function onScenarioChange() {
  const scenario = currentScenario();
  const custom = scenario.id === "custom";
  document.querySelectorAll("[data-scenario-only]").forEach((node) => (node.hidden = custom));
  const form = $("new-form");
  if (custom) {
    form.elements.title.value = "Aventura personalizada";
    form.elements.context.value = "";
    form.elements.opening.value = "";
    setLanguage($("nm-language-mode").value === "en" ? "en" : "pt");
    return;
  }
  setLanguage("en"); // os cenários são escritos em inglês
  fillOptions($("sc-character"), scenario.characters.map((c) => [c.id, c.id]));
  onCharacterChange();
}

function onCharacterChange() {
  $("sc-items").value = currentCharacter().items.join(", ");
  state.composeIndex = null;
  recompose(null);
}

async function recompose(index = state.composeIndex) {
  const scenario = currentScenario();
  if (!scenario || scenario.id === "custom") return;
  const body = {
    scenario: scenario.id,
    character: $("sc-character").value,
    name: $("sc-name").value,
    items: $("sc-items").value.split(",").map((s) => s.trim()).filter(Boolean).slice(0, 12),
    prompt_index: index,
  };
  const seq = ++state.composeSeq;
  try {
    const out = await api("POST", "/api/scenarios/compose", body);
    if (seq !== state.composeSeq) return; // resposta antiga
    const form = $("new-form");
    state.composeIndex = out.prompt_index;
    state.composeCount = out.prompt_count;
    form.elements.title.value = out.title;
    form.elements.context.value = out.context;
    form.elements.opening.value = out.opening;
    setLanguage("en");
    $("sc-next").disabled = out.prompt_count < 2;
    $("new-error").hidden = true;
  } catch (err) {
    $("new-error").textContent = err.message;
    $("new-error").hidden = false;
  }
}

let composeTimer = null;
function recomposeSoon() {
  clearTimeout(composeTimer);
  composeTimer = setTimeout(() => recompose(state.composeIndex), 250);
}

function updateNewModelHint() {
  const form = $("new-form");
  const backend = state.backends.find((b) => b.id === form.elements.backend.value);
  let hint = "";
  if (backend && !backend.configured) hint = `${backend.label}: configure a chave em Modelos → Provedores de API.`;
  else if (backend && !backend.reachable) hint = `${backend.label} não respondeu (${backend.error || backend.url}).`;
  else if (backend) hint = `${backend.models.length} modelo(s) em ${backend.label}. O preset é sugerido pelo modelo.`;
  if (backend && backend.kind === "chat") hint += " Modelos de chat por API recebem a história com uma instrução de narrador e cobram por uso.";
  $("nm-hint").textContent = hint;
}

function onNewBackendChange() {
  const form = $("new-form");
  const backend = form.elements.backend.value;
  const current = form.elements.model.value;
  fillPicker("nm-model", backend, current);
  if (!form.elements.model.value) {
    const models = (state.backends.find((b) => b.id === backend) || {}).models || [];
    const preferred = models.find((m) => /aidungeon/i.test(m)) || models[0];
    if (preferred) setPickerValue("nm-model", preferred);
  }
  form.elements.preset.value = suggestPreset(form.elements.model.value, backend);
  updateNewModelHint();
  updateTranslationHint();
}

function updateTranslationHint() {
  const form = $("new-form");
  const mode = $("nm-language-mode").value;
  $("nm-translation").hidden = mode !== "llm";
  toggleLlmFields($("nm-translation"));
  let hint = languageHint(mode);
  if (mode === "argos" && state.translators && !state.translators.installed) {
    hint = "O tradutor local ainda não foi baixado: abra Modelos → Tradutores (uns 140 MB) antes de começar.";
  } else if (mode === "direct_pt") {
    hint = "O modelo recebe os textos acima como foram escritos e continua em português, sem tradutor. Cenários prontos começam em inglês e podem ser editados.";
    if (!CHAT_CAPABLE.has(form.elements.backend.value) || !presetIsChat(form.elements.preset.value)) {
      hint += " Escolha um modelo e um preset de chat para usar português direto.";
    }
  } else if ((mode === "argos" || mode === "llm") && form.elements.language.value === "pt") {
    hint += " Os textos iniciais em português serão traduzidos para inglês pelo tradutor escolhido.";
  }
  $("nm-translation-hint").textContent = hint;
}

async function openNewDialog() {
  $("new-error").hidden = true;
  showView("new-dialog");
  await loadMeta(); // atualiza as listas de modelos a cada abertura
  refreshTranslatorState();
  const form = $("new-form");
  if (!form.elements.model.value) {
    form.elements.backend.value = (state.story && state.story.backend) || "ollama";
    fillPicker("nm-model", form.elements.backend.value, (state.story && state.story.model) || state.defaultModel);
    $("nm-language-mode").value = languageMode(state.story?.settings);
  }
  onNewBackendChange();
  updateTranslationHint();
  if (state.newDialogReady) return;
  try {
    state.scenarios = await api("GET", "/api/scenarios");
    fillOptions($("sc-scenario"), state.scenarios.map((s) => [s.id, s.label]));
    $("sc-scenario").value = "fantasy";
    onScenarioChange();
    state.newDialogReady = true;
  } catch (err) {
    $("new-error").textContent = err.message;
    $("new-error").hidden = false;
  }
}

async function refreshTranslatorState() {
  try {
    state.translators = await api("GET", "/api/translators");
  } catch { /* sem informação */ }
  updateTranslationHint();
}

function newStoryBody(raw) {
  const mode = raw.language_mode || "en";
  return {
    title: raw.title, context: raw.context, opening: raw.opening, memory: raw.memory,
    backend: raw.backend, model: raw.model.trim(), preset: raw.preset,
    language: raw.language || "en",
    narration_language: mode === "direct_pt" ? "pt" : "en",
    translate: mode === "argos" || mode === "llm",
    translation_engine: mode === "llm" ? "llm" : "argos",
    translation_backend: raw.translation_backend || "ollama",
    translation_model: (raw.translation_model || "").trim(),
  };
}

async function startNewStory(event) {
  event.preventDefault();
  const form = $("new-form");
  if (state.busy) {
    $("new-error").textContent = "Aguarde a geração em andamento terminar.";
    $("new-error").hidden = false;
    return;
  }
  const raw = Object.fromEntries(new FormData(form).entries());
  if (!raw.context.trim() && !raw.opening.trim()) {
    $("new-error").textContent = "Escreva o contexto permanente ou a abertura.";
    $("new-error").hidden = false;
    return;
  }
  if (!raw.model || !raw.model.trim()) {
    $("new-error").textContent = "Escolha um modelo.";
    $("new-error").hidden = false;
    return;
  }
  const mode = raw.language_mode || "en";
  if (mode === "direct_pt" && (!CHAT_CAPABLE.has(raw.backend) || !presetIsChat(raw.preset))) {
    $("new-error").textContent = "Português direto precisa de um modelo e preset de chat. Escolha o Qwen ou outro modelo de chat.";
    $("new-error").hidden = false;
    return;
  }
  const body = newStoryBody(raw);
  closeView("new-dialog");
  hideNotice();
  toggleEditing(false);
  const previous = state.story;
  const previousDisplay = state.display;
  state.story = { id: null, title: body.title, opening: body.language === "en" || mode === "direct_pt" ? body.opening : "",
    turns: [], backend: body.backend, model: body.model, field_languages: { opening: body.language },
    settings: { prompt: { language: body.narration_language }, translation: { enabled: body.translate, engine: body.translation_engine } } };
  state.display = null;
  state.lastTurnIds = new Set();
  closeStoryForms();
  renderStory();
  setBusy(true);
  try {
    const data = await api("POST", "/api/stories", body);
    state.busy = false;
    state.lastTurnIds = new Set(["__new__"]); // anima a primeira geração
    applyPayload(data);
    if (data.error) showNotice(data.error, "warn");
    refreshStatus();
  } catch (err) {
    state.story = previous;
    state.display = previousDisplay;
    renderStory();
    showNotice(err.message, "error");
    refreshStatus();
  } finally {
    setBusy(false);
    input.focus();
  }
}

// ---- depuração --------------------------------------------------------------

function fmt(value, digits = 2) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number" && !Number.isInteger(value)) return value.toFixed(digits);
  return String(value);
}

function turnLabel(indices) {
  if (!indices || !indices.length) return "nenhum";
  return indices.map((i) => `#${i}`).join(" ");
}

// Sem relatório (página recarregada ou turno editado): usa o último turno salvo.
function reportFromLastTurn(story) {
  const turn = story && story.turns && story.turns[story.turns.length - 1];
  if (!turn) return null;
  const m = turn.metrics || {};
  return {
    fromSave: true,
    edited: turn.edited,
    accepted: true,
    baseline: turn.baseline,
    mode: turn.mode,
    prompt: turn.prompt,
    prompt_tokens: m.prompt_tokens,
    budget: null,
    included_turns: m.included_turns,
    dropped_turns: m.dropped_turns || [],
    opening_included: m.opening_included,
    opening_note: null,
    warnings: [],
    tokenizer: m.tokenizer,
    retries: m.retries,
    attempts: [{
      seed: turn.seed, raw: turn.result_raw, processed: turn.result, notes: m.notes || [], accepted: true,
      rejection: null, prompt_tokens_backend: m.prompt_tokens_backend, generated_tokens: m.generated_tokens,
      tokens_per_second: m.tokens_per_second, duration_s: m.duration_s, done_reason: m.done_reason,
    }],
    rejections: m.rejections || [],
    prompt_mode: m.prompt_mode || "raw",
    extensions: m.extensions || [],
    result: turn.result,
  };
}

// Mesmo formato de EXTENSION_MARK (app/engine.py).
const extensionMark = (n) => `\n\n[continuação automática ${n}]\n`;

function renderDebug(report) {
  report = report || reportFromLastTurn(state.story);
  const metrics = $("dbg-metrics");
  metrics.replaceChildren();
  $("dbg-attempts").replaceChildren();
  $("dbg-warnings").replaceChildren();
  for (const id of ["dbg-prompt", "dbg-raw", "dbg-processed"]) $(id).textContent = "";
  if (!report) {
    $("dbg-source").textContent = "Nenhuma geração ainda.";
    $("dbg-baseline-box").hidden = true;
    return;
  }
  let source;
  if (report.preview) source = "Pré-visualização do próximo prompt (como num Continuar). Nada foi enviado ao modelo.";
  else if (report.fromSave) {
    source = "Dados do último turno salvo (as tentativas rejeitadas não são salvas).";
    if (report.edited) source += " O turno foi editado depois: a resposta processada abaixo é o texto atual.";
  } else source = report.accepted ? "Geração aceita." : "Geração rejeitada: nada entrou na história.";
  $("dbg-source").textContent = source;

  const attempts = report.attempts || [];
  const final = attempts[attempts.length - 1] || {};
  const dropped = (report.dropped_turns || []).map((d) => `#${d.index} (${d.reason})`).join(", ") || "nenhum";
  const story = state.story;
  const rows = [
    ["Modelo", story ? `${story.model} (${story.backend})` : "—"],
    ["Modo", MODE_LABEL[report.mode] || report.mode],
    ["Formato do prompt", report.prompt_mode === "chat" ? "chat com instrução" : "texto puro"],
    ["Tokens do prompt", `${fmt(report.prompt_tokens)} (${report.tokenizer || "?"})` + (report.budget ? ` de ${report.budget}` : "")],
  ];
  if (!report.preview) {
    rows.push(
      ["Tokens no backend", fmt(final.prompt_tokens_backend)],
      ["Tokens gerados", fmt(final.generated_tokens)],
      ["Tokens/s", fmt(final.tokens_per_second, 1)],
      ["Tempo", final.duration_s !== undefined ? `${fmt(final.duration_s)} s` : "—"],
      ["Seed", fmt(final.seed)],
      ["Fim da geração", fmt(final.done_reason)],
      ["Novas tentativas", fmt(report.retries)],
    );
    const last = story && story.turns[story.turns.length - 1];
    if (last && last.input_translation) rows.push(["Entrada traduzida", `${last.action_raw} → ${last.input_translation}`]);
  }
  rows.push(
    ["Turnos no contexto", turnLabel(report.included_turns)],
    ["Turnos fora", dropped],
    ["Abertura", report.opening_included ? "incluída" : (report.opening_note || "não incluída")],
  );
  for (const [k, v] of rows) metrics.append(el("dt", "", k), el("dd", "", v));

  const warnings = [...(report.warnings || [])];
  if (warnings.length) {
    const ul = el("ul", "warnings");
    warnings.forEach((w) => ul.append(el("li", "", w)));
    $("dbg-warnings").append(ul);
  }

  attempts.forEach((a) => {
    const li = el("li");
    li.append(el("span", a.accepted ? "ok" : "rej", a.accepted ? "aceita" : `rejeitada: ${a.rejection}`));
    li.append(document.createTextNode(` · seed ${a.seed}`));
    if (a.notes && a.notes.length) li.append(el("div", "muted", a.notes.join("; ")));
    $("dbg-attempts").append(li);
  });
  const extensions = report.extensions || [];
  extensions.forEach((x, i) => {
    const li = el("li", "ext");
    const label = x.rejection ? `continuação ${i + 1}: descartada (${x.rejection})`
      : (x.processed ? `continuação ${i + 1}` : `continuação ${i + 1}: vazia, parou`);
    li.append(el("span", x.processed ? "ok" : "rej", label));
    li.append(document.createTextNode(` · seed ${x.seed}`));
    if (x.processed) li.append(el("div", "ext-text", x.processed.trim()));
    if (x.notes && x.notes.length) li.append(el("div", "muted", x.notes.join("; ")));
    $("dbg-attempts").append(li);
  });
  if (report.fromSave && report.rejections.length) {
    $("dbg-attempts").append(el("li", "rej", `${report.rejections.length} tentativa(s) rejeitada(s): ${report.rejections.join("; ")}`));
  }
  if (report.preview) $("dbg-attempts").append(el("li", "muted", "nenhuma (pré-visualização)"));

  $("dbg-prompt-title").textContent = report.preview ? "Prompt que seria enviado" : "Prompt enviado";
  $("dbg-prompt").textContent = report.prompt || "";
  // Ao vivo, a resposta bruta das continuações vem separada; no turno salvo,
  // result_raw já traz tudo, com as marcas.
  let raw = final.raw ?? "";
  if (!report.fromSave) extensions.forEach((x, i) => { raw += extensionMark(i + 1) + (x.raw || ""); });
  $("dbg-raw").textContent = raw;
  $("dbg-processed").textContent = report.result ?? final.processed ?? "";

  const b = report.baseline;
  $("dbg-baseline-box").hidden = !b;
  if (b) {
    $("dbg-baseline-meta").textContent = b.error
      ? `Falhou: ${b.error}`
      : `Texto bruto da primeira tentativa (seed ${b.seed}), gerado sem stop e antes de cortes, rejeições ou novas tentativas: o que o modelo entregaria sem o harness. ${fmt(b.generated_tokens)} tokens em ${fmt(b.duration_s)} s.`;
    $("dbg-baseline").textContent = b.text || "";
  }
}

async function showPreview() {
  if (!state.story || !state.story.id) return;
  try {
    const p = await api("GET", `/api/stories/${state.story.id}/preview`);
    renderDebug({ ...p, preview: true, accepted: true, mode: state.story.turns.length ? "continue" : "start", attempts: [] });
  } catch (err) {
    showNotice(err.message, "error");
  }
}

// ---- painéis laterais ---------------------------------------------------------
// Dois painéis sempre visíveis (em telas estreitas viram camadas abertas pelos
// botões). Cada botão do topo escolhe o que um dos painéis mostra; ao fechar um
// formulário, o painel volta ao conteúdo padrão (Raciocínio / Contexto).

const PANELS = {
  left: { el: "left-panel", home: "reasoning-panel", views: ["reasoning-panel", "new-dialog", "load-dialog"] },
  right: { el: "right-panel", home: "context-panel", views: ["context-panel", "debug", "memory-dialog", "models-dialog", "edit-dialog"] },
};
const VIEW_BUTTONS = {
  "reasoning-panel": "btn-reasoning", "new-dialog": "btn-new", "load-dialog": "btn-load",
  "context-panel": "btn-context", "debug": "btn-debug", "memory-dialog": "btn-memory", "models-dialog": "btn-models",
};
const narrowScreen = window.matchMedia("(max-width: 1100px)");
state.panelView = { left: PANELS.left.home, right: PANELS.right.home };

function sideOf(view) {
  return PANELS.left.views.includes(view) ? "left" : "right";
}

function isShowing(view) {
  const side = sideOf(view);
  return state.panelView[side] === view && (!narrowScreen.matches || $(PANELS[side].el).classList.contains("open"));
}

function updatePanelButtons() {
  for (const [view, button] of Object.entries(VIEW_BUTTONS)) $(button).setAttribute("aria-pressed", String(isShowing(view)));
}

// Mostra uma vista no painel dela. Formulários (<dialog>) abrem sem cobrir a tela.
function showView(view, { open = true } = {}) {
  const side = sideOf(view);
  const panel = PANELS[side];
  const changed = state.panelView[side] !== view;
  // Antes de fechar as outras vistas: o "close" de um formulário substituído
  // não deve devolver o painel ao padrão por cima desta vista.
  state.panelView[side] = view;
  for (const other of panel.views) {
    if (other === view) continue;
    const node = $(other);
    if (node.tagName === "DIALOG") {
      if (node.open) node.close();
    } else {
      node.hidden = true;
    }
  }
  const node = $(view);
  if (node.tagName === "DIALOG") {
    if (!node.open) node.show();
  } else {
    node.hidden = false;
  }
  $(panel.el).classList.toggle("open", open && narrowScreen.matches);
  if (changed) $(panel.el).scrollTop = 0;
  updatePanelButtons();
  if (view === "reasoning-panel") {
    if (state.busy) startLivePoll();
    else pollLive(); // mostra a última geração desta sessão, se houver
    renderReasoning();
  } else if (view === "context-panel") {
    refreshContext();
  }
}

// Fecha uma vista: formulários fecham (e o painel volta ao padrão); nas vistas
// fixas, volta ao padrão ou, em tela estreita, recolhe o painel.
function closeView(view) {
  const side = sideOf(view);
  const node = $(view);
  if (node.tagName === "DIALOG") {
    node.close();
    onPanelDialogClosed(view); // o evento "close" chega depois; o painel volta já
  } else if (view !== PANELS[side].home) {
    showView(PANELS[side].home, { open: false });
  } else {
    $(PANELS[side].el).classList.remove("open");
    updatePanelButtons();
  }
}

// Memória e Editar guardam texto digitado: trocar de vista ou de trecho pede confirmação.
function canLeave(side, nextView) {
  const current = state.panelView[side];
  if (!["memory-dialog", "edit-dialog"].includes(current) || !$(current).open) return true;
  const form = $(current).querySelector("form");
  if (!form || !form.dataset.dirty) return true;
  if (current === nextView && current !== "edit-dialog") return true;
  return window.confirm("Descartar o que você digitou neste formulário?");
}

function toggleView(view, opener = () => showView(view)) {
  const showing = isShowing(view);
  if (!canLeave(sideOf(view), showing ? null : view)) return;
  if (showing) closeView(view);
  else opener();
}

// Fecha os formulários ligados à aventura aberta (depois que state.story já mudou).
function closeStoryForms() {
  for (const view of ["memory-dialog", "edit-dialog"]) if ($(view).open) closeView(view);
}

function onPanelDialogClosed(view) {
  const form = $(view).querySelector("form");
  if (form) delete form.dataset.dirty;
  const side = sideOf(view);
  if (state.panelView[side] !== view) return; // outra vista já tomou o lugar
  $(PANELS[side].el).classList.remove("open");
  showView(PANELS[side].home, { open: false });
}

// ---- painel Raciocínio (à esquerda) -------------------------------------------
// Mostra o raciocínio (think) do modelo enquanto ele gera, consultando /api/live,
// e depois o raciocínio guardado em cada turno. Nada disso entra no contexto.

const LIVE_INTERVAL_MS = 350;
let livePoll = null;
let livePollInFlight = false; // uma consulta por vez: respostas fora de ordem não voltam o painel
state.live = null;
state.reasoningKey = "";
state.liveVersion = -1;
state.reasoningView = "live";

function startLivePoll() {
  // A história também mostra a narração ao vivo: consulta mesmo com o painel fechado.
  if (livePoll) return;
  livePoll = setInterval(pollLive, LIVE_INTERVAL_MS);
  pollLive();
}

function stopLivePoll() {
  clearInterval(livePoll);
  livePoll = null;
}

async function pollLive() {
  if (livePollInFlight) return;
  livePollInFlight = true;
  try {
    const data = await api("GET", `/api/live?v=${state.liveVersion}`);
    if (!data.unchanged) {
      state.liveVersion = data.version;
      state.live = data;
      renderReasoning();
      renderLiveStory();
    }
  } catch { /* o painel tenta de novo na próxima consulta */ } finally {
    livePollInFlight = false;
  }
  if (!state.busy && !(state.live && state.live.active)) stopLivePoll();
}

function liveForStory() {
  const live = state.live;
  if (!live || !state.story || !live.attempts.length) return null;
  if (live.story_id === state.story.id) return live;
  // Aventura nova: o id só chega com a resposta, mas a geração ativa é dela
  // (o servidor faz uma geração por vez).
  if (state.story.id === null && state.busy && live.active) return live;
  return null;
}

function reasoningSupport() {
  const story = state.story;
  if (!story || !story.settings) return "";
  if (story.settings.prompt.mode !== "chat") return "O raciocínio só existe no formato chat (Configurações → Formato do prompt).";
  if (story.backend !== "ollama") return "Por enquanto o raciocínio aparece só com modelos do Ollama.";
  return "";
}

function fillReasoningView() {
  const select = $("rs-view");
  const options = [];
  if (liveForStory()) options.push(["live", state.live.active ? "Geração em andamento" : "Última geração (todas as tentativas)"]);
  // Logo depois de enviar, o servidor ainda não mandou nada: a opção "ao vivo"
  // já existe, senão o seletor cairia num turno antigo e ficaria preso nele.
  else if (state.busy) options.push(["live", "Geração em andamento"]);
  const turns = state.story ? state.story.turns : [];
  for (let i = turns.length - 1; i >= 0; i--) {
    if (turns[i].reasoning) options.push([turns[i].id, `Turno ${i} · ${MODE_LABEL[turns[i].mode] || turns[i].mode}`]);
  }
  if (!options.length) options.push(["", "nenhum raciocínio ainda"]);
  fillOptions(select, options);
  const values = options.map(([v]) => v);
  select.value = values.includes(state.reasoningView) ? state.reasoningView : values[0];
  state.reasoningView = select.value;
}

// Só o raciocínio: a narração aparece na história, não no painel.
function reasoningBlock(label, thinking, note) {
  const box = el("section", "rs-attempt");
  box.append(el("div", "rs-label", label));
  box.append(thinking ? el("p", "rs-thinking", thinking) : el("p", "rs-empty", "(sem raciocínio)"));
  if (note) box.append(el("p", "rs-note", note));
  return box;
}

function renderReasoning() {
  if ($("reasoning-panel").hidden) return;
  const story = state.story;
  const settings = story?.settings?.inference || {};
  $("rs-think").checked = Boolean(settings.think);
  $("rs-think").disabled = state.busy || !story || Boolean(reasoningSupport());
  $("rs-budget").value = settings.think_budget ?? 1024;
  $("rs-budget").disabled = state.busy || !story || !settings.think;
  const unsupported = reasoningSupport();
  $("rs-hint").textContent = unsupported || (settings.think
    ? "Cada turno fica mais lento: o modelo pensa antes de narrar. Passando do limite, ele narra sem raciocínio."
    : "Desligado: o modelo narra direto. Ligue para ver como ele pensa a cena (só modelos com raciocínio).");
  fillReasoningView();

  const body = $("rs-body");
  const scroller = body.closest(".side-panel") || body.parentElement;
  const atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 40;
  const live = liveForStory();
  // Rola para o fim só quando o conteúdo mostrado muda (nova geração, nova
  // tentativa, outro turno) ou quando o leitor já estava no fim.
  const viewKey = `${state.reasoningView}:${live ? `${live.story_id}:${live.attempts.length}` : ""}`;
  const changed = viewKey !== state.reasoningKey;
  state.reasoningKey = viewKey;
  const selection = window.getSelection ? window.getSelection() : null;
  const selecting = selection && String(selection).length && body.contains(selection.anchorNode);
  if (selecting && !changed) return; // não apaga o texto que o leitor está selecionando
  const status = $("rs-status");
  status.classList.remove("live");
  body.replaceChildren();
  if (state.reasoningView === "live" && !live && state.busy) {
    status.classList.add("live");
    status.textContent = "Aguardando o modelo…";
  } else if (state.reasoningView === "live" && live) {
    const last = live.attempts[live.attempts.length - 1];
    if (live.active) {
      status.classList.add("live");
      status.textContent = last.content ? `Narrando na história (${last.label})…` : (last.thinking ? `Pensando (${last.label})…` : `Aguardando o modelo (${last.label})…`);
    } else {
      status.textContent = `${live.attempts.length} geração(ões) nesta jogada.`;
    }
    if (!live.attempts.some((a) => a.thinking || a.note)) {
      body.append(el("p", "rs-empty", live.think ? "Sem raciocínio nesta geração." : "Raciocínio desligado nesta geração."));
    } else {
      for (const a of live.attempts) body.append(reasoningBlock(a.label, a.thinking, a.note));
    }
  } else {
    const turn = story && story.turns.find((t) => t.id === state.reasoningView);
    status.textContent = turn ? "Raciocínio guardado com o turno (não entra no contexto)." : "";
    if (turn) body.append(reasoningBlock(`Turno ${story.turns.indexOf(turn)}`, turn.reasoning, ""));
    else body.append(el("p", "rs-empty", settings.think ? "O raciocínio aparece aqui na próxima jogada." : "Ligue \"Pensar antes de narrar\" para ver o raciocínio."));
  }
  if (changed || atBottom) scroller.scrollTop = scroller.scrollHeight;
}

async function onReasoningToggle() {
  const think = $("rs-think").checked;
  await saveSettings({ inference: { think } }, think
    ? "Raciocínio ligado: o modelo pensa antes de narrar e o painel mostra o raciocínio. Os turnos ficam mais lentos."
    : "Raciocínio desligado: o modelo narra direto.");
}

async function onReasoningBudget() {
  const value = Number($("rs-budget").value);
  if (!Number.isFinite(value) || value < 16) return renderReasoning();
  await saveSettings({ inference: { think_budget: Math.round(value) } }, `Limite do raciocínio: ${Math.round(value)} tokens.`);
}

async function refreshContext() {
  if ($("context-panel").hidden || !state.story || !state.story.id) return;
  try {
    renderContext(await api("GET", `/api/stories/${state.story.id}/context`));
  } catch (err) {
    $("ctx-error").textContent = err.message;
    $("ctx-error").hidden = false;
  }
}

function contextSection(section) {
  const box = el("section", section.included ? "ctx-section" : "ctx-section ctx-out");
  const head = el("div", "ctx-head");
  head.append(el("span", "", section.label), el("span", "tok", `${section.tokens} tokens`));
  box.append(head);
  if (!section.included && section.reason) box.append(el("p", "ctx-reason", `fora: ${section.reason}`));
  box.append(el("p", "ctx-text", section.text.replace(/^\n+/, "")));
  return box;
}

function renderContext(data) {
  const used = data.prompt_tokens ?? 0;
  const budget = data.budget || 1;
  const pct = Math.min(100, Math.round((100 * used) / budget));
  const bar = $("ctx-bar-used");
  bar.style.width = `${pct}%`;
  bar.classList.toggle("full", pct >= 90);
  $("ctx-numbers").textContent = `${used} de ${budget} tokens usados (${pct}%) · ${Math.max(0, budget - used)} livres`;
  $("ctx-meta").textContent = `Janela de ${data.num_ctx} tokens, ${data.num_predict} reservados para a resposta. `
    + `Contagem ${data.exact ? "exata" : "estimada"} (${data.tokenizer}).`
    + (data.prompt_mode === "chat" ? " Formato chat: a contagem inclui a instrução e as marcas de cada mensagem." : "");
  $("ctx-note").hidden = false;
  $("ctx-note").textContent = `Narração atual em ${languageName(narrationLanguage())}. Os trechos abaixo estão no idioma original salvo; o histórico pode conter mais de um idioma.`;
  $("ctx-error").hidden = !data.error;
  $("ctx-error").textContent = data.error || "";

  const list = $("ctx-sections");
  list.replaceChildren();
  const outside = data.sections.filter((s) => !s.included);
  if (outside.length) {
    const details = el("details", "ctx-dropped");
    const total = outside.reduce((n, s) => n + s.tokens, 0);
    details.append(el("summary", "", `${outside.length} trecho(s) fora do contexto, ${total} tokens (não vão para o modelo)`));
    outside.forEach((s) => details.append(contextSection(s)));
    list.append(details);
  }
  data.sections.filter((s) => s.included).forEach((s) => list.append(contextSection(s)));
  for (const w of data.warnings || []) list.append(el("p", "ctx-reason", w));
  list.append(el("p", "ctx-next", "+ a sua próxima ação (ou nada, num Continuar)"));
}

function selectTab(name) {
  document.querySelectorAll(".debug .tab").forEach((t) => {
    const active = t.dataset.tab === name;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((p) => (p.hidden = p.dataset.panel !== name));
}

async function copyFrom(id, button) {
  const text = $(id).textContent;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copiado";
  } catch {
    const range = document.createRange();
    range.selectNodeContents($(id));
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    button.textContent = "Selecionado";
  }
  setTimeout(() => (button.textContent = "Copiar"), 1500);
}

// ---- configurações ----------------------------------------------------------

function fillSettings() {
  const story = state.story;
  if (!story || !story.settings) return;
  const form = $("settings-form");
  for (const field of form.elements) {
    if (!field.name || !field.name.includes(".")) continue;
    const [section, key] = field.name.split(".");
    const value = section === "story" ? story[key] : (story.settings[section] || {})[key];
    if (field.type === "checkbox") field.checked = Boolean(value);
    else if (Array.isArray(value)) field.value = JSON.stringify(value);
    else field.value = value ?? "";
  }
  $("preset-apply-select").value = story.settings.preset;
  const tr = story.settings.translation || {};
  $("st-language-mode").value = languageMode(story.settings);
  fillPicker("st-model", story.backend, story.model);
  const trBackend = form.elements["translation.backend"];
  if (tr.backend && [...trBackend.options].some((o) => o.value === tr.backend)) trBackend.value = tr.backend;
  fillPicker("st-tr-model", trBackend.value, tr.model || "");
  updateSettingsLanguage();
}

function readSettings() {
  const patch = { inference: {}, context: {}, generation: {}, translation: {}, prompt: {} };
  for (const field of $("settings-form").elements) {
    if (!field.name || !field.name.includes(".")) continue;
    const [section, key] = field.name.split(".");
    let value;
    if (section === "story") {
      if (field.value.trim()) patch[key] = field.value.trim(); // backend e model
      continue;
    }
    if (field.type === "checkbox") value = field.checked;
    else if (field.type === "number") {
      if (field.value === "") continue;
      value = Number(field.value);
    } else if (key === "stop") {
      try {
        value = JSON.parse(field.value || "[]");
      } catch {
        throw new Error('O campo stop precisa ser uma lista JSON, por exemplo [">", "<|endoftext|>"].');
      }
      if (!Array.isArray(value) || !value.every((s) => typeof s === "string")) {
        throw new Error("O campo stop precisa ser uma lista de textos.");
      }
    } else value = field.value;
    patch[section][key] = value;
  }
  const language = languagePatch($("st-language-mode").value);
  Object.assign(patch.prompt, language.prompt);
  Object.assign(patch.translation, language.translation);
  if ($("st-language-mode").value === "direct_pt" && !CHAT_CAPABLE.has(patch.backend || state.story.backend)) {
    throw new Error("Português direto requer um backend com modo chat.");
  }
  return patch;
}

async function saveSettings(body, okMessage) {
  if (!state.story || !state.story.id) return;
  try {
    await mutate(() => api("PUT", `/api/stories/${state.story.id}/settings`, body), { okMessage });
    refreshStatus();
  } catch {
    fillQuickbar(); // volta os seletores rápidos para o que está salvo
  }
}

// ---- status do modelo -------------------------------------------------------

async function refreshStatus() {
  const box = $("status");
  const story = state.story;
  const query = story && story.model
    ? `?backend=${encodeURIComponent(story.backend || "ollama")}&model=${encodeURIComponent(story.model)}`
    : "";
  try {
    const st = await api("GET", `/api/status${query}`);
    const ok = st.reachable && st.model_available;
    const backend = state.backends.find((b) => b.id === st.backend);
    const name = backend ? backend.label : st.backend;
    box.className = `status ${ok ? "ok" : "bad"}`;
    $("status-text").textContent = ok ? `${name} · ${st.model}` : (st.reachable ? `${st.model} ausente` : `${name} offline`);
    box.title = ok ? `${name} ${st.backend_version || ""} · modelo ${st.model}` : st.message;
    if (!st.reachable && st.backend === "ollama") {
      // O jogo pode estar iniciando o Ollama embutido agora mesmo.
      const info = await api("GET", "/api/ollama").catch(() => null);
      if (info && info.mode === "starting") {
        $("status-text").textContent = "iniciando o Ollama…";
        box.className = "status";
        setTimeout(refreshStatus, 2000);
      } else if (info && ["missing", "failed"].includes(info.mode)) {
        $("status-text").textContent = info.mode === "missing" ? "Ollama não encontrado" : "Ollama não iniciou";
        box.title = info.error || box.title;
      }
    }
  } catch (err) {
    box.className = "status bad";
    $("status-text").textContent = "servidor offline";
    box.title = err.message;
  }
}

// ---- início -----------------------------------------------------------------

function bind() {
  $("action-form").addEventListener("submit", (e) => {
    e.preventDefault();
    if (state.busy) return; // durante a geração o botão é Parar (tratado no clique)
    generate("act");
  });
  $("btn-send").addEventListener("click", (e) => {
    if (!state.busy) return; // Enviar: segue para o submit do formulário
    e.preventDefault();
    if (e.detail > 1) return; // o 2º clique de um duplo clique em Enviar não para a jogada
    stopGeneration();
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      generate("act");
    }
  });
  input.addEventListener("input", autosize);
  $("btn-continue").addEventListener("click", () => generate("continue"));
  $("btn-retry").addEventListener("click", () => generate("retry"));
  $("btn-undo").addEventListener("click", undo);
  $("btn-edit").addEventListener("click", () => toggleEditing());
  document.querySelectorAll(".mode").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));

  storyEl.addEventListener("click", (e) => {
    if (window.getSelection && String(window.getSelection()).length) return; // estava selecionando texto
    if (!state.editing) {
      const passage = e.target.closest("[data-passage]");
      if (passage) openPassageBubble(passage, e.clientX, e.clientY);
      return;
    }
    const target = e.target.closest("[data-turn], [data-edit]");
    if (target) openEditDialog(target.dataset.turn || "opening");
  });
  $("tr-bubble-close").addEventListener("click", closePassageBubble);
  $("tr-bubble-go").addEventListener("click", onPassageTranslate);
  $("tr-bubble-toggle").addEventListener("click", onPassageToggle);
  $("tr-bubble-all").addEventListener("click", onPassageTranslateAll);
  $("tr-bubble-translator").addEventListener("change", (e) => localStorage.setItem(PASSAGE_TRANSLATOR_KEY, e.target.value));
  document.addEventListener("click", (e) => {
    if ($("tr-bubble").hidden || $("tr-bubble").contains(e.target) || e.target.closest("[data-passage]")) return;
    closePassageBubble();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("tr-bubble").hidden) {
      // Esc fecha o formulário aberto num painel (como fechava o antigo diálogo)
      const form = document.activeElement && document.activeElement.closest(".side-panel dialog[open]");
      if (form) form.close();
    }
    if (e.key === "Escape" && !$("tr-bubble").hidden) closePassageBubble();
  });
  // Rolagem do jogador fecha o balão (a do redesenho, depois de traduzir, não).
  $("main").addEventListener("wheel", () => {
    if (!$("tr-bubble").hidden && !state.passageBatch) closePassageBubble();
  }, { passive: true });
  $("edit-form").addEventListener("submit", saveEdit);

  $("btn-memory").addEventListener("click", () => toggleView("memory-dialog", openMemoryDialog));
  $("memory-form").addEventListener("submit", saveMemory);
  $("btn-load").addEventListener("click", () => toggleView("load-dialog", openLoadDialog));
  $("import-file").addEventListener("change", importStory);

  $("btn-models").addEventListener("click", () => toggleView("models-dialog", () => openModelsDialog()));
  document.querySelectorAll("[data-mtab]").forEach((t) => t.addEventListener("click", () => selectModelsTab(t.dataset.mtab)));
  $("btn-pull-cancel").addEventListener("click", () => api("POST", "/api/models/pull/cancel").catch((e) => modelsError(e.message)));
  $("btn-custom-pull").addEventListener("click", () => {
    const source = $("custom-source").value.trim();
    if (!source) return modelsError("Escreva o nome do modelo.");
    startPull(source, $("custom-alias").value.trim());
  });
  $("btn-ollama-start").addEventListener("click", async () => {
    $("btn-ollama-start").disabled = true;
    $("ollama-line").textContent = "iniciando o Ollama…";
    try {
      await api("POST", "/api/ollama/start");
    } catch (err) {
      modelsError(err.message);
    }
    $("btn-ollama-start").disabled = false;
    refreshModels();
    refreshStatus();
  });
  $("btn-translators-download").addEventListener("click", async () => {
    modelsError("");
    try {
      await api("POST", "/api/translators/download");
    } catch (err) {
      modelsError(err.message);
    }
    refreshTranslators();
  });
  $("btn-translators-remove").addEventListener("click", async () => {
    if (!window.confirm("Remover os tradutores locais? Eles podem ser baixados de novo depois.")) return;
    try {
      await api("POST", "/api/translators/remove");
    } catch (err) {
      modelsError(err.message);
    }
    refreshTranslators();
  });

  $("btn-new").addEventListener("click", () => toggleView("new-dialog", openNewDialog));
  $("btn-empty-new").addEventListener("click", openNewDialog);
  $("btn-new-cancel").addEventListener("click", () => closeView("new-dialog"));
  $("new-form").addEventListener("submit", startNewStory);
  $("sc-scenario").addEventListener("change", onScenarioChange);
  $("sc-character").addEventListener("change", onCharacterChange);
  $("sc-name").addEventListener("input", recomposeSoon);
  $("sc-items").addEventListener("input", recomposeSoon);
  $("sc-next").addEventListener("click", () => recompose((state.composeIndex + 1) % state.composeCount));
  $("nm-language-mode").addEventListener("change", () => {
    const form = $("new-form");
    if (state.scenarios && currentScenario().id === "custom" && !form.elements.context.value.trim() && !form.elements.opening.value.trim()) {
      setLanguage($("nm-language-mode").value === "en" ? "en" : "pt");
    }
    updateTranslationHint();
  });

  // seletores de backend → lista de modelos do backend escolhido
  document.querySelectorAll(".backend-select[data-picker]").forEach((select) =>
    select.addEventListener("change", () => fillPicker(select.dataset.picker, select.value, "")));
  const newForm = $("new-form");
  newForm.elements.backend.addEventListener("change", onNewBackendChange);
  bindPicker("nm-model", (value) => {
    newForm.elements.preset.value = suggestPreset(value, newForm.elements.backend.value);
    updateTranslationHint();
  });
  bindPicker("nm-tr-model");
  bindPicker("st-model");
  bindPicker("st-tr-model");
  $("st-language-mode").addEventListener("change", updateSettingsLanguage);
  newForm.elements.preset.addEventListener("change", updateTranslationHint);
  newForm.querySelectorAll('input[name="language"]').forEach((radio) => radio.addEventListener("change", updateTranslationHint));

  document.querySelectorAll("dialog [data-close]").forEach((b) =>
    b.addEventListener("click", () => closeView(b.closest("dialog").id)));

  $("btn-debug").addEventListener("click", () => toggleView("debug"));
  $("btn-context").addEventListener("click", () => toggleView("context-panel"));
  $("btn-reasoning").addEventListener("click", () => toggleView("reasoning-panel"));
  for (const side of Object.values(PANELS)) {
    for (const view of side.views) {
      if ($(view).tagName === "DIALOG") $(view).addEventListener("close", () => onPanelDialogClosed(view));
    }
  }
  // × das vistas fixas: só aparece em tela estreita, onde o painel é uma camada.
  document.querySelectorAll(".panel-close").forEach((b) => b.addEventListener("click", () => {
    b.closest(".side-panel").classList.remove("open");
    updatePanelButtons();
  }));
  narrowScreen.addEventListener("change", () => {
    // Ao estreitar a janela, só vira camada o que não é a vista padrão (um formulário aberto).
    for (const [side, panel] of Object.entries(PANELS)) {
      $(panel.el).classList.toggle("open", narrowScreen.matches && state.panelView[side] !== panel.home);
    }
    updatePanelButtons();
  });
  for (const id of ["memory-form", "edit-form"]) $(id).addEventListener("input", () => { $(id).dataset.dirty = "1"; });
  const topbar = document.querySelector(".topbar");
  const syncTopbar = () => document.documentElement.style.setProperty("--topbar-h", `${topbar.offsetHeight}px`);
  new ResizeObserver(syncTopbar).observe(topbar);
  syncTopbar();
  $("rs-think").addEventListener("change", onReasoningToggle);
  $("rs-budget").addEventListener("change", onReasoningBudget);
  $("rs-view").addEventListener("change", (e) => {
    state.reasoningView = e.target.value;
    renderReasoning();
  });
  $("btn-preview").addEventListener("click", showPreview);
  $("btn-last-gen").addEventListener("click", () => renderDebug(state.lastReport));
  document.querySelectorAll(".debug .tab").forEach((t) => t.addEventListener("click", () => selectTab(t.dataset.tab)));
  document.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", () => copyFrom(b.dataset.copy, b)));

  $("settings-form").elements["prompt.mode"].addEventListener("change", () => {
    const form = $("settings-form");
    if (form.elements["prompt.mode"].value === "raw" && $("st-language-mode").value === "direct_pt") {
      $("st-language-mode").value = "en";
      $("st-language-hint").textContent = "Texto puro usa inglês. Para português direto, escolha Chat com instrução.";
      toggleLlmFields(form);
    }
    toggleChatFields();
  });
  $("settings-form").addEventListener("submit", (e) => {
    e.preventDefault();
    let patch;
    try {
      patch = readSettings();
    } catch (err) {
      showNotice(err.message, "error");
      return;
    }
    const turningOn = patch.translation.enabled && !translationOn();
    saveSettings(patch, turningOn ? "Tradução ligada. A história foi traduzida." : "Configurações salvas.");
  });
  $("btn-apply-preset").addEventListener("click", () => {
    const select = $("preset-apply-select");
    const label = select.options[select.selectedIndex] ? select.options[select.selectedIndex].text : select.value;
    const body = { reset_to_preset: select.value };
    const languageNotice = preservePresetLanguage(body, select.value);
    saveSettings(body, `Preset aplicado: ${label}.${languageNotice}`);
  });
  $("raw-baseline").addEventListener("change", (e) => {
    const on = e.target.checked;
    saveSettings({ generation: { raw_baseline: on } },
      on ? "Raw baseline ligado: as gerações rodam sem stop, como em 2019, e a saída bruta aparece abaixo de cada turno." : "Raw baseline desligado.");
  });
  $("quick-model").addEventListener("change", onQuickModelChange);
  $("quick-translation").addEventListener("change", onQuickTranslationChange);
  $("show-original").checked = localStorage.getItem(ORIGINAL_KEY) === "1";
  $("show-original").addEventListener("change", (e) => {
    localStorage.setItem(ORIGINAL_KEY, e.target.checked ? "1" : "0");
    renderStory();
  });
}

async function loadInitialStory() {
  const saved = localStorage.getItem(STORY_KEY);
  if (saved) {
    try {
      return await api("GET", `/api/stories/${saved}`);
    } catch {
      localStorage.removeItem(STORY_KEY); // aventura apagada ou movida
    }
  }
  return api("GET", "/api/stories/latest");
}

async function init() {
  bind();
  setBusy(false);
  api("GET", "/api/translators").then((st) => { state.translators = st; fillQuickbar(); }).catch(() => {});
  await loadMeta();
  try {
    const data = await loadInitialStory();
    if (data.story) applyPayload(data);
    else renderStory();
  } catch (err) {
    renderStory();
    showNotice(err.message, "error");
  }
  refreshStatus();
  setInterval(refreshStatus, 30000);
  for (const side of ["left", "right"]) {
    // só atualiza o lado que continua na vista padrão: um formulário aberto
    // enquanto a página carregava fica onde está
    if (state.panelView[side] === PANELS[side].home) showView(PANELS[side].home, { open: false });
  }
  setBusy(false);
  input.focus();
}

init();
