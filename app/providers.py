"""Configuração dos provedores (endereços e chaves de API), salva em providers.json.

As chaves ficam criptografadas (secret_store) e nunca saem do servidor: a
interface só recebe "tem chave" e uma dica como "sk-…a1b2". Se não houver chave
salva, vale a variável de ambiente (OPENAI_API_KEY, ANTHROPIC_API_KEY...).
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from . import secret_store


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    label: str
    default_url: str
    needs_key: bool
    env_key: str | None
    help: str


PROVIDERS: dict[str, ProviderInfo] = {
    "openai": ProviderInfo(
        "openai", "OpenAI", "https://api.openai.com/v1", True, "OPENAI_API_KEY",
        "Chave em platform.openai.com → API keys. Cobrança por uso.",
    ),
    "anthropic": ProviderInfo(
        "anthropic", "Claude (Anthropic)", "https://api.anthropic.com", True, "ANTHROPIC_API_KEY",
        "Chave em console.anthropic.com → API Keys. Cobrança por uso.",
    ),
    "9router": ProviderInfo(
        "9router", "9router", "http://localhost:20128/v1", False, "NINEROUTER_API_KEY",
        "Roteador local (npm i -g 9router). A chave é criada no painel em localhost:20128/dashboard.",
    ),
    "openai_compat": ProviderInfo(
        "openai_compat", "/v1/completions (llama.cpp, KoboldCpp, LM Studio)", "http://127.0.0.1:8080/v1", False,
        "AIDC_COMPAT_KEY", "Servidor local de texto puro. llama.cpp usa a porta 8080, KoboldCpp 5001, LM Studio 1234.",
    ),
}


class ProviderStore:
    def __init__(self, path: Path, defaults: dict[str, str] | None = None):
        self.path = Path(path)
        self.defaults = defaults or {}
        self._lock = threading.Lock()
        self._data = self._read()

    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def base_url(self, provider: str) -> str:
        info = PROVIDERS[provider]
        return (self._data.get(provider, {}).get("base_url") or self.defaults.get(provider) or info.default_url).rstrip("/")

    def api_key(self, provider: str) -> tuple[str, str]:
        """Devolve (chave, origem): origem é "salva", "ambiente" ou ""."""
        stored = self._data.get(provider, {}).get("api_key")
        if stored:
            try:
                return secret_store.decrypt(stored), "salva"
            except OSError:
                return "", ""
        env = PROVIDERS[provider].env_key
        if env and os.environ.get(env):
            return os.environ[env], "ambiente"
        return "", ""

    def update(self, provider: str, base_url: str | None = None, api_key: str | None = None) -> None:
        """base_url "" volta ao padrão; api_key "" apaga a chave salva; None não mexe."""
        if provider not in PROVIDERS:
            raise ValueError(f"Provedor desconhecido: {provider}")
        with self._lock:
            entry = self._data.setdefault(provider, {})
            if base_url is not None:
                url = base_url.strip().rstrip("/")
                if url and not url.startswith(("http://", "https://")):
                    raise ValueError("O endereço precisa começar com http:// ou https://")
                entry["base_url"] = url
            if api_key is not None:
                entry["api_key"] = secret_store.encrypt(api_key.strip())
            self._write()

    def public(self) -> list[dict]:
        items = []
        for pid, info in PROVIDERS.items():
            key, source = self.api_key(pid)
            items.append({
                "id": pid,
                "label": info.label,
                "base_url": self.base_url(pid),
                "default_url": info.default_url,
                "needs_key": info.needs_key,
                "has_key": bool(key),
                "key_source": source,
                "key_hint": secret_store.hint(key),
                "help": info.help,
            })
        return items
