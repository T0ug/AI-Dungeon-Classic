"""AI Dungeon Classic em janela própria (pywebview + WebView2), sem navegador.

Sobe o servidor do jogo numa porta livre de 127.0.0.1, garante o Ollama
(o que já estiver aberto, o instalado no Windows ou o embutido) e abre a
janela. Ao fechar a janela, encerra o servidor e o Ollama que ele iniciou.

No app instalado, as aventuras ficam em %APPDATA%\\AI Dungeon Classic\\saves.
Rodando pelo código-fonte (desktop.bat), usa a mesma pasta saves/ do start.bat.
AIDC_SAVES_DIR troca a pasta nos dois casos.
"""

from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import time
from pathlib import Path

APP_NAME = "AI Dungeon Classic"
FROZEN = getattr(sys, "frozen", False)
# Pasta do executável (no app instalado, ali fica a pasta ollama/ embutida)
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent


def data_dir() -> Path:
    from app.paths import user_data_dir

    return user_data_dir()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def setup_logging(data: Path) -> Path:
    logs = data / "logs"
    logs.mkdir(exist_ok=True)
    log_file = logs / "app.log"
    logging.basicConfig(
        filename=log_file, level=logging.INFO, encoding="utf-8",
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # No executável sem console, stdout/stderr não existem.
    if sys.stdout is None or sys.stderr is None:
        stream = open(logs / "console.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream
    return logs


def show_fatal(message: str) -> None:
    logging.error(message)
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)
    else:
        print(message, file=sys.stderr)


def main() -> int:
    data = data_dir()
    logs = setup_logging(data)

    import uvicorn

    from app.config import AppConfig
    from app.ollama_manager import OllamaManager
    from app.server import create_app

    config = AppConfig.from_env()  # já respeita AIDC_SAVES_DIR
    if FROZEN and not os.environ.get("AIDC_SAVES_DIR"):
        config.saves_dir = data / "saves"  # a pasta do programa instalado não é gravável
    config.port = free_port()

    # Instalado: ollama\ ao lado do .exe. Pelo código-fonte: a cópia que o build.bat
    # guarda em build\ollama (assim funciona mesmo sem Ollama instalado no Windows).
    bundled = APP_DIR / "ollama" / "ollama.exe" if FROZEN else APP_DIR / "build" / "ollama" / "ollama.exe"
    manager = OllamaManager(config.ollama_url, bundled_exe=bundled, log_path=logs / "ollama.log")
    # Em paralelo: a janela abre logo e mostra "iniciando o Ollama…" se preciso.
    threading.Thread(target=manager.ensure_running, name="ollama", daemon=True).start()

    app = create_app(config, ollama_manager=manager)
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=config.port, log_config=None,
        loop="asyncio", http="h11", ws="none", lifespan="off",
    ))
    server_thread = threading.Thread(target=server.run, name="server", daemon=True)
    server_thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        if not server_thread.is_alive() or time.monotonic() > deadline:
            show_fatal(f"O servidor do jogo não iniciou. Veja {logs / 'app.log'}.")
            manager.stop()
            return 1
        time.sleep(0.05)
    logging.info("servidor em http://127.0.0.1:%s, saves em %s", config.port, config.saves_dir)

    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True  # exportar .txt/.json
    webview.create_window(
        APP_NAME, f"http://127.0.0.1:{config.port}/",
        width=1280, height=880, min_size=(760, 560), background_color="#0D0E0B",
        text_select=True,  # o pywebview bloqueia a seleção de texto por padrão
    )
    try:
        # private_mode=False guarda o localStorage (aventura aberta) entre sessões
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(data / "webview"))
    except Exception as exc:  # noqa: BLE001
        show_fatal(
            "Não foi possível abrir a janela (WebView2). Instale o Microsoft Edge WebView2 Runtime "
            f"ou rode start.bat para jogar no navegador.\n\n{exc}"
        )
        return 1
    finally:
        logging.info("janela fechada; encerrando")
        server.should_exit = True
        manager.stop()
        server_thread.join(timeout=5)
        logging.info("encerrado")
        logging.shutdown()
    # os._exit evita que alguma thread da janela (WebView2/.NET) segure o processo aberto
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
