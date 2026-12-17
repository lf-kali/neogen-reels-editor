"""0.4.1.1: restaurar devolve ao padrão os campos de uma camada já editada."""

import pytest

from editor_reels import camada_html, camada_logo, camada_texto, camadas, ferramentas_camadas
from tests.conftest import RAIZ
from tests.test_camadas_pr_b import montado  # noqa: F401 (fixture)

MARCA = RAIZ / "marca"
nada = lambda _: None  # noqa: E731


# ------------------------------------------------------------------ normalizar


def test_texto_volta_ao_padrao_so_nos_campos_pedidos():
    atual = camada_texto.normalizar({"texto": "Tela nova", "largura_max": 500, "alinhamento": "esquerda",
                                     "cor": "sol", "fundo": "caixa"})
    p = camada_texto.normalizar({}, atual, frozenset({"largura_max", "alinhamento"}))
    assert p["largura_max"] is None and p["alinhamento"] is None
    assert (p["texto"], p["cor"], p["fundo"]) == ("Tela nova", "sol", "caixa")  # o resto fica como estava


def test_logo_e_html_voltam_ao_padrao():
    atual = camada_logo.normalizar({"posicao": {"x": 100, "y": 380}, "largura": 400}, MARCA)
    p = camada_logo.normalizar({}, MARCA, atual, frozenset({"posicao"}))
    assert p["posicao"] == "base" and p["largura"] == 400
    cena = "const CENA = {dur: 1, fn: t => ''};"
    atual = camada_html.normalizar({"cena": cena, "estatico_a_partir": 0.5, "fps": 12})
    p = camada_html.normalizar({}, atual, frozenset({"estatico_a_partir"}))
    assert p["estatico_a_partir"] is None and p["fps"] == 12 and p["cena"] == cena


def test_conferir_restaurar_recusa_campo_sem_padrao_e_conflito():
    with pytest.raises(ValueError, match="Não dá para restaurar texto"):
        camadas.conferir_restaurar("texto", ["texto"], camada_texto.PADROES, set())
    with pytest.raises(ValueError, match="Não dá para restaurar cena"):
        camadas.conferir_restaurar("html", ["cena"], camada_html.PADROES, set())
    with pytest.raises(ValueError, match="Não dá para restaurar mescla"):
        camadas.conferir_restaurar("logo", ["mescla"], camada_logo.PADROES, set())
    with pytest.raises(ValueError, match="largura_max veio com valor e em restaurar"):
        camadas.conferir_restaurar("texto", ["largura_max"], camada_texto.PADROES, {"largura_max"})
    assert camadas.conferir_restaurar("texto", None, camada_texto.PADROES, set()) == frozenset()


def test_montar_devolve_z_mescla_e_opacidade_ao_padrao():
    doc = {"camadas": []}
    p = camada_texto.normalizar({"texto": "Oi"})
    c = camadas.montar(doc, "texto", 0, 1, p, z=70, mescla="screen", opacidade=0.4)
    doc = camadas.salvar(doc, c)
    e = camadas.montar(doc, "texto", 0, 1, p, c["id"], restaurar=frozenset({"z", "mescla"}))
    assert (e["z"], e["mescla"], e["opacidade"]) == (30, "normal", 0.4)
    e = camadas.montar(doc, "texto", 0, 1, p, c["id"], restaurar=frozenset({"opacidade"}))
    assert (e["z"], e["mescla"], e["opacidade"]) == (70, "screen", 1.0)


# ------------------------------------------------------------------ pelas ferramentas


def test_restaurar_pelas_ferramentas(montado):  # noqa: F811
    cfg, _, pasta = montado
    ferramentas_camadas.criar_texto(cfg, pasta, nada, {"texto": "Bateria nova", "largura_max": 400,
                                                       "alinhamento": "direita"}, None, 0.5, 3.0, z=60,
                                    opacidade=0.5)
    r = ferramentas_camadas.criar_texto(cfg, pasta, nada, {"cor": "papel"}, "c1",
                                        restaurar=["largura_max", "alinhamento", "z"])
    assert r["restaurados"] == {"alinhamento": None, "largura_max": None, "z": 30}
    c = camadas.achar(camadas.ler(pasta), "c1")
    assert c["params"]["largura_max"] is None and c["params"]["alinhamento"] is None
    assert (c["params"]["cor"], c["params"]["texto"], c["z"], c["opacidade"]) == ("papel", "Bateria nova", 30, 0.5)

    with pytest.raises(ValueError, match="veio com valor e em restaurar"):
        ferramentas_camadas.criar_texto(cfg, pasta, nada, {}, "c1", opacidade=0.8, restaurar=["opacidade"])
    with pytest.raises(ValueError, match="veio com valor e em restaurar"):
        ferramentas_camadas.criar_texto(cfg, pasta, nada, {"destaque": None}, "c1", restaurar=["destaque"])

    ferramentas_camadas.criar_logo(cfg, pasta, nada, {"posicao": {"x": 100, "y": 380}, "largura": 400}, None,
                                   1.0, 4.0)
    r = ferramentas_camadas.criar_logo(cfg, pasta, nada, {}, "c2", restaurar=["posicao", "largura"])
    assert r["restaurados"] == {"largura": 320, "posicao": "base"}
    assert "restaurados" not in ferramentas_camadas.criar_logo(cfg, pasta, nada, {"saida": "fade"}, "c2")

    cena = "const CENA = {dur: 1.0, fn: t => `<rect x='0' y='0' width='10' height='10' fill='${K.sol}'/>`};"
    ferramentas_camadas.criar_html(cfg, pasta, nada, {"cena": cena, "estatico_a_partir": 0.3}, None, 2.0,
                                   mescla="multiply")
    r = ferramentas_camadas.criar_html(cfg, pasta, nada, {}, "c3", restaurar=["estatico_a_partir", "mescla"])
    assert r["restaurados"] == {"estatico_a_partir": None, "mescla": "normal"}
    assert "estatico_a_partir" not in r  # o render novo não ficou estático
    c = camadas.achar(camadas.ler(pasta), "c3")
    assert c["params"]["estatico_a_partir"] is None and c["mescla"] == "normal"
