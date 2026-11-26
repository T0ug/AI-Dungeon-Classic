"""Tradutor local: CTranslate2 com os modelos OPUS-MT pt-BR empacotados pelo Argos Translate.

Não usa o pacote argostranslate (ele traz stanza/spacy e, com eles, o PyTorch):
só o CTranslate2 (~23 MB) e o sentencepiece. Os modelos (~70 MB cada) são
baixados uma vez para a pasta de dados e rodam na CPU, em int8.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from .text import TranslationError, ends_sentence, translate_preserving_layout

# Frase incompleta ("…e você nota"): o tradutor erra o verbo solto ("note"). Com
# uma palavra de enchimento ("…nota algo.") ele acerta ("you notice something."),
# e o enchimento é retirado depois.
_FILLER = {"pt": " algo.", "en": " something."}
_FILLER_OUT = {"en": re.compile(r"\s*\b(something|anything)\.?\s*$", re.I),
               "pt": re.compile(r"\s*\b(algo|alguma coisa|qualquer coisa)\.?\s*$", re.I)}

PACKAGES = {
    "en>pt": {
        "code": "en_pb",
        "label": "inglês → português (Brasil)",
        "url": "https://argos-net.com/v1/translate-en_pb-1_9.argosmodel",
        "size_mb": 66,
    },
    "pt>en": {
        "code": "pb_en",
        "label": "português (Brasil) → inglês",
        "url": "https://argos-net.com/v1/translate-pb_en-1_9.argosmodel",
        "size_mb": 69,
    },
}
CREDIT = ("Modelos OPUS-MT (Tiedemann e Thottingal, EAMT 2020), licença CC-BY 4.0, "
          "empacotados pelo Argos Translate.")


@dataclass
class DownloadJob:
    status: str = "iniciando"
    current: str = ""
    completed: int = 0
    total: int = 0
    done: bool = False
    error: str | None = None
    started_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["percent"] = round(100 * self.completed / self.total, 1) if self.total else None
        return data


class ArgosLibrary:
    def __init__(self, root: Path, transport: httpx.BaseTransport | None = None):
        self.root = Path(root)
        self.job: DownloadJob | None = None
        self._lock = threading.Lock()
        self._transport = transport
        self.adopt_downloads()

    def dir(self, direction: str) -> Path:
        return self.root / PACKAGES[direction]["code"]

    def installed(self, direction: str) -> bool:
        d = self.dir(direction)
        return (d / "model" / "model.bin").is_file() and (d / "sentencepiece.model").is_file()

    def status(self) -> dict:
        return {
            "installed": all(self.installed(d) for d in PACKAGES),
            "packages": [{"direction": d, "label": p["label"], "size_mb": p["size_mb"], "installed": self.installed(d)}
                         for d, p in PACKAGES.items()],
            "job": self.job.to_dict() if self.job else None,
            "credit": CREDIT,
        }

    # -- instalação ------------------------------------------------------------

    def install_archive(self, direction: str, archive: Path) -> None:
        """Extrai model/ e sentencepiece.model de um .argosmodel (zip) para a pasta final."""
        target = self.dir(direction)
        self.root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=self.root, prefix=".extract-"))
        try:
            with zipfile.ZipFile(archive) as zf:
                for info in zf.infolist():
                    parts = Path(info.filename).parts
                    if len(parts) < 2 or info.is_dir() or "stanza" in parts or ".." in parts:
                        continue
                    rel = Path(*parts[1:])  # tira a pasta translate-xx_yy-1_9/
                    dest = staging / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
            if not (staging / "model" / "model.bin").is_file() or not (staging / "sentencepiece.model").is_file():
                raise TranslationError(f"O pacote {archive.name} não tem o formato esperado.")
            if target.exists():
                shutil.rmtree(target)
            os.replace(staging, target)
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    def adopt_downloads(self) -> None:
        """Instala pacotes que já estejam baixados em _downloads/ (download interrompido depois do fim)."""
        downloads = self.root / "_downloads"
        for direction, pkg in PACKAGES.items():
            archive = downloads / Path(pkg["url"]).name
            if archive.is_file() and not self.installed(direction):
                try:
                    self.install_archive(direction, archive)
                    archive.unlink()
                except (zipfile.BadZipFile, TranslationError, OSError):
                    pass

    def start_download(self) -> DownloadJob:
        with self._lock:
            if self.job and not self.job.done:
                raise TranslationError("Os tradutores já estão sendo baixados.")
            missing = [d for d in PACKAGES if not self.installed(d)]
            self.job = DownloadJob(total=sum(PACKAGES[d]["size_mb"] for d in missing) * 1_000_000)
            threading.Thread(target=self._download, args=(self.job, missing), daemon=True).start()
            return self.job

    def _download(self, job: DownloadJob, directions: list[str]) -> None:
        downloads = self.root / "_downloads"
        downloads.mkdir(parents=True, exist_ok=True)
        base_done = 0
        try:
            with httpx.Client(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=True,
                              transport=self._transport) as client:
                for direction in directions:
                    pkg = PACKAGES[direction]
                    job.current, job.status = pkg["label"], "baixando"
                    archive = downloads / Path(pkg["url"]).name
                    part = archive.with_suffix(".part")
                    with client.stream("GET", pkg["url"]) as response:
                        if response.status_code >= 400:
                            raise TranslationError(f"O servidor do Argos respondeu {response.status_code} para {pkg['code']}.")
                        size = int(response.headers.get("content-length") or pkg["size_mb"] * 1_000_000)
                        job.total += size - pkg["size_mb"] * 1_000_000  # troca a estimativa pelo tamanho real
                        written = 0
                        with open(part, "wb") as out:
                            for chunk in response.iter_bytes(1 << 16):
                                out.write(chunk)
                                written += len(chunk)
                                job.completed = base_done + written
                    os.replace(part, archive)
                    job.status = "instalando"
                    self.install_archive(direction, archive)
                    archive.unlink()
                    base_done += written
            job.status = "concluído"
        except httpx.HTTPError as exc:
            job.error, job.status = f"Falha no download: {exc}", "erro"
        except (TranslationError, OSError, zipfile.BadZipFile) as exc:
            job.error, job.status = str(exc), "erro"
        finally:
            job.done = True

    def remove(self) -> None:
        if self.job and not self.job.done:
            raise TranslationError("Espere o download terminar.")
        for direction in PACKAGES:
            shutil.rmtree(self.dir(direction), ignore_errors=True)


class ArgosTranslator:
    def __init__(self, library: ArgosLibrary):
        self.library = library
        self._models: dict[str, tuple] = {}
        self._lock = threading.Lock()

    def available(self, src: str, tgt: str) -> bool:
        return f"{src}>{tgt}" in PACKAGES and self.library.installed(f"{src}>{tgt}")

    def _model(self, direction: str):
        if direction not in self._models:
            import ctranslate2
            import sentencepiece

            d = self.library.dir(direction)
            translator = ctranslate2.Translator(str(d / "model"), device="cpu", compute_type="int8",
                                                intra_threads=min(4, os.cpu_count() or 2))
            sp = sentencepiece.SentencePieceProcessor(model_file=str(d / "sentencepiece.model"))
            self._models[direction] = (translator, sp)
        return self._models[direction]

    def translate(self, text: str, src: str, tgt: str) -> str:
        direction = f"{src}>{tgt}"
        if direction not in PACKAGES:
            raise TranslationError(f"Sem tradutor local de {src} para {tgt}.")
        if not self.library.installed(direction):
            raise TranslationError("O tradutor local ainda não foi baixado. Abra Modelos → Tradutores e clique em Baixar.")
        with self._lock:  # o CTranslate2 já usa várias threads; um pedido por vez
            translator, sp = self._model(direction)

            def run(sentences: list[str]) -> list[str]:
                tokens = [sp.encode(s, out_type=str) for s in sentences]
                results = translator.translate_batch(tokens, beam_size=2, replace_unknowns=True,
                                                     max_decoding_length=512, max_batch_size=16)
                return ["".join(r.hypotheses[0]).replace("▁", " ").strip() for r in results]

            body = text.rstrip()
            if body.strip() and not ends_sentence(body) and src in _FILLER:
                filled = translate_preserving_layout(body + _FILLER[src], run)
                if _FILLER_OUT[tgt].search(filled):
                    return _FILLER_OUT[tgt].sub("", filled) + text[len(body):]
            return translate_preserving_layout(text, run)
