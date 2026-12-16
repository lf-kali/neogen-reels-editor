"""Ajudantes comuns às etapas (pipeline) e às ferramentas de camada: pasta temporária, estado e prévias
numeradas. Saíram do pipeline.py na fase 4 (PR B), sem mudar o comportamento."""

from __future__ import annotations

import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .config import Config
from .pastas import Pasta

ARQ_ESTADO = "estado.json"


@contextmanager
def temp(cfg: Config):
    cfg.pasta_trabalho.mkdir(parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(dir=cfg.pasta_trabalho))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def estado(pasta: Pasta) -> dict:
    return pasta.ler_json(ARQ_ESTADO) or {"etapas": {}}


def previas(pasta: Pasta, base: str, ext: str = "mp4") -> list[tuple[str, int]]:
    """Prévias de um tipo na pasta, com o número da versão (0 = nome antigo, sem número)."""
    padrao = re.compile(rf"^{re.escape(base)}(?:-v(\d+))?\.{ext}$")
    achadas = ((a.nome, padrao.match(a.nome)) for a in pasta.listar())
    return [(nome, int(m.group(1) or 0)) for nome, m in achadas if m]


def gravar_previa(pasta: Pasta, local: Path, base: str, ext: str = "mp4", mime: str = "video/mp4") -> str:
    """Grava a prévia com o próximo número de versão e manda as anteriores para a lixeira."""
    antigas = previas(pasta, base, ext)
    versao = max((v for _, v in antigas), default=0) + 1
    link = pasta.gravar(local, f"{base}-v{versao}.{ext}", mime).link
    for nome, _ in antigas:
        pasta.apagar(nome)
    return link


def apagar_previas(pasta: Pasta, base: str, ext: str = "mp4") -> list[str]:
    return [nome for nome, _ in previas(pasta, base, ext) if pasta.apagar(nome)]
