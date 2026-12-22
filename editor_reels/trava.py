"""Trava por pasta: dois editores (Cloud Run e PC) não trabalham na mesma pasta ao mesmo tempo.

Cada trabalho grava _editor/trava.json com quem é o dono e renova a cada RENOVAR_S. Outro editor
recusa trabalhos nessa pasta enquanto a trava estiver viva; ela vence sozinha VALIDADE_S depois da
última renovação (o dono caiu ou o PC dormiu). No fim, a trava fica marcada como liberada (não vai
para a lixeira, para não juntar um arquivo por trabalho lá).

Não é uma trava perfeita: dois editores que comecem no mesmo segundo podem passar os dois (o Drive
não tem gravação condicional simples). Serve para o caso real, que é esquecer o outro ligado.
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from .pastas import Pasta

ARQ_TRAVA = "trava.json"
VALIDADE_S = 120.0
RENOVAR_S = 30.0
LIBERAR_S = 120.0  # quanto a liberação espera uma renovação que está no meio de uma gravação
FUSO = ZoneInfo("America/Sao_Paulo")

log = logging.getLogger("editor_reels.trava")


class PastaOcupada(RuntimeError):
    pass


def nome_do_dono(dono: str) -> str:
    if "run.app" in dono:
        return "do Cloud Run"
    if "ts.net" in dono:
        return "do PC"
    return dono


def _viva(t: dict, quem: str, agora: float) -> bool:
    return bool(t.get("dono")) and t["dono"] != quem and not t.get("liberada") \
        and agora - float(t.get("renovada", 0)) < VALIDADE_S


def conferir(pasta: Pasta, quem: str, agora: float | None = None) -> None:
    """Levanta PastaOcupada se outro editor tem a trava viva desta pasta."""
    agora = time.time() if agora is None else agora
    try:
        t = pasta.ler_json(ARQ_TRAVA) or {}
    except ValueError as e:  # JSON estragado: vale como sem trava (senão a pasta ficaria presa para sempre)
        log.warning("trava: %s ilegível (%s); seguindo como se não houvesse trava", ARQ_TRAVA, e)
        t = {}
    if not isinstance(t, dict):
        t = {}
    if _viva(t, quem, agora):
        desde = datetime.fromtimestamp(float(t.get("desde", agora)), FUSO).strftime("%H:%M")
        raise PastaOcupada(
            f"Esta pasta está em uso pelo editor {nome_do_dono(t['dono'])} desde {desde} "
            f"(trabalho {t.get('tipo', '?')}). Espere ele terminar ou use aquele editor. A trava vence "
            f"sozinha {VALIDADE_S / 60:.0f} min depois da última renovação, se ele cair.")


def _gravar(pasta: Pasta, quem: str, tipo: str, desde: float, liberada: bool = False) -> None:
    pasta.gravar_json(ARQ_TRAVA, {"dono": quem, "tipo": tipo, "desde": desde, "renovada": time.time(),
                                  "liberada": liberada})


@contextmanager
def segurar(pasta: Pasta, quem: str, tipo: str):
    """Pega a trava da pasta durante o bloco (renovando noutra thread, com um cliente do Drive só dela)."""
    conferir(pasta, quem)
    desde = time.time()
    _gravar(pasta, quem, tipo, desde)
    parar = threading.Event()
    # Uma gravação por vez: uma renovação atrasada não pode gravar "viva" depois da liberação.
    gravando = threading.Lock()
    copia = pasta.paralela() or pasta

    def renovar() -> None:
        while not parar.wait(RENOVAR_S):
            with gravando:
                if parar.is_set():
                    return
                try:
                    _gravar(copia, quem, tipo, desde)
                except Exception as e:  # noqa: BLE001 (renovar é melhor esforço: o trabalho segue)
                    log.warning("trava: não consegui renovar (%s: %s)", type(e).__name__, e)

    renovador = threading.Thread(target=renovar, daemon=True, name="trava-renovar")
    renovador.start()
    try:
        yield
    finally:
        parar.set()
        # Espera uma renovação em andamento terminar (o cliente do Drive tem tempo máximo por chamada).
        pegou = gravando.acquire(timeout=LIBERAR_S)
        try:
            _gravar(pasta, quem, tipo, desde, liberada=True)
        except Exception as e:  # noqa: BLE001 (sem liberar, ela vence sozinha em VALIDADE_S)
            log.warning("trava: não consegui liberar (%s: %s)", type(e).__name__, e)
        finally:
            if pegou:
                gravando.release()
