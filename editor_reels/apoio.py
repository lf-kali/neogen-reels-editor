"""Ajudantes comuns às etapas (pipeline) e às ferramentas de camada: pasta temporária, estado e prévias
numeradas. Saíram do pipeline.py na fase 4 (PR B), sem mudar o comportamento."""

from __future__ import annotations

import re
import shutil
import tempfile
import threading
from concurrent.futures import Future
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Callable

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


def em_paralelo(pasta: Pasta, funcao: Callable[[Pasta], object]) -> Future:
    """Começa funcao(pasta) noutra thread, com a cópia paralela da pasta (um cliente do Drive só dela), e
    devolve o futuro. Sem cópia paralela, roda aqui mesmo, antes de devolver."""
    futuro: Future = Future()
    outra = pasta.paralela()

    def rodar(alvo: Pasta) -> None:
        try:
            futuro.set_result(funcao(alvo))
        except BaseException as e:  # noqa: BLE001 (o erro sobe no result() de quem esperar)
            futuro.set_exception(e)

    if outra is None:
        rodar(pasta)
    else:
        threading.Thread(target=rodar, args=(outra,), daemon=True, name="drive-paralelo").start()
    return futuro


@contextmanager
def ao_mesmo_tempo(pasta: Pasta, funcao: Callable[[Pasta], object]):
    """Roda funcao(pasta) noutra thread enquanto o bloco roda e espera por ela no fim. Se o bloco falhar,
    espera do mesmo jeito (a pasta temporária não some debaixo da thread) e sobe o erro do bloco."""
    futuro = em_paralelo(pasta, funcao)
    try:
        yield futuro
    except BaseException:
        with suppress(BaseException):
            futuro.result()
        raise
    futuro.result()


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
