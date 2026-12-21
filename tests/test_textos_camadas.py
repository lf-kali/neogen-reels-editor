"""Desvio da legenda pelas caixas de texto e painéis de gráfico (PR D) e gancho, CTA e logo como camadas."""

import re

import pytest

from editor_reels import textos, textos_camadas
from editor_reels.legenda import MARGEM_BASE

ESTILO = ("Style: {nome},Inter ExtraBold,76,&H00FFFFFF,&H00FFFFFF,&H00181A1B,&H80000000,-1,0,0,0,100,100,0,0,1,"
          "7,0,{alin},105,105,{mv},1")


def _ass(alin: int, mv: int, eventos: list[tuple[float, float, str]]) -> str:
    def t(s):
        return f"0:00:{int(s):02d}.{round((s % 1) * 100):02d}"
    linhas = ["[V4+ Styles]", "Format: Name, ...", ESTILO.format(nome="NeoGen", alin=alin, mv=mv), "", "[Events]",
              "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    linhas += [f"Dialogue: 0,{t(a)},{t(b)},NeoGen,,0,0,0,,{texto}" for a, b, texto in eventos]
    return "\n".join(linhas) + "\n"


def _estilos_dos_eventos(ass: str) -> list[str]:
    return [linha.split(",", 9)[3] for linha in ass.splitlines() if linha.startswith("Dialogue: ")]


def test_caixas_de_texto_e_grafico():
    doc = {"camadas": [
        {"id": "c1", "tipo": "texto", "inicio": 0, "fim": 2, "caixa": [100, 400, 900, 520]},
        {"id": "c2", "tipo": "grafico", "inicio": 1, "fim": 4, "desenho": {"painel": {"x": 65, "y": 260, "l": 950,
                                                                                       "a": 342}}},
        {"id": "c3", "tipo": "midia", "inicio": 0, "fim": 9, "caixa": [0, 0, 1080, 1920]},  # mídia não conta
    ]}
    assert textos_camadas.caixas(doc) == [(0, 2, 400, 520), (1, 4, 260, 602)]


def test_legenda_no_topo_desce_para_a_base_no_tempo_do_painel():
    ass = _ass(8, 289, [(0.0, 1.0, "Tela trincou"), (2.5, 3.5, "no meio"), (4.5, 5.0, "da corrida")])
    novo, movidas = textos_camadas.desviar(ass, [(0.0, 3.0, 260, 602)])
    assert movidas == 2 and _estilos_dos_eventos(novo) == ["NeoGenBase", "NeoGenBase", "NeoGen"]
    base = next(linha for linha in novo.splitlines() if linha.startswith("Style: NeoGenBase,"))
    assert base.endswith(f",2,105,105,{MARGEM_BASE},1")


def test_sem_cruzar_nada_fica_igual():
    ass = _ass(2, MARGEM_BASE, [(0.0, 1.0, "Bateria nova")])
    assert textos_camadas.desviar(ass, [(0.0, 3.0, 260, 602)]) == (ass, 0)  # painel no topo, legenda na base
    assert textos_camadas.desviar(ass, [(2.0, 3.0, 1200, 1350)]) == (ass, 0)  # na base, mas em outro tempo
    assert textos_camadas.desviar(ass, []) == (ass, 0)


def test_base_ocupada_sobe_para_acima_da_caixa():
    ass = _ass(2, MARGEM_BASE, [(0.5, 1.5, "Chama no WhatsApp")])
    novo, movidas = textos_camadas.desviar(ass, [(0.0, 2.0, 1200, 1350)])
    assert movidas == 1
    evento = next(linha for linha in novo.splitlines() if linha.startswith("Dialogue: "))
    assert ",NeoGenBase," in evento
    y = int(re.search(r"\\pos\(540,(\d+)\)", evento).group(1))
    assert y == 1200 - textos_camadas.FOLGA_DESVIO


def test_faixa_por_alinhamento():
    assert textos_camadas.faixa(2, 560, 100) == (1260, 1360)
    assert textos_camadas.faixa(8, 289, 100) == (289, 389)
    assert textos_camadas.faixa(5, 0, 100) == (910, 1010)


def test_gancho_ajustado_fica_entre_2_e_6_s():
    assert textos_camadas.gancho_ajustado(textos.Gancho("Oi", None, 1.0)).duracao == 2.0
    assert textos_camadas.gancho_ajustado(textos.Gancho("Oi", None, 9.0)).duracao == 6.0
    assert textos_camadas.gancho_ajustado(None) is None


@pytest.fixture
def cortado(ambiente):
    from editor_reels import cortes, pastas, pipeline
    from tests.conftest import TranscritorFalso
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    trechos = [cortes.Trecho("take1.mp4", 0.0, 5.8), cortes.Trecho("take2.mp4", 0.0, 4.6)]
    pipeline.cortar(cfg, pasta, trechos, cortes.Opcoes(), "preencher", lambda _: None)
    return cfg, pasta


def test_legendar_com_logo_sem_cta_recusa_sem_criar_nada(cortado):
    from editor_reels import camadas, pipeline
    cfg, pasta = cortado
    with pytest.raises(ValueError, match="mande cta com logo=True"):
        pipeline.legendar(cfg, pasta, lambda _: None, logo=True)
    assert camadas.ler(pasta)["camadas"] == []


def test_camada_do_gancho_editada_a_mao_continua_do_legendar(cortado):
    from editor_reels import camadas, ferramentas_camadas
    cfg, pasta = cortado
    nada = lambda _: None  # noqa: E731
    feitas = textos_camadas.para_camadas(cfg, pasta, nada, textos.Gancho("Tela trincou?", None, 3.0), None, False,
                                         10.0)
    cid = feitas["gancho"]["id"]
    ferramentas_camadas.criar_grafico(cfg, pasta, nada, {"fundo": "primary"}, cid, previa=False)
    assert camadas.achar(camadas.ler(pasta), cid)["origem"] == "legendar-gancho"  # edição pelo id mantém a origem
    de_novo = textos_camadas.para_camadas(cfg, pasta, nada, textos.Gancho("Celular caiu?", None, 3.0), None, False,
                                          10.0)
    camada = camadas.achar(camadas.ler(pasta), cid)
    assert de_novo["gancho"]["id"] == cid and len(camadas.ler(pasta)["camadas"]) == 1
    assert camada["params"]["dados"]["texto"] == "Celular caiu?" and camada["params"]["fundo"] == "primary"


def test_sobe_acima_de_todas_as_caixas_do_caminho():
    # Logo do legendar na base (1079-1181) e o painel do CTA logo acima (670-1049): a frase sobe acima dos dois.
    ass = _ass(2, MARGEM_BASE, [(0.5, 1.5, "Chama no WhatsApp que a gente busca")])
    novo, _ = textos_camadas.desviar(ass, [(0.0, 2.0, 1079, 1181), (0.0, 2.0, 670, 1049)])
    y = int(re.search(r"\\pos\(540,(\d+)\)", novo).group(1))
    assert y == 670 - textos_camadas.FOLGA_DESVIO


def test_sem_lugar_livre_fica_na_base():
    ass = _ass(2, MARGEM_BASE, [(0.5, 1.5, "Chama no WhatsApp")])
    novo, movidas = textos_camadas.desviar(ass, [(0.0, 2.0, 300, 1350)])
    assert movidas == 1 and "\\pos(" not in novo and ",NeoGenBase," in novo


def test_logo_do_legendar_conta_e_midia_comum_nao():
    doc = {"camadas": [
        {"id": "c1", "tipo": "midia", "inicio": 0, "fim": 9, "caixa": [300, 1079, 780, 1181], "origem": "legendar-logo"},
        {"id": "c2", "tipo": "midia", "inicio": 0, "fim": 9, "caixa": [0, 0, 1080, 1920]},
    ]}
    assert textos_camadas.caixas(doc) == [(0, 9, 1079, 1181)]


def test_logo_fica_30_px_abaixo_do_painel_do_cta(cortado):
    from editor_reels import camadas
    cfg, pasta = cortado
    feitas = textos_camadas.para_camadas(cfg, pasta, lambda _: None, None,
                                         textos.Cta("Chama no WhatsApp que a gente busca"), True, 10.0)
    doc = camadas.ler(pasta)
    painel = camadas.achar(doc, feitas["cta"]["id"])["desenho"]["painel"]
    logo = camadas.achar(doc, feitas["logo"]["id"])
    assert logo["caixa"][1] == painel["y"] + painel["a"] + textos_camadas.FOLGA_LOGO
    assert logo["caixa"][0] == 300 and logo["params"]["arquivo"] == textos_camadas.LOGO_MIDIA
    assert (logo["inicio"], logo["fim"]) == (7.0, 10.0) and logo["origem"] == "legendar-logo"


def test_cta_invalido_nao_deixa_o_gancho_gravado(cortado):
    from editor_reels import camadas
    cfg, pasta = cortado
    with pytest.raises(ValueError, match="cta: .*90"):
        textos_camadas.para_camadas(cfg, pasta, lambda _: None, textos.Gancho("Tela trincou?"),
                                    textos.Cta("a " * 60), False, 10.0)
    assert camadas.ler(pasta)["camadas"] == []
