"""aplicar_efeitos: zoom de ênfase e B-roll, com vídeos sintéticos do FFmpeg."""

import subprocess
from pathlib import Path

import numpy as np
import pytest

from editor_reels import video
from editor_reels.fases import efeitos
from editor_reels.fases.efeitos import Cobertura, Correcao, Zoom


def _ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def gerar_base(destino: Path, segundos: float = 4.0):
    """1080x1920 preto com um quadrado branco no canto de cima à esquerda, mais um tom."""
    _ff("-f", "lavfi", "-i", f"color=c=black:s=1080x1920:r=30:d={segundos}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={segundos}",
        "-vf", "drawbox=x=0:y=0:w=120:h=120:color=white:t=fill",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(destino))


def gerar_cor_solida(destino: Path, cor: str, largura=1280, altura=720, segundos=3.0):
    _ff("-f", "lavfi", "-i", f"color=c={cor}:s={largura}x{altura}:r=30:d={segundos}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(destino))


def gerar_foto(destino: Path, cor: str = "blue"):
    _ff("-f", "lavfi", "-i", f"color=c={cor}:s=800x600", "-frames:v", "1", str(destino))


def quadro(arquivo: Path, t: float) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(arquivo), "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, dtype=np.uint8).reshape(video.ALTURA, video.LARGURA, 3)


def md5_audio(arquivo: Path) -> str:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(arquivo), "-map", "0:a", "-c", "copy", "-f", "md5", "-"],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


@pytest.fixture
def base(tmp_path):
    p = tmp_path / "base.mp4"
    gerar_base(p)
    return p


def _formato(arquivo: Path, duracao: float):
    info = video.sondar(arquivo)
    assert (info.largura, info.altura) == (1080, 1920)
    assert abs(info.duracao - duracao) < 0.1
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=r_frame_rate",
                        "-of", "csv=p=0", str(arquivo)], capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "30/1"


@pytest.mark.parametrize("tipo", ["seco", "suave"])
def test_zoom_aproxima_so_no_trecho_e_mantem_formato_e_audio(base, tmp_path, tipo):
    saida = tmp_path / "efeitos.mp4"
    efeitos.aplicar(base, saida, [Zoom(1.0, 2.5, 1.3, tipo)], [], {}, None, tmp_path)
    _formato(saida, 4.0)
    # Fora do zoom o quadrado branco está no canto; no meio do zoom (centro do quadro, 1.3x) ele sai do quadro.
    assert quadro(saida, 0.5)[30, 30].mean() > 200
    assert quadro(saida, 1.75)[30, 30].mean() < 40
    assert quadro(saida, 3.5)[30, 30].mean() > 200
    assert md5_audio(saida) == md5_audio(base)


def test_zoom_suave_entra_aos_poucos(base, tmp_path):
    saida = tmp_path / "efeitos.mp4"
    efeitos.aplicar(base, saida, [Zoom(1.0, 3.0, 1.4, "suave")], [], {}, None, tmp_path)
    # Logo no começo da rampa o quadrado ainda aparece (menor zoom); no meio do trecho, não.
    inicio, meio = quadro(saida, 1.04), quadro(saida, 2.0)
    assert (inicio[:, :, 0] > 200).sum() > (meio[:, :, 0] > 200).sum()
    assert meio[30, 30].mean() < 40


def test_zoom_com_centro_mantem_o_canto(base, tmp_path):
    saida = tmp_path / "efeitos.mp4"
    efeitos.aplicar(base, saida, [Zoom(1.0, 2.0, 1.2, "seco", centro_x=0.0, centro_y=0.0)], [], {}, None, tmp_path)
    # Centro no canto: o quadrado fica preso no canto e cresce 1.2x (de 120 para ~144 px).
    q = quadro(saida, 1.5)
    assert q[30, 30].mean() > 200 and q[135, 135].mean() > 200 and q[160, 160].mean() < 40


def test_expressao_do_zoom():
    assert efeitos.expressao_zoom(Zoom(0, 1, 1.2, "seco"), 30) == "1.2000"
    suave = efeitos.expressao_zoom(Zoom(0, 1, 1.2, "suave"), 30)
    assert "on/9" in suave and "(29-on)/9" in suave
    # Trecho curto: a rampa encolhe para caber na metade.
    assert "on/5" in efeitos.expressao_zoom(Zoom(0, 1, 1.2, "suave"), 10)


def test_pecas_cobrem_o_video_inteiro():
    lista = efeitos.pecas([Zoom(2.0, 3.0), Zoom(0.5, 1.0)], 120)
    assert lista == [(0, 15, None), (15, 30, Zoom(0.5, 1.0)), (30, 60, None), (60, 90, Zoom(2.0, 3.0)),
                     (90, None, None)]
    ultimo = efeitos.pecas([Zoom(3.0, 4.0)], 120)
    assert ultimo[-1] == (90, None, Zoom(3.0, 4.0))


def test_broll_tela_cheia_video_e_foto_janela(base, tmp_path):
    vermelho, foto = tmp_path / "vermelho.mp4", tmp_path / "foto.png"
    gerar_cor_solida(vermelho, "red")
    gerar_foto(foto, "blue")
    saida = tmp_path / "efeitos.mp4"
    cob = [Cobertura("vermelho.mp4", 0.5, 0.5, 1.0, "tela_cheia"), Cobertura("foto.png", 0, 2.0, 1.5, "janela")]
    r = efeitos.aplicar(base, saida, [], cob, {"vermelho.mp4": vermelho, "foto.png": foto}, None, tmp_path)
    assert r["coberturas"] == 2 and r["cor_no_broll"] is None
    _formato(saida, 4.0)
    antes, durante = quadro(saida, 0.2), quadro(saida, 1.0)
    assert antes[960, 540].max() < 40  # vídeo base (preto)
    assert durante[960, 540, 0] > 200 and durante[960, 540, 2] < 60  # tela cheia vermelha
    janela = quadro(saida, 2.7)
    # Janela: borda branca a partir do y=300, foto azul por dentro, vídeo base abaixo da janela.
    assert janela[efeitos.JANELA_TOPO + 2, 540].min() > 200
    assert janela[efeitos.JANELA_TOPO + 200, 540, 2] > 200 and janela[efeitos.JANELA_TOPO + 200, 540, 0] < 60
    assert janela[1500, 540].max() < 40
    assert quadro(saida, 3.8)[efeitos.JANELA_TOPO + 200, 540].max() < 40  # depois da cobertura
    assert md5_audio(saida) == md5_audio(base)


def test_broll_recebe_correcao_e_lut(base, tmp_path):
    escuro = tmp_path / "escuro.mp4"
    gerar_cor_solida(escuro, "0x404040")
    lut = tmp_path / "lut.cube"
    from editor_reels.fases import cor
    cor.misturar_cube(cor.LUT_PADRAO, 1.0, lut)
    saida = tmp_path / "efeitos.mp4"
    r = efeitos.aplicar(base, saida, [], [Cobertura("escuro.mp4", 0, 1.0, 1.0)], {"escuro.mp4": escuro},
                        Correcao(alvo_luma=110.0, lut_misturado=lut), tmp_path)
    ganhos = r["cor_no_broll"]["escuro.mp4"]
    assert ganhos["vermelho"] > 1.1  # o take escuro sobe em direção ao alvo, até o limite de +20%
    assert quadro(saida, 1.5)[960, 540].mean() > 0x40 + 5


def test_validacoes():
    em_broll = ["a.mp4", "f.jpg"]
    with pytest.raises(ValueError, match="pelo menos um"):
        efeitos.validar([], [], 10, em_broll)
    with pytest.raises(ValueError, match="se sobrepõem"):
        efeitos.validar([Zoom(1, 3), Zoom(2, 4)], [], 10, em_broll)
    with pytest.raises(ValueError, match="passa do fim"):
        efeitos.validar([Zoom(8, 11)], [], 10, em_broll)
    with pytest.raises(ValueError, match="Não achei 'x.mp4' em broll/. Arquivos: a.mp4, f.jpg"):
        efeitos.validar([], [Cobertura("x.mp4", 0, 1, 1)], 10, em_broll)
    with pytest.raises(ValueError, match="passa do fim"):
        efeitos.validar([], [Cobertura("a.mp4", 0, 9, 2)], 10, em_broll)
    with pytest.raises(ValueError, match="1.05 a 1.4"):
        efeitos.validar([Zoom(1, 2, 1.6)], [], 10, em_broll)
    with pytest.raises(ValueError, match="coberturas que se sobrepõem"):
        efeitos.validar([], [Cobertura("a.mp4", 0, 1, 2), Cobertura("f.jpg", 0, 2, 2)], 10, em_broll)
    avisos = efeitos.validar([Zoom(1, 2)], [Cobertura("a.mp4", 0, 0.5, 2)], 10, em_broll)
    assert "embaixo de um B-roll" in avisos[0] and len(avisos) == 1
    janela = efeitos.validar([], [Cobertura("f.jpg", 0, 1, 2, "janela")], 10, em_broll)
    assert any("use a camada_midia" in a for a in janela)  # PR D: a janela funciona, mas avisa


def test_trecho_alem_do_fim_do_arquivo(tmp_path):
    curto = tmp_path / "curto.mp4"
    gerar_cor_solida(curto, "red", segundos=2.0)
    with pytest.raises(ValueError, match="passa do fim do arquivo"):
        efeitos.validar_trecho_do_arquivo(Cobertura("curto.mp4", 1.5, 0, 1.0), curto)
    efeitos.validar_trecho_do_arquivo(Cobertura("curto.mp4", 0.5, 0, 1.0), curto)
