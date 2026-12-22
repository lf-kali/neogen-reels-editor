"""Achados do teste da 0.4.3 (21/12/2026): ffmpeg morto sem mensagem, Broken pipe que travava o
serviço, dois editores na mesma pasta e a trilha alta no modo constante."""

import asyncio
import json
import os
import signal
import threading
import time
from pathlib import Path

import pytest
from fastmcp import Client

from editor_reels import pastas, server, trava, video
from editor_reels.trabalhos import Gerente
from tests.conftest import TranscritorFalso

# ------------------------------------------------------------------ achado 3: ffmpeg morto


def _filhos_ffmpeg() -> list[int]:
    achados = []
    for nome in os.listdir("/proc"):
        if not nome.isdigit():
            continue
        try:
            stat = Path(f"/proc/{nome}/stat").read_text()
        except OSError:
            continue
        resto = stat[stat.rindex(")") + 2:].split()
        if int(resto[1]) == os.getpid() and "ffmpeg" in stat[stat.index("(") + 1:stat.rindex(")")]:
            achados.append(int(nome))
    return achados


def test_ffmpeg_morto_por_sigkill_diz_o_sinal_e_a_causa(tmp_path):
    """Reproduz o "FFmpeg falhou: " vazio do compor de 18 camadas: o sistema mata o ffmpeg sem que ele
    escreva nada. A mensagem agora diz o sinal e a causa provável."""
    erro = {}

    def rodar():
        try:
            video.rodar(["-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30:d=600", "-c:v", "libx264",
                         "-preset", "ultrafast", "-f", "null", "-"])
        except video.ErroVideo as e:
            erro["msg"] = str(e)

    t = threading.Thread(target=rodar)
    t.start()
    fim = time.monotonic() + 10
    while not (pids := _filhos_ffmpeg()) and time.monotonic() < fim:
        time.sleep(0.05)
    assert pids, "o ffmpeg não começou"
    for pid in pids:
        os.kill(pid, signal.SIGKILL)
    t.join(timeout=10)
    assert "SIGKILL" in erro["msg"] and "falta de memória" in erro["msg"]
    assert "Não escreveu nenhuma mensagem de erro" in erro["msg"]


def test_ffmpeg_com_erro_traz_o_codigo_e_o_fim_do_stderr(tmp_path):
    with pytest.raises(video.ErroVideo) as e:
        video.rodar(["-i", str(tmp_path / "nao-existe.mp4"), str(tmp_path / "s.mp4")])
    assert "código de saída" in str(e.value) and "nao-existe.mp4" in str(e.value)
    assert video.falha("FFmpeg", -15, "").startswith("FFmpeg falhou: foi interrompido por SIGTERM.")


# ------------------------------------------------------------------ achado 4: Broken pipe no Drive


class _Servico:
    """Cliente falso do Drive: files().get/list(...).execute(num_retries=...)."""

    def __init__(self, quebrado: bool):
        self.quebrado, self.retries = quebrado, []

    def files(self):
        return self

    def get(self, **kw):
        return self

    def list(self, **kw):
        return self

    def execute(self, num_retries=0):
        self.retries.append(num_retries)
        if self.quebrado:
            raise BrokenPipeError(32, "Broken pipe")
        return {"id": "p1", "mimeType": pastas.PASTA_MIME, "trashed": False, "files": []}


def test_conexao_quebrada_recria_o_cliente_e_segue():
    principal, criados = _Servico(quebrado=False), []

    def fabrica():
        criados.append(_Servico(quebrado=False))
        return criados[-1]

    pasta = pastas.PastaDrive(principal, "p1", fabrica)
    principal.quebrado = True  # a conexão do cliente do abrir morreu (como às 17:22 de 21/12)
    assert pasta.listar() == []
    assert len(criados) == 1 and pasta.svc is criados[0]
    assert principal.retries[-1] == pastas.TENTATIVAS_DRIVE  # o cliente tentou de novo antes


def test_conexao_quebrada_duas_vezes_diz_o_que_caiu():
    pasta = pastas.PastaDrive(_Servico(quebrado=False), "p1", lambda: _Servico(quebrado=True))
    pasta.svc.quebrado = True
    with pytest.raises(pastas.ErroConexaoDrive, match="caiu duas vezes seguidas.*BrokenPipeError"):
        pasta.listar()
    sem_fabrica = pastas.PastaDrive(_Servico(quebrado=False), "p1")
    sem_fabrica.svc.quebrado = True
    with pytest.raises(BrokenPipeError):
        sem_fabrica.listar()


def _esperar(g: Gerente, tid: str) -> dict:
    return g.aguardar(tid, 10)


def test_queda_de_conexao_troca_a_thread_e_o_proximo_trabalho_funciona(tmp_path):
    """Reproduz o achado 4: depois do Broken pipe, todo trabalho novo falhava até reiniciar. Agora o erro
    diz o que caiu e o trabalho seguinte roda numa thread nova."""
    g = Gerente(tmp_path)
    threads = []

    def caiu(_):
        threads.append(threading.current_thread())
        raise pastas.ErroConexaoDrive("A conexão com o Drive caiu duas vezes seguidas") from BrokenPipeError(32, "x")

    def funciona(_):
        threads.append(threading.current_thread())
        return {"ok": True}

    t1 = _esperar(g, g.iniciar("legendar", "p", caiu)["id"])
    assert t1["estado"] == "erro" and "conexão caída" in t1["erro"] and "noutra thread" in t1["erro"]
    t2 = _esperar(g, g.iniciar("remover_camada", "p", funciona)["id"])
    assert t2["estado"] == "concluido" and threads[0] is not threads[1]
    t3 = _esperar(g, g.iniciar("remover_camada", "p", funciona)["id"])
    assert t3["estado"] == "concluido" and threads[2] is threads[1]  # sem queda, a thread fica


def test_erro_comum_nao_troca_a_thread(tmp_path):
    g = Gerente(tmp_path)
    threads = []

    def falha(_):
        threads.append(threading.current_thread())
        raise ValueError("camada c9 não existe")

    for _ in range(2):
        t = _esperar(g, g.iniciar("remover_camada", "p", falha)["id"])
        assert t["erro"] == "camada c9 não existe"
    assert threads[0] is threads[1]


def test_um_trabalho_de_cada_vez_mesmo_trocando_a_thread(tmp_path):
    g = Gerente(tmp_path)
    rodando, maximo, trava_ = [0], [0], threading.Lock()

    def devagar(_):
        with trava_:
            rodando[0] += 1
            maximo[0] = max(maximo[0], rodando[0])
        time.sleep(0.2)
        with trava_:
            rodando[0] -= 1
        raise ConnectionResetError("caiu")  # troca a thread a cada trabalho

    ids = [g.iniciar("compor", "p", devagar)["id"] for _ in range(3)]
    for tid in ids:
        assert _esperar(g, tid)["estado"] == "erro"
    assert maximo[0] == 1


# ------------------------------------------------------------------ trava por pasta


def _gravar_trava(dir_pasta: Path, **t):
    (dir_pasta / "_editor").mkdir(exist_ok=True)
    (dir_pasta / "_editor" / trava.ARQ_TRAVA).write_text(json.dumps(t), "utf-8")


def _ler_trava(dir_pasta: Path) -> dict:
    return json.loads((dir_pasta / "_editor" / trava.ARQ_TRAVA).read_text("utf-8"))


def test_trava_de_outro_editor_recusa_e_vence_sozinha(tmp_path):
    (tmp_path / "r1").mkdir()
    pasta = pastas.PastaLocal(tmp_path, "r1")
    agora = time.time()
    pc = "https://pc.tailc92c83.ts.net"
    _gravar_trava(tmp_path / "r1", dono=pc, tipo="compor", desde=agora - 60, renovada=agora - 10, liberada=False)
    with pytest.raises(trava.PastaOcupada, match="editor do PC.*trabalho compor"):
        trava.conferir(pasta, "https://editor-reels-1.southamerica-east1.run.app")
    trava.conferir(pasta, pc)  # o próprio dono passa
    trava.conferir(pasta, "outro", agora=agora + trava.VALIDADE_S)  # vencida
    _gravar_trava(tmp_path / "r1", dono=pc, tipo="compor", desde=agora, renovada=agora, liberada=True)
    trava.conferir(pasta, "outro")  # liberada


def test_segurar_grava_renova_e_libera(tmp_path, monkeypatch):
    monkeypatch.setattr(trava, "RENOVAR_S", 0.05)
    (tmp_path / "r1").mkdir()
    pasta = pastas.PastaLocal(tmp_path, "r1")
    with trava.segurar(pasta, "eu", "cortar"):
        t = _ler_trava(tmp_path / "r1")
        assert (t["dono"], t["tipo"], t["liberada"]) == ("eu", "cortar", False)
        time.sleep(0.3)
        assert _ler_trava(tmp_path / "r1")["renovada"] > t["renovada"]
        with pytest.raises(trava.PastaOcupada):
            trava.conferir(pasta, "outro")
    assert _ler_trava(tmp_path / "r1")["liberada"] is True
    with pytest.raises(RuntimeError, match="erro no bloco"):  # libera mesmo com erro
        with trava.segurar(pasta, "eu", "cortar"):
            raise RuntimeError("erro no bloco")
    assert _ler_trava(tmp_path / "r1")["liberada"] is True


def test_ferramenta_recusa_pasta_travada_por_outro_editor(ambiente):
    cfg, dir_pasta = ambiente
    agora = time.time()
    _gravar_trava(dir_pasta, dono="https://editor-reels-165378485831.southamerica-east1.run.app",
                  tipo="legendar", desde=agora, renovada=agora, liberada=False)
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())

    async def rodar():
        async with Client(mcp) as c:
            res = await c.call_tool("remover_camada", {"pasta_id": dir_pasta.name, "id": "c1",
                                                       "esperar_segundos": 30}, raise_on_error=False)
            d = res.structured_content or json.loads(res.content[0].text)
            assert d["estado"] == "erro" and "editor do Cloud Run" in d["erro"] and "legendar" in d["erro"]
            _gravar_trava(dir_pasta, dono="x", tipo="legendar", desde=agora, renovada=agora, liberada=True)
            res = await c.call_tool("remover_camada", {"pasta_id": dir_pasta.name, "id": "c1",
                                                       "esperar_segundos": 30}, raise_on_error=False)
            d = res.structured_content or json.loads(res.content[0].text)
            assert "em uso" not in (d.get("erro") or "")  # liberada: o trabalho roda (e reclama do c1)
            assert _ler_trava(dir_pasta)["liberada"] is True and _ler_trava(dir_pasta)["tipo"] == "remover_camada"

    asyncio.run(rodar())


# ------------------------------------------------------------------ correções da 1ª revisão


class _DriveMemoria:
    """Drive falso com arquivos de verdade (em memória), compartilhados entre clientes."""

    def __init__(self, arquivos: list, quebrar_create_depois: bool = False):
        self.arquivos, self.quebrar = arquivos, quebrar_create_depois

    def files(self):
        return self

    def _pedido(self, fazer):
        class Pedido:
            def execute(_, num_retries=0):
                return fazer()
        return Pedido()

    def get(self, **kw):
        return self._pedido(lambda: {"id": "p1", "mimeType": pastas.PASTA_MIME, "trashed": False})

    def list(self, q="", **kw):
        import re
        nome = re.search(r"name = '([^']*)'", q)
        achados = [f for f in self.arquivos if not nome or f["name"] == nome.group(1)]
        return self._pedido(lambda: {"files": [dict(f) for f in achados]})

    def create(self, body, **kw):
        def fazer():
            f = {"id": f"f{len(self.arquivos) + 1}", "name": body["name"], "modifiedTime": "1"}
            self.arquivos.append(f)
            if self.quebrar:  # o Drive gravou, mas a resposta não chegou
                raise BrokenPipeError(32, "Broken pipe")
            return f
        return self._pedido(fazer)

    def update(self, fileId, **kw):
        def fazer():
            f = next(f for f in self.arquivos if f["id"] == fileId)
            f["modifiedTime"] = str(int(f["modifiedTime"]) + 1)
            return f
        return self._pedido(fazer)


def test_create_que_caiu_depois_de_gravar_nao_duplica(tmp_path):
    arquivos = []
    pasta = pastas.PastaDrive(_DriveMemoria(arquivos, quebrar_create_depois=True), "p1",
                              lambda: _DriveMemoria(arquivos))
    local = tmp_path / "01.mp4"
    local.write_bytes(b"x")
    pasta.gravar(local, "01.mp4", "video/mp4")
    pasta._svc.quebrar = False
    assert [f["name"] for f in arquivos] == ["01.mp4"]  # a nova tentativa atualizou, não criou outro
    pasta2 = pastas.PastaDrive(_DriveMemoria([], quebrar_create_depois=True), "p1", lambda: _DriveMemoria([]))
    pasta2._svc.arquivos = arquivos2 = []
    pasta2._fabrica = lambda: _DriveMemoria(arquivos2)
    pasta2.gravar_json("trava.json", {"a": 1}, sub=None)
    assert [f["name"] for f in arquivos2] == ["trava.json"]


def test_renovacao_atrasada_nao_desfaz_a_liberacao(tmp_path, monkeypatch):
    monkeypatch.setattr(trava, "RENOVAR_S", 0.05)
    (tmp_path / "r1").mkdir()
    pasta = pastas.PastaLocal(tmp_path, "r1")
    gravar = trava._gravar
    em_renovacao = threading.Event()

    def gravar_devagar(p, quem, tipo, desde, liberada=False):
        if threading.current_thread().name == "trava-renovar":
            em_renovacao.set()
            time.sleep(0.4)  # Drive lento no meio da renovação
        gravar(p, quem, tipo, desde, liberada)

    monkeypatch.setattr(trava, "_gravar", gravar_devagar)
    with trava.segurar(pasta, "eu", "compor"):
        assert em_renovacao.wait(5)  # sai do bloco com a renovação no meio da gravação
    time.sleep(0.6)
    assert _ler_trava(tmp_path / "r1")["liberada"] is True


def test_trava_estragada_nao_prende_a_pasta(tmp_path):
    (tmp_path / "r1" / "_editor").mkdir(parents=True)
    pasta = pastas.PastaLocal(tmp_path, "r1")
    for conteudo in ("{", "[]", "null"):
        (tmp_path / "r1" / "_editor" / trava.ARQ_TRAVA).write_text(conteudo, "utf-8")
        trava.conferir(pasta, "eu")
        with trava.segurar(pasta, "eu", "cortar"):
            pass
