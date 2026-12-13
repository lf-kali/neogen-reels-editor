"""Etapa de áudio: limpeza leve, volume de Reels (-14 LUFS), trilha com ducking e versão só com a voz."""

import json
import re
import subprocess

import pytest

from editor_reels.fases import audio

VOZ_HZ, TRILHA_HZ = 1000, 220


def _video_com_fala(destino, fala=2.0, silencio=2.0, volume=0.05):
    """Vídeo com um "falante" (tom de 1 kHz baixo) por `fala` s e depois silêncio."""
    total = fala + silencio
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s=320x568:r=30:d={total}",
                    "-f", "lavfi", "-i", f"sine=frequency={VOZ_HZ}:duration={fala}",
                    "-filter_complex", f"[1:a]volume={volume},apad=whole_dur={total}[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-t", str(total), str(destino)], check=True)


def _musica(destino, segundos=1.5):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency={TRILHA_HZ}:duration={segundos}", "-af", "volume=0.5", str(destino)], check=True)


def _lufs(arquivo):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(arquivo), "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True)
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)[-1])


def _rms_banda(arquivo, freq, ini, dur):
    """Nível RMS (dB) só na frequência pedida, num pedaço do áudio."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", str(ini), "-t", str(dur), "-i", str(arquivo),
                        "-af", f"bandpass=f={freq}:width_type=q:w=8,astats=metadata=0:reset=0", "-f", "null", "-"],
                       capture_output=True, text=True)
    valores = re.findall(r"RMS level dB:\s+(-?[\d.]+|-inf)", r.stderr)
    return float(valores[-1]) if valores and valores[-1] != "-inf" else -120.0


def test_so_voz_normaliza_para_reels(tmp_path):
    origem = tmp_path / "origem.mp4"
    _video_com_fala(origem, fala=4.0, silencio=0.5)
    saida = tmp_path / "audio.mp4"
    info = audio.tratar(origem, saida, tmp_path, musica=None)
    assert info["trilha"] is None
    assert abs(_lufs(saida) - audio.ALVO_LUFS) < 1.5
    assert (tmp_path / "voz.wav").is_file()


def test_trilha_abaixa_quando_ha_fala_e_volta_depois(tmp_path):
    origem, musica = tmp_path / "origem.mp4", tmp_path / "musica.wav"
    _video_com_fala(origem, fala=2.5, silencio=2.5)
    _musica(musica, segundos=1.5)  # mais curta que o vídeo: precisa repetir
    saida = tmp_path / "audio.mp4"
    info = audio.tratar(origem, saida, tmp_path, musica=musica, volume_trilha_db=-18)
    assert info["trilha"] == "musica.wav"
    durante = _rms_banda(saida, TRILHA_HZ, 0.8, 1.2)
    depois = _rms_banda(saida, TRILHA_HZ, 3.4, 0.8)
    assert depois - durante > 6  # ducking de pelo menos 6 dB enquanto há fala
    assert depois > -60  # a trilha toca (e repete) até o fim
    # A voz continua no volume de Reels e a trilha não estoura.
    assert abs(_lufs(saida) - audio.ALVO_LUFS) < 2.0


def test_volume_da_trilha_e_configuravel(tmp_path):
    origem, musica = tmp_path / "origem.mp4", tmp_path / "musica.wav"
    _video_com_fala(origem, fala=1.0, silencio=3.0)
    _musica(musica, segundos=4)
    alta, baixa = tmp_path / "alta.mp4", tmp_path / "baixa.mp4"
    audio.tratar(origem, alta, tmp_path, musica=musica, volume_trilha_db=-10)
    audio.tratar(origem, baixa, tmp_path, musica=musica, volume_trilha_db=-24)
    assert _rms_banda(alta, TRILHA_HZ, 2.0, 1.5) - _rms_banda(baixa, TRILHA_HZ, 2.0, 1.5) > 8


def test_video_sem_som_nao_quebra(tmp_path):
    origem = tmp_path / "mudo.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=320x568:r=30:d=2",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(origem)], check=True)
    saida = tmp_path / "audio.mp4"
    audio.tratar(origem, saida, tmp_path, musica=None)
    assert saida.is_file()


def test_escolher_musica_sorteia_ou_acha_pelo_nome():
    nomes = ["Leve Manhã.mp3", "batida-forte.wav", "capa.jpg"]
    assert audio.escolher(nomes, None, sorteio=lambda xs: xs[-1]) == "batida-forte.wav"
    assert audio.escolher(nomes, "leve manhã") == "Leve Manhã.mp3"
    assert audio.escolher(nomes, "batida") == "batida-forte.wav"
    with pytest.raises(ValueError, match="Leve Manhã.mp3"):
        audio.escolher(nomes, "não existe")
    assert audio.escolher(["capa.jpg"], None) is None


def test_medicao_le_o_json_do_loudnorm():
    stderr = 'lixo\n[Parsed_loudnorm_0 @ 0x1]\n{\n\t"input_i" : "-27.61",\n\t"input_tp" : "-4.47",\n' \
             '\t"input_lra" : "18.06",\n\t"input_thresh" : "-39.20",\n\t"target_offset" : "0.58"\n}\n'
    m = audio._ler_medicao(stderr)
    assert m["input_i"] == "-27.61" and json.dumps(m)


def test_limpeza_nao_apaga_voz_gravada_baixa(tmp_path):
    origem = tmp_path / "baixa.mp4"
    _video_com_fala(origem, fala=3.0, silencio=0.2, volume=0.05)

    def lufs(filtro):
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(origem), "-vn", "-t", "2.9",
                            "-af", f"{filtro},ebur128", "-f", "null", "-"], capture_output=True, text=True)
        return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)[-1])

    assert abs(lufs(audio.LIMPEZA) - lufs("anull")) < 1.0
