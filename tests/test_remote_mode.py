"""Modo remoto: segundo servidor, pareamento, guarda de acesso e a chave dos provedores.

O modo remoto "ligado" é simulado com o TestClient num endereço de rede
(http://192.168.0.10:8765) e um controlador com NullListener: nenhuma porta é
aberta. Um único teste sobe o segundo servidor de verdade, e só em 127.0.0.1.
"""

import json
import shutil
import socket
import subprocess
import sys
import types
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import remote as remote_module
from app.backends import OpenAIChatClient
from app.config import AppConfig
from app.providers import ProviderStore
from app.remote import (
    COOKIE_MAX_AGE,
    COOKIE_NAME,
    DEFAULT_PORT,
    NullListener,
    RemoteController,
    is_private_ipv4,
    lan_addresses,
    order_lan_addresses,
    origin_parts,
    remote_allowed,
    split_host,
)
from app.server import create_app
from app.storage import StorageManager
from conftest import FakeBackend, FakeTranslator, WordTokenizer

ROOT = Path(__file__).resolve().parent.parent
LAN_IP = "192.168.0.10"
LAN = f"http://{LAN_IP}:{DEFAULT_PORT}"
NEW = {"title": "Torre", "context": "You are Arthur, a wizard.", "opening": "You arrive at a tower and notice"}


# -- peças de teste -----------------------------------------------------------------


class FakeLibrary:
    """Biblioteca de modelos que só registra o que pediram."""

    job = None

    def __init__(self):
        self.calls = []

    def installed(self):
        return []

    def catalog(self, installed=None):
        return []

    def start_pull(self, source, alias=None):
        self.calls.append(("pull", source))
        raise AssertionError("download de modelo não deveria ser chamado")

    def cancel(self):
        self.calls.append(("cancel",))

    def delete(self, name):
        self.calls.append(("delete", name))


class RecordingTranslator(FakeTranslator):
    """FakeTranslator cuja biblioteca registra download e remoção."""

    class _Library(FakeTranslator._Library):
        def __init__(self):
            self.calls = []

        def start_download(self):
            self.calls.append("download")

        def remove(self):
            self.calls.append("remove")

    def problem(self, settings):
        return None


class FakeManager:
    def __init__(self):
        self.started = 0

    def ensure_running(self):
        self.started += 1
        return "external"

    def info(self):
        return {"mode": "external", "label": "", "exe": None, "managed": False, "error": None, "log": None}


def controller_at(path, **options):
    """Controlador que faz de conta que abriu a porta: nenhum socket é criado."""
    options.setdefault("port", DEFAULT_PORT)
    options.setdefault("addresses", [LAN_IP])
    options.setdefault("starter", NullListener)
    return RemoteController(path, host="0.0.0.0", **options)


def fake_app():
    """O mínimo que o controlador precisa de uma aplicação (attach e start)."""
    return types.SimpleNamespace(state=types.SimpleNamespace())


@pytest.fixture
def rig(tmp_path):
    backend = FakeBackend()
    library, translator, manager = FakeLibrary(), RecordingTranslator(), FakeManager()
    controller = controller_at(tmp_path / "data" / "remote.json")
    app = create_app(
        AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"), backend=backend,
        tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "saves", recycle=False), library=library,
        translation=translator, ollama_manager=manager, remote=controller,
    )
    controller.set_enabled(True)
    return types.SimpleNamespace(
        app=app, controller=controller, backend=backend, library=library, translator=translator, manager=manager,
        local=TestClient(app), lan=TestClient(app, base_url=LAN),
    )


def pair(rig) -> TestClient:
    """Um aparelho que abriu o link de pareamento (o cookie fica no cliente)."""
    client = TestClient(rig.app, base_url=LAN)
    res = client.get(f"/pair?k={rig.controller.token}", follow_redirects=False)
    assert res.status_code == 303
    return client


# -- controlador: segredo, arquivo e porta ------------------------------------------


def test_token_persists_and_rotate_replaces_it(tmp_path):
    path = tmp_path / "data" / "remote.json"
    first = controller_at(path)
    assert len(first.token) >= 43 and not first.enabled and not first.running
    assert not path.exists()  # nada é gravado antes de o jogador mexer no modo remoto

    first.attach(fake_app())
    status = first.set_enabled(True)
    assert status["enabled"] and status["running"] and status["port"] == DEFAULT_PORT
    assert json.loads(path.read_text(encoding="utf-8")) == {"token": first.token, "port": DEFAULT_PORT, "enabled": True}

    again = controller_at(path, port=None)  # abrir o jogo de novo: mesmos aparelhos, mesma escolha
    assert again.token == first.token and again.enabled and again.port == DEFAULT_PORT
    assert not again.running  # quem liga é o desktop.py / run.py, com start_if_enabled
    again.attach(fake_app())
    assert again.start_if_enabled() and again.running

    old = again.token
    status = again.rotate()
    assert again.token != old and len(again.token) >= 43
    assert status["pair_urls"] == [f"{LAN}/pair?k={again.token}"]
    assert json.loads(path.read_text(encoding="utf-8"))["token"] == again.token
    assert again.valid_token(again.token) and not again.valid_token(old)

    again.set_enabled(False)
    assert not again.running and json.loads(path.read_text(encoding="utf-8"))["enabled"] is False
    third = controller_at(path)
    third.attach(fake_app())
    assert not third.start_if_enabled() and not third.running


@pytest.mark.parametrize("saved", ['{"token": "", "enabled": true}', '{"token": "curto"}', "[]", "{não é json", '{"token": 5}'])
def test_empty_or_broken_saved_token_never_counts(tmp_path, saved):
    path = tmp_path / "remote.json"
    path.write_text(saved, encoding="utf-8")
    controller = controller_at(path)
    assert len(controller.token) >= 43
    for guess in ("", None, "curto", "5"):
        assert not controller.valid_token(guess)
    assert controller.valid_token(controller.token)
    assert not controller.valid_token(controller.token + "x")
    assert not controller.valid_token("ação")  # texto fora do ASCII não derruba a comparação


def test_port_comes_from_argument_env_or_file(tmp_path, monkeypatch):
    path = tmp_path / "remote.json"
    path.write_text(json.dumps({"token": "t" * 43, "port": 9001, "enabled": False}), encoding="utf-8")
    assert controller_at(path, port=None).port == 9001
    monkeypatch.setenv("AIDC_REMOTE_PORT", "9002")
    assert controller_at(path, port=None).port == 9002
    assert controller_at(path, port=9003).port == 9003
    monkeypatch.setenv("AIDC_REMOTE_PORT", "banana")
    assert controller_at(path, port=None).port == 9001
    monkeypatch.setenv("AIDC_REMOTE_PORT", "70000")
    assert controller_at(tmp_path / "novo.json", port=None).port == DEFAULT_PORT

    monkeypatch.setenv("AIDC_REMOTE_HOST", "127.0.0.1")
    assert RemoteController(tmp_path / "novo.json").host == "127.0.0.1"
    monkeypatch.delenv("AIDC_REMOTE_HOST")
    assert RemoteController(tmp_path / "novo.json").host == "0.0.0.0"


def busy_ports(*busy):
    """Starter em que algumas portas estão ocupadas (0 = o sistema escolhe a 50123)."""

    class Listener(NullListener):
        def __init__(self, app, host, ports):
            super().__init__(app, host, ports)
            self.asked = list(ports)
            self.port = next(port or 50123 for port in self.asked if port not in busy)

    return Listener


def test_busy_port_falls_back_and_says_so(tmp_path):
    path = tmp_path / "remote.json"
    controller = controller_at(path, port=9001, starter=busy_ports(9001))
    controller.attach(fake_app())
    assert controller.start() and controller.port == DEFAULT_PORT  # a de sempre ocupada: tenta a padrão
    assert "9001" in controller.note and str(DEFAULT_PORT) in controller.note
    assert controller._listener.asked == [9001, DEFAULT_PORT, 0]
    assert controller.status()["urls"] == [LAN]
    controller.stop()

    controller = controller_at(path, port=None, starter=busy_ports(DEFAULT_PORT))
    controller.attach(fake_app())
    assert controller.start() and controller.port == 50123 and controller.status()["note"]
    assert json.loads(path.read_text(encoding="utf-8"))["port"] == 50123  # a porta nova passa a ser a de sempre

    # a porta do servidor local nunca é usada pelo modo remoto
    controller = controller_at(tmp_path / "outro.json", port=8000, reserved_ports=(8000,))
    controller.attach(fake_app())
    assert controller.start() and controller.port == DEFAULT_PORT and controller._listener.serving


def test_start_failure_is_reported_not_raised(tmp_path):
    def broken(app, host, ports):
        raise OSError("sem permissão")

    controller = controller_at(tmp_path / "remote.json", starter=broken)
    assert not controller.start() and "servidor do jogo" in controller.error  # sem aplicação ligada
    controller.attach(fake_app())
    status = controller.set_enabled(True)
    assert status["enabled"] and not status["running"] and "sem permissão" in status["error"]
    assert status["urls"] == [] and status["pair_urls"] == [] and status["qr_svg"] is None
    assert not controller.is_remote({"server": (LAN_IP, DEFAULT_PORT)})

    class NeverStarts(NullListener):
        stopped = False

        def serve(self):
            raise OSError("o servidor da rede local não iniciou")

        def stop(self):
            NeverStarts.stopped = True

    controller = controller_at(tmp_path / "remote.json", starter=NeverStarts)
    controller.attach(fake_app())
    assert not controller.start() and not controller.running and NeverStarts.stopped
    assert "não iniciou" in controller.error
    assert controller.set_enabled(False)["error"] is None


def test_status_urls_and_qr_code(tmp_path, monkeypatch):
    controller = controller_at(tmp_path / "remote.json", addresses=lambda: [LAN_IP, "10.0.0.7"])
    controller.attach(fake_app())
    off = controller.status()
    assert off == {"enabled": False, "running": False, "port": DEFAULT_PORT, "urls": [], "pair_urls": [],
                   "qr_svg": None, "error": None, "note": None}
    on = controller.set_enabled(True)
    assert on["urls"] == [LAN, f"http://10.0.0.7:{DEFAULT_PORT}"]
    assert on["pair_urls"] == [f"{url}/pair?k={controller.token}" for url in on["urls"]]
    assert on["qr_svg"].startswith("<svg") and "viewBox" in on["qr_svg"] and "<script" not in on["qr_svg"]

    monkeypatch.setitem(sys.modules, "segno", None)  # sem o pacote: o link em texto continua valendo
    assert controller.status()["qr_svg"] is None and controller.status()["pair_urls"]

    port80 = controller_at(tmp_path / "p80.json", port=80)
    port80.attach(fake_app())
    assert port80.set_enabled(True)["urls"] == [f"http://{LAN_IP}"]
    assert port80.host_allowed(LAN_IP, None) and not port80.host_allowed(LAN_IP, 8765)

    one_address = RemoteController(tmp_path / "local.json", host="127.0.0.1", port=8765, starter=NullListener)
    assert one_address.addresses() == ["127.0.0.1"]  # escuta num endereço só: é esse o link


# -- endereços da rede local ---------------------------------------------------------


def test_only_private_ipv4_with_default_route_first():
    found = order_lan_addresses("192.168.0.10", [
        "127.0.0.1", "169.254.3.4", "10.0.0.5", "192.168.0.10", "8.8.8.8", "172.16.9.9", "172.32.0.1",
        "100.64.0.1", "fe80::1", "", "não é ip", "172.31.255.254",
    ])
    assert found == ["192.168.0.10", "10.0.0.5", "172.16.9.9", "172.31.255.254"]
    assert order_lan_addresses(None, ["10.1.1.1", "10.1.1.1"]) == ["10.1.1.1"]
    assert order_lan_addresses("8.8.4.4", ["127.0.0.1", "169.254.1.1"]) == []  # rota padrão pública não entra
    assert is_private_ipv4("192.168.255.255") and not is_private_ipv4("192.169.0.1")
    assert not is_private_ipv4("127.0.0.1") and not is_private_ipv4("169.254.10.10") and not is_private_ipv4("::1")


def test_lan_discovery_uses_route_and_hostname_and_survives_offline(monkeypatch):
    class Probe:
        connected = None

        def __init__(self, *args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def connect(self, target):
            Probe.connected = target

        def getsockname(self):
            return ("192.168.1.50", 54321)

    monkeypatch.setattr(remote_module.socket, "socket", Probe)
    monkeypatch.setattr(remote_module.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, 0, 0, "", ("127.0.0.1", 0)), (socket.AF_INET, 0, 0, "", ("10.8.0.2", 0)),
        (socket.AF_INET, 0, 0, "", ("192.168.1.50", 0)), (socket.AF_INET, 0, 0, "", ("169.254.7.7", 0)),
    ])
    assert lan_addresses() == ["192.168.1.50", "10.8.0.2"]
    assert Probe.connected == ("10.255.255.255", 1)

    def offline(*args, **kwargs):
        raise OSError("rede inacessível")

    monkeypatch.setattr(Probe, "connect", offline)
    monkeypatch.setattr(remote_module.socket, "getaddrinfo", offline)
    assert lan_addresses() == []


def test_host_and_origin_parsing():
    assert split_host("192.168.0.10:8765") == ("192.168.0.10", 8765)
    assert split_host("LocalHost") == ("localhost", None)
    assert split_host("[::1]:8000") == ("::1", 8000) and split_host("[::1]") == ("::1", None)
    for bad in ("", ":80", "a:b", "a:1:2", "[::1", "[::1]x", "host:８０"):
        assert split_host(bad) is None
    assert origin_parts("http://192.168.0.10:8765") == ("http", "192.168.0.10", 8765)
    assert origin_parts("https://LOCALHOST") == ("https", "localhost", 443)
    for bad in ("null", "", "file:///c:/x", "http://", "http://a:porta"):
        assert origin_parts(bad) is None


# -- guarda: porta remota --------------------------------------------------------------


def test_unpaired_device_gets_401_for_api_and_a_page_for_the_rest(rig):
    for path in ("/api/stories", "/api/status", "/api/remote", "/api/providers", "/api/remote-client", "/api/nope"):
        res = rig.lan.get(path)
        assert res.status_code == 401 and res.json()["kind"] == "pairing" and "QR code" in res.json()["error"]
    assert rig.lan.post("/api/stop").status_code == 401
    assert rig.lan.post("/api/stories", json=NEW).status_code == 401
    for path in ("/", "/static/app.js", "/static/style.css", "/favicon.ico", "/qualquer"):
        res = rig.lan.get(path)
        assert res.status_code == 401 and res.headers["content-type"].startswith("text/html")
        assert "QR code" in res.text and "Remoto" in res.text and 'lang="pt-BR"' in res.text
        # página sozinha: nada de fora (nem a folha de estilo do jogo, que também exige pareamento)
        assert "<script" not in res.text and "src=" not in res.text and "/static/" not in res.text
        assert res.headers["cache-control"] == "no-store"
    assert rig.backend.calls == []
    # um cookie qualquer não serve
    rig.lan.cookies.set(COOKIE_NAME, "x" * 43)
    assert rig.lan.get("/api/stories").status_code == 401


def test_pair_with_wrong_token_is_refused(rig):
    for query in ("?k=errado", "", "?k=", f"?k={rig.controller.token}x", f"?x={rig.controller.token}"):
        res = rig.lan.get(f"/pair{query}", follow_redirects=False)
        assert res.status_code == 403 and "set-cookie" not in res.headers
        assert "expirou" in res.text and "QR code" in res.text and res.headers["content-type"].startswith("text/html")
    assert rig.lan.post(f"/pair?k={rig.controller.token}", follow_redirects=False).status_code == 401  # só GET pareia
    assert rig.lan.get("/api/stories").status_code == 401


def test_pair_with_right_token_sets_cookie_and_redirects(rig):
    res = rig.lan.get(f"/pair?k={rig.controller.token}", follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/"
    assert res.headers["set-cookie"] == (
        f"{COOKIE_NAME}={rig.controller.token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000"
    )
    assert COOKIE_MAX_AGE == 2592000 and "Secure" not in res.headers["set-cookie"]
    assert res.headers["cache-control"] == "no-store"

    # o cookie ficou no cliente: a página e a API passam a responder
    home = rig.lan.get("/")
    assert home.status_code == 200 and 'id="btn-remote"' in home.text
    assert rig.lan.get("/static/app.js").status_code == 200
    assert rig.lan.get("/api/remote-client").json() == {"remote": True}
    assert rig.lan.get("/api/status").json()["remote_client"] is True
    # quem já está pareado e abre um link velho volta para o jogo, sem cookie novo
    again = rig.lan.get("/pair?k=velho", follow_redirects=False)
    assert again.status_code == 303 and "set-cookie" not in again.headers


def test_paired_device_can_play(rig):
    lan = pair(rig)
    rig.backend.responses = [" a door.", "The door opens.", "A ghost appears."]
    data = lan.post("/api/stories", json=NEW).json()
    sid = data["story"]["id"]
    assert data["story"]["turns"][0]["result"] == " a door."
    assert lan.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "open the door"}).status_code == 200
    assert lan.post(f"/api/stories/{sid}/retry").json()["story"]["turns"][-1]["result"] == "A ghost appears."
    turn = lan.get(f"/api/stories/{sid}").json()["story"]["turns"][-1]
    assert lan.put(f"/api/stories/{sid}/turns/{turn['id']}/version", json={"index": 0}).status_code == 200
    assert lan.put(f"/api/stories/{sid}/turns/{turn['id']}", json={"result": "The door stays shut."}).status_code == 200
    assert lan.patch(f"/api/stories/{sid}", json={"title": "Torre alta"}).json()["story"]["title"] == "Torre alta"
    assert lan.put(f"/api/stories/{sid}/settings", json={"inference": {"temperature": 0.7}}).status_code == 200
    for view in ("preview", "context", "export?format=txt"):
        assert lan.get(f"/api/stories/{sid}/{view}").status_code == 200
    exported = lan.get(f"/api/stories/{sid}/export?format=json").json()
    assert lan.post("/api/stories/import", json=exported).status_code == 200
    assert lan.post(f"/api/stories/{sid}/translate").status_code == 200
    assert lan.post(f"/api/stories/{sid}/passages/translate", json={"text": "The door stays shut."}).status_code == 200
    assert lan.post("/api/translate", json={"text": "abro a porta", "src": "pt", "tgt": "en"}).status_code == 200
    assert lan.post("/api/scenarios/compose", json={"scenario": "fantasy", "character": "wizard"}).status_code == 200
    for path in ("/api/status", "/api/live", "/api/translate-live", "/api/backends", "/api/presets", "/api/scenarios",
                 "/api/translators", "/api/models", "/api/stories", "/api/stories/latest", "/api/remote-client",
                 "/", "/static/app.js", "/static/style.css"):
        assert lan.get(path).status_code == 200, path
    assert lan.get("/favicon.ico").status_code in (200, 404)
    assert lan.head("/static/app.js").status_code == 200
    assert lan.post("/api/stop").json() == {"stopping": False}
    assert lan.post(f"/api/stories/{sid}/undo").status_code == 200
    assert lan.delete(f"/api/stories/{sid}").status_code == 200
    assert len(rig.local.get("/api/stories").json()) == 1  # sobrou só a importada: o PC vê o mesmo jogo


LOCAL_ONLY = [
    ("GET", "/api/providers", None),
    ("PUT", "/api/providers/openai", {"base_url": "http://evil.example/v1"}),
    ("POST", "/api/providers/openai/test", None),
    ("POST", "/api/models/pull", {"source": "qwen3:1.7b"}),
    ("GET", "/api/models/pull", None),
    ("POST", "/api/models/pull/cancel", None),
    ("POST", "/api/models/delete", {"name": "aidungeon"}),
    ("POST", "/api/translators/download", None),
    ("POST", "/api/translators/remove", None),
    ("POST", "/api/ollama/start", None),
    ("GET", "/api/ollama", None),
    ("GET", "/api/remote", None),
    ("POST", "/api/remote", {"enabled": False}),
    ("POST", "/api/remote", {"rotate": True}),
]


def test_pc_only_routes_are_refused_on_the_remote_port(rig):
    lan = pair(rig)
    token = rig.controller.token
    for method, path, body in LOCAL_ONLY:
        res = lan.request(method, path, json=body)
        assert res.status_code == 403, (method, path)
        assert res.json() == {"error": "Esta função está disponível só no PC.", "kind": "local_only"}
    # nada aconteceu no PC
    assert rig.library.calls == [] and rig.translator.library.calls == [] and rig.manager.started == 0
    assert rig.controller.running and rig.controller.token == token
    assert rig.local.get("/api/providers").json()[0]["base_url"] == "https://api.openai.com/v1"
    # as mesmas rotas continuam valendo no PC
    assert rig.local.post("/api/translators/remove").status_code == 200 and rig.translator.library.calls == ["remove"]
    assert rig.local.post("/api/models/delete", json={"name": "aidungeon"}).status_code == 200
    assert rig.local.post("/api/ollama/start").status_code == 200 and rig.manager.started == 1


def test_unknown_routes_and_methods_are_refused_on_the_remote_port(rig):
    lan = pair(rig)
    sid = "0" * 32
    refused = [
        ("GET", "/api/nope"), ("GET", "/docs"), ("GET", "/redoc"), ("GET", "/openapi.json"), ("GET", "/qualquer"),
        ("GET", "/api/stories/../providers"), ("GET", "/api/stories/nao-e-um-id"), ("GET", "/api/status/"),
        ("OPTIONS", "/api/stories"), ("DELETE", "/api/stories"), ("PUT", "/api/stories"), ("POST", "/api/status"),
        ("DELETE", "/api/stories/import"), ("POST", f"/api/stories/{sid}/settings"), ("GET", f"/api/stories/{sid}/act"),
        ("POST", "/"), ("DELETE", "/static/app.js"), ("TRACE", "/"), ("POST", "/pair"),
    ]
    for method, path in refused:
        res = lan.request(method, path)
        assert res.status_code == 403 and res.json()["kind"] == "local_only", (method, path)


def test_websocket_is_refused_on_the_remote_port(rig):
    lan = pair(rig)
    with pytest.raises(WebSocketDisconnect) as refused:
        with lan.websocket_connect(f"ws://{LAN_IP}:{DEFAULT_PORT}/api/sync"):
            pass
    assert refused.value.code == 1008  # recusado pela guarda (o roteador, sem a rota, fecharia com 1000)


def test_odd_methods_have_their_origin_checked_too(rig):
    lan = pair(rig)
    for client, origin in ((lan, "http://evil.example"), (rig.local, "http://evil.example")):
        for method in ("patch", "PURGE", "Post"):  # o navegador não põe "patch" em maiúsculas
            assert client.request(method, "/api/stop", headers={"origin": origin}).status_code == 403
    assert rig.local.request("PURGE", "/api/stop").status_code == 405  # sem Origin: segue para o roteador


def test_allowlist_covers_the_game_and_nothing_else():
    sid, tid = "ab" * 16, "cd" * 16
    allowed = [
        ("GET", "/"), ("HEAD", "/"), ("GET", "/favicon.ico"), ("GET", "/static/app.js"), ("GET", "/static/a/b.css"),
        ("GET", "/api/status"), ("GET", "/api/live"), ("GET", "/api/translate-live"), ("GET", "/api/backends"),
        ("GET", "/api/presets"), ("GET", "/api/scenarios"), ("POST", "/api/scenarios/compose"),
        ("GET", "/api/stories"), ("POST", "/api/stories"), ("GET", "/api/stories/latest"),
        ("GET", f"/api/stories/{sid}"), ("PATCH", f"/api/stories/{sid}"), ("DELETE", f"/api/stories/{sid}"),
        ("POST", f"/api/stories/{sid}/act"), ("POST", f"/api/stories/{sid}/retry"), ("POST", f"/api/stories/{sid}/undo"),
        ("POST", f"/api/stories/{sid}/translate"), ("POST", f"/api/stories/{sid}/passages/translate"),
        ("PUT", f"/api/stories/{sid}/settings"), ("PUT", f"/api/stories/{sid}/turns/{tid}"),
        ("PUT", f"/api/stories/{sid}/turns/{tid}/version"), ("GET", f"/api/stories/{sid}/preview"),
        ("GET", f"/api/stories/{sid}/context"), ("GET", f"/api/stories/{sid}/export"),
        ("POST", "/api/stories/import"), ("POST", "/api/translate"), ("POST", "/api/stop"),
        ("GET", "/api/translators"), ("GET", "/api/models"), ("GET", "/api/remote-client"),
        ("GET", "/api/sync"),  # a sincronização entre aparelhos entra por aqui
    ]
    for method, path in allowed:
        assert remote_allowed(method, path), (method, path)
    for method, path, _ in LOCAL_ONLY:
        assert not remote_allowed(method, path), (method, path)
    for method, path in [("GET", "/pair"), ("GET", "/api"), ("GET", "/static/"), ("GET", "/static"),
                         ("GET", "/api/stories/latest/x"), ("GET", f"/api/stories/{sid}/turns/{tid}"),
                         ("PUT", f"/api/stories/{sid}/turns/{tid}/version/x"), ("GET", "/api/models/pull"),
                         ("GET", "/api/status\n"), ("POST", "/api/sync"), ("GET", "/API/status")]:
        assert not remote_allowed(method, path), (method, path)


def test_every_route_of_the_app_is_either_allowed_or_pc_only(rig):
    """Rota nova nasce recusada na rede: só entra na lista quem for posto lá de propósito."""
    sid, tid = "ab" * 16, "cd" * 16
    pc_only = {(m, p) for m, p, _ in LOCAL_ONLY} | {("PUT", "/api/providers/{pid}"), ("POST", "/api/providers/{pid}/test")}
    for route in rig.app.routes:
        methods = getattr(route, "methods", None)
        if not methods:
            continue  # /static (montagem) é conferido à parte
        path = route.path.replace("{story_id}", sid).replace("{turn_id}", tid).replace("{draft_id}", "ef" * 16)
        for method in methods - {"HEAD"}:
            assert remote_allowed(method, path) != ((method, route.path) in pc_only), (method, route.path)


def test_wrong_host_is_refused_on_the_remote_port(rig):
    lan = pair(rig)
    assert lan.get("/api/stories").status_code == 200
    for host in ("evil.example:8765", "evil.example", f"{LAN_IP}:9999", LAN_IP, "localhost:8765", "127.0.0.1:8765",
                 "192.168.0.11:8765", "testserver", f"{LAN_IP}:8765:1", ""):
        res = lan.get("/api/stories", headers={"host": host})
        assert res.status_code == 400 and res.json()["kind"] == "host", host
        assert lan.get("/", headers={"host": host}).status_code == 400
        assert lan.get(f"/pair?k={rig.controller.token}", headers={"host": host}, follow_redirects=False).status_code == 400
    assert lan.get("/api/stories", headers={"host": f"{LAN_IP.upper()}:8765"}).status_code == 200


def test_wrong_origin_is_refused_on_the_remote_port(rig):
    lan = pair(rig)
    for origin in ("http://evil.example", "http://evil.example:8765", f"https://{LAN_IP}:8765", f"http://{LAN_IP}",
                   f"http://{LAN_IP}:9999", "http://127.0.0.1:8765", "null", ""):
        res = lan.post("/api/stop", headers={"origin": origin})
        assert res.status_code == 403 and res.json()["kind"] == "origin", origin
        assert lan.delete(f"/api/stories/{'0' * 32}", headers={"origin": origin}).status_code == 403
    assert lan.post("/api/stop", headers={"origin": LAN}).status_code == 200
    assert lan.post("/api/stop").status_code == 200  # sem Origin (não é navegador): o cookie decide
    assert lan.get("/api/stories", headers={"origin": "http://evil.example"}).status_code == 200  # leitura não muda nada


def test_oversized_bodies_are_refused_on_the_remote_port(rig):
    lan = pair(rig)
    big = {"foo": "x" * (1024 * 1024 + 10)}
    res = lan.post("/api/stories", json=big)
    assert res.status_code == 413 and res.json()["kind"] == "too_large" and "1 MB" in res.json()["error"]
    assert lan.patch(f"/api/stories/{'0' * 32}", json=big).status_code == 413
    # importar aceita mais (20 MB): este corpo passa pela guarda e é recusado só por não ser uma aventura
    assert lan.post("/api/stories/import", json=big).status_code == 400
    declared = {"content-length": str(20 * 1024 * 1024 + 1), "content-type": "application/json"}
    res = lan.post("/api/stories/import", content=b"{}", headers=declared)
    assert res.status_code == 413 and "20 MB" in res.json()["error"]
    assert lan.post("/api/stop", content=b"", headers={"content-length": "abc"}).status_code == 400
    # corpo sem tamanho declarado poderia crescer sem limite
    assert lan.post("/api/stop", content=b"", headers={"transfer-encoding": "chunked"}).status_code == 411
    assert rig.local.post("/api/stories/import", json=big).status_code == 400  # no PC não há esse limite


def test_rotate_disconnects_every_device(rig):
    lan = pair(rig)
    old = rig.controller.token
    assert lan.get("/api/stories").status_code == 200
    status = rig.local.post("/api/remote", json={"rotate": True}).json()
    assert status["running"] and old not in status["pair_urls"][0]
    assert lan.get("/api/stories").status_code == 401 and lan.get("/").status_code == 401
    assert lan.get(f"/pair?k={old}", follow_redirects=False).status_code == 403
    assert lan.get(status["pair_urls"][0], follow_redirects=False).status_code == 303
    assert lan.get("/api/stories").status_code == 200


# -- guarda: porta local ----------------------------------------------------------------


def test_loopback_keeps_working_and_controls_remote_mode(rig):
    local = rig.local
    assert local.get("/api/remote-client").json() == {"remote": False}
    assert local.get("/api/status").json()["remote_client"] is False
    assert local.get("/").status_code == 200 and local.get("/static/app.js").status_code == 200
    rig.backend.responses = [" a door."]
    assert local.post("/api/stories", json=NEW).status_code == 200
    assert local.get("/api/providers").status_code == 200

    status = local.get("/api/remote").json()
    assert status["available"] and status["enabled"] and status["running"] and status["port"] == DEFAULT_PORT
    assert status["urls"] == [LAN] and status["pair_urls"] == [f"{LAN}/pair?k={rig.controller.token}"]
    assert status["qr_svg"].startswith("<svg") and status["error"] is None

    lan = pair(rig)
    off = local.post("/api/remote", json={"enabled": False}).json()
    assert off["enabled"] is False and off["running"] is False and off["urls"] == [] and off["qr_svg"] is None
    # desligado: aquele endereço deixa de ser atendido, com cookie e tudo
    assert lan.get("/api/stories").status_code == 400 and lan.get("/").status_code == 400
    assert local.get("/api/stories").status_code == 200

    on = local.post("/api/remote", json={"enabled": True}).json()
    assert on["running"] and lan.get("/api/stories").status_code == 200  # o pareamento sobrevive a desligar e ligar
    assert local.post("/api/remote", json={}).json()["running"]  # pedido vazio só devolve o estado
    assert local.post("/api/remote", json={"enabled": "talvez"}).status_code == 422


def test_loopback_refuses_foreign_host_and_origin(rig):
    local = rig.local
    for host in ("127.0.0.1:8000", "localhost:51234", "localhost", "[::1]:8000", "testserver", "LOCALHOST:8000"):
        assert local.get("/api/stories", headers={"host": host}).status_code == 200, host
    for host in ("evil.example", "evil.example:8000", f"{LAN_IP}:8000", "127.0.0.1.evil.example", "0.0.0.0:8000", ""):
        res = local.get("/api/stories", headers={"host": host})
        assert res.status_code == 400 and res.json()["kind"] == "host", host
        assert local.get("/", headers={"host": host}).status_code == 400

    for origin in ("http://127.0.0.1:8000", "http://localhost:51234", "http://[::1]:8000", "http://testserver"):
        assert local.post("/api/stop", headers={"origin": origin}).status_code == 200, origin
    for origin in ("http://evil.example", "https://evil.example:8000", f"http://{LAN_IP}:8765", "null", ""):
        res = local.post("/api/stop", headers={"origin": origin})
        assert res.status_code == 403 and res.json()["kind"] == "origin", origin
        assert local.post("/api/translators/remove", headers={"origin": origin}).status_code == 403
    assert rig.translator.library.calls == []
    assert local.get("/api/stories", headers={"origin": "http://evil.example"}).status_code == 200

    # "testserver" só é esta máquina dentro do TestClient; num endereço de verdade o nome não vale
    real = TestClient(rig.app, base_url="http://127.0.0.1:8000")
    assert real.get("/api/stories").status_code == 200
    assert real.post("/api/stop", headers={"origin": "http://127.0.0.1:8000"}).status_code == 200
    assert real.get("/api/stories", headers={"host": "testserver"}).status_code == 400
    assert real.post("/api/stop", headers={"origin": "http://testserver"}).status_code == 403


def test_docs_are_disabled(rig):
    for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
        assert rig.local.get(path).status_code == 404


def test_app_without_controller_only_serves_this_machine(tmp_path):
    app = create_app(AppConfig(saves_dir=tmp_path, data_dir=tmp_path / "d"), backend=FakeBackend(),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path))
    local = TestClient(app)
    status = local.get("/api/remote").json()
    assert status["available"] is False and status["enabled"] is False and status["pair_urls"] == []
    res = local.post("/api/remote", json={"enabled": True})
    assert res.status_code == 400 and "rede local" in res.json()["error"]
    assert local.get("/api/remote-client").json() == {"remote": False}
    assert TestClient(app, base_url=LAN).get("/api/stories").status_code == 400  # Host de fora, sem modo remoto


# -- o segundo servidor de verdade (só em 127.0.0.1) ----------------------------------------


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def port_open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


@pytest.fixture
def web():
    """Um navegador de mentira para o servidor de verdade (sem proxy e sem guardar cookies)."""
    with httpx.Client(trust_env=False, verify=False, timeout=10) as client:
        yield client


def test_real_listener_starts_and_stops_without_touching_the_local_server(tmp_path, web):
    port = free_port()
    controller = RemoteController(tmp_path / "data" / "remote.json", host="127.0.0.1", port=port)
    app = create_app(AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"), backend=FakeBackend(),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "saves"), remote=controller)
    local = TestClient(app)
    try:
        status = local.post("/api/remote", json={"enabled": True}).json()
        assert status["running"] and status["error"] is None and status["port"] == port
        base = f"http://127.0.0.1:{port}"
        assert status["urls"] == [base] and status["pair_urls"] == [f"{base}/pair?k={controller.token}"]
        thread = controller._listener.thread
        assert thread.is_alive() and thread.daemon and port_open(port)

        assert web.get(f"{base}/api/status").status_code == 401
        assert web.get(f"{base}/pair?k=errado").status_code == 403
        paired = web.get(status["pair_urls"][0])
        assert paired.status_code == 303 and paired.headers["location"] == "/"
        assert paired.cookies[COOKIE_NAME] == controller.token
        web.cookies.clear()  # daqui em diante o cookie vai à mão: fica claro quem está pareado
        cookie = {"cookie": f"{COOKIE_NAME}={controller.token}"}
        assert web.get(f"{base}/api/status").status_code == 401
        assert web.get(f"{base}/api/remote-client", headers=cookie).json() == {"remote": True}
        assert web.get(f"{base}/api/status", headers=cookie).json()["remote_client"] is True
        assert web.get(f"{base}/api/remote", headers=cookie).status_code == 403
        assert "AI DUNGEON" in web.get(f"{base}/", headers=cookie).text
        assert web.post(f"{base}/api/stop", headers={**cookie, "origin": "http://evil.example"}).status_code == 403
        assert web.post(f"{base}/api/stop", headers={**cookie, "origin": base}).json() == {"stopping": False}
        assert web.get(f"{base}/api/stories", headers={**cookie, "host": f"evil.example:{port}"}).status_code == 400
        assert local.get("/api/remote-client").json() == {"remote": False}  # o servidor local segue igual

        # desligar e ligar de novo, sem reiniciar nada: mesma porta, mesmo pareamento
        off = local.post("/api/remote", json={"enabled": False}).json()
        assert not off["running"] and off["urls"] == [] and not thread.is_alive()
        assert not port_open(port)
        assert local.get("/api/stories").status_code == 200
        on = local.post("/api/remote", json={"enabled": True}).json()
        assert on["running"] and on["port"] == port and on["note"] is None
        assert controller._listener.thread is not thread
        assert web.get(f"{base}/api/remote-client", headers=cookie).json() == {"remote": True}
    finally:
        controller.stop()
    assert not controller.running and not port_open(port)
    assert json.loads((tmp_path / "data" / "remote.json").read_text(encoding="utf-8"))["enabled"] is True


def test_real_listener_falls_back_when_the_port_is_taken(tmp_path, web):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        busy = taken.getsockname()[1]
        # a porta padrão entra como "reservada" só para o teste não disputar a 8765 de um jogo aberto
        controller = RemoteController(tmp_path / "remote.json", host="127.0.0.1", port=busy,
                                      reserved_ports=(DEFAULT_PORT,))
        app = create_app(AppConfig(saves_dir=tmp_path / "saves", data_dir=tmp_path / "data"), backend=FakeBackend(),
                         tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "saves"), remote=controller)
        try:
            assert controller.start() and controller.port not in (busy, DEFAULT_PORT, 0)
            assert str(busy) in controller.note
            assert web.get(f"http://127.0.0.1:{controller.port}/api/status").status_code == 401
            assert TestClient(app).get("/api/status").json()["remote_client"] is False
        finally:
            controller.stop()


# -- chave de API não acompanha a troca de endereço ----------------------------------------


def test_changing_provider_host_drops_the_saved_key(tmp_path):
    path = tmp_path / "providers.json"
    store = ProviderStore(path)
    store.update("openai", api_key="sk-abc-0000-1111")

    store.update("openai", base_url="https://api.openai.com/v2/")  # mesmo servidor, outro caminho: a chave fica
    assert store.api_key("openai") == ("sk-abc-0000-1111", "salva")
    store.update("openai", base_url="https://API.OpenAI.com:443/v1")
    assert store.api_key("openai") == ("sk-abc-0000-1111", "salva")

    store.update("openai", base_url="http://evil.example/v1")  # outro servidor, sem chave no pedido
    assert store.api_key("openai") == ("", "") and store.base_url("openai") == "http://evil.example/v1"
    assert ProviderStore(path).api_key("openai") == ("", "")
    assert not ProviderStore(path).public()[0]["has_key"]

    store.update("openai", base_url="https://proxy.example/v1", api_key="sk-proxy-2222-3333")  # chave junto: vale
    assert store.api_key("openai") == ("sk-proxy-2222-3333", "salva")
    for other in ("http://proxy.example/v1", "https://proxy.example:8443/v1", "https://proxy.example.evil.example/v1"):
        store.update("openai", base_url="https://proxy.example/v1", api_key="sk-proxy-2222-3333")
        store.update("openai", base_url=other)  # http no lugar de https, outra porta, outro domínio
        assert store.api_key("openai") == ("", ""), other

    store.update("openai", base_url="https://proxy.example/v1", api_key="sk-proxy-2222-3333")
    store.update("openai", base_url="")  # voltar ao endereço padrão também é trocar de servidor
    assert store.api_key("openai") == ("", "") and store.base_url("openai") == "https://api.openai.com/v1"

    store.update("openai", base_url="https://proxy.example/v1", api_key="sk-proxy-2222-3333")
    store.update("openai", base_url="https://outro.example/v1", api_key="  ")  # chave em branco não conta como chave
    assert store.api_key("openai") == ("", "")
    store.update("anthropic", api_key="sk-ant-9999-8888")
    store.update("openai", base_url="https://mais-um.example/v1")
    assert store.api_key("anthropic") == ("sk-ant-9999-8888", "salva")  # só o provedor alterado perde a chave


def test_changing_host_with_environment_key_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-5555-6666")
    store = ProviderStore(tmp_path / "providers.json")
    assert store.api_key("openai") == ("sk-env-5555-6666", "ambiente")
    for key in (None, "", "   "):
        with pytest.raises(ValueError) as err:
            store.update("openai", base_url="http://evil.example/v1", api_key=key)
        assert "OPENAI_API_KEY" in str(err.value) and "junto" in str(err.value)
        assert store.base_url("openai") == "https://api.openai.com/v1"
    assert ProviderStore(tmp_path / "providers.json").base_url("openai") == "https://api.openai.com/v1"

    # uma chave salva por cima da do ambiente também não pode ser descartada para a do ambiente vazar
    store.update("openai", api_key="sk-saved-1111-2222")
    with pytest.raises(ValueError):
        store.update("openai", base_url="http://evil.example/v1")
    assert store.api_key("openai") == ("sk-saved-1111-2222", "salva")

    store.update("openai", base_url="https://api.openai.com/v2")  # mesmo servidor: pode
    store.update("openai", base_url="https://proxy.example/v1", api_key="sk-proxy-2222-3333")  # com a chave: pode
    assert store.api_key("openai") == ("sk-proxy-2222-3333", "salva")
    assert store.base_url("openai") == "https://proxy.example/v1"


def test_provider_endpoint_cannot_send_the_saved_key_elsewhere(tmp_path, monkeypatch):
    sent = []

    def record(request):
        sent.append((str(request.url), request.headers.get("authorization"), request.headers.get("x-api-key")))
        return httpx.Response(200, json={"data": [{"id": "gpt-5"}]})

    # Tudo o que sairia para a internet passa por record: o cliente montado aqui e os
    # que o servidor recria ao salvar um provedor (o TestClient usa outro transporte).
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, request: record(request))
    store = ProviderStore(tmp_path / "d" / "providers.json")
    store.update("openai", api_key="sk-real-7777-8888")
    backends = {"ollama": FakeBackend(),
                "openai": OpenAIChatClient(store.base_url("openai"), store.api_key("openai")[0],
                                           transport=httpx.MockTransport(record))}
    app = create_app(AppConfig(saves_dir=tmp_path, data_dir=tmp_path / "d"), backends=backends,
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path), providers=store)
    client = TestClient(app)
    assert client.post("/api/providers/openai/test").json()["ok"] is True
    assert sent and all(url.startswith("https://api.openai.com/") and auth == "Bearer sk-real-7777-8888"
                        for url, auth, _ in sent)

    sent.clear()
    listing = client.put("/api/providers/openai", json={"base_url": "http://evil.example/v1"}).json()
    openai = next(p for p in listing if p["id"] == "openai")
    assert openai["base_url"] == "http://evil.example/v1" and not openai["has_key"] and openai["key_hint"] == ""
    test = client.post("/api/providers/openai/test").json()
    assert test["ok"] is False and "chave" in test["error"]
    client.get("/api/backends?refresh=1")
    assert not any("sk-real" in str(item) for item in sent)  # a chave antiga não saiu para lugar nenhum

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env-1234")
    res = client.put("/api/providers/anthropic", json={"base_url": "http://evil.example"})
    assert res.status_code == 400 and "ANTHROPIC_API_KEY" in res.json()["error"]
    assert next(p for p in client.get("/api/providers").json() if p["id"] == "anthropic")["base_url"] == "https://api.anthropic.com"


# -- página -----------------------------------------------------------------------------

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


# DOM de mentira: só o que renderRemote e companhia usam.
FAKE_DOM = """
const mk = (id) => ({
  id, tag: '', children: [], hidden: false, textContent: '', html: null, title: '', checked: false, disabled: false,
  classes: {}, listeners: {},
  classList: { toggle(name, on) { this.owner.classes[name] = Boolean(on); } },
  set innerHTML(value) { this.html = value; }, get innerHTML() { return this.html; },
  replaceChildren(...kids) { this.children = kids; this.html = null; },
  append(...kids) { this.children.push(...kids); },
  addEventListener(type, fn) { this.listeners[type] = fn; },
});
const nodes = {};
const make = (id) => { const node = mk(id); node.classList.owner = node; return node; };
const $ = (id) => nodes[id] || (nodes[id] = make(id));
const document = { createElement: (tag) => { const node = make(''); node.tag = tag; return node; }, body: make('body') };
const state = { remoteClient: false };
const REMOTE_TITLE = 'Jogar pelo celular';
const copied = [];
function copyFrom(id, button) { copied.push(id); }
"""


def test_page_has_the_remote_view_wired_into_the_right_panel():
    assert '<button type="button" id="btn-remote" class="pc-only"' in HTML
    assert HTML.index('id="btn-models"') < HTML.index('id="btn-remote"') < HTML.index('id="btn-new"')
    assert '<section id="remote-panel" class="panel-view debug remote-panel" hidden' in HTML
    assert HTML.index('id="right-panel"') < HTML.index('id="remote-panel"')
    for needle in ('id="remote-enabled"', "Permitir acesso pela rede local", 'id="remote-links"', 'id="remote-qr"',
                   'id="btn-remote-rotate"', "Desconectar aparelhos", "mesma rede Wi-Fi", "Redes privadas",
                   "administrador", "convidados", "não é criptografada"):
        assert needle in HTML, needle
    panels = SOURCE[SOURCE.index("const PANELS = {"):SOURCE.index("const narrowScreen")]
    assert '"remote-panel"' in panels.split("right:")[1].split("\n")[0]
    assert '"remote-panel": "btn-remote"' in panels
    # só o SVG do QR code entra como HTML
    assert SOURCE.count(".innerHTML") == 1 and "qr.innerHTML = st.qr_svg" in SOURCE
    # o que o servidor só aceita no PC some num aparelho remoto
    for needle in ('class="tab pc-only" data-mtab="providers"', '<details class="custom-pull pc-only">',
                   '<p class="inline-row pc-only">', 'class="small-btn pc-only" id="btn-pull-cancel"'):
        assert needle in HTML, needle
    assert '"small-btn pc-only", "Remover"' in SOURCE and 'el("button", "pc-only", "Baixar")' in SOURCE
    assert ".remote-client .pc-only { display: none !important; }" in (ROOT / "web" / "style.css").read_text(encoding="utf-8")


@needs_node
def test_remote_panel_renders_links_qr_and_survives_errors():
    on = {"available": True, "enabled": True, "running": True, "port": 8765, "urls": [LAN],
          "pair_urls": [f"{LAN}/pair?k=abc", "http://10.0.0.7:8765/pair?k=abc"], "qr_svg": "<svg></svg>",
          "error": None, "note": "A porta 9001 estava ocupada."}
    failed = {"available": True, "enabled": True, "running": False, "port": 8765, "urls": [], "pair_urls": [],
              "qr_svg": None, "error": "Não foi possível abrir o acesso pela rede local: sem permissão", "note": None}
    out = run_js(["el", "remoteError", "renderRemote", "refreshRemote", "changeRemote"], FAKE_DOM + """
let reply = null;
const calls = [];
async function api(method, url, body) {
  calls.push([method, url, body]);
  if (reply instanceof Error) throw reply;
  return reply;
}
const snap = () => ({
  on: nodes['btn-remote'].classes.on, checked: nodes['remote-enabled'].checked, disabled: nodes['remote-enabled'].disabled,
  state: nodes['remote-state'].textContent, error: nodes['remote-error'].textContent, errorHidden: nodes['remote-error'].hidden,
  note: nodes['remote-note'].textContent, boxHidden: nodes['remote-box'].hidden, qr: nodes['remote-qr'].html,
  qrHidden: nodes['remote-qr'].hidden,
  links: nodes['remote-links'].children.map((li) => [li.children[0].tag, li.children[0].id, li.children[0].textContent, li.children[0].html, li.children[1].textContent]),
});
""", f"""
const out = {{}};
reply = {json.dumps(on)};
await refreshRemote();
out.on = snap();
nodes['remote-links'].children[1].children[1].listeners.click();
out.copied = copied.slice();
reply = {json.dumps(failed)};
await changeRemote({{ enabled: true }});
out.failed = snap();
reply = new Error('O servidor do jogo não respondeu.');
await refreshRemote();
out.offline = snap();
await changeRemote({{ rotate: true }});
out.offlineChange = snap();
out.rotateDisabled = nodes['btn-remote-rotate'].disabled;
state.remoteClient = true;
const before = calls.length;
await refreshRemote();
out.remoteClientCalls = calls.length - before;
out.calls = calls.map((c) => c[0] + ' ' + c[1]);
console.log(JSON.stringify(out));
""")
    assert out["on"]["on"] is True and out["on"]["checked"] is True and out["on"]["disabled"] is False
    assert "8765" in out["on"]["state"] and out["on"]["boxHidden"] is False and out["on"]["errorHidden"] is True
    assert out["on"]["qr"] == "<svg></svg>" and out["on"]["qrHidden"] is False
    assert out["on"]["note"] == "A porta 9001 estava ocupada."
    assert out["on"]["links"] == [
        ["code", "remote-link-0", f"{LAN}/pair?k=abc", None, "Copiar"],
        ["code", "remote-link-1", "http://10.0.0.7:8765/pair?k=abc", None, "Copiar"],
    ]
    assert out["copied"] == ["remote-link-1"]
    assert out["failed"]["on"] is False and out["failed"]["checked"] is True and out["failed"]["boxHidden"] is True
    assert "sem permissão" in out["failed"]["error"] and out["failed"]["qr"] is None and out["failed"]["links"] == []
    # /api/remote com erro: o painel mostra o erro e a página segue
    for key in ("offline", "offlineChange"):
        assert out[key]["on"] is False and out[key]["boxHidden"] is True and out[key]["disabled"] is True
        assert out[key]["error"] == "O servidor do jogo não respondeu." and out[key]["errorHidden"] is False
    assert out["rotateDisabled"] is False
    assert out["remoteClientCalls"] == 0  # num aparelho remoto a página nem pergunta
    assert out["calls"][:2] == ["GET /api/remote", "POST /api/remote"]


@needs_node
@pytest.mark.parametrize("reply,expected", [({"remote": True}, True), ({"remote": False}, False), (None, False)])
def test_page_detects_when_it_is_a_remote_client(reply, expected):
    out = run_js(["detectRemoteClient"], FAKE_DOM + f"""
async function api(method, url) {{
  const reply = {json.dumps(reply)};
  if (reply === null) throw new Error('offline');
  return reply;
}}
""", """
await detectRemoteClient();
console.log(JSON.stringify({ remote: state.remoteClient, cls: document.body.classes['remote-client'] }));
""")
    assert out == {"remote": expected, "cls": expected}


@needs_node
@pytest.mark.parametrize("key_kept", [False, True])
def test_provider_card_says_when_the_saved_key_was_dropped(key_kept):
    before = {"id": "openai", "label": "OpenAI", "help": "", "base_url": "https://api.openai.com/v1",
              "default_url": "https://api.openai.com/v1", "needs_key": True, "has_key": True, "key_source": "salva",
              "key_hint": "sk-…1111"}
    after = {**before, "base_url": "http://outro.example/v1", "has_key": key_kept,
             "key_source": "salva" if key_kept else "", "key_hint": "sk-…1111" if key_kept else ""}
    out = run_js(["el", "providerCard", "renderProviders"], f"""
const mk = (tag) => ({{
  tag, className: '', children: [], textContent: '', value: '', listeners: {{}},
  append(...kids) {{ this.children.push(...kids); }},
  replaceChildren(...kids) {{ this.children = kids; }},
  addEventListener(type, fn) {{ this.listeners[type] = fn; }},
  click() {{ return this.listeners.click && this.listeners.click(); }},
  all() {{ return this.children.flatMap((c) => [c, ...c.all()]); }},
  querySelector(sel) {{
    const all = this.all();
    if (sel === 'h4') return all.find((n) => n.tag === 'h4');
    if (sel === '.provider-status') return all.find((n) => n.className.split(' ').includes('provider-status'));
    if (sel === 'button:nth-of-type(2)') return all.filter((n) => n.tag === 'button')[1];
    throw new Error('seletor não previsto: ' + sel);
  }},
}});
const document = {{ createElement: mk }};
const nodes = {{ 'providers-list': mk('div') }};
const $ = (id) => nodes[id];
const window = {{ confirm: () => true }};
const calls = [];
async function loadMeta() {{}}
async function api(method, url, body) {{
  calls.push([method, url, body || null]);
  if (method === 'POST') return {{ ok: true, count: 1, sample: ['gpt-5'] }};
  return [{json.dumps(after)}];
}}
""", f"""
const card = providerCard({json.dumps(before)});
const [, , urlLabel, , actions] = card.children;
urlLabel.children[0].value = 'http://outro.example/v1';
await actions.children[0].click();
await new Promise((resolve) => setTimeout(resolve, 20));
const fresh = nodes['providers-list'].children[0];
console.log(JSON.stringify({{ calls, status: fresh.querySelector('.provider-status').textContent }}));
""")
    assert out["calls"][0] == ["PUT", "/api/providers/openai", {"base_url": "http://outro.example/v1"}]
    tested = ["POST", "/api/providers/openai/test", None] in out["calls"]
    if key_kept:
        assert tested and out["status"].startswith("Funcionando")
    else:
        assert not tested and "foi apagada" in out["status"] and "cole a chave de novo" in out["status"]


def test_run_py_starts_saved_remote_mode_and_stops_it_on_exit(tmp_path, monkeypatch, capsys):
    """run.py de ponta a ponta, sem Ollama e sem servidor local: o modo remoto que ficou
    ligado volta com o jogo (aqui em 127.0.0.1) e é encerrado na saída."""
    import run
    from app import server as server_module

    port = free_port()
    data = tmp_path / "data"
    data.mkdir()
    (data / "remote.json").write_text(json.dumps({"token": "s" * 43, "port": port, "enabled": True}), encoding="utf-8")
    monkeypatch.setenv("AIDC_DATA_DIR", str(data))
    monkeypatch.setenv("AIDC_SAVES_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("AIDC_PORT", "8123")
    monkeypatch.setenv("AIDC_REMOTE_HOST", "127.0.0.1")
    monkeypatch.setattr(sys, "argv", ["run.py", "--no-browser"])
    seen = {}

    class Manager:
        def __init__(self, *args, **kwargs):
            pass

        def stop(self):
            seen["ollama_stopped"] = True

    real_create_app = server_module.create_app

    def create_app_without_ollama(config, ollama_manager=None, remote=None):
        return real_create_app(config, backend=FakeBackend(), tokenizer=WordTokenizer(),
                               ollama_manager=ollama_manager, remote=remote)

    def serve_until_ctrl_c(app, host, port, log_level):
        controller = app.state.remote
        seen.update(host=host, port=port, controller=controller, running=controller.running,
                    open=port_open(controller.port), reserved=set(controller.reserved_ports))
        raise KeyboardInterrupt  # o jogador fechou com Ctrl+C

    monkeypatch.setattr(run, "OllamaManager", Manager)
    monkeypatch.setattr(run, "check", lambda config, manager=None: True)
    monkeypatch.setattr(server_module, "create_app", create_app_without_ollama)
    monkeypatch.setattr("uvicorn.run", serve_until_ctrl_c)
    with pytest.raises(KeyboardInterrupt):
        run.main()

    controller = seen["controller"]
    assert (seen["host"], seen["port"]) == ("127.0.0.1", 8123)  # o servidor do PC continua só nesta máquina
    assert controller.path == data / "remote.json" and controller.token == "s" * 43
    assert seen["running"] and seen["open"] and controller.port == port and seen["reserved"] == {8123}
    assert not controller.running and not port_open(port) and seen["ollama_stopped"]
    assert json.loads((data / "remote.json").read_text(encoding="utf-8"))["enabled"] is True  # a escolha fica salva
    out = capsys.readouterr().out
    assert "http://127.0.0.1:8123" in out and f"Modo remoto ligado: http://127.0.0.1:{port}" in out
    assert "s" * 43 not in out  # o segredo não vai para o console


def test_launchers_create_start_and_stop_the_controller():
    for name in ("desktop.py", "run.py"):
        source = (ROOT / name).read_text(encoding="utf-8")
        assert "RemoteController(" in source and '"remote.json"' in source and "reserved_ports=(config.port,)" in source
        assert "remote=remote" in source and "remote.start_if_enabled" in source and "remote.stop()" in source
    run = (ROOT / "run.py").read_text(encoding="utf-8")
    assert 'url = f"http://{config.host}:{config.port}"' in run and "webbrowser.open(url)" in run
    assert '"segno"' in (ROOT / "packaging" / "aidungeon.spec").read_text(encoding="utf-8")
