"""Vários aparelhos na mesma aventura: revisão por aventura, GET /api/sync, recusa
de operações feitas sobre uma cópia velha, gravação que insiste quando o arquivo
está ocupado e a página que acompanha o outro aparelho.

Nada aqui abre porta nem chama modelo: TestClient, backends de mentira e, para a
página, funções do web/app.js rodadas no Node com um DOM de mentira.
"""

import json
import logging
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.storage as storage_module
from app.backends.base import BackendUnavailable
from app.config import AppConfig
from app.engine import create_story
from app.remote import DEFAULT_PORT, NullListener, RemoteController
from app.server import BUSY_MESSAGE, STALE_MESSAGE, StorySync, _QuietSync, create_app
from app.storage import BUSY_DELAYS, StorageManager, StoryNotFound
from conftest import FakeBackend, FakeTranslator, WordTokenizer

ROOT = Path(__file__).resolve().parent.parent
NEW = {"title": "Torre", "context": "You are Arthur, a wizard.", "opening": "You arrive at a tower and notice"}
NARRATION = [" a door.", "The door opens.", "A ghost appears.", "The ghost bows.", "Rain begins to fall.",
             "A bell rings twice.", "The stairs creak loudly."]


class PassageTranslator(FakeTranslator):
    """FakeTranslator que também serve à tradução de um trecho clicado."""

    def problem(self, settings):
        return None


class Rig:
    """Um jogo com backend de mentira; `client` faz o papel de qualquer aparelho."""

    def __init__(self, tmp_path, responses=None, backend=None, translation=None, **options):
        self.backend = backend or FakeBackend(list(NARRATION if responses is None else responses))
        self.translator = translation or PassageTranslator()
        self.app = create_app(
            AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"), backend=self.backend,
            tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "saves", recycle=False),
            translation=self.translator, **options,
        )
        self.client = TestClient(self.app)

    def new(self, **extra):
        return self.client.post("/api/stories", json={**NEW, **extra}).json()

    def sync(self, sid=None, **params):
        if sid:
            params["story"] = sid
        return self.client.get("/api/sync", params=params).json()

    def story(self, sid):
        return self.client.get(f"/api/stories/{sid}").json()


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


# -- revisão por aventura --------------------------------------------------------------


def test_every_save_bumps_the_revision_of_that_story(rig):
    data = rig.new(translate=True)
    sid, rev = data["story"]["id"], data["rev"]
    assert isinstance(rev, int) and rig.sync(sid)["rev"] == rev
    assert rig.story(sid)["rev"] == rev  # ler não muda nada

    def bumped(response):
        nonlocal rev
        assert response.status_code == 200, response.text
        now = rig.sync(sid)["rev"]
        assert now == rev + 1, "cada gravação sobe a revisão em um"
        rev = now
        return response.json()

    acted = bumped(rig.client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "abro a porta"}))
    assert acted["rev"] == rev
    assert bumped(rig.client.post(f"/api/stories/{sid}/translate"))["rev"] == rev  # tradução da história
    passage = bumped(rig.client.post(f"/api/stories/{sid}/passages/translate", json={"text": "The door opens."}))
    assert passage["rev"] == rev  # tradução de um trecho clicado
    assert bumped(rig.client.post(f"/api/stories/{sid}/retry"))["rev"] == rev
    turn = rig.story(sid)["story"]["turns"][-1]["id"]
    bumped(rig.client.put(f"/api/stories/{sid}/turns/{turn}/version", json={"index": 0}))
    bumped(rig.client.put(f"/api/stories/{sid}/turns/{turn}", json={"result": "The door stays shut."}))
    bumped(rig.client.patch(f"/api/stories/{sid}", json={"title": "Torre alta"}))
    bumped(rig.client.put(f"/api/stories/{sid}/settings", json={"inference": {"temperature": 0.7}}))
    bumped(rig.client.post(f"/api/stories/{sid}/undo"))
    assert rig.story(sid)["rev"] == rev
    bumped(rig.client.delete(f"/api/stories/{sid}"))  # quem a tem aberta percebe e descobre que sumiu
    assert rig.client.get(f"/api/stories/{sid}").status_code == 404


def test_rejected_generation_and_reads_do_not_bump(tmp_path):
    rig = Rig(tmp_path, responses=[" a door.", "", "", "", ""])
    data = rig.new()
    sid, rev = data["story"]["id"], data["rev"]
    rejected = rig.client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "wait"}).json()
    assert not rejected["report"]["accepted"] and rejected["rev"] == rev  # nada foi gravado
    for path in (f"/api/stories/{sid}", f"/api/stories/{sid}/preview", f"/api/stories/{sid}/context",
                 "/api/stories", "/api/stories/latest"):
        assert rig.client.get(path).status_code == 200
    assert rig.sync(sid)["rev"] == rev
    assert rig.client.get("/api/stories/latest").json()["rev"] == rev


def test_revisions_are_per_story_and_survive_only_in_memory(tmp_path):
    rig = Rig(tmp_path)
    first, second = rig.new(), rig.new(title="Segunda")
    a, b = first["story"]["id"], second["story"]["id"]
    before = rig.sync(b)["rev"]
    rig.client.post(f"/api/stories/{a}/act", json={"mode": "do", "text": "open the door"})
    assert rig.sync(a)["rev"] == first["rev"] + 1 and rig.sync(b)["rev"] == before
    # Outro processo (o jogo foi fechado e aberto): as contagens partem de outro ponto,
    # e a página que ficou aberta com a revisão antiga percebe a diferença.
    again = Rig(tmp_path)
    assert again.story(a)["rev"] == again.sync(a)["rev"]
    old = StorySync()
    old._base -= 60_000  # um jogo aberto um minuto antes
    assert StorySync().rev(a) > old.rev(a) + 1000


def test_empty_game_has_nothing_to_sync(rig):
    assert rig.client.get("/api/stories/latest").json() == {
        "story": None, "report": None, "error": None, "display": None, "rev": None}
    state = rig.sync()
    assert state["busy"] is False and state["busy_story_id"] is None and state["latest"] is None
    assert state["rev"] == 0 and isinstance(state["seq"], int)


# -- GET /api/sync ---------------------------------------------------------------------


def test_sync_reports_state_and_takes_the_unchanged_shortcut(rig):
    data = rig.new()
    sid, rev = data["story"]["id"], data["rev"]
    full = rig.sync(sid)
    assert full == {
        "rev": rev, "busy": False, "busy_story_id": None,
        "live_version": rig.client.get("/api/live").json()["version"],
        "translate_version": rig.client.get("/api/translate-live").json()["version"],
        "latest": {"id": sid, "title": "Torre"}, "seq": full["seq"], "latest_seq": full["seq"],
    }
    # com a revisão atual e nada em andamento, a resposta é mínima (como em /api/live)
    assert rig.sync(sid, rev=rev) == {"unchanged": True, "rev": rev}
    assert rig.sync(sid, rev=rev, seq=full["seq"]) == {"unchanged": True, "rev": rev}
    assert "unchanged" not in rig.sync(sid, rev=rev - 1)
    assert "unchanged" not in rig.sync(rev=rev)  # sem aventura não há o que comparar
    assert rig.client.get("/api/sync", params={"story": sid, "rev": "abc"}).status_code == 422
    assert rig.client.get("/api/sync", params={"story": "x" * 65}).status_code == 422
    # uma aventura que este processo nunca gravou (ou que nem existe) tem a revisão de partida
    assert rig.sync("f" * 32)["rev"] == rig.sync("e" * 32)["rev"] < rev

    rig.client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "open the door"})
    changed = rig.sync(sid, rev=rev)
    assert changed["rev"] == rev + 1 and changed["seq"] == full["seq"] + 1 and changed["busy"] is False


def test_sync_tells_which_story_was_saved_last(rig):
    first = rig.new()
    a, seq = first["story"]["id"], rig.sync()["seq"]
    b = rig.new(title="Outra")["story"]["id"]
    state = rig.sync(a, rev=first["rev"], seq=seq)
    # a aventura A não mudou, mas outra foi gravada: quem manda seq fica sabendo
    assert state["latest"] == {"id": b, "title": "Outra"} and state["seq"] == seq + 1 and state["rev"] == first["rev"]
    assert state["latest_seq"] == seq + 1  # gravada depois do seq que este aparelho conhecia
    assert rig.sync(a, rev=first["rev"]) == {"unchanged": True, "rev": first["rev"]}  # sem seq, só a aventura conta
    rig.client.patch(f"/api/stories/{a}", json={"title": "Torre alta"})
    renamed = rig.sync()
    assert renamed["latest"] == {"id": a, "title": "Torre alta"} and renamed["latest_seq"] == renamed["seq"] == seq + 2
    # apagar OUTRA aventura muda a contagem geral, mas não é uma gravação nova da mais recente
    rig.client.delete(f"/api/stories/{b}")
    after = rig.sync()
    assert after["latest"] == renamed["latest"] and after["latest_seq"] == seq + 2 and after["seq"] == seq + 3
    rig.client.delete(f"/api/stories/{a}")
    gone = rig.sync()
    assert gone["latest"] is None and gone["latest_seq"] is None  # a última gravada foi apagada: nada a oferecer
    c = rig.new(title="Terceira")["story"]["id"]
    rig.client.post(f"/api/stories/{c}/passages/translate", json={"text": "a door."})
    assert rig.sync()["latest"] == {"id": c, "title": "Terceira"}


def test_sync_is_busy_while_the_lock_is_held(rig):
    data = rig.new()
    sid, rev = data["story"]["id"], data["rev"]
    rig.app.state.lock.acquire()  # ex.: gravando uma tradução, sem aventura declarada
    try:
        state = rig.sync(sid, rev=rev)
        assert state["busy"] is True and state["busy_story_id"] is None and state["rev"] == rev
        assert "unchanged" not in state  # ocupado nunca é "nada mudou"
        # com a trava presa, uma jogada de outro aparelho é recusada sem perder nada
        res = rig.client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "open the door"})
        assert res.status_code == 409 and res.json() == {"error": BUSY_MESSAGE, "kind": "busy"}
    finally:
        rig.app.state.lock.release()
    assert rig.sync(sid, rev=rev) == {"unchanged": True, "rev": rev}
    assert rig.story(sid)["story"]["turns"][-1]["result"] == " a door."


class SpyBackend(FakeBackend):
    """No meio da geração, consulta o servidor como outro aparelho consultaria."""

    probe = None

    def __init__(self, responses):
        super().__init__(responses)
        self.seen = []

    def complete(self, prompt, model, settings, seed):
        if self.probe:
            self.seen.append(self.probe())
        return super().complete(prompt, model, settings, seed)


class SpyTranslator(PassageTranslator):
    """Consulta o servidor enquanto a entrada do jogador ainda é traduzida (antes da geração)."""

    probe = None

    def __init__(self):
        super().__init__()
        self.seen = []

    def translate(self, text, src, tgt, settings, on_stream=None):
        if self.probe and src == "pt":
            self.seen.append(self.probe())
        return super().translate(text, src, tgt, settings)


def test_sync_names_the_story_being_generated(tmp_path):
    backend, translator = SpyBackend(list(NARRATION)), SpyTranslator()
    rig = Rig(tmp_path, backend=backend, translation=translator)
    data = rig.new(translate=True)
    sid, rev = data["story"]["id"], data["rev"]
    other = TestClient(rig.app)  # o outro aparelho, perguntando durante a jogada
    backend.probe = translator.probe = lambda: (
        other.get("/api/sync", params={"story": sid, "rev": rev}).json(),
        other.post(f"/api/stories/{sid}/undo").status_code,
    )

    acted = rig.client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "abro a porta"})
    assert acted.status_code == 200 and len(acted.json()["story"]["turns"]) == 2
    # já na tradução da entrada, antes de a geração começar, a aventura aparece como ocupada
    assert [state["busy_story_id"] for state, _ in translator.seen] == [sid]
    assert translator.seen[0][0]["busy"] is True and translator.seen[0][0]["rev"] == rev
    for state, refused in backend.seen:
        assert state["busy"] is True and state["busy_story_id"] == sid and state["rev"] == rev
        assert refused == 409  # o outro aparelho não mexe na aventura no meio da geração
    assert len(backend.seen) == 1
    done = rig.sync(sid, rev=rev)
    assert done["busy"] is False and done["busy_story_id"] is None and done["rev"] == rev + 1

    # uma aventura nova também declara quem é assim que existe
    backend.seen.clear()
    backend.probe = lambda: other.get("/api/sync").json()
    created = rig.new(title="Nova")
    assert [state["busy_story_id"] for state in backend.seen] == [created["story"]["id"]]
    assert rig.sync()["busy_story_id"] is None


def test_busy_story_is_cleared_when_the_operation_fails(tmp_path):
    rig = Rig(tmp_path)
    sid = rig.new()["story"]["id"]
    rig.backend.error = BackendUnavailable("fora do ar")
    assert rig.client.post(f"/api/stories/{sid}/act", json={"mode": "continue"}).status_code == 503
    state = rig.sync(sid)
    assert state["busy"] is False and state["busy_story_id"] is None
    assert rig.app.state.sync.busy_story_id is None and not rig.app.state.lock.locked()


def test_sync_polls_stay_out_of_the_access_log():
    quiet = _QuietSync()

    def access(path):
        return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                                 ("127.0.0.1:5000", "GET", path, "1.1", 200), None)

    assert not quiet.filter(access("/api/sync?story=abc&rev=3"))
    assert quiet.filter(access("/api/stories")) and quiet.filter(access("/api/live?v=1"))
    assert quiet.filter(logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "sem argumentos", None, None))


# -- operações sobre uma cópia velha ------------------------------------------------------


def two_turns(rig):
    """A aventura como o aparelho atrasado a viu (1 turno) e como está agora (2 turnos)."""
    data = rig.new()
    sid = data["story"]["id"]
    seen = {"expect_turns": 1, "expect_last": data["story"]["turns"][-1]["id"]}
    now = rig.client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "open the door"}).json()
    return sid, seen, now


def assert_stale(response):
    assert response.status_code == 409
    assert response.json() == {"error": STALE_MESSAGE, "kind": "stale"}
    assert "outro aparelho" in STALE_MESSAGE and "tente de novo" in STALE_MESSAGE


def test_stale_undo_is_refused_and_changes_nothing(rig):
    sid, seen, now = two_turns(rig)
    calls = len(rig.backend.calls)
    assert_stale(rig.client.post(f"/api/stories/{sid}/undo", json=seen))
    assert_stale(rig.client.post(f"/api/stories/{sid}/undo", json={"expect_turns": 2, "expect_last": seen["expect_last"]}))
    assert_stale(rig.client.post(f"/api/stories/{sid}/undo", json={"expect_last": None}))  # "não havia turno nenhum"
    assert_stale(rig.client.post(f"/api/stories/{sid}/undo", json={"expect_turns": 3}))
    after = rig.story(sid)
    assert after["story"] == now["story"] and after["rev"] == now["rev"] and len(rig.backend.calls) == calls

    current = {"expect_turns": 2, "expect_last": now["story"]["turns"][-1]["id"]}
    undone = rig.client.post(f"/api/stories/{sid}/undo", json=current)
    assert undone.status_code == 200 and len(undone.json()["story"]["turns"]) == 1
    # sem os campos (clientes antigos) e com um corpo vazio, vale como sempre
    assert rig.client.post(f"/api/stories/{sid}/undo", json={}).status_code == 200
    assert rig.story(sid)["story"]["turns"] == []
    assert rig.client.post(f"/api/stories/{sid}/undo", json={"expect_turns": 0, "expect_last": None}).status_code == 400
    assert rig.client.post(f"/api/stories/{sid}/undo", json={"expect_turns": None}).status_code == 400  # nada a desfazer
    assert rig.client.post(f"/api/stories/{sid}/undo", json={"expect_turns": -1}).status_code == 422


def test_stale_retry_is_refused_before_calling_the_model(rig):
    sid, seen, now = two_turns(rig)
    calls = len(rig.backend.calls)
    assert_stale(rig.client.post(f"/api/stories/{sid}/retry", json=seen))
    assert len(rig.backend.calls) == calls and rig.story(sid)["story"] == now["story"]
    assert rig.client.get("/api/live").json()["active"] is False

    current = {"expect_turns": 2, "expect_last": now["story"]["turns"][-1]["id"]}
    again = rig.client.post(f"/api/stories/{sid}/retry", json=current)
    assert again.status_code == 200 and len(rig.backend.calls) == calls + 1
    turns = again.json()["story"]["turns"]
    assert len(turns) == 2 and len(turns[-1]["versions"]) == 2
    # o Tentar de novo trocou o último turno por outro: quem ainda tem o antigo na tela está atrasado
    assert turns[-1]["id"] != current["expect_last"]
    assert_stale(rig.client.post(f"/api/stories/{sid}/retry", json=current))
    assert rig.client.post(f"/api/stories/{sid}/retry").status_code == 200  # sem os campos, como sempre


def test_stale_edit_does_not_discard_the_other_devices_turns(rig):
    sid, seen, now = two_turns(rig)
    first = now["story"]["turns"][0]["id"]
    body = {"result": " a locked gate.", "discard_after": True}
    assert_stale(rig.client.put(f"/api/stories/{sid}/turns/{first}", json={**body, **seen}))
    assert_stale(rig.client.put(f"/api/stories/{sid}/turns/{first}", json={"result": "x", **seen}))  # nem sem descartar
    assert rig.story(sid)["story"] == now["story"]  # o turno do outro aparelho continua lá, e nada foi editado
    # um turno que já não existe, pedido por quem está atrasado, também é "a aventura mudou"
    assert_stale(rig.client.put(f"/api/stories/{sid}/turns/{'f' * 32}", json={"result": "x", **seen}))

    current = {"expect_turns": 2, "expect_last": now["story"]["turns"][-1]["id"]}
    assert rig.client.put(f"/api/stories/{sid}/turns/{'f' * 32}", json={"result": "x", **current}).status_code == 404
    edited = rig.client.put(f"/api/stories/{sid}/turns/{first}", json={**body, **current})
    assert edited.status_code == 200
    assert [t["result"] for t in edited.json()["story"]["turns"]] == [" a locked gate."]


def test_stale_version_switch_is_refused(rig):
    sid, _, now = two_turns(rig)
    retried = rig.client.post(f"/api/stories/{sid}/retry").json()
    turn = retried["story"]["turns"][-1]
    old = {"expect_turns": 2, "expect_last": now["story"]["turns"][-1]["id"]}  # antes do Tentar de novo
    assert_stale(rig.client.put(f"/api/stories/{sid}/turns/{turn['id']}/version", json={"index": 0, **old}))
    assert rig.story(sid)["story"]["turns"][-1]["active_version"] == 1

    current = {"expect_turns": 2, "expect_last": turn["id"]}
    switched = rig.client.put(f"/api/stories/{sid}/turns/{turn['id']}/version", json={"index": 0, **current})
    assert switched.status_code == 200 and switched.json()["story"]["turns"][-1]["active_version"] == 0
    # trocar de versão não muda os turnos: o mesmo aparelho segue em dia
    assert rig.client.put(f"/api/stories/{sid}/turns/{turn['id']}/version", json={"index": 1, **current}).status_code == 200


def test_settings_put_with_a_partial_body_keeps_the_other_fields(rig):
    sid = rig.new()["story"]["id"]
    # o aparelho A muda a temperatura; o B, com o formulário ainda antigo, muda só o tamanho da resposta
    rig.client.put(f"/api/stories/{sid}/settings", json={"inference": {"temperature": 0.9}, "context": {"memory_turns": 20}})
    before = rig.story(sid)["story"]
    data = rig.client.put(f"/api/stories/{sid}/settings", json={"inference": {"num_predict": 80}}).json()
    settings = data["story"]["settings"]
    assert settings["inference"]["num_predict"] == 80
    assert settings["inference"]["temperature"] == 0.9 and settings["context"]["memory_turns"] == 20
    expected = json.loads(json.dumps(before["settings"]))
    expected["inference"]["num_predict"] = 80
    assert settings == expected  # nenhum outro campo voltou ao que era
    assert data["story"]["model"] == before["model"] and data["story"]["backend"] == before["backend"]
    # um corpo vazio não muda nada (mas grava: é uma operação na aventura)
    assert rig.client.put(f"/api/stories/{sid}/settings", json={}).json()["story"]["settings"] == expected


# -- o modo remoto alcança a sincronização ---------------------------------------------------


def test_paired_device_syncs_and_plays_safely_over_the_remote_port(tmp_path):
    controller = RemoteController(tmp_path / "data" / "remote.json", host="0.0.0.0", port=DEFAULT_PORT,
                                  addresses=["192.168.0.10"], starter=NullListener)
    rig = Rig(tmp_path, remote=controller)
    controller.set_enabled(True)
    lan = f"http://192.168.0.10:{DEFAULT_PORT}"
    assert TestClient(rig.app, base_url=lan).get("/api/sync").status_code == 401  # sem parear, nada
    phone = TestClient(rig.app, base_url=lan)
    assert phone.get(f"/pair?k={controller.token}", follow_redirects=False).status_code == 303

    data = rig.new()  # o PC cria e joga
    sid, seen = data["story"]["id"], {"expect_turns": 1, "expect_last": data["story"]["turns"][-1]["id"]}
    assert phone.get("/api/sync", params={"story": sid, "rev": data["rev"]}).json() == {"unchanged": True, "rev": data["rev"]}
    rig.client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "open the door"})
    state = phone.get("/api/sync", params={"story": sid, "rev": data["rev"]}).json()
    assert state["rev"] == data["rev"] + 1 and state["latest"]["id"] == sid
    assert_stale(phone.post(f"/api/stories/{sid}/undo", json=seen))  # o celular atrasado não desfaz o turno do PC
    fresh = phone.get(f"/api/stories/{sid}").json()
    assert fresh["rev"] == state["rev"] and len(fresh["story"]["turns"]) == 2
    assert phone.post("/api/sync").status_code == 403  # só leitura


# -- gravação com o arquivo ocupado -----------------------------------------------------------


def test_save_retries_when_windows_refuses_the_replace(tmp_path, story, monkeypatch):
    storage = StorageManager(tmp_path)
    storage.save(story)
    real, attempts, sleeps = os.replace, [], []

    def busy_twice(src, dst):
        attempts.append(Path(dst).name)
        if len(attempts) <= 2:
            raise PermissionError(13, "O arquivo está sendo usado por outro processo")
        return real(src, dst)

    monkeypatch.setattr(storage_module.os, "replace", busy_twice)
    monkeypatch.setattr(storage_module.time, "sleep", sleeps.append)
    story.title = "Gravada na terceira tentativa"
    path = storage.save(story)
    assert attempts == [path.name] * 3 and sleeps == list(BUSY_DELAYS[:2])
    monkeypatch.undo()
    assert storage.load(story.id).title == "Gravada na terceira tentativa"
    assert [p.name for p in tmp_path.iterdir()] == [path.name]  # nenhum temporário ficou


def test_save_gives_up_cleanly_when_the_file_stays_locked(tmp_path, story, monkeypatch):
    storage = StorageManager(tmp_path)
    path = storage.save(story)
    attempts = []

    def always_busy(src, dst):
        attempts.append(dst)
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(storage_module.os, "replace", always_busy)
    monkeypatch.setattr(storage_module.time, "sleep", lambda seconds: None)
    story.title = "Nunca gravada"
    with pytest.raises(PermissionError):
        storage.save(story)
    assert len(attempts) == len(BUSY_DELAYS) + 1
    monkeypatch.undo()
    assert storage.load(story.id).title == "Teste"  # o save anterior continua inteiro
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


def test_load_and_list_tolerate_a_file_that_is_busy_for_a_moment(tmp_path, story, monkeypatch):
    storage = StorageManager(tmp_path, recycle=False)
    storage.save(story)
    real, failures = Path.read_text, {"left": 0, "seen": 0}

    def busy_at_first(self, *args, **kwargs):
        if self.suffix == ".json" and failures["left"] > 0:
            failures["left"] -= 1
            failures["seen"] += 1
            raise PermissionError(13, "Acesso negado")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", busy_at_first)
    monkeypatch.setattr(storage_module.time, "sleep", lambda seconds: None)
    failures["left"] = 2
    assert storage.load(story.id).title == "Teste" and failures["seen"] == 2
    failures["left"] = 3
    assert [item["id"] for item in storage.list()] == [story.id]  # não some da lista por um instante de azar
    failures["left"] = 2
    assert storage.latest().id == story.id
    failures["left"] = 1
    assert storage.delete(story.id).endswith(".apagadas") and storage.list() == []
    with pytest.raises(StoryNotFound):
        storage.load(story.id)
    # um arquivo que nunca abre fica fora da lista, sem derrubar as outras aventuras
    storage.save(story)
    failures["left"] = 10_000
    assert storage.list() == []
    with pytest.raises(PermissionError):
        storage.load(story.id)


def test_turns_are_never_lost_while_another_device_reads(tmp_path):
    """O celular lê a aventura sem parar enquanto o PC grava turno atrás de turno."""
    storage = StorageManager(tmp_path)
    story = create_story("Corrida", context="A.", opening="You see")
    story.memory = "x" * 200_000  # um save grande: a leitura demora o bastante para cruzar com a gravação
    storage.save(story)
    stop, problems = threading.Event(), []

    def reader():
        while not stop.is_set():
            try:
                assert storage.load(story.id).title.startswith("Corrida")
                assert [item["id"] for item in storage.list()] == [story.id]
            except Exception as exc:  # noqa: BLE001 - qualquer falha de leitura é o que o teste procura
                problems.append(repr(exc))
                return

    readers = [threading.Thread(target=reader) for _ in range(4)]
    for thread in readers:
        thread.start()
    try:
        for turn in range(120):
            story.title = f"Corrida {turn}"
            storage.save(story)  # sem insistir, o Windows recusa a troca do arquivo que está sendo lido
    finally:
        stop.set()
        for thread in readers:
            thread.join(timeout=10)
    assert problems == []
    assert storage.load(story.id).title == "Corrida 119"
    assert [p.name for p in tmp_path.iterdir()] == [f"{story.id}.json"]


# -- página: funções do app.js no Node ---------------------------------------------------------

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
SOURCE = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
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


def test_page_has_the_sync_loop_wired():
    for needle in ('id="sync-status"', 'id="other-story"', 'id="btn-other-open"', 'id="btn-other-dismiss"'):
        assert needle in HTML, needle
    assert HTML.count('<p class="form-stale" hidden></p>') == 2  # Memória e Editar
    assert HTML.index('id="memory-form"') < HTML.index('class="form-stale"') < HTML.index('id="models-dialog"')
    bind = SOURCE[SOURCE.index("function bind() {"):SOURCE.index("async function loadInitialStory()")]
    assert 'document.addEventListener("visibilitychange"' in bind
    assert 'window.addEventListener("focus", onPageBack)' in bind
    assert 'window.addEventListener("online", onPageBack)' in bind
    assert "const SYNC_INTERVAL_MS = 2000;" in SOURCE
    init = SOURCE[SOURCE.index("async function init() {"):]
    assert "syncTick();" in init
    # as travas que antes só valiam para a jogada desta página aceitam a de outro aparelho
    assert "const locked = state.busy || state.remoteBusy;" in function("renderLiveStory")
    assert "!state.busy && !state.remoteBusy && !(state.live && state.live.active)" in function("pollLive")
    assert "else if (state.busy || state.remoteBusy)" in function("fillReasoningView")
    assert "(state.busy || state.remoteBusy) && live.active" in function("liveForStory")
    assert "if (!(state.busy || state.remoteBusy) || state.stopping) return;" in function("stopGeneration")
    # quem apaga ou troca turnos diz o que tinha na tela
    assert "/retry`, expectFields())" in function("generate")
    assert "/undo`, expectFields())" in function("undo")
    assert "{ index, ...expectFields() }" in function("selectVersion")
    assert function("saveEdit").count("version: target.version, ...target.expect }") == 2
    assert SOURCE.count(".innerHTML") == 1  # títulos de aventura e avisos entram sempre como texto


@needs_node
def test_expect_fields_describe_what_the_page_shows():
    out = run_js(["expectFields"], "const state = { story: null };", """
const out = [expectFields()];
state.story = { turns: [] };
out.push(expectFields());
state.story = { turns: [{ id: 'a' }, { id: 'b' }] };
out.push(expectFields());
console.log(JSON.stringify(out));
""")
    assert out == [{"expect_turns": 0, "expect_last": None}, {"expect_turns": 0, "expect_last": None},
                   {"expect_turns": 2, "expect_last": "b"}]


@needs_node
def test_settings_form_sends_only_what_the_player_changed():
    base = {"backend": "ollama", "model": "aidungeon:latest",
            "inference": {"temperature": 0.4, "num_predict": 60, "stop": [">"], "think": False},
            "context": {"memory_turns": 8}, "generation": {"raw_baseline": False},
            "translation": {"backend": "ollama", "model": "qwen3:4b", "enabled": False},
            "prompt": {"mode": "raw", "system_prompt": "Narre.", "language": "en"}}
    out = run_js(["settingsDiff"], f"const base = {json.dumps(base)};", """
const copy = () => JSON.parse(JSON.stringify(base));
const out = {};
out.same = settingsDiff(base, copy());
let patch = copy();
patch.inference.num_predict = 80;
patch.inference.stop = ['>', '<'];
patch.generation.raw_baseline = true;
out.fields = settingsDiff(base, patch);
patch = copy();
patch.model = 'qwen3:4b';
out.model = settingsDiff(base, patch);
patch = copy();
patch.backend = 'openai';
out.backend = settingsDiff(base, patch);
patch = copy();
patch.translation.enabled = true;
patch.translation.engine = 'llm';
out.language = settingsDiff(base, patch);
patch = copy();
patch.translation.model = 'outro';
out.translator = settingsDiff(base, patch);
patch = copy();
patch.prompt = { mode: 'chat', system_prompt: 'Narre.', language: 'pt' };
out.direct = settingsDiff(base, patch);
out.unknown = settingsDiff(null, copy());
console.log(JSON.stringify(out));
""")
    assert out["same"] == {}
    assert out["fields"] == {"inference": {"num_predict": 80, "stop": [">", "<"]}, "generation": {"raw_baseline": True}}
    assert out["model"] == {"model": "qwen3:4b"}
    assert out["backend"] == {"backend": "openai", "model": "aidungeon:latest"}  # o modelo acompanha o backend
    # ligar a tradução manda o conjunto do idioma: o modelo do tradutor mostrado pode nunca ter sido salvo
    assert out["language"] == {
        "translation": {"backend": "ollama", "model": "qwen3:4b", "enabled": True, "engine": "llm"},
        "prompt": {"language": "en", "mode": "raw"},
    }
    assert out["translator"] == {"translation": {"model": "outro"}}
    assert out["direct"] == {"translation": {"backend": "ollama", "model": "qwen3:4b", "enabled": False},
                             "prompt": {"mode": "chat", "language": "pt"}}
    assert out["unknown"] == base  # sem os valores de partida, manda o formulário inteiro (como antes)


SYNC_STUBS = """
const calls = [];
let reply = null;
let onFetch = null;
async function api(method, url) {
  calls.push(method + ' ' + url);
  if (onFetch) onFetch();
  if (reply instanceof Error) throw reply;
  return reply;
}
function setRemoteBusy(on) { calls.push('remoteBusy ' + on); state.remoteBusy = on; }
function renderSyncStatus() {}
function restoreInput() {}
function showNotice(text) { calls.push('notice ' + text); state.waitNotice = false; }
function applyRemoteStory(data) { calls.push('apply ' + data.rev); state.syncRev = data.rev; }
async function storyGone(id) { calls.push('gone ' + id); }
function showOtherStory(other) { state.otherStory = other; }
function renderAssistantPanel() { calls.push('assistantPanel'); }
const fresh = (over) => ({ story: { id: 'a', turns: [] }, busy: false, remoteBusy: false, busyElsewhere: false,
  syncRev: 5, syncSeq: 10, syncSeqBase: 10, otherStory: null, otherDismissed: null, ...over });
let state = fresh();
const sync = (over = {}) => {
  const data = { rev: 5, busy: false, busy_story_id: null, live_version: 1, translate_version: 1,
    latest: { id: 'a', title: 'Torre' }, seq: 10, ...over };
  // sem dizer outra coisa, a aventura mais recente foi a última gravação
  if (!('latest_seq' in over)) data.latest_seq = data.latest ? data.seq : null;
  return data;
};
const step = async (data) => { calls.length = 0; await applySync(data, state.story && state.story.id); return calls.slice(); };
"""


@needs_node
def test_page_follows_another_device_generating_in_the_same_story():
    out = run_js(["applySync", "checkOtherStory"], SYNC_STUBS, """
const out = {};
out.idle = await step(sync());
out.started = await step(sync({ busy: true, busy_story_id: 'a' }));
// a geração acabou de narrar, mas a trava continua presa (a gravação vem depois): nada é buscado
out.saving = await step(sync({ busy: true, busy_story_id: 'a', live_version: 9 }));
reply = { story: { id: 'a', turns: [{ id: 't1' }] }, rev: 6 };
out.finished = await step(sync({ rev: 6, seq: 11 }));
out.after = { remoteBusy: state.remoteBusy, rev: state.syncRev, seq: state.syncSeq };

// geração rejeitada ou interrompida: a trava soltou sem nada gravado
state = fresh({ remoteBusy: true });
out.rejectedShort = await step({ unchanged: true, rev: 5 });
state = fresh({ remoteBusy: true });
out.rejectedFull = await step(sync());

// outra aventura ocupando o modelo não trava esta página
state = fresh();
out.elsewhere = await step(sync({ busy: true, busy_story_id: 'b' }));
out.elsewhereFlag = state.busyElsewhere;
out.nameless = await step(sync({ busy: true, busy_story_id: null }));
out.namelessFlag = state.busyElsewhere;

// mudança simples (o outro aparelho editou, desfez...): busca e aplica
state = fresh();
reply = { story: { id: 'a', turns: [{ id: 't2' }] }, rev: 7 };
out.changed = await step(sync({ rev: 7, seq: 12 }));

// só a conversa do assistente mudou: atualiza o painel dele, sem redesenhar nem avisar
state = fresh();
reply = { story: { id: 'a', turns: [] }, rev: 8, assistant: { messages: [{ role: 'user', content: 'oi' }] } };
out.assistantOnly = await step(sync({ rev: 8, seq: 13 }));
out.assistantOnlyState = { rev: state.syncRev, messages: state.assistantConv.messages.length };

// o jogador agiu nesta página enquanto a aventura era buscada: a resposta da jogada dele é que vale
state = fresh();
onFetch = () => { state.busy = true; };
out.actedMeanwhile = await step(sync({ rev: 7, seq: 12 }));
onFetch = () => { state.story = { id: 'z', turns: [] }; };
state = fresh();
out.switchedMeanwhile = await step(sync({ rev: 7, seq: 12 }));
onFetch = null;

// apagada em outro aparelho
state = fresh();
reply = Object.assign(new Error('Aventura não encontrada'), { status: 404 });
out.deleted = await step(sync({ rev: 6, seq: 11 }));
reply = Object.assign(new Error('sem rede'), { status: 0 });
out.offline = await step(sync({ rev: 6, seq: 11 }));
out.offlineRev = state.syncRev;

// um envio foi recusado porque o jogo estava ocupado: o aviso muda quando a trava solta
state = fresh({ waitNotice: true });
out.stillBusy = await step(sync({ busy: true, busy_story_id: 'b' }));
out.freeAgain = await step({ unchanged: true, rev: 5 });
out.onlyOnce = await step({ unchanged: true, rev: 5 });
console.log(JSON.stringify(out));
""")
    assert out["stillBusy"] == []
    assert out["freeAgain"] == ["notice A outra geração terminou. Já dá para enviar de novo."] and out["onlyOnce"] == []
    assert out["idle"] == []
    assert out["started"] == ["remoteBusy true"]
    assert out["saving"] == []
    assert out["finished"] == ["GET /api/stories/a", "apply 6"]
    assert out["after"] == {"remoteBusy": False, "rev": 6, "seq": 11}
    assert out["rejectedShort"] == ["remoteBusy false"] and out["rejectedFull"] == ["remoteBusy false"]
    assert out["elsewhere"] == [] and out["elsewhereFlag"] is True
    assert out["nameless"] == [] and out["namelessFlag"] is False
    assert out["changed"] == ["GET /api/stories/a", "apply 7"]
    assert out["assistantOnly"] == ["GET /api/stories/a", "assistantPanel"]
    assert out["assistantOnlyState"] == {"rev": 8, "messages": 1}
    assert out["actedMeanwhile"] == ["GET /api/stories/a"] and out["switchedMeanwhile"] == ["GET /api/stories/a"]
    assert out["deleted"] == ["GET /api/stories/a", "gone a"]
    assert out["offline"] == ["GET /api/stories/a"] and out["offlineRev"] == 5  # tenta de novo na próxima consulta


@needs_node
def test_page_offers_the_story_in_use_elsewhere_without_switching():
    out = run_js(["applySync", "checkOtherStory"], SYNC_STUBS, """
const shown = () => state.otherStory && state.otherStory.title;
const out = {};
// primeira consulta depois de abrir a aventura: o que já estava gravado não é novidade
state = fresh({ syncSeq: null, syncSeqBase: null });
await step(sync({ latest: { id: 'b', title: 'Caverna' }, seq: 20 }));
out.atLoad = [shown(), state.syncSeqBase];
await step(sync({ latest: { id: 'b', title: 'Caverna' }, seq: 21 }));
out.savedLater = shown();
out.fetched = calls.slice();
state.otherDismissed = 'b';
state.otherStory = null;
await step(sync({ latest: { id: 'b', title: 'Caverna' }, seq: 22 }));
out.dismissed = shown();
await step(sync({ latest: { id: 'c', title: 'Navio' }, seq: 23 }));
out.another = shown();
await step(sync({ latest: { id: 'a', title: 'Torre' }, rev: 5, seq: 24 }));
out.backHere = shown();
await step(sync({ latest: { id: 'c', title: 'Navio' }, seq: 25 }));
await step(sync({ latest: null, seq: 26 }));
out.deleted = shown();
// sem aventura aberta, a que outro aparelho criou também é oferecida
state = fresh({ story: null, syncRev: null });
await step(sync({ rev: 0, latest: { id: 'b', title: 'Caverna' }, seq: 11 }));
out.noStory = [shown(), calls.slice()];
// "nada mudou" na primeira consulta: a contagem conhecida vira o ponto de partida
state = fresh({ syncSeqBase: null });
await step({ unchanged: true, rev: 5 });
out.unchangedBase = state.syncSeqBase;
// alguém apagou uma terceira aventura: a contagem geral muda, mas a "mais recente"
// (gravada antes de esta página abrir a dela) não é novidade
state = fresh();
await step(sync({ latest: { id: 'b', title: 'Caverna' }, seq: 11, latest_seq: 9 }));
out.onlyADelete = shown();
console.log(JSON.stringify(out));
""")
    assert out["onlyADelete"] is None
    assert out["atLoad"] == [None, 20]
    assert out["savedLater"] == "Caverna" and out["fetched"] == []  # avisa; não busca nem troca de aventura
    assert out["dismissed"] is None and out["another"] == "Navio"
    assert out["backHere"] is None and out["deleted"] is None
    assert out["noStory"] == ["Caverna", []]
    assert out["unchangedBase"] == 10


def test_other_story_notice_is_text_with_open_and_dismiss():
    assert "`Outra aventura está em uso em outro aparelho: ${other.title}`" in function("showOtherStory")
    assert "textContent" in function("showOtherStory")
    bind = SOURCE[SOURCE.index("function bind() {"):SOURCE.index("async function loadInitialStory()")]
    assert "if (state.otherStory) loadStory(state.otherStory.id);" in bind
    assert "state.otherDismissed = state.otherStory && state.otherStory.id;" in bind
    # trocar de aventura zera o que se sabia dos outros aparelhos
    apply = function("applyPayload")
    for needle in ("state.remoteBusy = false;", "state.syncSeqBase = null;", "state.otherDismissed = null;",
                   "state.syncRev = data.rev ?? null;"):
        assert needle in apply, needle


SYNC_NOW_STUBS = """
class ApiError extends Error { constructor(message, status, data) { super(message); this.status = status; this.data = data; } }
const urls = [];
let reply = { unchanged: true, rev: 5 };
let release = null;
async function api(method, url) {
  urls.push(url);
  if (release) await new Promise((resolve) => { release = resolve; });
  if (reply instanceof Error) throw reply;
  return reply;
}
const applied = [];
async function applySync(data, id) { applied.push(id); }
const recovered = [];
async function stepRecovery(recovery, data) { recovered.push('step'); }
function recoveryFailed(recovery) { recovered.push('failed'); }
function endRecovery(recovery, ok) { recovered.push('end ' + ok); state.recovery = null; }
const statusChecks = [];
function refreshStatus() { statusChecks.push('status'); }
const SYNC_TIMEOUT_MS = 50;
let syncInFlight = false;
const state = { story: { id: 'a' }, busy: false, recovery: null, syncRev: 5, syncSeq: 10, syncOff: false };
"""


@needs_node
def test_sync_requests_are_cheap_and_never_overlap():
    out = run_js(["syncRequest", "syncNow"], SYNC_NOW_STUBS, """
const out = {};
await syncNow();
out.known = urls.slice();
state.syncSeq = null;
await syncNow();
state.story = null;
await syncNow();
state.story = { id: 'a' };
state.syncSeq = 10;
state.syncRev = null;
await syncNow();
out.urls = urls.slice(1);
out.applied = applied.slice();

// uma consulta por vez: a segunda chamada sai sem pedir nada
urls.length = 0;
state.syncRev = 5;
release = () => {};
const first = syncNow();
await syncNow();
await syncNow();
out.whileWaiting = urls.length;
release();
await first;
release = null;
await syncNow();
out.afterwards = urls.length;

// esperando a própria jogada, a página não consulta (a resposta dela traz tudo)
urls.length = 0;
state.busy = true;
await syncNow();
out.whileBusy = urls.length;
state.busy = false;

// a aventura trocou enquanto a consulta ia: a resposta velha é descartada
applied.length = 0;
release = () => {};
const pending = syncNow();
state.story = { id: 'b' };
release();
await pending;
release = null;
out.staleAnswer = applied.slice();
state.story = { id: 'a' };

// consulta que nunca responde: o prazo solta a fila
urls.length = 0;
release = () => {};
await syncNow();
release = null;
await syncNow();
out.afterTimeout = urls.length;

// jogo aberto com uma versão anterior (sem /api/sync): a página para de perguntar
reply = Object.assign(new Error('Not Found'), { status: 404 });
await syncNow();
urls.length = 0;
await syncNow();
out.off = [state.syncOff, urls.length];
console.log(JSON.stringify(out));
""")
    assert out["known"] == ["/api/sync?story=a&rev=5&seq=10"]
    # sem a contagem geral (primeira consulta) a resposta precisa vir completa: rev não vai sozinho
    assert out["urls"] == ["/api/sync?story=a", "/api/sync", "/api/sync?story=a&seq=10"]
    assert out["applied"] == ["a", "a", None, "a"]
    assert out["whileWaiting"] == 1 and out["afterwards"] == 2
    assert out["whileBusy"] == 0
    assert out["staleAnswer"] == []
    assert out["afterTimeout"] == 2
    assert out["off"] == [True, 0]


MUTATE_STUBS = """
const log = [];
const notices = [];
const input = { value: 'abro a porta' };
const state = { busy: false, remoteBusy: false, busyTicket: 0, pending: null, recovery: null, syncOff: false,
  syncRev: 5, story: { id: 'a', turns: [{ id: 't1' }] } };
function hideNotice() { notices.length = 0; state.waitNotice = false; }
function showNotice(text, kind = 'info') { notices.push([kind, text]); state.waitNotice = false; }
function setBusy(busy) { state.busy = busy; log.push('busy ' + busy); }
function applyPayload(data) { log.push('apply'); }
function autosize() {}
function refreshStatus() { log.push('status'); }
function startRecovery(lost) { log.push('recover ' + lost); state.busyTicket += 1; }
function syncTick() { log.push('sync'); }
async function recoverStory() {}
const failure = (status, data, message) => Object.assign(new Error(message || (data && data.error) || 'erro'), { status, data });
const attempt = async (request, options) => {
  log.length = 0;
  let result;
  try { result = await mutate(request, options); } catch (err) { result = 'threw ' + err.status; }
  await new Promise((resolve) => setTimeout(resolve, 5));
  return { result, log: log.slice(), notices: notices.slice(), input: input.value, busy: state.busy, pending: state.pending };
};
"""


@needs_node
def test_a_send_refused_because_another_device_is_generating_keeps_the_text():
    busy = {"error": BUSY_MESSAGE, "kind": "busy"}
    stale = {"error": STALE_MESSAGE, "kind": "stale"}
    out = run_js(["expectFields", "mutate"], MUTATE_STUBS, f"""
const out = {{}};
out.busy = await attempt(async () => {{ throw failure(409, {json.dumps(busy)}); }}, {{ keepInput: false }});
out.waiting = state.waitNotice;
out.stale = await attempt(async () => {{ throw failure(409, {json.dumps(stale)}); }});
out.notWaiting = state.waitNotice;
out.other = await attempt(async () => {{ throw failure(400, {{ error: 'A ação não pode ficar vazia.', kind: 'invalid' }}); }});
out.ok = await attempt(async () => ({{ story: {{}}, error: null }}), {{ keepInput: false }});
input.value = 'abro a porta';
state.remoteBusy = true;
let asked = false;
out.remote = await attempt(async () => {{ asked = true; return {{}}; }});
out.remoteAsked = asked;
console.log(JSON.stringify(out));
""")
    assert out["busy"]["result"] == "threw 409" and out["busy"]["input"] == "abro a porta"
    kind, text = out["busy"]["notices"][0]
    assert kind == "warn" and "outro aparelho" in text and "caixa de texto" in text
    assert out["busy"]["log"] == ["busy true", "busy false", "sync"]  # solta os controles e se atualiza já
    assert out["busy"]["busy"] is False and out["busy"]["pending"] is None
    assert out["waiting"] is True and out["notWaiting"] is False  # só aquele aviso é trocado quando a trava solta
    # cópia velha: mostra a mensagem do servidor e sincroniza na hora
    assert out["stale"]["notices"] == [["warn", STALE_MESSAGE]] and out["stale"]["log"][-1] == "sync"
    assert out["other"]["notices"] == [["error", "A ação não pode ficar vazia."]] and "sync" not in out["other"]["log"]
    assert out["ok"]["result"] == {"story": {}, "error": None} and out["ok"]["input"] == ""
    assert out["ok"]["log"] == ["busy true", "apply", "busy false"]
    # com outro aparelho gerando nesta aventura, a página nem pede
    assert out["remote"]["result"] is None and out["remoteAsked"] is False
    assert out["remote"]["notices"][0][0] == "warn" and out["remote"]["input"] == "abro a porta"


@needs_node
def test_a_request_that_dies_on_the_way_starts_recovery_instead_of_an_error():
    out = run_js(["expectFields", "mutate"], MUTATE_STUBS, """
const out = {};
out.lost = await attempt(async () => { throw failure(0, null, 'O servidor do jogo não respondeu.'); }, { keepInput: false });
out.lostPending = typeof state.pending.finish;

// a resposta de um pedido já dado por perdido chega depois: é ignorada
state.busy = false;
state.pending = null;
let finish;
log.length = 0;
const slow = mutate(() => new Promise((resolve) => { finish = resolve; }));
state.busyTicket += 1;  // a página desistiu de esperar (ver stepRecovery)
finish({ story: {}, error: null });
out.late = { result: await slow, log: log.slice() };

// servidor antigo, sem /api/sync: sem recuperação, o erro aparece como antes
state.busy = false;
state.syncOff = true;
out.old = await attempt(async () => { throw failure(0, null, 'O servidor do jogo não respondeu.'); });
console.log(JSON.stringify(out));
""")
    lost = out["lost"]
    assert lost["result"] is None and lost["notices"] == []  # nenhum erro na tela
    assert lost["log"] == ["busy true", "recover true"] and lost["busy"] is True  # segue ocupada até se recuperar
    assert lost["input"] == "abro a porta" and out["lostPending"] == "function"
    assert out["late"] == {"result": None, "log": ["busy true"]}
    assert out["old"]["result"] == "threw 0" and out["old"]["notices"][0][0] == "error"
    assert out["old"]["log"] == ["busy true", "status", "busy false"]


RECOVERY_STUBS = """
const RECOVERY_IDLE_POLLS = 3;
const RECOVERY_MAX_FAILURES = 12;
const log = [];
const state = { busy: true, busyTicket: 7, pending: null, recovery: null };
function renderSyncStatus() {}
function syncTick() { log.push('sync'); }
function setBusy(busy) { state.busy = busy; log.push('busy ' + busy); }
function showNotice(text, kind) { log.push('notice ' + kind); }
function refreshStatus() {}
let finishFails = 0;
const pending = () => ({
  finish: async () => { if (finishFails-- > 0) throw new Error('sem rede'); log.push('finish'); },
  giveUp: () => log.push('giveUp'),
});
const begin = (lost) => { log.length = 0; state.busy = true; state.recovery = null; state.pending = pending(); startRecovery(lost); return state.recovery; };
"""


@needs_node
def test_recovery_waits_for_the_server_then_fetches_and_never_gets_stuck():
    out = run_js(["startRecovery", "recoveryFailed", "stepRecovery", "endRecovery"], RECOVERY_STUBS, """
const out = {};
// pedido perdido: enquanto o servidor trabalha, espera; livre, busca o resultado
let r = begin(true);
out.lostTicket = state.busyTicket;
await stepRecovery(r, { busy: true });
await stepRecovery(r, { busy: true });
out.waiting = [log.slice(), state.busy, state.recovery === r];
await stepRecovery(r, { unchanged: true, rev: 5 });
out.done = [log.slice(), state.busy, state.recovery, state.pending];

// voltou do segundo plano com o pedido talvez vivo: só toma o lugar dele depois de
// ver o servidor livre algumas vezes seguidas
state.busyTicket = 7;
r = begin(false);
out.watchTicket = state.busyTicket;
await stepRecovery(r, { busy: false });
await stepRecovery(r, { busy: true });
await stepRecovery(r, { busy: false });
await stepRecovery(r, { busy: false });
out.watching = [log.slice(), state.busyTicket, r.lost];
await stepRecovery(r, { busy: false });
out.tookOver = [log.slice(), state.busy, state.busyTicket > 7];

// o pedido falhou enquanto a página só observava: passa a valer como perdido
state.busyTicket = 7;
r = begin(false);
startRecovery(true);
out.upgraded = [r.lost, state.busyTicket, state.recovery === r];

// sem resposta do servidor: desiste, desfaz o que mostrava e solta os controles
r = begin(true);
for (let i = 0; i < 11; i++) recoveryFailed(r);
out.stillTrying = [state.busy, state.recovery === r];
recoveryFailed(r);
out.gaveUp = [log.slice(), state.busy, state.recovery];

// a busca do resultado falha: tenta de novo na consulta seguinte
r = begin(true);
finishFails = 1;
await stepRecovery(r, { busy: false });
out.finishFailed = [log.slice(), state.busy, r.failures];
await stepRecovery(r, { busy: false });
out.finishRetried = [log.slice(), state.busy];

// sem pedido em andamento não há o que recuperar
state.pending = null;
state.recovery = null;
log.length = 0;
startRecovery(true);
out.nothing = [log.slice(), state.recovery];
console.log(JSON.stringify(out));
""")
    assert out["lostTicket"] == 8  # a resposta antiga, se chegar, não vale mais
    assert out["waiting"] == [["sync"], True, True]
    assert out["done"] == [["sync", "finish", "busy false"], False, None, None]
    assert out["watchTicket"] == 7  # a resposta do pedido ainda vale
    assert out["watching"] == [["sync"], 7, False]
    assert out["tookOver"] == [["sync", "finish", "busy false"], False, True]
    assert out["upgraded"] == [True, 8, True]
    assert out["stillTrying"] == [True, True]
    assert out["gaveUp"] == [["sync", "giveUp", "notice error", "busy false"], False, None]
    assert out["finishFailed"] == [["sync"], True, 1]
    assert out["finishRetried"] == [["sync", "finish", "busy false"], False]
    assert out["nothing"] == [[], None]


@needs_node
def test_recovered_story_only_clears_the_input_when_the_turn_is_the_players():
    out = run_js(["recoverStory"], """
const notices = [];
const input = { value: 'abro a porta' };
const state = { busy: true, story: { id: 'a' } };
let reply;
async function api(method, url) { if (reply instanceof Error) throw reply; return reply; }
function applyPayload(data) { state.story = data.story; }
function autosize() {}
function showNotice(text, kind) { notices.push(text); }
let left = 0;
async function leaveDeletedStory() { left += 1; state.story = null; }
const before = { id: 'a', rev: 5, expect_turns: 1, expect_last: 't1' };
const run = async (story, rev, clearInput) => {
  notices.length = 0; state.busy = true; state.story = { id: 'a' }; input.value = 'abro a porta';
  reply = { story, rev };
  await recoverStory(before, clearInput);
  return { input: input.value, notice: notices[0], busy: state.busy };
};
""", """
const turn = (id, action_raw) => ({ id, action_raw });
const out = {};
out.mine = await run({ id: 'a', turns: [turn('t1', ''), turn('t2', 'abro a porta')] }, 6, true);
out.theirs = await run({ id: 'a', turns: [turn('t1', ''), turn('t2', 'olho em volta')] }, 6, true);
out.nothing = await run({ id: 'a', turns: [turn('t1', '')] }, 5, true);
out.settings = await run({ id: 'a', turns: [turn('t1', '')] }, 6, false);
reply = Object.assign(new Error('Aventura não encontrada'), { status: 404 });
notices.length = 0;
await recoverStory(before, true);
out.deleted = [left, notices[0]];
reply = Object.assign(new Error('sem rede'), { status: 0 });
out.offline = await recoverStory(before, true).then(() => 'ok', (err) => 'threw ' + err.status);
console.log(JSON.stringify(out));
""")
    assert out["mine"]["input"] == "" and "foi concluída" in out["mine"]["notice"] and out["mine"]["busy"] is False
    # outro aparelho jogou e a ação daqui nem chegou: o texto digitado fica
    assert out["theirs"]["input"] == "abro a porta" and "confira" in out["theirs"]["notice"]
    assert out["nothing"]["input"] == "abro a porta" and "nada foi alterado" in out["nothing"]["notice"]
    assert out["settings"]["input"] == "abro a porta" and "confira" in out["settings"]["notice"]
    assert out["deleted"] == [1, "Esta aventura foi apagada em outro aparelho."]
    assert out["offline"] == "threw 0"  # a recuperação tenta de novo


BUSY_DOM = """
const mk = (id) => ({ id, disabled: false, hidden: false, textContent: '', title: '', classes: {},
  classList: { toggle(name, on) { this.owner.classes[name] = Boolean(on); } } });
const nodes = {};
const make = (id) => { const node = mk(id); node.classList.owner = node; return node; };
const $ = (id) => nodes[id] || (nodes[id] = make(id));
const input = $('input');
const modes = [make('m1'), make('m2')];
const document = { querySelectorAll: () => modes };
const storyEl = { querySelector: () => null };
const log = [];
function renderStory() { log.push('render'); }
function startLivePoll() { log.push('livePoll'); }
function scrollToEnd(force) { log.push('scroll ' + Boolean(force)); }
function clearLiveStory() { log.push('clearLive'); }
function renderSyncStatus() {}
function renderReasoning() {}
const state = { busy: false, remoteBusy: false, stopping: false, story: { id: 'a', turns: [{ id: 't1' }] } };
const snap = () => ({ send: nodes['btn-send'].textContent, sendDisabled: nodes['btn-send'].disabled,
  stop: nodes['btn-send'].classes.stop, cursor: !nodes['cursor'].hidden, input: input.disabled,
  locked: ['btn-continue', 'btn-retry', 'btn-undo', 'btn-edit', 'btn-memory', 'quick-model'].map((id) => nodes[id].disabled),
  nav: ['btn-new', 'btn-load', 'btn-models'].map((id) => nodes[id].disabled), modes: modes.map((m) => m.disabled) });
"""


@needs_node
def test_controls_lock_and_send_becomes_stop_while_another_device_generates():
    out = run_js(["setBusy", "stopGeneration"], BUSY_DOM + """
const posts = [];
let stopReply = { stopping: true };
async function api(method, url) { posts.push(method + ' ' + url); return stopReply; }
function showNotice() {}
""", """
const out = {};
setBusy(false);
out.idle = snap();
state.remoteBusy = true;
log.length = 0;
setBusy(false);
out.remote = snap();
out.remoteLog = log.slice();
await stopGeneration();
out.stopping = [snap().send, snap().sendDisabled, posts.slice()];
await stopGeneration();
out.onlyOnce = posts.length;
state.remoteBusy = false;
log.length = 0;
setBusy(false);
out.free = snap();
out.freeLog = log.slice();
out.stoppingReset = state.stopping;
await stopGeneration();
out.nothingToStop = posts.length;
// nada rodando no servidor: o botão volta a ser Parar
state.remoteBusy = true;
stopReply = { stopping: false };
setBusy(false);
await stopGeneration();
out.notRunning = [snap().send, state.stopping];
log.length = 0;
state.remoteBusy = false;
setBusy(true);
out.own = snap();
out.ownLog = log.slice();
console.log(JSON.stringify(out));
""")
    assert out["idle"]["send"] == "Enviar" and out["idle"]["input"] is False and out["idle"]["cursor"] is False
    remote = out["remote"]
    assert remote["send"] == "Parar" and remote["stop"] is True and remote["sendDisabled"] is False
    assert remote["input"] is True and remote["cursor"] is True and remote["locked"] == [True] * 6
    assert remote["modes"] == [True, True]
    assert remote["nav"] == [False, False, False]  # dá para abrir outra aventura enquanto o outro aparelho gera
    assert out["remoteLog"] == ["livePoll"]  # acompanha a narração do outro; não força a rolagem
    assert out["stopping"] == ["Parando…", True, ["POST /api/stop"]] and out["onlyOnce"] == 1
    assert out["free"] == out["idle"] and out["freeLog"] == ["clearLive"] and out["stoppingReset"] is False
    assert out["nothingToStop"] == 1
    assert out["notRunning"] == ["Parar", False]
    assert out["own"]["nav"] == [True, True, True] and out["own"]["send"] == "Parar"
    assert out["ownLog"] == ["livePoll", "scroll true"]


LIGHT_STUBS = """
const log = [];
const lines = { 'memory-dialog': { hidden: true, textContent: '' }, 'edit-dialog': { hidden: true, textContent: '' } };
const nodes = {
  main: { scrollTop: 120 }, 'raw-baseline': { checked: false },
  'memory-dialog': { open: false }, 'edit-dialog': { open: false },
};
const $ = (id) => nodes[id];
let atEnd = false;
let settingsBusy = false;
let quickBusy = false;
function nearBottom() { return atEnd; }
function renderStory() { log.push('story'); nodes.main.scrollTop = 0; }
function renderDebug(report) { log.push('debug ' + report); }
function settingsInUse() { return settingsBusy; }
function fillSettings() { log.push('settings'); }
function quickbarInUse() { return quickBusy; }
function fillQuickbar() { log.push('quickbar'); }
function refreshContext() { log.push('context'); }
function setBusy(busy) { log.push('busy ' + busy); }
function scrollToEnd(force) { log.push('scrollToEnd ' + Boolean(force)); }
function noteNewText() { log.push('newText'); }
function renderAssistantPanel() {}
function formStale(view, text) { lines[view] = { hidden: !text, textContent: text }; }
const notices = [];
function showNotice(text, kind) { notices.push([kind, text]); }
const STALE_TEXT = 'A aventura mudou em outro aparelho.';
const report = { accepted: true };
const state = { busy: false, story: { id: 'a', turns: [] }, display: null, lastReport: report, syncRev: 5 };
const payload = (rev) => ({ rev, display: [{ pt: 'x' }],
  story: { id: 'a', turns: [{ id: 't1' }], settings: { generation: { raw_baseline: true } } } });
const apply = (rev) => { log.length = 0; notices.length = 0; nodes.main.scrollTop = 120; applyRemoteStory(payload(rev)); return log.slice(); };
"""


@needs_node
def test_change_from_another_device_is_applied_without_disturbing_the_player():
    out = run_js(["applyRemoteStory"], LIGHT_STUBS, """
const out = {};
out.reading = apply(6);
out.readingState = { turns: state.story.turns.length, display: state.display, rev: state.syncRev,
  sameReport: state.lastReport === report, scrollTop: nodes.main.scrollTop, baseline: nodes['raw-baseline'].checked,
  notices: notices.slice() };
atEnd = true;
out.atEnd = apply(7);
// sem geração feita nesta página, a Depuração passa a mostrar o último turno salvo
state.lastReport = null;
out.noReport = apply(8);
state.lastReport = report;
// formulário de Configurações em uso e seletor rápido aberto: ficam como estão
settingsBusy = true;
quickBusy = true;
atEnd = false;
out.inUse = apply(9);
settingsBusy = false;
quickBusy = false;
// Memória e Editar abertos: continuam abertos, com o aviso
nodes['edit-dialog'].open = true;
apply(10);
out.editOpen = { line: lines['edit-dialog'], memoryLine: lines['memory-dialog'].hidden, notices: notices.slice() };
console.log(JSON.stringify(out));
""")
    # nenhuma rolagem forçada: só a pílula "novo texto" para quem quiser ir ao fim
    assert out["reading"] == ["story", "settings", "quickbar", "context", "busy false", "newText"]
    assert out["readingState"] == {"turns": 1, "display": [{"pt": "x"}], "rev": 6, "sameReport": True, "scrollTop": 120,
                                   "baseline": True, "notices": []}
    assert out["atEnd"][-1] == "scrollToEnd false"  # quem lia o fim continua no fim (se a rolagem automática permitir)
    assert out["noReport"][:2] == ["story", "debug null"]
    assert out["inUse"] == ["story", "context", "busy false", "newText"]
    assert out["editOpen"]["line"] == {"hidden": False, "textContent": "A aventura mudou em outro aparelho. Este "
                                       "formulário continua com o que você digitou."}
    assert out["editOpen"]["memoryLine"] is True
    kind, text = out["editOpen"]["notices"][0]
    assert kind == "warn" and text.startswith("A aventura mudou em outro aparelho")


EDIT_STUBS = """
const field = (value) => ({ value });
const form = { elements: { action: field('You open the door.'), result: field('It is locked tight.'), result_pt: field(''),
  action_language: field('en'), result_language: field('en'), after: field('discard') } };
const nodes = { 'edit-form': form, 'edit-error': { hidden: true, textContent: '' }, 'edit-after': {}, 'edit-after-legend': {} };
const $ = (id) => nodes[id];
const STALE_TEXT = 'A aventura mudou em outro aparelho.';
const turn = (id, result) => ({ id, mode: 'do', action_formatted: '\\n> You open the door.\\n', result, active_version: 0 });
const story = (...turns) => ({ id: 'a', opening: 'You see', turns });
const state = { busy: false, remoteBusy: false, story: story(turn('t1', 'It is locked.'), turn('t2', 'Rain falls.')) };
const closed = [];
function closeView(view) { closed.push(view); }
let staleLine = 'aviso anterior';
function formStale(view, text) { staleLine = text; }
const sent = [];
async function api(method, url, body) { sent.push([method, url, body]); return { story: state.story }; }
async function mutate(request) { return request(); }
const open = () => {
  const shown = state.story.turns[0];
  state.editTarget = { kind: 'turn', turnId: 't1', storyId: 'a', hasAction: true, version: 0, later: 1,
    action: 'You open the door.', actionLanguage: 'en', result: 'It is locked.', resultLanguage: 'en',
    expect: expectFields(), source: editSource('turn', shown) };
  nodes['edit-error'] = { hidden: true, textContent: '' };
};
const save = async () => {
  sent.length = 0; closed.length = 0;
  await saveEdit({ preventDefault() {} });
  return { error: nodes['edit-error'].hidden ? null : nodes['edit-error'].textContent, sent: sent.slice(), closed: closed.slice(),
    legend: nodes['edit-after-legend'].textContent, later: state.editTarget.later };
};
"""


@needs_node
def test_edit_form_checks_the_story_again_before_saving():
    out = run_js(["expectFields", "editSource", "retargetEdit", "saveEdit"], EDIT_STUBS, """
const out = {};
// nada mudou: salva de uma vez, dizendo ao servidor o que a página tinha
open();
out.plain = await save();

// outro aparelho acrescentou um turno com o formulário aberto
open();
state.story = story(...state.story.turns, turn('t3', 'A bell tolls.'));
out.first = await save();
out.staleLineCleared = staleLine;
out.second = await save();

// outro aparelho editou este mesmo trecho
open();
state.story = story(turn('t1', 'It swings open.'), ...state.story.turns.slice(1));
out.edited = await save();

// outro aparelho desfez (ou refez) o turno em edição
state.story = story(turn('t1', 'It is locked.'), turn('t2', 'Rain falls.'));
open();
state.editTarget.turnId = 't9';
out.gone = await save();

// outro aparelho gerando agora
open();
state.remoteBusy = true;
out.busy = await save();
console.log(JSON.stringify(out));
""")
    put = ["PUT", "/api/stories/a/turns/t1"]
    assert out["plain"]["error"] is None and out["plain"]["closed"] == ["edit-dialog"]
    assert out["plain"]["sent"] == [[*put, {"discard_after": True, "version": 0, "expect_turns": 2, "expect_last": "t2",
                                            "result": "It is locked tight.", "result_language": "en"}]]
    # primeiro clique: nada é enviado; o formulário mostra a conta nova de turnos seguintes
    assert out["first"]["sent"] == [] and out["first"]["closed"] == []
    assert out["first"]["error"] == "A aventura mudou em outro aparelho. Confira os turnos seguintes e salve de novo."
    assert out["first"]["legend"] == "2 turno(s) depois deste" and out["first"]["later"] == 2
    assert out["staleLineCleared"] == ""
    # segundo clique: agora vale, com o que a página mostra de verdade
    assert out["second"]["error"] is None and out["second"]["sent"][0][2]["expect_turns"] == 3
    assert out["second"]["sent"][0][2]["expect_last"] == "t3" and out["second"]["sent"][0][2]["discard_after"] is True
    assert out["edited"]["sent"] == [] and "alterado em outro aparelho" in out["edited"]["error"]
    assert out["gone"]["sent"] == [] and "não existe mais" in out["gone"]["error"]
    assert out["busy"]["sent"] == [] and "Aguarde" in out["busy"]["error"]


@needs_node
def test_memory_form_keeps_the_text_when_the_save_does_not_go_through():
    out = run_js(["memoryPatches", "saveMemory"], """
const field = (value) => ({ value });
const form = { elements: { title: field('Torre'), memory: field('You fear rats.'), context: field('You are a wizard.'),
  memory_language: field('en'), context_language: field('en') } };
const $ = (id) => ({ 'memory-form': form })[id];
const state = { busy: false, remoteBusy: false,
  story: { id: 'a', title: 'Torre', memory: 'You fear rats.', context: 'You are a wizard.' } };
const snapshot = () => ({ storyId: 'a', title: 'Torre',
  fields: { memory: { text: 'You fear rats.', language: 'en' }, context: { text: 'You are a wizard.', language: 'en' } },
  source: { title: 'Torre', memory: 'You fear rats.', context: 'You are a wizard.' } });
const closed = [];
function closeView(view) { closed.push(view); }
let line = '';
function formStale(view, text) { line = text; }
const notices = [];
function showNotice(text, kind) { notices.push(kind || 'info'); }
async function showTokenInfo(info) { info.textContent = '10 tokens'; }
function el() { return {}; }
const sent = [];
let outcome = 'ok';
async function api(method, url, body) { sent.push(body); return { error: null }; }
async function mutate(request) {
  if (outcome === 'busy') throw Object.assign(new Error('Já existe uma geração em andamento. Aguarde.'), { status: 409 });
  if (outcome === 'lost') return null;
  return request();
}
const save = async () => {
  sent.length = 0; closed.length = 0; notices.length = 0; line = '';
  state.memoryTarget = snapshot();
  await saveMemory({ preventDefault() {} });
  return { sent: sent.slice(), closed: closed.slice(), line, notices: notices.slice() };
};
""", """
const out = {};
out.nothing = await save();
form.elements.memory.value = 'You fear spiders.';
out.saved = await save();
outcome = 'busy';
out.refused = await save();
outcome = 'lost';
out.lost = await save();
outcome = 'ok';
// o outro aparelho mudou a memória com o formulário aberto: não grava por cima
state.story.memory = 'You fear the dark.';
out.clash = await save();
// mudou só o contexto lá, e aqui só a memória: os dois valem
state.story.memory = 'You fear rats.';
state.story.context = 'You are an old wizard.';
out.otherField = await save();
state.remoteBusy = true;
out.generating = await save();
console.log(JSON.stringify(out));
""")
    assert out["nothing"] == {"sent": [], "closed": ["memory-dialog"], "line": "", "notices": []}
    assert out["saved"]["sent"] == [{"language": "en", "memory": "You fear spiders."}]
    assert out["saved"]["closed"] == ["memory-dialog"] and out["saved"]["notices"] == ["info"]
    # recusado ou sem resposta: o formulário fica aberto com o texto
    assert out["refused"]["closed"] == [] and "geração em andamento" in out["refused"]["line"]
    assert out["lost"]["closed"] == [] and out["lost"]["sent"] == []
    assert out["clash"]["sent"] == [] and out["clash"]["closed"] == [] and "alterado em outro aparelho" in out["clash"]["line"]
    assert out["otherField"]["sent"] == [{"language": "en", "memory": "You fear spiders."}]
    assert out["generating"]["sent"] == [] and out["generating"]["closed"] == [] and "Aguarde" in out["generating"]["line"]


# -- etapa 4: observações da verificação (27/11/2026) -----------------------------------


@needs_node
def test_a_play_stopped_on_another_device_tells_who_stopped_it():
    out = run_js(["expectFields", "mutate"], MUTATE_STUBS, """
const out = {};
const cut = { story: {}, error: null, report: { cancelled: true } };
out.elsewhere = await attempt(async () => cut);
state.busy = false;
out.here = await attempt(async () => { state.stopping = true; return cut; });  // o Parar foi desta página
state.stopping = false;
state.busy = false;
out.nothing = await attempt(async () => ({ story: {}, report: { cancelled: true },
  error: 'Geração interrompida. Nada foi salvo neste turno.' }));
state.busy = false;
out.plain = await attempt(async () => ({ story: {}, error: null, report: { cancelled: false } }), { okMessage: 'ok' });
console.log(JSON.stringify(out));
""")
    assert out["elsewhere"]["notices"] == [["warn", "A geração foi interrompida em outro aparelho: ficou o trecho já narrado."]]
    assert out["here"]["notices"] == []
    assert out["nothing"]["notices"] == [["warn", "A geração foi interrompida em outro aparelho. Nada foi salvo neste turno."]]
    assert out["plain"]["notices"] == [["info", "ok"]]


@needs_node
def test_status_is_checked_again_as_soon_as_the_server_answers():
    out = run_js(["syncRequest", "syncNow"], SYNC_NOW_STUBS, """
const out = {};
reply = Object.assign(new Error('sem resposta'), { status: 0 });
await syncNow();
out.down = [state.serverDown, statusChecks.length];
reply = { unchanged: true, rev: 5 };
await syncNow();
out.back = [state.serverDown, statusChecks.length];
await syncNow();
out.once = statusChecks.length;
console.log(JSON.stringify(out));
""")
    assert out == {"down": [True, 0], "back": [False, 1], "once": 1}
    assert "state.serverDown = err.status === 0;" in function("refreshStatus")


def test_remote_devices_get_a_connection_message_about_the_pc():
    for name in ("api", "endRecovery"):
        body = function(name)
        assert "state.remoteClient" in body and "O PC não respondeu." in body and "mesmo Wi-Fi" in body, name


@needs_node
def test_live_narration_is_not_polled_while_the_connection_is_lost():
    out = run_js(["pollLive"], """
const calls = [];
async function api(method, url) { calls.push(url); return { unchanged: true }; }
let livePollInFlight = false;
function stopLivePoll() {}
const state = { busy: true, remoteBusy: false, live: null, liveVersion: 3, recovery: { lost: true } };
""", """
await pollLive();
const lost = calls.length;
state.recovery = { lost: false };  // voltou do segundo plano: a resposta ainda pode chegar
await pollLive();
state.recovery = null;
await pollLive();
console.log(JSON.stringify({ lost, after: calls.length }));
""")
    assert out == {"lost": 0, "after": 2}
