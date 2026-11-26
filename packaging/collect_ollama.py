"""Copia o núcleo do Ollama instalado nesta máquina para embutir no instalador.

Leva ollama.exe, as bibliotecas de CPU, o backend Vulkan (GPUs de vários
fabricantes) e as licenças. Deixa de fora CUDA e ROCm (mais de 3 GB): quem
tiver placa NVIDIA ou AMD e quiser o máximo de velocidade instala o Ollama
oficial, que o jogo passa a usar no lugar do embutido.

Uso: python packaging/collect_ollama.py [destino] [--from PASTA_DO_OLLAMA]
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

DEFAULT_SOURCE = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"
SKIP_DIRS = {"cuda_v11", "cuda_v12", "cuda_v13", "rocm", "rocm_v6", "rocm_v7_1"}
KEEP_DIRS = {"vulkan"}


def collect(source: Path, dest: Path) -> int:
    exe = source / "ollama.exe"
    lib = source / "lib" / "ollama"
    if not exe.is_file() or not lib.is_dir():
        raise SystemExit(f"Ollama não encontrado em {source} (esperava ollama.exe e lib\\ollama).")
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "lib" / "ollama").mkdir(parents=True)
    shutil.copy2(exe, dest / "ollama.exe")
    total = exe.stat().st_size
    for item in lib.iterdir():
        target = dest / "lib" / "ollama" / item.name
        if item.is_file():
            shutil.copy2(item, target)
            total += item.stat().st_size
        elif item.name in KEEP_DIRS:
            shutil.copytree(item, target)
            total += sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
        elif item.name not in SKIP_DIRS:
            print(f"  aviso: pasta desconhecida ignorada: {item.name}")
    return total


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dest", nargs="?", default="build/ollama")
    parser.add_argument("--from", dest="source", default=str(DEFAULT_SOURCE))
    args = parser.parse_args()
    source, dest = Path(args.source), Path(args.dest)
    if not (source / "ollama.exe").is_file() and (dest / "ollama.exe").is_file():
        # Sem Ollama instalado: reaproveita a cópia anterior em vez de apagá-la.
        size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
        print(f"Ollama não instalado nesta máquina; usando a cópia já existente em {dest} ({size / 1e6:.0f} MB)")
        return 0
    total = collect(source, dest)
    print(f"Ollama embutido copiado para {args.dest} ({total / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
