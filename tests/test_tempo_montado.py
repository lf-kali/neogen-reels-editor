"""Tempo das palavras no vídeo montado: o que o cortar devolve tem de bater com o vídeo de verdade."""

import re
import subprocess

from editor_reels import cortes, video
from editor_reels.cortes import Clipe


def _take_com_bipes(destino, bipes, segundos=20):
    """Take sintético: vídeo de teste e áudio mudo com um bipe de 0,1 s em cada tempo de `bipes`."""
    volume = "+".join(f"between(t,{b:.3f},{b + 0.1:.3f})" for b in bipes)
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc2=size=720x1280:rate=30:duration={segundos}",
        "-f", "lavfi", "-i", f"sine=frequency=1000:sample_rate=48000:duration={segundos}",
        "-af", f"volume='{volume}':eval=frame",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(destino),
    ], check=True)


def _inicios_de_som(arquivo):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(arquivo), "-af", "silencedetect=n=-40dB:d=0.05",
                        "-f", "null", "-"], capture_output=True, text=True)
    return [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]


def _contar(arquivo, tipo):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", tipo, "-count_packets",
                        "-show_entries", "stream=nb_read_packets,duration", "-of", "csv=p=0", str(arquivo)],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def test_fatias_nao_acumulam_desvio():
    clipes = [Clipe("a", 0, 0.517 + 0.011 * k) for k in range(40)]
    fatias = cortes._fatias(clipes)
    total = sum(c.duracao for c in clipes)
    assert sum(q for q, _ in fatias) == round(total * video.FPS)
    assert sum(a for _, a in fatias) == round(total * 48000)
    t = 0.0
    quadros = 0
    for c, (q, _) in zip(clipes, fatias):
        assert abs(quadros / video.FPS - t) <= 0.5 / video.FPS + 1e-9  # cada corte começa a meio quadro, no máximo
        t += c.duracao
        quadros += q


def test_bipes_caem_no_tempo_calculado(tmp_path):
    # 12 cortes com durações que não fecham quadro inteiro; antes da correção o fim escorregava 0,3 s.
    clipes = []
    for k in range(12):
        ini = round(k * 1.5 + 0.013 * k, 3)
        clipes.append(Clipe("t.mp4", ini, round(ini + 0.517 + 0.011 * k, 3)))
    take = tmp_path / "t.mp4"
    _take_com_bipes(take, [c.inicio + 0.2 for c in clipes])
    # O bipe medido no take (o detector tem um pequeno atraso fixo) levado para o tempo do montado.
    no_take = _inicios_de_som(take)
    esperados, t = [], 0.0
    for c, bipe in zip(clipes, no_take):
        esperados.append(t + bipe - c.inicio)
        t += c.duracao
    montado = tmp_path / "m.mp4"
    duracao = cortes.montar(clipes, {"t.mp4": take}, montado)

    achados = [x for x in _inicios_de_som(montado) if x < duracao - 0.05]  # o fim do arquivo não conta
    assert len(achados) == len(esperados)
    for achado, esperado in zip(achados, esperados):
        assert abs(achado - esperado) < 0.015, (achado, esperado)
    # Vídeo com o número de quadros da soma dos cortes, e áudio/vídeo do mesmo tamanho.
    assert int(_contar(montado, "v").split(",")[-1]) == round(t * video.FPS)
    assert abs(duracao - t) < 0.05


def test_falas_no_formato_do_transcrever():
    palavras = [{"p": "Oi,", "i": 0.0, "f": 0.3}, {"p": "tudo", "i": 0.35, "f": 0.6}, {"p": "bem?", "i": 0.65, "f": 1.0},
                {"p": "Chama", "i": 1.1, "f": 1.4}, {"p": "agora", "i": 2.5, "f": 2.9}]
    texto = cortes.falas(palavras)
    assert texto.splitlines() == [
        "[0.00–1.00] Oi, tudo bem?",
        "    Oi,@0.00 tudo@0.35 bem?@0.65",
        "[1.10–1.40] Chama",
        "    Chama@1.10",
        "[2.50–2.90] agora",
        "    agora@2.50",
    ]
    assert cortes.falas([]) == "(sem fala no vídeo montado)"
