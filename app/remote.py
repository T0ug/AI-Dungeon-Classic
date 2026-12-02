"""Modo remoto: o mesmo jogo aberto por outros aparelhos da rede local.

O servidor de sempre continua só em 127.0.0.1. Ao ligar o modo remoto, um SEGUNDO
servidor uvicorn passa a entregar a mesma aplicação em 0.0.0.0, numa porta fixa
(8765), para o celular ou outro PC da casa abrirem o jogo pelo navegador.

A API não tem login. Por isso quem entra pela porta remota passa por uma guarda
(RemoteGuard): precisa ter aberto o link de pareamento mostrado no PC (um
segredo, que vira cookie) e só alcança as rotas de jogo. Chaves de API, download
e remoção de modelos e o próprio modo remoto continuam só no PC.

AIDC_REMOTE_PORT troca a porta; AIDC_REMOTE_HOST troca o endereço de escuta
(127.0.0.1 para conferir nesta máquina sem abrir nada para a rede).
"""

from __future__ import annotations

import hmac
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import parse_qs, urlsplit

from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

log = logging.getLogger(__name__)

DEFAULT_PORT = 8765
DEFAULT_HOST = "0.0.0.0"
WILDCARD_HOSTS = {"", "0.0.0.0", "::"}
COOKIE_NAME = "aidc_remote"
COOKIE_MAX_AGE = 30 * 24 * 3600
MAX_BODY = 1024 * 1024  # pedidos comuns do jogo
MAX_IMPORT_BODY = 20 * 1024 * 1024  # importar uma aventura exportada
IMPORT_PATH = "/api/stories/import"
# Chave no scope ASGI: o pedido entrou pela porta remota? (ver is_remote_request)
SCOPE_FLAG = "aidc_remote"

# -- endereços da rede local -------------------------------------------------------

_PRIVATE_NETS = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def is_private_ipv4(address: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return any(ip in net for net in _PRIVATE_NETS)


def order_lan_addresses(default: str | None, candidates: Iterable[str]) -> list[str]:
    """Só IPv4 de rede local (10/8, 172.16/12, 192.168/16), sem repetir e com o da
    rota padrão na frente: é por ele que o celular chega na maioria das casas.
    127.x (só esta máquina) e 169.254.x (sem roteador) nunca entram."""
    found: list[str] = []
    for address in (default, *candidates):
        if address and is_private_ipv4(address) and address not in found:
            found.append(address)
    return found


def lan_addresses() -> list[str]:
    """Endereços desta máquina na rede local. Lista vazia numa máquina sem rede."""
    default = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            # connect() em UDP só escolhe a interface de saída: nenhum pacote é enviado.
            probe.connect(("10.255.255.255", 1))
            default = probe.getsockname()[0]
    except OSError:
        pass
    candidates: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidates.append(str(info[4][0]))
    except OSError:
        pass
    return order_lan_addresses(default, candidates)


def qr_svg(url: str) -> str | None:
    """QR code do link como SVG para embutir na página. None sem o pacote segno."""
    try:
        import segno
    except ImportError:
        return None
    try:
        # Escuro sobre claro, com a margem do padrão: é o que as câmeras leem melhor,
        # mesmo com a página escura em volta.
        return segno.make(url, error="m", micro=False).svg_inline(border=4, dark="#000", light="#fff", omitsize=True)
    except Exception:  # noqa: BLE001 - sem QR code o link em texto continua valendo
        log.exception("não foi possível gerar o QR code")
        return None


# -- segundo servidor ---------------------------------------------------------------


def bind_listener(host: str, ports: Iterable[int]) -> socket.socket:
    """Abre o socket na primeira porta livre da lista (0 = qualquer porta livre)."""
    last: OSError | None = None
    for port in ports:
        sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform != "win32":  # pragma: no cover - o projeto roda no Windows
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            return sock
        except OSError as exc:
            sock.close()
            last = exc
    raise last or OSError("nenhuma porta para tentar")


class UvicornListener:
    """Segundo servidor uvicorn, numa thread, para a mesma aplicação do servidor local.

    A porta é aberta já no construtor (self.port fica conhecido); serve() começa
    a atender. Assim quem controla sabe a porta antes do primeiro pedido chegar.
    """

    def __init__(self, app, host: str, ports: Iterable[int]):
        import uvicorn

        self.sock = bind_listener(host, ports)
        self.port: int = self.sock.getsockname()[1]
        # Mesmas opções do servidor local (desktop.py). O nível de log do uvicorn vale
        # para o processo todo; "warning" também mantém o link de pareamento (que
        # leva o segredo) fora do arquivo de log. Sem proxy na frente, cabeçalhos
        # X-Forwarded-* não são levados em conta.
        self.server = uvicorn.Server(uvicorn.Config(
            app, log_config=None, log_level="warning", loop="asyncio", http="h11", ws="none", lifespan="off",
            proxy_headers=False, server_header=False,
            # Uma geração longa pedida por um aparelho não segura o desligamento:
            # ela termina e é salva, só a resposta daquele pedido se perde.
            timeout_graceful_shutdown=3,
        ))
        self.thread = threading.Thread(target=self._run, name="remote-server", daemon=True)

    def _run(self) -> None:
        try:
            self.server.run(sockets=[self.sock])
        except BaseException:  # noqa: BLE001 - o uvicorn sai com SystemExit quando não consegue iniciar
            log.exception("o servidor da rede local parou")

    def serve(self, timeout: float = 10.0) -> None:
        """Começa a atender. Espera pouco pelo início e avisa se não deu, sem travar."""
        self.thread.start()
        deadline = time.monotonic() + timeout
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                self.stop()
                raise OSError("o servidor da rede local não iniciou")
            time.sleep(0.02)

    def stop(self, timeout: float = 5.0) -> None:
        self.server.should_exit = True
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout)
        if not self.thread.is_alive():
            try:
                self.sock.close()  # se o servidor nem chegou a iniciar, o socket ainda está aberto
            except OSError:
                pass


class NullListener:
    """Faz de conta que abriu a porta pedida, sem socket nenhum. Para os testes
    simularem o modo remoto ligado (com o TestClient) sem abrir porta na rede."""

    def __init__(self, app, host: str, ports: Iterable[int]):
        self.port: int = next((port for port in ports if port), DEFAULT_PORT)
        self.serving = False

    def serve(self) -> None:
        self.serving = True

    def stop(self) -> None:
        self.serving = False


class RemoteController:
    """Liga e desliga o acesso pela rede local e guarda o segredo de pareamento.

    O segredo, a porta e a escolha ligado/desligado ficam em remote.json, na pasta
    de dados: os aparelhos já pareados e a escolha do jogador sobrevivem a fechar
    e abrir o jogo.
    """

    def __init__(
        self,
        path: Path,
        host: str | None = None,
        port: int | None = None,
        addresses: Iterable[str] | Callable[[], Iterable[str]] | None = None,
        starter: Callable | None = None,
        reserved_ports: Iterable[int] = (),
    ):
        """addresses fixa os endereços anunciados (testes); sem ele, são descobertos.
        starter cria o servidor (padrão: UvicornListener; nos testes, NullListener).
        reserved_ports: portas que o modo remoto nunca usa (a do servidor local)."""
        self.path = Path(path)
        self.host = host if host is not None else os.environ.get("AIDC_REMOTE_HOST") or DEFAULT_HOST
        self.reserved_ports = {int(p) for p in reserved_ports}
        self.app = None
        self.error: str | None = None
        self.note: str | None = None
        self._addresses = addresses
        self._address_cache: tuple[float, list[str]] | None = None
        self._starter = starter or UvicornListener
        self._listener = None
        self._lock = threading.RLock()

        saved = self._read()
        self._saved = saved
        token = saved.get("token")
        # Um segredo vazio ou curto no arquivo nunca vale: seria aceitar qualquer um.
        self.token: str = token if isinstance(token, str) and len(token) >= 32 else secrets.token_urlsafe(32)
        self.enabled = saved.get("enabled") is True
        self.port: int = (_valid_port(port) or _valid_port(os.environ.get("AIDC_REMOTE_PORT"))
                          or _valid_port(saved.get("port")) or DEFAULT_PORT)

    # -- arquivo ---------------------------------------------------------------

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self) -> None:
        data = {"token": self.token, "port": self.port, "enabled": self.enabled}
        if data == self._saved:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
            self._saved = data
        except OSError as exc:  # sem gravar, o modo remoto ainda vale até fechar o jogo
            log.warning("não foi possível gravar %s: %s", self.path, exc)

    # -- ciclo de vida ---------------------------------------------------------

    def attach(self, app) -> None:
        """Liga o controlador à aplicação: é ela que o segundo servidor entrega,
        e é em app.state.remote que a guarda e as rotas o encontram."""
        self.app = app
        app.state.remote = self

    @property
    def running(self) -> bool:
        return self._listener is not None

    def start(self) -> bool:
        """Abre a porta da rede local, se ainda não está aberta. Devolve se o modo
        remoto está no ar; o motivo de uma falha fica em self.error."""
        with self._lock:
            if self._listener is not None:
                return True
            self.error = self.note = None
            if self.app is None:
                self.error = "O modo remoto não está ligado ao servidor do jogo."
                return False
            wanted = self.port
            # A porta de sempre primeiro (os aparelhos guardam o endereço); se estiver
            # ocupada, a padrão e, por último, qualquer porta livre.
            ports = [p for p in dict.fromkeys((wanted, DEFAULT_PORT)) if p not in self.reserved_ports] + [0]
            listener = None
            try:
                listener = self._starter(self.app, self.host, ports)
                # Porta e servidor ficam registrados ANTES do primeiro pedido: a guarda
                # reconhece um pedido remoto pela porta por onde ele entrou.
                self.port = listener.port
                self._listener = listener
                listener.serve()
            except Exception as exc:  # noqa: BLE001 - vira aviso no painel; nunca derruba o jogo
                self._listener = None
                self.port = wanted
                if listener is not None:
                    try:
                        listener.stop()
                    except Exception:  # noqa: BLE001
                        pass
                log.warning("o modo remoto não iniciou: %s", exc)
                self.error = f"Não foi possível abrir o acesso pela rede local: {exc}"
                return False
            if self.port != wanted:
                self.note = f"A porta {wanted} estava ocupada; o modo remoto está usando a porta {self.port}."
            self._address_cache = None
            self._save()
            log.info("modo remoto ligado em %s:%s", self.host, self.port)
            return True

    def start_if_enabled(self) -> bool:
        """Ao abrir o jogo: volta a atender a rede se o jogador deixou ligado."""
        return self.start() if self.enabled else False

    def stop(self) -> None:
        """Fecha a porta da rede local. A escolha ligado/desligado continua salva."""
        with self._lock:
            listener = self._listener
            if listener is None:
                return
            try:
                listener.stop()
            except Exception:  # noqa: BLE001
                log.exception("erro ao encerrar o servidor da rede local")
            finally:
                # Só depois de parado: até lá, o que entrar por aquela porta é remoto.
                self._listener = None
            log.info("modo remoto desligado")

    def set_enabled(self, enabled: bool) -> dict:
        """Chave do painel Remoto: guarda a escolha e liga ou desliga na hora."""
        with self._lock:
            self.enabled = bool(enabled)
            if self.enabled:
                self.start()
            else:
                self.stop()
                self.error = self.note = None
            self._save()
            return self.status()

    def rotate(self) -> dict:
        """Troca o segredo: todo aparelho pareado perde o acesso até abrir o link novo."""
        with self._lock:
            self.token = secrets.token_urlsafe(32)
            self._save()
            return self.status()

    # -- endereços e estado ----------------------------------------------------

    def addresses(self, max_age: float = 30.0) -> list[str]:
        """Endereços pelos quais os outros aparelhos chegam a este servidor."""
        if self.host not in WILDCARD_HOSTS:
            return [self.host]  # escuta num endereço só: é ele
        if self._addresses is not None:
            return list(self._addresses() if callable(self._addresses) else self._addresses)
        cached = self._address_cache
        now = time.monotonic()
        # A guarda consulta a cada pedido; descobrir os endereços toda vez seria caro.
        if cached is None or now - cached[0] > max_age:
            cached = (now, lan_addresses())
            self._address_cache = cached
        return list(cached[1])

    def base_url(self, address: str) -> str:
        return f"http://{address}" if self.port == 80 else f"http://{address}:{self.port}"

    def status(self) -> dict:
        with self._lock:
            running = self.running
            urls = [self.base_url(address) for address in self.addresses(max_age=0)] if running else []
            pair_urls = [f"{url}/pair?k={self.token}" for url in urls]
            return {
                "enabled": self.enabled,
                "running": running,
                "port": self.port,
                "urls": urls,
                "pair_urls": pair_urls,
                "qr_svg": qr_svg(pair_urls[0]) if pair_urls else None,
                "error": self.error,
                "note": self.note,
            }

    # -- o que a guarda pergunta ---------------------------------------------------

    def is_remote(self, scope) -> bool:
        """O pedido entrou pela porta remota? Decide pela porta de entrada, nunca
        pelo IP de quem pede (que um proxy ou o próprio PC confundiriam)."""
        listener = self._listener
        server = scope.get("server")
        return bool(listener is not None and server and server[1] == listener.port)

    def host_allowed(self, host: str, port: int | None) -> bool:
        """O cabeçalho Host é um dos nossos endereços, na porta remota?"""
        listener = self._listener
        if listener is None or (port or 80) != listener.port:
            return False
        if host in self.addresses():
            return True
        # O IP do PC pode ter acabado de mudar (outro Wi-Fi): confere de novo antes de recusar.
        return host in self.addresses(max_age=1.0)

    def valid_token(self, value: str | None) -> bool:
        if not value or not self.token:
            return False
        return hmac.compare_digest(value.encode("utf-8", "replace"), self.token.encode("utf-8"))


def _valid_port(value) -> int | None:
    try:
        port = int(value)
    except (TypeError, ValueError):
        return None
    return port if 0 < port < 65536 else None


# -- guarda de acesso ---------------------------------------------------------------

# Métodos que só leem. Qualquer outro (POST, PUT, PATCH, DELETE ou um método
# estranho) pode mudar alguma coisa e tem a origem conferida.
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
TEST_HOST = "testserver"  # o endereço que o TestClient do Starlette usa

_ID = r"[0-9a-f]{32}"  # id de aventura (o mesmo formato que o StorageManager aceita)
_SEG = r"[^/]+"
# Tudo o que um aparelho pareado pode pedir: jogar, e nada além. A lista é de
# permissão (o que não está aqui é recusado), para uma rota nova nunca ficar
# exposta na rede por esquecimento.
_REMOTE_ROUTES: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = tuple(
    (frozenset(methods.split()), re.compile(pattern)) for methods, pattern in (
        ("GET", r"/"),
        ("GET", r"/(favicon\.ico|icon\.png)"),
        ("GET", r"/static/.+"),
        ("GET", r"/api/(status|live|translate-live|backends|presets|scenarios|translators|models|remote-client|sync"
                r"|assistant-live|assistant/preview)"),
        ("POST", r"/api/(scenarios/compose|translate|stop|assistant/stop|assistant/drafts)"),
        # assistente de aventura: conversa de criação (rascunho) e da aventura
        ("GET DELETE", rf"/api/assistant/drafts/{_ID}"),
        ("PUT", rf"/api/assistant/drafts/{_ID}/model"),
        ("POST", rf"/api/assistant/drafts/{_ID}/messages"),
        ("GET", rf"/api/stories/{_ID}/assistant"),
        ("PUT", rf"/api/stories/{_ID}/assistant/model"),
        ("POST", rf"/api/stories/{_ID}/assistant/(messages|apply|undo|discard)"),
        ("GET POST", r"/api/stories"),
        ("GET", r"/api/stories/latest"),
        ("POST", r"/api/stories/import"),
        ("GET PATCH DELETE", rf"/api/stories/{_ID}"),
        ("POST", rf"/api/stories/{_ID}/(act|retry|undo|translate|passages/translate)"),
        ("PUT", rf"/api/stories/{_ID}/(settings|turns/{_SEG}|turns/{_SEG}/version)"),
        ("GET", rf"/api/stories/{_ID}/(preview|context|export)"),
    )
)


def remote_allowed(method: str, path: str) -> bool:
    """Um aparelho pareado pode fazer este pedido?"""
    method = "GET" if method == "HEAD" else method
    return any(method in methods and pattern.fullmatch(path) for methods, pattern in _REMOTE_ROUTES)


def is_remote_request(request) -> bool:
    """O pedido veio de outro aparelho (entrou pela porta remota)?"""
    return bool(request.scope.get(SCOPE_FLAG))


def split_host(value: str) -> tuple[str, int | None] | None:
    """Separa o cabeçalho Host: '192.168.0.10:8765' → ('192.168.0.10', 8765) e
    '[::1]:8000' → ('::1', 8000). None se não der para entender."""
    value = value.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            return None
        host, rest = value[1:end], value[end + 1:]
        if rest and not rest.startswith(":"):
            return None
        port = rest[1:]
    else:
        host, _, port = value.partition(":")
    if not host or (port and not (port.isascii() and port.isdigit())):
        return None
    return host, (int(port) if port else None)


def origin_parts(value: str) -> tuple[str, str, int] | None:
    """Origin → (esquema, host, porta). None para "null" ou qualquer coisa estranha."""
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return parts.scheme, parts.hostname.lower(), port or (443 if parts.scheme == "https" else 80)


def _headers(scope) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for name, value in scope.get("headers") or ():
        found.setdefault(name.decode("latin-1").lower(), []).append(value.decode("latin-1"))
    return found


def _cookie(headers: dict[str, list[str]], name: str) -> str | None:
    for header in headers.get("cookie", ()):
        for part in header.split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value.strip()
    return None


_PAGE = """<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>AI Dungeon Classic</title>
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0d0e0b;color:#d8d3c2;font-family:Georgia,"Palatino Linotype",serif;font-size:17px}
main{max-width:26rem;padding:2rem 1.5rem;text-align:center}
h1{margin:0 0 1.5rem;font:normal .8rem Consolas,"Courier New",monospace;letter-spacing:.18em;color:#dba84a}
h1 span{color:#8d8875;letter-spacing:.08em}
p{margin:0 0 1rem;line-height:1.6}
.muted{color:#8d8875;font-size:.9rem}
a{color:#dba84a}
</style>
</head>
<body><main><h1>AI DUNGEON <span>classic</span></h1>__BODY__</main></body>
</html>
"""
_NEEDS_PAIRING = (
    "<p>Este aparelho ainda não está conectado ao jogo.</p>"
    "<p>No PC, clique em <strong>Remoto</strong> e abra aqui o link ou leia o QR code que aparece lá.</p>"
    # Alguns leitores de QR abrem o link de um jeito que o navegador não devolve o
    # cookie no redirecionamento; um toque nesta página resolve.
    '<p class="muted">Acabou de abrir o link? <a href="/">Tente de novo</a>.</p>'
)
_LINK_EXPIRED = (
    "<p>Este link expirou.</p>"
    "<p>No PC, clique em <strong>Remoto</strong> e leia de novo o QR code que aparece lá.</p>"
)
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _page(status: int, body: str) -> Response:
    return HTMLResponse(_PAGE.replace("__BODY__", body), status_code=status, headers=_NO_STORE)


def _deny(path: str, status: int, message: str, kind: str) -> Response:
    """Recusa: JSON para a API (a página mostra o erro), uma página simples para o resto."""
    if path.startswith("/api/"):
        return JSONResponse({"error": message, "kind": kind}, status_code=status, headers=_NO_STORE)
    return _page(status, f"<p>{html.escape(message)}</p>")


class RemoteGuard:
    """Middleware HTTP (ASGI) que decide o que cada pedido pode fazer, conforme a
    porta por onde entrou. Cobre tudo: API, /static e rotas que não existem.

    Pela porta remota: Host e Origin conferidos, pareamento por cookie e só as
    rotas de jogo. Pela porta local: tudo como sempre, recusando apenas pedidos
    com Host ou Origin de fora (um site aberto no navegador tentando falar com o
    jogo, por exemplo)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        owner = scope.get("app")
        controller = getattr(owner.state, "remote", None) if owner is not None else None
        if scope["type"] != "http":
            if scope["type"] == "websocket" and controller is not None and controller.is_remote(scope):
                # A porta remota não oferece WebSocket; se um chegar, é recusado como
                # qualquer rota fora da lista.
                await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        remote = controller is not None and controller.is_remote(scope)
        scope[SCOPE_FLAG] = remote
        refusal = self._remote(controller, scope, headers) if remote else self._local(scope, headers)
        if refusal is not None:
            await refusal(scope, receive, send)
            return
        await self.app(scope, receive, send)

    @staticmethod
    def _host(headers) -> tuple[str, int | None] | None:
        hosts = headers.get("host", ())
        return split_host(hosts[0]) if len(hosts) == 1 else None

    def _local(self, scope, headers) -> Response | None:
        path = scope["path"]
        names = LOOPBACK_HOSTS
        server = scope.get("server")
        if server and server[0] == TEST_HOST:
            # Só nos testes (sem socket de verdade) "testserver" é esta máquina. Num
            # servidor real o nome não vale: alguém na rede poderia responder por ele.
            names = LOOPBACK_HOSTS | {TEST_HOST}
        host = self._host(headers)
        # Um site que aponta o próprio domínio para 127.0.0.1 chega aqui com outro Host.
        if host is None or host[0] not in names:
            return _deny(path, 400, "Endereço não permitido. Abra o jogo por http://127.0.0.1.", "host")
        if scope["method"].upper() not in SAFE_METHODS and "origin" in headers:
            origins = headers["origin"]
            origin = origin_parts(origins[0]) if len(origins) == 1 else None
            if origin is None or origin[1] not in names:
                return _deny(path, 403, "Pedido recusado: ele veio de outra página.", "origin")
        return None

    def _remote(self, controller: RemoteController, scope, headers) -> Response | None:
        method, path = scope["method"], scope["path"]
        host = self._host(headers)
        if host is None or not controller.host_allowed(*host):
            return _deny(path, 400, "Endereço não reconhecido. Abra o jogo pelo link mostrado no PC.", "host")
        if method.upper() not in SAFE_METHODS and "origin" in headers:
            origins = headers["origin"]
            origin = origin_parts(origins[0]) if len(origins) == 1 else None
            if origin is None or origin != ("http", host[0], host[1] or 80):
                return _deny(path, 403, "Pedido recusado: ele veio de outra página.", "origin")

        paired = controller.valid_token(_cookie(headers, COOKIE_NAME))
        if path == "/pair" and method == "GET":
            return self._pair(controller, scope, paired)
        if not paired:
            if path.startswith("/api/"):
                return JSONResponse(
                    {"error": "Este aparelho não está conectado. Abra o link ou leia o QR code mostrado no PC "
                              "(botão Remoto).", "kind": "pairing"},
                    status_code=401, headers=_NO_STORE)
            return _page(401, _NEEDS_PAIRING)
        if not remote_allowed(method, path):
            return JSONResponse({"error": "Esta função está disponível só no PC.", "kind": "local_only"},
                                status_code=403, headers=_NO_STORE)

        # O tamanho vem declarado (Content-Length) e o servidor não lê além dele; um
        # corpo sem tamanho declarado poderia crescer sem limite, então é recusado.
        if "transfer-encoding" in headers:
            return _deny(path, 411, "Pedido sem tamanho declarado.", "length_required")
        limit = MAX_IMPORT_BODY if path == IMPORT_PATH else MAX_BODY
        for declared in headers.get("content-length", ()):
            if not (declared.isascii() and declared.isdigit()):
                return _deny(path, 400, "Tamanho do pedido inválido.", "invalid")
            if int(declared) > limit:
                return _deny(path, 413, f"Arquivo grande demais para enviar pela rede (máximo de "
                                        f"{limit // (1024 * 1024)} MB).", "too_large")
        return None

    @staticmethod
    def _pair(controller: RemoteController, scope, paired: bool) -> Response:
        """Link de pareamento: confere o segredo, grava o cookie e manda para o jogo.
        O redirecionamento tira o segredo da barra de endereços."""
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        given = controller.valid_token((query.get("k") or [""])[0])
        if not given and not paired:
            return _page(403, _LINK_EXPIRED)
        response = RedirectResponse("/", status_code=303, headers={**_NO_STORE, "Referrer-Policy": "no-referrer"})
        if given:
            # Sem Secure: a rede local é HTTP puro. HttpOnly: a página não lê o segredo.
            response.headers.append(
                "set-cookie",
                f"{COOKIE_NAME}={controller.token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={COOKIE_MAX_AGE}",
            )
        return response
