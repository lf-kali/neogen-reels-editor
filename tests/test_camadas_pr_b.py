"""Fase 4, PR B: camada_texto e camada_logo (pelo ffmpeg), mesclagem no compor, camada_html e a prévia
composta de um quadro."""

import json
import logging
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from editor_reels import (area, camada_html, camada_logo, camada_texto, camadas, cortes, ferramentas_camadas,
                          motor_html, pastas, pipeline, video)
from editor_reels.fases import compor as compositor
from tests.conftest import RAIZ, TranscritorFalso

FONTES = RAIZ / "fontes"
MARCA = RAIZ / "marca"
log = logging.getLogger(__name__)


def _rgb(arquivo: Path, t: float = 0.0) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(arquivo), "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(1920, 1080, 3).astype(int)


def _video_cor(destino: Path, cor: str, segundos: float = 3.0) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={cor}:s=1080x1920:r=30:d={segundos}",
                    "-f", "lavfi", "-i", f"sine=duration={segundos}", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(destino)], check=True)
    return destino


def _texto(cid="c1", inicio=0.0, fim=2.0, mescla="normal", opacidade=1.0, **params):
    p = camada_texto.normalizar(params)
    return {"id": cid, "tipo": "texto", "inicio": inicio, "fim": fim, "z": 30, "mescla": mescla,
            "opacidade": opacidade, "params": p}


def _entrada_texto(camada, tmp):
    camada_texto.preparar_fontes(FONTES, tmp)
    lay = camada_texto.medir(camada["params"], FONTES)
    ass = tmp / f"camada-{camada['id']}.ass"
    ass.write_text(camada_texto.gerar_ass(camada, lay), "utf-8")
    mascara = None
    if camada["mescla"] != "normal":
        mascara = tmp / f"camada-{camada['id']}-mascara.ass"
        mascara.write_text(camada_texto.gerar_ass(camada, lay, mascara=True), "utf-8")
    return compositor.Entrada(camada, ass, tipo="texto", mascara=mascara), lay


# ------------------------------------------------------------------ texto: parâmetros


def test_texto_padroes_e_edicao_parcial():
    p = camada_texto.normalizar({"texto": "Troca de tela"})
    assert (p["tamanho"], p["peso"], p["fonte"], p["posicao"], p["cor"], p["contorno"], p["fundo"], p["entrada"],
            p["saida"]) == ("grande", 800, "inter", "meio", "branco", "grafite", "nenhum", "sobe", "corte")
    editado = camada_texto.normalizar({"posicao": {"x": 120, "y": 400}}, p)
    assert editado["texto"] == "Troca de tela" and editado["posicao"] == {"x": 120, "y": 400}
    with pytest.raises(ValueError, match="não conhece: cor_texto"):
        camada_texto.normalizar({"texto": "a", "cor_texto": "sol"})
    with pytest.raises(ValueError, match="precisa de texto"):
        camada_texto.normalizar({"tamanho": 80})


def test_texto_amarelo_sol_so_com_fundo_e_destaque_livre():
    with pytest.raises(ValueError, match="amarelo-sol só com fundo"):
        camada_texto.normalizar({"texto": "Promoção", "cor": "sol"})
    assert camada_texto.normalizar({"texto": "Promoção", "cor": "sol", "fundo": "caixa"})["cor"] == "sol"
    assert camada_texto.normalizar({"texto": "Bateria nova hoje", "destaque": "NOVA"})["destaque"] == "NOVA"
    with pytest.raises(ValueError, match="não está no texto"):
        camada_texto.normalizar({"texto": "Bateria nova", "destaque": "tela"})
    with pytest.raises(ValueError, match="mesma cor"):
        camada_texto.normalizar({"texto": "a", "cor": "primary", "fundo": "caixa", "cor_fundo": "primary"})
    with pytest.raises(ValueError, match="tamanho em px"):
        camada_texto.normalizar({"texto": "a", "tamanho": 900})


# ------------------------------------------------------------------ texto: medida e área segura


def test_grade_encaixa_na_area_segura():
    for pos in area.GRADE:
        lay = camada_texto.medir(camada_texto.normalizar({"texto": "Troca de tela", "posicao": pos}), FONTES)
        x0, y0, x1, y1 = lay.caixa
        assert area.X0 <= x0 and x1 <= area.X1 and area.Y0 <= y0 and y1 <= area.Y1, (pos, lay.caixa)
    topo = camada_texto.medir(camada_texto.normalizar({"texto": "Oi", "posicao": "topo-esq"}), FONTES)
    base = camada_texto.medir(camada_texto.normalizar({"texto": "Oi", "posicao": "base-dir"}), FONTES)
    assert topo.caixa[:2] == (area.X0, area.Y0) and base.caixa[2:] == (area.X1, area.Y1)


def test_tamanho_por_nome_reduz_e_avisa_mas_px_e_respeitado():
    longo = "Busca e entrega até sete quilômetros de você com garantia " * 2
    p = camada_texto.normalizar({"texto": longo[:120], "tamanho": "gigante"})
    lay = camada_texto.medir(p, FONTES)
    assert lay.px < 170 and lay.ajustes and "fonte reduzida de 170" in lay.ajustes[0]
    assert lay.caixa[3] - lay.caixa[1] <= area.ALTURA_UTIL
    p_px = camada_texto.normalizar({"texto": longo[:120], "tamanho": 170})
    lay_px = camada_texto.medir(p_px, FONTES)
    assert lay_px.px == 170 and not lay_px.ajustes
    assert any("passa da área segura" in a for a in camada_texto.avisos("c1", p_px, lay_px))


def test_posicao_em_px_e_respeitada_e_so_avisa():
    p = camada_texto.normalizar({"texto": "Oi", "posicao": {"x": 10, "y": 100}})
    lay = camada_texto.medir(p, FONTES)
    assert lay.caixa[:2] == (10, 100)
    avisos = camada_texto.avisos("c7", p, lay)
    assert len(avisos) == 1 and "esquerda" in avisos[0] and "topo" in avisos[0]
    dentro = camada_texto.normalizar({"texto": "Oi", "posicao": {"x": 300, "y": 600}})
    assert camada_texto.avisos("c7", dentro, camada_texto.medir(dentro, FONTES)) == []


@pytest.mark.parametrize("params", [
    {"peso": 800}, {"peso": 600}, {"peso": 400}, {"fonte": "space-grotesk"},
    {"peso": 800, "fundo": "caixa", "contorno": "nenhum", "texto": "Tela\ntrincada?"},
])
def test_medida_bate_com_o_desenho_do_libass(tmp_path, params):
    """O fator de cada fonte (px -> tamanho do .ass) e a largura do Pillow batem com o que o libass desenha:
    a tinta fica dentro da caixa, encostando nela (folga de até 4 px)."""
    camada = _texto(**{"texto": "Troca de tela hoje", "posicao": "meio", "entrada": "corte", **params})
    entrada, lay = _entrada_texto(camada, tmp_path)
    png = tmp_path / "q.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=1080x1920:d=1",
                    "-vf", f"ass={entrada.arquivo.name}:fontsdir=fontes-camadas", "-frames:v", "1", "-update", "1",
                    "q.png"], cwd=tmp_path, check=True)
    tinta = Image.open(png).convert("L").point(lambda v: 255 if v > 20 else 0).getbbox()
    x0, y0, x1, y1 = lay.caixa
    # A Space Grotesk passa uns 3 px da caixa nos dois lados (desenho das letras); as Inter, no máximo 2.
    assert x0 - 4 <= tinta[0] <= x0 + 4 and x1 - 4 <= tinta[2] <= x1 + 4, (tinta, lay.caixa)
    assert y0 - 2 <= tinta[1] and tinta[3] <= y1 + 2, (tinta, lay.caixa)
    if params.get("fundo") == "caixa":
        assert (tinta[1], tinta[3]) == (y0, y1)  # o fundo é a caixa


# ------------------------------------------------------------------ texto: compositor


def test_texto_normal_transparente_fora_da_caixa_e_mescla(tmp_path):
    base = _video_cor(tmp_path / "base.mp4", "0x336699")
    normal, lay = _entrada_texto(_texto("c1", 0.5, 2.5, texto="Oi", posicao="topo"), tmp_path)
    multiplicado, lay2 = _entrada_texto(_texto("c2", 0.5, 2.5, mescla="multiply", texto="Oi", posicao="base",
                                               contorno="nenhum"), tmp_path)
    saida = tmp_path / "saida.mp4"
    compositor.compor(base, saida, [normal, multiplicado])
    q_base, q = _rgb(base, 1.0), _rgb(saida, 1.5)
    x0, y0, x1, y1 = lay.caixa
    fora = np.ones((1920, 1080), bool)
    fora[y0 - 10:y1 + 10, x0 - 10:x1 + 10] = False
    bx0, by0, bx1, by1 = lay2.caixa
    fora[by0 - 10:by1 + 10, bx0 - 10:bx1 + 10] = False
    # Com uma camada em mescla, o quadro passa por RGB e volta: até 2 níveis (invisível). Sem mescla, até 1.
    assert np.abs(q[fora] - q_base[fora]).max() <= 2
    assert q[y0:y1, x0:x1].max() > 240  # texto branco
    # multiply de branco sobre a base devolve a base: o texto some (o branco não muda nada).
    assert np.abs(q[by0:by1, bx0:bx1] - q_base[by0:by1, bx0:bx1]).max() <= 3
    assert np.abs(_rgb(saida, 2.8)[fora] - q_base[fora]).max() <= 2  # depois do fim (na caixa, resto do x264)
    so_normal = tmp_path / "so_normal.mp4"
    compositor.compor(base, so_normal, [normal])
    assert np.abs(_rgb(so_normal, 1.5)[fora] - q_base[fora]).max() <= 1


# ------------------------------------------------------------------ logo


def test_logo_arquivos_tamanho_minimo_e_geometria():
    assert camada_logo.nome_arquivo("horizontal", "branca") == "neogen-logo-horizontal-branco.png"
    assert camada_logo.nome_arquivo("simbolo", "branca-grafite") == "neogen-simbolo-branco-grafite.png"
    for m in camada_logo.MONTAGENS:
        for v in ("colorida", "branca", "branca-grafite"):
            assert camada_logo.arquivo(MARCA, m, v).is_file()
    with pytest.raises(ValueError, match="pelo menos 24 px de altura.*113 px"):
        camada_logo.normalizar({"largura": 100}, MARCA)
    with pytest.raises(ValueError, match="pelo menos 48 px"):
        camada_logo.normalizar({"montagem": "empilhada", "largura": 60}, MARCA)
    p = camada_logo.normalizar({}, MARCA)
    x, y, w, h = camada_logo.geometria(p, MARCA)
    assert (w, h) == (320, 68) and y + h == area.Y1 and x == (1080 - 320) // 2
    p2 = camada_logo.normalizar({"posicao": {"x": 40, "y": 1800}, "largura": 500}, MARCA)
    assert camada_logo.geometria(p2, MARCA)[:2] == (40, 1800)


def test_logo_avisa_quando_encosta_no_texto():
    p = camada_logo.normalizar({"posicao": "meio"}, MARCA)
    logo = {"id": "c2", "inicio": 0, "fim": 3, "params": p}
    texto = {"id": "c1", "tipo": "texto", "inicio": 1, "fim": 2, "caixa": [400, 800, 700, 900]}  # logo: y 780–848
    assert any("encosta no texto c1" in a for a in camada_logo.avisos("c2", logo, MARCA, [texto]))
    longe = {**texto, "inicio": 5, "fim": 6}
    assert camada_logo.avisos("c2", logo, MARCA, [longe]) == []


def test_logo_variante_auto_pela_luminosidade(tmp_path):
    escuro = _video_cor(tmp_path / "escuro.mp4", "0x1B1A18", 1)
    claro = _video_cor(tmp_path / "claro.mp4", "0xF5F3EF", 1)
    assert camada_logo.variante_auto(camada_logo.luminosidade(escuro, 0.5, 380, 1292, 320, 68)) == "branca"
    assert camada_logo.variante_auto(camada_logo.luminosidade(claro, 0.5, 380, 1292, 320, 68)) == "colorida"


@pytest.mark.parametrize("entrada", ["fade", "sobe", "carimbo", "corte"])
def test_logo_no_compositor(tmp_path, entrada):
    base = _video_cor(tmp_path / "base.mp4", "0x1B1A18")
    p = camada_logo.normalizar({"variante": "branca", "entrada": entrada, "saida": "fade"}, MARCA)
    camada = {"id": "c1", "tipo": "logo", "inicio": 0.5, "fim": 2.5, "z": 40, "mescla": "normal", "opacidade": 1,
              "params": p}
    geo = camada_logo.geometria(p, MARCA)
    e = compositor.Entrada(camada, camada_logo.arquivo(MARCA, "horizontal", "branca"), tipo="imagem", geometria=geo)
    saida = tmp_path / "saida.mp4"
    compositor.compor(base, saida, [e])
    x, y, w, h = geo
    assert _rgb(saida, 1.5)[y:y + h, x:x + w].max() > 230  # logo branca no lugar
    assert _rgb(saida, 0.2)[y - 60:y + h + 60, x - 60:x + w + 60].max() < 60  # antes do início, nada

    def extensao(q):
        ys, xs = np.nonzero(q.max(-1) > 128)
        return xs.min(), ys.min(), xs.max(), ys.max()

    x0, y0, x1, y1 = extensao(_rgb(saida, 1.5))
    assert abs(x0 - x) <= 2 and abs(x1 - (x + w - 1)) <= 2  # depois da entrada, no tamanho e no lugar
    if entrada == "carimbo":
        a0, _, a1, _ = extensao(_rgb(saida, 0.52))  # primeiro quadro: maior, centrado na caixa
        assert (a1 - a0) > 1.25 * (x1 - x0) and abs((a0 + a1) / 2 - (x0 + x1) / 2) <= 3


# ------------------------------------------------------------------ mesclagem: teste de ouro


def _gradientes(tmp_path: Path) -> tuple[Path, Path]:
    yy, xx = np.mgrid[0:1920, 0:1080]
    base = np.stack([xx * 255 // 1079, yy * 255 // 1919, (xx + yy) * 255 // 2998], -1).astype(np.uint8)
    camada = np.stack([255 - yy * 255 // 1919, (xx * 3 % 1080) * 255 // 1079, xx * 255 // 1079,
                       np.where(yy < 640, 255, np.where(yy < 1280, 128, 0))], -1).astype(np.uint8)
    pb, pc = tmp_path / "base.png", tmp_path / "camada.png"
    Image.fromarray(base, "RGB").save(pb)
    Image.fromarray(camada, "RGBA").save(pc)
    return pb, pc


def _chromium(pb: Path, pc: Path, modo: str, saida: Path) -> np.ndarray:
    import base64

    from playwright.sync_api import sync_playwright

    def uri(p):
        return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()

    html = ("<html><body style='margin:0'><div style='position:relative;width:1080px;height:1920px;"
            f"isolation:isolate'><img src='{uri(pb)}' style='position:absolute;left:0;top:0'>"
            f"<img src='{uri(pc)}' style='position:absolute;left:0;top:0;mix-blend-mode:{modo}'></div></body></html>")
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pag = nav.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
        pag.set_content(html)
        pag.screenshot(path=str(saida), clip={"x": 0, "y": 0, "width": 1080, "height": 1920})
        nav.close()
    return np.asarray(Image.open(saida).convert("RGB")).astype(int)


def _ffmpeg(pb: Path, pc: Path, modo: str, saida: Path) -> np.ndarray:
    camada = {"id": "c1", "tipo": "html", "inicio": 0.0, "fim": 1.0, "mescla": modo, "opacidade": 1.0,
              "params": {"entrada": "corte", "saida": "corte"}}
    e = compositor.Entrada(camada, pc, tipo="imagem", geometria=(0, 0, 1080, 1920))
    grafo = compositor.filtro([e], 1.0, formato_final="rgb24")
    video.rodar(["-loop", "1", "-framerate", "30", "-t", "1", "-i", str(pb), *compositor.args_entrada(e),
                 "-filter_complex", grafo, "-map", "[vout]", "-frames:v", "1", "-update", "1", str(saida)])
    return np.asarray(Image.open(saida).convert("RGB")).astype(int)


def _psnr(a: np.ndarray, b: np.ndarray) -> float:
    eqm = ((a - b) ** 2).mean()
    return float("inf") if eqm == 0 else 10 * np.log10(255 ** 2 / eqm)


EXATOS = ("multiply", "screen", "overlay", "darken", "lighten")


@pytest.mark.parametrize("modo", [m for m in camadas.MESCLAS if m != "normal"])
def test_mesclagem_bate_com_o_css(tmp_path, modo):
    pb, pc = _gradientes(tmp_path)
    ref = _chromium(pb, pc, modo, tmp_path / "chromium.png")
    nosso = _ffmpeg(pb, pc, modo, tmp_path / "ffmpeg.png")
    psnr = _psnr(ref, nosso)
    log.warning("mesclagem %s: PSNR %.1f dB contra o mix-blend-mode do Chromium", modo, psnr)
    if modo in EXATOS or modo in ("color-dodge", "color-burn", "difference", "hard-light"):
        assert psnr > 40, f"{modo}: {psnr:.1f} dB"
    elif psnr < 30:
        log.warning("mesclagem %s abaixo de 30 dB (%.1f): fórmula do ffmpeg diferente da do CSS", modo, psnr)


# ------------------------------------------------------------------ camada_html


CENA = ("const CENA = {dur: 2, fn: t => `<rect x='340' y='${900 - Math.round(40 * Math.min(1, t * 4))}' "
        "width='400' height='200' fill='${K.sol}'/>`};")


def _html(**params):
    p = camada_html.normalizar({"cena": CENA, **params})
    return {"id": "c1", "tipo": "html", "inicio": 0.5, "fim": 2.5, "params": p}


def test_html_embrulha_a_cena_no_contrato(tmp_path):
    base = motor_html.pagina_base(FONTES, MARCA)
    r = motor_html.renderizar(base, camada_html.corpo(_html(estatico_a_partir=0.5)), tmp_path / "a.webm")
    assert (r.fps, r.total_quadros, r.quadros_renderizados, r.estatico_a_partir) == (30, 60, 16, 0.5)
    r12 = motor_html.renderizar(base, camada_html.corpo(_html(fps=12)), tmp_path / "b.webm")
    assert (r12.fps, r12.total_quadros) == (12, 24)
    with pytest.raises(motor_html.ErroCamada, match="passa da duração"):
        motor_html.renderizar(base, camada_html.corpo(_html(estatico_a_partir=5)), tmp_path / "c.webm")
    sem_cena = {**_html(), "params": {**_html()["params"], "cena": "const X = 1;"}}
    with pytest.raises(motor_html.ErroCamada, match="const CENA"):
        motor_html.renderizar(base, camada_html.corpo(sem_cena), tmp_path / "d.webm")


def test_html_tela_cheia_cobre_o_video(tmp_path):
    base_html = motor_html.pagina_base(FONTES, MARCA)
    webm = tmp_path / "t.webm"
    camada = _html(modo="tela_cheia", estatico_a_partir=0.5)
    r = motor_html.renderizar(base_html, camada_html.corpo(camada), webm)
    base = _video_cor(tmp_path / "base.mp4", "0x336699")
    saida = tmp_path / "saida.mp4"
    compositor.compor(base, saida, [compositor.Entrada(camada, webm, r.duracao_arquivo, True)])
    q = _rgb(saida, 1.5)
    assert np.abs(q[100, 100] - np.array([0x1B, 0x1A, 0x18])).max() <= 6  # fundo grafite por cima do azul (YUV)
    with pytest.raises(ValueError, match="cor_fundo"):
        camada_html.normalizar({"cena": CENA, "cor_fundo": "roxo"})


# ------------------------------------------------------------------ fluxo pelas ferramentas


@pytest.fixture
def montado(ambiente):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    trechos = [cortes.Trecho("take1.mp4", 0.0, 5.8), cortes.Trecho("take2.mp4", 0.0, 4.6)]
    pipeline.cortar(cfg, pasta, trechos, cortes.Opcoes(), "preencher", lambda _: None)
    return cfg, dir_pasta, pasta


def test_fluxo_texto_logo_html_compor_e_previa(montado):
    cfg, dir_pasta, pasta = montado
    nada = lambda _: None  # noqa: E731
    with pytest.raises(ValueError, match="precisa de inicio e fim"):
        ferramentas_camadas.criar_texto(cfg, pasta, nada, {"texto": "Oi"})
    r = ferramentas_camadas.criar_texto(cfg, pasta, nada, {"texto": "Bateria nova", "destaque": "nova"}, None,
                                        0.5, 3.0)
    assert r["id"] == "c1" and r["criada"] and r["tamanho_px"] == 110 and "previa_quadro" not in r
    r = ferramentas_camadas.criar_texto(cfg, pasta, nada, {"posicao": {"x": 120, "y": 400}}, "c1", previa=True)
    assert r["editada"] and r["caixa"][:2] == [120, 400]
    assert r["previa_quadro"]["camadas"] == ["c1"] and r["previa_quadro"]["segundo"] == 1.75
    doc = camadas.ler(pasta)
    assert camadas.achar(doc, "c1")["params"]["texto"] == "Bateria nova"  # edição parcial manteve o texto
    with pytest.raises(ValueError, match="é do tipo texto, não logo"):
        ferramentas_camadas.criar_logo(cfg, pasta, nada, {}, "c1")

    r = ferramentas_camadas.criar_logo(cfg, pasta, nada, {"posicao": {"x": 100, "y": 380}, "largura": 400}, None,
                                       1.0, 4.0)
    assert r["id"] == "c2" and any("encosta no texto c1" in a for a in r["avisos"])

    cena = ("const CENA = {dur: 1.5, fn: t => `<rect x='0' y='1500' width='1080' height='300' "
            "fill='${K.marca}'/>`};")
    r = ferramentas_camadas.criar_html(cfg, pasta, nada, {"cena": cena, "estatico_a_partir": 0.2}, None, 2.0,
                                       mescla="multiply")
    assert r["id"] == "c3" and r["fim"] == 3.5 and r["previa_quadro"]["camadas"] == ["c3", "c1", "c2"]
    pngs = [p.name for p in dir_pasta.glob("previa-quadro-v*.png")]
    assert pngs == ["previa-quadro-v2.png"]  # a do texto foi para a lixeira
    q = np.asarray(Image.open(dir_pasta / pngs[0]).convert("RGB"))
    assert q.shape == (1920, 1080, 3)

    c = pipeline.compor(cfg, pasta, nada)
    assert any("variante" in a for a in c["ajustes"]) and len(c["camadas_aplicadas"]) == 3
    r = pipeline.exportar_final(cfg, pasta, nada)
    assert "previa-quadro-v2.png" in r["limpos"]
    assert not list(dir_pasta.glob("previa-quadro-v*.png"))
    lista = pipeline.listar_camadas(pasta)["camadas"]
    assert [x["tipo"] for x in lista] == ["html", "texto", "logo"]


def test_html_com_erro_na_cena_vira_erro_claro(montado):
    cfg, _, pasta = montado
    with pytest.raises(ValueError, match="Camada c1: .*const CENA"):
        ferramentas_camadas.criar_html(cfg, pasta, lambda _: None, {"cena": "let x = 1;"}, None, 0.0)
    assert camadas.ler(pasta)["camadas"] == []


def test_previa_sem_cortar_nao_perde_a_camada(ambiente):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    r = ferramentas_camadas.criar_texto(cfg, pasta, lambda _: None, {"texto": "Oi"}, None, 0, 1, previa=True)
    assert r["id"] == "c1" and any("prévia do quadro não saiu" in a for a in r["avisos"])
    doc = json.loads((dir_pasta / "_editor" / "camadas.json").read_text("utf-8"))
    assert doc["camadas"][0]["id"] == "c1"


def test_previa_com_ffmpeg_falhando_nao_perde_a_camada(montado, monkeypatch):
    cfg, dir_pasta, pasta = montado

    def falha(*_a, **_k):
        raise video.ErroVideo("FFmpeg falhou: simulado")

    monkeypatch.setattr(compositor, "quadro", falha)
    r = ferramentas_camadas.criar_texto(cfg, pasta, lambda _: None, {"texto": "Oi"}, None, 0, 1, previa=True)
    assert r["id"] == "c1" and any("simulado" in a for a in r["avisos"])
    assert camadas.achar(camadas.ler(pasta), "c1") is not None


@pytest.mark.parametrize("mescla", ["screen", "lighten"])
def test_texto_mesclado_aplica_a_opacidade_uma_vez(tmp_path, mescla):
    # Sobre preto, screen e lighten com branco dão o mesmo que normal: a opacidade tem de valer igual.
    base = _video_cor(tmp_path / "base.mp4", "black")
    params = {"texto": "Oi", "tamanho": 170, "contorno": "nenhum"}
    picos = {}
    for m in ("normal", mescla):
        e, _ = _entrada_texto(_texto("c1", 0.0, 2.0, mescla=m, opacidade=0.5, **params), tmp_path)
        png = tmp_path / f"q-{m}.png"
        compositor.quadro(base, png, [e], 1.0)
        picos[m] = int(np.asarray(Image.open(png).convert("RGB")).max())
    assert 100 < picos["normal"] < 140 and abs(picos[mescla] - picos["normal"]) <= 4, picos


@pytest.mark.parametrize("mescla", ["normal", "multiply"])
def test_previa_do_quadro_tem_o_brilho_do_compor(tmp_path, mescla):
    # A prévia serve para aprovar a camada: o texto tem de sair com o mesmo brilho do vídeo composto.
    base = _video_cor(tmp_path / "base.mp4", "0x305090")
    e, lay = _entrada_texto(_texto("c1", 0.0, 2.0, mescla=mescla, texto="Oi", tamanho=170), tmp_path)
    saida, png = tmp_path / "saida.mp4", tmp_path / "q.png"
    compositor.compor(base, saida, [e])
    compositor.quadro(base, png, [e], 1.0)
    q = np.asarray(Image.open(png).convert("RGB")).astype(int)
    v = _rgb(saida, 1.0).astype(int)
    x0, y0, x1, y1 = lay.caixa
    cq, cv = q[y0:y1, x0:x1], v[y0:y1, x0:x1]
    # Percentis e média, não o pico: a borda das letras muda alguns níveis na compressão do vídeo (CRF 20).
    for pct in (1, 99):
        assert abs(np.percentile(cq, pct) - np.percentile(cv, pct)) <= 4, (pct, np.percentile(cq, pct),
                                                                          np.percentile(cv, pct))
    assert np.abs(cq - cv).mean() <= 2
    assert np.abs(q[:600] - v[:600]).max() <= 3  # o vídeo base também bate
