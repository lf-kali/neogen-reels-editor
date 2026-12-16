"""Fluxo completo com vídeos de exemplo gerados pelo FFmpeg e uma pasta local
no lugar do Drive. A transcrição é falsa (tempos fixos) para não baixar modelo."""

import json
import subprocess

import pytest

from editor_reels import cortes, estilos_legenda, legenda, pastas, pipeline, video
from tests.conftest import TranscritorFalso

FIM_LEGENDA = 1920 - legenda.MARGEM_BASE  # y onde a legenda de base termina (1360 com a margem padrão 560)
ABAIXO = 1920 - FIM_LEGENDA - 20  # faixa abaixo da legenda, que tem de ficar limpa


def _codecs(caminho):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,r_frame_rate,width,height",
                        "-of", "csv=p=0", str(caminho)], capture_output=True, text=True, check=True)
    return r.stdout


def test_fluxo_completo(ambiente):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    trans = TranscritorFalso()
    etapas = []

    r = pipeline.transcrever(cfg, pasta, trans, etapas.append)
    assert r["transcritos_agora"] == ["take1.mp4", "take2.mp4"]
    assert "bateria@4.40" in r["transcricao"]
    # Segunda vez não refaz.
    r2 = pipeline.transcrever(cfg, pasta, trans, etapas.append)
    assert r2["reaproveitados"] == ["take1.mp4", "take2.mp4"] and len(trans.chamadas) == 2

    trechos = [cortes.Trecho("take1.mp4", 0.0, 5.8), cortes.Trecho("take2.mp4", 0.0, 4.6)]
    r = pipeline.cortar(cfg, pasta, trechos, cortes.Opcoes(), "preencher", etapas.append)
    assert "Ãh," not in r["texto_montado"] and "né?" not in r["texto_montado"]
    assert r["texto_montado"].startswith("hoje eu vou te mostrar")
    # Falas no tempo do vídeo montado, no formato do transcrever, também gravadas em _editor/montagem.json.
    assert r["falas_montadas"].splitlines()[0].startswith("[0.") and "hoje@" in r["falas_montadas"]
    montagem = json.loads((dir_pasta / "_editor" / "montagem.json").read_text("utf-8"))
    assert montagem["falas"] == r["falas_montadas"]
    palavra = next(p for p in montagem["palavras"] if p["p"] == "bateria")
    assert f"bateria@{palavra['i']:.2f}" in r["falas_montadas"]
    assert 5.0 < r["duracao_s"] < 9.0  # pausas e vícios saíram de ~10.4 s de trechos
    assert (dir_pasta / "previa-cortes-v1.mp4").is_file()
    assert video.sondar(dir_pasta / "_editor" / "montado.mp4").largura == 1080
    previa = video.sondar(dir_pasta / "previa-cortes-v1.mp4")
    assert (previa.largura, previa.altura) == (720, 1280)

    r = pipeline.legendar(cfg, pasta, etapas.append, correcoes=[{"de": "NeoJen", "para": "NeoGen"}])
    assert any("NeoGen" in f for f in r["frases"])
    assert (dir_pasta / "previa-legenda-v1.mp4").is_file()
    assert (dir_pasta / "_editor" / "legenda.srt").is_file()

    r = pipeline.exportar_final(cfg, pasta, etapas.append)
    final = dir_pasta / "01.mp4"
    info = video.sondar(final)
    assert (info.largura, info.altura) == (1080, 1920) and info.tem_audio
    assert info.tamanho < 50 * 1024 * 1024
    saida = _codecs(final)
    assert "h264,1080,1920,30/1" in saida and "aac" in saida
    assert r["etapa_usada"] == "legenda" and r["aviso"] is None
    # Limpeza: prévias e intermediários saíram, transcrição ficou.
    assert not list(dir_pasta.glob("previa-*"))
    assert not (dir_pasta / "_editor" / "montado.mp4").exists()
    assert (dir_pasta / "_editor" / "transcricao.json").is_file()
    # Nada sobrou na pasta temporária do container.
    assert not [p for p in cfg.pasta_trabalho.iterdir() if p.is_dir() and p.name != "trabalhos"]


def test_previa_nova_ganha_versao_e_antiga_vai_para_lixeira(ambiente):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    (dir_pasta / "previa-cortes.mp4").write_bytes(b"antiga, sem numero")  # nome da versao anterior do editor
    trechos = [cortes.Trecho("take1.mp4", 0.0, 5.8)]
    r1 = pipeline.cortar(cfg, pasta, trechos, cortes.Opcoes(), "preencher", lambda _: None)
    assert r1["previa"].endswith("previa-cortes-v1.mp4")
    assert not (dir_pasta / "previa-cortes.mp4").exists()
    pipeline.legendar(cfg, pasta, lambda _: None)
    r2 = pipeline.cortar(cfg, pasta, trechos, cortes.Opcoes(), "preencher", lambda _: None)
    assert r2["previa"].endswith("previa-cortes-v2.mp4")
    assert sorted(p.name for p in dir_pasta.glob("previa-*")) == ["previa-cortes-v2.mp4"]  # legenda antiga saiu
    pipeline.legendar(cfg, pasta, lambda _: None)
    r3 = pipeline.legendar(cfg, pasta, lambda _: None)
    assert r3["previa"].endswith("previa-legenda-v2.mp4")
    assert sorted(p.name for p in dir_pasta.glob("previa-*")) == ["previa-cortes-v2.mp4", "previa-legenda-v2.mp4"]


def test_legenda_aparece_no_video(ambiente):
    """Compara um quadro com e sem legenda na faixa onde ela fica."""
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    pipeline.cortar(cfg, pasta, [cortes.Trecho("take1.mp4", 0.0, 5.8)], cortes.Opcoes(), "preencher", lambda _: None)
    pipeline.legendar(cfg, pasta, lambda _: None)

    def faixa(arquivo):
        # Faixa logo acima da margem padrão da base (fim da legenda em y=1360), em t=1 s (quando há fala).
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1.0", "-i", str(arquivo), "-frames:v", "1",
                            "-vf", f"crop=1080:300:0:{FIM_LEGENDA - 300},format=gray", "-f", "rawvideo", "-"],
                           capture_output=True, check=True)
        return r.stdout

    a, b = faixa(dir_pasta / "_editor" / "montado.mp4"), faixa(dir_pasta / "_editor" / "legendado.mp4")
    diferentes = sum(1 for x, y in zip(a, b) if abs(x - y) > 40)
    assert diferentes > 2000

    def base_livre(arquivo):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1.0", "-i", str(arquivo), "-frames:v", "1",
                            "-vf", f"crop=1080:{ABAIXO}:0:{FIM_LEGENDA + 20},format=gray", "-f", "rawvideo", "-"],
                           capture_output=True, check=True)
        return r.stdout

    a, b = base_livre(dir_pasta / "_editor" / "montado.mp4"), base_livre(dir_pasta / "_editor" / "legendado.mp4")
    assert sum(1 for x, y in zip(a, b) if abs(x - y) > 40) < 200  # nada de legenda nos 672 px da base


def test_ajustar_e_take_sem_audio(ambiente, tmp_path):
    from tests.conftest import gerar_take
    cfg, dir_pasta = ambiente
    gerar_take(dir_pasta / "bruto" / "maos.mp4", 1280, 720, 3, audio=False)
    pasta = pastas.abrir(cfg, dir_pasta.name)
    r = pipeline.cortar(cfg, pasta, [cortes.Trecho("maos.mp4", 0.5, 2.5)],
                        cortes.Opcoes(remover_silencios=False, remover_vicios=False), "ajustar", lambda _: None)
    assert abs(r["duracao_s"] - 2.0) < 0.15
    assert video.sondar(dir_pasta / "_editor" / "montado.mp4").tem_audio


def test_erros_claros(ambiente):
    import pytest
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    with pytest.raises(ValueError, match="transcrever"):
        pipeline.cortar(cfg, pasta, [cortes.Trecho("take1.mp4", 0, 2)], cortes.Opcoes(), "preencher", print)
    with pytest.raises(ValueError, match="Não achei"):
        pipeline.cortar(cfg, pasta, [cortes.Trecho("nao-existe.mp4", 0, 2)], cortes.Opcoes(), "preencher", print)
    with pytest.raises(ValueError, match="cortar"):
        pipeline.legendar(cfg, pasta, print)
    with pytest.raises(pastas.ErroPasta):
        pastas.abrir(cfg, "../fora")


@pytest.mark.parametrize("estilo", estilos_legenda.NOMES)
def test_cada_estilo_queima_legenda_fora_da_base_livre(ambiente, estilo):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    pipeline.cortar(cfg, pasta, [cortes.Trecho("take1.mp4", 0.0, 5.8)], cortes.Opcoes(), "preencher", lambda _: None)
    r = pipeline.legendar(cfg, pasta, lambda _: None, estilo=estilo)
    assert r["estilo"] == estilo

    def recorte(arquivo, y, altura):
        res = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1.0", "-i", str(arquivo), "-frames:v", "1",
                              "-vf", f"crop=1080:{altura}:0:{y},format=gray", "-f", "rawvideo", "-"],
                             capture_output=True, check=True)
        return res.stdout

    montado, legendado = dir_pasta / "_editor" / "montado.mp4", dir_pasta / "_editor" / "legendado.mp4"
    acima, abaixo = (FIM_LEGENDA - 400, 400), (FIM_LEGENDA + 20, ABAIXO)
    faixa = sum(1 for x, y in zip(recorte(montado, *acima), recorte(legendado, *acima)) if abs(x - y) > 40)
    base = sum(1 for x, y in zip(recorte(montado, *abaixo), recorte(legendado, *abaixo)) if abs(x - y) > 40)
    assert faixa > 2000 and base < 200
    estado = json.loads((dir_pasta / "_editor" / "estado.json").read_text("utf-8"))
    assert estado["etapas"]["legenda"]["estilo"] == estilo
