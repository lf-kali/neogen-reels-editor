"""grafico_animado (PR C): formato brasileiro, validação, desenho, render nos dois modos e o compor."""

import json
import subprocess
from pathlib import Path

import pytest

from editor_reels import camadas, cortes, ferramentas_camadas, grafico, motor_html, pastas, pipeline, video
from tests.conftest import RAIZ, TranscritorFalso

FONTES = RAIZ / "fontes"
BASE = motor_html.pagina_base(FONTES, RAIZ / "marca")
NUMERO = {"tipo": "numero", "dados": {"valor": 90, "sufixo": " dias", "legenda": "de garantia"},
          "titulo": "Garantia NeoGen"}
BARRAS = {"tipo": "barras", "dados": {"itens": [{"rotulo": "Tela original", "valor": 320},
                                                {"rotulo": "Tela paralela", "valor": 180},
                                                {"rotulo": "Película", "valor": 40}],
                                      "unidade": "R$", "destacar": "Tela original"}, "titulo": "Quanto custa"}
LISTA = {"tipo": "lista", "dados": {"itens": ["Backup dos dados", "Diagnóstico", "Orçamento"]}}
FRASE = {"tipo": "frase", "dados": {"texto": "Tela trincou no meio da corrida?", "destaque": "corrida"}}


# ------------------------------------------------------------------ formato brasileiro


@pytest.mark.parametrize("valor, casas, esperado", [
    (0, 0, "0"), (7, 0, "7"), (90, 0, "90"), (1250, 0, "1.250"), (1250.5, 2, "1.250,50"),
    (1000000, 0, "1.000.000"), (-7, 0, "-7"), (-1250.5, 2, "-1.250,50"), (-0.001, 2, "0,00"),
    (2.5, 0, "3"), (0.125, 2, "0,13"), (999.995, 2, "1.000,00"),
])
def test_formatar_br(valor, casas, esperado):
    assert grafico.formatar_br(valor, casas) == esperado


@pytest.mark.parametrize("unidade, esperado", [("R$", "R$ 320"), ("%", "320%"), ("min", "320 min"), ("", "320")])
def test_com_unidade(unidade, esperado):
    assert grafico.com_unidade("320", unidade) == esperado


# ------------------------------------------------------------------ validação


@pytest.mark.parametrize("parcial, erro", [
    ({"dados": {"valor": 1}}, "precisa de tipo"),
    ({"tipo": "pizza", "dados": {}}, "tipo do gráfico"),
    ({"tipo": "numero"}, "precisa de dados"),
    ({"tipo": "numero", "dados": {}}, "dados.valor"),
    ({"tipo": "numero", "dados": {"valor": "90"}}, "precisa ser um número"),
    ({"tipo": "numero", "dados": {"valor": float("nan")}}, "precisa ser um número"),
    ({"tipo": "numero", "dados": {"valor": 1, "casas_decimais": 3}}, "casas_decimais vai de 0 a 2"),
    ({"tipo": "numero", "dados": {"valor": 1e30}}, "grande demais"),
    ({"tipo": "barras", "dados": {"itens": [{"rotulo": "A", "valor": 1e30}, {"rotulo": "B", "valor": 2}]}},
     "grande demais"),
    ({"tipo": "numero", "dados": {"valor": 1, "cor": "azul"}}, "não aceitam cor"),
    ({"tipo": "barras", "dados": {"itens": [{"rotulo": "A", "valor": 1}]}}, "2 a 4 itens"),
    ({"tipo": "barras", "dados": {"itens": [{"rotulo": "A", "valor": 1}] * 5}}, "2 a 4 itens"),
    ({"tipo": "barras", "dados": {"itens": [{"rotulo": "A", "valor": 1}, {"rotulo": "B"}]}}, "rotulo, valor"),
    ({"tipo": "barras", "dados": {"itens": [{"rotulo": "A", "valor": 1}, {"rotulo": "B", "valor": -2}]}},
     "negativo"),
    ({"tipo": "barras", "dados": {"itens": [{"rotulo": "A", "valor": 1}, {"rotulo": "A", "valor": 2}]}},
     "diferentes"),
    ({"tipo": "barras", "dados": {"itens": [{"rotulo": "A" * 25, "valor": 1}, {"rotulo": "B", "valor": 2}]}},
     "passa de 24"),
    ({"tipo": "barras", "dados": {"itens": [{"rotulo": "A", "valor": 1}, {"rotulo": "B", "valor": 2}],
                                  "destacar": "C"}}, "um dos rótulos"),
    ({"tipo": "lista", "dados": {"itens": ["só um"]}}, "2 a 5 itens"),
    ({"tipo": "lista", "dados": {"itens": ["a", "b" * 29]}}, "passa de 28"),
    ({"tipo": "lista", "dados": {"itens": ["a", ""]}}, "não vazio"),
    ({**LISTA, "duracao": 1.5}, "duracao vai de 2 a 6"),
    ({**LISTA, "duracao": 7}, "duracao vai de 2 a 6"),
    ({**LISTA, "modo": "janela"}, "modo"),
    ({**LISTA, "posicao": "base"}, "posicao"),
    ({**LISTA, "fundo": "sol"}, "fundo"),
    ({**LISTA, "transicao_fundo": "lenta"}, "transicao_fundo"),
    ({**LISTA, "titulo": "x" * 41}, "passa de 40"),
    ({**LISTA, "cor": "azul"}, "não conhece: cor"),
])
def test_validacao(parcial, erro):
    with pytest.raises(ValueError, match=erro):
        grafico.normalizar(parcial)


def test_edicao_troca_dados_inteiros_e_tipo_pede_dados():
    p = grafico.normalizar(BARRAS)
    assert p["duracao"] == 3.0 and p["modo"] == "sobreposicao" and p["posicao"] == "topo"
    novo = grafico.normalizar({"dados": {"itens": [{"rotulo": "X", "valor": 1}, {"rotulo": "Y", "valor": 2}]}}, p)
    assert novo["dados"] == {"itens": [{"rotulo": "X", "valor": 1}, {"rotulo": "Y", "valor": 2}]}
    assert novo["titulo"] == "Quanto custa"
    with pytest.raises(ValueError, match="mande os dados novos"):
        grafico.normalizar({"tipo": "lista"}, p)
    assert grafico.normalizar({"tipo": "lista", "dados": LISTA["dados"]}, p)["tipo"] == "lista"
    assert grafico.normalizar({}, p, restaurar=("titulo",))["titulo"] is None


# ------------------------------------------------------------------ desenho


@pytest.mark.parametrize("params", [NUMERO, BARRAS, LISTA, FRASE])
@pytest.mark.parametrize("modo, posicao", [("sobreposicao", "topo"), ("sobreposicao", "centro"), ("tela_cheia", "topo")])
def test_painel_dentro_da_area(params, modo, posicao):
    d = grafico.desenhar(grafico.normalizar({**params, "modo": modo, "posicao": posicao}), FONTES)
    painel = d["painel"]
    assert painel["x"] == 65 and painel["x"] + painel["l"] == 1015
    assert painel["a"] <= grafico.ALTURA_MAX and painel["y"] + painel["a"] <= grafico.LIMITE_LEGENDA
    if modo == "sobreposicao" and posicao == "topo":
        assert painel["y"] == 260
    else:
        assert abs(painel["y"] + painel["a"] / 2 - 860) <= 1


def test_numero_conta_ate_o_valor_exato_e_barras_proporcionais():
    d = grafico.desenhar(grafico.normalizar({"tipo": "numero", "dados": {"valor": 1250.5, "casas_decimais": 2}}),
                         FONTES)
    textos = d["conteudo"]["textos"]
    assert textos[0] == "0,00" and textos[-1] == "1.250,50" and len(textos) == d["est"] + 1
    assert d["conteudo"]["px"] >= 170
    # Número longo encolhe abaixo de 170 px até caber (decisão do Kali, 20/12/2026), com piso de 96 px.
    longo = grafico.desenhar(grafico.normalizar({"tipo": "numero", "dados": {"valor": 1250.5, "casas_decimais": 2,
                                                                             "prefixo": "R$ "}}), FONTES)
    assert 96 <= longo["conteudo"]["px"] < 170
    assert grafico.largura(FONTES, grafico.FONTE_800, longo["conteudo"]["px"], "R$ 1.250,50") <= grafico.INTERNO_L
    with pytest.raises(ValueError, match="não cabe no painel nem a 96 px"):
        grafico.desenhar(grafico.normalizar({"tipo": "numero", "dados": {"valor": 1.5e14, "casas_decimais": 2,
                                                                         "prefixo": "R$ "}}), FONTES)
    b = grafico.desenhar(grafico.normalizar(BARRAS), FONTES)["conteudo"]["barras"]
    assert [x["valor"] for x in b] == ["R$ 320", "R$ 180", "R$ 40"]
    assert [x["cor"] for x in b] == [grafico.SOL, grafico.CIMENTO, grafico.CIMENTO]
    assert b[1]["largura"] == round(b[0]["largura"] * 180 / 320)


def test_frase_quebra_encolhe_e_marca_o_destaque():
    d = grafico.desenhar(grafico.normalizar(FRASE), FONTES)["conteudo"]
    assert d["px"] == 96 and len(d["linhas"]) == 2
    marcadas = [w for linha in d["linhas"] for w, dest in linha if dest]
    assert marcadas == ["corrida?"]  # a pontuação colada não impede o destaque
    longa = grafico.desenhar(grafico.normalizar({"tipo": "frase", "dados": {
        "texto": "Chama no WhatsApp que a gente busca o teu celular em até 7 km", "destaque": "whatsapp"}}), FONTES)
    c = longa["conteudo"]
    assert 56 <= c["px"] < 96 and len(c["linhas"]) <= 3
    for linha in c["linhas"]:
        texto = " ".join(w for w, _ in linha)
        assert grafico.largura(FONTES, grafico.FONTE_800, c["px"], texto) <= grafico.INTERNO_L
    assert [w for linha in c["linhas"] for w, dest in linha if dest] == ["WhatsApp"]  # sem diferença de caixa
    with pytest.raises(ValueError, match="não cabe em 3 linhas"):
        grafico.desenhar(grafico.normalizar({"tipo": "frase", "dados": {"texto": ("MMMMMMMM " * 10).strip()}}),
                         FONTES)


@pytest.mark.parametrize("dados, erro", [
    ({}, "precisa de dados.texto"),
    ({"texto": "   "}, "dados.texto precisa ser um texto não vazio"),
    ({"texto": "a" * 91}, "90"),
    ({"texto": "Tela trincou", "destaque": "bateria"}, "destaque"),
    ({"texto": "Tela trincou", "itens": ["x"]}, "itens"),
])
def test_validacao_da_frase(dados, erro):
    with pytest.raises(ValueError, match=erro):
        grafico.normalizar({"tipo": "frase", "dados": dados})


def test_titulo_longo_quebra_em_duas_linhas():
    d = grafico.desenhar(grafico.normalizar({**LISTA, "titulo": "O que a NeoGen faz antes do conserto"}), FONTES)
    assert len(d["titulo"]["linhas"]) == 2


def test_texto_dos_dados_nao_vira_marca_nem_html():
    p = grafico.normalizar({"tipo": "lista", "dados": {"itens": ["__IX__ </script>", "<b>a</b>"]}})
    js = grafico.corpo({"id": "c1", "desenho": grafico.desenhar(p, FONTES)})
    assert "__IX__ <\\/script>" in js and "</script>" not in js


# ------------------------------------------------------------------ render


def _info(arquivo: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_frames:stream_tags=alpha_mode:format=duration", "-of", "json", str(arquivo)],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


@pytest.mark.parametrize("params", [NUMERO, BARRAS, LISTA, FRASE], ids=["numero", "barras", "lista", "frase"])
@pytest.mark.parametrize("modo", grafico.MODOS)
def test_render_de_cada_tipo_nos_dois_modos(tmp_path, params, modo):
    p = grafico.normalizar({**params, "modo": modo, "duracao": 2.0})
    desenho = grafico.desenhar(p, FONTES)
    saida = tmp_path / "g.webm"
    r = motor_html.renderizar(BASE, grafico.corpo({"id": "c1", "desenho": desenho}), saida)
    total, est = grafico.quadros(2.0)
    assert (r.fps, r.total_quadros, r.duracao) == (30, total, 2.0)
    # Estático em 70%: só os quadros até ali passam pelo navegador.
    assert r.quadros_renderizados == est + 1 and r.estatico_a_partir == pytest.approx(est / 30)
    assert est == round(0.7 * total)
    info = _info(saida)
    assert int(info["streams"][0]["nb_read_frames"]) == est + 1
    if modo == "sobreposicao":
        assert info["streams"][0]["tags"]["alpha_mode"] == "1"


def _alfa_canto(webm: Path, quadro: int) -> int:
    """Transparência do pixel (10, 10) no quadro pedido (o decodificador libvpx lê o alfa do VP9)."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-c:v", "libvpx-vp9", "-i", str(webm), "-vf",
                        f"select='eq(n,{quadro})',crop=2:2:10:10", "-frames:v", "1", "-f", "rawvideo",
                        "-pix_fmt", "rgba", "-"], capture_output=True, check=True)
    return r.stdout[3]


@pytest.mark.parametrize("transicao, primeiro", [("seca", 255), ("gradual", 0)])
def test_transicao_do_fundo_na_tela_cheia(tmp_path, transicao, primeiro):
    p = grafico.normalizar({**LISTA, "modo": "tela_cheia", "duracao": 2.0, "transicao_fundo": transicao})
    saida = tmp_path / "g.webm"
    r = motor_html.renderizar(BASE, grafico.corpo({"id": "c1", "desenho": grafico.desenhar(p, FONTES)}), saida)
    assert _alfa_canto(saida, 0) == pytest.approx(primeiro, abs=2)
    assert _alfa_canto(saida, r.quadros_renderizados - 1) == 255  # depois da entrada, opaco nos dois


# ------------------------------------------------------------------ fluxo na pasta


@pytest.fixture
def cortado(ambiente):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    trechos = [cortes.Trecho("take1.mp4", 0.0, 5.8), cortes.Trecho("take2.mp4", 0.0, 4.6)]
    pipeline.cortar(cfg, pasta, trechos, cortes.Opcoes(), "preencher", lambda _: None)
    return cfg, dir_pasta, pasta


def _md5_audio(arquivo: Path) -> str:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(arquivo), "-map", "0:a", "-c", "copy", "-f", "md5", "-"],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def test_grafico_na_pasta_edicao_restaurar_e_compor_mantem_duracao_e_audio(cortado):
    cfg, dir_pasta, pasta = cortado
    nada = lambda _: None  # noqa: E731
    with pytest.raises(ValueError, match="precisa de inicio"):
        ferramentas_camadas.criar_grafico(cfg, pasta, nada, dict(LISTA), previa=False)
    r = ferramentas_camadas.criar_grafico(cfg, pasta, nada, dict(NUMERO), None, 1.0, previa=True)
    assert r["id"] == "c1" and r["fim"] == 4.0 and r["painel"]["y"] == 260
    assert r["previa_quadro"]["link"].endswith("previa-quadro-v1.png") and r["previa_quadro"]["camadas"] == ["c1"]
    r = ferramentas_camadas.criar_grafico(cfg, pasta, nada, {"modo": "tela_cheia", "posicao": "centro"}, "c1",
                                          previa=False)
    assert r["avisos"] and "posicao só vale" in r["avisos"][0]
    r = ferramentas_camadas.criar_grafico(cfg, pasta, nada, {"transicao_fundo": "gradual"}, "c1", previa=False)
    assert "avisos" not in r and camadas.ler(pasta)["camadas"][0]["desenho"]["fundoGradual"] is True
    r = ferramentas_camadas.criar_grafico(cfg, pasta, nada, {}, "c1",
                                          restaurar=["modo", "posicao", "titulo", "transicao_fundo"], previa=False)
    c = camadas.ler(pasta)["camadas"][0]
    assert c["params"]["modo"] == "sobreposicao" and c["params"]["titulo"] is None and c["z"] == 20
    assert c["params"]["transicao_fundo"] == "seca"
    r = ferramentas_camadas.criar_grafico(cfg, pasta, nada, {"transicao_fundo": "gradual"}, "c1", previa=False)
    assert "transicao_fundo só vale no modo tela_cheia" in r["avisos"][0]
    assert pipeline.listar_camadas(pasta)["camadas"][0]["resumo"].endswith(": número 90 dias")

    base = dir_pasta / "_editor" / "montado.mp4"
    antes = video.sondar(base).duracao
    pipeline.compor(cfg, pasta, nada)
    saida = dir_pasta / "_editor" / "compor.mp4"
    assert video.sondar(saida).duracao == pytest.approx(antes, abs=0.05)
    assert _md5_audio(saida) == _md5_audio(base)
