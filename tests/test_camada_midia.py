"""camada_midia (fase 4, PR D): vídeo ou foto de broll/ (ou PNG de marca/) por cima do vídeo, pelo ffmpeg."""

import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from editor_reels import camada_midia, camadas, cortes, ferramentas_camadas, pastas, pipeline
from editor_reels.fases import compor as compositor
from tests.conftest import RAIZ, TranscritorFalso

MARCA = RAIZ / "marca"
LOGO = "marca/neogen-logo-horizontal-branco.png"


def _rgb(arquivo: Path, t: float = 0.0) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(arquivo), "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(1920, 1080, 3).astype(int)


def _video_cor(destino: Path, cor: str, segundos: float = 3.0, tamanho: str = "1080x1920") -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={cor}:s={tamanho}:r=30:d={segundos}",
                    "-f", "lavfi", "-i", f"sine=duration={segundos}", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(destino)], check=True)
    return destino


def _foto(destino: Path, cor: str, tamanho=(800, 600)) -> Path:
    Image.new("RGB", tamanho, cor).save(destino)
    return destino


def _camada(p: dict, inicio=0.5, fim=2.5, mescla="normal", opacidade=1.0) -> dict:
    return {"id": "c1", "tipo": "midia", "inicio": inicio, "fim": fim, "z": 15, "mescla": mescla,
            "opacidade": opacidade, "params": p}


def _entrada(camada: dict, local: Path, tmp: Path, ganhos=None, lut=None) -> compositor.Entrada:
    p = camada["params"]
    origem = camada_midia.tamanho_origem(local, camada_midia.eh_foto(p) or camada_midia.eh_marca(p))
    geo = camada_midia.geometria(p, origem)
    mascara = camada_midia.gerar_mascara(tmp / "mascara.png", geo[2], geo[3], p["raio"]) if p["raio"] else None
    info = {"origem": origem, **({"ganhos": ganhos, "lut": str(lut)} if ganhos else {})}
    return compositor.Entrada(camada, local, tipo="midia", mascara=mascara, geometria=geo, midia=info)


# ------------------------------------------------------------------ parâmetros


def test_padroes_validacao_e_edicao_parcial():
    p = camada_midia.normalizar({"arquivo": "peca.jpg"})
    assert p == {"arquivo": "peca.jpg", "inicio_no_arquivo": 0.0, "largura": 720, "posicao": "topo", "raio": 24,
                 "borda": "nenhuma", "entrada": "fade", "saida": "fade"}
    editada = camada_midia.normalizar({"raio": 0}, p)
    assert editada["arquivo"] == "peca.jpg" and editada["raio"] == 0
    assert camada_midia.normalizar({}, editada, {"raio"})["raio"] == 24
    for ruim, msg in [({"arquivo": "a.gif"}, "use vídeo"), ({"arquivo": "../a.mp4"}, "sem pasta"), ({"arquivo": "marca/x.svg"}, "só entram os PNGs"),
                      ({"arquivo": "marca/sub/x.png"}, "só entram os PNGs"),
                      ({"arquivo": "a.mp4", "borda": {"cor": "roxo", "espessura": 4}}, "borda.cor"),
                      ({"arquivo": "a.mp4", "borda": {"cor": "branco"}}, "cor, espessura"),
                      ({"arquivo": "a.mp4", "largura": 4}, "largura"), ({"arquivo": "a.mp4", "saida": "sobe"}, "saida"),
                      ({"arquivo": "a.mp4", "cor": "x"}, "não conhece")]:
        with pytest.raises(ValueError, match=msg):
            camada_midia.normalizar(ruim)
    with pytest.raises(ValueError, match="precisa de arquivo"):
        camada_midia.normalizar({"largura": 500})


def test_geometria_segue_a_proporcao_e_a_borda():
    p = camada_midia.normalizar({"arquivo": "a.mp4", "largura": 721, "borda": {"cor": "branco", "espessura": 6}})
    assert camada_midia.tamanho(p, (1920, 1080)) == (720, 404)  # pares, altura pela proporção 16:9
    x, y, w, h = camada_midia.geometria(p, (1920, 1080))
    assert (w, h) == (732, 416) and x == (1080 - 732) // 2 and y == 269  # topo da área segura
    fora = camada_midia.normalizar({"arquivo": "a.mp4", "posicao": {"x": 10, "y": 1700}})
    assert camada_midia.geometria(fora, (1920, 1080))[:2] == (10, 1700)  # px respeitado à risca
    assert camada_midia.avisos("c1", fora, (1920, 1080))


def test_mascara_tem_cantos_transparentes(tmp_path):
    m = np.asarray(Image.open(camada_midia.gerar_mascara(tmp_path / "m.png", 200, 100, 30)))
    assert m[0, 0] == 0 and m[50, 100] == 255 and m[0, 100] == 255 and m[50, 0] == 255


# ------------------------------------------------------------------ compositor


@pytest.mark.parametrize("entrada", ["fade", "sobe", "carimbo", "corte"])
def test_foto_com_borda_e_cantos_no_compositor(tmp_path, entrada):
    base = _video_cor(tmp_path / "base.mp4", "black")
    foto = _foto(tmp_path / "azul.png", (0, 0, 255))
    p = camada_midia.normalizar({"arquivo": "azul.png", "raio": 60, "entrada": entrada,
                                 "borda": {"cor": "branco", "espessura": 8}})
    e = _entrada(_camada(p), foto, tmp_path)
    saida = tmp_path / "saida.mp4"
    compositor.compor(base, saida, [e])
    x, y, w, h = e.geometria
    q = _rgb(saida, 1.5)
    assert q[y + h // 2, x + w // 2, 2] > 200 and q[y + h // 2, x + w // 2, 0] < 60  # foto azul no meio
    assert q[y + h // 2, x + 3].min() > 200  # borda branca na lateral
    assert q[y + 4, x + 4].max() < 40  # canto arredondado: o vídeo base aparece
    assert q[y + h + 20, x + w // 2].max() < 40  # abaixo da caixa, nada
    assert _rgb(saida, 0.2)[y + h // 2, x + w // 2].max() < 40  # antes do início, nada


def test_png_de_marca_mantem_a_transparencia_e_nao_recebe_cor(tmp_path):
    base = _video_cor(tmp_path / "base.mp4", "0x1B1A18")
    p = camada_midia.normalizar({"arquivo": LOGO, "largura": 480, "raio": 0, "posicao": {"x": 300, "y": 700}})
    local = MARCA / camada_midia.nome_marca(p)
    e = _entrada(_camada(p), local, tmp_path, ganhos=(2.0, 2.0, 2.0), lut=tmp_path / "nao-existe.cube")
    saida = tmp_path / "saida.mp4"
    compositor.compor(base, saida, [e])  # sem LUT no filtro: o arquivo inexistente não é lido
    x, y, w, h = e.geometria
    q = _rgb(saida, 1.5)[y:y + h, x:x + w]
    assert q.max() > 230  # a logo branca aparece
    assert (q.max(-1) < 60).mean() > 0.3  # e o fundo dela continua transparente (vídeo escuro por baixo)


def test_video_de_broll_recebe_a_cor_e_comeca_no_ponto_pedido(tmp_path):
    from editor_reels.fases import cor
    base = _video_cor(tmp_path / "base.mp4", "black")
    clipe = _video_cor(tmp_path / "clipe.mp4", "0x404040", 4.0, "1280x720")
    lut = tmp_path / "lut.cube"
    cor.misturar_cube(cor.LUT_PADRAO, 1.0, lut)
    p = camada_midia.normalizar({"arquivo": "clipe.mp4", "inicio_no_arquivo": 1.0, "raio": 0})
    sem = _entrada(_camada(p), clipe, tmp_path)
    com = _entrada(_camada(p), clipe, tmp_path, ganhos=(1.2, 1.2, 1.2), lut=lut)
    s1, s2 = tmp_path / "sem.mp4", tmp_path / "com.mp4"
    compositor.compor(base, s1, [sem])
    compositor.compor(base, s2, [com])
    x, y, w, h = sem.geometria
    assert _rgb(s2, 1.5)[y + h // 2, x + w // 2].mean() > _rgb(s1, 1.5)[y + h // 2, x + w // 2].mean() + 5


def test_marca_so_com_mescla_normal():
    p = camada_midia.normalizar({"arquivo": LOGO})
    with pytest.raises(ValueError, match="marca/ usa sempre mescla normal"):
        compositor.validar_mesclas([_camada(p, mescla="screen")])


# ------------------------------------------------------------------ fluxo pelas ferramentas


@pytest.fixture
def montado(ambiente):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    trechos = [cortes.Trecho("take1.mp4", 0.0, 5.8), cortes.Trecho("take2.mp4", 0.0, 4.6)]
    pipeline.cortar(cfg, pasta, trechos, cortes.Opcoes(), "preencher", lambda _: None)
    (dir_pasta / "broll").mkdir()
    _foto(dir_pasta / "broll" / "peca.jpg", (200, 40, 40), (1000, 1000))
    _video_cor(dir_pasta / "broll" / "curto.mp4", "green", 2.0, "1280x720")
    return cfg, dir_pasta, pasta


def test_fluxo_midia_compor(montado):
    cfg, dir_pasta, pasta = montado
    nada = lambda _: None  # noqa: E731
    with pytest.raises(ValueError, match="Não achei 'x.jpg' em broll/. Arquivos: curto.mp4, peca.jpg"):
        ferramentas_camadas.criar_midia(cfg, pasta, nada, {"arquivo": "x.jpg"}, None, 0.5, 2.0)
    with pytest.raises(ValueError, match="passa do fim do arquivo"):
        ferramentas_camadas.criar_midia(cfg, pasta, nada, {"arquivo": "curto.mp4", "inicio_no_arquivo": 1.0}, None,
                                        0.5, 3.0)
    with pytest.raises(ValueError, match="não está em marca/"):
        ferramentas_camadas.criar_midia(cfg, pasta, nada, {"arquivo": "marca/nao-existe.png"}, None, 0.5, 2.0)
    with pytest.raises(ValueError, match="marca/ usa sempre mescla normal"):
        ferramentas_camadas.criar_midia(cfg, pasta, nada, {"arquivo": LOGO}, None, 0.5, 2.0, mescla="screen")

    r = ferramentas_camadas.criar_midia(cfg, pasta, nada, {"arquivo": "peca.jpg", "largura": 600}, None, 0.5, 3.0,
                                        previa=True)
    assert r["id"] == "c1" and r["caixa"] == [240, 269, 840, 869] and r["previa_quadro"]["camadas"] == ["c1"]
    r = ferramentas_camadas.criar_midia(cfg, pasta, nada, {"raio": 0}, "c1")
    assert r["editada"] and camadas.achar(camadas.ler(pasta), "c1")["params"]["largura"] == 600
    r = ferramentas_camadas.criar_midia(cfg, pasta, nada, {"arquivo": LOGO, "largura": 480,
                                                           "posicao": {"x": 300, "y": 790}}, None, 3.0, 6.0)
    assert r["id"] == "c2"

    c = pipeline.compor(cfg, pasta, nada)
    assert len(c["camadas_aplicadas"]) == 2 and not any("mídia c2" in a for a in c.get("ajustes", []))
    lista = pipeline.listar_camadas(pasta)["camadas"]
    assert [x["tipo"] for x in lista] == ["midia", "midia"]


def test_midia_de_broll_recebe_a_cor_quando_ela_rodou(montado):
    cfg, _, pasta = montado
    nada = lambda _: None  # noqa: E731
    pipeline.aplicar_cor(cfg, pasta, nada)
    ferramentas_camadas.criar_midia(cfg, pasta, nada, {"arquivo": "peca.jpg"}, None, 0.5, 3.0)
    ferramentas_camadas.criar_midia(cfg, pasta, nada, {"arquivo": LOGO}, None, 0.5, 3.0)
    c = pipeline.compor(cfg, pasta, nada)
    assert any(a.startswith("mídia c1: cor do vídeo") for a in c.get("ajustes", []))
    assert not any(a.startswith("mídia c2") for a in c.get("ajustes", []))  # marca/ nunca é alterada


# ------------------------------------------------------------------ achados da revisão


def _foto_exif(destino: Path) -> Path:
    """Foto de celular em pé: gravada deitada (800x600, vermelho em cima, azul embaixo), com Orientation=6."""
    im = Image.new("RGB", (800, 600), (255, 0, 0))
    im.paste((0, 0, 255), (0, 300, 800, 600))
    exif = Image.Exif()
    exif[0x0112] = 6
    im.save(destino, exif=exif, quality=95)
    return destino


def test_foto_com_rotacao_exif_sai_em_pe_e_sem_esticar(tmp_path):
    foto = _foto_exif(tmp_path / "f.jpg")
    assert camada_midia.tamanho_origem(foto, True) == (600, 800)  # o que o ffmpeg entrega, já girado
    p = camada_midia.normalizar({"arquivo": "f.jpg", "largura": 600, "raio": 0, "posicao": {"x": 200, "y": 300}})
    e = _entrada(_camada(p), foto, tmp_path)
    assert e.geometria == (200, 300, 600, 800)
    saida = tmp_path / "saida.mp4"
    compositor.compor(_video_cor(tmp_path / "base.mp4", "black"), saida, [e])
    q = _rgb(saida, 1.0)
    assert q[1050, 300, 2] > 200 and q[1050, 700, 0] > 200  # azul à esquerda, vermelho à direita, até embaixo


def test_midia_mais_alta_que_o_quadro_e_recusada_com_a_largura_que_cabe():
    p = camada_midia.normalizar({"arquivo": "print.png", "largura": 1080})
    with pytest.raises(ValueError, match="largura até 886"):
        camada_midia.tamanho(p, (1170, 2532))
    p = {**p, "largura": 886}
    assert camada_midia.tamanho(p, (1170, 2532))[1] <= 1920
    assert camada_midia.tamanho({**p, "largura": 1080}, (1080, 1920)) == (1080, 1920)
    with pytest.raises(ValueError, match="estreita demais"):
        camada_midia.tamanho(p, (10, 4000))


@pytest.mark.parametrize("com_cor", [False, True])
def test_png_recortado_de_broll_mantem_a_transparencia(tmp_path, com_cor):
    from editor_reels.fases import cor
    png = tmp_path / "peca.png"
    im = Image.new("RGBA", (600, 600), (0, 0, 0, 0))
    im.paste((255, 0, 0, 255), (200, 200, 400, 400))
    im.save(png)
    lut = tmp_path / "lut.cube"
    cor.misturar_cube(cor.LUT_PADRAO, 1.0, lut)
    p = camada_midia.normalizar({"arquivo": "peca.png", "largura": 600, "posicao": {"x": 200, "y": 300}})
    e = _entrada(_camada(p), png, tmp_path, ganhos=(1.0, 1.0, 1.0) if com_cor else None, lut=lut)
    saida = tmp_path / "saida.mp4"
    compositor.compor(_video_cor(tmp_path / "base.mp4", "0x00C000"), saida, [e])
    q = _rgb(saida, 1.0)
    assert q[600, 500, 0] > 180 and q[600, 500, 1] < 80  # a peça, no meio
    assert q[350, 500, 1] > 150 and q[350, 500, 0] < 60  # em volta, o vídeo aparece
