"""Estrutura de dados da aventura (Story Engine guarda e altera isto)."""

from __future__ import annotations

import copy
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from .config import StorySettings, _from_dict

SCHEMA_VERSION = 1

# Campos de uma resposta gerada. "Tentar de novo" guarda cada resposta como uma
# versão do turno; a versão ativa fica nos campos principais (e entra no contexto).
VERSION_FIELDS = ("result_raw", "result", "result_language", "seed", "prompt", "metrics", "baseline",
                  "reasoning", "edited")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class Turn:
    mode: str
    action_raw: str  # o que o jogador digitou
    action_formatted: str  # o que entrou no prompt ("\n> You open the door.\n")
    result_raw: str  # resposta bruta do modelo
    result: str  # resposta depois do pós-processamento (vai para o contexto)
    seed: int | None = None
    prompt: str = ""  # prompt exato enviado ao backend
    metrics: dict[str, Any] = field(default_factory=dict)
    edited: bool = False  # ação ou resultado alterados à mão depois da geração
    # Raw Baseline: saída bruta da primeira tentativa (sem stop, sem
    # pós-processamento). Só para comparação; nunca entra no contexto.
    baseline: dict[str, Any] | None = None
    # Com tradução: a ação digitada em português fica em action_raw e a versão em
    # inglês entregue ao formatador fica aqui.
    input_translation: str = ""
    # Idiomas do texto canônico: Retry pode manter uma ação EN e gerar resultado PT.
    action_language: str = "en"
    result_language: str = "en"
    # Raciocínio do modelo antes da narração (think). Só para o painel
    # Raciocínio: nunca entra no prompt.
    reasoning: str = ""
    # Todas as respostas geradas para esta ação, em ordem (Tentar de novo não
    # apaga as anteriores). versions[active_version] espelha os campos principais.
    # Vazio = uma versão só (turnos antigos ou nunca refeitos).
    versions: list[dict[str, Any]] = field(default_factory=list)
    active_version: int = 0
    id: str = field(default_factory=new_id)
    created_at: str = field(default_factory=now_iso)

    def version_snapshot(self) -> dict[str, Any]:
        return {name: copy.deepcopy(getattr(self, name)) for name in VERSION_FIELDS}

    def all_versions(self) -> list[dict[str, Any]]:
        """Versões com a ativa atualizada (uma edição muda só a versão ativa)."""
        if not self.versions:
            return [self.version_snapshot()]
        versions = [dict(v) for v in self.versions]
        versions[min(max(self.active_version, 0), len(versions) - 1)] = self.version_snapshot()
        return versions

    def apply_version(self, version: dict[str, Any]) -> None:
        for name in VERSION_FIELDS:
            if name in version:
                setattr(self, name, copy.deepcopy(version[name]))

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.versions:
            data["versions"] = self.all_versions()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Turn":
        turn = _from_dict(cls, data)
        if turn.action_language not in ("en", "pt") or turn.result_language not in ("en", "pt"):
            raise ValueError("Idioma do turno inválido; use en ou pt.")
        if not isinstance(turn.versions, list) or not all(isinstance(v, dict) for v in turn.versions):
            turn.versions = []
        if not isinstance(turn.active_version, int) or not 0 <= turn.active_version < max(1, len(turn.versions)):
            turn.active_version = max(0, len(turn.versions) - 1)
        return turn


@dataclass
class Story:
    title: str
    context: str = ""  # contexto permanente
    opening: str = ""  # começo da aventura, completado pelo modelo
    memory: str = ""  # fatos extras escritos pelo jogador
    model: str = "aidungeon"
    backend: str = "ollama"
    turns: list[Turn] = field(default_factory=list)
    settings: StorySettings = field(default_factory=StorySettings)
    # Tradução: textos originais em português do contexto/abertura/memória e o
    # cache das traduções exibidas (chave = hash do texto em inglês).
    sources: dict[str, str] = field(default_factory=dict)
    translations: dict[str, str] = field(default_factory=dict)
    # Tradução sob demanda (clicar num trecho): chave = hash do texto original,
    # valor = {"text": tradução, "translator": quem traduziu}. Só para exibir:
    # nunca entra no prompt.
    passage_translations: dict[str, dict[str, str]] = field(default_factory=dict)
    # Idiomas de contexto, memória e abertura; ausências em saves antigos = inglês.
    field_languages: dict[str, str] = field(default_factory=dict)
    id: str = field(default_factory=new_id)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    schema_version: int = SCHEMA_VERSION

    def touch(self) -> None:
        self.updated_at = now_iso()

    def last_result(self) -> str:
        return self.turns[-1].result if self.turns else ""

    def full_text(self) -> str:
        """História inteira como o modelo a veria, sem cortes de contexto."""
        return self.opening + "".join(t.action_formatted + t.result for t in self.turns)

    def find_turn(self, turn_id: str) -> int:
        for index, turn in enumerate(self.turns):
            if turn.id == turn_id:
                return index
        raise KeyError(turn_id)

    def transcript(self) -> str:
        """Texto legível da aventura (como na tela), para exportar."""
        parts = [self.title, "=" * len(self.title), ""]
        if self.context:
            parts += [self.context, ""]
        body = self.opening
        for turn in self.turns:
            if turn.mode in ("do", "say"):
                body += "\n\n" + turn.action_formatted.strip() + "\n\n" + turn.result.lstrip()
            elif turn.mode == "story":
                body += "\n\n" + turn.action_formatted.lstrip("\n") + turn.result
            else:
                body += turn.result
        parts.append(body.strip())
        return "\n".join(parts) + "\n"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["settings"] = self.settings.to_dict()
        data["turns"] = [t.to_dict() for t in self.turns]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Story":
        story = _from_dict(cls, {k: v for k, v in data.items() if k not in {"turns", "settings"}})
        if not isinstance(story.field_languages, dict) or any(
            key not in ("context", "opening", "memory") or value not in ("en", "pt")
            for key, value in story.field_languages.items()
        ):
            raise ValueError("Idiomas dos campos inválidos; use en ou pt.")
        story.turns = [Turn.from_dict(t) for t in data.get("turns", [])]
        story.settings = StorySettings.from_dict(data.get("settings"))
        return story
