"""Trabalhos em segundo plano: cada ferramenta inicia um trabalho e devolve um id.

Os trabalhos rodam um de cada vez (edição de vídeo usa a CPU toda). O estado
fica em memória e num JSON no disco do container. Por isso o Cloud Run deve
rodar com no máximo 1 instância (veja o README).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

log = logging.getLogger("editor_reels.trabalhos")

Progresso = Callable[[str], None]


class Gerente:
    def __init__(self, pasta_estado: Path):
        self.pasta = pasta_estado
        self.pasta.mkdir(parents=True, exist_ok=True)
        self._exec = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trabalho")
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
            self._atualizar(tid, estado="rodando", etapa="começando")
            try:
                resultado = funcao(lambda etapa: self._atualizar(tid, etapa=etapa))
                self._atualizar(tid, estado="concluido", etapa="pronto", resultado=resultado)
            except Exception as e:  # noqa: BLE001
                log.error("trabalho %s falhou: %s", tid, traceback.format_exc())
                self._atualizar(tid, estado="erro", etapa="falhou", erro=str(e) or e.__class__.__name__)
            finally:
                self._fim[tid].set()

        self._exec.submit(rodar)
        return self.status(tid)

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
