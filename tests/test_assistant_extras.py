"""Itens que faltavam do desenho do assistente (docs/plano-assistente.md, "Previsto
no desenho: feito em 01/12/2026"): o tamanho da resposta num ajuste, a Depuração (resposta bruta, correções e
tokens), a fila do Ollama, o que o assistente recebe (GET /api/assistant/preview),
o guia dos presets e as mensagens antigas.

Como em test_assistant.py, "ollama" narra e "openai" é o assistente, os dois de
mentira; nenhum teste fala com o Ollama de verdade."""

from __future__ import annotations

import threading
import time

import pytest

from app.assistant import (
    MAX_MESSAGES,
    ProposalError,
    estimate_tokens,
    message,
    run_reply,
    trim_conversation,
    validate_adjustment,
)
from app.assistant_prompts import build_system_prompt
from app.backends.base import GenerationResult
from app.config import PRESETS
from app.engine import create_story
from conftest import FakeChatBackend
from test_assistant import CREATION, Rig, catalog, proposal

# -- tamanho da resposta num ajuste -------------------------------------------------------------


def test_adjustment_cannot_spend_half_the_context_on_the_reply():
    classic = create_story(title="Caverna", context="You are a knight.", opening="You enter the cave and",
                           model="aidungeon:latest", preset="classic_2019")
    with pytest.raises(ProposalError) as info:
        validate_adjustment({"campos": {"inference.num_predict": 600}}, classic)
    assert "contexto desta aventura (1024 tokens)" in info.value.errors[0] and "menos de 512" in info.value.errors[0]
    assert validate_adjustment({"campos": {"inference.num_predict": 120}}, classic)["changes"][0]["after"] == 120
    qwen = create_story(title="Torre", context="You are Arthur.", opening="You see", model="qwen3.5:4b",
                        preset="qwen35_narrative")
    assert validate_adjustment({"campos": {"inference.num_predict": 600}}, qwen)["changes"][0]["after"] == 600
    # o assistente fica sabendo do limite antes de propor
    assert "inference.num_predict precisa ficar abaixo de 512" in build_system_prompt("ajuste", catalog(), classic)


# -- Depuração: resposta bruta, correções e tokens ----------------------------------------------


def test_reply_keeps_the_first_answer_the_corrections_and_the_tokens(tmp_path):
    broken = 'Aqui está.\n<proposta>\n{"tipo": "aventura", "title": "X",}\n</proposta>'  # vírgula sobrando
    rig = Rig(tmp_path, [broken, proposal(CREATION, intro="")])
    draft = rig.client.post("/api/assistant/drafts", json={"backend": "openai", "model": "gpt-test"}).json()["draft"]
    reply = rig.client.post(f"/api/assistant/drafts/{draft['id']}/messages", json={"text": "pode montar"}).json()["message"]
    # a resposta e a correção: 20 tokens enviados e 7 recebidos em cada (contagem do backend)
    assert reply["usage"] == {"prompt": 40, "completion": 14, "calls": 2, "estimated": False, "backend": "openai"}
    assert '"title": "X",}' in reply["first_raw"]  # a primeira resposta, com o JSON quebrado
    assert '"title": "X",}' not in reply["raw"] and "A torre de sal" in reply["raw"]
    assert reply["debug"][0]["role"] == "user" and reply["debug"][0]["errors"]
    assert reply["debug"][1]["role"] == "assistant"
    # a conversa guardada leva tudo isso (a página mostra na Depuração)
    saved = rig.client.get(f"/api/assistant/drafts/{draft['id']}").json()["draft"]["messages"][-1]
    assert saved["usage"]["calls"] == 2 and saved["first_raw"] == reply["first_raw"]


class NoCounts(FakeChatBackend):
    """Backend que não informa quantos tokens leu e escreveu."""

    def complete_chat(self, system, messages, model, settings, seed):
        result = super().complete_chat(system, messages, model, settings, seed)
        return GenerationResult(text=result.text)


def test_tokens_are_estimated_when_the_backend_does_not_count():
    backend = NoCounts(["Olá! Que aventura você quer?"], models=["gpt-test"])
    reply = run_reply(backend, "openai", "gpt-test", "x" * 3000, [{"role": "user", "content": "y" * 300}],
                      lambda data: data)
    usage = reply.message["usage"]
    assert usage["estimated"] and usage["calls"] == 1
    assert usage["prompt"] == estimate_tokens(3300) == 1100
    assert usage["completion"] == estimate_tokens(len("Olá! Que aventura você quer?"))
    assert "first_raw" not in reply.message  # sem correção, a resposta bruta é uma só


# -- mensagens antigas ---------------------------------------------------------------------------


def test_old_messages_leave_with_their_applied_adjustments():
    conversation = {"messages": [message("user", f"m{i}") for i in range(MAX_MESSAGES + 5)], "applied": []}
    first, last = conversation["messages"][0], conversation["messages"][-1]
    conversation["applied"] = [{"id": "a1", "message_id": first["id"]}, {"id": "a2", "message_id": last["id"]}]
    trim_conversation(conversation)
    assert len(conversation["messages"]) == MAX_MESSAGES and conversation["messages"][0]["content"] == "m5"
    assert [e["id"] for e in conversation["applied"]] == ["a2"]  # sem o cartão, não há Desfazer


# -- guia dos presets -----------------------------------------------------------------------------


def test_presets_bring_their_guide_for_the_selectors(tmp_path):
    presets = Rig(tmp_path).client.get("/api/presets").json()["presets"]
    assert {p["id"] for p in presets} == set(PRESETS)
    for preset in presets:
        assert preset["guide"]["para"] and preset["guide"]["evite"], preset["id"]
    qwen = next(p for p in presets if p["id"] == "qwen35_narrative")
    assert "2B a 4B" in qwen["guide"]["para"]


# -- o que o assistente recebe (Depuração e custo por API) ----------------------------------------


def test_preview_shows_what_the_assistant_receives_without_calling_it(tmp_path):
    rig = Rig(tmp_path, ["Olá, jogador.", "Que aventura você quer?"])
    sid = rig.story()["id"]  # a criação já pede a continuação da abertura ao narrador
    rig.say(sid, "oi")
    calls = len(rig.assistant.calls)
    narrated = len(rig.narrator.calls)
    out = rig.client.get(f"/api/assistant/preview?backend=openai&model=gpt-test&story_id={sid}").json()
    assert out["kind"] == "ajuste" and out["api"] is True
    assert "Aventura em andamento" in out["system"] and "You are Arthur, a wizard." in out["system"]
    assert [m["role"] for m in out["messages"]] == ["user", "assistant"] and out["messages_sent"] == 2
    tokens = out["tokens"]
    assert tokens["system"] == estimate_tokens(len(out["system"]))
    assert tokens["total"] == tokens["system"] + tokens["history"] and tokens["reply_max"] == 1500
    assert tokens["context"] is None  # API: o contexto é o do modelo
    # só os números, para o aviso de custo
    short = rig.client.get(f"/api/assistant/preview?backend=openai&model=gpt-test&story_id={sid}&full=0").json()
    assert "system" not in short and "messages" not in short and short["tokens"] == tokens

    # criação: sem rascunho, a instrução sozinha; com rascunho, a conversa dele
    new = rig.client.get("/api/assistant/preview?backend=ollama&model=qwen3.5:4b").json()
    assert new["kind"] == "criacao" and new["api"] is False and "Modelos disponíveis agora" in new["system"]
    assert new["messages"] == [] and new["tokens"]["context"] == 8192
    draft = rig.client.post("/api/assistant/drafts", json={"backend": "openai", "model": "gpt-test"}).json()["draft"]
    rig.client.post(f"/api/assistant/drafts/{draft['id']}/messages", json={"text": "quero mistério"})
    calls = len(rig.assistant.calls)
    drafted = rig.client.get(f"/api/assistant/preview?backend=openai&model=gpt-test&draft_id={draft['id']}").json()
    assert [m["content"] for m in drafted["messages"]] == ["quero mistério", "Que aventura você quer?"]

    # o mesmo modelo do narrador no Ollama: o contexto do narrador (o Ollama não recarrega)
    same = rig.client.get(f"/api/assistant/preview?backend=ollama&model=qwen3.5:4b&story_id={sid}").json()
    assert same["tokens"]["context"] == 16384
    assert len(rig.assistant.calls) == calls and len(rig.narrator.calls) == narrated  # nada foi pedido aos modelos
    assert rig.client.get("/api/assistant/preview?backend=nada&model=x").status_code == 400
    assert rig.client.get("/api/assistant/preview?backend=openai&model=x&story_id=naoexiste").status_code == 404


# -- fila do Ollama ---------------------------------------------------------------------------------


class OneAtATimeOllama(FakeChatBackend):
    """Ollama sem OLLAMA_NUM_PARALLEL: atende um pedido por vez. O primeiro (a
    narração) espera um sinal para terminar; o seguinte espera a vez."""

    def __init__(self, responses, models):
        super().__init__(responses, models=models)
        self.slot = threading.Lock()
        self.narrating = threading.Event()
        self.release = threading.Event()

    def complete_chat(self, system, messages, model, settings, seed):
        with self.slot:
            if not self.narrating.is_set():
                self.narrating.set()
                self.release.wait(5)
            return super().complete_chat(system, messages, model, settings, seed)


def test_assistant_waiting_behind_an_ollama_narration_is_marked_queued(tmp_path):
    rig = Rig(tmp_path)
    sid = rig.story()["id"]
    # texto novo para a narração: repetir o da abertura faria o motor gerar de novo
    ollama = OneAtATimeOllama([" a gull cries above the waves.", "Olá! Em que posso ajudar?"], models=["qwen3.5:4b"])
    rig.app.state.backends["ollama"] = ollama
    narrated = {}
    narration = threading.Thread(target=lambda: narrated.setdefault("res", rig.client.post(
        f"/api/stories/{sid}/act", json={"mode": "do", "text": "look"})))
    narration.start()
    assert ollama.narrating.wait(5)
    answer = {}
    asking = threading.Thread(target=lambda: answer.setdefault("res", rig.client.post(
        f"/api/stories/{sid}/assistant/messages", json={"text": "oi", "backend": "ollama", "model": "qwen3.5:4b"})))
    asking.start()
    live = {}
    deadline = time.time() + 5
    while time.time() < deadline and not live.get("active"):
        live = rig.client.get(f"/api/assistant-live?key={sid}").json()
        time.sleep(0.02)
    try:
        # o assistente começou, não escreveu nada e a narração ocupa o mesmo Ollama
        assert live["active"] and live["text"] == "" and live["queued"] is True
        # a consulta com a versão de agora continua respondendo inteira enquanto espera
        again = rig.client.get(f"/api/assistant-live?key={sid}&v={live['version']}").json()
        assert again.get("queued") is True
    finally:
        ollama.release.set()
        narration.join(5)
        asking.join(5)
    assert narrated["res"].status_code == 200 and answer["res"].status_code == 200
    assert answer["res"].json()["message"]["content"] == "Olá! Em que posso ajudar?"
    assert rig.client.get(f"/api/assistant-live?key={sid}").json()["queued"] is False
