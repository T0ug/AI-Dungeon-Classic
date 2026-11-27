"""Segundo plano do app de janela: fechar com o modo remoto ligado esconde a
janela e deixa o jogo na bandeja; uma segunda cópia só mostra a primeira."""

from __future__ import annotations

import sys
import threading
import uuid
from pathlib import Path

import pytest

from app.background import FIRST_HINT, Background, SingleInstance, Tray, remote_line

ROOT = Path(__file__).resolve().parent.parent


class FakeWindow:
    def __init__(self):
        self.calls: list[str] = []

    def hide(self):
        self.calls.append("hide")

    def show(self):
        self.calls.append("show")

    def restore(self):
        self.calls.append("restore")

    def destroy(self):
        self.calls.append("destroy")


class FakeRemote:
    def __init__(self, running=True, urls=("http://192.168.0.10:8765",), port=8765):
        self.running = running
        self.port = port
        self._urls = list(urls)

    def status(self):
        return {"urls": self._urls if self.running else []}


class FakeTray:
    def __init__(self):
        self.calls: list[tuple] = []

    def show(self, hint=None):
        self.calls.append(("show", hint))

    def hide(self):
        self.calls.append(("hide",))

    def stop(self):
        self.calls.append(("stop",))


# -- o que o X da janela faz -------------------------------------------------------------


def test_without_remote_mode_the_close_button_still_closes_the_game():
    window, tray = FakeWindow(), FakeTray()
    background = Background(window, FakeRemote(running=False), tray=tray)
    assert background.on_closing() is True
    assert window.calls == [] and tray.calls == [] and not background.hidden
    assert Background(window, None, tray=tray).on_closing() is True  # app sem modo remoto


def test_with_remote_mode_on_the_close_button_hides_the_window_to_the_tray():
    window, tray = FakeWindow(), FakeTray()
    background = Background(window, FakeRemote(), tray=tray)
    assert background.on_closing() is False  # o fechamento é cancelado
    assert window.calls == ["hide"] and background.hidden
    assert tray.calls == [("show", FIRST_HINT)]  # o aviso explica na primeira vez
    background.open()
    assert window.calls == ["hide", "show", "restore"] and not background.hidden
    assert tray.calls[-1] == ("hide",)
    assert background.on_closing() is False
    assert tray.calls[-1] == ("show", None)  # da segunda vez em diante, sem aviso


def test_quit_from_the_tray_really_closes():
    window, tray = FakeWindow(), FakeTray()
    background = Background(window, FakeRemote(), tray=tray)
    background.on_closing()
    background.quit()
    assert window.calls == ["hide", "destroy"] and background.quitting.is_set()
    # o destroy dispara o closing de novo: agora ele deixa fechar
    assert background.on_closing() is True
    background.open()  # um "abrir" atrasado (segunda cópia) não ressuscita a janela
    assert window.calls == ["hide", "destroy"]


def test_tray_menu_shows_where_the_phone_connects():
    assert remote_line(FakeRemote()) == "Modo remoto: http://192.168.0.10:8765"
    assert remote_line(FakeRemote(urls=())) == "Modo remoto ligado na porta 8765"
    assert remote_line(FakeRemote(running=False)) is None and remote_line(None) is None
    tray = Tray(Path("icon.png"), lambda: None, lambda: None, status=lambda: remote_line(FakeRemote()))
    assert tray.menu_entries() == [("Abrir o jogo", "open"), ("Modo remoto: http://192.168.0.10:8765", None),
                                   ("Sair", "quit")]
    assert Tray(Path("icon.png"), lambda: None, lambda: None).menu_entries() == [("Abrir o jogo", "open"),
                                                                                 ("Sair", "quit")]


class FakeIcon:
    """Faz o papel do pystray.Icon: run() fica preso até stop(), como o de verdade."""

    def __init__(self, tray):
        self.visible = False
        self.title = ""
        self.notes: list[str] = []
        self._stop = threading.Event()

    def run(self, setup=None):
        if setup:
            setup(self)
        self._stop.wait(10)

    def notify(self, text, title):
        self.notes.append(text)

    def stop(self):
        self._stop.set()


def test_tray_icon_appears_only_while_hidden_and_stops_with_the_game():
    made = []

    def factory(tray):
        icon = FakeIcon(tray)
        made.append(icon)
        return icon

    tray = Tray(Path("icon.png"), lambda: None, lambda: None, status=lambda: "Modo remoto: http://x", icon_factory=factory)
    tray.hide()  # antes de existir: nada acontece
    tray.show(hint="primeira vez")
    icon = made[0]
    assert icon.visible and icon.notes == ["primeira vez"]
    assert icon.title == "AI Dungeon Classic — Modo remoto: http://x"
    tray.hide()
    assert not icon.visible
    tray.show()
    assert icon.visible and icon.notes == ["primeira vez"] and len(made) == 1  # o mesmo ícone, sem outro aviso
    tray.stop()
    tray._thread.join(5)
    assert not tray._thread.is_alive()


def test_a_broken_tray_does_not_take_the_game_down():
    def factory(tray):
        raise OSError("sem bandeja")

    tray = Tray(Path("icon.png"), lambda: None, lambda: None, icon_factory=factory)
    tray.show(hint="x")  # não levanta erro nem trava
    tray.hide()
    tray.stop()


# -- uma cópia por vez -------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="mutex e evento com nome são do Windows")
def test_a_second_copy_shows_the_first_one_and_gives_up():
    key = f"teste-{uuid.uuid4()}"
    first = SingleInstance(key)
    assert first.acquire() is True
    shown = threading.Event()
    first.listen(shown.set)
    second = SingleInstance(key)
    assert second.acquire() is False  # já existe: a primeira é avisada
    assert shown.wait(5)
    other = SingleInstance(f"outra-{uuid.uuid4()}")
    assert other.acquire() is True  # outra pasta de saves: outro jogo
    other.close()
    first.close()
    again = SingleInstance(key)
    assert again.acquire() is True  # a primeira fechou: abre normalmente
    again.close()


def test_instance_name_depends_on_the_saves_folder(tmp_path):
    a = SingleInstance.for_saves(tmp_path / "saves")
    b = SingleInstance.for_saves(tmp_path / "saves")
    c = SingleInstance.for_saves(tmp_path / "outra")
    assert a.name == b.name != c.name and a.name.startswith("AIDungeonClassic-")


# -- ligação no desktop.py e no empacotamento ------------------------------------------------


def test_desktop_app_wires_the_background_mode():
    source = (ROOT / "desktop.py").read_text(encoding="utf-8")
    acquire = source.index("if not instance.acquire():")
    assert acquire < source.index("config.port = free_port()")  # antes de subir servidor e Ollama
    assert acquire < source.index("manager = OllamaManager(")
    assert "window.events.closing += background.on_closing" in source
    assert "instance.listen(background.open)" in source
    finally_block = source[source.index("    finally:\n        logging.info(\"janela fechada"):]
    assert "background.tray.stop()" in finally_block and "instance.close()" in finally_block


def test_tray_dependencies_are_installed_and_packaged():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "pystray" in requirements and "pillow" in requirements.lower()
    spec = (ROOT / "packaging" / "aidungeon.spec").read_text(encoding="utf-8")
    assert '"pystray._win32"' in spec and '"PIL.Image"' in spec
    excludes = spec[spec.index("excludes="):].split("\n", 1)[0]
    assert '"PIL"' not in excludes
    assert (ROOT / "assets" / "icon.png").is_file()
