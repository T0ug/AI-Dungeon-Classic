"""Garante que haja um servidor Ollama para o jogo.

Ordem de preferência:
1. um Ollama que já esteja respondendo (o app da bandeja, por exemplo);
2. o Ollama instalado no Windows (tem as bibliotecas de GPU completas);
3. o Ollama embutido no instalador do jogo (CPU + Vulkan).

Quando o próprio jogo inicia o Ollama, ele também o encerra ao sair.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

SYSTEM_OLLAMA = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"

MODE_LABELS = {
    "starting": "iniciando o Ollama…",
    "external": "Ollama que já estava aberto",
    "system": "Ollama instalado no Windows, iniciado pelo jogo",
    "bundled": "Ollama embutido no jogo",
    "missing": "Ollama não encontrado",
    "failed": "o Ollama não iniciou",
    "unknown": "Ollama gerenciado fora do jogo",
}


class OllamaManager:
    def __init__(self, base_url: str = "http://127.0.0.1:11434", bundled_exe: Path | None = None,
                 log_path: Path | None = None):
        self.base_url = base_url.rstrip("/")
        self.bundled_exe = Path(bundled_exe) if bundled_exe else None
        self.log_path = Path(log_path) if log_path else None
        self.process: subprocess.Popen | None = None
        self.mode = "unknown"
        self.exe: Path | None = None
        self.error: str | None = None
        self._lock = threading.Lock()

    # -- descoberta -----------------------------------------------------------

    def is_running(self) -> bool:
        try:
            return httpx.get(f"{self.base_url}/api/version", timeout=1.5).status_code == 200
        except httpx.HTTPError:
            return False

    def find_exe(self) -> tuple[Path | None, str]:
        """Devolve (executável, modo). Instalação do Windows antes do embutido."""
        override = os.environ.get("AIDC_OLLAMA_EXE")
        if override and Path(override).is_file():
            return Path(override), "system"
        bundled_ok = bool(self.bundled_exe and self.bundled_exe.is_file())
        if os.environ.get("AIDC_OLLAMA_PREFER") == "bundled" and bundled_ok:
            return self.bundled_exe, "bundled"  # para testar o embutido numa máquina que tem Ollama
        if SYSTEM_OLLAMA.is_file():
            return SYSTEM_OLLAMA, "system"
        on_path = shutil.which("ollama")
        if on_path:
            return Path(on_path), "system"
        if bundled_ok:
            return self.bundled_exe, "bundled"
        return None, "missing"

    # -- ciclo de vida --------------------------------------------------------

    def ensure_running(self, timeout: float = 40.0) -> str:
        with self._lock:
            if self.process and self.process.poll() is None:
                return self.mode
            self.mode, self.error = "starting", None
            if self.is_running():
                self.mode = "external"
                return self.mode
            exe, mode = self.find_exe()
            if exe is None:
                self.mode = "missing"
                self.error = ("O Ollama não está rodando e não foi encontrado. Instale o Ollama "
                              "(ollama.com) ou use o instalador do jogo, que traz um embutido.")
                return self.mode
            self.exe = exe
            env = os.environ.copy()
            env["OLLAMA_HOST"] = urlparse(self.base_url).netloc or "127.0.0.1:11434"
            log = subprocess.DEVNULL
            if self.log_path:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                log = open(self.log_path, "ab")  # noqa: SIM115 - fica aberto enquanto o processo vive
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            try:
                self.process = subprocess.Popen(
                    [str(exe), "serve"], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    creationflags=flags,
                )
            except OSError as exc:
                self.mode, self.error = "failed", f"Não foi possível iniciar {exe}: {exc}"
                return self.mode

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    self.mode = "failed"
                    self.error = f"O Ollama encerrou ao iniciar (código {self.process.returncode})."
                    if self.log_path:
                        self.error += f" Veja {self.log_path}."
                    self.process = None
                    return self.mode
                if self.is_running():
                    self.mode = mode
                    return self.mode
                time.sleep(0.3)
            self.mode, self.error = "failed", f"O Ollama não respondeu em {int(timeout)} segundos."
            return self.mode

    def stop(self) -> None:
        """Encerra o Ollama só se foi o jogo que o iniciou."""
        process, self.process = self.process, None
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()

    def info(self) -> dict:
        return {
            "mode": self.mode,
            "label": MODE_LABELS.get(self.mode, self.mode),
            "exe": str(self.exe) if self.exe else None,
            "managed": bool(self.process and self.process.poll() is None),
            "error": self.error,
            "log": str(self.log_path) if self.log_path else None,
        }
