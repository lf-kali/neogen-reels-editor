"""Fluxo com as etapas da fase 2 (cor e áudio), com pasta local no lugar do Drive."""

import json
import subprocess
from dataclasses import replace

import pytest

from editor_reels import cortes, pastas, pipeline, video
from tests.conftest import TranscritorFalso

TRECHOS = [cortes.Trecho("take1.mp4", 0.0, 5.8), cortes.Trecho("take2.mp4", 0.0, 4.6)]


def _trilhas(cfg, clima="animada", nomes=("batida.wav",)):
    raiz = cfg.pasta_local_raiz / "Trilhas" / clima
    raiz.mkdir(parents=True)
    for nome in nomes:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=3",
                        str(raiz / nome)], check=True)
    return lambda: pastas.abrir(cfg, "Trilhas")


def _estado(dir_pasta):
    return json.loads((dir_pasta / "_editor" / "estado.json").read_text("utf-8"))


def _cortado(ambiente):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    pipeline.cortar(cfg, pasta, TRECHOS, cortes.Opcoes(), "preencher", lambda _: None)
    return cfg, dir_pasta, pasta


def test_fluxo_completo_com_cor_audio_e_so_voz(ambiente):
    cfg, dir_pasta, pasta = _cortado(ambiente)
    r = pipeline.aplicar_cor(cfg, pasta, lambda _: None, intensidade_lut=0.7)
    assert r["previa"].endswith("previa-cor-v1.mp4") and "tratar_audio" in r["proximo_passo"]
    assert set(r["ajustes"]) == {"take1.mp4", "take2.mp4"} and r["intensidade_lut"] == 0.7
    previa = video.sondar(dir_pasta / "previa-cor-v1.mp4")
    assert (previa.largura, previa.altura) == (720, 1280)
    assert video.sondar(dir_pasta / "_editor" / "cor.mp4").largura == 1080

    r = pipeline.tratar_audio(cfg, pasta, lambda _: None, _trilhas(cfg), clima="animada", so_voz=True)
    assert r["trilha"] == "batida.wav" and r["clima"] == "animada" and "avisos" not in r
    assert (dir_pasta / "_editor" / "audio.mp4").is_file() and (dir_pasta / "_editor" / "voz.m4a").is_file()
    assert _estado(dir_pasta)["etapas"]["audio"]["so_voz"] is True

    r = pipeline.legendar(cfg, pasta, lambda _: None)
    assert r["previa"].endswith("previa-legenda-v1.mp4")
    r = pipeline.exportar_final(cfg, pasta, lambda _: None)
    assert r["etapa_usada"] == "legenda" and r["arquivo_so_voz"] == "01-so-voz.mp4"
    final, so_voz = video.sondar(dir_pasta / "01.mp4"), video.sondar(dir_pasta / "01-so-voz.mp4")
    assert (so_voz.largura, so_voz.altura) == (1080, 1920) and so_voz.tem_audio
    assert abs(final.duracao - so_voz.duracao) < 0.15
    # Limpeza: nenhuma prévia nem intermediário da fase 2 ficou.
    assert not list(dir_pasta.glob("previa-*"))
    for nome in ("montado.mp4", "cor.mp4", "audio.mp4", "voz.m4a", "legendado.mp4"):
        assert not (dir_pasta / "_editor" / nome).exists(), nome


def test_refazer_etapa_avisa_e_invalida_as_seguintes(ambiente):
    cfg, dir_pasta, pasta = _cortado(ambiente)
    pipeline.aplicar_cor(cfg, pasta, lambda _: None)
    pipeline.tratar_audio(cfg, pasta, lambda _: None)
    pipeline.legendar(cfg, pasta, lambda _: None)
    assert (dir_pasta / "previa-legenda-v1.mp4").is_file()

    r = pipeline.aplicar_cor(cfg, pasta, lambda _: None, intensidade_lut=0.3)
    assert r["etapas_para_refazer"] == ["audio", "legenda"]
    assert "tratar_audio, legendar" in r["avisos"][0]
    assert set(_estado(dir_pasta)["etapas"]) == {"montagem", "cor"}
    assert not list(dir_pasta.glob("previa-legenda-*"))  # a legenda antiga não vale mais
    assert (dir_pasta / "previa-cor-v2.mp4").is_file()

    r = pipeline.cortar(cfg, pasta, TRECHOS, cortes.Opcoes(), "preencher", lambda _: None)
    assert r["etapas_para_refazer"] == ["cor"]
    assert not list(dir_pasta.glob("previa-cor-*"))
    # Sem cor e sem áudio, legendar e exportar trabalham direto sobre a montagem, como antes.
    pipeline.legendar(cfg, pasta, lambda _: None)
    assert pipeline.exportar_final(cfg, pasta, lambda _: None)["etapa_usada"] == "legenda"
    assert not (dir_pasta / "01-so-voz.mp4").exists()


def test_legenda_e_exportar_usam_a_etapa_mais_recente(ambiente):
    cfg, dir_pasta, pasta = _cortado(ambiente)
    pipeline.aplicar_cor(cfg, pasta, lambda _: None)
    r = pipeline.exportar_final(cfg, pasta, lambda _: None, limpar=False)
    assert r["etapa_usada"] == "cor" and "sem legenda" in r["aviso"]
    pipeline.tratar_audio(cfg, pasta, lambda _: None)
    assert pipeline.exportar_final(cfg, pasta, lambda _: None, limpar=False)["etapa_usada"] == "audio"


def test_audio_sem_pasta_ou_sem_musica_segue_so_com_a_voz(ambiente):
    cfg, dir_pasta, pasta = _cortado(ambiente)
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None, None, clima="tensa")
    assert r["trilha"] is None and "TRILHAS_PASTA_ID" in r["avisos"][0]
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None, lambda: pastas.abrir(cfg, "nao-existe"), clima="tensa")
    assert r["trilha"] is None and "Trilhas" in r["avisos"][0]
    abrir = _trilhas(cfg, clima="animada")
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None, abrir, clima="tensa")
    assert r["trilha"] is None and "tensa" in r["avisos"][0]
    assert (dir_pasta / "_editor" / "audio.mp4").is_file()


def test_musica_pelo_nome_e_subpasta_com_maiuscula(ambiente):
    cfg, dir_pasta, pasta = _cortado(ambiente)
    abrir = _trilhas(cfg, clima="Tranquila", nomes=("Manhã leve.wav", "Fim de tarde.wav"))
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None, abrir, clima="tranquila", musica="fim de tarde")
    assert r["trilha"] == "Fim de tarde.wav"
    with pytest.raises(ValueError, match="Manhã leve.wav"):
        pipeline.tratar_audio(cfg, pasta, lambda _: None, abrir, clima="tranquila", musica="outra")
    with pytest.raises(ValueError, match="clima"):
        pipeline.tratar_audio(cfg, pasta, lambda _: None, abrir, musica="fim de tarde")


def test_etapas_novas_pedem_cortar_antes(ambiente):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    with pytest.raises(ValueError, match="cortar"):
        pipeline.aplicar_cor(cfg, pasta, lambda _: None)
    with pytest.raises(ValueError, match="cortar"):
        pipeline.tratar_audio(cfg, pasta, lambda _: None)


def test_lut_configuravel(ambiente, tmp_path):
    cfg, dir_pasta, pasta = _cortado(ambiente)
    with pytest.raises(ValueError, match="LUT"):
        pipeline.aplicar_cor(replace(cfg, cor_lut=tmp_path / "nao-existe.cube"), pasta, lambda _: None)


def test_audio_de_video_mudo_devolve_resultado_serializavel(ambiente):
    from tests.conftest import gerar_take
    cfg, dir_pasta = ambiente
    gerar_take(dir_pasta / "bruto" / "mudo.mp4", 720, 1280, 2, audio=False)
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.cortar(cfg, pasta, [cortes.Trecho("mudo.mp4", 0.0, 2.0)],
                    cortes.Opcoes(remover_silencios=False, remover_vicios=False), "preencher", lambda _: None)
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None)
    json.dumps(r, allow_nan=False)  # o MCP recusa -inf/NaN no resultado
    assert r["volume_voz_antes_lufs"] is None


def test_so_voz_antigo_sai_quando_nao_vale_mais(ambiente):
    cfg, dir_pasta, pasta = _cortado(ambiente)
    pipeline.tratar_audio(cfg, pasta, lambda _: None, so_voz=True)
    pipeline.exportar_final(cfg, pasta, lambda _: None, limpar=False)
    assert (dir_pasta / "01-so-voz.mp4").is_file()
    pipeline.aplicar_cor(cfg, pasta, lambda _: None)  # invalida o áudio com so_voz
    r = pipeline.exportar_final(cfg, pasta, lambda _: None, limpar=False)
    assert not (dir_pasta / "01-so-voz.mp4").exists()
    assert "01-so-voz.mp4" in r["limpos"]


def test_musica_chamada_voz_wav_nao_e_sobrescrita(ambiente):
    import re
    cfg, dir_pasta, pasta = _cortado(ambiente)
    abrir = _trilhas(cfg, nomes=("voz.wav", "normal.wav"))

    def trilha_na_mistura(nome):
        r = pipeline.tratar_audio(cfg, pasta, lambda _: None, abrir, clima="animada", musica=nome)
        assert r["trilha"] == nome
        banda = subprocess.run(["ffmpeg", "-hide_banner", "-ss", "0.3", "-t", "0.5",
                                "-i", str(dir_pasta / "_editor" / "audio.mp4"),
                                "-af", "bandpass=f=220:width_type=q:w=20,astats=metadata=0", "-f", "null", "-"],
                               capture_output=True, text=True).stderr
        return float(re.findall(r"RMS level dB:\s+(-?[\d.]+)", banda)[-1])

    # Com o nome "voz.wav" a trilha (220 Hz) tem que estar na mistura igual a uma de nome normal.
    assert abs(trilha_na_mistura("voz.wav") - trilha_na_mistura("normal.wav")) < 3
