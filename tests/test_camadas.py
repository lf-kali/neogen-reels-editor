"""Esquema do _editor/camadas.json: carregar, salvar, editar por id, remover e camadas para revisar."""

import pytest

from editor_reels import camadas, pastas


@pytest.fixture
def pasta(tmp_path):
    (tmp_path / "reels").mkdir()
    return pastas.PastaLocal(tmp_path, "reels")


def _texto(doc, inicio, fim, cid=None, **kw):
    return camadas.montar(doc, "texto", inicio, fim, {"texto": "Oi"}, cid=cid, **kw)


def test_pasta_sem_camadas_le_vazio(pasta):
    assert camadas.ler(pasta) == {"versao": 1, "camadas": []}


def test_criar_salvar_e_ler_de_volta(pasta):
    doc = camadas.ler(pasta)
    c1 = _texto(doc, 0.4, 2.8)
    doc = camadas.salvar(doc, c1)
    c2 = camadas.montar(doc, "logo", 1, 3, {"montagem": "horizontal"})
    doc = camadas.salvar(doc, c2)
    camadas.gravar(pasta, doc)
    lido = camadas.ler(pasta)
    assert [c["id"] for c in lido["camadas"]] == ["c1", "c2"]
    assert lido["camadas"][0] == {"id": "c1", "tipo": "texto", "inicio": 0.4, "fim": 2.8, "z": 30,
                                  "mescla": "normal", "opacidade": 1.0, "params": {"texto": "Oi"}}
    assert lido["camadas"][1]["z"] == 40  # padrão da logo
    assert not list((pasta.dir / "_editor").glob(".*.tmp"))  # gravação atômica não deixa temporário


def test_editar_pelo_id_troca_a_camada_e_guarda_o_render(pasta):
    doc = camadas.salvar(camadas.vazio(), _texto(camadas.vazio(), 0, 2))
    doc = {**doc, "camadas": [{**doc["camadas"][0], "render": {"hash": "abc", "arquivo": "camada-c1-abc.webm"}}]}
    editada = camadas.montar(doc, "texto", 1, 3, {"texto": "Novo"}, cid="c1", z=35)
    doc2 = camadas.salvar(doc, editada)
    assert len(doc2["camadas"]) == 1
    assert doc2["camadas"][0]["params"] == {"texto": "Novo"} and doc2["camadas"][0]["z"] == 35
    assert doc2["camadas"][0]["render"]["hash"] == "abc"  # o hash decide depois se o render vale
    assert doc["camadas"][0]["params"] == {"texto": "Oi"}  # o original não muda
    with pytest.raises(ValueError, match="do tipo texto"):
        camadas.montar(doc, "logo", 0, 1, {}, cid="c1")
    with pytest.raises(ValueError, match="Não existe camada 'c7'"):
        camadas.montar(doc, "texto", 0, 1, {}, cid="c7")


def test_editar_sem_z_mescla_e_opacidade_mantem_os_da_camada():
    doc = camadas.vazio()
    doc = camadas.salvar(doc, camadas.montar(doc, "texto", 0, 2, {"texto": "Oi"}, z=50, mescla="screen",
                                             opacidade=0.4))
    editada = camadas.montar(doc, "texto", 1, 3, {"texto": "Novo"}, cid="c1")
    assert (editada["z"], editada["mescla"], editada["opacidade"]) == (50, "screen", 0.4)
    trocada = camadas.montar(doc, "texto", 1, 3, {"texto": "Novo"}, cid="c1", z=10, mescla="normal", opacidade=1)
    assert (trocada["z"], trocada["mescla"], trocada["opacidade"]) == (10, "normal", 1.0)


def test_ids_novos_seguem_o_maior(pasta):
    doc = camadas.vazio()
    for _ in range(3):
        doc = camadas.salvar(doc, _texto(doc, 0, 1))
    doc, removida = camadas.remover(doc, "c2")
    assert removida["id"] == "c2"
    assert [c["id"] for c in doc["camadas"]] == ["c1", "c3"]
    assert camadas.novo_id(doc) == "c4"
    with pytest.raises(ValueError, match="Camadas: c1, c3"):
        camadas.remover(doc, "c2")


@pytest.mark.parametrize("campos, erro", [
    ({"inicio": 2, "fim": 1}, "início vem antes do fim"),
    ({"inicio": -1, "fim": 1}, "início vem antes do fim"),
    ({"mescla": "hue"}, "não é suportado"),
    ({"mescla": "plus"}, "não existe"),
    ({"opacidade": 1.5}, "opacidade"),
    ({"fim": float("inf")}, "números finitos"),
    ({"inicio": float("nan")}, "números finitos"),
])
def test_validacao(campos, erro):
    base = {"inicio": 0, "fim": 1, "mescla": "normal", "opacidade": 1}
    args = {**base, **campos}
    with pytest.raises(ValueError, match=erro):
        camadas.montar(camadas.vazio(), "texto", args["inicio"], args["fim"], {}, mescla=args["mescla"],
                       opacidade=args["opacidade"])
    with pytest.raises(ValueError, match="não existe"):
        camadas.montar(camadas.vazio(), "video", 0, 1, {})


def test_versao_desconhecida_da_erro(pasta):
    pasta.gravar_json(camadas.ARQ_CAMADAS, {"versao": 2, "camadas": []})
    with pytest.raises(ValueError, match="versão 2"):
        camadas.ler(pasta)


def test_listar_e_resumo_na_ordem_de_empilhamento():
    doc = camadas.vazio()
    doc = camadas.salvar(doc, camadas.montar(doc, "logo", 0, 1, {"montagem": "horizontal"}))
    doc = camadas.salvar(doc, camadas.montar(doc, "texto", 2, 3, {"texto": "Linha 1\nLinha 2"}, mescla="multiply",
                                             opacidade=0.6))
    doc = camadas.salvar(doc, camadas.montar(doc, "html", 0, 5, {"descricao": "fundo"}))
    lista = camadas.listar(doc)
    assert [c["id"] for c in lista] == ["c3", "c2", "c1"]  # z 10, 30, 40
    assert lista[1]["resumo"] == "c2 texto · 2.00–3.00 s · z 30 · multiply · opacidade 0.60: Linha 1 / Linha 2"


# ------------------------------------------------------------------ depois de um cortar novo

CLIPES = [{"arquivo": "take1.mp4", "inicio": 0.0, "fim": 2.0}, {"arquivo": "take1.mp4", "inicio": 3.0, "fim": 5.0},
          {"arquivo": "take2.mp4", "inicio": 0.0, "fim": 3.0}]


def _doc_com(*tempos):
    doc = camadas.vazio()
    for i, f in tempos:
        doc = camadas.salvar(doc, _texto(doc, i, f))
    return doc["camadas"]


def test_primeira_mudanca():
    assert camadas.primeira_mudanca(CLIPES, CLIPES) is None
    novos = [CLIPES[0], {"arquivo": "take1.mp4", "inicio": 3.5, "fim": 5.0}, CLIPES[2]]
    assert camadas.primeira_mudanca(CLIPES, novos) == 2.0
    assert camadas.primeira_mudanca(CLIPES, CLIPES[:2]) == 4.0  # tiraram o último corte


def test_para_revisar_depois_do_ponto_que_mudou_e_fora_da_duracao():
    cs = _doc_com((0.2, 1.5), (1.0, 2.5), (2.5, 3.5), (6.5, 7.0))
    novos = [CLIPES[0], {"arquivo": "take1.mp4", "inicio": 3.5, "fim": 5.0}, CLIPES[2]]  # muda em 2.0 s; 6.5 s
    assert camadas.para_revisar(cs, CLIPES, novos, 6.5) == ["c2", "c3", "c4"]
    assert camadas.para_revisar(cs, CLIPES, CLIPES, 7.0) == []  # mesma montagem
    assert camadas.para_revisar(cs, CLIPES, CLIPES, 6.8) == ["c4"]  # mesma montagem, duração menor
    assert camadas.para_revisar(cs, None, CLIPES, 7.0) == ["c1", "c2", "c3", "c4"]  # sem montagem anterior
    assert camadas.para_revisar([], CLIPES, novos, 6.5) == []


def test_assinatura_ignora_o_render_e_muda_com_a_camada():
    doc = camadas.salvar(camadas.vazio(), _texto(camadas.vazio(), 0, 2))
    a = camadas.assinatura(doc)
    com_render = {**doc, "camadas": [{**doc["camadas"][0], "render": {"hash": "x"}}]}
    assert camadas.assinatura(com_render) == a
    assert camadas.assinatura(camadas.salvar(doc, _texto(doc, 0, 3, cid="c1"))) != a
    assert camadas.assinatura(camadas.vazio()) != a


def test_arquivos_de_render(pasta):
    ed = pasta.dir / "_editor"
    ed.mkdir()
    for nome in ("camada-c1-aaaa.webm", "montado.mp4", "camadas.json"):
        (ed / nome).write_bytes(b"x")
    assert camadas.arquivos_de_render(pasta) == ["camada-c1-aaaa.webm"]
