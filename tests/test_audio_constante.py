"""tratar_audio com modo_trilha="constante" (PR C): porte do mixar.py da skill motion-neogen.

A referência real (narração do "Vamos até você" + "All Night Dance") roda só com
AUDIO_TESTE=<pasta com narracao-take1.mp4 e trilha.mp3>; a trilha tem direitos e não vai para o git.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

from editor_reels.fases import audio
from tests.test_audio import TRILHA_HZ, VOZ_HZ, _rms_banda, _video_com_fala


def _musica_dinamica(destino, segundos=6.0):
    """Trilha com dinâmica: 1,5 s baixa, 1,5 s alta, repetindo (o modo constante achata isso)."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency={TRILHA_HZ}:duration={segundos}",
                    "-af", "volume='if(lt(mod(t,3),1.5),0.05,0.5)':eval=frame", "-ac", "2", str(destino)], check=True)


def test_constante_nao_abaixa_na_fala_e_devolve_as_medidas(tmp_path):
    origem, musica = tmp_path / "origem.mp4", tmp_path / "musica.wav"
    _video_com_fala(origem, fala=2.5, silencio=2.5, volume=0.1)
    _musica_dinamica(musica)
    saida = tmp_path / "audio.mp4"
    info = audio.tratar(origem, saida, tmp_path, musica=musica, volume_trilha_db=-30, modo="constante")
    assert info["modo_trilha"] == "constante" and info["volume_trilha_db"] is None
    assert info["volume_alvo_lufs"] == audio.VOZ_LUFS == -15.0
    assert info["trilha_minimo_lufs"] < info["trilha_alvo_lufs"] < info["trilha_pico_lufs"]
    assert info["trilha_alvo_lufs"] == pytest.approx((info["trilha_pico_lufs"] + info["trilha_minimo_lufs"]) / 2,
                                                     abs=0.1)
    assert info["saida_pico_dbfs"] < -1.0  # limitador em 0,85 (-1,4 dBFS)
    # Sem ducking: a trilha tem o mesmo nível com e sem fala (o abaixar daria ~10 dB de diferença).
    # As duas janelas pegam a mesma fase da trilha (a parte baixa: 0,2–1,4 s e 3,2–4,4 s).
    com_fala = _rms_banda(saida, TRILHA_HZ, 0.2, 1.2)
    sem_fala = _rms_banda(saida, TRILHA_HZ, 3.2, 1.2)
    assert abs(com_fala - sem_fala) < 3
    assert _rms_banda(saida, VOZ_HZ, 0.2, 1.2) > com_fala + 5  # voz acima da trilha
    # A voz para o so_voz continua em -14 (o voz.wav não leva o ganho do modo constante).
    i, _ = audio.integrado(tmp_path / "voz.wav")
    assert i == pytest.approx(audio.ALVO_LUFS, abs=1.5)


def test_trilha_curta_repete_e_inicio_fora_da_musica_da_erro(tmp_path):
    origem, musica = tmp_path / "origem.mp4", tmp_path / "musica.wav"
    _video_com_fala(origem, fala=2.0, silencio=3.0)
    _musica_dinamica(musica, segundos=2.0)
    saida = tmp_path / "audio.mp4"
    audio.tratar(origem, saida, tmp_path, musica=musica, modo="constante", inicio_trilha=1.0)
    assert _rms_banda(saida, TRILHA_HZ, 3.5, 0.8) > -60  # trilha ainda toca no fim (repetiu)
    with pytest.raises(ValueError, match="passa do fim da música"):
        audio.tratar(origem, saida, tmp_path, musica=musica, modo="constante", inicio_trilha=2.5)
    with pytest.raises(ValueError, match="modo_trilha"):
        audio.tratar(origem, saida, tmp_path, musica=musica, modo="alto")


REFERENCIA = os.environ.get("AUDIO_TESTE")


@pytest.mark.skipif(not REFERENCIA, reason="AUDIO_TESTE=<pasta> com narracao-take1.mp4 e trilha.mp3")
def test_referencia_do_mixar(tmp_path):
    pasta = Path(REFERENCIA)
    saida = tmp_path / "saida.mp4"
    info = audio.tratar(pasta / "narracao-take1.mp4", saida, tmp_path, pasta / "trilha.mp3", modo="constante")
    print(json.dumps(info, ensure_ascii=False))
    # Referência do mixar.py original: -14,6 LUFS integrado e pico em -1,8 dBFS.
    assert info["saida_integrado_lufs"] == pytest.approx(-14.6, abs=0.3)
    assert info["saida_pico_dbfs"] <= -1.5
    assert (info["trilha_pico_lufs"], info["trilha_minimo_lufs"], info["trilha_alvo_lufs"]) == (-9.1, -41.0, -25.1)


def test_pipeline_grava_o_modo_e_valida_antes_de_baixar(ambiente):
    from editor_reels import pipeline
    from tests.test_pipeline_fase2 import _cortado, _estado, _trilhas

    cfg, dir_pasta, pasta = _cortado(ambiente)
    with pytest.raises(ValueError, match="modo_trilha 'alto'"):
        pipeline.tratar_audio(cfg, pasta, lambda _: None, modo_trilha="alto")
    with pytest.raises(ValueError, match="negativo"):
        pipeline.tratar_audio(cfg, pasta, lambda _: None, inicio_trilha=-1)
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None, _trilhas(cfg), clima="animada", modo_trilha="constante",
                              voz_lufs=-16)
    assert r["modo_trilha"] == "constante" and r["voz_lufs"] == -16 and "saida_integrado_lufs" in r
    assert _estado(dir_pasta)["etapas"]["audio"]["modo_trilha"] == "constante"
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None)  # sem trilha: o modo não se aplica
    assert r["modo_trilha"] is None and "saida_integrado_lufs" not in r
