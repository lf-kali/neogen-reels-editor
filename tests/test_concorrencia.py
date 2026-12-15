"""Um pedido lento (Drive travado) não pode parar os outros nem segurar a conexão sem limite.

Incidente de 14/12/2026: abrir(pasta_id) chamava o Drive direto no loop de eventos; com o
Drive lento, o loop do uvicorn parava, os pedidos se acumulavam e o Cloud Run passou a
responder 429 a tudo.
"""

import asyncio
import json
import time

import pytest
from fastmcp import Client

from editor_reels import pastas, server
from tests.conftest import TranscritorFalso


def _dados(res):
    return res.structured_content or json.loads(res.content[0].text)


@pytest.fixture
def drive_lento(monkeypatch):
    """Faz o abrir demorar `segundos` bloqueando a thread, como o cliente do Drive faz."""
    original = pastas.abrir
    atraso = {"segundos": 3.0}

    def abrir_lento(*args, **kwargs):
        time.sleep(atraso["segundos"])
        return original(*args, **kwargs)

    monkeypatch.setattr(pastas, "abrir", abrir_lento)
    return atraso


def test_status_responde_enquanto_o_drive_demora_no_abrir(ambiente, drive_lento):
    cfg, dir_pasta = ambiente
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())

    async def rodar():
        async with Client(mcp) as c1, Client(mcp) as c2:
            # Cronômetro desde o primeiro pedido: se o Drive bloquear o loop, até o sleep abaixo atrasa.
            t0 = time.monotonic()
            lento = asyncio.create_task(
                c1.call_tool("transcrever", {"pasta_id": dir_pasta.name, "esperar_segundos": 0}))
            await asyncio.sleep(0.3)  # o primeiro pedido já está preso no Drive
            r = await c2.call_tool("status", {"trabalho_id": "nao-existe", "esperar_segundos": 0},
                                   raise_on_error=False)
            demora = time.monotonic() - t0
            assert r.is_error  # respondeu (trabalho desconhecido), sem esperar o Drive
            assert demora < 1.5, f"status só respondeu {demora:.1f} s depois: ficou esperando o Drive"
            assert not lento.done()
            primeiro = _dados(await lento)
            assert primeiro["estado"] in ("na_fila", "rodando", "concluido")

    asyncio.run(rodar())


def test_drive_travado_no_abrir_nao_segura_a_conexao(ambiente, drive_lento, monkeypatch):
    cfg, dir_pasta = ambiente
    drive_lento["segundos"] = 6.0
    monkeypatch.setattr(server, "LIMITE_ABRIR", 1.0)
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())

    async def rodar():
        async with Client(mcp) as c:
            t0 = time.monotonic()
            r = await c.call_tool("legendar", {"pasta_id": dir_pasta.name, "esperar_segundos": 0},
                                  raise_on_error=False)
            demora = time.monotonic() - t0
            assert r.is_error and "Drive" in r.content[0].text
            assert demora < 2.0, f"o pedido segurou a conexão por {demora:.1f} s"

    asyncio.run(rodar())


class _TranscritorLento(TranscritorFalso):
    def transcrever(self, caminho):
        time.sleep(8)
        return super().transcrever(caminho)


def test_esperar_segundos_vale_para_o_pedido_inteiro(ambiente, drive_lento):
    """O tempo do abrir sai da espera pelo trabalho: com esperar_segundos=4 e o Drive levando 1,5 s,
    o pedido volta em ~4 s (e não em 5,5 s), com o trabalho ainda rodando."""
    cfg, dir_pasta = ambiente
    drive_lento["segundos"] = 1.5
    mcp = server.criar_app(cfg, transcritor=_TranscritorLento())

    async def rodar():
        async with Client(mcp) as c:
            t0 = time.monotonic()
            r = _dados(await c.call_tool("transcrever", {"pasta_id": dir_pasta.name, "esperar_segundos": 4}))
            return r, time.monotonic() - t0

    r, demora = asyncio.run(rodar())
    assert r["estado"] in ("na_fila", "rodando")
    assert 3.5 < demora < 4.8, f"o pedido durou {demora:.1f} s"


def test_drive_travado_de_verdade_nao_esgota_o_servidor(ambiente, drive_lento, monkeypatch):
    """Cada abrir que desiste deixa uma thread presa no Drive. Quando as vagas do abrir acabam, os pedidos
    novos são recusados na hora, e status e /saude continuam respondendo (não dependem dessas threads)."""
    cfg, dir_pasta = ambiente
    drive_lento["segundos"] = 6.0
    monkeypatch.setattr(server, "LIMITE_ABRIR", 1.0)
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())

    async def rodar():
        async with Client(mcp) as c:
            t0 = time.monotonic()
            pedidos = [c.call_tool("legendar", {"pasta_id": dir_pasta.name, "esperar_segundos": 0},
                                   raise_on_error=False) for _ in range(server.THREADS_ABRIR + 6)]
            respostas = await asyncio.gather(*pedidos)
            assert time.monotonic() - t0 < 2.0
            textos = [r.content[0].text for r in respostas]
            assert all(r.is_error for r in respostas)
            assert sum("várias pastas esperando" in t for t in textos) >= 6  # recusados na hora
            t1 = time.monotonic()
            r = await c.call_tool("status", {"trabalho_id": "nao-existe", "esperar_segundos": 0},
                                  raise_on_error=False)
            assert r.is_error and time.monotonic() - t1 < 0.5

    asyncio.run(rodar())
    from starlette.testclient import TestClient
    with TestClient(mcp.http_app(path="/mcp", stateless_http=True)) as http:
        t1 = time.monotonic()
        assert http.get("/saude").json()["ok"] and time.monotonic() - t1 < 0.5


def test_cliente_do_drive_tem_timeout_e_aceita_upload_em_partes():
    """O cliente padrão do googleapiclient já tem timeout e trata o 308 do upload resumable como
    "parte recebida". Um httplib2.Http próprio perderia isso e quebraria uploads acima de 16 MB."""
    from dataclasses import replace

    from editor_reels.config import Config
    cfg = replace(Config(), drive_modo="usuario", drive_client_id="x", drive_client_secret="y",
                  drive_refresh_token="z")
    http = pastas.servico_drive(cfg)._http
    while hasattr(http, "http"):  # AuthorizedHttp embrulha o httplib2.Http
        http = http.http
    assert http.timeout and 0 < http.timeout <= 120
    assert 308 not in http.redirect_codes


class _PoolQueNaoRoda:
    """Pool que aceita a tarefa e nunca a executa: é o instante entre entrar no pool e uma thread pegar."""

    def __init__(self, *args, **kwargs):
        pass

    def submit(self, *args, **kwargs):
        from concurrent.futures import Future
        return Future()


def test_pedido_cancelado_devolve_a_vaga_do_abrir(ambiente, monkeypatch):
    """Pedido cancelado antes de a thread do pool pegar a tarefa (cliente desconectou) não pode levar a
    vaga junto: senão, depois de 8 vezes, o servidor recusaria tudo até reiniciar."""
    cfg, dir_pasta = ambiente
    monkeypatch.setattr(server, "ThreadPoolExecutor", _PoolQueNaoRoda)
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())
    abrindo = mcp._editor["abrindo"]
    abrir_sem_bloquear = mcp._editor["abrir_sem_bloquear"]

    async def rodar():
        for _ in range(server.THREADS_ABRIR * 3):
            tarefa = asyncio.create_task(abrir_sem_bloquear("legendar", dir_pasta.name, 5.0))
            await asyncio.sleep(0)  # a tarefa entra no pool e fica esperando uma thread
            assert abrindo["n"] == 1
            tarefa.cancel()
            await asyncio.gather(tarefa, return_exceptions=True)
            assert abrindo["n"] == 0  # a vaga voltou

    asyncio.run(rodar())


class _PoolSemThread:
    """Pool que não consegue criar thread (ex.: sem memória)."""

    def __init__(self, *args, **kwargs):
        pass

    def submit(self, *args, **kwargs):
        raise RuntimeError("can't start new thread")


def test_falha_ao_criar_thread_devolve_a_vaga_do_abrir(ambiente, monkeypatch):
    cfg, dir_pasta = ambiente
    monkeypatch.setattr(server, "ThreadPoolExecutor", _PoolSemThread)
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())
    abrindo = mcp._editor["abrindo"]
    abrir_sem_bloquear = mcp._editor["abrir_sem_bloquear"]

    async def rodar():
        for _ in range(server.THREADS_ABRIR * 2):
            with pytest.raises(RuntimeError):
                await abrir_sem_bloquear("legendar", dir_pasta.name, 5.0)
            assert abrindo["n"] == 0

    asyncio.run(rodar())
