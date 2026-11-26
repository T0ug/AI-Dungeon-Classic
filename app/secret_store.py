"""Chaves de API guardadas no disco, criptografadas para o usuário do Windows.

No Windows usa o DPAPI (CryptProtectData): o arquivo só pode ser lido pela
mesma conta de usuário nesta máquina. Fora do Windows, guarda em base64 (sem
proteção real) e avisa no rótulo.
"""

from __future__ import annotations

import base64
import sys

PREFIX_DPAPI = "dpapi:"
PREFIX_PLAIN = "b64:"


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _ENTROPY = b"AI Dungeon Classic"

    def _blob(data: bytes) -> _Blob:
        buffer = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))

    def _protect(data: bytes) -> bytes:
        out = _Blob()
        if not _crypt32.CryptProtectData(ctypes.byref(_blob(data)), None, ctypes.byref(_blob(_ENTROPY)),
                                         None, None, 0x01, ctypes.byref(out)):
            raise OSError("CryptProtectData falhou")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(out.pbData)

    def _unprotect(data: bytes) -> bytes:
        out = _Blob()
        if not _crypt32.CryptUnprotectData(ctypes.byref(_blob(data)), None, ctypes.byref(_blob(_ENTROPY)),
                                           None, None, 0x01, ctypes.byref(out)):
            raise OSError("CryptUnprotectData falhou (a chave foi salva por outro usuário ou outra máquina?)")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(out.pbData)

    PROTECTED = True
else:  # pragma: no cover - o projeto roda no Windows
    def _protect(data: bytes) -> bytes:
        return data

    def _unprotect(data: bytes) -> bytes:
        return data

    PROTECTED = False


def encrypt(secret: str) -> str:
    if not secret:
        return ""
    raw = secret.encode("utf-8")
    if PROTECTED:
        return PREFIX_DPAPI + base64.b64encode(_protect(raw)).decode("ascii")
    return PREFIX_PLAIN + base64.b64encode(raw).decode("ascii")


def decrypt(stored: str) -> str:
    if not stored:
        return ""
    if stored.startswith(PREFIX_DPAPI):
        return _unprotect(base64.b64decode(stored[len(PREFIX_DPAPI):])).decode("utf-8")
    if stored.startswith(PREFIX_PLAIN):
        return base64.b64decode(stored[len(PREFIX_PLAIN):]).decode("utf-8")
    return stored


def hint(secret: str) -> str:
    """Mostra só o começo e o fim: sk-…a1b2."""
    if not secret:
        return ""
    if len(secret) <= 8:
        return "•" * len(secret)
    return f"{secret[:3]}…{secret[-4:]}"
