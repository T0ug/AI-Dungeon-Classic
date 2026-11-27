"""Salvamento das aventuras em JSON, um arquivo por aventura."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .story import Story

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
TRASH_DIR = ".apagadas"
# Conversa do assistente de aventura: um arquivo ao lado do save, não dentro dele.
# O narrador lê a aventura no começo da geração e grava no fim; se a conversa
# estivesse no mesmo arquivo, a resposta do assistente esperaria a narração
# terminar ou seria apagada pela gravação do narrador (docs/plano-assistente.md).
ASSISTANT_DIR = "assistente"
DRAFTS_DIR = "rascunhos"  # conversas de criação, antes de a aventura existir
# Esperas entre as tentativas quando o arquivo está ocupado (ver _when_free).
BUSY_DELAYS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 0.5)


class StoryNotFound(LookupError):
    pass


def _when_free(operation):
    """Roda uma operação de arquivo, insistindo enquanto o Windows a recusar.

    No Windows, trocar (os.replace) ou abrir um arquivo que alguém está lendo
    ou trocando naquele instante dá PermissionError. Dentro do jogo as leituras
    e as trocas já não se cruzam (StorageManager._io), mas outro programa
    (antivírus, backup, uma segunda cópia do jogo) pode estar com o arquivo
    aberto. A recusa dura milissegundos, então basta tentar de novo: um turno
    recém-gerado nunca se perde porque alguém estava lendo.
    """
    for delay in BUSY_DELAYS:
        try:
            return operation()
        except PermissionError:
            time.sleep(delay)
    return operation()  # última tentativa: se ainda falhar, o erro sobe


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
        # Com dois aparelhos na mesma aventura, um lê o save (fora da trava de
        # geração) enquanto o outro grava o turno recém-gerado. No Windows, trocar
        # um arquivo que outra thread tem aberto falha; por isso ler e trocar nunca
        # acontecem ao mesmo tempo neste processo. A trava cobre só o acesso ao
        # disco, que dura milissegundos (o JSON é interpretado fora dela).
        self._io = threading.Lock()

    def _path(self, story_id: str) -> Path:
        if not _ID_RE.match(story_id or ""):
            raise StoryNotFound(f"ID de aventura inválido: {story_id!r}")
        return self.root / f"{story_id}.json"

    def _read_text(self, path: Path) -> str:
        with self._io:
            return path.read_text(encoding="utf-8")

    def _read_json(self, path: Path) -> Any:
        """Lê o arquivo inteiro e só depois interpreta: ele fica aberto o mínimo possível."""
        return json.loads(_when_free(lambda: self._read_text(path)))

    def _replace(self, source: Path | str, target: Path) -> None:
        with self._io:
            os.replace(source, target)

    def _write_json(self, path: Path, data: Any) -> Path:
        """Grava num arquivo temporário e troca no fim, para nunca deixar um arquivo pela metade."""
        text = json.dumps(data, ensure_ascii=False, indent=2)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            _when_free(lambda: self._replace(tmp, path))
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return path

    def save(self, story: Story) -> Path:
        return self._write_json(self._path(story.id), story.to_dict())

    # -- conversa do assistente ------------------------------------------------

    def _assistant_path(self, story_id: str) -> Path:
        return self.root / ASSISTANT_DIR / self._path(story_id).name  # _path confere o id

    def _draft_path(self, draft_id: str) -> Path:
        if not _ID_RE.match(draft_id or ""):
            raise StoryNotFound(f"Rascunho inválido: {draft_id!r}")
        return self.root / ASSISTANT_DIR / DRAFTS_DIR / f"{draft_id}.json"

    def _load_optional(self, path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            data = self._read_json(path)
        except (FileNotFoundError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def load_assistant(self, story_id: str) -> dict[str, Any] | None:
        """Conversa do assistente desta aventura (None: nunca houve)."""
        return self._load_optional(self._assistant_path(story_id))

    def save_assistant(self, story_id: str, data: dict[str, Any]) -> None:
        self._write_json(self._assistant_path(story_id), data)

    def load_draft(self, draft_id: str) -> dict[str, Any] | None:
        return self._load_optional(self._draft_path(draft_id))

    def save_draft(self, draft_id: str, data: dict[str, Any]) -> None:
        self._write_json(self._draft_path(draft_id), data)

    def delete_draft(self, draft_id: str) -> None:
        path = self._draft_path(draft_id)
        with self._io:
            path.unlink(missing_ok=True)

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
        try:
            return Story.from_dict(self._read_json(path))
        except FileNotFoundError:  # apagada (por outro aparelho) entre a conferência e a leitura
            raise StoryNotFound(f"Aventura não encontrada: {story_id}") from None

    def delete(self, story_id: str) -> str:
        """Tira a aventura da lista sem apagá-la de vez.

        Vai para a Lixeira do Windows; se não der, para saves/.apagadas.
        Devolve onde ela foi parar.
        """
        path = self._path(story_id)
        if not path.exists():
            raise StoryNotFound(f"Aventura não encontrada: {story_id}")
        if self.recycle:
            with self._io:  # ninguém deste processo lê o arquivo enquanto ele vai para a Lixeira
                recycled = send_to_recycle_bin(path)
            if recycled:
                self._discard_assistant(story_id)
                return "Lixeira do Windows"
        trash = self.root / TRASH_DIR
        trash.mkdir(exist_ok=True)
        stamp = time.strftime('%Y%m%d-%H%M%S')
        _when_free(lambda: self._replace(path, trash / f"{story_id}-{stamp}.json"))
        self._discard_assistant(story_id, trash, stamp)
        return str(trash)

    def _discard_assistant(self, story_id: str, trash: Path | None = None, stamp: str = "") -> None:
        """A conversa do assistente vai junto com a aventura (para o mesmo lugar)."""
        path = self._assistant_path(story_id)
        if not path.exists():
            return
        if trash is None:
            with self._io:
                if send_to_recycle_bin(path):
                    return
            trash = self.root / TRASH_DIR
            trash.mkdir(exist_ok=True)
            stamp = stamp or time.strftime('%Y%m%d-%H%M%S')
        _when_free(lambda: self._replace(path, trash / f"{story_id}-{stamp}-assistente.json"))

    def list(self) -> list[dict[str, Any]]:
        items = []
        for path in self.root.glob("*.json"):
            try:
                # Um save ocupado por um instante não some da lista (nem faz a "mais
                # recente" virar outra): a leitura insiste antes de desistir.
                data = self._read_json(path)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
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
