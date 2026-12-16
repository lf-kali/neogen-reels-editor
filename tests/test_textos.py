"""Gancho, CTA e logo dentro do legendar (textos.py e legenda.queimar)."""

import subprocess

import numpy as np
import pytest

from editor_reels import legenda, marca, textos, video
from editor_reels.config import Config, Legenda
from editor_reels.textos import Cta, Gancho

FRASES = [
    {"i": 0.2, "f": 1.4, "palavras": [{"p": "Bateria", "i": 0.2, "f": 0.7}, {"p": "estufada?", "i": 0.75, "f": 1.2}]},
    {"i": 2.0, "f": 3.0, "palavras": [{"p": "Troca", "i": 2.0, "f": 2.4}, {"p": "hoje.", "i": 2.45, "f": 2.8}]},
    {"i": 7.0, "f": 8.0, "palavras": [{"p": "Chama", "i": 7.0, "f": 7.4}, {"p": "agora.", "i": 7.45, "f": 7.9}]},
]


def _ass(posicao="base", estilo="neogen", gancho=None, cta=None, duracao=10.0):
    base = legenda.gerar_ass(FRASES, Legenda(), posicao, estilo=estilo)
    return textos.mesclar(base, posicao, gancho, cta, duracao)


def _dialogos(ass):
    return [l for l in ass.splitlines() if l.startswith("Dialogue:")]


def test_sem_textos_o_ass_nao_muda():
    base = legenda.gerar_ass(FRASES, Legenda(), "base", estilo="neogen")
    assert textos.mesclar(base, "base", None, None, 10.0) == base


def test_gancho_com_pop_fade_e_destaque_amarelo():
    ass = _ass(gancho=Gancho("Bateria ESTUFADA? Olha isso", destaque="estufada", duracao=2.5))
    assert "Style: Gancho,Inter ExtraBold,97," in ass
    gancho = [d for d in _dialogos(ass) if ",Gancho," in d][0]
    assert gancho.startswith("Dialogue: 2,0:00:00.00,0:00:02.50,Gancho")
    assert r"\fscx80\fscy80\t(0,150,\fscx100\fscy100)" in gancho and r"\fad(0,250)" in gancho
    amarelo = f"&H{legenda.hex_para_ass(marca.AMARELO_SOL)[4:]}&"
    assert f"{{\\1c{amarelo}}}ESTUFADA?" in gancho  # o destaque acha a palavra sem caixa e pontuação
    linha = next(l for l in ass.splitlines() if l.startswith("Style: Gancho"))
    assert linha.split(",")[18:22] == ["8", "100", "100", str(textos.GANCHO_Y)]  # topo, a partir do y=300


def test_cta_padrao_nos_ultimos_3s_no_meio_sem_caixa():
    ass = _ass(cta=Cta("Chama no WhatsApp"))
    cta = [d for d in _dialogos(ass) if ",CTA," in d][0]
    assert cta.startswith("Dialogue: 2,0:00:07.00,0:00:10.00,CTA")
    assert rf"\pos(540,{textos.CTA_BASE_Y})" in cta
    linha = next(l for l in ass.splitlines() if l.startswith("Style: CTA"))
    assert linha.split(",")[15] == "1"  # BorderStyle 1: contorno, não caixa
    assert textos.TOPO_SEGURO < textos.CTA_BASE_Y < video.ALTURA - textos.BASE_SEGURA


def test_legenda_no_topo_desce_durante_o_gancho():
    ass = _ass(posicao="topo", gancho=Gancho("Olha isso", duracao=1.5))
    assert "Style: NeoGenBase," in ass
    base = next(l for l in ass.splitlines() if l.startswith("Style: NeoGenBase"))
    assert base.split(",")[18] == "2"
    legenda_eventos = [d for d in _dialogos(ass) if ",Gancho," not in d]
    no_gancho = [d for d in legenda_eventos if d.split(",")[1] < "0:00:01.50"]
    depois = [d for d in legenda_eventos if d.split(",")[1] >= "0:00:01.50"]
    assert no_gancho and all(",NeoGenBase," in d for d in no_gancho)
    assert depois and all(",NeoGen," in d for d in depois)


def test_legenda_no_topo_desce_durante_gancho_e_cta():
    # CTA longo (várias linhas) sobe até o topo: a legenda de topo também sai do caminho dele.
    ass = _ass(posicao="topo", gancho=Gancho("Olha", duracao=1.5),
               cta=Cta("Chama a NeoGen no WhatsApp que a gente busca o teu celular em casa", inicio=6.5))
    legenda_eventos = [d for d in _dialogos(ass) if ",Gancho," not in d and ",CTA," not in d]
    no_cta = [d for d in legenda_eventos if d.split(",")[1] >= "0:00:06.50"]
    meio = [d for d in legenda_eventos if "0:00:01.50" <= d.split(",")[1] < "0:00:06.50"]
    assert no_cta and all(",NeoGenBase," in d for d in no_cta)
    assert meio and all(",NeoGen," in d for d in meio)


def test_legenda_no_centro_desce_durante_o_cta_e_caixa_tambem():
    ass = _ass(posicao="centro", estilo="caixa", cta=Cta("Chama", inicio=6.5))
    assert "Style: NeoGenCaixaBase," in ass and "Style: NeoGenBase," in ass
    finais = [d for d in _dialogos(ass) if d.split(",")[1] >= "0:00:07.00" and ",CTA," not in d]
    assert finais and all("Base," in d.split(",")[3] + "," for d in finais)


def test_legenda_na_base_nao_muda_de_lugar():
    ass = _ass(posicao="base", gancho=Gancho("Olha"), cta=Cta("Chama"))
    assert "Base," not in ass


def test_validacoes_dos_textos():
    with pytest.raises(ValueError, match="não está no texto"):
        _ass(gancho=Gancho("Olha isso", destaque="aquilo"))
    with pytest.raises(ValueError, match="se sobrepõem"):
        textos.janelas(Gancho("A", duracao=5), Cta("B", inicio=4), 10)
    with pytest.raises(ValueError, match="fora do vídeo"):
        textos.janelas(None, Cta("B", inicio=12), 10)
    with pytest.raises(ValueError, match="uma palavra só"):
        textos.indice_destaque("Olha isso", "olha isso")
    # Vídeo curto: o CTA padrão começa quando o gancho termina, em vez de bater nele.
    assert textos.janelas(Gancho("A", duracao=2), Cta("B"), 4)["cta"] == (2.0, 4)
    assert textos.janelas(Gancho("A", duracao=20), None, 4)["gancho"] == (0.0, 4)
    with pytest.raises(ValueError, match="ocupa o vídeo inteiro"):
        textos.janelas(Gancho("A"), Cta("B"), 1.63)


def test_texto_escapa_chaves():
    assert "{" not in textos.texto_ass("Oi {\\b1}", None).replace("{\\1c", "")


def test_logo_falta_da_erro_claro(tmp_path):
    with pytest.raises(ValueError, match="não está em marca/"):
        textos.arquivo_logo(tmp_path)
    assert textos.arquivo_logo(Config().pasta_marca).name == marca.LOGO_BRANCA_HORIZONTAL


def test_queimar_com_logo_na_mesma_passada(tmp_path):
    origem = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x303030:s=1080x1920:r=30:d=4",
                    "-f", "lavfi", "-i", "sine=duration=4", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(origem)], check=True)
    ass = tmp_path / "l.ass"
    ass.write_text(_ass(gancho=Gancho("Olha", duracao=1.5), cta=Cta("Chama", inicio=2.5), duracao=4.0), "utf-8")
    logo = textos.arquivo_logo(Config().pasta_marca)
    saida = tmp_path / "s.mp4"
    filtro = (textos.entrada_logo(logo, 2.5, 4.0), textos.filtro_logo("sub", "1:v", 2.5, "v"))
    legenda.queimar(origem, ass, saida, Config().pasta_fontes, filtro)
    info = video.sondar(saida)
    assert (info.largura, info.altura) == (1080, 1920) and info.tem_audio and abs(info.duracao - 4) < 0.1

    def faixa_logo(t):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(saida), "-frames:v", "1",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
        q = np.frombuffer(r.stdout, np.uint8).reshape(1920, 1080, 3)
        return q[textos.LOGO_Y:textos.LOGO_Y + 110, 300:780]

    assert faixa_logo(1.0).max() < 80  # antes do CTA: sem logo
    assert (faixa_logo(3.5).min(axis=2) > 230).sum() > 2000  # depois do fade: logo branca na tela


# ------------------------------------------------------------------ margem_inferior (0.3.3)


def _ass_margem(margem, gancho=None, cta=None, estilo="neogen", duracao=10.0):
    base = legenda.gerar_ass(FRASES, Legenda(), "base", estilo=estilo, margem_inferior=margem)
    return textos.mesclar(base, "base", gancho, cta, duracao, margem)


def _margens(ass):
    """MarginV de cada estilo do .ass."""
    return {l[7:].split(",")[0]: int(l[7:].split(",")[21]) for l in ass.splitlines() if l.startswith("Style: ")}


def _estilos_por_inicio(ass):
    return {d.split(",")[1]: d.split(",")[3] for d in _dialogos(ass) if d.split(",")[3].startswith("NeoGen")}


def test_margem_alta_sem_cta_vale_no_video_todo():
    ass = _ass_margem(1100)
    assert _margens(ass) == {"NeoGen": 1100}
    assert set(_estilos_por_inicio(ass).values()) == {"NeoGen"}


@pytest.mark.parametrize("estilo", ["neogen", "caixa", None])
def test_margem_alta_volta_para_a_padrao_no_tempo_do_cta_e_do_gancho(estilo):
    ass = _ass_margem(1100, gancho=Gancho("Olha", duracao=1.5), cta=Cta("Chama", inicio=6.5), estilo=estilo)
    margens = _margens(ass)
    assert margens["NeoGen"] == 1100 and margens["NeoGenBase"] == legenda.MARGEM_BASE
    if estilo == "caixa":
        assert margens["NeoGenCaixa"] == 1100 and margens["NeoGenCaixaBase"] == legenda.MARGEM_BASE
    por_inicio = _estilos_por_inicio(ass)
    assert por_inicio["0:00:00.20"].endswith("Base")  # no tempo do gancho
    assert por_inicio["0:00:02.00"] in ("NeoGen", "NeoGenCaixa")  # entre gancho e CTA: na margem pedida
    assert por_inicio["0:00:07.00"].endswith("Base")  # no tempo do CTA


def test_margem_alta_so_com_cta_move_so_o_fim():
    ass = _ass_margem(900, cta=Cta("Chama", inicio=6.5))
    por_inicio = _estilos_por_inicio(ass)
    assert por_inicio["0:00:00.20"] == "NeoGen" and por_inicio["0:00:02.00"] == "NeoGen"
    assert por_inicio["0:00:07.00"] == "NeoGenBase"


@pytest.mark.parametrize("margem", [None, 180, 500, 560, 712])
def test_margem_baixa_ou_padrao_nao_move_nada(margem):
    ass = _ass_margem(margem, gancho=Gancho("Olha", duracao=1.5), cta=Cta("Chama", inicio=6.5))
    assert _margens(ass)["NeoGen"] == (margem or legenda.MARGEM_BASE) and "NeoGenBase" not in _margens(ass)
    assert set(_estilos_por_inicio(ass).values()) == {"NeoGen"}
