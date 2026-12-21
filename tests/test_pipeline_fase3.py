"""Fluxo da fase 3, sessão 2 (efeitos, textos e capa), com pasta local no lugar do Drive."""

import json
import subprocess

import pytest

from editor_reels import cortes, pastas, pipeline, textos, video
from editor_reels.fases.efeitos import Cobertura, Zoom
from tests.conftest import TranscritorFalso, gerar_take

TRECHOS = [cortes.Trecho("take1.mp4", 0.0, 5.8), cortes.Trecho("take2.mp4", 0.0, 4.6)]


def _estado(dir_pasta):
    return json.loads((dir_pasta / "_editor" / "estado.json").read_text("utf-8"))


@pytest.fixture
def cortado(ambiente):
    cfg, dir_pasta = ambiente
    (dir_pasta / "broll").mkdir()
    gerar_take(dir_pasta / "broll" / "bancada.mp4", 1280, 720, 3, audio=False)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=orange:s=800x600",
                    "-frames:v", "1", str(dir_pasta / "broll" / "peca.jpg")], check=True)
    pasta = pastas.abrir(cfg, dir_pasta.name)
    trans = TranscritorFalso()
    pipeline.transcrever(cfg, pasta, trans, lambda _: None)
    assert all(c.startswith("bruto-") for c in trans.chamadas) and len(trans.chamadas) == 2  # broll/ ignorado
    pipeline.cortar(cfg, pasta, TRECHOS, cortes.Opcoes(), "preencher", lambda _: None)
    return cfg, dir_pasta, pasta


def test_fluxo_completo_da_sessao_2(cortado):
    cfg, dir_pasta, pasta = cortado
    pipeline.aplicar_cor(cfg, pasta, lambda _: None, intensidade_lut=0.8)
    r = pipeline.aplicar_efeitos(cfg, pasta, lambda _: None,
                                 [Zoom(0.5, 1.5, 1.2, "suave")],
                                 [Cobertura("bancada.mp4", 0.5, 2.0, 1.0, "tela_cheia"),
                                  Cobertura("peca.jpg", 0, 3.5, 1.0, "janela")])
    assert r["zooms"] == 1 and r["coberturas"] == 2 and set(r["cor_no_broll"]) == {"bancada.mp4", "peca.jpg"}
    assert "etapas_para_refazer" not in r
    efeitos_mp4 = video.sondar(dir_pasta / "_editor" / "efeitos.mp4")
    montado = video.sondar(dir_pasta / "_editor" / "montado.mp4")
    assert (efeitos_mp4.largura, efeitos_mp4.altura) == (1080, 1920)
    assert abs(efeitos_mp4.duracao - montado.duracao) < 0.1

    r = pipeline.tratar_audio(cfg, pasta, lambda _: None)
    assert _estado(dir_pasta)["etapas"]["audio"]["arquivo"] == "audio.mp4"
    r = pipeline.legendar(cfg, pasta, lambda _: None, estilo="neogen",
                          gancho=textos.Gancho("Bateria no fim?", "fim", 2.0), cta=textos.Cta("Chama a NeoGen"),
                          logo=True)
    assert set(r["textos"]) == {"gancho", "cta"} and "fazer_capa" in r["proximo_passo"]
    ass = (dir_pasta / "_editor" / "legenda.ass").read_text("utf-8")
    assert ",Gancho," not in ass and ",CTA," not in ass  # PR D: gancho, CTA e logo viraram camadas
    doc = json.loads((dir_pasta / "_editor" / "camadas.json").read_text("utf-8"))
    assert [(c["tipo"], c.get("origem")) for c in doc["camadas"]] == [
        ("grafico", "legendar-gancho"), ("grafico", "legendar-cta"), ("midia", "legendar-logo")]
    assert doc["camadas"][0]["params"]["dados"] == {"texto": "Bateria no fim?", "destaque": "fim"}
    assert r["textos"]["gancho"] == {"inicio": 0.0, "fim": 2.0} and any("agora são camadas" in a for a in r["avisos"])
    assert sorted(_estado(dir_pasta)["etapas"]["compor"]["camadas"]) == ["c1", "c2", "c3"]

    # Margem alta: a legenda sobe, e no tempo do CTA volta para a margem padrão.
    r = pipeline.legendar(cfg, pasta, lambda _: None, estilo="neogen", cta=textos.Cta("Chama a NeoGen"),
                          logo=True, margem_inferior=1000)
    ass = (dir_pasta / "_editor" / "legenda.ass").read_text("utf-8")
    doc = json.loads((dir_pasta / "_editor" / "camadas.json").read_text("utf-8"))
    assert [c["id"] for c in doc["camadas"]] == ["c1", "c2", "c3"]  # chamar de novo edita, não duplica
    assert r["frases_desviadas"] >= 1
    assert ",2,105,105,1000,1" in ass and "Style: NeoGenBase," in ass and ",2,105,105,560,1" in ass
    assert _estado(dir_pasta)["etapas"]["legenda"]["margem_inferior"] == 1000
    with pytest.raises(ValueError, match="posicao='base'"):
        pipeline.legendar(cfg, pasta, lambda _: None, posicao="centro", margem_inferior=1000)

    r = pipeline.fazer_capa(cfg, pasta, lambda _: None, titulo="Bateria no fim", destaque="fim")
    assert len(r["candidatos"]) == 4 and r["folha_de_contato"].endswith("previa-capa-candidatos-v1.jpg")
    assert r["momento"] == max(r["candidatos"], key=lambda c: c["nitidez"])["segundo"]
    assert (dir_pasta / "capa.png").is_file() and (dir_pasta / "capa-frame.png").is_file()
    assert _estado(dir_pasta)["capa"]["origem"] == "compor"

    r = pipeline.fazer_capa(cfg, pasta, lambda _: None, momento=2.5, titulo="Bateria no fim")
    assert r["momento"] == 2.5 and (dir_pasta / "previa-capa-candidatos-v2.jpg").is_file()
    assert not (dir_pasta / "previa-capa-candidatos-v1.jpg").exists()

    r = pipeline.exportar_final(cfg, pasta, lambda _: None)
    assert r["etapa_usada"] == "legenda" and r["capa"] == "capa.png" and r["aviso"] is None
    assert (dir_pasta / "01.mp4").is_file() and (dir_pasta / "capa.png").is_file()
    assert not list(dir_pasta.glob("previa-*"))
    assert not (dir_pasta / "_editor" / "efeitos.mp4").exists()


def test_refazer_imagem_invalida_a_capa_e_legenda_nao(cortado):
    cfg, dir_pasta, pasta = cortado
    pipeline.aplicar_efeitos(cfg, pasta, lambda _: None, [Zoom(1.0, 2.0, 1.1, "seco")], [])
    pipeline.legendar(cfg, pasta, lambda _: None)
    pipeline.fazer_capa(cfg, pasta, lambda _: None, titulo="Olha isso")

    r = pipeline.legendar(cfg, pasta, lambda _: None, estilo="neogen")
    assert "etapas_para_refazer" not in r  # legenda nova não mexe na capa
    assert (dir_pasta / "capa.png").is_file()

    r = pipeline.aplicar_efeitos(cfg, pasta, lambda _: None, [Zoom(1.0, 2.0, 1.2, "seco")], [])
    assert r["etapas_para_refazer"] == ["legenda", "capa"]
    assert "legendar, fazer_capa" in r["avisos"][0]
    assert not (dir_pasta / "capa.png").exists() and not list(dir_pasta.glob("previa-capa-*"))
    assert _estado(dir_pasta)["capa"]["pendente"] is True

    # Com a capa pendente, exportar grava o 01.mp4 mas não limpa (a capa ainda usa os intermediários).
    r = pipeline.exportar_final(cfg, pasta, lambda _: None)
    assert "fazer_capa" in r["aviso"] and r["limpos"] == [] and "capa" not in r
    assert (dir_pasta / "_editor" / "efeitos.mp4").is_file()

    r = pipeline.fazer_capa(cfg, pasta, lambda _: None)  # sem título: só o frame limpo
    assert "capa" not in r and (dir_pasta / "capa-frame.png").is_file()
    r = pipeline.exportar_final(cfg, pasta, lambda _: None)
    assert r["limpos"] and not (dir_pasta / "_editor" / "efeitos.mp4").exists()

    r = pipeline.cortar(cfg, pasta, TRECHOS, cortes.Opcoes(), "preencher", lambda _: None)
    # O exportar zerou as etapas de vídeo, mas a capa é de um corte que deixou de valer.
    assert r["etapas_para_refazer"] == ["capa"] and not (dir_pasta / "capa-frame.png").exists()


def test_cortar_de_novo_pede_efeitos_e_capa(cortado):
    cfg, dir_pasta, pasta = cortado
    pipeline.aplicar_efeitos(cfg, pasta, lambda _: None, [Zoom(1.0, 2.0)], [])
    pipeline.fazer_capa(cfg, pasta, lambda _: None)
    r = pipeline.cortar(cfg, pasta, TRECHOS, cortes.Opcoes(), "preencher", lambda _: None)
    assert r["etapas_para_refazer"] == ["efeitos", "capa"]
    assert "aplicar_efeitos, fazer_capa" in r["avisos"][0]


def test_erros_claros(cortado):
    cfg, dir_pasta, pasta = cortado
    with pytest.raises(ValueError, match="Não achei 'nao.mp4' em broll/. Arquivos: bancada.mp4, peca.jpg"):
        pipeline.aplicar_efeitos(cfg, pasta, lambda _: None, [], [Cobertura("nao.mp4", 0, 1, 1)])
    with pytest.raises(ValueError, match="passa do fim do vídeo"):
        pipeline.aplicar_efeitos(cfg, pasta, lambda _: None, [], [Cobertura("bancada.mp4", 0, 9.0, 2.0)])
    with pytest.raises(ValueError, match="passa do fim do arquivo"):
        pipeline.aplicar_efeitos(cfg, pasta, lambda _: None, [], [Cobertura("bancada.mp4", 2.5, 1.0, 1.0)])
    with pytest.raises(ValueError, match="A logo entra junto com o CTA"):
        pipeline.legendar(cfg, pasta, lambda _: None, logo=True)
    with pytest.raises(ValueError, match="fora do vídeo"):
        pipeline.fazer_capa(cfg, pasta, lambda _: None, momento=60)
    duracao = video.sondar(dir_pasta / "_editor" / "montado.mp4").duracao
    with pytest.raises(ValueError, match="fora do vídeo"):  # depois do último quadro
        pipeline.fazer_capa(cfg, pasta, lambda _: None, momento=duracao - 0.01)
    r = pipeline.fazer_capa(cfg, pasta, lambda _: None, momento=round(duracao - 1 / video.FPS - 0.005, 3))
    assert (dir_pasta / "capa-frame.png").is_file() and r["momento"] > duracao - 0.1


def test_momento_no_ultimo_quadro_real(ambiente):
    """100 quadros a 30 fps: o ffprobe dá 3.333333 s e o último quadro (3.3 s) tem de ser aceito."""
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    origem = dir_pasta / "_editor" / "montado.mp4"
    origem.parent.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=1080x1920:r=30",
                    "-frames:v", "100", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    str(origem)], check=True)
    pasta.gravar_json(pipeline.ARQ_ESTADO, {"etapas": {"montagem": {"arquivo": "montado.mp4"}}})
    r = pipeline.fazer_capa(cfg, pasta, lambda _: None, momento=3.3)
    assert r["momento"] == 3.3 and (dir_pasta / "capa-frame.png").is_file()
    with pytest.raises(ValueError, match=r"use de 0 a 3\.30 s"):
        pipeline.fazer_capa(cfg, pasta, lambda _: None, momento=3.32)
    with pytest.raises(ValueError, match="máximo é 5"):
        pipeline.fazer_capa(cfg, pasta, lambda _: None, titulo="um dois três quatro cinco seis")


def test_capa_sem_logo_no_repositorio_avisa(cortado, tmp_path):
    from dataclasses import replace
    cfg, dir_pasta, pasta = cortado
    r = pipeline.fazer_capa(replace(cfg, pasta_marca=tmp_path), pasta, lambda _: None, titulo="Olha")
    assert "sem logo" in r["avisos"][0] and (dir_pasta / "capa.png").is_file()


def test_sem_parametros_novos_o_fluxo_antigo_nao_muda(cortado):
    cfg, dir_pasta, pasta = cortado
    r = pipeline.legendar(cfg, pasta, lambda _: None)
    assert "textos" not in r
    r = pipeline.exportar_final(cfg, pasta, lambda _: None)
    assert r["etapa_usada"] == "legenda" and "capa" not in r and r["aviso"] is None
