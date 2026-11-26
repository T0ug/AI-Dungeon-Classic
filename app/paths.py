"""Pasta de dados do usuário, compartilhada entre o app instalado, o desktop.bat e o start.bat.

Guarda chaves de API (criptografadas), tradutores baixados, logs e, no app
instalado, as aventuras. AIDC_DATA_DIR troca o lugar (usado nos testes).
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "AI Dungeon Classic"


def user_data_dir() -> Path:
    override = os.environ.get("AIDC_DATA_DIR")
    base = Path(override) if override else Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base
