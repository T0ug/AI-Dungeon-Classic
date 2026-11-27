"""Inicia o AI Dungeon Classic no navegador, em http://127.0.0.1:8000.

Antes de subir o servidor, verifica o Ollama. Se ele estiver fechado e houver
um instalado no Windows, inicia-o (e o encerra ao sair).
Opções: --port 8000, --no-browser, --check (só verifica e sai).
Para jogar em janela própria, sem navegador, use desktop.bat.
O botão Remoto da página liga um segundo servidor para a rede local
(app/remote.py); o navegador deste PC continua em 127.0.0.1.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import webbrowser

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

from app.backends import OllamaClient  # noqa: E402
from app.config import PROJECT_ROOT, AppConfig  # noqa: E402
from app.ollama_manager import OllamaManager  # noqa: E402
from app.tokenizer import get_tokenizer  # noqa: E402


def check(config: AppConfig, manager: OllamaManager | None = None) -> bool:
    print(f"Ollama em {config.ollama_url}, modelo '{config.model}'")
    if manager is not None:
        was_running = manager.is_running()
        if not was_running:
            print("  [..] Ollama fechado; tentando iniciar...")
        mode = manager.ensure_running()  # com o Ollama já aberto, só registra "external"
        if mode in ("system", "bundled"):
            print(f"  [ok] {manager.info()['label']} ({manager.exe})")
        elif manager.error:
            print(f"  [!!] {manager.error}")
    status = OllamaClient(config.ollama_url).status(config.model)
    if not status.reachable:
        print("  [!!] Ollama não respondeu. Abra o aplicativo do Ollama ou rode: ollama serve")
        return False
    print(f"  [ok] Ollama {status.version or ''} respondendo")
    if not status.model_available:
        print(f"  [!!] Modelo '{config.model}' não encontrado. Instalados: {', '.join(status.models) or 'nenhum'}")
        print("       Baixe pelo botão Modelos do jogo ou defina AIDC_MODEL com outro nome.")
        return False
    print(f"  [ok] Modelo '{config.model}' instalado")
    tokenizer = get_tokenizer("gpt2")
    if tokenizer.exact:
        print(f"  [ok] Tokenizer {tokenizer.name}")
    else:
        print("  [!!] Tokenizer GPT-2 indisponível; usando contagem aproximada. Rode setup.bat com internet uma vez.")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="AI Dungeon Classic")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--check", action="store_true", help="só verifica o Ollama e sai")
    args = parser.parse_args()

    if args.port:
        os.environ["AIDC_PORT"] = str(args.port)
    config = AppConfig.from_env()

    if args.check:
        return 0 if check(config) else 1

    manager = OllamaManager(
        config.ollama_url,
        bundled_exe=PROJECT_ROOT / "build" / "ollama" / "ollama.exe",  # cópia feita pelo build.bat
        log_path=PROJECT_ROOT / ".cache" / "ollama.log",
    )
    if not check(config, manager):
        print("\nO jogo vai abrir mesmo assim; o indicador no topo da página mostra quando o Ollama ficar disponível.")

    import uvicorn

    from app.paths import user_data_dir
    from app.remote import RemoteController
    from app.server import create_app

    # Modo remoto (botão Remoto): um segundo servidor para a rede local, ligado e
    # desligado pela página. remote.json fica na mesma pasta do providers.json.
    remote = RemoteController((config.data_dir or user_data_dir()) / "remote.json", reserved_ports=(config.port,))
    app = create_app(config, ollama_manager=manager, remote=remote)

    # O navegador deste PC abre sempre em 127.0.0.1, com ou sem modo remoto.
    url = f"http://{config.host}:{config.port}"
    print(f"\nAI Dungeon Classic em {url}  (Ctrl+C para sair)")
    if remote.start_if_enabled():
        links = remote.status()["urls"]
        print(f"Modo remoto ligado: {', '.join(links) if links else 'nenhuma rede local encontrada'}"
              "  (o link de pareamento aparece no botão Remoto)")
    elif remote.enabled and remote.error:
        print(f"  [!!] {remote.error}")
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    try:
        uvicorn.run(app, host=config.host, port=config.port, log_level="warning")
    finally:
        remote.stop()  # fecha a porta da rede local; a escolha ligado/desligado fica salva
        manager.stop()  # só encerra se foi o jogo que iniciou
    return 0


if __name__ == "__main__":
    sys.exit(main())
