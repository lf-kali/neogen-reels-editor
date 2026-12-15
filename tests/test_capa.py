"""fazer_capa: frames nítidos, folha de contato e capa com título e logo na área 3:4."""

import subprocess

import numpy as np
import pytest
from PIL import Image

from editor_reels import marca, textos, video
from editor_reels.config import Config
from editor_reels.fases import capa

FONTES = Config().pasta_fontes


def _video_meio_borrado(destino, segundos=6):
    """testsrc2 nítido, com os 3 primeiros segundos bem borrados."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=1080x1920:r=30:d={segundos}",
                    "-vf", "boxblur=25:enable='lt(t,3)'", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", str(destino)], check=True)
    return destino


def test_nitidez_do_laplaciano():
    rng = np.random.default_rng(1)
    nitido = rng.integers(0, 255, (480, 270)).astype(np.uint8)
    liso = np.full((480, 270), 128, np.uint8)
    assert capa.nitidez(nitido) > 1000 > capa.nitidez(liso) == 0


def test_escolher_descarta_borrados_e_espalha():
    amostras = [(t / 4, 10.0 if t < 12 else 100.0 + t) for t in range(40)]  # 0 a 3 s borrado
    lista = capa.escolher(amostras, 10.0)
    assert len(lista) == 4
    assert all(c.segundo >= 3 for c in lista)  # nada do trecho borrado
    tempos = [c.segundo for c in lista]
    assert tempos == sorted(tempos) and min(b - a for a, b in zip(tempos, tempos[1:])) >= 1


def test_candidatos_no_video_e_folha_de_contato(tmp_path):
    origem = _video_meio_borrado(tmp_path / "v.mp4")
    lista = capa.candidatos(origem, 6.0)
    assert len(lista) == 4 and all(c.segundo >= 3 for c in lista)
    folha = tmp_path / "folha.jpg"
    capa.folha_de_contato(origem, lista, folha, FONTES, tmp_path)
    img = Image.open(folha)
    assert img.format == "JPEG"
    assert img.size == (2 * capa.FOLHA_L + 3 * 24, 2 * (capa.FOLHA_A + 64) + 3 * 24)


def test_capa_desenha_so_dentro_da_area_3x4(tmp_path):
    origem = _video_meio_borrado(tmp_path / "v.mp4")
    quadro = capa.extrair_quadro(origem, 4.0, tmp_path / "frame.png")
    assert Image.open(quadro).size == (video.LARGURA, video.ALTURA)
    logo = textos.arquivo_logo(Config().pasta_marca)
    destino = tmp_path / "capa.png"
    info = capa.desenhar(quadro, "Bateria estufada tem conserto", "estufada", logo, FONTES, destino)
    feita = np.asarray(Image.open(destino).convert("RGB")).astype(int)
    limpa = np.asarray(Image.open(quadro).convert("RGB")).astype(int)
    assert feita.shape == (1920, 1080, 3)
    topo, base = capa.AREA_34
    assert (topo, base) == (240, 1680) and base - topo == 1440  # 3:4 de 1080 de largura
    # Fora da área 3:4 a capa é idêntica ao frame.
    assert np.array_equal(feita[:topo], limpa[:topo]) and np.array_equal(feita[base:], limpa[base:])
    # Dentro dela o título e a logo mudaram os pixels, e as caixas ficaram dentro da área.
    assert np.abs(feita[topo:base] - limpa[topo:base]).sum() > 0
    y0, y1 = info["titulo_caixa_y"]
    _, ly, _, lh = info["logo_caixa"]
    assert topo <= y0 < y1 <= base and topo <= ly and ly + lh <= base
    # A palavra de destaque sai em amarelo-sol.
    amarelo = np.array([int(marca.AMARELO_SOL[i:i + 2], 16) for i in (1, 3, 5)])
    assert (np.abs(feita[y0:y1] - amarelo).sum(axis=2) < 30).sum() > 500


def test_palavra_que_nao_cabe_e_recusada(tmp_path):
    quadro = tmp_path / "q.png"
    Image.new("RGB", (1080, 1920), "gray").save(quadro)
    with pytest.raises(ValueError, match="não cabe na largura"):
        capa.desenhar(quadro, "Supercalifragilisticexpialidocious bateria", None, None, FONTES, tmp_path / "c.png")


def test_titulo_validado():
    with pytest.raises(ValueError, match="máximo é 5"):
        capa.validar_titulo("um dois três quatro cinco seis", None)
    with pytest.raises(ValueError, match="não está no texto"):
        capa.validar_titulo("Bateria no fim", "tela")
    with pytest.raises(ValueError, match="vazio"):
        capa.validar_titulo("  ", None)


def test_titulo_longo_quebra_em_linhas_dentro_da_largura(tmp_path):
    quadro = tmp_path / "q.png"
    Image.new("RGB", (1080, 1920), "gray").save(quadro)
    info = capa.desenhar(quadro, "Desbloqueio Reparação Substituição Microssoldagem Garantida", None, None, FONTES,
                         tmp_path / "c.png")
    # Não cabe em 3 linhas nem no tamanho mínimo: quebra em mais linhas, cada uma dentro da largura,
    # e o título continua dentro da área 3:4.
    fonte = capa._fonte(FONTES, capa.TITULO_MINIMO)
    assert len(info["titulo_linhas"]) > capa.TITULO_LINHAS and info["logo_caixa"] is None
    assert all(fonte.getlength(l) <= video.LARGURA - 2 * capa.MARGEM for l in info["titulo_linhas"])
    assert info["titulo_caixa_y"][1] <= capa.AREA_34[1]
    curto = capa.desenhar(quadro, "Bateria no fim", None, None, FONTES, tmp_path / "c2.png")
    assert len(curto["titulo_linhas"]) <= capa.TITULO_LINHAS
