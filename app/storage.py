"""Salvamento das aventuras em JSON, um arquivo por aventura."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .story import Story

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
TRASH_DIR = ".apagadas"


class StoryNotFound(LookupError):
    pass


def send_to_recycle_bin(path: Path) -> bool:
    """Manda o arquivo para a Lixeira do Windows (dá para restaurar de lá).

    Devolve False se não conseguiu (fora do Windows, por exemplo).
    """
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 0x0003
    FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 0x0004, 0x0010, 0x0040, 0x0400
    op = SHFILEOPSTRUCTW(
        None, FO_DELETE, str(Path(path).resolve()) + "\0", None,  # a lista termina com \0\0
        FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI, False, None, None,
    )
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return result == 0 and not op.fAnyOperationsAborted and not Path(path).exists()


class StorageManager:
    def __init__(self, root: Path, recycle: bool = True):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        # recycle=False (testes) move para saves/.apagadas em vez de usar a Lixeira
        self.recycle = recycle

    def _path(self, story_id: str) -> Path:
        if not _ID_RE.match(story_id or ""):
            raise StoryNotFound(f"ID de aventura inválido: {story_id!r}")
        return self.root / f"{story_id}.json"

    def save(self, story: Story) -> Path:
        """Grava num arquivo temporário e troca no fim, para nunca deixar um save pela metade."""
        path = self._path(story.id)
        data = json.dumps(story.to_dict(), ensure_ascii=False, indent=2)
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=f".{story.id}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(data)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return path

    def exists(self, story_id: str) -> bool:
        """A aventura existe? Não abre o arquivo (seguro fora da trava de geração)."""
        try:
            return self._path(story_id).exists()
        except StoryNotFound:
            return False

    def load(self, story_id: str) -> Story:
        path = self._path(story_id)
        if not path.exists():
            raise StoryNotFound(f"Aventura não encontrada: {story_id}")
        with path.open(encoding="utf-8") as fh:
            return Story.from_dict(json.load(fh))

    def delete(self, story_id: str) -> str:
        """Tira a aventura da lista sem apagá-la de vez.

        Vai para a Lixeira do Windows; se não der, para saves/.apagadas.
        Devolve onde ela foi parar.
        """
        path = self._path(story_id)
        if not path.exists():
            raise StoryNotFound(f"Aventura não encontrada: {story_id}")
        if self.recycle and send_to_recycle_bin(path):
            return "Lixeira do Windows"
        trash = self.root / TRASH_DIR
        trash.mkdir(exist_ok=True)
        os.replace(path, trash / f"{story_id}-{time.strftime('%Y%m%d-%H%M%S')}.json")
        return str(trash)

    def list(self) -> list[dict[str, Any]]:
        items = []
        for path in self.root.glob("*.json"):
            try:
                with path.open(encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            items.append(
                {
                    "id": data.get("id"),
                    "title": data.get("title"),
                    "model": data.get("model"),
                    "turns": len(data.get("turns", [])),
                    "created_at": data.get("created_at"),
                    "updated_at": data.get("updated_at"),
                }
            )
        items.sort(key=lambda d: d.get("updated_at") or "", reverse=True)
        return items

    def latest(self) -> Story | None:
        items = self.list()
        return self.load(items[0]["id"]) if items else None
