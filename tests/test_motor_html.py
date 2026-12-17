"""Motor HTML (Playwright) e compositor: transparência, camada estática, travas e o fluxo do compor."""

import http.server
import json
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest

from editor_reels import camadas, cortes, motor_html, pastas, pipeline, video
from editor_reels.fases import compor as compositor
from tests.conftest import RAIZ, TranscritorFalso

BASE = motor_html.pagina_base(RAIZ / "fontes", RAIZ / "marca")
COR_BASE = (51, 102, 153)


def corpo_texto(total=30, estatico=None, fps=30, extra="", render_extra=""):
    est = "" if estatico is None else f", estaticoAPartir: {estatico}"
    return (f"{extra}\nwindow.CAMADA = {{fps: {fps}, largura: 1080, altura: 1920, totalQuadros: {total}{est},\n"
            "  render(q) { const y = 1000 + Math.max(0, 40 - q * 5);" + render_extra +
            " PALCO.innerHTML = `<rect x='340' y='${y - 150}' width='400' height='200' fill='#FFFFFF'/>"
            "<text x='540' y='${y}' font-family='Inter' font-weight='800' font-size='110' fill='#1B1A18'"
            " text-anchor='middle'>Oi</text>`; } };")


def quadro_rgb(arquivo: Path, t: float) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(arquivo), "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(1920, 1080, 3).astype(int)


def video_solido(destino: Path, segundos=3.0):
    cor = "0x%02x%02x%02x" % COR_BASE
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={cor}:s=1080x1920:r=30:d={segundos}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={segundos}", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(destino)],
                   check=True)


def _camada(cid, inicio, fim, render=None, **kw):
    c = {"id": cid, "tipo": "html", "inicio": inicio, "fim": fim, "z": 10, "mescla": "normal", "opacidade": 1.0,
         "params": {}, **kw}
    return c


# ------------------------------------------------------------------ render


def test_render_transparente_estatico_e_so_ate_o_quadro_parado(tmp_path):
    saida = tmp_path / "c.webm"
    r = motor_html.renderizar(BASE, corpo_texto(total=90, estatico=8), saida)
    assert (r.fps, r.total_quadros, r.quadros_renderizados) == (30, 90, 9)
    assert r.estatico_a_partir == pytest.approx(8 / 30) and r.duracao == 3.0
    info = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                           "stream=nb_read_frames:stream_tags=alpha_mode", "-of", "json", str(saida)],
                          capture_output=True, text=True, check=True)
    stream = json.loads(info.stdout)["streams"][0]
    assert int(stream["nb_read_frames"]) == 9 and stream["tags"]["alpha_mode"] == "1"


def test_hash_muda_com_o_corpo_e_com_a_pagina():
    h = motor_html.hash_render(BASE, "a")
    assert h == motor_html.hash_render(BASE, "a")
    assert h != motor_html.hash_render(BASE, "b") and h != motor_html.hash_render(BASE + " ", "a")
    assert "font/woff2" in BASE and "Space Grotesk" in BASE and "const LOGO_VB" in BASE


@pytest.mark.parametrize("corpo, erro", [
    ("window.CAMADA = 1;", "não definiu window.CAMADA"),
    ("window.CAMADA = {fps: 30, largura: 1080, altura: 1920, totalQuadros: 10};", "render precisa ser"),
    (corpo_texto(fps=24), "12 ou 30"),
    (corpo_texto(total=901), "de 1 a 900"),
    ("window.CAMADA = {fps: 30, largura: 1080, altura: 1920, totalQuadros: true, render(q) {}};", "de 1 a 900"),
    (corpo_texto(total=10, estatico=10), "estaticoAPartir"),
    ("throw new Error('quebrou no corpo')", "quebrou no corpo"),
    (corpo_texto(render_extra=" if (q === 3) throw new Error('quebrou no quadro');"), "Quadro 3: Error: quebrou"),
])
def test_erros_claros(tmp_path, corpo, erro):
    with pytest.raises(motor_html.ErroCamada, match=erro):
        motor_html.renderizar(BASE, corpo, tmp_path / "c.webm")


def test_html_grande_demais(tmp_path):
    with pytest.raises(motor_html.ErroCamada, match="passou de 2 MB"):
        motor_html.renderizar(BASE, "//" + "x" * (2 * 1024 * 1024), tmp_path / "c.webm")


def test_loop_infinito_no_render_da_erro_por_tempo(tmp_path, monkeypatch):
    monkeypatch.setattr(motor_html, "QUADRO_S", 0.5)
    with pytest.raises(motor_html.ErroCamada, match="Quadro 2: passou de"):
        motor_html.renderizar(BASE, corpo_texto(render_extra=" if (q === 2) { while (true) {} }"), tmp_path / "c.webm")


def test_loop_infinito_no_corpo_da_erro_por_tempo(tmp_path, monkeypatch):
    monkeypatch.setattr(motor_html, "ABRIR_S", 1.0)
    with pytest.raises(motor_html.ErroCamada, match="Corpo da camada: passou de"):
        motor_html.renderizar(BASE, "while (true) {}", tmp_path / "c.webm")


def test_render_lento_para_no_prazo_total(tmp_path, monkeypatch):
    monkeypatch.setattr(motor_html, "RENDER_S", 0.6)
    lento = " const t0 = Date.now(); while (Date.now() - t0 < 150) {}"
    with pytest.raises(motor_html.ErroCamada, match="passou de 1 s no quadro"):
        motor_html.renderizar(BASE, corpo_texto(total=60, render_extra=lento), tmp_path / "c.webm")


def test_timer_em_loop_vira_erro_da_camada(tmp_path, monkeypatch):
    monkeypatch.setattr(motor_html, "QUADRO_S", 0.5)
    extra = "setTimeout(() => { while (true) {} }, 0);"
    with pytest.raises(motor_html.ErroCamada, match="passou de|não respondeu ao print"):
        motor_html.renderizar(BASE, corpo_texto(total=5, extra=extra), tmp_path / "c.webm")


def test_memoria_demais_derruba_o_render(tmp_path, monkeypatch):
    monkeypatch.setattr(motor_html, "MEMORIA_MB", 700)
    # 12 buffers de 256 MB preenchidos (fora do heap do V8, então o --max-old-space-size não segura).
    extra = "window.B = []; for (let i = 0; i < 12; i++) window.B.push(new Uint8Array(256 * 1024 * 1024).fill(1));"
    with pytest.raises(motor_html.ErroCamada, match="passou de 700 MB de memória"):
        motor_html.renderizar(BASE, corpo_texto(total=30, extra=extra), tmp_path / "c.webm")


def test_memoria_normal_nao_dispara_o_vigia(tmp_path):
    vigia = motor_html.VigiaMemoria(motor_html.MEMORIA_MB)
    vigia.start()
    motor_html.renderizar(BASE, corpo_texto(total=30), tmp_path / "c.webm")
    vigia.parar()
    vigia.join()
    assert not vigia.estourou and 0 < vigia.pico_mb < motor_html.MEMORIA_MB


def test_prazo_externo_encurta_o_render(tmp_path):
    lento = " const t0 = Date.now(); while (Date.now() - t0 < 150) {}"
    with pytest.raises(motor_html.ErroCamada, match="passou de 1 s no quadro"):
        motor_html.renderizar(BASE, corpo_texto(total=60, render_extra=lento), tmp_path / "c.webm", prazo=0.6)


def test_webrtc_nao_manda_udp(tmp_path):
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(0.1)
    porta = sock.getsockname()[1]
    extra = ("const faltam = ['RTCPeerConnection', 'webkitRTCPeerConnection', 'WebTransport']"
             ".filter(n => typeof window[n] === 'function');"
             "if (faltam.length) throw new Error('API de UDP disponível: ' + faltam.join(','));"
             "try { const pc = new (window.RTCPeerConnection || Object)({iceServers: [{urls: "
             f"'stun:127.0.0.1:{porta}'}}]}}); pc.createDataChannel('x');"
             " pc.createOffer().then(o => pc.setLocalDescription(o)); } catch (e) {}")
    motor_html.renderizar(BASE, corpo_texto(total=30, extra=extra), tmp_path / "c.webm")
    with pytest.raises(socket.timeout):
        sock.recvfrom(2048)
    sock.close()


@pytest.fixture
def servidor_espiao():
    pedidos = []

    class Espiao(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            pedidos.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Espiao)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", pedidos
    srv.shutdown()


def test_rede_bloqueada_nao_faz_a_requisicao(tmp_path, servidor_espiao):
    url, pedidos = servidor_espiao
    extra = (f"fetch('{url}/fetch').catch(() => {{}}); new Image().src = '{url}/img';"
             f"try {{ new WebSocket('{url.replace('http', 'ws')}/ws'); }} catch (e) {{}}")
    render_extra = f" if (q === 0) PALCO.insertAdjacentHTML('beforeend', `<image href='{url}/svg'/>`);"
    r = motor_html.renderizar(BASE, corpo_texto(total=5, extra=extra, render_extra=render_extra), tmp_path / "c.webm")
    assert r.quadros_renderizados == 5
    assert pedidos == []


# ------------------------------------------------------------------ compositor


def test_filtro_normal_estatico_opacidade_e_grao(tmp_path):
    e1 = compositor.Entrada(_camada("c1", 0.4, 2.8), tmp_path / "a.webm", 0.3, True)
    e2 = compositor.Entrada(_camada("c2", 1.0, 5.0, opacidade=0.5), tmp_path / "b.webm", 4.0, False)
    f = compositor.filtro([e1, e2], 4.0, grao=6)
    assert f == ("[1:v]format=rgba,tpad=stop_mode=clone:stop_duration=2.2,setpts=PTS+0.4/TB[c1];"
                 "[0:v][c1]overlay=enable='between(t,0.4,2.8)':eof_action=pass:format=auto[b1];"
                 "[2:v]format=rgba,setpts=PTS+1/TB,colorchannelmixer=aa=0.5[c2];"
                 "[b1][c2]overlay=enable='between(t,1,4)':eof_action=pass:format=auto[b2];"
                 "[b2]noise=alls=6:allf=t,format=yuv420p[vout]")
    # PR B: as mesclas do CSS entram (blend em gbrp); as de cor/matiz continuam de fora.
    com_mescla = compositor.filtro(
        [compositor.Entrada(_camada("c3", 0, 1, mescla="multiply"), tmp_path / "c.webm", 1, False)], 4.0)
    assert "blend=all_mode=multiply" in com_mescla and "alphamerge" in com_mescla
    with pytest.raises(ValueError, match="hue"):
        compositor.filtro([compositor.Entrada(_camada("c3", 0, 1, mescla="hue"), tmp_path / "c.webm", 1, False)],
                          4.0)


def test_transparencia_e_camada_estatica_sobre_cor_solida(tmp_path):
    base = tmp_path / "base.mp4"
    video_solido(base)
    webm = tmp_path / "c.webm"
    r = motor_html.renderizar(BASE, corpo_texto(total=60, estatico=8), webm)
    saida = tmp_path / "saida.mp4"
    entrada = compositor.Entrada(_camada("c1", 0.5, 2.5), webm, r.duracao_arquivo, True)
    compositor.compor(base, saida, [entrada])
    assert video.sondar(saida).tem_audio
    q_base, antes, meio, fim, depois = (quadro_rgb(base, 1.5), quadro_rgb(saida, 0.2), quadro_rgb(saida, 1.0),
                                        quadro_rgb(saida, 2.3), quadro_rgb(saida, 2.8))
    fora = np.s_[:700, :, :]  # longe do texto
    assert np.abs(meio[fora] - q_base[fora]).max() <= 1
    assert np.abs(antes - q_base).max() <= 1 and np.abs(depois - q_base).max() <= 1  # fora do intervalo
    caixa = np.s_[900:1000, 400:680, :]
    assert meio[caixa].mean() > 200 and fim[caixa].mean() > 200  # a caixa branca segue até o fim
    # Parada no último quadro renderizado. O compor usa veryfast (intermediário): o ruído da codificação nas
    # bordas do texto chega a 4 níveis em ~0,2% dos pixels, com média de ~0,01; uma camada que mexesse
    # mudaria a média em dezenas de níveis.
    parada = np.abs(meio[700:1300] - fim[700:1300])
    assert parada.max() <= 6 and parada.mean() < 0.05


# ------------------------------------------------------------------ fluxo do compor


@pytest.fixture
def cortado(ambiente, monkeypatch):
    monkeypatch.setitem(motor_html.GERADORES, "html", lambda c: c["params"]["corpo"])
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    trechos = [cortes.Trecho("take1.mp4", 0.0, 5.8), cortes.Trecho("take2.mp4", 0.0, 4.6)]
    pipeline.cortar(cfg, pasta, trechos, cortes.Opcoes(), "preencher", lambda _: None)
    return cfg, dir_pasta, pasta


def _criar(pasta, inicio, fim, corpo, **kw):
    doc = camadas.ler(pasta)
    c = camadas.montar(doc, "html", inicio, fim, {"corpo": corpo, "descricao": "teste"}, **kw)
    camadas.gravar(pasta, camadas.salvar(doc, c))
    return c["id"]


def test_fluxo_compor_cache_invalidacao_e_limpeza(cortado, monkeypatch):
    cfg, dir_pasta, pasta = cortado
    ed = dir_pasta / "_editor"
    with pytest.raises(ValueError, match="Não há camadas"):
        pipeline.compor(cfg, pasta, lambda _: None)
    _criar(pasta, 0.5, 2.0, corpo_texto(total=45, estatico=8))
    _criar(pasta, 1.0, 99.0, corpo_texto(total=12, fps=12))
    _criar(pasta, 50.0, 60.0, corpo_texto(total=3))
    r = pipeline.exportar_final(cfg, pasta, lambda _: None, limpar=False)
    assert "o compor não rodou" in r["aviso"]
    r = pipeline.compor(cfg, pasta, lambda _: None, grao=4)
    assert r["previa"].endswith("previa-camadas-v1.mp4") and r["base"] == "montagem" and r["grao"] == 4
    assert [linha.split(" ")[0] for linha in r["camadas_aplicadas"]] == ["c1", "c2"]
    assert any("c3" in a and "ficou de fora" in a for a in r["avisos"])
    assert any("c2" in a and "cortada no fim" in a for a in r["avisos"])
    assert any("c2" in a and "acaba em 2.00 s" in a for a in r["avisos"])  # 12 quadros a 12 fps desde 1 s
    assert not any("c1" in a for a in r["avisos"])  # estática segura até o fim
    estado = json.loads((ed / "estado.json").read_text("utf-8"))
    assert estado["etapas"]["compor"]["camadas"] == ["c1", "c2"]
    assert abs(video.sondar(ed / "compor.mp4").duracao - video.sondar(ed / "montado.mp4").duracao) < 0.1
    doc = camadas.ler(pasta)
    assert doc["camadas"][0]["render"]["estatico_a_partir"] == pytest.approx(8 / 30)
    assert "render" not in doc["camadas"][2]
    assert sorted(camadas.arquivos_de_render(pasta)) == sorted(c["render"]["arquivo"] for c in doc["camadas"][:2])

    # Legenda e capa depois do compor (a capa parte do compor); compor de novo invalida as duas, sem
    # renderizar nada de novo (cache).
    pipeline.legendar(cfg, pasta, lambda _: None, estilo="neogen")
    pipeline.fazer_capa(cfg, pasta, lambda _: None)
    assert json.loads((ed / "estado.json").read_text("utf-8"))["capa"]["origem"] == "compor"
    chamadas = []
    original = motor_html.renderizar
    monkeypatch.setattr(motor_html, "renderizar", lambda *a, **k: chamadas.append(1) or original(*a, **k))
    r = pipeline.compor(cfg, pasta, lambda _: None)
    assert chamadas == [] and r["etapas_para_refazer"] == ["legenda", "capa"]
    pipeline.fazer_capa(cfg, pasta, lambda _: None)
    assert (dir_pasta / "previa-camadas-v2.mp4").is_file() and not (dir_pasta / "previa-legenda-v1.mp4").exists()

    # Editar uma camada troca o render dela (o antigo vai embora) e só ela renderiza de novo.
    doc = camadas.ler(pasta)
    antigo = doc["camadas"][0]["render"]["arquivo"]
    editada = camadas.montar(doc, "html", 0.5, 2.0, {"corpo": corpo_texto(total=20, estatico=5)}, cid="c1")
    camadas.gravar(pasta, camadas.salvar(doc, editada))
    pipeline.compor(cfg, pasta, lambda _: None)
    novo = camadas.ler(pasta)["camadas"][0]["render"]["arquivo"]
    assert len(chamadas) == 1 and not (ed / antigo).exists() and (ed / novo).is_file() and novo != antigo

    # Remover tira o render da camada.
    arquivo_c2 = camadas.ler(pasta)["camadas"][1]["render"]["arquivo"]
    r = pipeline.remover_camada(pasta, "c2")
    assert r["removida"] == "c2" and not (ed / arquivo_c2).exists()
    assert [c["id"] for c in pipeline.listar_camadas(pasta)["camadas"]] == ["c1", "c3"]

    # Um cortar novo aponta as camadas para revisar e não apaga nenhuma: a montagem nova só tira o take2,
    # então a c1 (0,5–2,0 s, antes da mudança) segue no lugar e só a c3 (fora da duração) é apontada.
    r = pipeline.cortar(cfg, pasta, [cortes.Trecho("take1.mp4", 0.0, 5.8)], cortes.Opcoes(), "preencher",
                        lambda _: None)
    assert r["camadas_para_revisar"] == ["c3"] and "compor" in r["etapas_para_refazer"]
    assert len(camadas.ler(pasta)["camadas"]) == 2

    # O exportar usa o compor e limpa os renders e o compor.mp4 (com a capa refeita: o cortar a invalidou).
    pipeline.compor(cfg, pasta, lambda _: None)
    pipeline.fazer_capa(cfg, pasta, lambda _: None)
    r = pipeline.exportar_final(cfg, pasta, lambda _: None)
    assert r["etapa_usada"] == "compor"
    assert not (ed / "compor.mp4").exists() and camadas.arquivos_de_render(pasta) == []
    assert (ed / "camadas.json").is_file()  # as camadas ficam; o render volta no próximo compor


def test_camada_que_falha_guarda_o_cache_das_anteriores(cortado, monkeypatch):
    cfg, dir_pasta, pasta = cortado
    _criar(pasta, 0.5, 2.0, corpo_texto(total=10, estatico=5))
    _criar(pasta, 1.0, 2.0, corpo_texto(render_extra=" throw new Error('quebrou');"))
    chamadas = []
    original = motor_html.renderizar
    monkeypatch.setattr(motor_html, "renderizar", lambda *a, **k: chamadas.append(1) or original(*a, **k))
    for _ in range(2):
        with pytest.raises(ValueError, match="Camada c2: Quadro 0: Error: quebrou"):
            pipeline.compor(cfg, pasta, lambda _: None)
    assert len(chamadas) == 3  # a c1 renderiza uma vez só; a c2 tenta nas duas
    c1 = camadas.ler(pasta)["camadas"][0]
    assert c1["render"]["arquivo"] in camadas.arquivos_de_render(pasta)
    assert "compor" not in json.loads((dir_pasta / "_editor" / "estado.json").read_text("utf-8"))["etapas"]


def test_mescla_nao_suportada_falha_antes_de_renderizar(cortado, monkeypatch):
    cfg, _, pasta = cortado
    _criar(pasta, 0.5, 2.0, corpo_texto(total=10))
    # PR B: multiply passou a valer; a logo continua só com mescla normal (regra da marca). Gravada à mão,
    # como num camadas.json editado fora da ferramenta.
    doc = camadas.ler(pasta)
    logo = camadas.montar(doc, "logo", 0.5, 2.0, {"montagem": "horizontal"}, mescla="multiply")
    camadas.gravar(pasta, camadas.salvar(doc, logo))
    monkeypatch.setattr(motor_html, "renderizar", lambda *a, **k: pytest.fail("renderizou antes de validar"))
    with pytest.raises(ValueError, match="Camada c2: a logo usa sempre mescla normal"):
        pipeline.compor(cfg, pasta, lambda _: None)


def test_capa_do_compor_fica_pendente_quando_o_audio_e_refeito(cortado):
    cfg, dir_pasta, pasta = cortado
    _criar(pasta, 0.5, 2.0, corpo_texto(total=10, estatico=5))
    pipeline.tratar_audio(cfg, pasta, lambda _: None)
    pipeline.compor(cfg, pasta, lambda _: None)
    pipeline.fazer_capa(cfg, pasta, lambda _: None)
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None)
    assert r["etapas_para_refazer"] == ["compor", "capa"]
    estado = json.loads((dir_pasta / "_editor" / "estado.json").read_text("utf-8"))
    assert estado["capa"]["pendente"] is True and estado["capa"]["origem"] == "compor"


def test_erro_que_nao_e_da_camada_tambem_guarda_o_cache(cortado, monkeypatch):
    cfg, _, pasta = cortado
    _criar(pasta, 0.5, 2.0, corpo_texto(total=10, estatico=5))
    doc = camadas.ler(pasta)
    camadas.gravar(pasta, camadas.salvar(doc, camadas.montar(doc, "html", 1.0, 2.0, {"sem_corpo": True})))
    with pytest.raises(KeyError):
        pipeline.compor(cfg, pasta, lambda _: None)
    c1 = camadas.ler(pasta)["camadas"][0]
    assert c1["render"]["arquivo"] in camadas.arquivos_de_render(pasta)


def test_aviso_quando_as_camadas_mudam_depois_do_compor(cortado):
    cfg, _, pasta = cortado
    _criar(pasta, 0.5, 2.0, corpo_texto(total=10, estatico=5))
    _criar(pasta, 1.0, 2.0, corpo_texto(total=10, estatico=5))
    r = pipeline.legendar(cfg, pasta, lambda _: None)
    assert "o compor não rodou" in r["avisos"][0]
    pipeline.compor(cfg, pasta, lambda _: None)
    r = pipeline.legendar(cfg, pasta, lambda _: None)
    assert "avisos" not in r  # tudo em dia
    pipeline.remover_camada(pasta, "c2")
    r = pipeline.legendar(cfg, pasta, lambda _: None)
    assert "mudaram depois do último compor" in r["avisos"][0]
    r = pipeline.exportar_final(cfg, pasta, lambda _: None, limpar=False)
    assert "mudaram depois do último compor" in r["aviso"] and "exportar de novo" in r["aviso"]
    pipeline.compor(cfg, pasta, lambda _: None)  # editar e voltar a compor zera o aviso
    pipeline.legendar(cfg, pasta, lambda _: None)
    r = pipeline.exportar_final(cfg, pasta, lambda _: None, limpar=False)
    assert r["aviso"] is None
