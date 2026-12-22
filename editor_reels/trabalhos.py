"""Trabalhos em segundo plano: cada ferramenta inicia um trabalho e devolve um id.

Os trabalhos rodam um de cada vez (edição de vídeo usa a CPU toda). O estado
fica em memória e num JSON no disco do container. Por isso o Cloud Run deve
rodar com no máximo 1 instância (veja o README).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

log = logging.getLogger("editor_reels.trabalhos")

Progresso = Callable[[str], None]


def _conexao_caiu(e: BaseException) -> bool:
    """O erro (ou um da cadeia dele) é uma queda de conexão: ConnectionError, como o Broken pipe."""
    vistos = set()
    while e is not None and id(e) not in vistos:
        vistos.add(id(e))
        if isinstance(e, ConnectionError) or type(e).__name__ == "ErroConexaoDrive":
            return True
        e = e.__cause__ or e.__context__
    return False


def diagnostico() -> str:
    """Estado do processo para o log de um trabalho que falhou: thread, descritores e processos filhos."""
    try:
        fds = str(len(os.listdir("/proc/self/fd")))
    except OSError:
        fds = "?"
    filhos = []
    try:
        for nome in os.listdir("/proc"):
            if not nome.isdigit():
                continue
            try:
                stat = Path(f"/proc/{nome}/stat").read_text()
            except OSError:
                continue
            comando, resto = stat[stat.index("(") + 1:stat.rindex(")")], stat[stat.rindex(")") + 2:].split()
            if int(resto[1]) == os.getpid():
                filhos.append(f"{comando}[{nome}]({resto[0]})")
    except OSError:
        pass
    return (f"thread={threading.current_thread().name} descritores={fds} "
            f"filhos={', '.join(filhos) or 'nenhum'}")


class Gerente:
    def __init__(self, pasta_estado: Path):
        self.pasta = pasta_estado
        self.pasta.mkdir(parents=True, exist_ok=True)
        self._exec = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trabalho")
        # Um trabalho de cada vez, mesmo quando a thread de trabalho é trocada (a antiga ainda pode ter
        # trabalhos na fila dela).
        self._um_por_vez = threading.Lock()
        self._dados: dict[str, dict] = {}
        self._trava = threading.Lock()
        self._fim: dict[str, threading.Event] = {}

    def _salvar(self, t: dict) -> None:
        (self.pasta / f"{t['id']}.json").write_text(json.dumps(t, ensure_ascii=False), "utf-8")

    def _atualizar(self, tid: str, **campos) -> None:
        # Grava o JSON fora da trava: o status (no loop de eventos) disputa esta trava e não pode
        # esperar I/O de disco. Só a thread do trabalho atualiza o trabalho, então a ordem se mantém.
        with self._trava:
            t = self._dados[tid]
            t.update(campos, atualizado=time.time())
            copia = dict(t)
        self._salvar(copia)

    def iniciar(self, tipo: str, pasta_id: str, funcao: Callable[[Progresso], dict]) -> dict:
        tid = f"{tipo}-{uuid.uuid4().hex[:10]}"
        agora = time.time()
        t = {"id": tid, "tipo": tipo, "pasta_id": pasta_id, "estado": "na_fila", "etapa": "aguardando a vez",
             "resultado": None, "erro": None, "criado": agora, "atualizado": agora}
        with self._trava:
            self._dados[tid] = t
            self._fim[tid] = threading.Event()
        self._salvar(dict(t))  # fora da trava e antes do submit: o trabalho ainda não começou

        def rodar():
            with self._um_por_vez:
                self._rodar(tid, funcao)

        with self._trava:
            executor = self._exec
        executor.submit(rodar)
        return self.status(tid)

    def _rodar(self, tid: str, funcao: Callable[[Progresso], dict]) -> None:
        self._atualizar(tid, estado="rodando", etapa="começando")
        try:
            resultado = funcao(lambda etapa: self._atualizar(tid, etapa=etapa))
            self._atualizar(tid, estado="concluido", etapa="pronto", resultado=resultado)
        except Exception as e:  # noqa: BLE001
            log.error("trabalho %s falhou (%s): %s", tid, diagnostico(), traceback.format_exc())
            erro = str(e) or e.__class__.__name__
            if _conexao_caiu(e):
                self._trocar_thread(tid)
                erro = f"{erro} (conexão caída: {e.__class__.__name__}; o próximo trabalho roda noutra thread)"
            self._atualizar(tid, estado="erro", etapa="falhou", erro=erro)
        finally:
            self._fim[tid].set()

    def _trocar_thread(self, tid: str) -> None:
        """Depois de uma queda de conexão, os trabalhos seguintes rodam numa thread nova: nada do que a
        antiga guardava (incidente de 21/12/2026) passa para eles."""
        with self._trava:
            antiga, self._exec = self._exec, ThreadPoolExecutor(max_workers=1, thread_name_prefix="trabalho")
        antiga.shutdown(wait=False)
        log.warning("trabalho %s: conexão caída; os próximos trabalhos rodam numa thread nova", tid)

    def status(self, tid: str) -> dict | None:
        with self._trava:
            t = self._dados.get(tid)
            if t is None:
                arq = self.pasta / f"{tid}.json"
                if arq.is_file():
                    t = json.loads(arq.read_text("utf-8"))
            return dict(t) if t else None

    def aguardar(self, tid: str, segundos: float) -> dict | None:
        ev = self._fim.get(tid)
        if ev is not None and segundos > 0:
            ev.wait(timeout=segundos)
        return self.status(tid)

    def ocupado(self) -> bool:
        with self._trava:
            return any(t["estado"] in ("na_fila", "rodando") for t in self._dados.values())
