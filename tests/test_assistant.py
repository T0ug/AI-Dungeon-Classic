"""Etapa 1 do assistente de aventura (docs/plano-assistente.md): protocolo da
proposta, validação, instrução do assistente, conversa salva ao lado do save,
rotas de criação e de ajuste, aplicar e desfazer, Parar e paralelismo com o narrador.

O narrador e o assistente usam backends de mentira separados: "ollama" narra e
"openai" é o assistente, cada um com o seu roteiro de respostas."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.assistant import (
    Catalog,
    CatalogModel,
    ProposalError,
    history_for_model,
    message,
    model_size_b,
    parse_block,
    split_reply,
    validate_adjustment,
    validate_creation,
)
from app.assistant_prompts import build_system_prompt
from app.backends.base import GenerationResult
from app.config import PRESET_GUIDE, PRESETS, AppConfig
from app.engine import create_story
from app.server import create_app
from app.storage import StorageManager
from conftest import FakeChatBackend, WordTokenizer


def proposal(data: dict, intro: str = "Combinado. Vou propor assim.") -> str:
    return f"{intro}\n<proposta>\n{json.dumps(data, ensure_ascii=False)}\n</proposta>"


CREATION = {
    "tipo": "aventura", "title": "A torre de sal", "context": "You are Mira, a salt witch on a drowned coast.",
    "memory": "", "opening": "The tide pulls back from the tower door and you notice",
    "texts_language": "en", "language_mode": "en",
    "narrator": {"backend": "ollama", "model": "qwen3.5:4b", "preset": "qwen35_narrative"},
    "preset_reason": "Modelo de chat de 4B: o Qwen 3.5 Narrativa vai melhor.",
    "system_prompt": "You narrate a quiet, eerie coastal tale. Short paragraphs.",
    "parametros": {"inference.temperature": 0.85},
}


class Rig:
    def __init__(self, tmp_path, assistant_replies=(), narration=None):
        self.narrator = FakeChatBackend(list(narration or [" the sea is calm."] * 20),
                                        models=["qwen3.5:4b", "aidungeon:latest", "llama3.2:3b"])
        self.assistant = FakeChatBackend(list(assistant_replies), models=["gpt-test"])
        self.app = create_app(
            AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"),
            backends={"ollama": self.narrator, "openai": self.assistant}, tokenizer=WordTokenizer(),
            storage=StorageManager(tmp_path / "saves", recycle=False),
        )
        self.client = TestClient(self.app)
        self.saves = tmp_path / "saves"

    def story(self, **extra):
        body = {"title": "Torre", "context": "You are Arthur, a wizard.", "opening": "You reach a tower and notice",
                "backend": "ollama", "model": "qwen3.5:4b", "preset": "qwen35_narrative", **extra}
        return self.client.post("/api/stories", json=body).json()["story"]

    def say(self, sid: str, text: str):
        return self.client.post(f"/api/stories/{sid}/assistant/messages",
                                json={"text": text, "backend": "openai", "model": "gpt-test"})


# -- protocolo ----------------------------------------------------------------------------


def test_reply_is_split_into_conversation_and_proposal():
    visible, block = split_reply('<think>pensando</think>Olá!\n<proposta>\n{"a": 1}\n</proposta>\nAté já.')
    assert visible == "Olá!\n\nAté já." and block == '{"a": 1}'
    assert split_reply("Só conversa.") == ("Só conversa.", None)
    # o modelo parou no meio do bloco: vale até o fim
    assert split_reply('Oi <proposta>{"a": 2}')[1] == '{"a": 2}'
    assert parse_block('```json\n{"b": 3}\n```') == {"b": 3}
    with pytest.raises(ProposalError):
        parse_block("{quebrado")
    with pytest.raises(ProposalError):
        parse_block("sem json")


def test_model_size_comes_from_the_name():
    assert [model_size_b(n) for n in ("qwen3.5:4b", "qwen3.5_2b", "llama3.2:3b-instruct", "gemma3:1.5b",
                                      "aidungeon", "gpt-4o")] == [4, 2, 3, 1.5, None, None]


def catalog() -> Catalog:
    return Catalog(
        models=[CatalogModel("ollama", "qwen3.5:4b", True, 4, "qwen35_narrative"),
                CatalogModel("ollama", "aidungeon:latest", False, None, "classic_2019"),
                CatalogModel("openai", "gpt-test", True, None, "api_chat")],
        chat_backends={"ollama", "openai"}, backends={"ollama", "openai"}, listed={"ollama", "openai"})


def errors_of(data):
    with pytest.raises(ProposalError) as info:
        validate_creation(data, catalog())
    return " ".join(info.value.errors)


def test_a_valid_creation_proposal_becomes_the_new_story_body():
    from app.assistant import creation_to_new_story

    checked = validate_creation(CREATION, catalog())
    body = creation_to_new_story(checked)
    assert body["model"] == "qwen3.5:4b" and body["preset"] == "qwen35_narrative"
    assert body["system_prompt"].startswith("You narrate") and body["inference"] == {"temperature": 0.85}
    assert body["narration_language"] == "en" and body["translate"] is False
    assert checked["preset_reason"].startswith("Modelo de chat de 4B")


def test_creation_refuses_combinations_that_do_not_work():
    def with_narrator(**narrator):
        return {**CREATION, "narrator": {**CREATION["narrator"], **narrator}}

    assert "não está instalado" in errors_of(with_narrator(model="qwen9:70b"))
    assert "é de chat, mas o narrador aidungeon" in errors_of(with_narrator(model="aidungeon:latest"))
    assert "classic_2019 é só para o GPT-2" in errors_of(with_narrator(preset="classic_2019", model="qwen3.5:4b"))
    assert "Preset desconhecido" in errors_of(with_narrator(preset="turbo"))
    raw = {**CREATION, "narrator": {"backend": "ollama", "model": "aidungeon:latest", "preset": "classic_2019"}}
    assert "não lê instrução de sistema" in errors_of(raw)  # GPT-2 com system_prompt
    assert "Português direto precisa" in errors_of({**raw, "system_prompt": "", "language_mode": "direct_pt"})
    assert "textos precisam estar em inglês" in errors_of({**CREATION, "texts_language": "pt"})
    assert "contexto do preset" in errors_of({**CREATION, "parametros": {"inference.num_predict": 600},
                                              "narrator": {"backend": "ollama", "model": "aidungeon:latest",
                                                           "preset": "classic_2019"}, "system_prompt": ""})
    assert "entre 0.1 e 1.5" in errors_of({**CREATION, "parametros": {"inference.temperature": 3}})
    assert "não pode ser escolhido" in errors_of({**CREATION, "parametros": {"inference.num_ctx": 99999}})
    assert "contexto permanente ou a abertura" in errors_of({**CREATION, "context": "", "opening": ""})


def test_adjustment_validation_keeps_to_the_list_and_the_limits():
    story = create_story(title="T", context="Ctx.", opening="You see", model="qwen3.5:4b", preset="qwen35_narrative")
    ok = validate_adjustment({"tipo": "ajuste", "campos": {"memory": "You fear the dark.", "inference.temperature": 0.9,
                                                           "generation.player_agency": "cut"},
                              "motivos": {"memory": "Registra o medo."}}, story)
    assert [(c["field"], c["before"], c["after"]) for c in ok["changes"]] == [
        ("memory", "", "You fear the dark."), ("inference.temperature", 0.7, 0.9),
        ("generation.player_agency", "retry", "cut")]
    assert ok["changes"][0]["reason"] == "Registra o medo."

    def errors(fields):
        with pytest.raises(ProposalError) as info:
            validate_adjustment({"tipo": "ajuste", "campos": fields}, story)
        return " ".join(info.value.errors)

    assert "não pode ser mudado" in errors({"model": "outro"})
    assert "não pode ser mudado" in errors({"turns": []})
    assert "entre 40 e 600" in errors({"inference.num_predict": 5000})
    assert "número inteiro" in errors({"inference.num_predict": 99.5})
    assert "não muda nada" in errors({"inference.temperature": 0.7})
    assert "os dois vazios" in errors({"context": "", "opening": ""})
    raw = create_story(title="T", context="Ctx.", opening="You see", model="aidungeon", preset="classic_2019")
    with pytest.raises(ProposalError) as info:
        validate_adjustment({"campos": {"prompt.system_prompt": "Be grim."}}, raw)
    assert "texto puro" in " ".join(info.value.errors)


def test_history_sent_to_the_model_starts_with_the_player_and_fits():
    conversation = {"messages": [message("assistant", "boas-vindas"), message("user", "oi"),
                                 message("assistant", "visível", raw="visível\n<proposta>{}</proposta>",
                                         status="aplicada")]}
    history = history_for_model(conversation)
    assert history[0] == {"role": "user", "content": "oi"}
    assert "<proposta>" in history[1]["content"] and "aplicada pelo jogador" in history[1]["content"]
    big = {"messages": [message("user", "x" * 5000), message("assistant", "y" * 5000)] * 10}
    assert sum(len(m["content"]) for m in history_for_model(big)) <= 16000 + 5000


# -- instrução do assistente ----------------------------------------------------------------


def test_every_preset_has_a_guide():
    assert set(PRESET_GUIDE) == set(PRESETS)
    assert all(PRESET_GUIDE[p]["para"] and PRESET_GUIDE[p]["faz"] and PRESET_GUIDE[p]["evite"] for p in PRESETS)
    assert "2B a 4B" in PRESET_GUIDE["qwen35_narrative"]["para"]


def test_creation_instruction_has_the_manual_the_catalog_and_the_preset_rule():
    text = build_system_prompt("criacao", catalog())
    for needle in ("nunca narre a aventura", "Contexto permanente: fica sempre no topo", "Texto puro (GPT-2",
                   "termine a abertura no meio de uma frase", "backend ollama: qwen3.5:4b (chat, 4B",
                   "aidungeon:latest (texto puro", "qwen35_narrative (Qwen 3.5 — Narrativa (16k))",
                   "de 2B a 4B, a primeira escolha é qwen35_narrative", '"tipo": "aventura"', "preset_reason",
                   "inference.temperature de 0.1 a 1.5"):
        assert needle in text, needle
    assert "nenhum modelo foi encontrado" in build_system_prompt("criacao", Catalog())


def test_adjustment_instruction_shows_the_current_state():
    story = create_story(title="Torre", context="You are Arthur.", opening="You see", memory="You fear spiders.",
                         model="qwen3.5:4b", preset="qwen35_narrative")
    report = {"prompt_tokens": 320, "budget": 15000,
              "sections": [{"kind": "turn", "included": False}, {"kind": "turn", "included": True}]}
    text = build_system_prompt("ajuste", catalog(), story, report)
    for needle in ("You are Arthur.", "You fear spiders.", "Instrução do narrador (system prompt):",
                   "You narrate an ongoing text adventure", "ocupa 320 de 15000 tokens", "1 turno(s) antigo(s)",
                   "Campos que você pode mudar: title, context", '"tipo": "ajuste"', "não muda os turnos"):
        assert needle in text, needle


# -- criação com IA (rascunho) ------------------------------------------------------------------


def test_creation_draft_proposes_and_becomes_the_story_conversation(tmp_path):
    rig = Rig(tmp_path, [proposal(CREATION)])
    c = rig.client
    assert c.post("/api/assistant/drafts", json={"backend": "ollama", "model": "aidungeon:latest"}).status_code == 400
    assert c.post("/api/assistant/drafts", json={"backend": "openai", "model": "nao-existe"}).status_code == 400
    draft = c.post("/api/assistant/drafts", json={"backend": "openai", "model": "gpt-test"}).json()["draft"]
    out = c.post(f"/api/assistant/drafts/{draft['id']}/messages", json={"text": "Quero algo sombrio no litoral."}).json()
    reply = out["message"]
    assert reply["content"] == "Combinado. Vou propor assim." and reply["status"] == "nova"
    body = reply["proposal"]["new_story"]
    assert body["preset"] == "qwen35_narrative" and body["system_prompt"].startswith("You narrate")
    # o assistente recebeu a instrução de criação e a conversa
    call = rig.assistant.calls[-1]
    assert "Modelos disponíveis agora" in call["system"] and call["messages"][-1]["content"] == "Quero algo sombrio no litoral."
    assert [m["role"] for m in out["draft"]["messages"]] == ["user", "assistant"]

    story = c.post("/api/stories", json={**body, "assistant_draft": draft["id"]}).json()["story"]
    assert story["settings"]["prompt"]["system_prompt"] == CREATION["system_prompt"]
    assert story["settings"]["inference"]["temperature"] == 0.85
    conversation = c.get(f"/api/stories/{story['id']}/assistant").json()["assistant"]
    assert conversation["model"] == "gpt-test" and len(conversation["messages"]) == 2
    assert c.get(f"/api/assistant/drafts/{draft['id']}").status_code == 404  # o rascunho virou a conversa


def test_broken_proposal_is_corrected_automatically(tmp_path):
    broken = 'Aqui está.\n<proposta>\n{"tipo": "aventura", "title": "X",}\n</proposta>'  # vírgula sobrando
    rig = Rig(tmp_path, [broken, proposal(CREATION, intro="")])
    draft = rig.client.post("/api/assistant/drafts", json={"backend": "openai", "model": "gpt-test"}).json()["draft"]
    reply = rig.client.post(f"/api/assistant/drafts/{draft['id']}/messages", json={"text": "pode montar"}).json()["message"]
    assert reply["proposal"]["title"] == "A torre de sal" and reply["content"] == "Aqui está."
    assert "JSON inválido" in reply["debug"][0]["content"]
    fix_call = rig.assistant.calls[-1]["messages"]
    assert fix_call[-1]["content"].startswith("[Mensagem automática do jogo") and fix_call[-2]["role"] == "assistant"


def test_proposal_that_never_validates_ends_without_proposal(tmp_path):
    wrong = proposal({**CREATION, "narrator": {"backend": "ollama", "model": "qwen9:70b", "preset": "qwen35_narrative"}})
    rig = Rig(tmp_path, [wrong, wrong, wrong])
    draft = rig.client.post("/api/assistant/drafts", json={"backend": "openai", "model": "gpt-test"}).json()["draft"]
    reply = rig.client.post(f"/api/assistant/drafts/{draft['id']}/messages", json={"text": "monta"}).json()["message"]
    assert "proposal" not in reply and "não está instalado" in reply["proposal_error"][0]
    assert "Não consegui montar uma proposta válida" in reply["content"]
    assert len(rig.assistant.calls) == 3  # a resposta e duas correções


# -- ajustes durante o jogo ---------------------------------------------------------------------


ADJUST = {"tipo": "ajuste", "campos": {"memory": "You fear the dark.", "inference.temperature": 0.95,
                                       "prompt.system_prompt": "You are a grim narrator."},
          "motivos": {"memory": "Registra o medo."}}


def test_adjustment_is_applied_and_undone(tmp_path):
    rig = Rig(tmp_path, [proposal(ADJUST)])
    story = rig.story()
    sid = story["id"]
    rev_before = rig.client.get(f"/api/sync?story={sid}").json()["rev"]
    out = rig.say(sid, "Quero um narrador mais sombrio e que lembre do meu medo do escuro.").json()
    reply = out["message"]
    assert [c["field"] for c in reply["proposal"]["changes"]] == ["memory", "inference.temperature",
                                                                  "prompt.system_prompt"]
    assert "You are Arthur, a wizard." in rig.assistant.calls[-1]["system"]  # viu o estado da aventura
    assert rig.client.get(f"/api/sync?story={sid}").json()["rev"] > rev_before  # outros aparelhos veem a conversa
    assert rig.client.get(f"/api/stories/{sid}").json()["story"]["memory"] == ""  # nada mudou sem Aplicar

    applied = rig.client.post(f"/api/stories/{sid}/assistant/apply", json={"message_id": reply["id"]}).json()
    s = applied["story"]
    assert s["memory"] == "You fear the dark." and s["settings"]["inference"]["temperature"] == 0.95
    assert s["settings"]["prompt"]["system_prompt"] == "You are a grim narrator."
    conversation = applied["assistant"]
    assert conversation["messages"][-1]["status"] == "aplicada" and len(conversation["applied"]) == 1
    rig.client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "look"})
    narrator_call = rig.narrator.calls[-1]
    assert narrator_call["system"].startswith("You are a grim narrator.")
    # no modo chat, a memória vai junto da instrução de sistema
    assert "You fear the dark." in narrator_call["system"] + json.dumps(narrator_call["messages"])
    again = rig.client.post(f"/api/stories/{sid}/assistant/apply", json={"message_id": reply["id"]})
    assert again.status_code == 409  # já aplicada

    apply_id = conversation["applied"][0]["id"]
    undone = rig.client.post(f"/api/stories/{sid}/assistant/undo", json={"apply_id": apply_id}).json()
    s = undone["story"]
    assert s["memory"] == "" and s["settings"]["inference"]["temperature"] == 0.7
    assert s["settings"]["prompt"]["system_prompt"].startswith("You narrate an ongoing text adventure")
    assert undone["assistant"]["messages"][-1]["status"] == "desfeita"
    assert rig.client.post(f"/api/stories/{sid}/assistant/undo", json={"apply_id": apply_id}).status_code == 409


def test_proposal_made_before_an_edit_is_refused(tmp_path):
    rig = Rig(tmp_path, [proposal(ADJUST)])
    sid = rig.story()["id"]
    reply = rig.say(sid, "mais sombrio").json()["message"]
    rig.client.patch(f"/api/stories/{sid}", json={"memory": "You are hungry."})  # o jogador editou no meio
    res = rig.client.post(f"/api/stories/{sid}/assistant/apply", json={"message_id": reply["id"]})
    assert res.status_code == 409 and res.json()["kind"] == "stale_proposal" and "memory" in res.json()["error"]
    story = rig.client.get(f"/api/stories/{sid}").json()
    assert story["story"]["memory"] == "You are hungry."
    assert story["assistant"]["messages"][-1]["status"] == "desatualizada"


def test_undo_refuses_when_the_field_changed_after_the_adjustment(tmp_path):
    rig = Rig(tmp_path, [proposal(ADJUST)])
    sid = rig.story()["id"]
    reply = rig.say(sid, "mais sombrio").json()["message"]
    applied = rig.client.post(f"/api/stories/{sid}/assistant/apply", json={"message_id": reply["id"]}).json()
    rig.client.patch(f"/api/stories/{sid}", json={"memory": "Edited by hand."})
    res = rig.client.post(f"/api/stories/{sid}/assistant/undo", json={"apply_id": applied["assistant"]["applied"][0]["id"]})
    assert res.status_code == 409 and res.json()["kind"] == "stale_proposal"
    assert rig.client.get(f"/api/stories/{sid}").json()["story"]["memory"] == "Edited by hand."


def test_discarded_proposal_cannot_be_applied(tmp_path):
    rig = Rig(tmp_path, [proposal(ADJUST)])
    sid = rig.story()["id"]
    reply = rig.say(sid, "mais sombrio").json()["message"]
    out = rig.client.post(f"/api/stories/{sid}/assistant/discard", json={"message_id": reply["id"]}).json()
    assert out["assistant"]["messages"][-1]["status"] == "descartada"
    assert rig.client.post(f"/api/stories/{sid}/assistant/apply", json={"message_id": reply["id"]}).status_code == 409
    assert "descartada pelo jogador" in json.dumps(history_for_model(out["assistant"]))


def test_assistant_talks_while_the_narrator_holds_the_lock_but_apply_waits(tmp_path):
    rig = Rig(tmp_path, [proposal(ADJUST)])
    sid = rig.story()["id"]
    rig.app.state.lock.acquire()  # uma narração em andamento
    try:
        res = rig.say(sid, "mais sombrio")
        assert res.status_code == 200 and res.json()["message"]["proposal"]  # o assistente não esperou
        blocked = rig.client.post(f"/api/stories/{sid}/assistant/apply", json={"message_id": res.json()["message"]["id"]})
        assert blocked.status_code == 409 and "narração está em andamento" in blocked.json()["error"]
    finally:
        rig.app.state.lock.release()
    ok = rig.client.post(f"/api/stories/{sid}/assistant/apply", json={"message_id": res.json()["message"]["id"]})
    assert ok.status_code == 200


def test_first_message_needs_a_chat_model_for_the_assistant(tmp_path):
    rig = Rig(tmp_path, [])
    sid = rig.story()["id"]
    res = rig.client.post(f"/api/stories/{sid}/assistant/messages", json={"text": "oi"})
    assert res.status_code == 400 and "modelo do assistente" in res.json()["error"]
    res = rig.client.put(f"/api/stories/{sid}/assistant/model", json={"backend": "ollama", "model": "aidungeon:latest"})
    assert res.status_code == 400 and "texto puro" in res.json()["error"]


class GatedBackend(FakeChatBackend):
    """Assistente que transmite em pedaços e espera um sinal no meio (Parar, ocupado)."""

    supports_stream = True

    def __init__(self):
        super().__init__([], models=["gpt-test"])
        self.started = threading.Event()
        self.release = threading.Event()

    def complete_chat(self, system, messages, model, settings, seed, on_stream=None):
        self.calls.append({"system": system, "messages": messages})
        on_stream("content", "Pensando no ")
        self.started.set()
        self.release.wait(5)
        on_stream("content", "seu pedido.")
        return GenerationResult(text="Pensando no seu pedido.")


def test_one_reply_at_a_time_live_text_and_stop(tmp_path):
    rig = Rig(tmp_path, [])
    gated = GatedBackend()
    rig.app.state.backends["openai"] = gated
    sid = rig.story()["id"]
    results = {}
    worker = threading.Thread(target=lambda: results.setdefault("first", rig.say(sid, "primeira")))
    worker.start()
    assert gated.started.wait(5)
    live = rig.client.get(f"/api/assistant-live?key={sid}").json()
    assert live["active"] and live["text"] == "Pensando no"
    busy = rig.say(sid, "segunda")
    assert busy.status_code == 409 and busy.json()["kind"] == "assistant_busy"
    assert rig.client.post("/api/assistant/stop", json={"key": sid}).json() == {"stopping": True}
    gated.release.set()
    worker.join(5)
    stopped = results["first"].json()["message"]
    assert stopped["stopped"] and stopped["content"] == "(Resposta interrompida.)"
    assert not rig.client.get(f"/api/assistant-live?key={sid}").json()["active"]


def test_conversation_never_reaches_the_narrator(tmp_path):
    rig = Rig(tmp_path, ["Segredo do assistente: XYZZY."])
    sid = rig.story()["id"]
    rig.say(sid, "oi")
    rig.client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "look"})
    call = rig.narrator.calls[-1]
    assert "XYZZY" not in call["system"] and "XYZZY" not in json.dumps(call["messages"])
    assert "XYZZY" not in json.dumps(rig.client.get(f"/api/stories/{sid}/context").json())


def test_conversation_lives_next_to_the_save_and_travels_with_it(tmp_path):
    rig = Rig(tmp_path, ["Olá, jogador."])
    sid = rig.story()["id"]
    rig.say(sid, "oi")
    sidecar = rig.saves / "assistente" / f"{sid}.json"
    assert sidecar.is_file()
    assert "assistant" not in json.loads((rig.saves / f"{sid}.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in rig.client.get("/api/stories").json()] == [sid]  # não aparece como aventura
    exported = rig.client.get(f"/api/stories/{sid}/export?format=json").json()
    assert exported["assistant"]["messages"][-1]["content"] == "Olá, jogador."
    assert "Olá, jogador." not in rig.client.get(f"/api/stories/{sid}/export?format=txt").text
    imported = rig.client.post("/api/stories/import", json=exported).json()["story"]
    assert imported["id"] != sid
    assert rig.client.get(f"/api/stories/{imported['id']}/assistant").json()["assistant"]["messages"][-1]["content"] == "Olá, jogador."
    rig.client.delete(f"/api/stories/{sid}")
    assert not sidecar.exists()
    assert list((rig.saves / ".apagadas").glob(f"{sid}-*-assistente.json"))  # foi junto para a lixeira


def test_saving_the_conversation_does_not_make_it_the_story_in_use(tmp_path):
    rig = Rig(tmp_path, ["ok"])
    a = rig.story(title="A")["id"]
    b = rig.story(title="B")["id"]
    latest = rig.client.get(f"/api/sync?story={a}").json()["latest"]
    assert latest["id"] == b
    rig.say(a, "oi")
    assert rig.client.get(f"/api/sync?story={a}").json()["latest"]["id"] == b


# -- contexto do assistente no Ollama ----------------------------------------------------------


def test_history_shrinks_to_fit_the_ollama_context():
    from app.assistant import HISTORY_CHARS, assistant_inference, history_budget

    system = "x" * 12000  # instrução grande (manual + estado de uma aventura longa)
    small = history_budget("ollama", system)
    assert 1500 <= small < HISTORY_CHARS
    # cabe: instrução + conversa + resposta dentro do contexto (com a estimativa de 3 caracteres por token)
    inference = assistant_inference("ollama")
    assert (len(system) + small) / 3 + inference.num_predict < inference.num_ctx
    assert history_budget("ollama", system, 16384) > small  # com o contexto do narrador, cabe mais
    assert history_budget("openai", system) == HISTORY_CHARS  # API: contexto grande
    assert history_budget("ollama", "x" * 60000) == 1500  # nunca some a pergunta do jogador
    conversation = {"messages": [message("user", "a" * 3000), message("assistant", "b" * 3000), message("user", "c" * 3000)]}
    assert [m["content"][0] for m in history_for_model(conversation, 4000)] == ["c"]


def test_same_model_as_the_narrator_uses_the_narrator_context(tmp_path):
    # o assistente usa o próprio Qwen 3.5 do narrador: o Ollama não precisa recarregar o modelo
    rig = Rig(tmp_path, narration=[" the sea is calm.", "Olá, sou o assistente.", "De novo."])
    sid = rig.story()["id"]
    res = rig.client.post(f"/api/stories/{sid}/assistant/messages",
                          json={"text": "oi", "backend": "ollama", "model": "qwen3.5:4b"})
    assert res.json()["message"]["content"] == "Olá, sou o assistente."
    assert rig.narrator.calls[-1]["settings"].num_ctx == 16384  # o do preset qwen35_narrative
    # outro modelo local: o contexto próprio do assistente
    rig.client.put(f"/api/stories/{sid}/assistant/model", json={"backend": "ollama", "model": "llama3.2:3b"})
    rig.client.post(f"/api/stories/{sid}/assistant/messages", json={"text": "e agora?"})
    assert rig.narrator.calls[-1]["settings"].num_ctx == 8192
