"""Aba Modelos: lista, baixa e remove modelos do Ollama.

Os downloads vêm da biblioteca do Ollama ou direto do Hugging Face
(hf.co/usuario/repositorio:quantização). Depois do download, o modelo pode
ganhar um nome curto (alias), como "aidungeon".
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import asdict, dataclass, field

from .backends.base import BackendError

# Arquivos conferidos no Hugging Face em 26/11/2026. O GGUF do aidungeon é o
# mesmo arquivo (mesmo sha256) usado para criar o modelo local deste projeto.
CATALOG = [
    {
        "id": "aidungeon",
        "label": "AI Dungeon 2 (GPT-2 XL 1.5B, 2019)",
        "source": "hf.co/lukasstraub2/gpt2-aidungeon2-gguf:Q8_0",
        "alias": "aidungeon",
        "size_mb": 2125,
        "preset": "classic_2019",
        "license": "MIT",
        "description": "O modelo do AI Dungeon 2 original, ajustado com aventuras de texto. Escreve em inglês.",
    },
    {
        "id": "qwen3-1.7b-base",
        "label": "Qwen3 1.7B Base (Q8_0)",
        "source": "hf.co/mradermacher/Qwen3-1.7B-Base-GGUF:Q8_0",
        "alias": "qwen3-1.7b-base",
        "size_mb": 1834,
        "preset": "modern_base",
        "license": "Apache-2.0",
        "description": "Modelo base de 2025, do mesmo tamanho do GPT-2 XL. Bom para comparar com o original.",
    },
    {
        "id": "wayfarer-2-12b",
        "label": "Wayfarer 2 12B (LatitudeGames, 2025)",
        "source": "hf.co/LatitudeGames/Wayfarer-2-12B-GGUF:Q4_K_M",
        "alias": "wayfarer-2-12b",
        "size_mb": 7480,
        "preset": "wayfarer",
        "license": "Apache-2.0",
        "description": "Da empresa do AI Dungeon: aventura em segunda pessoa, com falha e morte de verdade. "
                       "Pede uns 8 GB de RAM ou de memória de vídeo; numa máquina só com CPU fica lento.",
    },
    {
        "id": "impish-llama-3b",
        "label": "Impish LLaMA 3B (roleplay, 2025)",
        "source": "hf.co/SicariusSicariiStuff/Impish_LLAMA_3B_GGUF:Q4_K_M",
        "alias": "impish-3b",
        "size_mb": 2020,
        "preset": "local_chat",
        "license": "Llama 3.2",
        "description": "Llama 3.2 3B ajustado para roleplay e aventura, pouco censurado. Leve: roda na CPU.",
    },
    {
        "id": "qwen3-1.7b-base-q4",
        "label": "Qwen3 1.7B Base (Q4_K_M, menor)",
        "source": "hf.co/mradermacher/Qwen3-1.7B-Base-GGUF:Q4_K_M",
        "alias": "qwen3-1.7b-base-q4",
        "size_mb": 1107,
        "preset": "modern_base",
        "license": "Apache-2.0",
        "description": "O mesmo Qwen3 Base, comprimido. Mais leve e um pouco pior.",
    },
]

_SOURCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")
_ALIAS_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,99}$")

STATUS_LABELS = {
    "pulling manifest": "lendo o manifesto",
    "verifying sha256 digest": "verificando o arquivo",
    "writing manifest": "gravando",
    "removing any unused layers": "limpando",
    "success": "concluído",
}


class LibraryError(ValueError):
    pass


def same_model(a: str, b: str) -> bool:
    norm = lambda n: n if ":" in n.split("/")[-1] else f"{n}:latest"  # noqa: E731
    return norm(a.lower()) == norm(b.lower())


@dataclass
class PullJob:
    source: str
    alias: str | None
    status: str = "iniciando"
    completed: int = 0
    total: int = 0
    done: bool = False
    error: str | None = None
    cancelled: bool = False
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    layers: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        data = asdict(self)
        data.pop("layers")
        data["percent"] = round(100 * self.completed / self.total, 1) if self.total else None
        return data


class ModelLibrary:
    def __init__(self, client):
        self.client = client
        self.job: PullJob | None = None
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    def installed(self) -> list[dict]:
        return self.client.list_models_detailed()

    def catalog(self, installed: list[dict] | None = None) -> list[dict]:
        names = [m["name"] for m in (installed if installed is not None else self.installed())]
        items = []
        for entry in CATALOG:
            present = any(same_model(n, entry["alias"]) or same_model(n, entry["source"]) for n in names)
            items.append({**entry, "installed": present})
        return items

    # -- download --------------------------------------------------------------

    def start_pull(self, source: str, alias: str | None = None) -> PullJob:
        source = source.strip()
        alias = (alias or "").strip().lower() or None
        if not _SOURCE_RE.match(source):
            raise LibraryError("Nome de modelo inválido. Use algo como qwen3:1.7b ou hf.co/usuario/repositorio:Q8_0.")
        if alias and not _ALIAS_RE.match(alias):
            raise LibraryError("Apelido inválido: use letras minúsculas, números, ponto, hífen ou dois-pontos.")
        with self._lock:
            if self.job and not self.job.done:
                raise LibraryError("Já existe um download em andamento.")
            if alias and any(same_model(m["name"], alias) for m in self.installed()):
                raise LibraryError(f"Já existe um modelo chamado '{alias}'. Remova-o antes ou escolha outro apelido.")
            self._cancel.clear()
            self.job = PullJob(source=source, alias=alias)
            threading.Thread(target=self._run, args=(self.job,), daemon=True).start()
            return self.job

    def cancel(self) -> PullJob | None:
        if self.job and not self.job.done:
            self._cancel.set()
        return self.job

    def _progress(self, job: PullJob, data: dict) -> None:
        status = data.get("status", "")
        digest = data.get("digest")
        if digest and data.get("total"):
            job.layers[digest] = (data.get("completed", 0), data["total"])
            job.completed = sum(c for c, _ in job.layers.values())
            job.total = sum(t for _, t in job.layers.values())
            job.status = "baixando"
        else:
            job.status = STATUS_LABELS.get(status, status or job.status)

    def _run(self, job: PullJob) -> None:
        try:
            self.client.pull(job.source, lambda d: self._progress(job, d), self._cancel.is_set)
            if self._cancel.is_set():
                job.cancelled, job.status = True, "cancelado"
                return
            if job.alias and not same_model(job.alias, job.source):
                job.status = f"criando o nome {job.alias}"
                self.client.copy(job.source, job.alias)
                self.client.delete(job.source)  # some com o nome longo; o arquivo continua
            job.status = "concluído"
        except BackendError as exc:
            job.error, job.status = exc.user_message, "erro"
        except Exception as exc:  # noqa: BLE001 - o erro aparece na interface
            job.error, job.status = f"{type(exc).__name__}: {exc}", "erro"
        finally:
            job.done = True
            job.finished_at = time.time()

    def delete(self, name: str) -> None:
        if self.job and not self.job.done and same_model(name, self.job.alias or self.job.source):
            raise LibraryError("Esse modelo está sendo baixado agora.")
        self.client.delete(name)
