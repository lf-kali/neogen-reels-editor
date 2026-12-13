"""Etapa de cor: igualar os takes (exposição e balanço de branco) e LUT neutro."""

import subprocess

import pytest

from editor_reels.fases import cor


def _cor_solida(destino, cor_hex, segundos=2):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c=0x{cor_hex}:s=360x640:r=30:d={segundos}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={segundos}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "1", "-c:a", "aac", "-shortest", str(destino)],
                   check=True)


def _juntar(destino, partes):
    lista = destino.with_suffix(".txt")
    lista.write_text("".join(f"file '{p}'\n" for p in partes))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lista),
                    "-c", "copy", str(destino)], check=True)


def _rgb_em(arquivo, t):
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(arquivo), "-frames:v", "1",
                        "-vf", "scale=8:8,format=rgb24", "-f", "rawvideo", "-"], capture_output=True, check=True)
    px = r.stdout
    n = len(px) // 3
    return tuple(sum(px[c::3]) / n for c in range(3))


def _luma(rgb):
    r, g, b = rgb
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_lut_neutro_nao_puxa_cor_e_da_contraste_leve(tmp_path):
    lut = tmp_path / "neutro.cube"
    cor.gerar_cube_neutro(lut)
    tabela = cor.ler_cube(lut)
    n = tabela.tamanho
    for k in range(n):  # cinza continua cinza
        r, g, b = tabela.valor(k, k, k)
        assert abs(r - g) < 1e-6 and abs(g - b) < 1e-6
    escuro, meio, claro = tabela.valor(n // 5, n // 5, n // 5)[0], tabela.valor(n // 2, n // 2, n // 2)[0], \
        tabela.valor(4 * n // 5, 4 * n // 5, 4 * n // 5)[0]
    assert escuro < (n // 5) / (n - 1)  # sombra desce um pouco
    assert claro > (4 * n // 5) / (n - 1)  # luz sobe um pouco
    assert abs(meio - (n // 2) / (n - 1)) < 0.02
    assert all(abs(v - k / (n - 1)) < 0.04 for k in range(n) for v in [tabela.valor(k, k, k)[0]])  # discreto


def test_intensidade_mistura_com_a_identidade(tmp_path):
    lut = tmp_path / "neutro.cube"
    cor.gerar_cube_neutro(lut)
    zero, meia = tmp_path / "zero.cube", tmp_path / "meia.cube"
    cor.misturar_cube(lut, 0.0, zero)
    cor.misturar_cube(lut, 0.5, meia)
    t0, t5, t1 = cor.ler_cube(zero), cor.ler_cube(meia), cor.ler_cube(lut)
    n = t0.tamanho
    assert t0.valor(3, 7, 11) == pytest.approx((3 / (n - 1), 7 / (n - 1), 11 / (n - 1)), abs=1e-5)
    esperado = [(a + b) / 2 for a, b in zip(t0.valor(5, 5, 5), t1.valor(5, 5, 5))]
    assert t5.valor(5, 5, 5) == pytest.approx(esperado, abs=1e-5)


def test_cube_invalido_da_erro_claro(tmp_path):
    ruim = tmp_path / "ruim.cube"
    ruim.write_text("TITLE x\n0 0 0\n")
    with pytest.raises(ValueError, match="LUT_3D_SIZE"):
        cor.ler_cube(ruim)


def test_ganhos_igualam_takes_e_respeitam_limites():
    medias = {"escuro.mp4": (60.0, 60.0, 60.0), "quente.mp4": (170.0, 140.0, 110.0)}
    ganhos = cor.calcular_ganhos(medias)
    for arquivo, rgb in medias.items():
        g = ganhos[arquivo]
        assert all(0.8 * 0.92 - 1e-9 <= x <= 1.2 * 1.08 + 1e-9 for x in g)
    corrigido = {a: tuple(c * k for c, k in zip(rgb, ganhos[a])) for a, rgb in medias.items()}
    antes = abs(_luma(medias["escuro.mp4"]) - _luma(medias["quente.mp4"]))
    depois = abs(_luma(corrigido["escuro.mp4"]) - _luma(corrigido["quente.mp4"]))
    assert depois < antes
    r, _, b = corrigido["quente.mp4"]
    assert (r - b) < (170 - 110)  # o take quente ficou menos laranja
    assert ganhos["escuro.mp4"][0] == pytest.approx(ganhos["escuro.mp4"][2])  # cinza não ganha cor


def test_aplicar_aproxima_os_takes_no_video(tmp_path):
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    _cor_solida(a, "505050")
    _cor_solida(b, "B09070")
    montado = tmp_path / "montado.mp4"
    _juntar(montado, [a, b])
    clipes = [{"arquivo": "take1.mp4", "inicio": 0.0, "fim": 2.0}, {"arquivo": "take2.mp4", "inicio": 5.0, "fim": 7.0}]
    lut = tmp_path / "neutro.cube"
    cor.gerar_cube_neutro(lut)
    saida = tmp_path / "cor.mp4"
    info = cor.aplicar(montado, saida, clipes, lut, 1.0, tmp_path)
    assert set(info["ajustes"]) == {"take1.mp4", "take2.mp4"}
    antes = abs(_luma(_rgb_em(montado, 1.0)) - _luma(_rgb_em(montado, 3.0)))
    depois = abs(_luma(_rgb_em(saida, 1.0)) - _luma(_rgb_em(saida, 3.0)))
    assert depois < antes * 0.8
    r, g, bl = _rgb_em(saida, 1.0)  # o take cinza continua cinza
    assert abs(r - bl) < 4 and abs(r - g) < 4
    from editor_reels import video
    assert video.sondar(saida).tem_audio
