"""Segundo plano do app de janela (desktop.py): o jogo continua rodando na
bandeja do Windows depois que a janela some, para quem joga pelo celular.

Com o modo remoto ligado, fechar a janela só a esconde: o servidor, o Ollama e
a porta da rede local continuam no ar, e um ícone aparece na bandeja (perto do
relógio) com "Abrir o jogo" e "Sair". Com o modo remoto desligado, fechar
continua fechando o jogo, como sempre.

Como o jogo some da tela, é natural abrir o atalho de novo. Para não subir uma
segunda cópia (com outra porta e outra janela), SingleInstance faz a segunda
avisar a primeira, que mostra a janela dela, e sair.
"""

from __future__ import annotations

import hashlib
import logging
import sys
import threading
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

APP_NAME = "AI Dungeon Classic"
FIRST_HINT = ("O jogo continua rodando aqui para o modo remoto. Clique no ícone para abrir a "
              "janela; Sair, no menu do ícone, fecha o jogo de vez.")


# -- uma cópia por vez -----------------------------------------------------------------


class SingleInstance:
    """Uma cópia do app de janela por pasta de saves, para o usuário do Windows.

    A primeira cópia cria um mutex e um evento com nome. A segunda encontra o
    mutex, sinaliza o evento (a primeira mostra a janela) e desiste de abrir.
    Fora do Windows não faz nada (o projeto roda no Windows)."""

    ERROR_ALREADY_EXISTS = 183
    WAIT_OBJECT_0 = 0
    INFINITE = 0xFFFFFFFF

    def __init__(self, key: str):
        # O nome vem da pasta de saves: o jogo instalado e o do código-fonte (que
        # usam pastas diferentes) não se confundem; duas cópias do mesmo, sim.
        digest = hashlib.sha256(key.lower().encode("utf-8")).hexdigest()[:16]
        self.name = f"AIDungeonClassic-{digest}"
        self._mutex = None
        self._event = None
        self._closed = False
        self._k32 = None

    @staticmethod
    def for_saves(saves_dir: Path) -> "SingleInstance":
        return SingleInstance(str(Path(saves_dir).resolve()))

    def _kernel32(self):
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        k32.CreateEventW.restype = wintypes.HANDLE
        k32.SetEvent.argtypes = (wintypes.HANDLE,)
        k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        return k32, ctypes

    def acquire(self) -> bool:
        """True: esta é a primeira cópia. False: já há uma aberta, que foi avisada."""
        if sys.platform != "win32":
            return True
        k32, ctypes = self._kernel32()
        self._k32 = k32
        # O evento primeiro: quando a segunda cópia o sinaliza, ele já existe.
        self._event = k32.CreateEventW(None, False, False, f"Local\\{self.name}.show")
        self._mutex = k32.CreateMutexW(None, False, f"Local\\{self.name}.instance")
        already = ctypes.get_last_error() == self.ERROR_ALREADY_EXISTS
        if not self._mutex or not self._event:
            log.warning("não foi possível conferir se o jogo já está aberto")
            return True  # sem a conferência, abre como sempre abriu
        if already:
            k32.SetEvent(self._event)
            self.close()
            return False
        return True

    def listen(self, on_show: Callable[[], None]) -> None:
        """Na primeira cópia: chama on_show sempre que outra tentar abrir."""
        if sys.platform != "win32" or not self._event:
            return

        def wait():
            while True:
                result = self._k32.WaitForSingleObject(self._event, self.INFINITE)
                if self._closed or result != self.WAIT_OBJECT_0:
                    return
                try:
                    on_show()
                except Exception:  # noqa: BLE001 - uma falha ao mostrar não derruba o jogo
                    log.exception("não foi possível mostrar a janela")

        threading.Thread(target=wait, name="single-instance", daemon=True).start()

    def close(self) -> None:
        if self._closed or self._k32 is None:
            return
        self._closed = True
        if self._event:
            self._k32.SetEvent(self._event)  # solta a espera de listen()
            self._k32.CloseHandle(self._event)
        if self._mutex:
            self._k32.CloseHandle(self._mutex)


# -- ícone na bandeja --------------------------------------------------------------------


class Tray:
    """Ícone na bandeja, visível só enquanto a janela está escondida.

    O pystray cria a janela oculta do ícone na thread que constrói o Icon e
    precisa do laço de mensagens nessa mesma thread: tudo acontece em
    _run, numa thread própria, iniciada na primeira vez que o ícone aparece."""

    def __init__(self, image_path: Path, on_open: Callable[[], None], on_quit: Callable[[], None],
                 status: Callable[[], str | None] = lambda: None, icon_factory=None):
        self.image_path = Path(image_path)
        self.on_open = on_open
        self.on_quit = on_quit
        self.status = status
        self._factory = icon_factory  # testes: um Icon de mentira
        self._icon = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def menu_entries(self) -> list[tuple[str, str | None]]:
        """(texto, ação) na ordem do menu; ação None = linha só informativa."""
        entries: list[tuple[str, str | None]] = [("Abrir o jogo", "open")]
        line = self.status()
        if line:
            entries.append((line, None))
        entries.append(("Sair", "quit"))
        return entries

    def _menu(self, pystray):
        items = []
        for text, action in self.menu_entries():
            if action == "open":
                items.append(pystray.MenuItem(text, lambda icon, item: self.on_open(), default=True))
            elif action == "quit":
                items.append(pystray.Menu.SEPARATOR)
                items.append(pystray.MenuItem(text, lambda icon, item: self.on_quit()))
            else:
                items.append(pystray.MenuItem(text, None, enabled=False))
        return pystray.Menu(*items)

    def _make_icon(self):
        if self._factory is not None:
            return self._factory(self)
        import pystray
        from PIL import Image

        image = Image.open(self.image_path)
        return pystray.Icon("aidungeon-classic", image, APP_NAME, self._menu(pystray))

    def _title(self) -> str:
        line = self.status()
        # A dica do Windows corta em 127 caracteres.
        return (f"{APP_NAME} — {line}" if line else APP_NAME)[:127]

    def show(self, hint: str | None = None) -> None:
        """Mostra o ícone; hint vira um aviso do Windows ao lado dele."""
        with self._lock:
            if self._thread is None:
                ready = threading.Event()
                self._thread = threading.Thread(target=self._run, args=(ready, hint), name="tray", daemon=True)
                self._thread.start()
                ready.wait(5)
                return
            icon = self._icon
        if icon is None:
            return
        self._refresh(icon)
        icon.visible = True
        if hint:
            self._notify(icon, hint)

    def _run(self, ready: threading.Event, hint: str | None) -> None:
        try:
            icon = self._make_icon()
        except Exception:  # noqa: BLE001 - sem ícone, a janela ainda abre pelo atalho
            log.exception("não foi possível criar o ícone da bandeja")
            ready.set()
            return
        self._icon = icon

        def setup(icon):
            self._refresh(icon)
            icon.visible = True
            ready.set()
            if hint:
                self._notify(icon, hint)

        try:
            icon.run(setup=setup)
        except Exception:  # noqa: BLE001
            log.exception("o ícone da bandeja parou")
        finally:
            ready.set()

    def _refresh(self, icon) -> None:
        """Menu e dica com o estado de agora (o endereço do modo remoto pode mudar)."""
        try:
            icon.title = self._title()
            if self._factory is None:
                import pystray

                icon.menu = self._menu(pystray)
        except Exception:  # noqa: BLE001
            log.exception("não foi possível atualizar o ícone da bandeja")

    @staticmethod
    def _notify(icon, text: str) -> None:
        try:
            icon.notify(text, APP_NAME)
        except Exception:  # noqa: BLE001 - o aviso é um extra
            log.warning("não foi possível mostrar o aviso da bandeja", exc_info=True)

    def hide(self) -> None:
        icon = self._icon
        if icon is not None:
            try:
                icon.visible = False
            except Exception:  # noqa: BLE001
                log.exception("não foi possível esconder o ícone da bandeja")

    def stop(self) -> None:
        icon = self._icon
        if icon is not None:
            try:
                icon.stop()
            except Exception:  # noqa: BLE001
                log.exception("não foi possível encerrar o ícone da bandeja")


# -- o que o X da janela faz ----------------------------------------------------------------


def remote_line(remote) -> str | None:
    """Linha do menu da bandeja: por onde o celular entra."""
    if remote is None or not remote.running:
        return None
    urls = remote.status().get("urls") or []
    return f"Modo remoto: {urls[0]}" if urls else f"Modo remoto ligado na porta {remote.port}"


class Background:
    """Liga a janela, o modo remoto e o ícone da bandeja.

    window: a janela do pywebview (hide, show, restore, destroy).
    remote: o RemoteController (running diz se a porta da rede está aberta)."""

    def __init__(self, window, remote, tray: Tray | None = None, image_path: Path | None = None):
        self.window = window
        self.remote = remote
        self.quitting = threading.Event()
        self.hidden = False
        self._hinted = False
        self.tray = tray or Tray(image_path or Path("icon.png"), self.open, self.quit, lambda: remote_line(remote))

    def on_closing(self) -> bool:
        """Evento closing do pywebview: False cancela o fechamento."""
        if self.quitting.is_set():
            return True
        if self.remote is None or not self.remote.running:
            return True  # sem modo remoto, o X fecha o jogo, como sempre
        self.window.hide()
        self.hidden = True
        # O aviso explica o que aconteceu só na primeira vez de cada sessão.
        self.tray.show(hint=None if self._hinted else FIRST_HINT)
        self._hinted = True
        log.info("janela escondida; o jogo continua na bandeja para o modo remoto")
        return False

    def open(self) -> None:
        """Ícone da bandeja, ou uma segunda tentativa de abrir o jogo: mostra a janela."""
        if self.quitting.is_set():
            return
        self.tray.hide()
        self.hidden = False
        self.window.show()
        try:
            self.window.restore()  # se estava minimizada
        except Exception:  # noqa: BLE001 - nem toda janela tem restore
            pass

    def quit(self) -> None:
        """Sair (menu da bandeja): fecha a janela de verdade; desktop.py encerra o resto."""
        self.quitting.set()
        self.tray.hide()
        self.window.destroy()
